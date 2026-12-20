# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Opcjonalne termostaty Midea. Konfiguracja w config/midea.json, osobno od kanałów SUPLA."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import midea_lan as lan
from .config import MIDEA_EXPIRE_SEC as EXPIRE_SEC, MIDEA_TYPES as TYPES, Device
from .midea_lan import Command, Endpoint, Keys, MideaError, Reading

FILE_NAME = "midea.json"
POLL_SEC = 15
SCAN_TTL_SEC = 300
MAX_UNITS = 32
AC_TYPE, TEMP_TYPE = TYPES


def _name(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 or not value.isprintable():
        raise MideaError("Podaj nazwę klimatyzatora (1-100 znaków).")
    return value.strip()


def parse_command(payload: str) -> Command:
    parts = re.fullmatch(r"(ON|OFF|FAN|DRY|HEAT|COOL|AUTO|TEMP)(?: ([0-9]{4}))?", payload)
    if not parts:
        raise MideaError("Niepoprawne polecenie termostatu.")
    mode, target = parts.groups()
    return Command(None if mode == "TEMP" else mode, int(target) / 100 if target else None)


@dataclass(frozen=True)
class Saved:
    unit: Endpoint
    name: str
    keys: Keys | None = field(repr=False)

    def __post_init__(self) -> None:
        _name(self.name)
        if (self.unit.version == 3) != (self.keys is not None):
            raise MideaError("Dane dostępu nie pasują do wersji modułu.")


@dataclass
class Live:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    connection: lan.Connection | None = None
    reading: Reading | None = None
    seen: float | None = None
    updated: float = 0
    error: str | None = None

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
        self.connection = None
        self.reading = None

    def accept(self, connection: lan.Connection, reading: Reading) -> None:
        self.connection = connection
        self.reading = reading
        self.seen = time.time()
        self.updated = time.monotonic()
        self.error = None

    def current(self) -> Reading | None:
        return self.reading if time.monotonic() - self.updated < EXPIRE_SEC else None


class MideaService:
    def __init__(self, path: Path | None, changed: Callable[[str], Awaitable[None]],
                 save_named: Callable[[str, str, Callable[[], None]], Awaitable[None]] | None = None):
        self.path = path
        self.changed = changed
        self._save_named = save_named
        self.enabled = False
        self.error: str | None = None
        self.saved: dict[str, Saved] = {}
        self.live: dict[str, Live] = {}
        self._found: dict[str, Endpoint] = {}
        self._scan_time = 0.0
        self._setup = asyncio.Lock()
        self._wake = asyncio.Event()
        if path is not None:
            self._load(path)

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if type(raw["enabled"]) is not bool or not isinstance(raw["devices"], list):
                raise ValueError
            saved: dict[str, Saved] = {}
            for entry in raw["devices"]:
                unit = Endpoint(**entry["unit"])
                keys = Keys(**entry["keys"]) if entry["keys"] is not None else None
                if unit.id in saved or len(saved) >= MAX_UNITS:
                    raise ValueError
                saved[unit.id] = Saved(unit, _name(entry["name"]), keys)
            self.saved = saved
            self.live = {id_: Live() for id_ in saved}
            self.enabled = raw["enabled"]
        except FileNotFoundError:
            pass
        except (OSError, KeyError, TypeError, ValueError, RecursionError, MideaError):
            self.error = "Nie można odczytać midea.json. Sprawdź plik lub odtwórz go z kopii."

    def _save(self, enabled: bool, saved: dict[str, Saved]) -> None:
        if self.error:
            raise MideaError(self.error)
        if self.path is None:
            raise MideaError("Brak katalogu konfiguracji bramki.")
        data = {"enabled": enabled, "devices": [dataclasses.asdict(item) for item in saved.values()]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                         prefix=".midea-", delete=False) as handle:
            tmp = Path(handle.name)
            try:
                json.dump(data, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)
        self.saved = saved
        self.enabled = enabled
        self._wake.set()

    async def _remember(self, item: Saved) -> None:
        """Zapis pod blokadą kanałów. Dane dostępowe pozostają w tej klasie."""
        def commit() -> None:
            self._save(True, {**self.saved, item.unit.id: item})

        if self._save_named is None:
            commit()
        else:
            await self._save_named(item.unit.id, item.name, commit)

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise MideaError(self.error or "Włącz obsługę Midea w ustawieniach systemu.")

    def get(self, id_: str) -> Saved:
        self._require_enabled()
        if id_ not in self.saved:
            raise MideaError("Nie ma takiego klimatyzatora. Odśwież listę.")
        return self.saved[id_]

    async def settings(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise MideaError("Wybierz, czy włączyć obsługę Midea.")
        async with self._setup:
            if enabled == self.enabled:
                return
            self._save(enabled, self.saved)
            self._found.clear()
            if not enabled:
                for id_, live in self.live.items():
                    async with live.lock:
                        live.close()
                        live.error = None
                    await self.changed(id_)

    async def discover(self, ip: str | None = None) -> list[dict[str, Any]]:
        async with self._setup:
            self._require_enabled()
            self._found.clear()
            if ip is None and self.saved:
                units = await lan.discover(known_ips=tuple(item.unit.ip for item in self.saved.values()))
            else:
                units = await lan.discover(ip)
            self._found = {unit.id: unit for unit in units[:MAX_UNITS]}
            self._scan_time = time.monotonic()
            return [{"id": unit.id, "ip": unit.ip, "version": unit.version, "paired": unit.id in self.saved}
                    for unit in self._found.values()]

    async def pair(self, id_: str, name: str, method: str, *, account: str = "", password: str = "",
                   token: str = "", key: str = "") -> None:
        async with self._setup:
            self._require_enabled()
            unit = self._found.get(id_)
            if unit is None or time.monotonic() - self._scan_time >= SCAN_TTL_SEC:
                raise MideaError("Wyszukaj klimatyzator ponownie i wybierz go z listy.")
            if len(self.saved) >= MAX_UNITS and id_ not in self.saved:
                raise MideaError(f"Można dodać do {MAX_UNITS} klimatyzatorów.")
            name = _name(name)
            if unit.version == 2 and method == "local":
                pairs: list[Keys | None] = [None]
            elif unit.version == 3 and method == "manual" and isinstance(token, str) and isinstance(key, str):
                pairs = [Keys(token.strip(), key.strip())]
            elif unit.version == 3 and isinstance(method, str) and method in lan.PROVIDERS:
                pairs = list(await lan.owner_keys(unit, method, account, password))
            else:
                raise MideaError("Wybierz sposób połączenia odpowiedni dla modułu.")
            # Ponowna autoryzacja nie kasuje działającej konfiguracji w razie błędu.
            live = self.live.get(id_) or Live()
            async with live.lock:
                live.close()
                for keys in pairs:
                    connection = lan.Connection(unit)
                    try:
                        async with asyncio.timeout(18):
                            state = await connection.open(keys)
                    except Exception:
                        continue
                    else:
                        await self._remember(Saved(unit, name, keys))
                        self.live[id_] = live
                        live.accept(connection, state)
                        break
                    finally:
                        if live.connection is not connection:
                            connection.close()
                else:
                    live.error = "Nie udało się potwierdzić połączenia w LAN. Sprawdź moduł i dane dostępu."
                    if id_ in self.saved:
                        await self.changed(id_)
                    raise MideaError(live.error)
            await self.changed(id_)

    async def rename(self, id_: str, name: str) -> None:
        async with self._setup:
            item = dataclasses.replace(self.get(id_), name=_name(name))
            await self._remember(item)

    async def forget(self, id_: str) -> None:
        async with self._setup:
            self.get(id_)
            async with self.live[id_].lock:
                self._save(True, {key: item for key, item in self.saved.items() if key != id_})
                self.live.pop(id_).close()
            await self.changed(id_)

    async def exchange(self, id_: str, command: Command | None = None) -> None:
        """Jedna operacja naraz dla jednostki. Po błędzie żadnego ponawiania komendy."""
        item = self.get(id_)
        live = self.live[id_]
        async with live.lock:
            if not self.enabled or self.saved.get(id_) is not item:
                raise MideaError("Zmieniono konfigurację. Odśwież widok.")
            if command is not None and (live.current() is None or live.connection is None):
                raise MideaError("Klimatyzator jest niedostępny. Odśwież odczyt.")
            try:
                async with asyncio.timeout(18):
                    if live.connection is None:
                        live.connection = lan.Connection(item.unit)
                        state = await live.connection.open(item.keys)
                    elif command is None:
                        state = await live.connection.read()
                    else:
                        state = await live.connection.send(command)
                live.accept(live.connection, state)
            except lan.CommandRejected as err:
                # Pilot mógł zmienić tryb tuż przed poleceniem z SUPLA.
                live.accept(live.connection, err.reading)
                await self.changed(id_)
                raise
            except asyncio.CancelledError:
                live.close()
                raise
            except Exception as err:
                live.close()
                live.error = (str(err) if isinstance(err, MideaError)
                              else "Brak odpowiedzi klimatyzatora. Sprawdź połączenie z siecią Wi-Fi.")
            await self.changed(id_)
            if live.error:
                raise MideaError(live.error)
            if command is not None and not command.confirmed(state):
                raise MideaError("Klimatyzator nie potwierdził nastawy. Sprawdź aktualny odczyt.")

    async def _poll(self, id_: str, live: Live) -> None:
        while self.enabled and self.live.get(id_) is live:
            if live.reading is not None:
                remaining = POLL_SEC - (time.monotonic() - live.updated)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                    continue
            try:
                await self.exchange(id_)
            except MideaError:
                await asyncio.sleep(POLL_SEC)  # komunikat w widoku konkretnego urządzenia

    async def run(self) -> None:
        """Osobny rytm odczytu dla każdego urządzenia, także gdy kontroler Matter jest wyłączony."""
        tasks: dict[str, tuple[Live, asyncio.Task]] = {}
        try:
            async with asyncio.TaskGroup() as group:
                while True:
                    self._wake.clear()
                    for id_, (live, task) in list(tasks.items()):
                        if not self.enabled or self.live.get(id_) is not live or task.done():
                            task.cancel()
                            del tasks[id_]
                    if self.enabled:
                        for id_, live in self.live.items():
                            if id_ not in tasks:
                                tasks[id_] = (live, group.create_task(self._poll(id_, live)))
                    await self._wake.wait()
        finally:
            for live in self.live.values():
                live.close()

    def reading(self, id_: str) -> Reading | None:
        live = self.live.get(id_)
        return live.current() if self.enabled and live else None

    def view(self, devices: Iterable[Device]) -> dict[str, Any]:
        channels = {(d.midea_id, d.type): d.supla_channel for d in devices if d.type in TYPES}
        units = []
        for id_, saved in self.saved.items():
            state = self.reading(id_)
            live = self.live[id_]
            units.append({
                "id": id_, "ip": saved.unit.ip, "name": saved.name, "version": saved.unit.version,
                "online": state is not None, "mode": state.mode if state else None,
                "indoor": state.indoor if state else None, "outdoor": state.outdoor if state else None,
                "target": state.target if state else None, "min": state.minimum if state else 16,
                "max": state.maximum if state else 30, "modes": list(state.modes) if state else [],
                "fan_speed": state.fan_speed if state else None,
                "fan_speeds": list(state.fan_speeds) if state else [],
                "fan_custom": state.fan_custom if state else False,
                "last_seen": live.seen, "error": live.error,
                "channel": channels.get((id_, AC_TYPE)), "thermometer": channels.get((id_, TEMP_TYPE)),
            })
        return {"enabled": self.enabled, "error": self.error, "cloud": lan.CLOUD_AVAILABLE, "devices": units}

    def payload(self, id_: str, kind: str) -> str:
        state = self.reading(id_)
        if state is None:
            return "-1"
        if kind == TEMP_TYPE:
            return "-1" if state.indoor is None else f"1 {round(state.indoor * 100)}"
        return f"1 {state.mode} {round(state.target * 100)}"

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Opcjonalny licznik DTSU przez HTTP, niezależny od kontrolerów radiowych."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import stat
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
import ifaddr

from .config import DTSU as SOURCE_ID, DTSU_TYPE as METER_TYPE

FILE_NAME = "dtsu.json"
DEFAULT_PATH = "/public"
DEFAULT_ORDER = "ABC"
ORDERS = ("ABC", "ACB", "BAC", "BCA", "CAB", "CBA")
POLL_SEC = 5
EXPIRE_SEC = 15
MAX_BACKOFF_SEC = 60
MAX_BYTES = 64 * 1024
HTTP_TIMEOUT_SEC = 3

_LAN_NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,255}")
_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]")
_MAX_VOLTAGE_CURRENT = 655.35  # Pola SUPLA są typu uint16 i mają rozdzielczość 0,01.
_MAX_PHASE_POWER = 21_474_836  # Moc czynna fazy to int32 o rozdzielczości 0,01 W.
# Krótka wartość kanału SUPLA mieści uint32 w setnych kWh. Rozszerzona ma 5 miejsc po przecinku.
_MAX_SUPLA_IMPORT_KWH = 42_949_672.95999
_IMPORT_TOO_HIGH = "Pobór przekracza zakres SUPLA. Bramka pomija obie sumy kWh."


class DtsuError(ValueError):
    """Komunikat bez adresu urządzenia i danych instalacji, do pokazania w panelu."""


@dataclass(frozen=True)
class Endpoint:
    ip: str
    path: str = DEFAULT_PATH
    order: str = DEFAULT_ORDER

    def __post_init__(self) -> None:
        try:
            address = ipaddress.IPv4Address(self.ip if isinstance(self.ip, str) else "")
        except ValueError:
            raise DtsuError("Podaj prywatny adres IPv4 licznika.") from None
        if not any(address in network for network in _LAN_NETWORKS):
            raise DtsuError("Podaj prywatny adres IPv4 licznika.")
        if (not isinstance(self.path, str) or not _PATH.fullmatch(self.path) or "//" in self.path
                or any(segment in (".", "..") for segment in self.path.split("/"))):
            raise DtsuError("Podaj ścieżkę zaczynającą się od pojedynczego /, np. /public.")
        if self.order not in ORDERS:
            raise DtsuError("Wybierz kolejność faz licznika.")

    def check_address(self) -> None:
        # Łącznik działa w przestrzeni sieciowej hosta. Sprawdź wszystkie interfejsy przy każdym GET.
        try:
            local = {entry.ip for adapter in ifaddr.get_adapters() for entry in adapter.ips}
        except (OSError, RuntimeError):
            raise DtsuError("Nie można sprawdzić własnych adresów bramki.") from None
        if not local:
            raise DtsuError("Nie można sprawdzić własnych adresów bramki.")
        if self.ip in local:
            raise DtsuError("Adres licznika musi być inny niż adres bramki.")


@dataclass(frozen=True)
class Phase:
    letter: str
    voltage: float
    current: float
    power: float
    power_factor: float


@dataclass(frozen=True)
class Reading:
    model: str
    status: str
    read_time: str
    queries: int
    total_errors: int
    phases: tuple[Phase, ...]
    frequency: float
    power: float
    import_kwh: float
    export_kwh: float

    def payload(self, *, energy_on_l3: bool = False) -> str:
        """Jedna wiadomość MQTT na próbkę. Obie sumy dotyczą całego licznika."""
        values = {"frequency": self.frequency}
        for i, phase in enumerate(self.phases, 1):
            values[f"voltage_{i}"] = phase.voltage
            values[f"current_{i}"] = phase.current
            values[f"power_active_{i}"] = phase.power
            values[f"power_factor_{i}"] = phase.power_factor
        if energy_on_l3 and self.import_kwh <= _MAX_SUPLA_IMPORT_KWH:
            values.update(import_kwh=self.import_kwh, export_kwh=self.export_kwh)
        return json.dumps(values, allow_nan=False, separators=(",", ":"))


def _number(row: dict, key: str, minimum: float, maximum: float) -> float:
    value = row.get(key)
    if type(value) in (int, float) or (type(value) is str and _NUMBER.fullmatch(value.strip())):
        try:
            result = float(value)
            if minimum <= result <= maximum:
                return result
        except OverflowError:
            pass
    raise DtsuError(f"Niepoprawna wartość pola {key} w odpowiedzi licznika.")


def _counter(row: dict, key: str) -> int:
    value = row.get(key)
    if type(value) is str and re.fullmatch(r"[0-9]{1,20}", value.strip()):
        value = int(value)
    if type(value) is int and 0 <= value < 2**64:
        return value
    raise DtsuError(f"Niepoprawna wartość pola {key} w odpowiedzi licznika.")


def _phase(row: dict, letter: str) -> Phase:
    suffix = letter.lower()
    return Phase(
        letter, _number(row, f"em_U{suffix}", 0, _MAX_VOLTAGE_CURRENT),
        _number(row, f"em_I{suffix}", 0, _MAX_VOLTAGE_CURRENT),
        _number(row, f"em_P{suffix}", -_MAX_PHASE_POWER, _MAX_PHASE_POWER),
        _number(row, f"em_PF{suffix}", -1, 1),
    )


def parse_reading(data: Any, order: str = DEFAULT_ORDER) -> Reading:
    if order not in ORDERS:
        raise DtsuError("Wybierz kolejność faz licznika.")
    if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        raise DtsuError("W odpowiedzi licznika brakuje tabeli data.tblDTSU.")
    table = data["data"].get("tblDTSU")
    if not isinstance(table, list):
        raise DtsuError("W odpowiedzi licznika brakuje tabeli data.tblDTSU.")
    if len(table) != 1:
        raise DtsuError("Tabela data.tblDTSU musi zawierać dokładnie jeden wiersz.")
    row = table[0]
    if not isinstance(row, dict) or row.get("em_Type") != "DTSU666CT":
        raise DtsuError("Oczekiwano licznika w modelu DTSU666CT.")
    if row.get("em_Status") != "OK":
        raise DtsuError("Licznik nie potwierdził poprawnego odczytu (em_Status).")
    stamp = row.get("em_RdTime")
    if not isinstance(stamp, str) or not _TIME.fullmatch(stamp):
        raise DtsuError("Niepoprawny czas odczytu licznika (em_RdTime).")
    return Reading(
        row["em_Type"], row["em_Status"], stamp,
        _counter(row, "em_Queries"), _counter(row, "em_TotErr"), tuple(_phase(row, letter) for letter in order),
        _number(row, "em_Freq", 0, 100),
        _number(row, "em_Pt", -30_000_000, 30_000_000),
        _number(row, "em_ImpEp", 0, 10**12), _number(row, "em_ExpEp", 0, 10**12),
    )


def _reject_json_constant(_: str) -> None:
    raise ValueError


async def fetch(endpoint: Endpoint) -> Reading:
    endpoint.check_address()
    try:
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SEC)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False, auto_decompress=False,
                                         cookie_jar=aiohttp.DummyCookieJar()) as session:
            async with session.get(f"http://{endpoint.ip}{endpoint.path}", allow_redirects=False,
                                   headers={"Accept-Encoding": "identity"}) as response:
                if response.status != 200:
                    raise DtsuError(f"Licznik odpowiedział kodem HTTP {response.status}.")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise DtsuError("Licznik zwrócił odpowiedź z kompresją.")
                if response.content_length is not None and response.content_length > MAX_BYTES:
                    raise DtsuError("Odpowiedź licznika przekracza 64 KiB.")
                body = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    if len(body) + len(chunk) > MAX_BYTES:
                        raise DtsuError("Odpowiedź licznika przekracza 64 KiB.")
                    body.extend(chunk)
    except (aiohttp.ClientError, OSError, TimeoutError):
        raise DtsuError("Brak poprawnej odpowiedzi HTTP licznika. Sprawdź adres i połączenie.") from None
    try:
        data = json.loads(body, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise DtsuError("Licznik zwrócił niepoprawny JSON.") from None
    return parse_reading(data, endpoint.order)


@dataclass
class _Live:
    sample: Reading | None = None
    sampled_at: float = 0.0
    confirmed: bool = False
    last_seen: float | None = None
    last_read_time: str | None = None
    queries: int | None = None
    total_errors: int | None = None
    error_increase: int = 0
    error: str | None = None
    fresh: asyncio.Event = field(default_factory=asyncio.Event)

    def accept(self, reading: Reading) -> bool:
        self.queries = reading.queries
        if self.total_errors is not None and reading.total_errors > self.total_errors:
            self.error_increase += reading.total_errors - self.total_errors
        self.total_errors = reading.total_errors
        if self.last_read_time == reading.read_time:
            return False
        self.confirmed = self.last_read_time is not None
        self.last_read_time = reading.read_time
        self.sample = reading
        self.sampled_at = time.monotonic()
        if self.confirmed:
            self.last_seen = time.time()
        self.fresh.set()
        return self.confirmed

    def age(self) -> float | None:
        return time.monotonic() - self.sampled_at if self.last_read_time is not None else None

    def current(self) -> Reading | None:
        age = self.age()
        return self.sample if age is not None and age < EXPIRE_SEC else None


class DtsuService:
    def __init__(self, path: Path | None, changed: Callable[[], Awaitable[None]]):
        self.path = path
        self.changed = changed
        self.enabled = False
        self.endpoint: Endpoint | None = None
        self.energy_on_l3 = False
        self.source_revision = 0
        self._load_error: str | None = None
        self._live = _Live()
        self._wake = asyncio.Event()
        self._request = asyncio.Lock()
        self._fetch_task: asyncio.Task[Reading] | None = None
        self._notify = asyncio.Lock()
        self._wake.set()
        if path is not None:
            self._load(path)

    def _load(self, path: Path) -> None:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as handle:
                if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                    raise ValueError
                data = handle.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError
            raw = json.loads(data)
            enabled = raw["enabled"]
            energy_on_l3 = raw.get("energy_on_l3", False)
            revision = raw.get("source_revision", 0)
            if (type(enabled) is not bool or type(energy_on_l3) is not bool
                    or type(revision) is not int or not 0 <= revision < 2**63):
                raise ValueError
            endpoint = Endpoint(**raw["endpoint"]) if raw["endpoint"] is not None else None
            self.endpoint = endpoint
            self.enabled = enabled
            self.energy_on_l3 = energy_on_l3
            self.source_revision = revision
        except FileNotFoundError:
            pass
        except (OSError, KeyError, TypeError, ValueError, RecursionError, AttributeError):
            self._load_error = "Nie można odczytać dtsu.json. Sprawdź plik lub odtwórz go z kopii."

    def _store(self, enabled: bool, endpoint: Endpoint | None, revision: int, energy_on_l3: bool) -> None:
        if self._load_error:
            raise DtsuError(self._load_error)
        if self.path is None:
            raise DtsuError("Brak katalogu konfiguracji bramki.")
        if revision >= 2**63:
            raise DtsuError("Przekroczono limit zmian źródła licznika.")
        raw = {"enabled": enabled, "endpoint": asdict(endpoint) if endpoint else None,
               "source_revision": revision, "energy_on_l3": energy_on_l3}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".dtsu-", delete=False) as handle:
                tmp = Path(handle.name)
                try:
                    os.fchmod(handle.fileno(), 0o600)
                    json.dump(raw, handle)
                    handle.flush()
                    os.fsync(handle.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
        except OSError:
            raise DtsuError("Nie można zapisać ustawień licznika.") from None
        self.energy_on_l3 = energy_on_l3
        if self.enabled == enabled and self.endpoint == endpoint:
            return  # Zmiana wysyłania kWh zachowuje działający odczyt i wiek próbki.
        last_seen = self._live.last_seen if self.source_revision == revision else None
        self.enabled, self.endpoint, self.source_revision = enabled, endpoint, revision
        self._live = _Live(last_seen=last_seen)
        if self._fetch_task is not None:
            self._fetch_task.cancel()
        self._wake.set()

    async def _announce(self) -> None:
        async with self._notify:
            await self.changed()

    async def settings(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise DtsuError("Wybierz, czy włączyć obsługę licznika DTSU.")
        if enabled != self.enabled:
            self._store(enabled, self.endpoint, self.source_revision, self.energy_on_l3)
            await self._announce()

    def _require_current(self, live: _Live) -> None:
        if not self.enabled:
            raise DtsuError(self._load_error or "Włącz obsługę licznika DTSU w ustawieniach systemu.")
        if self._live is not live:
            raise DtsuError("Zmieniono ustawienia licznika. Ponów próbę.")

    async def _read(self, endpoint: Endpoint, live: _Live) -> Reading:
        self._require_current(live)
        async with self._request:
            self._require_current(live)
            self._fetch_task = asyncio.create_task(fetch(endpoint))
            try:
                reading = await self._fetch_task
            except asyncio.CancelledError:
                self._require_current(live)
                raise
            finally:
                self._fetch_task = None
            self._require_current(live)
            return reading

    async def _test_settings(self, endpoint: Endpoint, energy_on_l3: bool | None) -> tuple[Reading, bool]:
        reading = await self._read(endpoint, self._live)
        # Starszy panel pomija pole. W czasie oczekiwania na HTTP inna karta mogła zmienić wybór.
        if energy_on_l3 is None:
            energy_on_l3 = self.energy_on_l3
        if energy_on_l3 and reading.import_kwh > _MAX_SUPLA_IMPORT_KWH:
            raise DtsuError(_IMPORT_TOO_HIGH)
        return reading, energy_on_l3

    async def check(self, ip: str, path: str = DEFAULT_PATH, order: str = DEFAULT_ORDER,
                    *, energy_on_l3: bool | None = None) -> dict[str, Any]:
        endpoint = Endpoint(ip, path, order)
        reading, energy_on_l3 = await self._test_settings(endpoint, energy_on_l3)
        live = _Live()
        live.accept(reading)
        live.last_seen = time.time()
        return self._view(endpoint, live, online=True, configured=self.endpoint == endpoint,
                          energy_on_l3=energy_on_l3)

    async def save(self, ip: str, path: str = DEFAULT_PATH, order: str = DEFAULT_ORDER,
                   *, energy_on_l3: bool | None = None) -> None:
        endpoint = Endpoint(ip, path, order)
        if self.endpoint == endpoint and self.energy_on_l3 and energy_on_l3 is False:
            # Wyłączenie wysyłania dla zapisanego źródła działa także podczas awarii adaptera.
            live = self._live
            async with self._request:
                self._require_current(live)
                self._store(True, endpoint, self.source_revision, False)
            return
        reading, energy_on_l3 = await self._test_settings(endpoint, energy_on_l3)
        changed_endpoint = self.endpoint != endpoint
        if changed_endpoint or self.energy_on_l3 != energy_on_l3:
            revision = self.source_revision
            if self.endpoint is None or (self.endpoint.ip, self.endpoint.path) != (endpoint.ip, endpoint.path):
                revision += 1
            self._store(True, endpoint, revision, energy_on_l3)
            fresh = self._live.accept(reading)
            if fresh or changed_endpoint:
                await self._announce()

    async def _poll(self, endpoint: Endpoint, live: _Live) -> None:
        failure_delay = POLL_SEC
        while self._live is live:
            started = time.monotonic()
            try:
                sample = await self._read(endpoint, live)
            except DtsuError as err:
                if self._live is not live:
                    return
                live.error = str(err)
                delay = failure_delay
                failure_delay = min(failure_delay * 2, MAX_BACKOFF_SEC)
            else:
                live.error = None
                delay = failure_delay = POLL_SEC
                if live.accept(sample):
                    await self._announce()
            await asyncio.sleep(max(0, started + delay - time.monotonic()))

    async def _expire(self, live: _Live) -> None:
        while self._live is live:
            live.fresh.clear()
            if live.sample is None:
                await live.fresh.wait()
                continue
            remaining = max(0, live.sampled_at + EXPIRE_SEC - time.monotonic())
            try:
                await asyncio.wait_for(live.fresh.wait(), remaining)
            except TimeoutError:
                if self._live is live and live.current() is None:
                    live.sample = None
                    if live.confirmed:
                        await self._announce()

    async def run(self) -> None:
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                if self.enabled and self.endpoint is not None:
                    async with asyncio.TaskGroup() as group:
                        poll = group.create_task(self._poll(self.endpoint, self._live))
                        expire = group.create_task(self._expire(self._live))
                        await self._wake.wait()
                        poll.cancel()
                        expire.cancel()
        finally:
            self._live = _Live()
            self._wake.set()

    @property
    def last_seen(self) -> float | None:
        return self._live.last_seen

    def reading(self) -> Reading | None:
        return self._live.current() if self.enabled and self._live.confirmed else None

    def _view(self, endpoint: Endpoint | None, live: _Live, *, online: bool, configured: bool,
              energy_on_l3: bool) -> dict[str, Any]:
        sample = live.current()
        age = live.age()
        error = self._load_error or live.error
        if error is None and age is not None and age >= EXPIRE_SEC:
            error = "Licznik nie dostarcza świeżych pomiarów."
        if error is None and energy_on_l3 and sample and sample.import_kwh > _MAX_SUPLA_IMPORT_KWH:
            error = _IMPORT_TOO_HIGH
        return {
            "id": SOURCE_ID, "enabled": self.enabled, "configured": configured,
            "ip": endpoint.ip if endpoint else "", "path": endpoint.path if endpoint else DEFAULT_PATH,
            "order": endpoint.order if endpoint else DEFAULT_ORDER, "online": online, "energy_on_l3": energy_on_l3,
            "last_seen": live.last_seen, "age_sec": age, "reading": asdict(sample) if sample else None,
            "error": error, "error_increase": live.error_increase, "total_errors": live.total_errors,
            "queries": live.queries,
        }

    def view(self) -> dict[str, Any]:
        return self._view(self.endpoint, self._live, online=self.reading() is not None,
                          configured=self.endpoint is not None, energy_on_l3=self.energy_on_l3)

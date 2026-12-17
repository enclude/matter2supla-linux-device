# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacje firmware urządzeń Matter przez dostawcę OTA wbudowanego w `matterjs-server`.

Kontroler (matter.js, `SoftwareUpdateManager`) sam pyta rejestr DCL CSA o nowe wersje (5-10 min
po starcie, potem co 24 h), pobiera pliki do `data/matter/ota` i jest dostawcą OTA w sieci. Urządzenia
nie aktualizują się jednak same: kontroler wysyła plik tylko po zgodzie (`update_node`), a łącznik
daje ją wyłącznie po kliknięciu w panelu. Polecenia WebSocket (sprawdzone na `matterjs-server` 1.6.1):

- `check_node_update {node_id}` -> `MatterSoftwareVersion` albo `null` (`software_version`,
  `software_version_string`, `release_notes_url`, `update_source`: `main-net-dcl` / `test-net-dcl` / `local`),
- `update_node {node_id, software_version}` -> to samo; błąd 11 (`UpdateError`), gdy urządzenie
  nie przyjmie aktualizacji, 5 - węzeł nie istnieje.

Postęp nie przychodzi osobnym zdarzeniem: łącznik śledzi atrybuty klastra OTA Software Update
Requestor (0x002A) na endpoincie 0 - `UpdateState` (`0/42/2`) i `UpdateStateProgress` (`0/42/3`) -
oraz wersję z BasicInformation (`0/40/9`, `0/40/10`). Aktualizacja jest udana dopiero wtedy, gdy
urządzenie zgłosi wersję docelową.

Naraz trwa najwyżej jedna aktualizacja (sieć Thread jest wolna, a pobieranie pliku obciąża ją
przez kilka minut). Bieżące zlecenie, ostatnie wyniki i zgłoszone już wersje są w pliku
`config/device-updates.json`, więc restart łącznika nie gubi śledzenia.

Rozszerzenie na Zigbee: drugi obiekt z interfejsem `UpdateBackend` (np. na encjach
`FirmwareUpdateEntity` z `zha`); dziś obsługiwany jest tylko Matter.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .remotes import battery_of, write_json

log = logging.getLogger(__name__)

FILE_NAME = "device-updates.json"

OTA_REQUESTOR_PREFIX = "0/42/"
UPDATE_STATE = "0/42/2"
UPDATE_PROGRESS = "0/42/3"
SOFTWARE_VERSION = "0/40/9"
SOFTWARE_VERSION_STRING = "0/40/10"
VENDOR_NAME = "0/40/1"
PRODUCT_NAME = "0/40/3"

# OtaSoftwareUpdateRequestor.UpdateStateEnum
STATE_UNKNOWN, STATE_IDLE = 0, 1
STATE_LABELS = {
    0: "stan nieznany",
    1: "bezczynne",
    2: "pyta dostawcę o aktualizację",
    3: "czeka (dostawca odłożył odpowiedź)",
    4: "pobiera plik",
    5: "wgrywa",
    6: "czeka na wgranie",
    7: "wycofuje aktualizację",
    8: "czeka na zgodę",
}
ACTIVE_STATES = frozenset({2, 3, 4, 5, 6, 7, 8})

COMMAND_TIMEOUT_SEC = 60.0
FIRST_CHECK_DELAY_SEC = 15 * 60.0   # kontroler sam pyta DCL 5-10 min po starcie; potem odpowiedź jest z pamięci
CHECK_INTERVAL_SEC = 24 * 3600.0
CHECK_GAP_SEC = 2.0                  # odstęp między pytaniami o kolejne urządzenia
TICK_SEC = 5.0
START_TIMEOUT_SEC = 15 * 60.0        # urządzenie nie zaczęło aktualizacji (zapytanie do dostawcy)
IDLE_AFTER_ACTIVITY_SEC = 3 * 60.0   # wróciło do stanu bezczynności bez nowej wersji
UNAVAILABLE_LIMIT_SEC = 30 * 60.0    # niedostępne (restart po wgraniu trwa zwykle 1-2 min)
TOTAL_LIMIT_SEC = 3 * 3600.0         # urządzenia na baterii pobierają plik nawet kilkadziesiąt minut
HISTORY_LEN = 20


class DeviceUpdateError(Exception):
    """Aktualizacji nie da się sprawdzić albo zlecić - komunikat dla panelu."""


class CommandClient(Protocol):
    async def command(self, command: str, *, timeout: float | None = None, **args: Any) -> Any: ...


class UpdateBackend(Protocol):
    """Rodzaj sieci z aktualizacjami urządzeń (dziś tylko Matter)."""

    def supports(self, node_id: int, attributes: dict[str, Any]) -> bool: ...

    async def check(self, node_id: int) -> dict[str, Any] | None: ...

    async def start(self, node_id: int, version: int) -> None: ...


@dataclass
class Offer:
    """Dostępna wersja z `check_node_update`."""

    version: int
    version_string: str
    release_notes_url: str | None = None
    source: str = ""

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class CheckResult:
    time: float
    offer: Offer | None = None
    error: str | None = None


@dataclass
class Job:
    """Bieżąca aktualizacja jednego urządzenia."""

    node_id: int
    label: str
    target_version: int
    target_string: str
    started: float
    from_version: int | None = None
    from_string: str | None = None
    phase: str = "zlecona, czeka na urządzenie"
    progress: int | None = None
    seen_activity: bool = False
    idle_since: float | None = None
    unavailable_since: float | None = None
    controller_lost: float | None = None
    battery: bool = False

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class Result:
    node_id: int
    label: str
    ok: bool
    message: str
    finished: float
    from_string: str | None = None
    to_string: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def has_requestor(attributes: dict[str, Any]) -> bool:
    """Czy urządzenie ma klaster OTA Software Update Requestor (bez niego nie da się go aktualizować przez Matter)."""
    return any(str(path).startswith(OTA_REQUESTOR_PREFIX) for path in attributes)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def version_text(attributes: dict[str, Any]) -> str | None:
    text = attributes.get(SOFTWARE_VERSION_STRING)
    number = _int(attributes.get(SOFTWARE_VERSION))
    if isinstance(text, str) and text.strip():
        return text.strip()
    return None if number is None else str(number)


def parse_offer(raw: Any, current: int | None) -> Offer | None:
    """Odpowiedź `check_node_update`; wersja nie nowsza niż obecna to brak aktualizacji."""
    if not isinstance(raw, dict):
        return None
    version = _int(raw.get("software_version"))
    if version is None or (current is not None and version <= current):
        return None
    url = raw.get("release_notes_url")
    # Adres trafia do odnośnika w panelu: tylko https.
    url = url if isinstance(url, str) and url.startswith("https://") and len(url) < 2000 else None
    text = raw.get("software_version_string")
    return Offer(
        version=version,
        version_string=str(text).strip()[:64] if isinstance(text, str) and text.strip() else str(version),
        release_notes_url=url,
        source=str(raw.get("update_source") or "")[:32],
    )


def advance(job: Job, node: dict[str, Any] | None, connected: bool, now: float) -> Result | None:
    """Jeden krok śledzenia aktualizacji; zwraca wynik, gdy się zakończyła (job zmieniany w miejscu)."""

    def done(ok: bool, message: str, to: str | None = None) -> Result:
        return Result(job.node_id, job.label, ok, message, now, job.from_string, to)

    if now - job.started > TOTAL_LIMIT_SEC:
        return done(False, f"aktualizacja nie zakończyła się w ciągu {int(TOTAL_LIMIT_SEC // 3600)} godzin")
    if not connected:
        # Kontroler uruchamia się ponownie albo łącznik stracił z nim połączenie: pobieranie
        # przerwane w tym czasie urządzenie zgłosi po powrocie kontrolera stanem „bezczynne”.
        job.controller_lost = job.controller_lost or now
        job.phase = "brak połączenia z kontrolerem Matter - czekam"
        return None
    if job.controller_lost is not None:
        job.controller_lost = None
        job.seen_activity = True   # po przerwie każdy powrót do „bezczynne” bez nowej wersji to porażka
    if node is None:
        return done(False, "urządzenie zniknęło z kontrolera Matter")
    attributes = node.get("attributes") or {}
    version = _int(attributes.get(SOFTWARE_VERSION))
    if version is not None and version >= job.target_version:
        to = version_text(attributes) or job.target_string
        return done(True, f"zaktualizowano do wersji {to}", to)
    if not node.get("available"):
        job.unavailable_since = job.unavailable_since or now
        job.phase = "niedostępne (po wgraniu urządzenie uruchamia się ponownie)" if job.seen_activity else "niedostępne"
        if now - job.unavailable_since > UNAVAILABLE_LIMIT_SEC:
            return done(False, f"urządzenie niedostępne od ponad {int(UNAVAILABLE_LIMIT_SEC // 60)} min")
        return None
    if job.unavailable_since is not None:
        job.unavailable_since = None
        job.seen_activity = True   # zniknęło i wróciło: dalej liczy się już tylko nowa wersja
    state = _int(attributes.get(UPDATE_STATE))
    progress = _int(attributes.get(UPDATE_PROGRESS))
    if state in ACTIVE_STATES:
        job.seen_activity = True
        job.idle_since = None
        job.phase = STATE_LABELS[state]
        job.progress = progress if progress is not None and 0 <= progress <= 100 else None
        return None
    job.progress = None
    if job.seen_activity:
        job.idle_since = job.idle_since or now
        job.phase = "urządzenie przerwało pracę - czekam, czy zacznie ponownie"
        if now - job.idle_since > IDLE_AFTER_ACTIVITY_SEC:
            was = version_text(attributes)
            return done(False, "urządzenie przerwało aktualizację" + (f" (nadal wersja {was})" if was else ""))
        return None
    job.phase = "zlecona, czeka na urządzenie"
    if now - job.started > START_TIMEOUT_SEC:
        return done(False, f"urządzenie nie zaczęło aktualizacji w ciągu {int(START_TIMEOUT_SEC // 60)} min")
    return None


class MatterBackend:
    """Aktualizacje urządzeń Matter przez polecenia `matterjs-server`."""

    def __init__(self, client: Callable[[], CommandClient | None]) -> None:
        self._client = client

    def _get(self) -> CommandClient:
        client = self._client()
        if client is None:
            raise DeviceUpdateError("brak połączenia z kontrolerem Matter")
        return client

    def supports(self, node_id: int, attributes: dict[str, Any]) -> bool:
        return has_requestor(attributes)

    async def check(self, node_id: int) -> dict[str, Any] | None:
        from .matter_client import MatterConnectionError, MatterError

        try:
            return await self._get().command("check_node_update", timeout=COMMAND_TIMEOUT_SEC, node_id=node_id)
        except MatterError as err:
            raise DeviceUpdateError(f"kontroler odrzucił sprawdzenie: {err.details or err.error_code}") from err
        except MatterConnectionError as err:
            raise DeviceUpdateError(str(err)) from err

    async def start(self, node_id: int, version: int) -> None:
        from .matter_client import MatterConnectionError, MatterError

        try:
            await self._get().command("update_node", timeout=COMMAND_TIMEOUT_SEC, node_id=node_id, software_version=version)
        except MatterError as err:
            raise DeviceUpdateError(f"kontroler odrzucił aktualizację: {err.details or err.error_code}") from err
        except MatterConnectionError as err:
            raise DeviceUpdateError(str(err)) from err


class DeviceUpdateService:
    """Sprawdzanie i zlecanie aktualizacji, śledzenie postępu, wyniki dla panelu i powiadomień."""

    def __init__(
        self,
        backend: UpdateBackend,
        nodes: Callable[[], dict[int, dict[str, Any]]],
        connected: Callable[[], bool],
        path: Path | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.backend = backend
        self._nodes = nodes
        self._connected = connected
        self._path = path
        self._clock = clock
        self._sleep = sleep
        self.label: Callable[[int], str] = lambda node_id: f"węzeł {node_id}"
        self.eligible: Callable[[int], bool] = lambda node_id: True   # np. bez urządzeń Zigbee
        # Zdarzenia dla powiadomień: ("available", [(etykieta, wersja), ...]) i ("result", Result).
        self.listeners: list[Callable[[str, Any], None]] = []
        self.checks: dict[int, CheckResult] = {}
        self.checking: set[int] = set()
        self.check_all_running = False
        self.last_check_all: float | None = None
        self.job: Job | None = None
        self.history: list[Result] = []
        self.reported: dict[int, int] = {}   # węzeł -> wersja, o której już powiadomiono
        self.error: str | None = None
        self._lock = asyncio.Lock()
        self._load()

    # --- plik ---------------------------------------------------------------

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            job = raw.get("job")
            self.job = Job(**job) if isinstance(job, dict) else None
            self.history = [Result(**item) for item in raw.get("history", [])][-HISTORY_LEN:]
            self.reported = {int(k): int(v) for k, v in (raw.get("reported") or {}).items()}
        except (OSError, ValueError, TypeError) as err:
            self.error = f"nie można odczytać {self._path.name}: {err}"
            log.error("aktualizacje urządzeń: %s", self.error)

    def _save(self) -> None:
        if self._path is None:
            return
        data = {
            "job": self.job.as_dict() if self.job else None,
            "history": [r.as_dict() for r in self.history[-HISTORY_LEN:]],
            "reported": {str(k): v for k, v in self.reported.items()},
        }
        try:
            write_json(self._path, data)
            self.error = None
        except OSError as err:
            self.error = f"nie można zapisać {self._path.name}: {err.strerror or err}"
            log.warning("aktualizacje urządzeń: %s", self.error)

    def _emit(self, event: str, data: Any) -> None:
        for listener in list(self.listeners):
            try:
                listener(event, data)
            except Exception:  # powiadomienie nie może zatrzymać aktualizacji
                log.exception("aktualizacje urządzeń: błąd odbiorcy zdarzenia")

    # --- sprawdzanie --------------------------------------------------------

    def _node(self, node_id: int) -> dict[str, Any] | None:
        return self._nodes().get(node_id)

    def _candidates(self) -> list[int]:
        return sorted(
            node_id for node_id, node in self._nodes().items()
            if self.eligible(node_id) and node.get("available")
            and self.backend.supports(node_id, node.get("attributes") or {})
        )

    async def check(self, node_id: int) -> Offer | None:
        """Pyta kontroler o nowszą wersję dla jednego urządzenia."""
        node = self._node(node_id)
        if node is None or not self.eligible(node_id):
            raise DeviceUpdateError("nie ma takiego urządzenia Matter")
        attributes = node.get("attributes") or {}
        if not self.backend.supports(node_id, attributes):
            raise DeviceUpdateError("urządzenie nie ma klastra OTA Requestor - nie da się go aktualizować przez Matter")
        self.checking.add(node_id)
        try:
            raw = await self.backend.check(node_id)
        except DeviceUpdateError as err:
            self.checks[node_id] = CheckResult(self._clock(), error=str(err))
            raise
        finally:
            self.checking.discard(node_id)
        offer = parse_offer(raw, _int(attributes.get(SOFTWARE_VERSION)))
        self.checks[node_id] = CheckResult(self._clock(), offer=offer)
        return offer

    async def check_all(self) -> list[tuple[int, Offer]]:
        """Sprawdza wszystkie urządzenia z klastrem OTA; o nowych wersjach informuje odbiorców (raz na wersję)."""
        if self.check_all_running:
            raise DeviceUpdateError("sprawdzanie już trwa")
        self.check_all_running = True
        found: list[tuple[int, Offer]] = []
        try:
            for index, node_id in enumerate(self._candidates()):
                if index:
                    await self._sleep(CHECK_GAP_SEC)
                try:
                    offer = await self.check(node_id)
                except DeviceUpdateError as err:
                    log.info("aktualizacje urządzeń: %s: %s", self.label(node_id), err)
                    continue
                if offer is not None:
                    found.append((node_id, offer))
        finally:
            self.check_all_running = False
            self.last_check_all = self._clock()
        fresh = [(n, o) for n, o in found if self.reported.get(n) != o.version]
        if fresh:
            for node_id, offer in fresh:
                self.reported[node_id] = offer.version
                log.info("aktualizacje urządzeń: %s - dostępna wersja %s", self.label(node_id), offer.version_string)
            self._save()
            self._emit("available", [(self.label(n), o.version_string) for n, o in fresh])
        return found

    async def run(self, first_delay: float = FIRST_CHECK_DELAY_SEC, interval: float = CHECK_INTERVAL_SEC) -> None:
        """Codzienne sprawdzenie - tylko informacja w panelu i w powiadomieniach, nigdy aktualizacja."""
        await self._sleep(first_delay)
        while True:
            if self._connected():
                try:
                    await self.check_all()
                except DeviceUpdateError:
                    pass
                except Exception:
                    log.exception("aktualizacje urządzeń: błąd sprawdzania")
            await self._sleep(interval)

    # --- aktualizacja -------------------------------------------------------

    def busy_elsewhere(self) -> int | None:
        """Urządzenie, które właśnie się aktualizuje bez naszego zlecenia (np. z innego kontrolera)."""
        for node_id, node in self._nodes().items():
            if not self.eligible(node_id) or (self.job and node_id == self.job.node_id):
                continue
            if _int((node.get("attributes") or {}).get(UPDATE_STATE)) in (4, 5):
                return node_id
        return None

    async def start(self, node_id: int) -> Job:
        """Zleca aktualizację po zgodzie użytkownika. Naraz najwyżej jedna."""
        async with self._lock:
            if self.job is not None:
                raise DeviceUpdateError(f"trwa już aktualizacja: {self.job.label} - naraz tylko jedna")
            if not self._connected():
                raise DeviceUpdateError("brak połączenia z kontrolerem Matter")
            node = self._node(node_id)
            if node is None or not self.eligible(node_id):
                raise DeviceUpdateError("nie ma takiego urządzenia Matter")
            attributes = node.get("attributes") or {}
            if not self.backend.supports(node_id, attributes):
                raise DeviceUpdateError("urządzenie nie ma klastra OTA Requestor - nie da się go aktualizować przez Matter")
            if not node.get("available"):
                raise DeviceUpdateError("urządzenie jest niedostępne - spróbuj, gdy wróci (urządzenie na baterii: obudź je przyciskiem)")
            if _int(attributes.get(UPDATE_STATE)) in ACTIVE_STATES:
                raise DeviceUpdateError("urządzenie już się aktualizuje")
            other = self.busy_elsewhere()
            if other is not None:
                raise DeviceUpdateError(f"inne urządzenie właśnie pobiera aktualizację ({self.label(other)}) - poczekaj, aż skończy")
            known = self.checks.get(node_id)
            offer = known.offer if known and known.offer else await self.check(node_id)
            if offer is None:
                raise DeviceUpdateError("kontroler nie ma nowszej wersji dla tego urządzenia")
            await self.backend.start(node_id, offer.version)
            self.job = Job(
                node_id=node_id,
                label=self.label(node_id),
                target_version=offer.version,
                target_string=offer.version_string,
                started=self._clock(),
                from_version=_int(attributes.get(SOFTWARE_VERSION)),
                from_string=version_text(attributes),
                battery=battery_of(attributes) is not None,
            )
            self._save()
            log.info("aktualizacje urządzeń: %s - zlecono wersję %s", self.job.label, offer.version_string)
            return self.job

    def tick(self) -> None:
        """Co kilka sekund: postęp bieżącej aktualizacji."""
        job = self.job
        if job is None:
            return
        before = (job.phase, job.progress)
        result = advance(job, self._node(job.node_id), self._connected(), self._clock())
        if result is None:
            if (job.phase, job.progress) != before:
                self._save()
            return
        self.job = None
        self.history.append(result)
        del self.history[:-HISTORY_LEN]
        self.checks.pop(result.node_id, None)
        if result.ok:
            self.reported.pop(result.node_id, None)
        self._save()
        (log.info if result.ok else log.warning)("aktualizacje urządzeń: %s - %s", result.label, result.message)
        self._emit("result", result)

    def forget(self) -> None:
        """Przestaje śledzić bieżącą aktualizację (urządzenie może ją dokończyć samo)."""
        if self.job is None:
            raise DeviceUpdateError("nie ma bieżącej aktualizacji")
        job, self.job = self.job, None
        self.history.append(Result(job.node_id, job.label, False, "śledzenie przerwane w panelu", self._clock(), job.from_string))
        del self.history[:-HISTORY_LEN]
        self._save()

    async def run_tracker(self) -> None:
        while True:
            await self._sleep(TICK_SEC)
            try:
                self.tick()
            except Exception:  # śledzenie nie może zatrzymać łącznika
                log.exception("aktualizacje urządzeń: błąd śledzenia")

    # --- panel --------------------------------------------------------------

    def view(self, enabled: bool = True) -> dict[str, Any]:
        devices = []
        for node_id, node in sorted(self._nodes().items()):
            if not self.eligible(node_id):
                continue
            attributes = node.get("attributes") or {}
            check = self.checks.get(node_id)
            state = _int(attributes.get(UPDATE_STATE))
            devices.append({
                "node_id": str(node_id),
                "label": self.label(node_id),
                "vendor": str(attributes.get(VENDOR_NAME) or ""),
                "product": str(attributes.get(PRODUCT_NAME) or ""),
                "version": version_text(attributes),
                "version_number": _int(attributes.get(SOFTWARE_VERSION)),
                "available": bool(node.get("available")),
                "supported": self.backend.supports(node_id, attributes),
                "battery": battery_of(attributes),
                "state": STATE_LABELS.get(state) if state in ACTIVE_STATES else None,
                "progress": _int(attributes.get(UPDATE_PROGRESS)) if state in ACTIVE_STATES else None,
                "checking": node_id in self.checking,
                "checked": check.time if check else None,
                "offer": check.offer.as_dict() if check and check.offer else None,
                "check_error": check.error if check else None,
            })
        return {
            "enabled": enabled,
            "devices": devices,
            "available_count": sum(1 for d in devices if d["offer"]),
            "job": {**self.job.as_dict(), "node_id": str(self.job.node_id)} if self.job else None,
            "history": [{**r.as_dict(), "node_id": str(r.node_id)} for r in reversed(self.history)],
            "check_all_running": self.check_all_running,
            "last_check_all": self.last_check_all,
            "error": self.error,
        }

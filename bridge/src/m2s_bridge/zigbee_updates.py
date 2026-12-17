# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacje firmware urządzeń Zigbee (klaster OTA Upgrade, 0x0019) - zasady jak dla Matter.

Rozwiązanie jak w Zigbee2MQTT, ale na bibliotece `zigpy`: dostawcy plików z `zigpy.ota.providers`
(serwery producentów, indeks zigpy-ota, indeks społeczności Koenkk/zigbee-OTA) i przesyłanie pliku przez
`zigpy` (`Device.update_firmware` -> `zigpy.ota.manager.OTAManager`, ta sama droga, której używa encja
aktualizacji w `zha`). Szczegóły biblioteki są w zigbee_ota.py; ten moduł to ustawienia, zlecenia,
śledzenie postępu i widok dla panelu, bez importu `zigpy` (testy bez biblioteki Zigbee).

Zasady:
- domyślnie łącznik nie pyta żadnego serwera (przełącznik „Sprawdzaj aktualizacje urządzeń Zigbee”
  wyłączony); po włączeniu źródła wybiera właściciel, domyślnie tylko serwery producentów,
- nic nie instaluje się samo: `zigpy` na zapytanie urządzenia (Query Next Image) zawsze odpowiada
  „brak obrazu”, a plik wysyła tylko w trakcie `update_firmware`, które łącznik wywołuje wyłącznie
  po „Aktualizuj” w panelu,
- naraz jedna aktualizacja Zigbee; postęp, prędkość i szacowany czas z wywołań zwrotnych `zigpy`,
- przerwanie w panelu: łącznik kończy przesyłanie, a na kolejną prośbę o blok `zigpy` odpowiada
  urządzeniu ABORT - urządzenie porzuca pobrany fragment i zostaje przy starej wersji,
- restart łącznika w trakcie: to samo (nowy proces nie ma przesyłania, więc urządzenie dostaje ABORT);
  zlecenie zapisane w `config/zigbee-updates.json` trafia po starcie do historii jako przerwane
  i trzeba je uruchomić ponownie (od początku pliku),
- pojedynczy brak odpowiedzi nie przerywa przesyłania (urządzenie samo ponawia prośbę o blok,
  `zigpy` czeka do `STALL_SEC`); po przerwaniu w połowie łącznik próbuje jeszcze `RETRIES` razy.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .device_updates import HISTORY_LEN, Result
from .remotes import write_json

log = logging.getLogger(__name__)

FILE_NAME = "zigbee-updates.json"
OTA_DIR_NAME = "zigbee-ota"   # w katalogu danych łącznika: cache/ (pobrane pliki) i local/ (pliki właściciela)

# Źródła plików (klucz w ustawieniach -> nazwa, opis w panelu, czy pliki zbiera społeczność).
SOURCES: dict[str, tuple[str, str, bool]] = {
    "vendors": ("serwery producentów",
                "IKEA, Ledvance i Sonoff - indeks i pliki z serwera producenta (inni producenci nie mają serwera "
                "obsługiwanego przez zigpy)", False),
    "zigpy": ("indeks zigpy-ota",
              "lista prowadzona przez autorów zigpy (korzysta z niej ZHA w Home Assistant), pliki na GitHubie", True),
    "z2m": ("indeks Zigbee2MQTT",
            "Koenkk/zigbee-OTA - pliki zebrane przez społeczność Zigbee2MQTT, kopie na GitHubie", True),
}
DEFAULT_SOURCES = ("vendors",)

FIRST_CHECK_DELAY_SEC = 20 * 60.0
CHECK_INTERVAL_SEC = 24 * 3600.0
CHECK_GAP_SEC = 5.0               # odstęp między urządzeniami przy sprawdzaniu wszystkich
RETRIES = 2                       # ponowne próby po przerwanym przesyłaniu
RETRY_PAUSE_SEC = 20.0
NETWORK_WAIT_SEC = 300.0          # sieć Zigbee wraca (np. po zerwaniu łącza z pudełkiem) - tyle czekamy
TOTAL_LIMIT_SEC = 8 * 3600.0      # urządzenia na baterii pobierają plik nawet kilka godzin
SAVE_EVERY_SEC = 10.0             # postęp zapisujemy rzadziej niż przychodzi (co blok)
SPEED_WINDOW_SEC = 60.0


class ZigbeeUpdateError(Exception):
    """Komunikat dla panelu; `retry` - przesyłanie przerwane w połowie (warto spróbować ponownie),
    `after_transfer` - plik przesłany i przyjęty, ale nowej wersji nie udało się potwierdzić."""

    def __init__(self, message: str, *, retry: bool = False, after_transfer: bool = False) -> None:
        super().__init__(message)
        self.retry = retry
        self.after_transfer = after_transfer


@dataclass
class Offer:
    """Plik firmware dla urządzenia: nowszy z wybranych źródeł albo wgrany przez właściciela."""

    version: int
    source: str                      # klucz z SOURCES albo "local"
    source_label: str                # np. „IKEA”, „indeks Zigbee2MQTT”, „plik lokalny”
    manufacturer_id: int | None = None
    image_type: int | None = None
    size: int | None = None
    release_notes: str | None = None
    release_url: str | None = None
    community: bool = False
    local: bool = False
    header_string: str | None = None
    sha256: str | None = None
    file_name: str | None = None

    @property
    def version_string(self) -> str:
        return version_hex(self.version)

    def as_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["version_string"] = self.version_string
        return data


@dataclass
class CheckResult:
    time: float
    offer: Offer | None = None
    error: str | None = None
    notes: list[str] = dataclasses.field(default_factory=list)


@dataclass
class Job:
    """Bieżąca aktualizacja urządzenia Zigbee."""

    node_id: int
    label: str
    target_version: int
    target_string: str
    source_label: str
    started: float
    from_version: int | None = None
    from_string: str | None = None
    phase: str = "czeka, aż urządzenie zacznie pobierać plik"
    progress: float | None = None
    sent: int = 0
    total: int = 0
    speed: float | None = None       # bajty na sekundę
    eta: float | None = None         # sekundy do końca przesyłania
    attempt: int = 1
    attempts: int = 1 + RETRIES
    battery: bool = False
    local: bool = False
    transferred: bool = False        # cały plik wysłany - przerwać się już nie da

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class Backend(Protocol):
    """Biblioteka Zigbee (zigbee_ota.ZigpyOtaBackend; w testach atrapa)."""

    def devices(self) -> list[dict[str, Any]]: ...

    async def check(self, node_id: int, sources: list[str], ask: bool) -> tuple[Offer | None, list[str]]: ...

    async def install(self, node_id: int, offer: Offer, progress: Callable[[int, int], None]) -> int | None: ...

    def read_local(self, node_id: int, data: bytes, file_name: str | None) -> Offer: ...

    def local_offer(self, node_id: int) -> Offer | None: ...

    def remove_local(self, node_id: int) -> None: ...


def version_hex(version: int | None) -> str | None:
    return None if version is None else f"0x{version:08x}"


@dataclass
class Settings:
    enabled: bool = False
    sources: list[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_SOURCES))


def parse_settings(raw: Any) -> Settings:
    if not isinstance(raw, dict):
        raise ValueError("ustawienia muszą być obiektem")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("enabled musi być true albo false")
    sources = raw.get("sources", list(DEFAULT_SOURCES))
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise ValueError("sources musi być listą")
    unknown = [s for s in sources if s not in SOURCES]
    if unknown:
        raise ValueError(f"nieznane źródło: {unknown[0][:40]}")
    return Settings(enabled=enabled, sources=[s for s in SOURCES if s in sources])


class ZigbeeUpdateService:
    """Sprawdzanie i aktualizacja firmware urządzeń Zigbee; stan w `config/zigbee-updates.json`."""

    def __init__(
        self,
        backend: Backend | None,
        running: Callable[[], bool],
        path: Path | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.backend = backend
        self._running = running
        self._path = path
        self._clock = clock
        self._sleep = sleep
        self.label: Callable[[int], str] = lambda node_id: f"Zigbee {node_id}"
        self.battery: Callable[[int], int | None] = lambda node_id: None
        self.periodic: Callable[[], bool] = lambda: True   # wyłącznik `update_check` w config.py
        self.listeners: list[Callable[[str, Any], None]] = []
        self.settings = Settings()
        self.checks: dict[int, CheckResult] = {}
        self.checking: set[int] = set()
        self.check_all_running = False
        self.last_check_all: float | None = None
        self.job: Job | None = None
        self.history: list[Result] = []
        self.reported: dict[int, int] = {}
        self.error: str | None = None
        self.retry_pause = RETRY_PAUSE_SEC
        self.network_wait = NETWORK_WAIT_SEC
        self._task: asyncio.Task[Any] | None = None
        self._samples: collections.deque[tuple[float, int]] = collections.deque()
        self._saved_at = 0.0
        self._lock = asyncio.Lock()
        self._load()

    # --- plik ---------------------------------------------------------------

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self.settings = parse_settings(raw.get("settings") or {})
            self.history = [Result(**item) for item in raw.get("history", [])][-HISTORY_LEN:]
            self.reported = {int(k): int(v) for k, v in (raw.get("reported") or {}).items()}
            job = raw.get("job")
        except (OSError, ValueError, TypeError) as err:
            self.error = f"nie można odczytać {self._path.name}: {err}"
            log.error("aktualizacje Zigbee: %s", self.error)
            return
        if isinstance(job, dict):
            # Łącznik uruchomił się ponownie w trakcie: nowy proces nie przesyła pliku, więc na kolejną
            # prośbę urządzenia o blok zigpy odpowiada ABORT i urządzenie zostaje przy starej wersji.
            self.history.append(Result(
                int(job.get("node_id", 0)), str(job.get("label", "?")), False,
                "przerwana: łącznik uruchomił się ponownie w trakcie przesyłania - urządzenie zostaje przy "
                "dotychczasowej wersji; uruchom aktualizację jeszcze raz (od początku)",
                self._clock(), job.get("from_string"),
            ))
            del self.history[:-HISTORY_LEN]
            self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        data = {
            "settings": dataclasses.asdict(self.settings),
            "job": self.job.as_dict() if self.job else None,
            "history": [r.as_dict() for r in self.history[-HISTORY_LEN:]],
            "reported": {str(k): v for k, v in self.reported.items()},
        }
        try:
            write_json(self._path, data)
            self.error = None
            self._saved_at = self._clock()
        except OSError as err:
            self.error = f"nie można zapisać {self._path.name}: {err.strerror or err}"
            log.warning("aktualizacje Zigbee: %s", self.error)

    def _emit(self, event: str, data: Any) -> None:
        for listener in list(self.listeners):
            try:
                listener(event, data)
            except Exception:  # powiadomienie nie może zatrzymać aktualizacji
                log.exception("aktualizacje Zigbee: błąd odbiorcy zdarzenia")

    # --- ustawienia ---------------------------------------------------------

    def set_settings(self, raw: Any) -> Settings:
        settings = parse_settings(raw)
        changed_sources = settings.sources != self.settings.sources or settings.enabled != self.settings.enabled
        self.settings = settings
        if changed_sources:
            # Wynik z innych źródeł byłby mylący; pliki właściciela zostają.
            self.checks.clear()
        self._save()
        log.info("aktualizacje Zigbee: sprawdzanie %s, źródła: %s", "włączone" if settings.enabled else "wyłączone",
                 ", ".join(settings.sources) or "brak")
        return settings

    def _sources(self) -> list[str]:
        return list(self.settings.sources) if self.settings.enabled else []

    # --- urządzenia ---------------------------------------------------------

    def _require(self) -> Backend:
        if self.backend is None:
            raise ZigbeeUpdateError("brak biblioteki zigpy w tym obrazie łącznika")
        if not self._running():
            raise ZigbeeUpdateError("sieć Zigbee nie działa")
        return self.backend

    def _devices(self) -> dict[int, dict[str, Any]]:
        if self.backend is None or not self._running():
            return {}
        try:
            return {int(d["node_id"]): d for d in self.backend.devices()}
        except Exception:  # noqa: BLE001 - widok nie może zatrzymać panelu
            log.exception("aktualizacje Zigbee: lista urządzeń")
            return {}

    def _device(self, node_id: int) -> dict[str, Any]:
        device = self._devices().get(node_id)
        if device is None:
            raise ZigbeeUpdateError("nie ma takiego urządzenia Zigbee w sieci")
        if not device.get("supported"):
            raise ZigbeeUpdateError("urządzenie nie obsługuje aktualizacji (nie ma klastra OTA)")
        return device

    # --- sprawdzanie --------------------------------------------------------

    async def check(self, node_id: int, ask: bool = True) -> Offer | None:
        """Pyta urządzenie o wersję (Image Notify, tylko zasilane z sieci) i wybrane źródła o nowszy plik."""
        backend = self._require()
        device = self._device(node_id)
        self.checking.add(node_id)
        try:
            offer, notes = await backend.check(node_id, self._sources(), ask and not device.get("battery_powered"))
        except ZigbeeUpdateError as err:
            self.checks[node_id] = CheckResult(self._clock(), error=str(err))
            raise
        except Exception as err:  # noqa: BLE001 - błąd biblioteki jako komunikat
            log.exception("aktualizacje Zigbee: sprawdzanie")
            self.checks[node_id] = CheckResult(self._clock(), error=f"błąd sprawdzania: {err}")
            raise ZigbeeUpdateError(f"błąd sprawdzania: {err}") from err
        finally:
            self.checking.discard(node_id)
        if not self.settings.enabled:
            notes = ["sprawdzanie źródeł w internecie wyłączone - odczytano tylko wersję urządzenia", *notes]
        self.checks[node_id] = CheckResult(self._clock(), offer=offer, notes=notes[:8])
        return offer

    async def check_all(self, ask: bool = False) -> list[tuple[int, Offer]]:
        """Wszystkie urządzenia z klastrem OTA; o nowych wersjach informuje odbiorców raz na wersję."""
        if self.check_all_running:
            raise ZigbeeUpdateError("sprawdzanie już trwa")
        self._require()
        self.check_all_running = True
        found: list[tuple[int, Offer]] = []
        try:
            candidates = sorted(n for n, d in self._devices().items() if d.get("supported") and d.get("available"))
            for index, node_id in enumerate(candidates):
                if index:
                    await self._sleep(CHECK_GAP_SEC)
                try:
                    offer = await self.check(node_id, ask=ask)
                except ZigbeeUpdateError as err:
                    log.info("aktualizacje Zigbee: %s: %s", self.label(node_id), err)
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
                log.info("aktualizacje Zigbee: %s - dostępna wersja %s (%s)", self.label(node_id),
                         offer.version_string, offer.source_label)
            self._save()
            self._emit("available", [(self.label(n), o.version_string) for n, o in fresh])
        return found

    async def run(self, first_delay: float = FIRST_CHECK_DELAY_SEC, interval: float = CHECK_INTERVAL_SEC) -> None:
        """Codzienne sprawdzenie (gdy włączone w panelu i `update_check`) - tylko informacja, nigdy instalacja."""
        await self._sleep(first_delay)
        while True:
            if self.settings.enabled and self.periodic() and self._running() and self.backend is not None:
                try:
                    await self.check_all(ask=False)
                except ZigbeeUpdateError:
                    pass
                except Exception:
                    log.exception("aktualizacje Zigbee: błąd sprawdzania")
            await self._sleep(interval)

    # --- plik właściciela ---------------------------------------------------

    def upload(self, node_id: int, data: bytes, file_name: str | None = None) -> Offer:
        backend = self._require()
        self._device(node_id)
        if self.job is not None and self.job.node_id == node_id:
            raise ZigbeeUpdateError("to urządzenie właśnie się aktualizuje")
        offer = backend.read_local(node_id, data, file_name)
        log.info("aktualizacje Zigbee: %s - wgrano plik %s (producent 0x%04x, typ 0x%04x, %d B)", self.label(node_id),
                 offer.version_string, offer.manufacturer_id or 0, offer.image_type or 0, offer.size or 0)
        return offer

    def remove_local(self, node_id: int) -> None:
        if self.backend is None:
            raise ZigbeeUpdateError("brak biblioteki zigpy w tym obrazie łącznika")
        if self.job is not None and self.job.node_id == node_id and self.job.local:
            raise ZigbeeUpdateError("plik jest właśnie wysyłany do urządzenia")
        self.backend.remove_local(node_id)

    # --- aktualizacja -------------------------------------------------------

    async def start(self, node_id: int, local: bool = False) -> Job:
        """Zlecenie po zgodzie właściciela (panel). Naraz jedna aktualizacja Zigbee."""
        async with self._lock:
            if self.job is not None:
                raise ZigbeeUpdateError(f"trwa już aktualizacja: {self.job.label} - naraz tylko jedna")
            backend = self._require()
            device = self._device(node_id)
            if not device.get("available"):
                raise ZigbeeUpdateError("urządzenie jest niedostępne - spróbuj, gdy wróci "
                                        "(urządzenie na baterii: obudź je przyciskiem)")
            if local:
                offer = backend.local_offer(node_id)
                if offer is None:
                    raise ZigbeeUpdateError("nie ma wgranego pliku dla tego urządzenia")
            else:
                known = self.checks.get(node_id)
                offer = known.offer if known and known.offer else await self.check(node_id)
                if offer is None:
                    raise ZigbeeUpdateError("wybrane źródła nie mają nowszej wersji dla tego urządzenia")
            current = device.get("version")
            if isinstance(current, int) and offer.version <= current:
                raise ZigbeeUpdateError(f"urządzenie ma już wersję {version_hex(current)} - starszej ani tej samej "
                                        "łącznik nie wgrywa")
            self.job = Job(
                node_id=node_id,
                label=self.label(node_id),
                target_version=offer.version,
                target_string=offer.version_string,
                source_label=offer.source_label,
                started=self._clock(),
                from_version=current if isinstance(current, int) else None,
                from_string=version_hex(current) if isinstance(current, int) else None,
                battery=bool(device.get("battery_powered")),
                local=offer.local,
            )
            self._samples.clear()
            self._save()
            log.info("aktualizacje Zigbee: %s - start %s -> %s (%s)", self.job.label, self.job.from_string or "?",
                     offer.version_string, offer.source_label)
            self._task = asyncio.ensure_future(self._run_job(self.job, offer))
            return self.job

    def _progress(self, job: Job, sent: int, total: int) -> None:
        if self.job is not job:
            return
        now = self._clock()
        job.sent, job.total = int(sent), int(total)
        job.progress = round(100.0 * sent / total, 1) if total else None
        job.phase = "urządzenie pobiera plik"
        self._samples.append((now, sent))
        while len(self._samples) > 2 and now - self._samples[0][0] > SPEED_WINDOW_SEC:
            self._samples.popleft()
        first_time, first_sent = self._samples[0]
        if now - first_time >= 2 and sent > first_sent:
            job.speed = (sent - first_sent) / (now - first_time)
            job.eta = max(0.0, (total - sent) / job.speed) if job.speed else None
        if total and sent >= total:
            job.transferred = True
            job.phase = "plik przesłany - urządzenie sprawdza go i wgrywa"
        if now - self._saved_at >= SAVE_EVERY_SEC or job.transferred:
            self._save()

    async def _wait_network(self, job: Job) -> bool:
        if self._running():
            return True
        job.phase = "sieć Zigbee nie działa - czekam na nią"
        self._save()
        waited = 0.0
        while waited < self.network_wait:
            await self._sleep(2.0)
            waited += 2.0
            if self._running():
                return True
        return False

    async def _run_job(self, job: Job, offer: Offer) -> None:
        result: Result | None = None
        try:
            async with asyncio.timeout(TOTAL_LIMIT_SEC):
                result = await self._attempts(job, offer)
        except asyncio.CancelledError:
            result = self._result(job, False, "przerwana w panelu - urządzenie zostaje przy dotychczasowej wersji")
        except TimeoutError:
            result = self._result(job, False, f"nie zakończyła się w ciągu {int(TOTAL_LIMIT_SEC // 3600)} godzin")
        except Exception as err:  # noqa: BLE001 - błąd biblioteki jako wynik, nie upadek łącznika
            log.exception("aktualizacje Zigbee: błąd aktualizacji")
            result = self._result(job, False, f"błąd: {err}")
        finally:
            self._finish(job, result or self._result(job, False, "przerwana"))

    async def _attempts(self, job: Job, offer: Offer) -> Result:
        assert self.backend is not None
        last = ""
        for attempt in range(1, job.attempts + 1):
            job.attempt = attempt
            if not await self._wait_network(job):
                return self._result(job, False, f"sieć Zigbee nie wróciła w ciągu {int(self.network_wait // 60)} min"
                                    + (f" (wcześniej: {last})" if last else ""))
            job.phase = "czeka, aż urządzenie zacznie pobierać plik" + (" (urządzenie na baterii: obudź je)" if job.battery else "")
            job.progress, job.sent, job.speed, job.eta, job.transferred = None, 0, None, None, False
            self._samples.clear()
            self._save()
            try:
                installed = await self.backend.install(job.node_id, offer, lambda s, t: self._progress(job, s, t))
            except ZigbeeUpdateError as err:
                last = str(err)
                if err.after_transfer:
                    return self._result(job, False, f"{err} - sprawdź wersję później przyciskiem „Sprawdź”")
                if err.retry and attempt < job.attempts:
                    log.warning("aktualizacje Zigbee: %s - %s; ponowna próba %d/%d za %.0f s", job.label, err,
                                attempt + 1, job.attempts, self.retry_pause)
                    job.phase = f"{err} - ponowna próba za {int(self.retry_pause)} s"
                    self._save()
                    await self._sleep(self.retry_pause)
                    continue
                return self._result(job, False, str(err))
            if installed is not None and installed >= job.target_version:
                return self._result(job, True, f"zaktualizowano do wersji {version_hex(installed)}", version_hex(installed))
            if installed is not None:
                return self._result(job, False, f"urządzenie potwierdziło wgranie, ale zgłasza wersję {version_hex(installed)}")
            return self._result(job, True, "urządzenie potwierdziło aktualizację (nowej wersji jeszcze nie odczytano)",
                                job.target_string)
        return self._result(job, False, last or "przerwana")

    def _result(self, job: Job, ok: bool, message: str, to: str | None = None) -> Result:
        return Result(job.node_id, job.label, ok, message, self._clock(), job.from_string, to)

    def _finish(self, job: Job, result: Result) -> None:
        if self.job is not job:
            return
        self.job = None
        self._task = None
        self.history.append(result)
        del self.history[:-HISTORY_LEN]
        self.checks.pop(result.node_id, None)
        if result.ok:
            self.reported.pop(result.node_id, None)
            if job.local and self.backend is not None:
                with contextlib.suppress(Exception):
                    self.backend.remove_local(job.node_id)
        self._save()
        (log.info if result.ok else log.warning)("aktualizacje Zigbee: %s - %s", result.label, result.message)
        self._emit("result", result)

    def cancel(self) -> None:
        job, task = self.job, self._task
        if job is None or task is None:
            raise ZigbeeUpdateError("nie ma bieżącej aktualizacji Zigbee")
        if job.transferred:
            raise ZigbeeUpdateError("plik jest już przesłany - urządzenie go wgrywa, tego nie da się przerwać")
        task.cancel()

    async def stop(self) -> None:
        """Zatrzymanie łącznika: przesyłanie kończy się, zlecenie zostaje w pliku (po starcie - w historii)."""
        task = self._task
        if task is None:
            return
        job = self.job
        self.job = None   # _finish nie dopisze wyniku - zrobi to _load po starcie
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        self.job = job
        self._save()

    # --- panel --------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        job = self.job
        return {
            "available_count": sum(1 for c in self.checks.values() if c.offer is not None),
            "job": {"label": job.label, "phase": job.phase, "progress": job.progress} if job else None,
        }

    def view(self) -> dict[str, Any]:
        rows = []
        local_cache: dict[int, Offer | None] = {}
        for node_id, device in self._devices().items():
            check = self.checks.get(node_id)
            if self.backend is not None and device.get("supported"):
                try:
                    local_cache[node_id] = self.backend.local_offer(node_id)
                except Exception:  # noqa: BLE001
                    local_cache[node_id] = None
            local = local_cache.get(node_id)
            in_job = self.job is not None and self.job.node_id == node_id
            version = device.get("version")
            rows.append({
                "node_id": str(node_id),
                "kind": "zigbee",
                "label": self.label(node_id),
                "vendor": str(device.get("manufacturer") or ""),
                "product": str(device.get("model") or ""),
                "version": version_hex(version) if isinstance(version, int) else None,
                "version_number": version if isinstance(version, int) else None,
                "sw_build": device.get("sw_build"),
                "manufacturer_code": device.get("manufacturer_code"),
                "image_type": device.get("image_type"),
                "available": bool(device.get("available")),
                "supported": bool(device.get("supported")),
                "battery": self.battery(node_id),
                "battery_powered": bool(device.get("battery_powered")),
                "state": self.job.phase if in_job and self.job else None,
                "progress": self.job.progress if in_job and self.job else None,
                "checking": node_id in self.checking,
                "checked": check.time if check else None,
                "offer": check.offer.as_dict() if check and check.offer else None,
                "check_error": check.error if check else None,
                "check_notes": list(check.notes) if check else [],
                "local": local.as_dict() if local else None,
            })
        rows.sort(key=lambda r: (not r["supported"], r["label"].lower()))
        return {
            "present": True,
            "library": self.backend is not None,
            "running": self._running(),
            "enabled": self.settings.enabled,
            "sources": list(self.settings.sources),
            "source_options": [{"id": key, "label": label, "note": note, "community": community}
                               for key, (label, note, community) in SOURCES.items()],
            "periodic": self.periodic(),
            "devices": rows,
            "job": {**self.job.as_dict(), "node_id": str(self.job.node_id)} if self.job else None,
            "history": [{**r.as_dict(), "node_id": str(r.node_id)} for r in reversed(self.history)],
            "check_all_running": self.check_all_running,
            "last_check_all": self.last_check_all,
            "error": self.error,
        }

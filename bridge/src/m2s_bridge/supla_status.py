# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Stan rejestracji supla-device i raport konfliktu kanałów (rozszerzenie supla-device `m2s_device`).

Kontener `supla` zapisuje w katalogu konfiguracji SUPLA (config/supla/):
- `supla-status.json` - po udanej rejestracji i przy zmianie stanu połączenia: kod stanu supla-device,
  flagi urządzenia i numery wysłanych kanałów,
- `conflict-report.json` - przy rejestracji odrzuconej z „Channel conflict”: raport serwera (jeden bajt
  na numer kanału: bit 0 - kanał istnieje na serwerze, bit 1 - inny typ) i numery kanałów bramki.

Oba pliki to dane z zewnątrz łącznika (kontener `supla` ma zapis w config/): czytane z limitem rozmiaru,
bez dowiązań, sprawdzane co do pola. Listy „brakuje na serwerze / na urządzeniu” łącznik liczy sam
z surowego raportu, a nie bierze z pliku.

Decyzje (`evaluate_report`):
- kanał bramki, którego brakuje na serwerze, a serwer przyjął go wcześniej (lista `registered`
  w blokadzie) = usunięty w SUPLA Cloud -> łącznik wycofuje numer (manager.retire_channels),
- brakuje na serwerze kanału, którego serwer jeszcze nie przyjął (lista `new`) = serwer blokuje
  dopisywanie po usunięciu kanału -> nowe kanały czekają do udanej rejestracji (`hold_new`),
- kanał na serwerze, którego nie ma w bramce, i kanał innego typu -> nic automatycznie, tylko wskazówka
  w panelu (usunięcie tego kanału w SUPLA Cloud).
Raport starszy niż bieżący plik supla-device.yaml albo dotyczący innego zestawu kanałów jest pomijany,
tak samo raport z czasem z przyszłości (ponad MAX_FUTURE_SEC). Raport od innego serwera albo tożsamości
niż ta, dla której zebrano `registered` (pole `identity` - skrót serwera i GUID), niczego nie wycofuje.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import stat
import time
from pathlib import Path
from typing import Any

from .config import MAX_SUPLA_CHANNEL
from .supla_config import IDENTITY_RE, ChannelLock

log = logging.getLogger(__name__)

REPORT_FILE_NAME = "conflict-report.json"
STATUS_FILE_NAME = "supla-status.json"
MAX_FILE_BYTES = 64 * 1024
REPORT_MAX_SIZE = 256  # CHANNEL_REPORT_MAXSIZE w proto.h
CHANNEL_REPORT_CHANNEL_REGISTERED = 1
CHANNEL_REPORT_INCORRECT_CHANNEL_TYPE = 2
MAX_FUTURE_SEC = 300  # czas z pliku dalej w przyszłości = plik podłożony albo zegar nie do zaufania

# Kody stanu supla-device (SuplaDevice.h, STATUS_*) wyświetlane w panelu.
STATUS_REGISTERED = 17
STATUS_CHANNEL_CONFLICT = 27
STATUS_TEXT = {
    6: "brak połączenia z serwerem SUPLA",
    17: "zarejestrowana",
    21: "serwer SUPLA chwilowo niedostępny",
    22: "niepoprawny GUID",
    23: "przekroczony limit kanałów",
    24: "nieobsługiwana wersja protokołu",
    25: "niepoprawny e-mail konta SUPLA",
    26: "konflikt lokalizacji",
    27: "konflikt kanałów - serwer odrzuca rejestrację",
    28: "urządzenie wyłączone w SUPLA Cloud",
    29: "lokalizacja wyłączona w SUPLA Cloud",
    30: "przekroczony limit urządzeń na koncie",
    31: "rejestracja nowych urządzeń wyłączona w SUPLA Cloud",
    32: "brak danych konta SUPLA",
    33: "niepoprawny AuthKey",
    34: "brak lokalizacji na koncie",
    35: "nieznany błąd rejestracji",
    36: "kraj odrzucony przez serwer",
}


def read_limited(path: Path, limit: int = MAX_FILE_BYTES) -> bytes | None:
    """Treść zwykłego pliku (bez dowiązań) do `limit` bajtów; None, gdy pliku nie ma. ValueError, gdy
    plik jest za duży albo nie jest zwykłym plikiem."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    except OSError as err:
        raise ValueError(f"{path.name}: {err.strerror or err}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path.name}: to nie jest zwykły plik")
        if info.st_size > limit:
            raise ValueError(f"{path.name}: plik za duży ({info.st_size} B)")
        data = os.read(fd, limit + 1)
        if len(data) > limit:
            raise ValueError(f"{path.name}: plik za duży")
        return data
    finally:
        os.close(fd)


def _int(value: Any, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{where}: niepoprawna wartość {value!r}")
    return value


def _time(data: dict[str, Any], now: float | None = None) -> int:
    value = _int(data.get("time"), "time", 0, 2**40)
    if value > (time.time() if now is None else now) + MAX_FUTURE_SEC:
        raise ValueError(f"time: czas {value} z przyszłości")
    return value


def _identity(data: dict[str, Any]) -> str | None:
    raw = data.get("identity")
    if raw is None:
        return None   # supla-device sprzed tego pola
    if not isinstance(raw, str) or not IDENTITY_RE.fullmatch(raw):
        raise ValueError(f"identity: niepoprawna wartość {raw!r}")
    return raw


def _channels(raw: Any) -> tuple[tuple[int, int], ...]:
    if not isinstance(raw, list) or len(raw) > MAX_SUPLA_CHANNEL + 1:
        raise ValueError("lista kanałów: niepoprawna")
    result: list[tuple[int, int]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("lista kanałów: element nie jest obiektem")
        result.append(
            (_int(item.get("number"), "number", 0, MAX_SUPLA_CHANNEL), _int(item.get("type"), "type", 0, 2**31 - 1))
        )
    numbers = [n for n, _ in result]
    if len(set(numbers)) != len(numbers):
        raise ValueError("lista kanałów: powtórzony numer")
    return tuple(sorted(result))


def _object(data: Any) -> dict[str, Any]:
    if isinstance(data, (bytes, bytearray)):
        try:
            data = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as err:
            raise ValueError(f"niepoprawny JSON ({err})") from None
    if not isinstance(data, dict):
        raise ValueError("to nie jest obiekt JSON")
    if data.get("version") != 1:
        raise ValueError(f"nieznana wersja {data.get('version')!r}")
    return data


@dataclasses.dataclass(frozen=True)
class ConflictReport:
    time: int
    report: tuple[int, ...]
    channels: tuple[tuple[int, int], ...]  # (numer, typ SUPLA) kanałów wysłanych przez bramkę
    deletion_enabled: bool
    identity: str | None = None  # skrót serwera i GUID (rozszerzenie m2s_device)

    @property
    def numbers(self) -> set[int]:
        return {n for n, _ in self.channels}

    @property
    def missing_on_server(self) -> list[int]:
        # Raport sięga do najwyższego numeru znanego serwerowi; wyższych numerów serwer nie ma.
        return sorted(
            n for n in self.numbers if n >= len(self.report) or not self.report[n] & CHANNEL_REPORT_CHANNEL_REGISTERED
        )

    @property
    def missing_on_device(self) -> list[int]:
        return sorted(
            n
            for n, value in enumerate(self.report)
            if value & CHANNEL_REPORT_CHANNEL_REGISTERED and n not in self.numbers
        )

    @property
    def invalid_type(self) -> list[int]:
        return sorted(
            n
            for n, value in enumerate(self.report)
            if n in self.numbers
            and value & CHANNEL_REPORT_CHANNEL_REGISTERED
            and value & CHANNEL_REPORT_INCORRECT_CHANNEL_TYPE
        )


@dataclasses.dataclass(frozen=True)
class RegistrationStatus:
    time: int
    status: int
    registered: bool
    channels: tuple[tuple[int, int], ...]
    flags: int
    deletion_enabled: bool
    identity: str | None = None

    @property
    def numbers(self) -> set[int]:
        return {n for n, _ in self.channels}

    @property
    def text(self) -> str:
        return STATUS_TEXT.get(self.status, f"stan {self.status}")


def parse_report(data: Any, now: float | None = None) -> ConflictReport:
    obj = _object(data)
    raw = obj.get("report")
    if not isinstance(raw, list) or len(raw) > REPORT_MAX_SIZE:
        raise ValueError("report: niepoprawna lista")
    report = tuple(_int(v, "report", 0, 255) for v in raw)
    size = _int(obj.get("report_size"), "report_size", 0, REPORT_MAX_SIZE)
    if size != len(report):
        raise ValueError("report_size nie zgadza się z długością raportu")
    return ConflictReport(
        time=_time(obj, now),
        report=report,
        channels=_channels(obj.get("local_channels")),
        deletion_enabled=obj.get("deletion_enabled") is True,
        identity=_identity(obj),
    )


def parse_status(data: Any, now: float | None = None) -> RegistrationStatus:
    obj = _object(data)
    return RegistrationStatus(
        time=_time(obj, now),
        identity=_identity(obj),
        status=_int(obj.get("status"), "status", -128, 127),
        registered=obj.get("registered") is True,
        channels=_channels(obj.get("channels")),
        flags=_int(obj.get("flags"), "flags", -(2**31), 2**31 - 1),
        deletion_enabled=obj.get("deletion_enabled") is True,
    )


@dataclasses.dataclass
class Decision:
    """Wynik oceny raportu konfliktu. `retire` - numery usunięte w SUPLA Cloud do wycofania, `hold` -
    wstrzymać nowe kanały, `messages` - wskazówki dla właściciela (bez działań automatycznych)."""

    kind: str  # "act", "guidance", "stale", "other_config"
    retire: list[int] = dataclasses.field(default_factory=list)
    hold: bool = False
    missing_on_server: list[int] = dataclasses.field(default_factory=list)
    missing_on_device: list[int] = dataclasses.field(default_factory=list)
    invalid_type: list[int] = dataclasses.field(default_factory=list)
    messages: list[str] = dataclasses.field(default_factory=list)


def evaluate_report(report: ConflictReport, lock: ChannelLock | None, not_before: float) -> Decision:
    """Ocena raportu wobec blokady kanałów. `not_before` - czas zapisu bieżącego pliku supla-device.yaml
    (i startu łącznika): starszy raport dotyczy poprzedniej konfiguracji."""
    if report.time < int(not_before):
        return Decision(kind="stale")
    lock = lock or ChannelLock()
    expected = set(lock.channels) - lock.held
    if report.numbers != expected:
        return Decision(
            kind="other_config",
            messages=["Raport konfliktu dotyczy innego zestawu kanałów niż bieżąca konfiguracja - pominięty."],
        )
    decision = Decision(
        kind="guidance",
        missing_on_server=report.missing_on_server,
        missing_on_device=report.missing_on_device,
        invalid_type=report.invalid_type,
    )
    unknown: list[int] = []
    # `registered` dotyczy serwera i tożsamości z `registered_for`; raport od innych (albo bez skrótu, gdy
    # blokada go ma) nie mówi nic o tym, czy ktoś usunął te kanały - tylko wskazówka, bez wycofania.
    same_server = lock.registered_for is None or report.identity == lock.registered_for
    registered = lock.registered if same_server else set()
    if not same_server and lock.registered:
        decision.messages.append(
            "Raport konfliktu przyszedł od innego serwera SUPLA albo dla innej tożsamości bramki niż ta, "
            "dla której łącznik zna przyjęte kanały - nic nie wycofano automatycznie."
        )
    for number in decision.missing_on_server:
        if number in registered:
            decision.retire.append(number)
        elif number in lock.new:
            decision.hold = True
        else:
            unknown.append(number)
    if decision.retire:
        decision.kind = "act"
        decision.messages.append(
            "Usunięte w SUPLA Cloud: " + _list(decision.retire) + " - łącznik wycofuje te numery, urządzenia "
            "zostają sparowane bez kanału."
        )
    elif decision.hold:
        decision.kind = "act"
        decision.messages.append(
            "Serwer SUPLA wstrzymał dopisywanie kanałów po usunięciu kanału - nowe kanały czekają "
            "na pierwszą udaną rejestrację."
        )
    if unknown:
        decision.messages.append(
            "Na serwerze SUPLA brakuje kanałów " + _list(unknown) + ", ale łącznik nie wie, czy serwer "
            "przyjął je kiedykolwiek - nic nie zmieniono automatycznie. Jeżeli usunięto je w SUPLA Cloud, "
            "usuń je też w panelu (Kanały, „Usuń kanał z SUPLA”)."
        )
    for number in decision.missing_on_device:
        if number in lock.retired:
            decision.messages.append(
                f"Kanał {number} usunięto w panelu, a w SUPLA Cloud nadal istnieje. Bramka jest w SUPLA "
                f"offline, dopóki go tam nie usuniesz: SUPLA Cloud, urządzenie, kanał {number} (oznaczony "
                "jako „Konflikt”), „Usuń”."
            )
        else:
            decision.messages.append(
                f"Serwer SUPLA ma kanał {number}, którego bramka nie zna (np. po odtworzeniu starszej "
                f"kopii). Usuń go w SUPLA Cloud (kanał {number}, „Konflikt”, „Usuń”) albo odtwórz kopię "
                "z tym kanałem."
            )
    for number in decision.invalid_type:
        decision.messages.append(
            f"Kanał {number} ma w SUPLA Cloud inny typ niż w bramce. Usuń go w SUPLA Cloud (kanał {number}, "
            "„Konflikt”, „Usuń”) - łącznik wycofa ten numer, a urządzenie dodasz ponownie pod nowym numerem."
        )
    return decision


def _list(numbers: list[int]) -> str:
    return ", ".join(str(n) for n in numbers)


class SuplaStatusWatcher:
    """Śledzi oba pliki w katalogu konfiguracji SUPLA; `poll()` zwraca tylko nowe wpisy."""

    def __init__(self, directory: Path | None, started_at: float | None = None):
        self.directory = directory
        self.started_at = time.time() if started_at is None else started_at
        self._seen: dict[str, tuple[int, int, int]] = {}
        # Kolejność zapisu obu plików (czas z pliku ma rozdzielczość sekundy): (czas, mtime_ns pliku).
        self._order: dict[str, tuple[int, int]] = {}
        self.status: RegistrationStatus | None = None
        self.report: ConflictReport | None = None
        self.decision: Decision | None = None
        self.errors: dict[str, str] = {}

    def _read(self, name: str) -> bytes | None:
        if self.directory is None:
            return None
        path = self.directory / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            self._seen.pop(name, None)
            return None
        except OSError as err:
            self.errors[name] = str(err)
            return None
        key = (info.st_mtime_ns, info.st_size, info.st_ino)
        if self._seen.get(name) == key:
            return None
        self._seen[name] = key
        try:
            return read_limited(path)
        except ValueError as err:
            self._error(name, str(err))
            return None

    def _error(self, name: str, message: str) -> None:
        if self.errors.get(name) != message:
            log.warning("supla: pominięto %s: %s", name, message)
        self.errors[name] = message

    def poll(self) -> tuple[RegistrationStatus | None, ConflictReport | None]:
        new_status = new_report = None
        data = self._read(STATUS_FILE_NAME)
        if data is not None:
            try:
                new_status = parse_status(data)
                self.status = new_status
                self._order[STATUS_FILE_NAME] = (new_status.time, self._seen.get(STATUS_FILE_NAME, (0,))[0])
                self.errors.pop(STATUS_FILE_NAME, None)
            except ValueError as err:
                self._error(STATUS_FILE_NAME, str(err))
        data = self._read(REPORT_FILE_NAME)
        if data is not None:
            try:
                new_report = parse_report(data)
                self.report = new_report
                self._order[REPORT_FILE_NAME] = (new_report.time, self._seen.get(REPORT_FILE_NAME, (0,))[0])
                self.errors.pop(REPORT_FILE_NAME, None)
            except ValueError as err:
                self._error(REPORT_FILE_NAME, str(err))
        return new_status, new_report

    def conflict_active(self) -> bool:
        """Raport nowszy niż ostatnia udana rejestracja (i z tego uruchomienia łącznika)."""
        if self.report is None or self.report.time < int(self.started_at):
            return False
        if self.status is not None and self.status.registered and (
            self._order.get(STATUS_FILE_NAME, (0, 0)) >= self._order.get(REPORT_FILE_NAME, (0, 0))
        ):
            return False
        return True

    def view(self, lock: ChannelLock | None) -> dict[str, Any]:
        """Stan dla panelu (zakładki Kanały i System)."""
        status = self.status
        result: dict[str, Any] = {
            "available": status is not None,
            "registered": bool(status and status.registered and status.status == STATUS_REGISTERED),
            "status": status.status if status else None,
            "status_text": status.text if status else None,
            "status_time": status.time if status else None,
            "deletion_enabled": bool(status and status.deletion_enabled),
            "flags_sent": bool(status and status.flags & 0x3000 == 0x3000),
            "conflict": None,
            "retired": [],
            "awaiting_cloud": [],
            "held": [],
            "errors": sorted(self.errors.values()),
        }
        if self.conflict_active() and self.report is not None:
            decision = evaluate_report(self.report, lock, 0)
            if decision.kind == "other_config":
                # Raport sprzed zmiany konfiguracji (np. łącznik właśnie wycofał numer) - czekamy na nowy.
                decision.messages = ["Bramka ma nową konfigurację kanałów i czeka na odpowiedź serwera SUPLA."]
            result["conflict"] = {
                "time": self.report.time,
                "missing_on_server": self.report.missing_on_server,
                "missing_on_device": self.report.missing_on_device,
                "invalid_type": self.report.invalid_type,
                "messages": decision.messages,
            }
        if lock is not None:
            result["retired"] = [
                {
                    "number": number,
                    "name": entry.get("name", ""),
                    "type": entry.get("type", ""),
                    "time": entry.get("time"),
                    "reason": entry.get("reason"),
                    "awaiting_cloud": number in lock.awaiting_cloud,
                }
                for number, entry in sorted(lock.retired.items())
            ]
            result["awaiting_cloud"] = sorted(lock.awaiting_cloud)
            result["held"] = sorted(lock.held)
        return result

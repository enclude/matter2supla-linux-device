# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Historia liczników energii do wykresów panelu (SQLite w katalogu danych łącznika).

Co SAMPLE_SEC łącznik odczytuje bieżące pomiary każdego kanału licznika (`meter`) i dopisuje je
do kubełka minutowego w pamięci. Na dysk trafiają co FLUSH_SEC, jedną transakcją - w spoczynku
łącznik prawie nie zapisuje na nośnik. Historia należy do kanału SUPLA, nie do węzła Matter:
po zamianie urządzenia pod kanałem wykresy trwają dalej.

Tabele (czas: sekundy UTC; moc w W, energia w Wh):
  minute  (channel, ts)  - kubełki minutowe: suma i liczba próbek mocy, moc maksymalna, napięcie
                           i prąd (ostatnie), energia pobrana w tej minucie, stan licznika urządzenia;
                           trzymane RAW_KEEP_DAYS dni
  hourly  (channel, ts)  - to samo co godzinę (początek godziny UTC); HOURLY_KEEP_DAYS dni
  daily   (channel, day) - to samo na dzień lokalny (YYYY-MM-DD w strefie hosta); bez limitu
  counter (channel)      - ostatni zapisany stan licznika urządzenia i jego źródło (węzeł/endpoint)
  dtsu_margin (channel)  - pozostały margines skokowego rejestru DTSU

Pobór i moc DTSU zapisujemy pod numerem kanału. Oddawanie dostaje osobny klucz wewnętrzny
(od -2 w dół), objęty tą samą transakcją, retencją i kopią zapasową.

Energia jest liczona z przyrostów licznika urządzenia (`energy`, kWh narastająco), nie z mocy:
- licznik, który się cofnął (urządzenie bez zasilania, reset, ponowne parowanie), liczy od zera,
- zmiana urządzenia pod kanałem (inne źródło) zaczyna od nowej wartości odniesienia, bez przyrostu,
- przyrost niemożliwy fizycznie (powyżej MAX_POWER_W przez cały czas od poprzedniego odczytu) jest
  pomijany jako błędny odczyt,
- przyrost po dłuższej przerwie (łącznik wyłączony, urządzenie niedostępne) jest rozkładany równo
  na godziny przerwy, bez mocy - sumy dzienne zgadzają się z licznikiem, a wykres mocy ma dziurę.
Stan licznika jest zapisywany razem z kubełkami, więc energia z kubełków utraconych przy awarii
wraca przy następnym odczycie jako przyrost po przerwie.

DTSU ma osobny filtr dla każdego kierunku z marginesem jednego kroku rejestru. Większe
cofnięcie i skok ponad limit ustalają nową wartość odniesienia bez doliczania energii.

Wątki: pętla asyncio łącznika (odczyty co SAMPLE_SEC, stan dla panelu) nigdy nie czeka na SQLite.
`_lock` chroni tylko dane w pamięci i jest trzymany krótko; `_db_lock` chroni połączenie z bazą i trzymają
go wyłącznie zapis (`flush`, `prune`, w wątku roboczym) i wykresy (`view`, w wątku przez asyncio.to_thread).
Kolejność: najpierw `_db_lock`, potem `_lock`. `summary()` (stan panelu co 2 s) nie wykonuje SQL - sumy
dzienne z bazy dla bieżącego miesiąca są w pamięci i odświeżane po każdym zapisie.
"""

from __future__ import annotations

import calendar
import dataclasses
import datetime as dt
import logging
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from .dtsu import Reading

log = logging.getLogger(__name__)

DB_NAME = "energy.db"
SAMPLE_SEC = 10            # odczyt bieżących pomiarów
FLUSH_SEC = 900            # zapis na dysk najwyżej co tyle (dane bieżące panel dostaje z pamięci)
PRUNE_SEC = 6 * 3600       # usuwanie przeterminowanych wierszy
PRUNE_CHUNK = 2000         # tyle wierszy na jedno polecenie DELETE (krótkie blokady bazy)
RAW_KEEP_DAYS = 10         # kubełki minutowe (wykres mocy co 5 minut)
HOURLY_KEEP_DAYS = 731     # energia i moc co godzinę
MAX_POWER_W = 25_000.0     # więcej przez cały czas od poprzedniego odczytu = błędny odczyt licznika
DTSU_STEP_KWH = 0.15       # maksymalny margines skokowego rejestru DTSU (osobno dla obu kierunków)
BACKWARD_TOLERANCE_KWH = 0.002  # drobne cofnięcie licznika (zaokrąglenia) nie jest resetem
GAP_SPREAD_SEC = 900       # dłuższa przerwa między odczytami licznika: przyrost rozkładany na godziny
MAX_SPREAD_DAYS = 31       # dłuższej przerwy nie rozkładamy (przyrost w bieżącej minucie)
POWER_STEP_SEC = 300       # wykres mocy: średnia co 5 minut
SCHEMA_VERSION = 2

VIEWS = ("24h", "day", "month", "year")
_MONTHS = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS minute (
  channel INTEGER NOT NULL, ts INTEGER NOT NULL, p_sum REAL NOT NULL DEFAULT 0, p_n INTEGER NOT NULL DEFAULT 0,
  p_max REAL, voltage REAL, current REAL, energy_wh REAL NOT NULL DEFAULT 0, counter_kwh REAL,
  PRIMARY KEY (channel, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hourly (
  channel INTEGER NOT NULL, ts INTEGER NOT NULL, p_sum REAL NOT NULL DEFAULT 0, p_n INTEGER NOT NULL DEFAULT 0,
  p_max REAL, energy_wh REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (channel, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily (
  channel INTEGER NOT NULL, day TEXT NOT NULL, p_sum REAL NOT NULL DEFAULT 0, p_n INTEGER NOT NULL DEFAULT 0,
  p_max REAL, energy_wh REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (channel, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS counter (
  channel INTEGER PRIMARY KEY, source TEXT NOT NULL, kwh REAL NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS dtsu_margin (
  channel INTEGER PRIMARY KEY, kwh REAL NOT NULL);
"""

# Dopisanie kubełka do istniejącego wiersza (kubełek zapisany częściowo, np. przed restartem).
_ADD = """
  p_sum = p_sum + excluded.p_sum, p_n = p_n + excluded.p_n,
  p_max = CASE WHEN p_max IS NULL THEN excluded.p_max WHEN excluded.p_max IS NULL THEN p_max
               ELSE max(p_max, excluded.p_max) END,
  energy_wh = energy_wh + excluded.energy_wh"""


def _export_key(channel: int) -> int:
    # -1 jest zarezerwowane dla urządzeń bez kanału.
    return -2 - channel


def local_zone() -> dt.tzinfo:
    """Strefa czasowa hosta (zmienna TZ z docker-compose.yml), z zapasem na strefę systemu."""
    name = os.environ.get("TZ", "").lstrip(":")
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            log.warning("energia: nieznana strefa czasowa TZ=%s - używam strefy systemu", name)
    try:
        return ZoneInfo("localtime")
    except (ZoneInfoNotFoundError, ValueError):
        return dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


def zone_name(zone: dt.tzinfo) -> str | None:
    """Nazwa strefy IANA dla przeglądarki (podpisy osi w czasie łącznika) albo None, gdy nieznana."""
    key = getattr(zone, "key", None)
    if key == "localtime":
        try:
            target = os.readlink("/etc/localtime")
            key = target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else None
        except OSError:
            key = None
    return key if key and key != "localtime" else None


@dataclass
class Bucket:
    """Kubełek minutowy w pamięci (jeszcze niezapisany)."""

    p_sum: float = 0.0
    p_n: int = 0
    p_max: float | None = None
    voltage: float | None = None
    current: float | None = None
    energy_wh: float = 0.0
    counter_kwh: float | None = None

    def add_power(self, power: float) -> None:
        self.p_sum += power
        self.p_n += 1
        self.p_max = power if self.p_max is None else max(self.p_max, power)


@dataclass
class Counter:
    source: str
    kwh: float
    ts: float
    margin_kwh: float | None = None


@dataclass
class ViewRow:
    p_sum: float = 0.0
    p_n: int = 0
    p_max: float | None = None
    wh: float = 0.0
    export_wh: float = 0.0

    def add(self, export: bool, p_sum: float, p_n: int, p_max: float | None, wh: float) -> None:
        if export:
            self.export_wh += wh
            return
        self.wh += wh
        self.p_sum += p_sum
        self.p_n += p_n
        if p_max is not None:
            self.p_max = p_max if self.p_max is None else max(self.p_max, p_max)


class EnergyStore:
    """Zapis i odczyt historii liczników. Bezpieczne wątkowo (zapis i wykresy idą przez asyncio.to_thread)."""

    def __init__(
        self,
        path: Path | None,
        zone: dt.tzinfo | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.zone = zone or local_zone()
        self._clock = clock
        self._lock = threading.RLock()     # dane w pamięci (krótko; także z pętli asyncio)
        self._db_lock = threading.RLock()  # połączenie SQLite (tylko wątki robocze)
        self.path: Path | None = None
        self.error: str | None = None
        self._db = self._open(path)
        self._pending: dict[tuple[int, int], Bucket] = {}
        self._flushing: dict[tuple[int, int], Bucket] = {}  # kubełki w trakcie zapisu (widoczne dla odczytów)
        self._counters: dict[int, Counter] = {}
        self._dirty_counters: set[int] = set()
        self._dtsu_reset: set[int] = set()
        self._db_days: dict[int, dict[str, float]] = {}     # kanał -> dzień -> energia z bazy (bieżący miesiąc)
        self._last_flush = clock()
        self._last_prune = 0.0
        self._warned: set[tuple[int, str]] = set()
        for channel, source, kwh, ts, margin in self._db.execute(
            "SELECT counter.channel, source, counter.kwh, ts, dtsu_margin.kwh "
            "FROM counter LEFT JOIN dtsu_margin USING (channel)"
        ):
            self._counters[channel] = Counter(source, kwh, ts, margin)
        loaded = self._month_days(None, clock())
        self._db_days_ok = loaded is not None
        self._db_days = loaded or {}

    # --- baza ------------------------------------------------------------------

    def _open(self, path: Path | None) -> sqlite3.Connection:
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
                self._init(db)
                self.path = path
                return db
            except (OSError, sqlite3.Error) as err:
                # Najczęściej: katalog data/bridge utworzył Docker jako root (brak `chown 1000:1000`).
                self.error = f"{path.parent}: {err}"
                log.warning(
                    "energia: nie można zapisywać historii w %s (%s) - historia tylko w pamięci, do restartu",
                    path, err,
                )
        db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self._init(db)
        return db

    @staticmethod
    def _init(db: sqlite3.Connection) -> None:
        db.executescript(_SCHEMA)
        db.execute(
            "INSERT INTO meta (key, value) VALUES ('schema', ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value WHERE CAST(value AS INTEGER) < ?",
            (str(SCHEMA_VERSION), SCHEMA_VERSION),
        )

    @property
    def persistent(self) -> bool:
        return self.path is not None

    def close(self) -> None:
        with self._db_lock:
            try:
                self.flush()
            finally:
                self._db.close()

    def backup(self, target: Path) -> None:
        """Spójna kopia bazy (API kopii SQLite) - dla host/backup.sh, gdy łącznik działa."""
        with self._db_lock:
            out = sqlite3.connect(target)
            try:
                self._db.backup(out)
            finally:
                out.close()

    # --- zapis -----------------------------------------------------------------

    def _bucket(self, channel: int, ts: float) -> Bucket:
        key = (channel, int(ts // 60) * 60)
        bucket = self._pending.get(key)
        if bucket is None:
            bucket = self._pending[key] = Bucket()
        return bucket

    def sample(self, channel: int, source: str, values: dict[str, float] | None, now: float | None = None) -> None:
        """Bieżące pomiary kanału (jednostki SUPLA: W, V, A, kWh) albo None, gdy licznik niedostępny."""
        if not values:
            return
        now = self._clock() if now is None else now
        with self._lock:
            power = values.get("power")
            bucket = None
            if isinstance(power, (int, float)) and math.isfinite(power):
                bucket = self._bucket(channel, now)
                bucket.add_power(float(power))
            for key in ("voltage", "current"):
                value = values.get(key)
                if isinstance(value, (int, float)) and math.isfinite(value):
                    bucket = bucket or self._bucket(channel, now)
                    setattr(bucket, key, float(value))
            energy = values.get("energy")
            if isinstance(energy, (int, float)) and math.isfinite(energy) and energy >= 0:
                self._count(channel, source, float(energy), now)

    def sample_dtsu(self, channel: int, source: str, reading: Reading | None, now: float | None = None) -> None:
        """Łączna moc i dwa rejestry całego DTSU z jednej sprawdzonej próbki."""
        if reading is None or channel < 0:
            return
        now = self._clock() if now is None else now
        with self._lock:
            self._bucket(channel, now).add_power(reading.power)
            self._count_dtsu(channel, channel, source, reading.import_kwh, now, "pobór")
            self._count_dtsu(channel, _export_key(channel), source, reading.export_kwh, now, "oddawanie")

    def _count_dtsu(self, channel: int, key: int, source: str, kwh: float, now: float, direction: str) -> None:
        base = self._counters.get(key)
        self._dirty_counters.add(key)
        bucket = self._bucket(key, now)
        bucket.counter_kwh = kwh
        if base is None or base.source != source or base.margin_kwh is None:
            self._dtsu_reset.discard(key)
            self._counters[key] = Counter(source, kwh, now, DTSU_STEP_KWH)
            return

        # Cofnięcie zegara hosta nie odbudowuje marginesu po kolejnej próbce.
        ts = max(now, base.ts)
        elapsed = ts - base.ts
        limit = base.margin_kwh + MAX_POWER_W * elapsed / 3_600_000
        delta = kwh - base.kwh
        # Jeden zaniżony odczyt i powrót do poprzedniego stanu nie są zużyciem.
        # Dopiero dwa kolejne odczyty poniżej bazy potwierdzają reset rejestru.
        if delta < -BACKWARD_TOLERANCE_KWH and key not in self._dtsu_reset:
            self._dtsu_reset.add(key)
            return
        self._dtsu_reset.discard(key)
        if delta < 0:
            if -delta <= BACKWARD_TOLERANCE_KWH:
                kwh = base.kwh
            else:
                self._warn(key, "reset", "energia: DTSU kanału %d (%s) cofnął rejestr", channel, direction)
            delta = 0.0
        elif delta > limit + max(math.ulp(kwh), math.ulp(base.kwh)):
            self._warn(key, "jump", "energia: niemożliwy przyrost DTSU kanału %d (%s) - pomijam", channel, direction)
            delta = 0.0

        self._counters[key] = Counter(source, kwh, ts, min(DTSU_STEP_KWH, max(0.0, limit - delta)))
        self._add_energy(key, bucket, delta, base.ts, now, elapsed)

    def _count(self, channel: int, source: str, kwh: float, now: float) -> None:
        base = self._counters.get(channel)
        self._dirty_counters.add(channel)
        bucket = self._bucket(channel, now)
        bucket.counter_kwh = kwh
        if base is None or base.source != source:
            # Pierwszy odczyt albo inne urządzenie pod kanałem: nowa wartość odniesienia, bez przyrostu.
            self._counters[channel] = Counter(source, kwh, now)
            return
        elapsed = max(0.0, now - base.ts)
        limit = MAX_POWER_W * elapsed / 3_600_000 + 0.01
        delta = kwh - base.kwh
        if delta < 0:
            if -delta <= BACKWARD_TOLERANCE_KWH:
                base.ts = now  # zaokrąglenie w urządzeniu: wartość odniesienia zostaje
                return
            # Licznik liczy od nowa: energia od jego zera.
            self._warn(channel, "reset", "energia: licznik kanału %d cofnął się (%.3f -> %.3f kWh) - liczę od zera",
                       channel, base.kwh, kwh)
            delta = kwh if kwh <= limit else 0.0
        elif delta > limit:
            self._warn(channel, "jump", "energia: niemożliwy przyrost licznika kanału %d (%.3f -> %.3f kWh) - pomijam",
                       channel, base.kwh, kwh)
            delta = 0.0
        self._counters[channel] = Counter(source, kwh, now)
        self._add_energy(channel, bucket, delta, base.ts, now, elapsed)

    def _add_energy(self, key: int, bucket: Bucket, delta: float, start: float, now: float, elapsed: float) -> None:
        if delta <= 0:
            return
        wh = delta * 1000
        if elapsed > GAP_SPREAD_SEC and elapsed <= MAX_SPREAD_DAYS * 86400:
            self._spread(key, start, now, wh)
        else:
            bucket.energy_wh += wh

    def _spread(self, channel: int, start: float, end: float, wh: float) -> None:
        """Przyrost po przerwie: równo na kolejne godziny przerwy (kubełek w ostatniej minucie każdego kawałka,
        więc ostatni kawałek trafia do bieżącej minuty)."""
        total = end - start
        edge = start
        while edge < end:
            nxt = min(end, (math.floor(edge / 3600) + 1) * 3600)
            self._bucket(channel, max(edge, nxt - 1)).energy_wh += wh * (nxt - edge) / total
            edge = nxt

    def _warn(self, channel: int, kind: str, message: str, *args: Any) -> None:
        # Raz na kanał i rodzaj zdarzenia w danym uruchomieniu, żeby nie zalać dziennika.
        if (channel, kind) in self._warned:
            return
        self._warned.add((channel, kind))
        log.warning(message, *args)

    def due(self, now: float | None = None) -> bool:
        now = self._clock() if now is None else now
        return bool(self._pending or self._dirty_counters) and now - self._last_flush >= FLUSH_SEC

    def flush(self, now: float | None = None) -> int:
        """Zapisuje kubełki z pamięci jedną transakcją; zwraca liczbę zapisanych kubełków. Wołane w wątku
        roboczym: pamięć jest blokowana tylko na chwilę przejęcia kubełków, a odczyty z pętli asyncio
        (`sample`, `summary`) w trakcie transakcji nie czekają."""
        now = self._clock() if now is None else now
        with self._db_lock:
            written = self._flush(now)
        # Poza blokadą zapisu: prune bierze ją osobno dla każdej porcji, więc wykresy wchodzą między porcje.
        if written >= 0 and now - self._last_prune >= PRUNE_SEC:
            self.prune(now)
        return max(written, 0)

    def _flush(self, now: float) -> int:
        with self._lock:
            pending, self._pending = self._pending, {}
            dirty, self._dirty_counters = self._dirty_counters, set()
            self._last_flush = now
            if not pending and not dirty:
                return 0
            self._flushing = pending
            counters = [(c, self._counters[c].source, self._counters[c].kwh, self._counters[c].ts,
                         self._counters[c].margin_kwh) for c in dirty if c in self._counters]
        # Obliczenia i transakcja bez blokady pamięci.
        minute_rows, hourly, daily = [], {}, {}
        for (channel, ts), b in pending.items():
            minute_rows.append((channel, ts, b.p_sum, b.p_n, b.p_max, b.voltage, b.current, b.energy_wh, b.counter_kwh))
            for table, key in ((hourly, (channel, ts // 3600 * 3600)), (daily, (channel, self.day_of(ts)))):
                agg = table.setdefault(key, Bucket())
                agg.p_sum += b.p_sum
                agg.p_n += b.p_n
                agg.energy_wh += b.energy_wh
                if b.p_max is not None:
                    agg.p_max = b.p_max if agg.p_max is None else max(agg.p_max, b.p_max)
        try:
            self._db.execute("BEGIN")
            self._db.executemany(
                "INSERT INTO minute (channel, ts, p_sum, p_n, p_max, voltage, current, energy_wh, counter_kwh) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (channel, ts) DO UPDATE SET" + _ADD + ","
                " voltage = coalesce(excluded.voltage, voltage), current = coalesce(excluded.current, current),"
                " counter_kwh = coalesce(excluded.counter_kwh, counter_kwh)",
                minute_rows,
            )
            for table, key_column, rows in (("hourly", "ts", hourly), ("daily", "day", daily)):
                self._db.executemany(
                    f"INSERT INTO {table} (channel, {key_column}, p_sum, p_n, p_max, energy_wh) VALUES (?, ?, ?, ?, ?, ?) "
                    f"ON CONFLICT (channel, {key_column}) DO UPDATE SET" + _ADD,
                    [(c, k, b.p_sum, b.p_n, b.p_max, b.energy_wh) for (c, k), b in rows.items()],
                )
            self._db.executemany(
                "INSERT OR REPLACE INTO counter (channel, source, kwh, ts) VALUES (?, ?, ?, ?)",
                [row[:4] for row in counters],
            )
            margins = [(c, margin) for c, _, _, _, margin in counters if margin is not None]
            if margins:
                self._db.executemany("INSERT OR REPLACE INTO dtsu_margin (channel, kwh) VALUES (?, ?)", margins)
            self._db.execute("COMMIT")
        except sqlite3.Error as err:
            try:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
            except sqlite3.Error as rollback_err:   # dane i tak wracają do pamięci poniżej
                log.warning("energia: wycofanie transakcji nie powiodło się: %s", rollback_err)
            # Dane wracają do pamięci - spróbujemy przy następnym zapisie.
            with self._lock:
                self._flushing = {}
                for key, bucket in pending.items():
                    self._merge_back(key, bucket)
                self._dirty_counters |= dirty
            if self.error is None:
                log.warning("energia: zapis historii nie powiódł się: %s", err)
            self.error = str(err)
            return -1
        # Sumy dzienne z bazy: przyrost o zapisane kubełki (bez SQL); po nieudanym odczycie przy starcie - od nowa.
        reload = None if self._db_days_ok else self._month_days(None, now)
        first = self._local(now).date().replace(day=1).isoformat()
        with self._lock:  # sumy z bazy i koniec „w trakcie zapisu” razem - odczyt nie liczy kubełka dwa razy
            if reload is not None:
                self._db_days, self._db_days_ok = reload, True
            else:
                for (channel, ts), bucket in pending.items():
                    days = self._db_days.setdefault(channel, {})
                    day = self.day_of(ts)
                    days[day] = days.get(day, 0.0) + bucket.energy_wh
                for days in self._db_days.values():
                    for day in [d for d in days if d < first]:
                        del days[day]
            self._flushing = {}
        return len(pending)

    def _month_days(self, channels: set[int] | None, now: float) -> dict[int, dict[str, float]] | None:
        """Energia dzienna z bazy od początku bieżącego miesiąca (dla `summary` bez SQL w pętli asyncio)."""
        first = self._local(now).date().replace(day=1).isoformat()
        out: dict[int, dict[str, float]] = {c: {} for c in channels or ()}
        query = "SELECT channel, day, energy_wh FROM daily WHERE day >= ?"
        args: tuple[Any, ...] = (first,)
        if channels is not None:
            if not channels:
                return out
            query += f" AND channel IN ({','.join('?' * len(channels))})"
            args += tuple(sorted(channels))
        try:
            for channel, day, wh in self._db.execute(query, args):
                out.setdefault(channel, {})[day] = wh or 0.0
        except sqlite3.Error as err:
            log.warning("energia: odczyt sum dziennych nie powiódł się: %s", err)
            return None   # sumy nie są zerowane - kolejny zapis spróbuje odczytać je ponownie
        return out

    def _merge_back(self, key: tuple[int, int], old: Bucket) -> None:
        current = self._pending.get(key)
        if current is None:
            self._pending[key] = old
            return
        current.p_sum += old.p_sum
        current.p_n += old.p_n
        current.energy_wh += old.energy_wh
        if old.p_max is not None:
            current.p_max = old.p_max if current.p_max is None else max(current.p_max, old.p_max)
        current.voltage = current.voltage if current.voltage is not None else old.voltage
        current.current = current.current if current.current is not None else old.current
        current.counter_kwh = current.counter_kwh if current.counter_kwh is not None else old.counter_kwh

    def prune(self, now: float | None = None) -> None:
        """Usuwa przeterminowane wiersze kanał po kanale po kluczu (channel, ts), porcjami po PRUNE_CHUNK -
        bez przeglądania całej tabeli i bez długiej blokady bazy (między porcjami mogą wejść wykresy)."""
        now = self._clock() if now is None else now
        self._last_prune = now
        for table, keep in (("minute", RAW_KEEP_DAYS), ("hourly", HOURLY_KEEP_DAYS)):
            limit = int(now - keep * 86400)
            with self._db_lock:
                # Kolejne klucze kanałów (także oddawanie DTSU) przez indeks klucza głównego.
                channels = [row[0] for row in self._db.execute(
                    f"WITH RECURSIVE c(ch) AS (SELECT min(channel) FROM {table} UNION ALL "
                    f"SELECT (SELECT min(channel) FROM {table} WHERE channel > c.ch) FROM c WHERE c.ch IS NOT NULL) "
                    "SELECT ch FROM c WHERE ch IS NOT NULL")]
            for channel in channels:
                while True:
                    with self._db_lock:
                        cursor = self._db.execute(
                            f"DELETE FROM {table} WHERE channel = ? AND ts IN "
                            f"(SELECT ts FROM {table} WHERE channel = ? AND ts < ? ORDER BY ts LIMIT ?)",
                            (channel, channel, limit, PRUNE_CHUNK))
                    if cursor.rowcount < PRUNE_CHUNK:
                        break

    # --- czas lokalny -----------------------------------------------------------

    def day_of(self, ts: float) -> str:
        return dt.datetime.fromtimestamp(ts, self.zone).date().isoformat()

    def _midnight(self, day: dt.date) -> int:
        return int(dt.datetime(day.year, day.month, day.day, tzinfo=self.zone).timestamp())

    def _local(self, ts: float) -> dt.datetime:
        return dt.datetime.fromtimestamp(ts, self.zone)

    # --- odczyt ---------------------------------------------------------------

    def _grouped(
        self, keys: tuple[int, int | None], table: str, start: int, end: int, step: int,
        pending: list[tuple[int, int, Bucket]],
    ) -> dict[int, ViewRow]:
        """Moc i energia w przedziałach `step` sekund (tabela + pamięć)."""
        out: dict[int, ViewRow] = {}
        _, export_key = keys
        for channel, ts, p_sum, p_n, p_max, wh in self._db.execute(
            f"SELECT channel, ts, p_sum, p_n, p_max, energy_wh FROM {table} "
            "WHERE channel IN (?, ?) AND ts >= ? AND ts < ?",
            (*keys, start, end),
        ):
            row = out.setdefault(start + (ts - start) // step * step, ViewRow())
            row.add(channel == export_key, p_sum, p_n, p_max, wh)
        for channel, ts, bucket in pending:
            if channel in keys and start <= ts < end:
                row = out.setdefault(start + (ts - start) // step * step, ViewRow())
                row.add(channel == export_key, bucket.p_sum, bucket.p_n, bucket.p_max, bucket.energy_wh)
        return out

    def _days(
        self, keys: tuple[int, int | None], first: str, last: str, pending: list[tuple[int, int, Bucket]],
    ) -> dict[str, ViewRow]:
        """Wiersze dzienne (włącznie z danymi z pamięci) dla dni first..last (YYYY-MM-DD)."""
        out: dict[str, ViewRow] = {}
        _, export_key = keys
        for channel, day, p_sum, p_n, p_max, wh in self._db.execute(
            "SELECT channel, day, p_sum, p_n, p_max, energy_wh FROM daily "
            "WHERE channel IN (?, ?) AND day >= ? AND day <= ?",
            (*keys, first, last),
        ):
            row = out.setdefault(day, ViewRow())
            row.add(channel == export_key, p_sum, p_n, p_max, wh)
        for channel, ts, bucket in pending:
            day = self.day_of(ts)
            if first <= day <= last:
                row = out.setdefault(day, ViewRow())
                row.add(channel == export_key, bucket.p_sum, bucket.p_n, bucket.p_max, bucket.energy_wh)
        return out

    def _power(
        self, channel: int, start: int, end: int, now: float, pending: list[tuple[int, int, Bucket]],
    ) -> dict[str, Any]:
        """Średnia i maksymalna moc: co 5 minut z kubełków minutowych, a gdy już ich nie ma - co godzinę."""
        if start >= now - RAW_KEEP_DAYS * 86400 + 3600:
            table, step = "minute", POWER_STEP_SEC
        else:
            table, step = "hourly", 3600
        rows = self._grouped((channel, None), table, start, end, step, pending)
        points = [
            [ts, round(row.p_sum / row.p_n, 2), None if row.p_max is None else round(row.p_max, 2)]
            for ts, row in sorted(rows.items()) if row.p_n > 0
        ]
        return {"step": step, "points": points}

    def _summary(self, channel: int, first: str, today: str) -> tuple[float, float, float | None]:
        days = {d: wh for d, wh in self._db_days.get(channel, {}).items() if first <= d <= today}
        for source in (self._flushing, self._pending):
            for (c, ts), bucket in source.items():
                if c == channel and bucket.energy_wh:
                    day = self.day_of(ts)
                    if first <= day <= today:
                        days[day] = days.get(day, 0.0) + bucket.energy_wh
        counter = self._counters.get(channel)
        return round(days.get(today, 0.0), 3), round(sum(days.values()), 3), None if counter is None else counter.kwh

    def summary(self, channel: int, now: float | None = None, *, bidirectional: bool = False) -> dict[str, Any]:
        """Energia dziś i w tym miesiącu (Wh) oraz ostatni stan licznika urządzenia. Bez SQL - wołane z pętli
        asyncio przy każdym odświeżeniu panelu; nie czeka na zapis bazy."""
        now = self._clock() if now is None else now
        today = self._local(now).date()
        today_key, first = today.isoformat(), today.replace(day=1).isoformat()
        with self._lock:
            today_wh, month_wh, counter = self._summary(channel, first, today_key)
            summary = {"today_wh": today_wh, "month_wh": month_wh, "counter_kwh": counter}
            if bidirectional:
                today_export, month_export, counter_export = self._summary(_export_key(channel), first, today_key)
                summary.update(today_export_wh=today_export, month_export_wh=month_export, counter_export_kwh=counter_export)
            return summary

    def view(
        self, channel: int, view: str = "24h", anchor: str | None = None, now: float | None = None,
        *, bidirectional: bool = False,
    ) -> dict[str, Any]:
        """Dane jednego wykresu: moc w czasie (24h, dzień) i słupki energii (godziny, dni albo miesiące)."""
        if view not in VIEWS:
            raise ValueError(f"widok: {', '.join(VIEWS)}")
        now = self._clock() if now is None else now
        with self._db_lock:  # w wątku (asyncio.to_thread); spójnie z zapisem: baza i pamięć z tej samej chwili
            return self._view(channel, view, anchor, now, bidirectional)

    def _view(self, channel: int, view: str, anchor: str | None, now: float, bidirectional: bool) -> dict[str, Any]:
        keys = (channel, _export_key(channel) if bidirectional else None)
        with self._lock:
            pending = [(c, ts, dataclasses.replace(b)) for (c, ts), b in self._pending.items() if c in keys]
        today = self._local(now).date()
        prev = nxt = None
        slots: list[dict[str, Any]] = []
        power = None
        total_day = None
        if view == "24h":
            end_hour = int(now // 3600 * 3600) + 3600
            start = end_hour - 24 * 3600
            power = self._power(channel, int(now - 24 * 3600) // POWER_STEP_SEC * POWER_STEP_SEC, int(now) + 1, now, pending)
            rows = self._grouped(keys, "hourly", start, end_hour, 3600, pending)
            for ts in range(start, end_hour, 3600):
                slots.append(self._hour_slot(ts, rows.get(ts), now, bidirectional))
            end = end_hour
        elif view == "day":
            day = dt.date.fromisoformat(anchor) if anchor else today
            start, end = self._midnight(day), self._midnight(day + dt.timedelta(days=1))
            power = self._power(channel, start, end, now, pending)
            rows = self._grouped(keys, "hourly", start, end, 3600, pending)
            for ts in range(start, end, 3600):
                slots.append(self._hour_slot(ts, rows.get(ts), now, bidirectional))
            prev, nxt = (day - dt.timedelta(days=1)).isoformat(), (day + dt.timedelta(days=1)).isoformat()
            # Suma dnia z tabeli dziennej: zostaje także po usunięciu danych godzinowych.
            total_day = self._days(keys, day.isoformat(), day.isoformat(), pending).get(day.isoformat())
        elif view == "month":
            first = dt.date.fromisoformat(anchor + "-01") if anchor else today.replace(day=1)
            count = calendar.monthrange(first.year, first.month)[1]
            last = first.replace(day=count)
            rows_d = self._days(keys, first.isoformat(), last.isoformat(), pending)
            for i in range(count):
                day = first + dt.timedelta(days=i)
                slots.append(self._day_slot(day, rows_d.get(day.isoformat()), today, bidirectional))
            start, end = self._midnight(first), self._midnight(last + dt.timedelta(days=1))
            prev = (first - dt.timedelta(days=1)).strftime("%Y-%m")
            nxt = (last + dt.timedelta(days=1)).strftime("%Y-%m")
        else:  # year
            year = int(anchor) if anchor else today.year
            rows_d = self._days(keys, f"{year}-01-01", f"{year}-12-31", pending)
            for month in range(1, 13):
                prefix = f"{year}-{month:02d}"
                items = [r for d, r in rows_d.items() if d.startswith(prefix)]
                first = dt.date(year, month, 1)
                future = first > today
                slot = {
                    "t": self._midnight(first),
                    "label": _MONTHS[month - 1],
                    "title": f"{_MONTHS[month - 1]} {year}",
                    "wh": None if future or not items else round(sum(row.wh for row in items), 3),
                    "max_w": max((row.p_max for row in items if row.p_max is not None), default=None),
                }
                if bidirectional:
                    slot["export_wh"] = None if future or not items else round(sum(row.export_wh for row in items), 3)
                slots.append(slot)
            start, end = self._midnight(dt.date(year, 1, 1)), self._midnight(dt.date(year + 1, 1, 1))
            prev, nxt = str(year - 1), str(year + 1)
        if end > now:
            nxt = None  # widok obejmuje teraz - dalej jest tylko przyszłość
        total = total_day.wh if total_day is not None else sum(s["wh"] or 0.0 for s in slots)
        db_days = [
            self._db.execute("SELECT min(day) FROM daily WHERE channel = ?", (key,)).fetchone()[0]
            for key in keys if key is not None
        ]
        pending_days = [self.day_of(ts) for _, ts, _ in pending]
        oldest = min((day for day in (*db_days, *pending_days) if day), default=None)
        result = {
            "channel": channel,
            "view": view,
            "anchor": anchor,
            "start": start,
            "end": end,
            "now": int(now),
            "tz": zone_name(self.zone),
            "prev": prev if prev and oldest and prev >= oldest[: len(prev)] else None,
            "next": nxt,
            "power": power,
            "bars": {"unit": "Wh", "step": {"24h": "hour", "day": "hour", "month": "day", "year": "month"}[view], "slots": slots},
            "total_wh": round(total, 3),
            "persistent": self.persistent,
            "raw_keep_days": RAW_KEEP_DAYS,
            "hourly_keep_days": HOURLY_KEEP_DAYS,
        }
        if bidirectional:
            total_export = total_day.export_wh if total_day is not None else sum(s["export_wh"] or 0.0 for s in slots)
            result["total_export_wh"] = round(total_export, 3)
        return result

    def _hour_slot(self, ts: int, row: ViewRow | None, now: float, bidirectional: bool) -> dict[str, Any]:
        local = self._local(ts)
        slot = {
            "t": ts,
            "label": local.strftime("%H"),
            "title": f"{local.strftime('%d.%m.%Y %H:%M')} ({local.tzname()})",
            "wh": None if ts > now or row is None else round(row.wh, 3),
            "max_w": None if row is None else row.p_max,
        }
        if bidirectional:
            slot["export_wh"] = None if ts > now or row is None else round(row.export_wh, 3)
        return slot

    def _day_slot(self, day: dt.date, row: ViewRow | None, today: dt.date, bidirectional: bool) -> dict[str, Any]:
        slot = {
            "t": self._midnight(day),
            "label": str(day.day),
            "title": day.strftime("%d.%m.%Y"),
            "wh": None if day > today or row is None else round(row.wh, 3),
            "max_w": None if row is None else row.p_max,
        }
        if bidirectional:
            slot["export_wh"] = None if day > today or row is None else round(row.export_wh, 3)
        return slot


def backup_file(source: Path, target: Path) -> None:
    """Spójna kopia bazy działającego łącznika z osobnego procesu (`m2s-bridge energy-backup`).

    SQLite w trybie WAL pozwala czytać bazę równolegle z zapisem łącznika; kopia powstaje obok
    i jest podmieniana dopiero po zapisaniu całości.
    """
    if not source.exists():
        raise FileNotFoundError(f"brak bazy historii {source}")
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(source)
    try:
        out = sqlite3.connect(tmp)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    tmp.replace(target)


def data_dir_from_env() -> Path | None:
    """Katalog danych łącznika (`M2S_DATA_DIR`, w kontenerze /data); None = historia tylko w pamięci."""
    value = os.environ.get("M2S_DATA_DIR", "/data")
    return Path(value) if value else None

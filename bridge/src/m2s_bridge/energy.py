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

Energia jest liczona z przyrostów licznika urządzenia (`energy`, kWh narastająco), nie z mocy:
- licznik, który się cofnął (urządzenie bez zasilania, reset, ponowne parowanie), liczy od zera,
- zmiana urządzenia pod kanałem (inne źródło) zaczyna od nowej wartości odniesienia, bez przyrostu,
- przyrost niemożliwy fizycznie (powyżej MAX_POWER_W przez cały czas od poprzedniego odczytu) jest
  pomijany jako błędny odczyt,
- przyrost po dłuższej przerwie (łącznik wyłączony, urządzenie niedostępne) jest rozkładany równo
  na godziny przerwy, bez mocy - sumy dzienne zgadzają się z licznikiem, a wykres mocy ma dziurę.
Stan licznika jest zapisywany razem z kubełkami, więc energia z kubełków utraconych przy awarii
wraca przy następnym odczycie jako przyrost po przerwie.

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
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)

DB_NAME = "energy.db"
SAMPLE_SEC = 10            # odczyt bieżących pomiarów
FLUSH_SEC = 900            # zapis na dysk najwyżej co tyle (dane bieżące panel dostaje z pamięci)
PRUNE_SEC = 6 * 3600       # usuwanie przeterminowanych wierszy
PRUNE_CHUNK = 2000         # tyle wierszy na jedno polecenie DELETE (krótkie blokady bazy)
RAW_KEEP_DAYS = 10         # kubełki minutowe (wykres mocy co 5 minut)
HOURLY_KEEP_DAYS = 731     # energia i moc co godzinę
MAX_POWER_W = 25_000.0     # więcej przez cały czas od poprzedniego odczytu = błędny odczyt licznika
BACKWARD_TOLERANCE_KWH = 0.002  # drobne cofnięcie licznika (zaokrąglenia) nie jest resetem
GAP_SPREAD_SEC = 900       # dłuższa przerwa między odczytami licznika: przyrost rozkładany na godziny
MAX_SPREAD_DAYS = 31       # dłuższej przerwy nie rozkładamy (przyrost w bieżącej minucie)
POWER_STEP_SEC = 300       # wykres mocy: średnia co 5 minut
SCHEMA_VERSION = 1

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
"""

# Dopisanie kubełka do istniejącego wiersza (kubełek zapisany częściowo, np. przed restartem).
_ADD = """
  p_sum = p_sum + excluded.p_sum, p_n = p_n + excluded.p_n,
  p_max = CASE WHEN p_max IS NULL THEN excluded.p_max WHEN excluded.p_max IS NULL THEN p_max
               ELSE max(p_max, excluded.p_max) END,
  energy_wh = energy_wh + excluded.energy_wh"""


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
        self._db_days: dict[int, dict[str, float]] = {}     # kanał -> dzień -> energia z bazy (bieżący miesiąc)
        self._last_flush = clock()
        self._last_prune = 0.0
        self._warned: set[tuple[int, str]] = set()
        for channel, source, kwh, ts in self._db.execute("SELECT channel, source, kwh, ts FROM counter"):
            self._counters[channel] = Counter(source, kwh, ts)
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
        db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),))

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
        if delta <= 0:
            return
        wh = delta * 1000
        if elapsed > GAP_SPREAD_SEC and elapsed <= MAX_SPREAD_DAYS * 86400:
            self._spread(channel, base.ts, now, wh)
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
            counters = [(c, self._counters[c].source, self._counters[c].kwh, self._counters[c].ts)
                        for c in dirty if c in self._counters]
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
                "INSERT OR REPLACE INTO counter (channel, source, kwh, ts) VALUES (?, ?, ?, ?)", counters
            )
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
                # Kolejne kanały przez indeks klucza głównego (bez SELECT DISTINCT po całej tabeli).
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

    def _pending_items(self, channel: int) -> Iterable[tuple[int, Bucket]]:
        """Kubełki kanału z pamięci (czekające i w trakcie zapisu), skopiowane pod blokadą pamięci."""
        with self._lock:
            return [(ts, dataclasses.replace(b)) for source in (self._flushing, self._pending)
                    for (c, ts), b in source.items() if c == channel]

    def _grouped(self, channel: int, table: str, start: int, end: int, step: int) -> dict[int, list[Any]]:
        """Suma mocy, liczba próbek, moc maks. i energia w przedziałach `step` sekund (tabela + pamięć)."""
        out: dict[int, list[Any]] = {}

        def add(key: int, p_sum: float, p_n: int, p_max: float | None, wh: float) -> None:
            row = out.setdefault(key, [0.0, 0, None, 0.0])
            row[0] += p_sum or 0.0
            row[1] += p_n or 0
            if p_max is not None:
                row[2] = p_max if row[2] is None else max(row[2], p_max)
            row[3] += wh or 0.0

        for ts, p_sum, p_n, p_max, wh in self._db.execute(
            f"SELECT ts, p_sum, p_n, p_max, energy_wh FROM {table} WHERE channel = ? AND ts >= ? AND ts < ?",
            (channel, start, end),
        ):
            add(start + (ts - start) // step * step, p_sum, p_n, p_max, wh)
        for ts, b in self._pending_items(channel):
            if start <= ts < end:
                add(start + (ts - start) // step * step, b.p_sum, b.p_n, b.p_max, b.energy_wh)
        return out

    def _days(self, channel: int, first: str, last: str) -> dict[str, list[Any]]:
        """Wiersze dzienne (włącznie z danymi z pamięci) dla dni first..last (YYYY-MM-DD)."""
        out: dict[str, list[Any]] = {}
        for day, p_sum, p_n, p_max, wh in self._db.execute(
            "SELECT day, p_sum, p_n, p_max, energy_wh FROM daily WHERE channel = ? AND day >= ? AND day <= ?",
            (channel, first, last),
        ):
            out[day] = [p_sum, p_n, p_max, wh]
        for ts, b in self._pending_items(channel):
            day = self.day_of(ts)
            if first <= day <= last:
                row = out.setdefault(day, [0.0, 0, None, 0.0])
                row[0] += b.p_sum
                row[1] += b.p_n
                if b.p_max is not None:
                    row[2] = b.p_max if row[2] is None else max(row[2], b.p_max)
                row[3] += b.energy_wh
        return out

    def _power(self, channel: int, start: int, end: int, now: float) -> dict[str, Any] | None:
        """Średnia i maksymalna moc: co 5 minut z kubełków minutowych, a gdy już ich nie ma - co godzinę."""
        if start >= now - RAW_KEEP_DAYS * 86400 + 3600:
            table, step = "minute", POWER_STEP_SEC
        else:
            table, step = "hourly", 3600
        rows = self._grouped(channel, table, start, end, step)
        points = [
            [ts, round(r[0] / r[1], 2), None if r[2] is None else round(r[2], 2)]
            for ts, r in sorted(rows.items()) if r[1] > 0
        ]
        return {"step": step, "points": points}

    def summary(self, channel: int, now: float | None = None) -> dict[str, Any]:
        """Energia dziś i w tym miesiącu (Wh) oraz ostatni stan licznika urządzenia. Bez SQL - wołane z pętli
        asyncio przy każdym odświeżeniu panelu; nie czeka na zapis bazy."""
        now = self._clock() if now is None else now
        today = self._local(now).date()
        today_key, first = today.isoformat(), today.replace(day=1).isoformat()
        with self._lock:
            days = {d: wh for d, wh in self._db_days.get(channel, {}).items() if first <= d <= today_key}
            for source in (self._flushing, self._pending):
                for (c, ts), b in source.items():
                    if c == channel and b.energy_wh:
                        day = self.day_of(ts)
                        if first <= day <= today_key:
                            days[day] = days.get(day, 0.0) + b.energy_wh
            counter = self._counters.get(channel)
            return {
                "today_wh": round(days.get(today_key, 0.0), 3),
                "month_wh": round(sum(days.values()), 3),
                "counter_kwh": None if counter is None else counter.kwh,
            }

    def view(self, channel: int, view: str = "24h", anchor: str | None = None, now: float | None = None) -> dict[str, Any]:
        """Dane jednego wykresu: moc w czasie (24h, dzień) i słupki energii (godziny, dni albo miesiące)."""
        if view not in VIEWS:
            raise ValueError(f"widok: {', '.join(VIEWS)}")
        now = self._clock() if now is None else now
        with self._db_lock:  # w wątku (asyncio.to_thread); spójnie z zapisem: baza i pamięć z tej samej chwili
            return self._view(channel, view, anchor, now)

    def _view(self, channel: int, view: str, anchor: str | None, now: float) -> dict[str, Any]:
        today = self._local(now).date()
        prev = nxt = None
        slots: list[dict[str, Any]] = []
        power = None
        total_day: list[Any] | None = None
        if view == "24h":
            end_hour = int(now // 3600 * 3600) + 3600
            start = end_hour - 24 * 3600
            power = self._power(channel, int(now - 24 * 3600) // POWER_STEP_SEC * POWER_STEP_SEC, int(now) + 1, now)
            rows = self._grouped(channel, "hourly", start, end_hour, 3600)
            for ts in range(start, end_hour, 3600):
                slots.append(self._hour_slot(ts, rows.get(ts), now))
            end = end_hour
        elif view == "day":
            day = dt.date.fromisoformat(anchor) if anchor else today
            start, end = self._midnight(day), self._midnight(day + dt.timedelta(days=1))
            power = self._power(channel, start, end, now)
            rows = self._grouped(channel, "hourly", start, end, 3600)
            for ts in range(start, end, 3600):
                slots.append(self._hour_slot(ts, rows.get(ts), now))
            prev, nxt = (day - dt.timedelta(days=1)).isoformat(), (day + dt.timedelta(days=1)).isoformat()
            # Suma dnia z tabeli dziennej: zostaje także po usunięciu danych godzinowych.
            total_day = self._days(channel, day.isoformat(), day.isoformat()).get(day.isoformat())
        elif view == "month":
            first = dt.date.fromisoformat(anchor + "-01") if anchor else today.replace(day=1)
            count = calendar.monthrange(first.year, first.month)[1]
            last = first.replace(day=count)
            rows_d = self._days(channel, first.isoformat(), last.isoformat())
            for i in range(count):
                day = first + dt.timedelta(days=i)
                slots.append(self._day_slot(day, rows_d.get(day.isoformat()), today))
            start, end = self._midnight(first), self._midnight(last + dt.timedelta(days=1))
            prev = (first - dt.timedelta(days=1)).strftime("%Y-%m")
            nxt = (last + dt.timedelta(days=1)).strftime("%Y-%m")
        else:  # year
            year = int(anchor) if anchor else today.year
            rows_d = self._days(channel, f"{year}-01-01", f"{year}-12-31")
            for month in range(1, 13):
                prefix = f"{year}-{month:02d}"
                items = [r for d, r in rows_d.items() if d.startswith(prefix)]
                first = dt.date(year, month, 1)
                future = first > today
                slots.append({
                    "t": self._midnight(first),
                    "label": _MONTHS[month - 1],
                    "title": f"{_MONTHS[month - 1]} {year}",
                    "wh": None if future or not items else round(sum(r[3] for r in items), 3),
                    "max_w": max((r[2] for r in items if r[2] is not None), default=None),
                })
            start, end = self._midnight(dt.date(year, 1, 1)), self._midnight(dt.date(year + 1, 1, 1))
            prev, nxt = str(year - 1), str(year + 1)
        if end > now:
            nxt = None  # widok obejmuje teraz - dalej jest tylko przyszłość
        total = sum(s["wh"] or 0.0 for s in slots)
        if total_day is not None:
            total = total_day[3]
        oldest = self._db.execute("SELECT min(day) FROM daily WHERE channel = ?", (channel,)).fetchone()[0]
        pending_days = [self.day_of(ts) for ts, _ in self._pending_items(channel)]
        oldest = min([d for d in [oldest, *pending_days] if d], default=None)
        return {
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

    def _hour_slot(self, ts: int, row: list[Any] | None, now: float) -> dict[str, Any]:
        local = self._local(ts)
        return {
            "t": ts,
            "label": local.strftime("%H"),
            "title": f"{local.strftime('%d.%m.%Y %H:%M')} ({local.tzname()})",
            "wh": None if ts > now or row is None else round(row[3], 3),
            "max_w": None if row is None else row[2],
        }

    def _day_slot(self, day: dt.date, row: list[Any] | None, today: dt.date) -> dict[str, Any]:
        return {
            "t": self._midnight(day),
            "label": str(day.day),
            "title": day.strftime("%d.%m.%Y"),
            "wh": None if day > today or row is None else round(row[3], 3),
            "max_w": None if row is None else row[2],
        }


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

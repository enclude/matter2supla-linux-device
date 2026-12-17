# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Historia liczników energii (energy.py): zapis paczkami, retencja, reset licznika, strefa czasowa,
API panelu i historia przy kanale po zamianie urządzenia. Dane pomiarów w testach są zmyślone,
z wyjątkiem testu z węzłem GRILLPLATS (prawdziwy zrzut z bridge/tests/fixtures)."""

import datetime as dt
import sqlite3
from zoneinfo import ZoneInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import energy
from m2s_bridge.energy import EnergyStore
from m2s_bridge.web import create_app

from test_replace import make, paths, plug_with_meter  # noqa: F401  (paths: fixture)

WARSAW = ZoneInfo("Europe/Warsaw")


def at(*args: int) -> float:
    """Czas lokalny (Warszawa) jako sekundy UTC."""
    return dt.datetime(*args, tzinfo=WARSAW).timestamp()


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


def store(tmp_path, now: float) -> tuple[EnergyStore, Clock]:
    clock = Clock(now)
    return EnergyStore(tmp_path / "energy.db", WARSAW, clock), clock


def rows(s: EnergyStore, table: str) -> list[tuple]:
    return list(s._db.execute(f"SELECT * FROM {table} ORDER BY 1, 2"))


def feed(s: EnergyStore, clock: Clock, seconds: int, power: float, kwh_start: float, source: str = "2/2",
         channel: int = 1) -> float:
    """Próbki co SAMPLE_SEC przez `seconds` przy stałej mocy; zwraca końcowy stan licznika."""
    kwh = kwh_start
    s.sample(channel, source, {"energy": kwh})  # odniesienie (bez przyrostu, gdy licznik się nie zmienił)
    for _ in range(seconds // energy.SAMPLE_SEC):
        clock.now += energy.SAMPLE_SEC
        kwh += power * energy.SAMPLE_SEC / 3_600_000
        s.sample(channel, source, {"power": power, "voltage": 230.0, "current": power / 230, "energy": round(kwh, 6)})
    return kwh


# --- zapis paczkami ------------------------------------------------------------------

def test_writes_are_batched_and_data_is_visible_before_flush(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0))
    feed(s, clock, 600, 100.0, 1.0)
    assert not s.due() and rows(s, "minute") == []  # 10 min < FLUSH_SEC: nic nie trafiło na dysk
    view = s.view(1, "24h")
    assert view["power"]["points"] and all(p[1] == 100.0 for p in view["power"]["points"])
    before = view["total_wh"]
    assert before == pytest.approx(100 / 6, abs=0.01)  # 100 W przez 10 min
    clock.now += energy.FLUSH_SEC
    assert s.due()
    assert s.flush() > 0
    assert not s._pending and len(rows(s, "minute")) == 11  # próbki od 12:00:10 do 12:10:00
    assert s.view(1, "24h")["total_wh"] == pytest.approx(before)  # ten sam wynik z dysku
    assert s.flush() == 0  # bez nowych danych nie ma zapisu


def test_partial_minute_flushed_twice_adds_up(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0, 0))
    s.sample(1, "2/2", {"power": 10.0, "energy": 1.0}, now=clock.now + 5)
    s.sample(1, "2/2", {"power": 30.0, "energy": 1.0005}, now=clock.now + 15)
    s.flush(now=clock.now + 20)
    s.sample(1, "2/2", {"power": 50.0, "energy": 1.001}, now=clock.now + 25)
    s.flush(now=clock.now + 30)
    (row,) = rows(s, "minute")
    assert row[2:5] == (90.0, 3, 50.0)  # suma, liczba próbek, maksimum
    assert row[7] == pytest.approx(1.0)  # Wh w tej minucie
    (hour,) = rows(s, "hourly")
    assert hour[2:6] == (90.0, 3, 50.0, pytest.approx(1.0))


def test_counter_survives_restart_and_gap_is_spread_over_hours(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 10, 0))
    feed(s, clock, 120, 60.0, 5.0)
    s.close()  # zatrzymanie łącznika: zapis przy zamknięciu
    # 3 godziny później, urządzenie naliczyło w tym czasie 0,3 kWh
    s2 = EnergyStore(tmp_path / "energy.db", WARSAW, clock)
    last = s2._counters[1].kwh
    clock.now += 3 * 3600
    s2.sample(1, "2/2", {"power": 100.0, "energy": last + 0.3})
    s2.flush()
    hourly = {ts: wh for _, ts, _, _, _, wh in rows(s2, "hourly")}
    assert sum(hourly.values()) == pytest.approx(300 + 2, abs=0.01)  # 60 W przez 2 min + przerwa
    # przerwa nie ma mocy, tylko energię: po ok. 100 Wh w ostatniej minucie każdej godziny przerwy
    gap = [wh for _, ts, _, n, _, _, _, wh, _ in rows(s2, "minute") if n == 0]
    assert len(gap) == 4 and sum(gap) == pytest.approx(300) and all(96 < wh < 101 for wh in gap[:3])


# --- licznik urządzenia ---------------------------------------------------------------

def test_counter_reset_counts_from_zero(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 10, 0))
    feed(s, clock, 60, 0.0, 12.5)
    clock.now += 60
    s.sample(1, "2/2", {"energy": 12.6})        # +100 Wh
    clock.now += 60
    s.sample(1, "2/2", {"energy": 0.004})       # zanik zasilania: licznik od zera, 4 Wh od resetu
    clock.now += 60
    s.sample(1, "2/2", {"energy": 0.010})       # +6 Wh
    assert s.view(1, "24h")["total_wh"] == pytest.approx(110.0)


def test_small_backward_jitter_and_impossible_jump_are_ignored(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 10, 0))
    s.sample(1, "2/2", {"energy": 3.000})
    clock.now += 60
    s.sample(1, "2/2", {"energy": 2.999})       # zaokrąglenie w urządzeniu
    clock.now += 60
    s.sample(1, "2/2", {"energy": 3.001})       # +1 Wh od 3,000 (wartość odniesienia nie spadła)
    clock.now += 60
    s.sample(1, "2/2", {"energy": 9000.0})      # błędny odczyt: 9 MWh w minutę
    clock.now += 60
    s.sample(1, "2/2", {"energy": 9000.002})    # dalej liczy od nowej wartości
    assert s.view(1, "24h")["total_wh"] == pytest.approx(3.0)


def test_replaced_device_starts_new_reference_without_jump(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 10, 0))
    feed(s, clock, 60, 0.0, 40.0, source="2/2")
    clock.now += 60
    s.sample(1, "9/2", {"energy": 0.5})          # inne gniazdko pod tym samym kanałem
    clock.now += 60
    s.sample(1, "9/2", {"energy": 0.52})         # +20 Wh
    assert s.view(1, "24h")["total_wh"] == pytest.approx(20.0)
    assert s.summary(1)["counter_kwh"] == 0.52


# --- retencja ---------------------------------------------------------------------------

def test_retention_keeps_daily_forever_and_coarse_power_for_old_days(tmp_path):
    start = at(2026, 1, 10, 12, 0)
    s, clock = store(tmp_path, start)
    feed(s, clock, 3600, 200.0, 1.0)
    s.flush()
    old_day = s.view(1, "day", "2026-01-10")
    assert old_day["power"]["step"] == energy.POWER_STEP_SEC
    clock.now = start + (energy.RAW_KEEP_DAYS + 1) * 86400
    s.prune()
    assert rows(s, "minute") == [] and rows(s, "hourly")
    day = s.view(1, "day", "2026-01-10")
    assert day["power"]["step"] == 3600 and day["power"]["points"][0][1] == 200.0
    assert day["total_wh"] == pytest.approx(200.0, abs=1)
    clock.now = start + (energy.HOURLY_KEEP_DAYS + 1) * 86400
    s.prune()
    assert rows(s, "hourly") == []
    day = s.view(1, "day", "2026-01-10")
    assert day["power"]["points"] == [] and all(slot["wh"] is None for slot in day["bars"]["slots"])
    assert day["total_wh"] == pytest.approx(200.0, abs=1)  # suma dnia z tabeli dziennej
    assert s.view(1, "month", "2026-01")["bars"]["slots"][9]["wh"] == pytest.approx(200.0, abs=1)


# --- czas lokalny ------------------------------------------------------------------------

def test_day_boundary_is_local_midnight(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 23, 50))
    feed(s, clock, 1200, 600.0, 1.0)  # 23:50 -> 00:10 czasu lokalnego (22:50 -> 23:10 UTC)
    s.flush()
    days = {day: round(wh) for _, day, _, _, _, wh in rows(s, "daily")}
    assert set(days) == {"2026-12-16", "2026-12-17"}
    # przyrost liczy się w chwili odczytu: odczyt o 00:00:00 należy już do nowego dnia
    assert days == {"2026-12-16": 98, "2026-12-17": 102}


@pytest.mark.parametrize(("day", "hours"), [("2026-03-29", 23), ("2026-10-25", 25), ("2026-12-16", 24)])
def test_day_view_has_23_or_25_hours_on_dst_change(tmp_path, day, hours):
    s, _ = store(tmp_path, at(2026, 12, 31, 12, 0))
    slots = s.view(1, "day", day)["bars"]["slots"]
    assert len(slots) == hours
    labels = [slot["label"] for slot in slots]
    if hours == 25:
        assert labels.count("02") == 2 and "CET" in slots[3]["title"] and "CEST" in slots[2]["title"]
    if hours == 23:
        assert "02" not in labels


def test_month_and_year_views(tmp_path):
    s, clock = store(tmp_path, at(2026, 11, 30, 22, 59, 50))
    feed(s, clock, 3600, 1000.0, 0.0)    # 1 kWh w ostatniej godzinie listopada (odczyty do 23:59:50)
    clock.now = at(2026, 12, 2, 12, 0)
    s.sample(1, "2/2", {"energy": s._counters[1].kwh})
    feed(s, clock, 1800, 400.0, s._counters[1].kwh)
    month = s.view(1, "month", "2026-11")
    assert len(month["bars"]["slots"]) == 30 and month["bars"]["slots"][29]["wh"] == pytest.approx(1000, abs=0.01)
    assert month["next"] == "2026-12" and month["prev"] is None  # wcześniej nie ma danych
    december = s.view(1, "month")
    assert december["next"] is None and december["bars"]["slots"][2]["wh"] is None  # przyszłość
    year = s.view(1, "year", "2026")
    assert [slot["label"] for slot in year["bars"]["slots"]][:2] == ["sty", "lut"]
    assert year["bars"]["slots"][10]["wh"] == pytest.approx(1000, abs=0.01)
    assert year["bars"]["slots"][11]["wh"] == pytest.approx(200, abs=0.01)
    with pytest.raises(ValueError):
        s.view(1, "tydzień")


# --- trwałość i kopia --------------------------------------------------------------------

def test_unwritable_directory_falls_back_to_memory(tmp_path):
    blocker = tmp_path / "plik"
    blocker.write_text("x")
    s = EnergyStore(blocker / "energy.db", WARSAW)  # katalogu nie da się utworzyć
    assert not s.persistent and s.error
    s.sample(1, "2/2", {"power": 5.0, "energy": 1.0})
    s.flush()
    assert s.view(1)["persistent"] is False


def test_backup_file_is_consistent_copy(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 10, 0))
    feed(s, clock, 300, 50.0, 1.0)
    s.flush()
    energy.backup_file(tmp_path / "energy.db", tmp_path / "copy.db")
    copy = sqlite3.connect(tmp_path / "copy.db")
    assert copy.execute("SELECT count(*) FROM minute").fetchone()[0] == len(rows(s, "minute"))
    with pytest.raises(FileNotFoundError):
        energy.backup_file(tmp_path / "brak.db", tmp_path / "x.db")


# --- łącznik i panel ----------------------------------------------------------------------

async def test_history_stays_with_channel_after_replace_and_api(paths):  # noqa: F811
    manager = await make(paths, plug_with_meter(2))
    meter = next(d for d in manager.config.devices if d.type == "meter")
    node = manager.core.nodes[2]["attributes"]
    now = at(2026, 12, 16, 12, 0)
    node["2/145/1"] = {"0": 1_000_000, "4": 1}   # 1 kWh (mWh w strukturze EnergyMeasurementStruct)
    node["2/144/8"] = 50_000                      # 50 W
    manager.record_energy(now)
    node["2/145/1"] = {"0": 1_010_000, "4": 2}
    manager.record_energy(now + 60)
    assert manager.energy.summary(meter.supla_channel, now + 60)["today_wh"] == pytest.approx(10.0)

    # zamiana gniazdka: nowy węzeł z innym stanem licznika, ten sam kanał
    await manager.core.handle_event("node_added", plug_with_meter(9))
    await manager._apply(list(manager.config.devices), [(9, 1), (9, 2)])
    await manager.replace_device("grillplats_plug_2", 9)
    new = manager.core.nodes[9]["attributes"]
    new["2/145/1"] = {"0": 7_000_000, "4": 1}
    manager.record_energy(now + 120)
    new["2/145/1"] = {"0": 7_005_000, "4": 2}
    manager.record_energy(now + 180)
    summary = manager.energy.summary(meter.supla_channel, now + 180)
    assert summary["today_wh"] == pytest.approx(15.0) and summary["counter_kwh"] == 7.005

    client = TestClient(TestServer(create_app(manager, None)))
    await client.start_server()
    try:
        listing = await (await client.get("/api/energy")).json()
        assert [m["channel"] for m in listing["meters"]] == [meter.supla_channel]
        assert listing["persistent"] is False  # Manager bez katalogu danych: historia w pamięci
        r = await client.get(f"/api/energy/{meter.supla_channel}?view=day&at=2026-12-16")
        data = await r.json()
        assert r.status == 200 and data["caption"] and len(data["bars"]["slots"]) == 24
        assert (await client.get("/api/energy/0?view=day")).status == 400          # kanał gniazdka, nie licznika
        assert (await client.get(f"/api/energy/{meter.supla_channel}?view=xx")).status == 400
        assert (await client.get(f"/api/energy/{meter.supla_channel}?at=../x")).status == 400
        state = await (await client.get("/api/state")).json()
        assert "today_wh" in next(d for d in state["devices"] if d["type"] == "meter")["energy"]
    finally:
        await client.close()


async def test_energy_api_requires_login(paths):  # noqa: F811
    manager = await make(paths, plug_with_meter(2))
    client = TestClient(TestServer(create_app(manager, "tajne")))
    await client.start_server()
    try:
        assert (await client.get("/api/energy")).status == 401
        assert (await client.get("/api/energy/1")).status == 401
    finally:
        await client.close()


def test_zone_name_for_browser() -> None:
    assert energy.zone_name(ZoneInfo("Europe/Warsaw")) == "Europe/Warsaw"
    assert energy.zone_name(dt.timezone.utc) is None  # przeglądarka użyje wtedy własnej strefy


# --- wątki: pętla asyncio nie czeka na SQLite (L5) --------------------------------------

class SlowDb:
    """Połączenie SQLite, które zatrzymuje COMMIT do sygnału (długa transakcja na wolnym nośniku) i liczy
    polecenia SQL."""

    def __init__(self, db: sqlite3.Connection):
        import threading

        self.db, self.calls = db, 0
        self.in_commit, self.release = threading.Event(), threading.Event()

    def execute(self, sql, *args):
        self.calls += 1
        if sql == "COMMIT":
            self.in_commit.set()
            assert self.release.wait(5)
        return self.db.execute(sql, *args)

    def executemany(self, sql, *args):
        self.calls += 1
        return self.db.executemany(sql, *args)

    @property
    def in_transaction(self):
        return self.db.in_transaction

    def close(self):
        self.db.close()


def test_sample_and_summary_never_wait_for_database(tmp_path):
    """Zapis w wątku trzyma bazę (COMMIT trwa), a odczyt co 10 s i stan panelu z pętli asyncio działają od razu,
    bez SQL i bez podwójnego liczenia kubełków w trakcie zapisu."""
    import threading
    import time as real_time

    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0))
    feed(s, clock, 600, 120.0, 1.0)
    expected = s.summary(1)
    slow = SlowDb(s._db)
    s._db = slow
    worker = threading.Thread(target=s.flush)
    worker.start()
    assert slow.in_commit.wait(5)
    calls = slow.calls
    started = real_time.monotonic()
    s.sample(1, "2/2", {"power": 120.0, "energy": 1.02})
    during = s.summary(1)
    assert real_time.monotonic() - started < 0.5
    assert slow.calls == calls                                          # summary bez SQL
    assert during["today_wh"] == pytest.approx(expected["today_wh"], abs=1.0)
    slow.release.set()
    worker.join(5)
    assert not worker.is_alive()
    after = s.summary(1)
    assert after["today_wh"] == pytest.approx(during["today_wh"])        # po zapisie: te same sumy, bez dubli
    assert after["month_wh"] == pytest.approx(during["month_wh"])
    s._db = slow.db
    again = EnergyStore(tmp_path / "energy.db", WARSAW, clock)          # po restarcie sumy z bazy
    assert again.summary(1)["month_wh"] == pytest.approx(expected["month_wh"], abs=0.01)


def test_failed_flush_keeps_data_visible_once(tmp_path):
    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0))
    feed(s, clock, 600, 100.0, 1.0)
    before = s.summary(1)

    class Broken(SlowDb):
        def executemany(self, sql, *args):
            raise sqlite3.OperationalError("disk I/O error")

    real = s._db
    s._db = Broken(real)
    assert s.flush() == 0 and s.error
    assert s.summary(1) == before and not s._flushing
    s._db = real
    assert s.flush() > 0 and s.summary(1)["today_wh"] == pytest.approx(before["today_wh"])


def test_prune_uses_primary_key_in_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr(energy, "PRUNE_CHUNK", 100)
    now = at(2026, 12, 16, 12, 0)
    s, clock = store(tmp_path, now)
    old = int(now - (energy.RAW_KEEP_DAYS + 1) * 86400)
    fresh = int(now - 3600)
    s._db.executemany("INSERT INTO minute (channel, ts) VALUES (?, ?)",
                      [(c, old + i * 60) for c in (1, 7) for i in range(450)] + [(c, fresh) for c in (1, 7)])
    plan = " ".join(str(r) for r in s._db.execute(
        "EXPLAIN QUERY PLAN DELETE FROM minute WHERE channel = 1 AND ts IN "
        "(SELECT ts FROM minute WHERE channel = 1 AND ts < 5 ORDER BY ts LIMIT 10)"))
    assert "PRIMARY KEY" in plan and "SCAN minute" not in plan, plan
    deletes = []
    s._db.set_trace_callback(lambda sql: deletes.append(sql) if sql.startswith("DELETE") else None)
    s.prune(now)
    s._db.set_trace_callback(None)
    assert rows(s, "minute") == [(1, fresh, 0.0, 0, None, None, None, 0.0, None), (7, fresh, 0.0, 0, None, None, None, 0.0, None)]
    assert len([d for d in deletes if "minute" in d]) >= 2 * 5               # po 100 wierszy, dla każdego kanału


def test_prune_runs_outside_flush_lock_and_rollback_failure_keeps_data(tmp_path, monkeypatch):
    """Uwagi z przeglądu: prune w środku blokady zapisu (porcje nie wpuszczały wykresów), nieudany ROLLBACK
    gubił dane i zostawiał kubełki „w trakcie zapisu”."""
    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0))
    owned = []
    real_prune = s.prune
    monkeypatch.setattr(s, "prune", lambda now=None: (owned.append(s._db_lock._is_owned()), real_prune(now)))
    feed(s, clock, 600, 100.0, 1.0)
    clock.now += energy.FLUSH_SEC
    s._last_prune = -1e9
    assert s.flush() > 0 and owned == [False]
    feed(s, clock, 600, 100.0, 1.5)
    before = s.summary(1)

    class NoRollback(SlowDb):
        def executemany(self, sql, *args):
            raise sqlite3.OperationalError("disk I/O error")

        def execute(self, sql, *args):
            if sql == "ROLLBACK":
                raise sqlite3.OperationalError("cannot rollback")
            return self.db.execute(sql, *args)

    real = s._db
    s._db = NoRollback(real)
    assert s.flush() == 0 and not s._flushing and s._pending
    assert s.summary(1) == before
    s._db = real


def test_month_sums_survive_failed_read(tmp_path, monkeypatch):
    s, clock = store(tmp_path, at(2026, 12, 16, 12, 0))
    feed(s, clock, 600, 100.0, 1.0)
    clock.now += energy.FLUSH_SEC
    s.flush()
    month = s.summary(1)["month_wh"]
    s._db.close()
    monkeypatch.setattr(EnergyStore, "_month_days", lambda self, channels, now: None)   # odczyt przy starcie pada
    again = EnergyStore(tmp_path / "energy.db", WARSAW, clock)
    monkeypatch.undo()
    assert not again._db_days_ok
    feed(again, clock, 60, 100.0, 1.1)
    clock.now += energy.FLUSH_SEC
    again.flush()                                                       # kolejny zapis odczytuje sumy od nowa
    assert again._db_days_ok and again.summary(1)["month_wh"] > month

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Historia DTSU na fikcyjnych danych, bez sieci ani sprzętu."""

import datetime as dt
import sqlite3
from zoneinfo import ZoneInfo

from m2s_bridge.dtsu import Phase, Reading
from m2s_bridge.energy import HOURLY_KEEP_DAYS, EnergyStore, backup_file

WARSAW = ZoneInfo("Europe/Warsaw")
CHANNEL = 0


def at(month, day, hour, minute):
    return dt.datetime(2026, month, day, hour, minute, tzinfo=WARSAW).timestamp()


def reading(import_kwh, export_kwh, power=-450.0):
    phases = tuple(Phase(letter, 230.0, 1.0, -149.0, -0.65) for letter in "ACB")
    return Reading("DTSU666CT", "OK", "12:00:00", 1, 0, phases, 50.0, power, import_kwh, export_kwh)


def test_dtsu_step_after_repeated_values_and_signed_power(tmp_path):
    start = at(12, 16, 11, 40)
    last = start + 1200
    store = EnergyStore(tmp_path / "energy.db", WARSAW, lambda: last)
    for now in range(int(start), int(last), 10):
        store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), now)
        store.sample(1, "plug", {"energy": 10.0}, now)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.15, 4.12), last)
    store.sample(1, "plug", {"energy": 10.15}, last)

    def check():
        assert store.summary(CHANNEL, bidirectional=True) == {
            "today_wh": 150.0, "month_wh": 150.0, "counter_kwh": 10.15,
            "today_export_wh": 120.0, "month_export_wh": 120.0, "counter_export_kwh": 4.12,
        }
        assert store.summary(1) == {"today_wh": 0.0, "month_wh": 0.0, "counter_kwh": 10.15}
        assert "total_export_wh" not in store.view(1)
        assert all("export_wh" not in slot for slot in store.view(1)["bars"]["slots"])
        for view in ("24h", "day", "month", "year"):
            result = store.view(CHANNEL, view, bidirectional=True)
            assert (result["total_wh"], result["total_export_wh"]) == (150.0, 120.0)
            assert [(s["wh"], s["export_wh"]) for s in result["bars"]["slots"] if s["wh"]] == [(150.0, 120.0)]
        result = store.view(CHANNEL, "day", bidirectional=True)
        assert (result["bars"]["slots"][11]["wh"], result["bars"]["slots"][11]["export_wh"]) == (0.0, 0.0)
        assert result["power"]["points"][-1][1:] == [-450.0, -450.0]
        assert result["bars"]["slots"][11]["max_w"] == -450.0
        assert result["bars"]["slots"][23]["export_wh"] is None

    check()
    assert store.flush() > 0
    check()
    store.close()


def test_dtsu_margins_survive_restart_independently(tmp_path):
    start = at(12, 16, 12, 0)
    path = tmp_path / "energy.db"
    store = EnergyStore(path, WARSAW, lambda: start + 10)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), start)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.15, 4.0), start + 10)
    store.close()

    store = EnergyStore(path, WARSAW, lambda: start + 60)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.30, 4.15), start + 20)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.30, 4.30), start + 30)
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (150.0, 150.0)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.45, 4.45), start + 60)
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (300.0, 300.0)
    store.close()


def test_dtsu_rebases_after_source_change_reset_or_impossible_jump(tmp_path, caplog):
    start = at(12, 16, 12, 0)
    store = EnergyStore(tmp_path / "energy.db", WARSAW, lambda: start + 60)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), start)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.15, 4.15), start + 10)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(0.1, 500.0), start + 10)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(0.25, 500.15), start + 20)
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (150.0, 150.0)
    assert f"DTSU kanału {CHANNEL} (pobór) cofnął rejestr" in caplog.text
    assert f"niemożliwy przyrost DTSU kanału {CHANNEL} (oddawanie)" in caplog.text

    store.sample_dtsu(CHANNEL, "dtsu-b", reading(30.0, 20.0), start + 30)
    store.sample_dtsu(CHANNEL, "dtsu-b", reading(29.999, 19.999), start + 40)
    store.sample_dtsu(CHANNEL, "dtsu-b", reading(30.05, 20.02), start + 50)
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (200.0, 170.0)
    assert (summary["counter_kwh"], summary["counter_export_kwh"]) == (30.05, 20.02)
    store.close()


def test_dtsu_single_low_sample_does_not_inflate_history_even_after_flush(tmp_path):
    start = at(12, 16, 12, 0)
    store = EnergyStore(tmp_path / "energy.db", WARSAW, lambda: start + 40)
    for index, values in enumerate(((100, 8), (99.9, 8.1), (100, 8), (100.1, 8.1))):
        store.sample_dtsu(CHANNEL, "dtsu-a", reading(*values), start + index * 10)
        store.flush()
    totals = store.summary(CHANNEL, bidirectional=True)
    assert (totals["today_wh"], totals["today_export_wh"]) == (100.0, 100.0)
    store.close()


def test_dtsu_outage_spreads_both_directions_and_keeps_daily_sums(tmp_path):
    start, end = at(1, 31, 22, 30), at(2, 1, 2, 30)
    path = tmp_path / "energy.db"
    store = EnergyStore(path, WARSAW, lambda: end)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), start)
    store.sample_dtsu(CHANNEL, "dtsu-a", None, start + 3600)
    store.sample_dtsu(CHANNEL, "dtsu-a", None, start + 7200)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.6, 4.3), end)
    assert store.flush() > 0

    view = store.view(CHANNEL, "24h", bidirectional=True)
    assert (view["total_wh"], view["total_export_wh"]) == (600.0, 300.0)
    assert [(s["wh"], s["export_wh"]) for s in view["bars"]["slots"][-5:]] == [
        (75.0, 37.5), (150.0, 75.0), (150.0, 75.0), (150.0, 75.0), (75.0, 37.5),
    ]
    assert view["power"]["points"] == [[int(start), -450.0, -450.0], [int(end), -450.0, -450.0]]
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (375.0, 187.5)
    assert (summary["month_wh"], summary["month_export_wh"]) == (375.0, 187.5)

    store.prune(end + (HOURLY_KEEP_DAYS + 1) * 86400)
    view = store.view(CHANNEL, "day", "2026-01-31", bidirectional=True, now=end + (HOURLY_KEEP_DAYS + 1) * 86400)
    assert all(s["wh"] is None and s["export_wh"] is None for s in view["bars"]["slots"])
    assert (view["total_wh"], view["total_export_wh"]) == (225.0, 112.5)
    assert view["power"]["points"] == []

    backup_file(path, tmp_path / "copy.db")
    store.close()
    copy = EnergyStore(tmp_path / "copy.db", WARSAW, lambda: end)
    assert copy.summary(CHANNEL, bidirectional=True) == summary
    year = copy.view(CHANNEL, "year", bidirectional=True)
    assert (year["total_wh"], year["total_export_wh"]) == (600.0, 300.0)
    copy.close()


def test_dtsu_failed_write_rolls_back_buckets_and_both_counters(tmp_path):
    start = at(12, 16, 12, 0)
    store = EnergyStore(tmp_path / "energy.db", WARSAW, lambda: start + 30)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), start)
    assert store.flush() > 0
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.15, 4.15), start + 10)
    store._db.executescript(
        "CREATE TRIGGER broken_margin BEFORE INSERT ON dtsu_margin "
        "BEGIN SELECT RAISE(ABORT, 'disk error'); END;"
    )
    assert store.flush() == 0
    assert store._db.execute("SELECT SUM(energy_wh) FROM daily").fetchone()[0] == 0.0
    assert sorted(kwh for (kwh,) in store._db.execute("SELECT kwh FROM counter")) == [4.0, 10.0]
    assert store.summary(CHANNEL, bidirectional=True)["today_export_wh"] == 150.0
    store._db.execute("DROP TRIGGER broken_margin")
    assert store.flush() > 0
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.3, 4.3), start + 20)
    summary = store.summary(CHANNEL, bidirectional=True)
    assert (summary["today_wh"], summary["today_export_wh"]) == (150.0, 150.0)
    store.close()


def test_dtsu_opens_existing_energy_database(tmp_path):
    start = at(12, 16, 12, 0)
    path = tmp_path / "energy.db"
    with sqlite3.connect(path) as old:
        old.executescript(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "INSERT INTO meta VALUES ('schema', '1');"
            "CREATE TABLE counter (channel INTEGER PRIMARY KEY, source TEXT NOT NULL, kwh REAL NOT NULL, ts REAL NOT NULL);"
            "CREATE TABLE daily (channel INTEGER NOT NULL, day TEXT NOT NULL, p_sum REAL NOT NULL DEFAULT 0,"
            "p_n INTEGER NOT NULL DEFAULT 0, p_max REAL, energy_wh REAL NOT NULL DEFAULT 0,"
            "PRIMARY KEY (channel, day)) WITHOUT ROWID;"
            "INSERT INTO daily VALUES (1, '2026-12-16', 600, 1, 600, 20);"
        )
        old.execute("INSERT INTO counter VALUES (1, 'plug', 3.0, ?)", (start,))
    old.close()

    store = EnergyStore(path, WARSAW, lambda: start + 120)
    assert store.summary(1) == {"today_wh": 20.0, "month_wh": 20.0, "counter_kwh": 3.0}
    store.sample(1, "plug", {"energy": 3.03}, start + 10)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.0, 4.0), start)
    store.sample_dtsu(CHANNEL, "dtsu-a", reading(10.15, 4.15), start + 10)
    assert store.flush() > 0
    assert store.summary(1) == {"today_wh": 50.0, "month_wh": 50.0, "counter_kwh": 3.03}
    assert store.view(1, "day")["total_wh"] == 50.0
    assert store.view(CHANNEL, "day", bidirectional=True)["total_export_wh"] == 150.0
    store.close()

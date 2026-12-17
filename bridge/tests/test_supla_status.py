# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Raport konfliktu kanałów i stan rejestracji z rozszerzenia supla-device m2s_device."""

import json
import os

import pytest

from m2s_bridge.supla_config import ChannelLock
from m2s_bridge.supla_status import (
    MAX_FILE_BYTES,
    REPORT_FILE_NAME,
    STATUS_FILE_NAME,
    SuplaStatusWatcher,
    evaluate_report,
    parse_report,
    parse_status,
    read_limited,
)

T = 1_790_000_000  # przeszłość: czas z przyszłości (ponad 300 s) jest odrzucany


def report(report, channels, time=T, **extra):
    data = {
        "version": 1,
        "time": time,
        "report_size": len(report),
        "deletion_enabled": True,
        "report": list(report),
        "local_channels": [{"number": n, "type": 2900} for n in channels],
        # pola liczone przez rozszerzenie - łącznik ich nie używa
        "missing_on_server": [99],
        "missing_on_device": [],
        "invalid_type": [],
    }
    data.update(extra)
    return data


def status(channels, registered=True, code=17, time=T, flags=0x3000):
    return {
        "version": 1,
        "time": time,
        "status": code,
        "registered": registered,
        "deletion_enabled": True,
        "flags": flags,
        "channels": [{"number": n, "type": 2900} for n in channels],
    }


def lock(active, registered=(), new=(), retired=(), hold=False, awaiting=()):
    return ChannelLock(
        channels={n: {"type": "CustomRelay", "name": f"k{n}"} for n in active},
        retired={n: {"type": "CustomRelay", "name": f"r{n}", "time": 1, "reason": "cloud"} for n in retired},
        registered=set(registered),
        new=set(new),
        hold_new=hold,
        awaiting_cloud=set(awaiting),
    )


def test_missing_lists_computed_from_raw_report():
    # serwer: 0 i 1 istnieją, 2 usunięty, 3 ma inny typ, 5 istnieje, a bramka go nie ma; bramka ma też 7
    parsed = parse_report(report([1, 1, 0, 3, 0, 1], [0, 1, 2, 3, 7]))
    assert parsed.missing_on_server == [2, 7]
    assert parsed.missing_on_device == [5]
    assert parsed.invalid_type == [3]


def test_cloud_deleted_registered_channel_is_retired():
    parsed = parse_report(report([1, 0, 1], [0, 1, 2]))
    decision = evaluate_report(parsed, lock([0, 1, 2], registered=[0, 1, 2]), not_before=T - 5)
    assert decision.kind == "act" and decision.retire == [1] and not decision.hold


def test_never_registered_channel_missing_on_server_only_holds_new_channels():
    parsed = parse_report(report([1, 1], [0, 1, 2]))
    decision = evaluate_report(parsed, lock([0, 1, 2], registered=[0, 1], new=[2]), not_before=0)
    assert decision.retire == [] and decision.hold and decision.kind == "act"


def test_unknown_registration_state_gives_guidance_only():
    # kanały z blokady formatu 1 (stan nieznany) - bez działań automatycznych
    parsed = parse_report(report([1, 0], [0, 1]))
    decision = evaluate_report(parsed, lock([0, 1]), not_before=0)
    assert decision.kind == "guidance" and decision.retire == [] and not decision.hold
    assert "nie wie" in decision.messages[0]


def test_missing_on_device_is_guidance_only():
    parsed = parse_report(report([1, 1, 1], [0, 2]))
    decision = evaluate_report(parsed, lock([0, 2], registered=[0, 1, 2], retired=[1], awaiting=[1]), not_before=0)
    assert decision.kind == "guidance" and decision.retire == [] and decision.missing_on_device == [1]
    assert "usunięto w panelu" in decision.messages[0] and "„Usuń”" in decision.messages[0]
    unknown = evaluate_report(parsed, lock([0, 2], registered=[0, 2]), not_before=0)
    assert unknown.retire == [] and "nie zna" in unknown.messages[0]


def test_wrong_type_is_guidance_only():
    parsed = parse_report(report([1, 3], [0, 1]))
    decision = evaluate_report(parsed, lock([0, 1], registered=[0, 1]), not_before=0)
    assert decision.kind == "guidance" and decision.retire == [] and decision.invalid_type == [1]


def test_stale_report_and_report_for_other_channel_set_are_ignored():
    parsed = parse_report(report([1, 0], [0, 1], time=T))
    assert evaluate_report(parsed, lock([0, 1], registered=[0, 1]), not_before=T + 1).kind == "stale"
    other = evaluate_report(parsed, lock([0, 1, 2], registered=[0, 1, 2]), not_before=0)
    assert other.kind == "other_config" and other.retire == []
    # kanały wstrzymane (hold_new) nie są wysyłane, więc nie należą do oczekiwanego zestawu
    held = evaluate_report(parsed, lock([0, 1, 2], registered=[0, 1], new=[2], hold=True), not_before=0)
    assert held.retire == [1]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(version=2),
        lambda d: d.update(time="teraz"),
        lambda d: d.update(report_size=5),
        lambda d: d.update(report=[1, 300]),
        lambda d: d.update(report=[1] * 300, report_size=300),
        lambda d: d.update(local_channels=[{"number": 200, "type": 1}]),
        lambda d: d.update(local_channels=[{"number": 1, "type": 1}, {"number": 1, "type": 1}]),
        lambda d: d.update(local_channels=[{"number": True, "type": 1}]),
        lambda d: d.update(local_channels="0,1"),
    ],
)
def test_malformed_report_rejected(mutate):
    data = report([1, 1], [0, 1])
    mutate(data)
    with pytest.raises(ValueError):
        parse_report(json.dumps(data).encode())


def test_not_json_rejected():
    with pytest.raises(ValueError):
        parse_report(b"\xff\xfe")
    with pytest.raises(ValueError):
        parse_status(b"[1]")


def test_read_limited_refuses_big_files_and_links(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (MAX_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="za duży"):
        read_limited(big)
    target = tmp_path / "target.json"
    target.write_text("{}")
    link = tmp_path / "link.json"
    os.symlink(target, link)
    with pytest.raises(ValueError):
        read_limited(link)
    assert read_limited(tmp_path / "brak.json") is None


def test_watcher_reports_only_new_entries_and_records_errors(tmp_path):
    watcher = SuplaStatusWatcher(tmp_path, started_at=T - 10)
    assert watcher.poll() == (None, None)
    (tmp_path / STATUS_FILE_NAME).write_text(json.dumps(status([0, 1])))
    new_status, new_report = watcher.poll()
    assert new_status.registered and new_status.numbers == {0, 1} and new_report is None
    assert watcher.poll() == (None, None)  # bez zmiany pliku nic nowego
    (tmp_path / REPORT_FILE_NAME).write_text("{zepsuty")
    assert watcher.poll() == (None, None)
    assert any("JSON" in e for e in watcher.errors.values())
    (tmp_path / REPORT_FILE_NAME).write_text(json.dumps(report([1, 0], [0, 1], time=T + 5)))
    _, new_report = watcher.poll()
    assert new_report.missing_on_server == [1]
    assert not any(watcher.errors.values())


def test_view_shows_conflict_until_successful_registration(tmp_path):
    watcher = SuplaStatusWatcher(tmp_path, started_at=T - 10)
    (tmp_path / REPORT_FILE_NAME).write_text(json.dumps(report([1, 1, 1], [0, 2], time=T)))
    (tmp_path / STATUS_FILE_NAME).write_text(json.dumps(status([0, 2], registered=False, code=27, time=T)))
    watcher.poll()
    current = lock([0, 2], registered=[0, 1, 2], retired=[1], awaiting=[1])
    view = watcher.view(current)
    assert view["conflict"]["missing_on_device"] == [1]
    assert view["retired"][0]["number"] == 1 and view["retired"][0]["awaiting_cloud"]
    assert view["status_text"].startswith("konflikt") and not view["registered"]
    (tmp_path / STATUS_FILE_NAME).write_text(json.dumps(status([0, 2], time=T + 3)))
    watcher.poll()
    view = watcher.view(current)
    assert view["conflict"] is None and view["registered"] and view["flags_sent"]


def test_report_from_before_bridge_start_is_not_shown(tmp_path):
    watcher = SuplaStatusWatcher(tmp_path, started_at=T + 100)
    (tmp_path / REPORT_FILE_NAME).write_text(json.dumps(report([1, 0], [0, 1], time=T)))
    watcher.poll()
    assert watcher.view(lock([0, 1]))["conflict"] is None


# --- R4 L4: `registered` dotyczy jednego serwera i tożsamości -------------------------------------

A, B = "0123456789abcdef", "fedcba9876543210"


def test_report_from_other_server_or_identity_retires_nothing():
    parsed = parse_report(report([1, 0, 1], [0, 1, 2], identity=B))
    locked = lock([0, 1, 2], registered=[0, 1, 2])
    locked.registered_for = A
    decision = evaluate_report(parsed, locked, not_before=T - 5)
    assert decision.retire == [] and decision.kind == "guidance"
    assert any("innego serwera" in m for m in decision.messages)
    # bez skrótu w raporcie (stary supla-device), a blokada skrót ma - też nic
    parsed = parse_report(report([1, 0, 1], [0, 1, 2]))
    assert evaluate_report(parsed, locked, not_before=T - 5).retire == []
    # ten sam serwer i tożsamość - wycofanie jak dotąd
    parsed = parse_report(report([1, 0, 1], [0, 1, 2], identity=A))
    assert evaluate_report(parsed, locked, not_before=T - 5).retire == [1]


def test_future_timestamps_rejected():
    import time as _time

    now = _time.time()
    with pytest.raises(ValueError, match="przyszłości"):
        parse_report(report([1], [0], time=int(now) + 3600))
    with pytest.raises(ValueError, match="przyszłości"):
        parse_status(status([0], time=int(now) + 301))
    assert parse_status(status([0], time=int(now) + 60)).time == int(now) + 60


@pytest.mark.parametrize("bad", ["ABCDEF0123456789", "0123", 5, "0123456789abcdeg"])
def test_malformed_identity_rejected(bad):
    with pytest.raises(ValueError, match="identity"):
        parse_status(status([0]) | {"identity": bad})

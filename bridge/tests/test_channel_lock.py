# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Blokada kanałów SUPLA w formacie 2: przejście z formatu 1, przerwy, wycofane numery, wstrzymanie."""

import json

import pytest
import yaml

from m2s_bridge.config import parse_config
from m2s_bridge.supla_config import (
    LOCK_FILE_NAME,
    ChannelConflictError,
    build_supla_config,
    channel_deletion_enabled,
    check_lock_file,
    load_lock,
    mark_registered,
    next_channel_number,
    restore_lock_text,
    retire_channels,
    set_hold_new,
    write_supla_config,
)

# Kształt blokady z działającej instalacji (format 1, 16 kanałów 0-15, nazwy i typy jak w devices.yaml).
PRODUCTION_SHAPE = {
    "channels": {
        "0": {"type": "CustomRelay", "name": "grillplats_plug_2"},
        "1": {"type": "MatterLight", "name": "kajplats_light_3"},
        "2": {"type": "ElectricityMeterParsed", "name": "grillplats_plug_2_meter"},
        "3": {"type": "MatterLight", "name": "salon_gu10"},
        "4": {"type": "CustomRelay", "name": "grillplats_plug_13"},
        "5": {"type": "MatterMeter", "name": "grillplats_plug_13_meter"},
        "6": {"type": "BinaryParsed", "name": "myggspray_motion_14"},
        "7": {"type": "ThermHygroMeterParsed", "name": "timmerflotte_climate_15"},
        "8": {"type": "CustomRelay", "name": "virtual_switch_1"},
        "9": {"type": "MatterDimmer", "name": "virtual_dimmer_1"},
        "10": {"type": "BinaryParsed", "name": "myggbett_contact_16"},
        "11": {"type": "MatterCover", "name": "roleta_17"},
        "12": {"type": "BinaryParsed", "name": "klippbok_leak_18"},
        "13": {"type": "ThermometerParsed", "name": "termometr_19"},
        "14": {"type": "GeneralPurposeMeasurementParsed", "name": "alpstuga_co2_20"},
        "15": {"type": "MatterRgbLight", "name": "kajplats_rgb_21"},
    }
}
KINDS = {
    "CustomRelay": "onoff",
    "MatterLight": "light_cct",
    "ElectricityMeterParsed": "meter",
    "MatterMeter": "meter",
    "BinaryParsed": "motion",
    "ThermHygroMeterParsed": "climate",
    "MatterDimmer": "light_dimmer",
    "MatterCover": "cover",
    "ThermometerParsed": "thermo",
    "GeneralPurposeMeasurementParsed": "co2",
    "MatterRgbLight": "light_rgb",
}


def device(name, channel, kind="onoff", node=None):
    item = {"name": name, "node_id": node or channel + 100, "endpoint": 1, "type": kind, "supla_channel": channel}
    if kind == "meter":
        item["measurements"] = ["voltage", "power"]
    return item


def cfg(*devices):
    return parse_config({"devices": list(devices)})


def production_config(skip=()):
    return cfg(
        *(
            device(entry["name"], int(number), KINDS[entry["type"]])
            for number, entry in PRODUCTION_SHAPE["channels"].items()
            if int(number) not in skip
        )
    )


def write_lock(tmp_path, data):
    (tmp_path / LOCK_FILE_NAME).write_text(json.dumps(data), encoding="utf-8")


def lock_json(tmp_path):
    return json.loads((tmp_path / LOCK_FILE_NAME).read_text(encoding="utf-8"))


def test_production_lock_loads_unchanged_and_regenerates_the_same_channels(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_lock(tmp_path, PRODUCTION_SHAPE)
    lock = load_lock(out)
    assert sorted(lock.channels) == list(range(16))
    assert lock.registered == set() and lock.new == set() and not lock.hold_new and lock.retired == {}
    config = production_config()
    check_lock_file(config, out)
    write_supla_config(config, out, "s", "m")
    channels = yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]
    assert [c["channel_number"] for c in channels] == list(range(16))
    saved = lock_json(tmp_path)
    # Aktywne kanały w tym samym kształcie co w formacie 1 (licznik po przejściu na jednofazowy typ).
    assert saved["channels"]["0"] == PRODUCTION_SHAPE["channels"]["0"]
    assert saved["channels"]["2"] == {"type": "MatterMeter", "name": "grillplats_plug_2_meter"}
    assert saved["version"] == 2
    # Stan rejestracji kanałów z formatu 1 jest nieznany: ani przyjęte, ani nowe.
    assert saved["registered"] == [] and saved["new"] == []


def test_production_lock_still_refuses_silent_removal_and_type_change(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_lock(tmp_path, PRODUCTION_SHAPE)
    with pytest.raises(ChannelConflictError, match="kanał 7 .* został usunięty"):
        check_lock_file(production_config(skip={7}), out)
    changed = production_config(skip={6})
    changed = parse_config(
        {"devices": [device(d.name, d.supla_channel, d.type) for d in changed.devices] + [device("x", 6, "climate")]}
    )
    with pytest.raises(ChannelConflictError, match="kanał 6 zmienił typ"):
        check_lock_file(changed, out)


def test_retire_then_config_without_channel_is_accepted(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_lock(tmp_path, PRODUCTION_SHAPE)
    previous = retire_channels(out, [7], "cloud", now=1000)
    assert json.loads(previous) == PRODUCTION_SHAPE
    lock = load_lock(out)
    assert 7 not in lock.channels and lock.retired[7] == {
        "type": "ThermHygroMeterParsed",
        "name": "timmerflotte_climate_15",
        "time": 1000,
        "reason": "cloud",
    }
    assert lock.hold_new and lock.awaiting_cloud == set()
    write_supla_config(production_config(skip={7}), out, "s", "m")
    numbers = [c["channel_number"] for c in yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]]
    assert numbers == [n for n in range(16) if n != 7]


def test_retired_number_cannot_be_reused(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0), device("b", 1)), out, "s", "m")
    mark_registered(out, [0, 1])
    retire_channels(out, [1], "cloud")
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    with pytest.raises(ChannelConflictError, match="numer 1 jest wycofany"):
        write_supla_config(cfg(device("a", 0), device("c", 1, node=7)), out, "s", "m")
    assert next_channel_number(cfg(device("a", 0)), out) == 2


def test_next_number_skips_retired_and_reports_exhausted_range(tmp_path):
    out = tmp_path / "supla-device.yaml"
    assert next_channel_number(cfg(), None) == 0
    write_supla_config(cfg(device("a", 0), device("z", 127, node=5)), out, "s", "m")
    with pytest.raises(ChannelConflictError, match="wyczerpano numery kanałów SUPLA"):
        next_channel_number(cfg(device("a", 0), device("z", 127, node=5)), out)


def test_retire_unknown_number_is_refused_and_restore_brings_old_text_back(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    before = (tmp_path / LOCK_FILE_NAME).read_text(encoding="utf-8")
    with pytest.raises(ChannelConflictError, match="nie jest aktywny"):
        retire_channels(out, [5], "cloud")
    previous = retire_channels(out, [0], "panel")
    assert load_lock(out).awaiting_cloud == {0}
    restore_lock_text(out, previous)
    assert (tmp_path / LOCK_FILE_NAME).read_text(encoding="utf-8") == before
    with pytest.raises(ValueError):
        retire_channels(out, [0], "inny")


def test_new_channels_held_after_deletion_until_successful_registration(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0), device("b", 1)), out, "s", "m")
    assert mark_registered(out, [0, 1]) == (True, False)
    # nowy kanał dopisany, zanim serwer go przyjął - a w tym czasie usunięto kanał 1 w Cloud
    write_supla_config(cfg(device("a", 0), device("b", 1), device("c", 2)), out, "s", "m")
    assert load_lock(out).new == {2}
    retire_channels(out, [1], "cloud")
    write_supla_config(cfg(device("a", 0), device("c", 2)), out, "s", "m")
    numbers = [c["channel_number"] for c in yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]]
    assert numbers == [0]  # kanał 2 czeka - dopisanie i tak odrzuciłby serwer (channel_addition_blocked)
    changed, regenerate = mark_registered(out, [0])
    assert changed and regenerate
    write_supla_config(cfg(device("a", 0), device("c", 2)), out, "s", "m")
    numbers = [c["channel_number"] for c in yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]]
    assert numbers == [0, 2]
    assert mark_registered(out, [0, 2]) == (True, False)
    lock = load_lock(out)
    assert lock.registered == {0, 1, 2} and lock.new == set() and not lock.hold_new


def test_set_hold_new_only_once(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert set_hold_new(out) is True
    assert set_hold_new(out) is False


def test_successful_registration_clears_awaiting_cloud(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0), device("b", 1)), out, "s", "m")
    mark_registered(out, [0, 1])
    retire_channels(out, [1], "panel")
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert load_lock(out).awaiting_cloud == {1}
    mark_registered(out, [0])
    lock = load_lock(out)
    assert lock.awaiting_cloud == set() and lock.retired[1]["reason"] == "panel"


def test_force_rebuilds_lock_and_keeps_retired_numbers_free(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0), device("b", 1), device("c", 2)), out, "s", "m")
    mark_registered(out, [0, 1, 2])
    retire_channels(out, [1], "cloud")
    write_supla_config(cfg(device("a", 0)), out, "s", "m", force=True)
    lock = load_lock(out)
    assert sorted(lock.channels) == [0] and sorted(lock.retired) == [1]
    assert lock.registered == set() and lock.new == {0}


@pytest.mark.parametrize(
    "broken",
    [
        "nie json",
        json.dumps([1, 2]),
        json.dumps({"channels": {"x": {"type": "CustomRelay"}}}),
        json.dumps({"channels": {"0": {"type": "CustomRelay"}}, "retired": {"0": {"type": "CustomRelay"}}}),
        json.dumps({"channels": {"200": {"type": "CustomRelay"}}}),
        json.dumps({"channels": {}, "registered": "0"}),
    ],
)
def test_unreadable_lock_stops_changes(tmp_path, broken):
    (tmp_path / LOCK_FILE_NAME).write_text(broken, encoding="utf-8")
    with pytest.raises(ChannelConflictError, match="zmiana kanałów wstrzymana"):
        check_lock_file(cfg(device("a", 0)), tmp_path / "supla-device.yaml")


def test_channel_deletion_option_in_generated_file():
    config = cfg(device("a", 0))
    assert build_supla_config(config, "s", "m", channel_deletion=True)["m2s"] == {"channel_deletion": True}
    assert build_supla_config(config, "s", "m", channel_deletion=False)["m2s"] == {"channel_deletion": False}
    assert channel_deletion_enabled({}) is True
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": "off"}) is False
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": "1"}) is True
    # puste (compose bez wartości w .env) albo auto - domyślne instalacji
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": ""}) is True
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": ""}, default=False) is False
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": "auto"}, default=False) is False
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": "on"}, default=False) is True
    assert channel_deletion_enabled({"M2S_CHANNEL_DELETION": "off"}, default=True) is False


def _flags(out):
    return yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["channel_deletion"]


def test_install_from_before_deletion_flags_stays_without_them(tmp_path, monkeypatch):
    # Instalacja sprzed flag (blokada w formacie 1): urządzenie jest już w SUPLA bez flag, a serwer nie pozwala
    # ich cofnąć - bez M2S_CHANNEL_DELETION zostaje bez nich, także po przejściu blokady na format 2.
    monkeypatch.delenv("M2S_CHANNEL_DELETION", raising=False)
    out = tmp_path / "supla-device.yaml"
    (tmp_path / LOCK_FILE_NAME).write_text(json.dumps({"channels": {"0": {"type": "CustomRelay", "name": "a"}}}))
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert _flags(out) is False
    saved = json.loads((tmp_path / LOCK_FILE_NAME).read_text())
    assert saved["version"] == 2 and saved["channel_deletion"] is False
    # kolejne zapisy (nowy kanał, wycofanie, rejestracja) nie gubią wyboru
    write_supla_config(cfg(device("a", 0), device("b", 1, node=9)), out, "s", "m")
    mark_registered(out, [0, 1])
    assert json.loads((tmp_path / LOCK_FILE_NAME).read_text())["channel_deletion"] is False
    assert _flags(out) is False
    # właściciel włącza je jawnie
    monkeypatch.setenv("M2S_CHANNEL_DELETION", "on")
    write_supla_config(cfg(device("a", 0), device("b", 1, node=9)), out, "s", "m")
    assert _flags(out) is True


def test_new_install_sends_deletion_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("M2S_CHANNEL_DELETION", "")   # compose przekazuje pustą wartość, gdy .env jej nie ma
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert _flags(out) is True
    assert "channel_deletion" not in json.loads((tmp_path / LOCK_FILE_NAME).read_text())
    monkeypatch.setenv("M2S_CHANNEL_DELETION", "off")
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert _flags(out) is False


def test_duplicate_numbers_rejected():
    with pytest.raises(Exception):
        build_supla_config(cfg(device("a", 0), device("b", 0, node=9)), "s", "m")


def test_nothing_held_when_every_channel_is_new(tmp_path):
    # usunięcie przed pierwszą udaną rejestracją: wstrzymanie zostawiłoby plik bez kanałów
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(device("a", 0), device("b", 1)), out, "s", "m")
    retire_channels(out, [1], "panel")
    write_supla_config(cfg(device("a", 0)), out, "s", "m")
    assert [c["channel_number"] for c in yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]] == [0]

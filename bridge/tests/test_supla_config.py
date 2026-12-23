# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import json

import pytest
import yaml

from m2s_bridge.cli import main
from m2s_bridge.config import parse_config, save_config
from m2s_bridge.supla_config import (
    LOCK_FILE_NAME,
    ChannelConflictError,
    build_supla_config,
    check_lock_file,
    load_lock,
    mark_registered,
    set_hold_new,
    write_supla_config,
)


def cfg(*devices, **extra):
    return parse_config({"devices": list(devices), **extra})


def dev(name, channel, node=None, **extra):
    return {
        "name": name,
        "node_id": node or channel + 1,
        "endpoint": 1,
        "type": "onoff",
        "supla_channel": channel,
        **extra,
    }


def test_email_is_enough_for_native_supla_cloud_autodiscover(tmp_path):
    config = cfg(dev("plug", 0))
    devices = tmp_path / "devices.yaml"
    output = tmp_path / "supla-device.yaml"
    save_config(config, devices)
    (tmp_path / "account.json").write_text(json.dumps({"server": "private.example.org", "mail": "old@example.org"}))
    assert main(["--config", str(devices), "gen-supla-config", "--output", str(output),
                 "--server", "", "--mail", "new@example.org"]) == 0
    assert yaml.safe_load(output.read_text())["supla"] == {"server": "", "mail": "new@example.org"}


def test_channel_matches_bridge_topics():
    doc = build_supla_config(cfg(dev("plug", 0, caption="Gniazdko")), "svr.example.org", "user@example.org")
    assert doc["supla"] == {"server": "svr.example.org", "mail": "user@example.org"}
    assert doc["mqtt"]["use_ssl"] is False
    assert doc["state_files_path"] == "/var/lib/supla-device"
    channel = doc["channels"][0]
    assert channel["type"] == "CustomRelay"
    assert channel["channel_number"] == 0
    assert channel["initial_caption"] == "Gniazdko"
    assert channel["state"] == "state"
    assert channel["offline_on_invalid_state"] is True
    assert channel["source"] == {
        "type": "MQTT",
        "state_topic": "m2s/1/1/onoff/state",
        "expiration_time_sec": 120,
    }
    assert channel["output"]["control_topic"] == "m2s/1/1/onoff/set"
    assert (channel["turn_on_payload"], channel["turn_off_payload"]) == ("ON", "OFF")


def test_channels_sorted_by_number_regardless_of_file_order():
    doc = build_supla_config(cfg(dev("b", 1), dev("a", 0)), "s", "m")
    assert [c["name"] for c in doc["channels"]] == ["a", "b"]


def test_expiration_can_be_disabled():
    doc = build_supla_config(cfg(dev("a", 0), state_expiration_sec=0), "s", "m")
    assert "expiration_time_sec" not in doc["channels"][0]["source"]


def test_gap_in_channel_numbers_allowed():
    # Numery kanałów usuniętych z SUPLA zostają wolne - supla-device przyjmuje jawne `channel_number`.
    doc = build_supla_config(cfg(dev("a", 0), dev("c", 2)), "s", "m")
    assert [c["channel_number"] for c in doc["channels"]] == [0, 2]


def test_mail_required_even_for_automatic_server():
    with pytest.raises(ValueError):
        build_supla_config(cfg(dev("a", 0)), "", "")


def test_written_yaml_keeps_payloads_as_strings(tmp_path):
    out = write_supla_config(cfg(dev("a", 0)), tmp_path / "supla" / "supla-device.yaml", "s", "m")
    channel = yaml.safe_load(out.read_text(encoding="utf-8"))["channels"][0]
    assert channel["turn_on_payload"] == "ON" and channel["turn_off_payload"] == "OFF"
    lock = json.loads((out.parent / LOCK_FILE_NAME).read_text(encoding="utf-8"))
    assert lock == {
        "version": 2,
        "channels": {"0": {"type": "CustomRelay", "name": "a", "subdevice_id": 1}},
        "retired": {},
        "registered": [],
        "new": [0],
        "hold_new": False,
        "awaiting_cloud": [],
        "subdevices": {"1": {"name": "Urządzenie"}},
    }


def test_appending_and_renaming_is_allowed(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(dev("a", 0)), out, "s", "m")
    write_supla_config(cfg(dev("a_nowa_nazwa", 0, node=5), dev("b", 1)), out, "s", "m")
    assert len(yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]) == 2


def test_removing_channel_is_refused_and_leaves_files_untouched(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(dev("a", 0), dev("b", 1)), out, "s", "m")
    before = out.read_text(encoding="utf-8")
    with pytest.raises(ChannelConflictError, match="usunięty"):
        write_supla_config(cfg(dev("a", 0)), out, "s", "m")
    assert out.read_text(encoding="utf-8") == before
    write_supla_config(cfg(dev("a", 0)), out, "s", "m", force=True)
    assert len(yaml.safe_load(out.read_text(encoding="utf-8"))["channels"]) == 1


def test_changed_channel_type_is_refused(tmp_path):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(dev("a", 0)), out, "s", "m")
    (tmp_path / LOCK_FILE_NAME).write_text(
        json.dumps({"channels": {"0": {"type": "ThermometerParsed", "name": "a"}}}), encoding="utf-8"
    )
    with pytest.raises(ChannelConflictError, match="zmienił typ"):
        write_supla_config(cfg(dev("a", 0)), out, "s", "m")


def test_plug_captions_are_independent_of_subdevice_headers(tmp_path):
    out = tmp_path / "supla-device.yaml"
    plugs = cfg(dev("first", 0, caption="Gniazdo #1"), dev("second", 1, caption="Gniazdo #2"), dev("third", 2))
    nodes = {n: {"attributes": {"0/40/3": "Smart Plug"}} for n in (1, 2, 3)}
    write_supla_config(plugs, out, "s", "m", nodes=nodes)
    document = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert [c["initial_caption"] for c in document["channels"]] == ["Gniazdo #1", "Gniazdo #2", "Przełącznik"]
    assert [s["name"] for s in document["m2s"]["subdevices"]] == [
        "Gniazdo #1 (Smart Plug)", "Gniazdo #2 (Smart Plug)", "Smart Plug",
    ]


def test_subdevices_keep_assignment_after_restart_and_replacement(tmp_path):
    out = tmp_path / "supla-device.yaml"
    plug = dev("plug", 0, node=8, caption="Pralka")
    meter = dev("meter", 1, node=8, type="meter", measurements=["power"], caption="Pralka - licznik")
    zigbee = dev("lamp", 2, node=0, transport="zigbee", ieee="02:00:00:00:00:00:00:01", type="light_dimmer")
    zigbee.pop("node_id")
    virtual = {"name": "virtual", "type": "virtual_switch", "supla_channel": 3, "caption": "Symulacja"}
    group = {"name": "group", "type": "light_group", "supla_channel": 4, "caption": "Salon", "members": []}
    config = cfg(plug, meter, zigbee, virtual, group)
    firmware = "ó" * 11
    nodes = {
        8: {"attributes": {"0/40/1": "ACME", "0/40/3": "Smart Plug", "0/40/10": firmware}},
        config.devices[2].node_id: {"attributes": {"0/40/1": "IKEA", "0/40/3": "Lamp"}},
    }
    write_supla_config(config, out, "s", "m", nodes=nodes, can_identify=lambda dev: dev.supla_channel == 0)
    before = out.read_text(encoding="utf-8")
    document = yaml.safe_load(before)
    assert document["m2s"]["subdevices"] == [
        {"id": 1, "name": "Pralka (ACME Smart Plug)", "channels": [0, 1],
         "software_version": "ó" * 10, "identify": True, "identify_channel": 0},
        {"id": 3, "name": "IKEA Lamp", "channels": [2]},
    ]
    assert [channel["initial_caption"] for channel in document["channels"]] == [
        "Pralka", "Pralka - licznik", "Ściemniacz", "Symulacja", "Salon",
    ]
    write_supla_config(config, out, "s", "m")
    assert out.read_text(encoding="utf-8") == before

    replacement = cfg({**plug, "node_id": 15}, {**meter, "node_id": 15}, zigbee, virtual, group)
    write_supla_config(replacement, out, "s", "m", nodes={15: {"attributes": {
        "0/40/1": "ACME", "0/40/3": "Plug 2", "0/40/10": "2.0",
    }}}, can_identify=lambda dev: False)
    groups = yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["subdevices"]
    assert groups == [
        {"id": 1, "name": "Pralka (ACME Plug 2)", "channels": [0, 1], "software_version": "2.0"},
        {"id": 3, "name": "IKEA Lamp", "channels": [2]},
    ]


@pytest.mark.parametrize("old_source", ["lock", "yaml"])
def test_existing_device_and_new_functions_stay_loose(tmp_path, old_source):
    out = tmp_path / "supla-device.yaml"
    if old_source == "lock":
        (tmp_path / LOCK_FILE_NAME).write_text(
            json.dumps({"channels": {"0": {"name": "plug", "type": "CustomRelay"}}}), encoding="utf-8"
        )
    else:
        old = build_supla_config(cfg(dev("plug", 0, caption="Gniazdo")), "s", "m")
        out.write_text(yaml.safe_dump(old), encoding="utf-8")
    write_supla_config(cfg(
        dev("plug", 0, caption="Gniazdo"),
        dev("meter", 1, node=1, type="meter", measurements=["power"], caption="Gniazdo - licznik"),
        dev("new_plug", 2, caption="Pralka"),
    ), out, "s", "m")
    document = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert document["m2s"]["subdevices"] == [{"id": 3, "name": "Pralka", "channels": [2]}]
    assert [channel["initial_caption"] for channel in document["channels"]] == [
        "Gniazdo", "Gniazdo - licznik", "Pralka",
    ]


def test_held_channel_does_not_expose_identify_until_registered(tmp_path):
    out = tmp_path / "supla-device.yaml"
    plug = dev("plug", 0, caption="Pralka")
    meter = dev("meter", 1, node=1, type="meter", measurements=["power"])
    write_supla_config(cfg(plug), out, "s", "m")
    mark_registered(out, [0])
    assert set_hold_new(out)

    relay = dev("relay", 2, node=1, endpoint=2)
    config = cfg(plug, meter, relay)
    write_supla_config(config, out, "s", "m", nodes={1: {"attributes": {"2/3/0": 0}}},
                       can_identify=lambda dev: dev.supla_channel == 2)
    subdevice = yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["subdevices"][0]
    assert load_lock(out).held == {1, 2}
    assert subdevice == {"id": 1, "name": "Pralka", "channels": [0]}

    assert mark_registered(out, [0]) == (True, True)
    write_supla_config(config, out, "s", "m")
    subdevice = yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["subdevices"][0]
    assert subdevice == {"id": 1, "name": "Pralka", "channels": [0, 1, 2],
                         "identify": True, "identify_channel": 2}


@pytest.mark.parametrize("old_flag", [None, False, True])
def test_missing_lock_keeps_existing_deletion_setting(tmp_path, monkeypatch, old_flag):
    out = tmp_path / "supla-device.yaml"
    config = cfg(dev("plug", 0))
    old = build_supla_config(config, "s", "m")
    if old_flag is None:
        old.pop("m2s")
    else:
        old["m2s"]["channel_deletion"] = old_flag
    out.write_text(yaml.safe_dump(old), encoding="utf-8")
    monkeypatch.delenv("M2S_CHANNEL_DELETION", raising=False)

    write_supla_config(config, out, "s", "m")
    assert load_lock(out).channel_deletion is bool(old_flag)
    assert yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"] == {"channel_deletion": bool(old_flag)}


def test_missing_lock_checks_existing_channel_type_and_number(tmp_path):
    out = tmp_path / "supla-device.yaml"
    plug = dev("plug", 0)
    meter = dev("meter", 1, node=1, type="meter", measurements=["power"])
    config = cfg(plug, meter)
    document = build_supla_config(config, "s", "m")
    document["channels"][1]["type"] = "ElectricityMeterParsed"
    before = yaml.safe_dump(document)
    out.write_text(before, encoding="utf-8")

    with pytest.raises(ChannelConflictError, match="zmienił typ"):
        write_supla_config(cfg(plug, {**meter, "type": "thermo", "measurements": []}), out, "s", "m")
    with pytest.raises(ChannelConflictError, match="został usunięty"):
        check_lock_file(cfg(plug), out)
    with pytest.raises(ChannelConflictError, match="został usunięty"):
        write_supla_config(cfg(plug), out, "s", "m")
    assert out.read_text(encoding="utf-8") == before
    assert not (tmp_path / LOCK_FILE_NAME).exists()

    write_supla_config(config, out, "s", "m")
    assert load_lock(out).channels[1]["type"] == "MatterMeter"


def test_cli_preserves_subdevices_and_requires_matching_lock(tmp_path, capsys):
    out = tmp_path / "supla-device.yaml"
    config_path = tmp_path / "devices.yaml"
    config = cfg(dev("plug", 0, caption="Pralka"))
    save_config(config, config_path)
    args = ["--config", str(config_path), "gen-supla-config", "--output", str(out), "--server", "s", "--mail", "m"]
    assert main(args) == 0
    before = out.read_bytes()
    assert yaml.safe_load(before)["m2s"]["subdevices"] == [{"id": 1, "name": "Pralka", "channels": [0]}]
    assert main(args) == 0
    assert out.read_bytes() == before

    lock_path = tmp_path / LOCK_FILE_NAME
    lock_path.unlink()
    assert main(args) == 2
    assert "Przywróć pasującą kopię" in capsys.readouterr().err
    assert not lock_path.exists()
    assert out.read_bytes() == before

    lock_path.write_text("{", encoding="utf-8")
    assert main(args) == 2
    assert "nie można odczytać" in capsys.readouterr().err
    assert main([*args, "--force"]) == 2
    assert "Przywróć pasującą kopię" in capsys.readouterr().err
    assert lock_path.read_text(encoding="utf-8") == "{"
    assert out.read_bytes() == before


@pytest.mark.parametrize(("physical", "standalone"), [("light_cct", "light_group"), ("onoff", "virtual_switch")])
def test_grouped_channel_cannot_become_standalone(tmp_path, physical, standalone):
    out = tmp_path / "supla-device.yaml"
    write_supla_config(cfg(dev("a", 0, type=physical)), out, "s", "m")
    before = out.read_bytes()
    lock_path = tmp_path / LOCK_FILE_NAME
    lock_before = lock_path.read_bytes()
    converted = cfg({"name": "a", "type": standalone, "supla_channel": 0})

    with pytest.raises(ChannelConflictError, match="Utwórz osobną grupę"):
        check_lock_file(converted, out)
    with pytest.raises(ChannelConflictError, match="Utwórz osobną grupę"):
        write_supla_config(converted, out, "s", "m")
    assert out.read_bytes() == before
    assert lock_path.read_bytes() == lock_before


def test_new_subdevice_does_not_reuse_id_lost_by_older_generator(tmp_path):
    out = tmp_path / "supla-device.yaml"
    lock_path = tmp_path / LOCK_FILE_NAME
    plug = dev("plug", 0)
    meter = dev("meter", 1, node=1, type="meter", measurements=["power"])
    switch = dev("switch", 2)
    existing = cfg(plug, meter, switch)
    write_supla_config(existing, out, "s", "m")
    assert set(load_lock(out).subdevices) == {1, 3}

    lock = load_lock(out)
    lock.subdevices.clear()
    for channel in lock.channels.values():
        channel.pop("subdevice_id")
    lock_path.write_text(json.dumps(lock.to_json()), encoding="utf-8")
    out.write_text(yaml.safe_dump(build_supla_config(existing, "s", "m")), encoding="utf-8")

    write_supla_config(cfg(plug, meter, switch, dev("new", 3)), out, "s", "m")
    groups = yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["subdevices"]
    assert groups == [{"id": 4, "name": "Urządzenie", "channels": [3]}]


@pytest.mark.parametrize("detached_legacy", [False, True])
def test_new_output_follows_active_subdevice_after_replacement(tmp_path, detached_legacy):
    out = tmp_path / "supla-device.yaml"
    active_number = 2 if detached_legacy else 0
    detached_number = 0 if detached_legacy else 1
    active = dev("active", active_number, node=8)
    original_channels = (
        dev("original_first", detached_number, node=9),
        dev("original_second", detached_number + 1, node=9, endpoint=2),
    )
    if detached_legacy:
        legacy = build_supla_config(cfg(*original_channels), "s", "m")
        out.write_text(yaml.safe_dump(legacy), encoding="utf-8")
    write_supla_config(cfg(active, *original_channels), out, "s", "m")
    active_id = load_lock(out).channels[active_number]["subdevice_id"]
    detached_channels = [
        {
            "name": channel["name"], "type": "onoff", "supla_channel": channel["supla_channel"],
            "detached": True, "former_node_id": 9, "former_endpoint": channel["endpoint"],
        }
        for channel in original_channels
    ]
    detached_id = load_lock(out).channels[detached_number].get("subdevice_id")
    replacement = {**active, "node_id": 9}
    write_supla_config(cfg(replacement, *detached_channels), out, "s", "m")

    new_output = dev("new_output", 3, node=9, endpoint=2)
    write_supla_config(cfg(replacement, *detached_channels, new_output), out, "s", "m")
    groups = {
        group["id"]: group["channels"]
        for group in yaml.safe_load(out.read_text(encoding="utf-8"))["m2s"]["subdevices"]
    }
    expected = {active_id: [active_number, 3]}
    if detached_id is not None:
        expected[detached_id] = [detached_number, detached_number + 1]
    assert groups == expected

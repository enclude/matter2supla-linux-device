# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later


import pytest
import yaml

from m2s_bridge.config import ConfigError, config_to_raw, parse_config
from m2s_bridge.supla_config import (
    ChannelConflictError,
    build_supla_config,
    check_lock_file,
    load_lock,
    write_supla_config,
)

AC = {"name": "salon", "type": "midea_ac", "midea_id": "80aafce15437",
      "transport": "midea", "supla_channel": 1, "caption": "Salon"}
TEMP = {**AC, "name": "salon_temp", "type": "midea_temp", "supla_channel": 0, "caption": "Salon - temperatura"}


def cfg(*devices):
    return parse_config({"devices": list(devices)})


def test_midea_configuration_roundtrip():
    config = cfg(AC, TEMP)
    raw = config_to_raw(config)
    assert raw["devices"] == [AC, TEMP]
    assert parse_config(raw) == config
    assert all(not d.has_node and d.transport == "midea" for d in config.devices)


@pytest.mark.parametrize("changes", [
    {"type": "onoff"}, {"transport": "matter"}, {"transport": "zigbee"},
    {"midea_id": None}, {"midea_id": "a/b"}, {"midea_id": []}, {"endpoint": 1}, {"node_id": 1},
    {"detached": True}, {"token": "test"}, {"key": "test"}, {"account": "test"}, {"password": "test"},
])
def test_bad_entry(changes):
    with pytest.raises(ConfigError):
        cfg({**AC, **changes})


def test_id_is_required_and_only_one_channel_per_kind():
    with pytest.raises(ConfigError):
        cfg({k: v for k, v in AC.items() if k != "midea_id"})
    with pytest.raises(ConfigError, match="powtórzony"):
        cfg(AC, {**AC, "supla_channel": 2, "name": "inna"})


def test_link_by_module_only_when_both_registered():
    other = {**AC, "name": "biuro", "midea_id": "129a3e272e7f", "supla_channel": 2}
    config = cfg(AC, other, TEMP)
    temp, ac, alone = build_supla_config(config, "svr.example.org", "user@example.org")["channels"]
    assert temp["type"] == "MideaThermometer" and "set_topic" not in temp
    assert ac["type"] == "MideaThermostat" and ac["thermometer_channel"] == 0
    assert temp["state_topic"] == "m2s/midea/80aafce15437/midea_temp/state"
    assert ac["state_topic"] == "m2s/midea/80aafce15437/midea_ac/state"
    assert ac["set_topic"] == "m2s/midea/80aafce15437/midea_ac/set"
    assert ac["expiration_time_sec"] == temp["expiration_time_sec"] == 45
    assert "thermometer_channel" not in alone
    assert "thermometer_channel" not in build_supla_config(config, "s", "m", exclude={0})["channels"][0]


def test_lock_and_later_thermometer(tmp_path):
    path = tmp_path / "supla-device.yaml"
    plug = {"type": "onoff", "node_id": 1, "name": "plug", "endpoint": 1, "supla_channel": 0}
    write_supla_config(cfg(plug, AC), path, "s", "m")
    first = load_lock(path)
    config = cfg(plug, AC, {**TEMP, "supla_channel": 2})
    write_supla_config(config, path, "s", "m")
    lock = load_lock(path)
    assert lock.channels[1] == first.channels[1]
    sub_id = lock.channels[1]["subdevice_id"]
    assert lock.channels[0]["subdevice_id"] != sub_id == lock.channels[2]["subdevice_id"]
    doc = yaml.safe_load(path.read_text())
    assert doc["m2s"]["subdevices"][1] == {"id": sub_id, "channels": [1, 2], "name": "Salon (Midea)"}
    assert [c["initial_caption"] for c in doc["channels"][1:]] == ["Salon", "Temperatura w pokoju"]
    assert doc["channels"][1]["thermometer_channel"] == 2
    with pytest.raises(ChannelConflictError):
        check_lock_file(cfg(plug, {**TEMP, "supla_channel": 1}, {**AC, "supla_channel": 2}), path)

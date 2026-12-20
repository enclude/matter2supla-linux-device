# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later


"""Pełna ścieżka kanałów Midea w łączniku, z atrapami MQTT i klimatyzatora."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock, call

import aiomqtt
import pytest
import yaml

from m2s_bridge import midea, midea_lan as lan
from m2s_bridge.config import load_config, parse_config
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.supla_config import load_lock
from test_midea_service import FakeAC, KEYS, V2, V3, pair

AC = f"m2s/midea/{V3.id}/midea_ac"
TEMP = f"m2s/midea/{V3.id}/midea_temp"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "discover", AsyncMock(return_value=[V3, V2]))
    monkeypatch.setattr(lan, "Connection", FakeAC)
    monkeypatch.setattr(lan, "owner_keys", AsyncMock(return_value=[KEYS]))
    manager = Manager(parse_config({"auto_add": True}), tmp_path / "devices.yaml",
                      tmp_path / "supla" / "supla-device.yaml", "svr.example.org", "user@example.org")
    manager.mqtt = AsyncMock()
    return manager


async def test_local_only_then_add_and_rename(manager):
    assert not manager.snapshot()["midea"]["enabled"]
    await pair(manager.midea)
    await manager.auto_add()
    assert manager.config.devices == ()
    assert manager.snapshot()["midea"]["devices"][0]["channel"] is None
    assert not manager.supla_output.exists()
    assert not manager.core.set_topics
    await manager.midea.exchange(V3.id, lan.Command("COOL", 21))
    manager.mqtt.publish.assert_not_awaited()
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=False)
    assert [d.type for d in manager.config.devices] == ["midea_ac"]
    original = load_lock(manager.supla_output).channels[0]
    await asyncio.gather(*(manager.add_midea_channels(V3.id, thermostat=False, thermometer=True) for _ in range(2)))
    ac, temp = manager.config.devices
    assert (ac.supla_channel, temp.supla_channel) == (0, 1)
    assert load_lock(manager.supla_output).channels[0] == original
    assert load_config(manager.config_path) == manager.config
    doc = yaml.safe_load(manager.supla_output.read_text())
    assert doc["channels"][0]["thermometer_channel"] == 1
    assert doc["m2s"]["subdevices"][0]["channels"] == [0, 1]
    manager.mqtt.subscribe.assert_awaited_once_with(f"{AC}/set", qos=1)
    assert manager.core.set_topics == [f"{AC}/set"]
    assert not manager.core.nodes
    state = manager.snapshot()
    assert state["midea"]["devices"][0]["channel"] == 0
    assert state["midea"]["devices"][0]["thermometer"] == 1
    for secret in (KEYS.key, KEYS.token):
        assert secret not in json.dumps(state) + manager.config_path.read_text() + manager.supla_output.read_text()
    first, second = state["devices"]
    assert first["state"] == "on" and first["mode"] == "COOL" and first["target"] == 21
    assert not first["can_command"] and not first["can_identify"]
    assert first["transport"] == "midea" and first["node_id"] == second["node_id"]
    assert second["temperature"] == 21.5 and second["caption_linked"]
    assert first["subdevice_channels"] == second["subdevice_channels"] == [0, 1]
    await manager.midea.rename(V3.id, "Sypialnia")
    assert [d.caption for d in manager.config.devices] == ["Sypialnia", "Sypialnia - temperatura"]
    assert yaml.safe_load(manager.supla_output.read_text()) == doc
    with pytest.raises(ManagerError):
        await manager.set_caption(ac.name, "Inny")
    with pytest.raises(ManagerError):
        await manager.device_command(ac.name, "toggle")
    with pytest.raises(ManagerError):
        await manager.detach(ac.name)
    with pytest.raises(ManagerError):
        manager._old_of(ac)


async def test_name_save_failure_preserves_both_files(manager, monkeypatch):
    await pair(manager.midea)
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    config = manager.config
    before = manager.midea.path.read_bytes()
    original = manager.midea.get(V3.id)
    lock = manager.supla_output.parent / "channels.lock.json"
    previous_lock = lock.read_bytes()
    lock.write_text("{", encoding="utf-8")
    with pytest.raises(ManagerError, match="odrzucona"):
        await manager.midea.rename(V3.id, "Inna nazwa")
    with pytest.raises(ManagerError, match="odrzucona"):
        await manager.midea.pair(V3.id, "Nowa nazwa", "manual", token=KEYS.token, key=KEYS.key)
    assert manager.midea.get(V3.id) == original
    assert manager.midea.path.read_bytes() == before
    assert load_config(manager.config_path) == manager.config == config
    lock.write_bytes(previous_lock)

    def failed_save(*args):
        raise OSError("zapis niedostępny")

    monkeypatch.setattr(manager.midea, "_save", failed_save)
    with pytest.raises(OSError):
        await manager.midea.rename(V3.id, "Inna nazwa")
    assert manager.midea.path.read_bytes() == before
    assert load_config(manager.config_path) == manager.config == config
    assert manager.core.devices == config.devices


async def test_channel_files_and_retry_after_lost_subscription(manager):
    await pair(manager.midea)
    manager.mqtt.subscribe.side_effect = aiomqtt.MqttError("offline")
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    assert load_config(manager.config_path) == manager.config
    lock = load_lock(manager.supla_output)
    assert set(lock.channels) == {0, 1}
    assert yaml.safe_load(manager.supla_output.read_text())["channels"][0]["thermometer_channel"] == 1
    manager.mqtt.subscribe.side_effect = None
    await manager.subscribe_commands()
    await manager.subscribe_commands()
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    assert manager.mqtt.subscribe.await_args_list == [call(f"{AC}/set", qos=1)] * 2
    assert load_lock(manager.supla_output) == lock
    manager.mqtt = AsyncMock()
    await manager.subscribe_commands(new_session=True)
    manager.mqtt.subscribe.assert_awaited_once_with(f"{AC}/set", qos=1)


async def test_no_partial_assignment_on_no_temperature_or_overflow(manager):
    await pair(manager.midea)
    live = manager.midea.live[V3.id]
    current = live.reading
    live.reading = replace(current, indoor=None)
    with pytest.raises(ManagerError, match="temperatury"):
        await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    assert not manager.config_path.exists() and not manager.supla_output.exists()
    live.reading = current
    with pytest.raises(ManagerError, match="Brakuje termostatu"):
        await manager.add_midea_channels(V3.id, thermostat=False, thermometer=True)
    manager.config = parse_config({"devices": [
        {"type": "onoff", "name": "plug", "node_id": 1, "endpoint": 1, "supla_channel": 126},
    ]})
    with pytest.raises(ManagerError, match="wyczerpano"):
        await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    assert [d.supla_channel for d in manager.config.devices] == [126]
    assert not manager.config_path.exists() and not manager.supla_output.exists()
    live.updated -= midea.EXPIRE_SEC
    with pytest.raises(ManagerError, match="odśwież"):
        await manager.add_midea_channels(V3.id, thermostat=True, thermometer=False)


async def test_mqtt_requires_new_samples_and_rejects_retained_commands(manager):
    await pair(manager.midea)
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    conn = manager.midea.live[V3.id].connection
    mqtt = manager.mqtt
    await manager.core.publish_all()
    await manager.core.publish_new()
    mqtt.publish.assert_not_awaited()
    await manager.core.handle_mqtt(f"{AC}/set", b"ON", retain=True)
    await manager.core.handle_mqtt(f"{TEMP}/set", b"ON")
    await manager.core.handle_mqtt(f"{AC}/set", b"bad")
    assert not conn.commands
    await manager.core.handle_mqtt(f"{AC}/set", b"HEAT 2150")
    assert conn.commands == [lan.Command("HEAT", 21.5)]
    expected = [call(f"{AC}/state", "1 HEAT 2150", qos=1, retain=False),
                call(f"{TEMP}/state", "1 2150", qos=1, retain=False)]
    assert mqtt.publish.await_args_list == expected
    await manager.core.publish_all()
    assert mqtt.publish.await_args_list == expected
    await manager.midea.exchange(V3.id)
    assert mqtt.publish.await_args_list == expected * 2
    mqtt.publish.reset_mock()
    await manager.core.publish_offline()
    assert mqtt.publish.await_args_list == [call(f"{p}/state", "-1", qos=1, retain=False) for p in (AC, TEMP)]
    mqtt.publish.side_effect = aiomqtt.MqttError("offline")
    await manager.midea.exchange(V3.id, lan.Command("OFF", None))
    assert manager.midea.reading(V3.id).mode == "OFF"


async def test_disable_forget_and_reconnect_preserve_numbers(manager):
    await pair(manager.midea)
    await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
    before = manager.config_path.read_bytes()
    lock = load_lock(manager.supla_output)
    await manager.midea.settings(False)
    assert [v["state"] for v in manager.snapshot()["devices"]] == ["unavailable"] * 2
    assert all(call.args[1] == "-1" for call in manager.mqtt.publish.await_args_list)
    await manager.midea.settings(True)
    await manager.midea.forget(V3.id)
    assert not manager.snapshot()["midea"]["devices"]
    assert all(not v["last_seen"] for v in manager.snapshot()["devices"])
    assert before == manager.config_path.read_bytes()
    assert load_lock(manager.supla_output) == lock
    await manager.core.handle_mqtt(f"{AC}/set", "ON")
    lan.discover.return_value = [replace(V3, ip="10.0.0.24")]
    await pair(manager.midea)
    assert manager.snapshot()["midea"]["devices"][0]["channel"] == 0
    assert manager.snapshot()["devices"][0]["state"] == "off"
    assert manager.snapshot()["devices"][1]["state"] == "available"
    assert manager.midea.live[V3.id].connection.commands == []
    assert load_lock(manager.supla_output) == lock

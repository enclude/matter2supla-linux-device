# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Licznik DTSU z atrapą HTTP. Przypisanie kanału wymaga świeżego pomiaru i decyzji użytkownika."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge import dtsu
from m2s_bridge.config import ConfigError, load_config, parse_config
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.supla_config import ChannelConflictError, check_lock_file, load_lock
from m2s_bridge.web import create_app
from test_dtsu import IP, payload

PARAMS = {"ip": IP, "order": "ACB"}
CHANNEL = {"name": "dtsu", "type": "dtsu_meter", "transport": "dtsu", "supla_channel": 0}
TOPIC = "m2s/dtsu/state"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(dtsu, "fetch", AsyncMock(return_value=dtsu.parse_reading(payload(), "ACB")))
    instance = Manager(parse_config({"auto_add": True}), tmp_path / "devices.yaml",
                       tmp_path / "supla" / "supla-device.yaml", "svr.example.org", "user@example.org")
    instance.mqtt = AsyncMock()
    return instance


async def post(api, action, data, status=200):
    response = await api.post(f"/api/dtsu/{action}", json=data)
    result = await response.json()
    assert response.status == status, result
    assert result.get("ok") if status == 200 else "error" in result
    if status == 200:
        assert response.headers["Cache-Control"] == "no-store"
    return result


async def confirm(manager, **kwargs):
    sample = replace(dtsu.fetch.return_value, read_time="00:00:02", **kwargs)
    assert manager.dtsu._live.accept(sample)
    await manager.dtsu._announce()
    return sample


async def test_protected_and_disabled_by_default(manager):
    for password, status in [(None, 403), (PANEL_PASSWORD, 401)]:
        async with TestClient(TestServer(create_app(manager, password))) as api:
            for action in ("settings", "check", "save", "channel"):
                await post(api, action, PARAMS, status)
    assert not manager.snapshot()["dtsu"]["enabled"]
    assert not manager.dtsu.path.exists()
    dtsu.fetch.assert_not_awaited()


async def test_explicit_dtsu_registration_no_auto_add_and_no_heartbeat(manager):
    async with TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH) as api:
        await post(api, "check", PARAMS, 400)
        await post(api, "settings", {"enabled": "true"}, 400)
        await post(api, "settings", {"enabled": True})
        for item in ({"ip": "127.0.0.1"}, {**PARAMS, "path": "//bad"}, {**PARAMS, "order": "AAA"}):
            await post(api, "save", item, 400)
        for value in (1, "false", None):
            for action in ("check", "save"):
                await post(api, action, {**PARAMS, "energy_on_l3": value}, 400)
        dtsu.fetch.assert_not_awaited()
        preview = (await post(api, "check", PARAMS))["preview"]
        assert preview["path"] == "/public" and preview["order"] == "ACB"
        assert not manager.dtsu.endpoint
        assert preview["reading"]["power"] == -705.25
        await post(api, "save", PARAMS)
        await post(api, "channel", {"confirm": True}, 400)
        sample = await confirm(manager)
        await manager.auto_add()
        for value in (None, 1, False, "true"):
            await post(api, "channel", {"confirm": value}, 400)
        assert not manager.config.devices
        manager.mqtt.publish.assert_not_awaited()
        await asyncio.gather(*(post(api, "channel", {"confirm": True}) for _ in range(2)))
        assert load_config(manager.config_path) == manager.config
        meter, = manager.config.devices
        assert meter.transport == "dtsu" and meter.supla_channel == 0
        assert not manager.core.set_topics and not manager.core.nodes
        lock = load_lock(manager.supla_output)
        assert set(lock.channels) == {0}
        text = manager.supla_output.read_text()
        assert IP not in text + manager.config_path.read_text()
        doc = yaml.safe_load(text)
        receiver, = doc["channels"]
        assert receiver["type"] == "DtsuMeter" and receiver["channel_number"] == 0
        assert receiver["source"] == {"type": "MQTT", "state_topic": TOPIC, "expiration_time_sec": 15}
        assert "parser" not in receiver
        assert doc["m2s"]["subdevices"][0]["channels"] == [0]
        state = await (await api.get("/api/state")).json()
        assert state["dtsu"]["channel"] == 0 and state["dtsu"]["online"]
        assert state["devices"][0]["type"] == "dtsu_meter"
        assert not state["devices"][0]["can_command"]
        for operation in (manager.detach(meter.name), manager.device_command(meter.name, "toggle")):
            with pytest.raises(ManagerError):
                await operation
        manager.mqtt.publish.reset_mock()
        await manager._dtsu_changed()
        await manager.core.publish_all()
        manager.mqtt.publish.assert_awaited_once_with(TOPIC, sample.payload(), qos=1, retain=False)
        await post(api, "settings", {"enabled": False})
        assert json.loads(manager.mqtt.publish.await_args.args[1]) == {"online": False}
        assert not manager.energy_meters()["meters"][0]["available"]
        assert manager.energy_meters()["meters"][0]["counter_kwh"] is None
        assert manager.snapshot()["devices"][0]["state"] == "unavailable"
        assert not dtsu.DtsuService(manager.dtsu.path, AsyncMock()).enabled
        assert load_lock(manager.supla_output) == lock
        assert load_config(manager.config_path).devices == (meter,)
        conflict = parse_config({"devices": [{"name": "plug", "type": "onoff",
                                               "node_id": 25, "endpoint": 1, "supla_channel": 0}]})
        with pytest.raises(ChannelConflictError):
            check_lock_file(conflict, manager.supla_output)


async def test_toggle_kwh_on_existing_channel_preserves_measurements_and_history(manager):
    async with TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH) as api:
        await manager.dtsu.settings(True)
        await post(api, "save", PARAMS)
        sample = await confirm(manager)
        await manager.add_dtsu_channel()
        manager.record_energy()
        lock = load_lock(manager.supla_output)
        yaml_before = manager.supla_output.read_bytes()
        manager.mqtt.publish.reset_mock()
        enabled = {**PARAMS, "energy_on_l3": True}
        assert (await post(api, "check", enabled))["preview"]["energy_on_l3"]
        assert not manager.snapshot()["dtsu"]["energy_on_l3"]
        manager.mqtt.publish.assert_not_awaited()

        updated = replace(sample, read_time="00:00:03", import_kwh=183.90, export_kwh=24.525)
        dtsu.fetch.return_value = updated
        await post(api, "save", enabled)
        assert manager.snapshot()["dtsu"]["energy_on_l3"]
        manager.mqtt.publish.assert_awaited_once_with(TOPIC, updated.payload(energy_on_l3=True), qos=1, retain=False)
        assert manager.dtsu.source_revision == 1
        manager.record_energy()
        totals, = manager.energy_meters()["meters"]
        assert totals["today_wh"] == pytest.approx(150)
        assert totals["today_export_wh"] == pytest.approx(25)
        reloaded = dtsu.DtsuService(manager.dtsu.path, AsyncMock())
        assert reloaded.energy_on_l3 and reloaded.reading() is None
        await post(api, "save", PARAMS)  # Starszy panel pomija nową opcję.
        assert manager.dtsu.energy_on_l3

        manager.mqtt.publish.reset_mock()
        dtsu.fetch.reset_mock()
        dtsu.fetch.side_effect = dtsu.DtsuError("Brak odpowiedzi")
        await post(api, "save", {**PARAMS, "path": "/inny", "energy_on_l3": False}, 400)
        assert manager.dtsu.energy_on_l3
        dtsu.fetch.reset_mock()
        await post(api, "save", {**PARAMS, "energy_on_l3": False})
        dtsu.fetch.assert_not_awaited()
        manager.mqtt.publish.assert_not_awaited()
        assert manager.dtsu._live.accept(replace(updated, read_time="00:00:04"))
        await manager.dtsu._announce()
        manager.mqtt.publish.assert_awaited_once_with(TOPIC, updated.payload(), qos=1, retain=False)
        assert manager.dtsu.source_revision == 1 and manager.dtsu.reading()
        assert manager.energy_meters()["meters"] == [totals]
        assert not dtsu.DtsuService(manager.dtsu.path, AsyncMock()).energy_on_l3
        assert load_lock(manager.supla_output) == lock
        assert manager.supla_output.read_bytes() == yaml_before


async def test_legacy_save_waiting_for_new_settings_preserves_kwh(manager, monkeypatch):
    await manager.dtsu.settings(True)
    await manager.dtsu.save(**PARAMS)
    entered, queued, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    save = manager.dtsu.save

    async def track_save(*args, **kwargs):
        if entered.is_set():
            queued.set()
        await save(*args, **kwargs)

    async def slow_read(endpoint):
        entered.set()
        await release.wait()
        return dtsu.parse_reading(payload(), endpoint.order)

    dtsu.fetch.side_effect = slow_read
    monkeypatch.setattr(manager.dtsu, "save", track_save)
    async with TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH) as api:
        async with asyncio.TaskGroup() as group:
            group.create_task(post(api, "save", {**PARAMS, "energy_on_l3": True}))
            await asyncio.wait_for(entered.wait(), 2)
            group.create_task(post(api, "save", PARAMS))
            await asyncio.wait_for(queued.wait(), 2)
            release.set()
        assert manager.dtsu.energy_on_l3
        assert (await post(api, "check", PARAMS))["preview"]["energy_on_l3"]


async def test_energy_option_does_not_refresh_repeated_reading_or_create_channel(manager):
    await manager.dtsu.settings(True)
    await manager.dtsu.save(**PARAMS, energy_on_l3=True)
    sample = await confirm(manager)
    await manager.auto_add()
    assert not manager.config.devices
    manager.mqtt.publish.assert_not_awaited()
    await manager.add_dtsu_channel()
    manager.mqtt.publish.reset_mock()
    dtsu.fetch.return_value = sample
    await manager.dtsu.save(**PARAMS, energy_on_l3=False)
    assert manager.dtsu.reading() is sample
    manager.mqtt.publish.assert_not_awaited()
    await manager.dtsu.save(**PARAMS, energy_on_l3=True)
    await manager.dtsu.settings(False)
    assert json.loads(manager.mqtt.publish.await_args.args[1]) == {"online": False}
    await manager.dtsu.settings(True)
    assert manager.dtsu.energy_on_l3 and not manager.dtsu.reading()
    assert json.loads(manager.mqtt.publish.await_args.args[1]) == {"online": False}


async def test_energy_once_per_sample_and_never_report_previous_source_as_current(manager):
    await manager.dtsu.settings(True)
    await manager.dtsu.save(**PARAMS)
    sample = await confirm(manager)
    await manager.add_dtsu_channel()
    manager.energy.sample_dtsu = Mock(wraps=manager.energy.sample_dtsu)
    received = manager.dtsu.last_seen
    manager.record_energy(received + 1)
    manager.record_energy(received + 11)
    manager.energy.sample_dtsu.assert_called_once_with(0, "dtsu:1", sample, received)
    assert manager.energy_meters()["meters"][0]["counter_kwh"] == sample.import_kwh
    await manager.dtsu.save("10.0.1.4")
    assert manager.energy_meters()["meters"][0]["counter_kwh"] is None
    await confirm(manager, import_kwh=1234.5, export_kwh=0.1)
    before = manager.energy_meters()["meters"][0]
    assert (before["counter_kwh"], before["counter_export_kwh"]) == (1234.5, 0.1)
    manager.record_energy()
    assert manager.energy.sample_dtsu.call_count == 2
    assert manager.energy_meters()["meters"][0]["today_wh"] == 0
    assert "total_export_wh" in manager.energy_view(0, "day", "")


@pytest.mark.parametrize("extra", [
    {"ip": IP}, {"path": "/test"}, {"order": "ACB"}, {"detached": True}, {"node_id": 48},
    {"transport": "matter"}, {"type": "meter"}, {"endpoint": 1},
])
def test_dtsu_has_no_physical_address_or_shared_config(extra):
    with pytest.raises(ConfigError):
        parse_config({"devices": [{**CHANNEL, **extra}]})


def test_dtsu_at_most_one_channel():
    with pytest.raises(ConfigError):
        parse_config({"devices": [CHANNEL, {**CHANNEL, "name": "dtsu2", "supla_channel": 1}]})

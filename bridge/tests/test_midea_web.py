# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later


"""Autoryzacja panelu, dostęp właściciela i potwierdzanie kanałów. LAN i konto są atrapami."""

import json
from dataclasses import replace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import dev_report, midea_lan as lan
from m2s_bridge.web import create_app
from conftest import PANEL_AUTH, PANEL_PASSWORD
from test_midea_manager import manager
from test_midea_service import KEYS, V2, V3

LOGIN = {"id": V3.id, "method": "smarthome", "account": "owner@example.invalid",
         "password": "for-this-request-only", "name": "Klimatyzator w biurze"}
BOTH = {"id": V3.id, "confirm": True, "thermostat": True, "thermometer": True}


@pytest.fixture
async def client(manager):
    async with TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH) as api:
        yield api


async def post(client, action, data, status=200, **kwargs):
    response = await client.post("/api/midea/" + action, json=data, **kwargs)
    assert response.status == status, (action, response.status)
    result = await response.json()
    assert result.get("ok") if status == 200 else "error" in result
    return result


async def test_midea_requires_panel_access(manager):
    for password, status in [(None, 403), (PANEL_PASSWORD, 401)]:
        async with TestClient(TestServer(create_app(manager, password))) as api:
            await post(api, "settings", {"enabled": True}, status)
            await post(api, "discover", {}, status)
            await post(api, "pair", LOGIN, status)
            await post(api, "channels", BOTH, status)
    assert not manager.midea.enabled
    lan.discover.assert_not_awaited()
    lan.owner_keys.assert_not_awaited()


async def test_only_secure_selected_device_and_no_cloud_on_get(manager, client):
    state = await (await client.get("/api/state")).json()
    assert not state["midea"]["enabled"] and state["midea"]["can_pair"]
    await post(client, "settings", {"enabled": True}, 403, headers={"Origin": "https://example.invalid"})
    await post(client, "discover", {}, 400)
    await post(client, "settings", {"enabled": "true"}, 400)
    await post(client, "settings", {"enabled": True})
    lan.discover.assert_not_awaited()
    await post(client, "pair", LOGIN, 400)
    await post(client, "discover", {})
    await post(client, "pair", LOGIN, 403, headers={"X-Forwarded-For": "10.0.0.1"})
    await post(client, "pair", {**LOGIN, "id": []}, 400)
    await post(client, "pair", {**LOGIN, "id": "000000000001"}, 400)
    await post(client, "pair", {**LOGIN, "method": "manual", "key": KEYS.key, "token": "bad"}, 400)
    await post(client, "pair", {**LOGIN, "method": "local"}, 400)
    assert (await client.get("/api/midea/pair")).status == 405
    assert (await client.post("/api/midea/pair", data="abc")).status == 415
    lan.owner_keys.assert_not_awaited()
    assert not manager.midea.saved


async def test_control_fan_without_channels_and_keep_temperature(manager, client):
    await post(client, "settings", {"enabled": True})
    await post(client, "discover", {})
    await post(client, "pair", LOGIN)
    unit = manager.midea.live[V3.id].connection
    unit.state = replace(unit.state, mode="COOL", fan_speed="AUTO",
                         fan_speeds=("AUTO", "LOW"), fan_custom=True)
    await post(client, "refresh", {"id": V3.id})
    for invalid in ("MEDIUM", "50", True, 101, 0, 0.1, [], {}):
        await post(client, "command", {"id": V3.id, "fan_speed": invalid}, 400)
    assert not unit.commands
    for speed in ("LOW", 47):
        await post(client, "command", {"id": V3.id, "fan_speed": speed})
        assert unit.commands[-1] == lan.Command(None, None, speed)
        state = (await (await client.get("/api/state")).json())["midea"]["devices"][0]
        assert state["fan_speed"] == speed and state["fan_custom"]
        assert state["fan_speeds"] == ["AUTO", "LOW"]
        assert (state["mode"], state["target"]) == ("COOL", 23.5)
    assert not manager.config.devices


async def test_owner_access_lan_commands_and_lifecycle(manager, client, caplog):
    await post(client, "settings", {"enabled": True})
    found = await post(client, "discover", {"ip": V3.ip})
    lan.discover.assert_awaited_once_with(V3.ip)
    assert found["devices"][0] == {"ip": V3.ip, "id": V3.id, "version": 3, "paired": False}
    assert await post(client, "pair", LOGIN) == {"ok": True}
    lan.owner_keys.assert_awaited_once_with(V3, "smarthome", LOGIN["account"], LOGIN["password"])
    await post(client, "pair", {"id": V2.id, "name": "Drugi", "method": "local"})
    await post(client, "refresh", {"id": V3.id})
    await post(client, "command", {"id": V3.id, "mode": "HEAT", "target": 20.5})
    await post(client, "command", {"id": V3.id, "target": 21})
    for target in [None, "22", [], True, 40, 22.25]:
        await post(client, "command", {"id": V3.id, "target": target}, 400)
    assert manager.midea.reading(V3.id).target == 21
    assert len(manager.midea.live[V3.id].connection.commands) == 2
    for changes in ({"confirm": 1}, {"confirm": False}, {"thermometer": None}, {"thermostat": "yes"},
                    {"thermostat": False}, {"thermostat": False, "thermometer": False}):
        await post(client, "channels", {**BOTH, **changes}, 400)
    assert not manager.config.devices
    await post(client, "channels", {**BOTH, "thermometer": False})
    assert len(manager.config.devices) == 1
    await post(client, "channels", {**BOTH, "thermostat": False})
    await post(client, "rename", {"id": V3.id, "name": "Nowa nazwa"})
    reply = await client.get("/api/state")
    state = await reply.json()
    assert reply.headers["Cache-Control"] == "no-store"
    assert state["midea"]["devices"][0]["name"] == state["devices"][0]["caption"] == "Nowa nazwa"
    assert state["midea"]["devices"][0]["thermometer"] == 1
    assert state["devices"][0]["mode"] == "HEAT"
    reports = json.dumps(state) + manager.config_path.read_text() + manager.supla_output.read_text()
    for anon in (False, True):
        raw = f"{KEYS.key} {KEYS.token} midea_ac_{V3.id}"
        clean = dev_report.redactor_for(manager, anon).text(raw)
        reports += clean
        if anon:
            assert V3.id not in clean
    for secret in (KEYS.key, KEYS.token, LOGIN["password"], LOGIN["account"]):
        assert secret not in reports + caplog.text
    for field in ("account", "password"):
        assert LOGIN[field] not in manager.midea.path.read_text()
    await post(client, "forget", {"id": V3.id})
    await post(client, "refresh", {"id": V3.id}, 400)
    assert len(manager.config.devices) == 2
    assert [d["state"] for d in manager.snapshot()["devices"]] == ["unavailable", "unavailable"]
    await post(client, "settings", {"enabled": False})
    await post(client, "command", {"id": V2.id, "mode": "OFF"}, 400)
    lan.owner_keys.assert_awaited_once()

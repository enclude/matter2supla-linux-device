# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zigbee w łączniku i panelu: kanały, parowanie z wyborem, grupy z Matter, usuwanie, kreator, mapa.

Urządzenia są syntetyczne (zigbee_fakes.py), brama zha to atrapa."""

import asyncio
import io
import json
import zipfile
from unittest.mock import AsyncMock

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import pairing_dates
from m2s_bridge import zigbee as zb
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.config import load_config, parse_config, zigbee_key
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.web import create_app
from m2s_bridge.zigbee_model import ZigbeeSettings

from test_light import bulb_node
from test_manager import FakeClient, FakeMqtt
from test_zigbee_model import BACKUP
from zigbee_fakes import (
    BULB2_IEEE,
    BULB_IEEE,
    CONTACT_IEEE,
    PLUG_IEEE,
    Event,
    FakeGateway,
    Info,
    bulb_snapshot,
    contact_snapshot,
    factory_for,
    plug_snapshot,
    sleepy_motion_snapshot,
)

SETTINGS = ZigbeeSettings(radio="ziggurat", path="ws://127.0.0.1:9999")
PLUG_KEY = zigbee_key(PLUG_IEEE)


async def make(tmp_path, gateway, setup=True, *, auto_add=True):
    zdir = tmp_path / "zigbee"
    zdir.mkdir()
    if setup:
        (zdir / "setup.json").write_text(json.dumps({"mode": "new", "channel": 15}))
    manager = Manager(parse_config({"auto_add": auto_add}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    service = zb.ZigbeeService(SETTINGS, manager.core, zdir, factory_for(gateway))
    manager.attach_zigbee(service)
    task = asyncio.create_task(service.run())
    if setup:
        async with asyncio.timeout(2):
            while service.state != "running":
                await asyncio.sleep(0.01)
    return manager, service, task


async def finish(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def join(gateway, snapshot):
    gateway.emit(Event("device_joined", device_info=Info(ieee=snapshot["ieee"])))
    gateway.add(snapshot)
    gateway.emit(Event("device_fully_initialized", new_join=True,
                       device_info=Info(ieee=snapshot["ieee"], model=snapshot["model"], manufacturer="Synthetic",
                                        pairing_status=Info(name="INITIALIZED"))))
    await asyncio.sleep(0.1)


async def test_existing_devices_get_channels_and_file_uses_ieee(tmp_path):
    gateway = FakeGateway([plug_snapshot(), contact_snapshot()])
    manager, _, task = await make(tmp_path, gateway)
    names = [(d.name, d.type, d.supla_channel) for d in manager.config.devices]
    assert names == [
        ("plug_z1_zb556601", "onoff", 0),
        ("plug_z1_zb556601_meter", "meter", 1),
        ("door_z_zb556604_contact", "contact", 2),
    ]
    raw = yaml.safe_load((tmp_path / "devices.yaml").read_text())
    assert raw["devices"][0]["transport"] == "zigbee" and raw["devices"][0]["ieee"] == PLUG_IEEE
    assert load_config(tmp_path / "devices.yaml") == manager.config
    supla = yaml.safe_load((tmp_path / "supla" / "supla-device.yaml").read_text())
    assert supla["channels"][0]["source"]["state_topic"] == "m2s/zigbee/0011223344556601/1/onoff/state"
    view = manager.snapshot()
    assert view["devices"][0]["transport"] == "zigbee" and view["devices"][0]["ieee"] == PLUG_IEEE
    assert view["zigbee"]["state"] == "running" and view["zigbee"]["devices"] == 2
    await finish(task)


async def test_sleeping_ms01_gets_one_motion_channel_before_first_report(tmp_path):
    snapshot = sleepy_motion_snapshot()
    gateway = FakeGateway([snapshot])
    manager, _, task = await make(tmp_path, gateway)
    try:
        dev, = manager.config.devices
        assert (dev.ieee, dev.endpoint, dev.type) == (snapshot["ieee"], 1, "motion")
        assert manager.core.sensor_state(dev) is None
        zone = gateway.devices[dev.ieee].cluster(1, 0x0500)
        for status in (1, 0):
            zone.update_attribute(2, status)
            async with asyncio.timeout(2):
                while manager.core.sensor_state(dev) != {"state": status}:
                    await asyncio.sleep(0.01)
        assert await manager.auto_add() == []
        assert manager.config.devices == (dev,)
    finally:
        await finish(task)


async def test_join_without_channel_with_name(tmp_path):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    await manager.start_zigbee_join(60, "none", "Lampka")
    assert gateway.application_controller.permits == [60]
    await join(gateway, bulb_snapshot())
    assert manager.config.devices == ()
    key = zigbee_key(BULB_IEEE)
    assert (key, 1) in manager.config.no_channel
    assert (key, 1, "Lampka") in manager.config.names
    messages = manager.zigbee_view()["join"]["messages"]
    assert "bez kanału" in messages[0]["message"]
    candidate = next(c for c in manager.snapshot()["candidates"] if c["node_id"] == str(key))
    assert candidate["transport"] == "zigbee" and candidate["control"] is not None  # światło sterowane z panelu
    # data sparowania: w widoku urządzeń i sieci Zigbee, zachowana po restarcie łącznika
    paired = manager.paired_dates.get(key)
    assert paired and pairing_dates.PairingDates(tmp_path / pairing_dates.FILE_NAME).get(key) == paired
    assert next(c for c in manager.snapshot()["candidates"] if c["node_id"] == str(key))["control"]["paired_at"] == paired
    assert next(d for d in manager.zigbee_devices_view()["devices"] if d["ieee"] == BULB_IEEE)["paired_at"] == paired
    await finish(task)


@pytest.mark.parametrize("target", ["none", "channel"])
async def test_remote_wakes_after_window_closes_without_replaying_press_or_adding_channel(tmp_path, target):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    app = gateway.application_controller
    ieee = "00:11:22:33:44:55:66:77"
    remote = Info(ieee=ieee, node_desc=None, initializing=False, is_initialized=False, reinterviewing=False)
    remote.schedule_initialize = lambda: setattr(remote, "initializing", True)
    app.devices = {ieee: remote}
    app._is_blocked = lambda _: False
    service._bind_new_remote = AsyncMock()
    try:
        await manager.start_zigbee_join(60, target)
        gateway.emit(Event("device_joined", device_info=remote))
        app.radio_listeners[0].device_init_failure(remote)
        await service.permit(0)
        app.radio_listeners[0].handle_message(remote, 260, 6, 1, 1, b"\x11\x01\x01")
        await asyncio.sleep(0)
        assert manager.zigbee_view()["joining"][0]["status"] == "retrying"
        assert not manager.actions_view()["remotes"]["remotes"]
        model = "TRADFRI on/off switch"
        device = gateway.add({
            "ieee": ieee, "model": model, "manufacturer": "IKEA of Sweden", "power_source": "Battery",
            "logical_type": "EndDevice", "endpoints": {"1": {
                "profile": 260, "device_type": 2080, "in": {"0": {}, "1": {}, "3": {}, "4096": {}},
                "out": [3, 4, 6, 8, 25, 4096],
            }},
        })
        gateway.emit(Event("device_fully_initialized", device_info=Info(
            ieee=ieee, model=model, pairing_status=Info(name="INITIALIZED"))))
        await asyncio.sleep(0.1)
        service._bind_new_remote.assert_awaited_once_with(device.device)
        pilot, = manager.actions_view()["remotes"]["remotes"]
        assert pilot["model_label"] == "IKEA E1743" and pilot["last"] is None
        assert len(pilot["gestures"]) == 5
        device.emit_zha_event({"endpoint_id": 1, "cluster_id": 6, "command": "off", "args": []})
        pilot, = manager.actions_view()["remotes"]["remotes"]
        assert pilot["last"]["key"] == "1:off"
        assert manager.config.devices == () and app.permits == [60, 0]
    finally:
        await finish(task)


async def test_local_plug_control_does_not_turn_meter_into_switch(tmp_path):
    gateway = FakeGateway([plug_snapshot()])
    manager, _, task = await make(tmp_path, gateway, auto_add=False)
    try:
        rows = {c["type"]: c for c in manager.snapshot()["candidates"]}
        assert rows["meter"]["control"] is None
        await manager.device_command(rows["onoff"]["control"]["name"], "on")
        assert gateway.devices[PLUG_IEEE].cluster(1, 6).calls[-1][0] == "on"
        assert not manager.config.devices
    finally:
        await finish(task)


async def test_tongou_ts0011_has_mains_label_and_local_onoff(tmp_path):
    switch = {
        **plug_snapshot(),
        "manufacturer": "_TZ3000_gzvniqjb",
        "model": "TS0011",
        "logical_type": "EndDevice",
        "power_source": "Battery",
        "endpoints": {"1": {"profile": 260, "device_type": 0x0100,
                            "in": {"0": {"0": 3, "7": 3}, "3": {}, "4": {}, "5": {}, "6": {"0": 0}},
                            "out": [10, 25]}},
    }
    gateway = FakeGateway([switch])
    manager, _, task = await make(tmp_path, gateway, auto_add=False)
    client = await web_client(manager)
    try:
        device, = (await (await client.get("/api/zigbee/devices")).json())["devices"]
        assert device["logical_type"] == "EndDevice" and device["power_source"] == "Mains"
        assert not device["pinged"] and device["channels"] == []
        assert device["no_channel_reason"].startswith("obsługiwane, kanał jeszcze niedodany")
        candidate, = (await (await client.get("/api/state")).json())["candidates"]
        assert candidate["supported"] and candidate["type"] == "onoff" and candidate["endpoint"] == 1
        control = candidate["control"]
        assert control["device_info"]["power_source"] == "Mains"
        response = await client.post(f"/api/devices/{control['name']}/command", json={"command": "on"})
        assert response.status == 200
        assert gateway.devices[PLUG_IEEE].cluster(1, 6).calls[-1][0] == "on"
        assert not manager.config.devices
    finally:
        await client.close()
        await finish(task)


async def test_join_with_channel_and_name(tmp_path):
    gateway = FakeGateway([])
    manager, _, task = await make(tmp_path, gateway)
    await manager.start_zigbee_join(60, "channel", "Biurko")
    await join(gateway, plug_snapshot())
    captions = [(d.type, d.caption) for d in manager.config.devices]
    assert captions == [("onoff", "Biurko"), ("meter", "Biurko - licznik")]
    await finish(task)


async def test_mixed_group_and_native_zigbee_group(tmp_path):
    gateway = FakeGateway([bulb_snapshot(BULB_IEEE), bulb_snapshot(BULB2_IEEE)])
    manager, service, task = await make(tmp_path, gateway, auto_add=False)
    matter_bulb = bulb_node()
    matter_bulb["node_id"] = 4
    client = FakeClient()
    manager.matter_client = client
    await manager.core.matter_connected(client, [matter_bulb])
    # Trzy światła bez własnych kanałów tworzą jeden kanał grupy.
    assert not manager.config.devices
    members = [(zigbee_key(BULB_IEEE), 1), (zigbee_key(BULB2_IEEE), 1), (4, 1)]
    group = await manager.create_group("Salon", members)
    assert group.members == tuple(members)
    with pytest.raises(ManagerError, match="należy już"):
        await manager.create_group("Druga", [members[0]], "light_dimmer_group")
    await service.sync_groups()
    zgroups = list(gateway.application_controller.groups.values())
    assert len(zgroups) == 1 and len(zgroups[0].members) == 2
    await manager.device_command(group.name, "on")
    assert zgroups[0].calls == [(6, "on", {})]
    assert client.calls[-1] == ("device_command", (4, 1, 6, "On"))
    await finish(task)


async def test_remove_zigbee_device_without_channel(tmp_path):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    await manager.start_zigbee_join(60, "none")
    await join(gateway, bulb_snapshot())
    key = zigbee_key(BULB_IEEE)
    await manager.remove_node(key)
    assert gateway.removed == [BULB_IEEE]
    assert all(t[0] != key for t in manager.config.no_channel)
    assert manager.paired_dates.get(key) is None
    await finish(task)


async def test_detach_zigbee_channel_keeps_former_ieee(tmp_path):
    gateway = FakeGateway([plug_snapshot()])
    manager, service, task = await make(tmp_path, gateway)
    message = await manager.detach(manager.config.devices[0].name)
    assert "Zigbee" in message
    detached = manager.config.devices[0]
    assert detached.detached and detached.transport == "zigbee"
    raw = yaml.safe_load((tmp_path / "devices.yaml").read_text())
    assert raw["devices"][0]["former_ieee"] == PLUG_IEEE
    # ponowne podłączenie: to samo urządzenie (ten sam adres IEEE) przejmuje kanały
    await manager.replace_device(detached.name, PLUG_KEY)
    assert manager.config.devices[0].node_id == PLUG_KEY and not manager.config.devices[0].detached
    await finish(task)


async def web_client(manager):
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    return client


def z2m_archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue()


@pytest.mark.parametrize("upload", ["files", "zip", "legacy"])
async def test_panel_wizard_takeover_with_names(tmp_path, upload):
    gateway = FakeGateway([])
    restored = []
    manager, service, task = await make(tmp_path, gateway, setup=False)

    async def restorer(settings, data_dir, backup):
        restored.append(backup["channel"])

    service._restorer = restorer
    client = await web_client(manager)
    try:
        state = await (await client.get("/api/state")).json()
        assert state["zigbee"]["state"] == "setup"
        bad = await client.post("/api/zigbee/setup", json={"mode": "takeover", "backup": {"metadata": {}}})
        assert bad.status == 400 and "Open Coordinator Backup" in (await bad.json())["error"]
        names = "devices:\n  '0x0011223344556601':\n    friendly_name: Gniazdko salon\n"
        if upload == "files":
            r = await client.post("/api/zigbee/setup", json={"mode": "takeover", "backup": BACKUP, "names": names})
        else:
            files = {"coordinator_backup.json": json.dumps(BACKUP), "configuration.yaml": names, "log.txt": b"\xff"}
            if upload == "legacy":
                files["devices.yaml"] = names.removeprefix("devices:\n")
                files["configuration.yaml"] = "devices: devices.yaml"
                files = {"data/" + key: value for key, value in files.items()}
            r = await client.post("/api/zigbee/setup/zip", data=z2m_archive(files), headers={"Content-Type": "application/zip"})
        summary = (await r.json())["summary"]
        assert r.status == 200 and summary["channel"] == 15 and summary["names"] == 1
        assert "key" not in json.dumps(summary).replace("coordinator_ieee", "")
        async with asyncio.timeout(2):
            while service.state != "running":
                await asyncio.sleep(0.01)
        assert restored == [15]
        r = await client.post("/api/zigbee/setup", json={"mode": "new", "channel": 20})
        assert r.status == 400  # kreator tylko raz
        # urządzenie z kopii odzywa się i dostaje nazwę z Zigbee2MQTT
        await join(gateway, plug_snapshot())
        assert manager.config.devices[0].caption == "Gniazdko salon"
    finally:
        await client.close()
        await finish(task)


async def test_panel_permit_scan_channel_map_and_diagnostics(tmp_path):
    gateway = FakeGateway([plug_snapshot()])
    manager, service, task = await make(tmp_path, gateway)
    client = await web_client(manager)
    try:
        r = await client.post("/api/zigbee/permit", json={"seconds": 60, "target": "channel", "name": ""})
        assert r.status == 200 and gateway.application_controller.permits == [60]
        state = await (await client.get("/api/state")).json()
        assert state["zigbee"]["permit_left"] > 0 and state["zigbee"]["join"]["target"] == "channel"
        r = await client.post("/api/zigbee/permit", json={"seconds": "x"})
        assert r.status == 400
        scan = await (await client.post("/api/zigbee/energy-scan", json={})).json()
        assert scan["best"][0] == 20
        r = await client.post("/api/zigbee/channel", json={"channel": 20})
        assert r.status == 200 and gateway.application_controller.moved_to == [20]
        data = await (await client.get("/api/zigbee-map")).json()
        assert data["network"] == "zigbee" and any(n["label"] == "Plug Z1" for n in data["nodes"])
        data = await (await client.post("/api/zigbee-map/refresh", json={})).json()
        assert data["refresh"]["at"]
        r = await client.get(f"/api/nodes/{PLUG_KEY}/diagnostics")
        assert r.status == 200 and "zigbee-0011223344556601.json" in r.headers["Content-Disposition"]
        assert (await r.json())["transport"] == "zigbee"
        r = await client.post("/api/zigbee/names", json={"text": "'0x0011223344556604':\n  friendly_name: Drzwi\n"})
        assert (await r.json())["added"] == 1
    finally:
        await client.close()
        await finish(task)


async def test_panel_without_zigbee(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    client = await web_client(manager)
    try:
        state = await (await client.get("/api/state")).json()
        assert state["zigbee"] == {"enabled": False, "state": "disabled"}
        r = await client.post("/api/zigbee/permit", json={"seconds": 60})
        assert r.status == 400 and "wyłączona" in (await r.json())["error"]
    finally:
        await client.close()


async def test_zigbee_device_view_settings_info_and_reconfigure(tmp_path):
    snapshot = bulb_snapshot()
    snapshot["endpoints"]["1"]["in"]["6"]["16387"] = 1
    gateway = FakeGateway([snapshot])
    manager, service, task = await make(tmp_path, gateway)
    view = next(d for d in manager.snapshot()["devices"] if d["type"] == "light_cct")
    assert view["settings"] == {"startup_onoff": {"value": "on"}}
    assert view["can_reconfigure"] and view["can_read_settings"] and view["transition"] == 0.3
    info = view["device_info"]
    assert info["lqi"] == 180 and info["rssi"] == -60 and info["nwk"] == "0x2b3c" and info["ieee"] == BULB_IEEE
    assert view["last_seen"] == snapshot["last_seen"]
    result = await manager.apply_setting(view["name"], "startup_onoff", "off")
    assert result["ok"] and gateway.devices[BULB_IEEE].cluster(1, 6).cache[0x4003] == 0
    message = await manager.zigbee_reconfigure(zigbee_key(BULB_IEEE))
    assert "zakończone" in message and gateway.reinterviewed == [BULB_IEEE]
    await finish(task)


async def test_zigbee_device_list_with_and_without_channels(tmp_path):
    """Lista wszystkich urządzeń Zigbee: kanały, światło bez kanału, nieobsługiwane i nierozpoznane do końca."""
    other = {**bulb_snapshot(BULB2_IEEE), "model": "Mystery", "logical_type": "EndDevice", "power_source": "Battery",
             "endpoints": {"1": {"profile": 260, "device_type": 0x0007, "in": {"0": {}, "1": {"33": 150}}, "out": []}}}
    fresh = {**contact_snapshot(), "ieee": "00:11:22:33:44:55:66:09", "model": None, "initialized": False}
    gateway = FakeGateway([plug_snapshot(), other, fresh])
    manager, service, task = await make(tmp_path, gateway)
    await manager.start_zigbee_join(60, "none", "Lampka")
    await join(gateway, bulb_snapshot())
    client = await web_client(manager)
    try:
        data = await (await client.get("/api/zigbee/devices")).json()
        assert data["running"] and len(data["devices"]) == 4  # bez koordynatora
        rows = {d["ieee"]: d for d in data["devices"]}
        plug = rows[PLUG_IEEE]
        assert [(c["supla_channel"], c["type"]) for c in plug["channels"]] == [(0, "onoff"), (1, "meter")]
        assert plug["no_channel_reason"] is None and not plug["can_remove"] and not plug["can_rename"]
        assert plug["nwk"] == "0x1a2b" and plug["lqi"] == 200 and plug["logical_type"] == "Router"
        assert plug["available"] and plug["firmware"] == "1.2.3" and plug["node_id"] == str(PLUG_KEY)
        bulb = rows[BULB_IEEE]
        assert bulb["name"] == "Lampka" and bulb["channels"] == [] and bulb["can_remove"] and bulb["can_rename"]
        assert bulb["no_channel_reason"] == "bez kanału SUPLA (wybór w panelu)"
        assert bulb["pending"] == [{"endpoint": 1, "type": "light_cct", "reason": "bez kanału SUPLA (wybór w panelu)",
                                    "can_add": True, "remote": False}]
        assert bulb["identify"]  # światło bez kanału jest sterowane z panelu - „Znajdź” przez jego nazwę
        assert rows[BULB2_IEEE]["no_channel_reason"] == "typ urządzenia jeszcze nieobsługiwany"
        assert rows[BULB2_IEEE]["power_source"] == "Battery" and not rows[BULB2_IEEE]["pending"][0]["can_add"]
        assert rows[fresh["ieee"]]["no_channel_reason"].startswith("rozpoznanie niedokończone")
        assert not rows[fresh["ieee"]]["initialized"] and not rows[fresh["ieee"]]["can_rename"]
        assert "key" not in json.dumps(data)
        # dostępność według łącznika (brak odpowiedzi na pytania) ma pierwszeństwo przed zha
        service._health_of(PLUG_IEEE).offline = True
        plug = next(d for d in (await (await client.get("/api/zigbee/devices")).json())["devices"] if d["ieee"] == PLUG_IEEE)
        assert plug["zha_available"] and not plug["available"] and plug["health"]["offline"]
    finally:
        await client.close()
        await finish(task)


async def test_zigbee_device_list_without_zigbee(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    client = await web_client(manager)
    try:
        assert await (await client.get("/api/zigbee/devices")).json() == {"enabled": False, "running": False, "devices": []}
        anonymous = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)))
        await anonymous.start_server()
        try:
            assert (await anonymous.get("/api/zigbee/devices")).status == 401
        finally:
            await anonymous.close()
    finally:
        await client.close()


async def test_native_dimmer_group_ignores_temperature(tmp_path):
    from zigbee_fakes import dimmer_snapshot

    bulbs = [dict(dimmer_snapshot(), ieee=ieee) for ieee in (BULB_IEEE, BULB2_IEEE)]
    gateway = FakeGateway(bulbs)
    manager, service, task = await make(tmp_path, gateway, auto_add=False)
    try:
        members = [(zigbee_key(b["ieee"]), 11) for b in bulbs]
        group = await manager.create_group("Jasność", members, "light_dimmer_group")
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        assert await manager.core.set_light(group, 60, 30)
        assert [cluster for cluster, _, _ in native.calls] == [8]
    finally:
        await finish(task)


async def test_z2m_bad_archive_keeps_wizard_open(tmp_path, monkeypatch):
    manager, service, task = await make(tmp_path, FakeGateway([]), setup=False)
    client = await web_client(manager)
    path = "/api/zigbee/setup/zip"
    headers = {"Content-Type": "application/zip"}
    key = "coordinator_backup.json"
    backup = json.dumps(BACKUP)
    try:
        assert (await client.post(path, json={})).status == 415
        assert (await client.post("/api/zigbee/setup", headers=headers, data=b"x")).status == 415
        for data in (
            b"bad",
            z2m_archive({"configuration.yaml": "devices: {}"}),
            z2m_archive({key: backup, "other/" + key: backup}),
            z2m_archive({"../" + key: backup}),
            z2m_archive({key: "secret!"}),
            z2m_archive({key: "{}"}),
            z2m_archive({key: backup, "configuration.yaml": "password: [secret!"}),
            z2m_archive({key: backup, "devices.yaml": b"x" * (2 * 1024 * 1024 + 1)}),
        ):
            response = await client.post(path, headers=headers, data=data)
            assert response.status == 400
            assert "secret!" not in (await response.json())["error"]
            assert not service.configured()
        monkeypatch.setattr("m2s_bridge.web.MAX_Z2M_ZIP", 8)
        response = await client.post(path, headers=headers, data=b"123456789", chunked=True)
        assert response.status == 400 and "8 MiB" in (await response.json())["error"]
        assert not service.configured()
    finally:
        await client.close()
        await finish(task)


def test_damaged_pairing_dates_file_does_not_stop_bridge(tmp_path):
    path = tmp_path / pairing_dates.FILE_NAME
    path.write_text("[uszkodzony", encoding="utf-8")
    dates = pairing_dates.PairingDates(path)
    assert dates.get(1) is None
    dates.set_now(1)
    assert pairing_dates.PairingDates(path).get(1) == dates.get(1)

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Maksymalna jasność światła Zigbee: 100% z SUPLA = ustawiony procent w lampie, w obie strony (atrapy)."""

import json
from contextlib import asynccontextmanager

import pytest

from m2s_bridge import light
from m2s_bridge import zigbee_model as zm
from m2s_bridge.config import zigbee_key
from m2s_bridge.manager import ManagerError
from m2s_bridge.zigbee import LIMITS_NAME, ZigbeeService

from test_light import bulb_node
from test_zigbee_groups import settled
from test_zigbee_manager import finish, make as make_manager, web_client
from test_zigbee_service import BULB_KEY, PLUG_KEY, SETTINGS, bulb_service, make_core, started, stop
from test_zigbee_service import data_dir  # noqa: F401 (fixture)
from zigbee_fakes import BULB2_IEEE, BULB_IEEE, FakeGateway, bulb_snapshot, dimmer_snapshot, factory_for, plug_snapshot

BULB2_KEY = zigbee_key(BULB2_IEEE)
ON_LEVEL, STARTUP_LEVEL = 0x0011, 0x4000


def level_of(core, node_id=BULB_KEY, endpoint=1):
    return core.nodes[node_id]["attributes"][f"{endpoint}/8/0"]


@asynccontextmanager
async def lamp(data_dir, snapshot=None, percent=96):
    core, gateway, service, task = await bulb_service(data_dir, snapshot)
    try:
        if percent is not None:
            await service.set_max_brightness(BULB_KEY, 1, percent)
        yield core, gateway.devices[BULB_IEEE].cluster(1, 8), service
    finally:
        await stop(task)


@asynccontextmanager
async def pair(data_dir, limits, third=False):
    """Grupa WW ze światłami BULB i BULB2 (opcjonalnie trzecim, niedostępnym) i podanymi ograniczeniami."""
    offline = {**dimmer_snapshot(), "available": False}
    members = [{"ieee": BULB_IEEE, "endpoint": 1}, {"ieee": BULB2_IEEE, "endpoint": 1}]
    snapshots = [bulb_snapshot(level=100), bulb_snapshot(BULB2_IEEE, level=100)]
    if third:
        members.append({"ieee": offline["ieee"], "endpoint": 11})
        snapshots.append(offline)
    (data_dir / LIMITS_NAME).write_text(json.dumps(limits))
    core, recorder = make_core({
        "name": "salon", "type": "light_dimmer_group", "supla_channel": 0, "members": members,
    })
    gateway = FakeGateway(snapshots)
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    try:
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        assert len(native.members) == len(members)
        yield core, recorder, gateway, service, native
    finally:
        await stop(task)


# --- przeliczenie -----------------------------------------------------------------------------------


@pytest.mark.parametrize("percent", [100, 96, 90, 50, 10])
def test_conversion_is_monotonic_and_within_limit(percent):
    limit = zm.limit_level(percent)
    raw = [zm.to_raw_level(level, limit) for level in range(1, 255)]
    assert raw == sorted(raw) and raw[0] == 1 and raw[-1] == limit
    assert min(raw[1:]) >= 2  # surowe 1 gasi lampę przy MoveToLevelWithOnOff
    assert zm.to_logical_level(limit, limit) == 254
    assert all(1 <= zm.to_logical_level(value, limit) <= 254 for value in range(1, 255))
    assert zm.to_logical_level(254, limit) == 254
    for special in (0, 255):
        assert zm.to_raw_level(special, limit) == zm.to_logical_level(special, limit) == special


def test_known_values():
    assert zm.limit_level(96) == 244 and zm.limit_level(100) == 254 and zm.limit_level(10) == 25
    assert zm.to_raw_level(127, 244) == 122 and zm.to_logical_level(122, 244) == 127


@pytest.mark.parametrize("percent", [96, 90, 50, 10])
async def test_every_percent_comes_back_unchanged(data_dir, percent):
    async with lamp(data_dir, percent=percent) as (core, cluster, service):
        dev, = core.devices
        for wanted in [*range(1, 101), *range(99, 0, -1)]:
            assert await core.set_light(dev, wanted, None)
            await service.reconcile()
            assert core.light_state(dev)["brightness"] == wanted and core.state_of(dev) == 1
            assert cluster.get(0) <= zm.limit_level(percent)
            cluster.update_attribute(0, cluster.get(0))  # raport tej samej wartości z lampy
            await service.reconcile()
            assert core.light_state(dev)["brightness"] == wanted


# --- komendy i raporty ------------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["MoveToLevel", "MoveToLevelWithOnOff"])
async def test_command_uses_raw_level_and_core_sees_logical(data_dir, command):
    async with lamp(data_dir) as (core, cluster, service):
        for level, raw in [(254, 244), (127, 122), (3, 3), (1, 1)]:
            await service.device_command(BULB_KEY, 1, 8, command, {"level": level})
            assert cluster.calls[-1][1]["level"] == raw == cluster.get(0)
            assert service._level_changes[BULB_IEEE, 1][0] == raw
            await service.reconcile()
            assert level_of(core) == level
            assert service.snapshot(BULB_KEY)["endpoints"]["1"]["in"]["8"]["0"] == raw


async def test_other_light_and_no_limit_stay_unscaled(data_dir):
    async with lamp(data_dir, percent=None) as (core, cluster, service):
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevel", {"level": 253})
        await service.reconcile()
        assert cluster.calls[-1][1]["level"] == 253 == level_of(core)
        assert service.max_brightness(BULB_KEY, 1) == 100 and not service._sent_levels


async def test_reports_and_remote_above_limit(data_dir):
    async with lamp(data_dir) as (core, cluster, service):
        for raw, percent in [(244, 100), (254, 100), (122, 50), (61, 25)]:
            cluster.update_attribute(0, raw)
            await service.reconcile()
            assert core.light_state(core.devices[0])["brightness"] == percent
        assert not cluster.calls  # pilot powyżej ograniczenia nie wywołuje korekty


async def test_transition_check_compares_logical_percent(data_dir, monkeypatch):
    monkeypatch.setattr("m2s_bridge.zigbee.LEVEL_REPORT_GRACE_SEC", 0.02)
    async with lamp(data_dir, percent=10) as (core, cluster, service):
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevel", {"level": 254})
        cluster.update_attribute(0, 25)
        await settled(service)
        assert not cluster.reads and level_of(core) == 254
        # Surowe 24 i 25 to dla SUPLA 96% i 100%, więc sprzeczny raport wymaga odczytu.
        cluster.device[0] = 25
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevel", {"level": 254})
        cluster.update_attribute(0, 24)
        await service.reconcile()
        assert level_of(core) == 254  # w czasie przejścia obowiązuje cel
        await settled(service)
        assert cluster.reads == [[0]] and level_of(core) == 254


async def test_off_during_transition_keeps_logical_target(data_dir):
    async with lamp(data_dir) as (core, cluster, service):
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevelWithOnOff", {"level": 254, "transitionTime": 3})
        cluster.update_attribute(0, 15)
        await service.device_command(BULB_KEY, 1, 6, "Off")
        await service.reconcile()
        assert cluster.get(0) == 244 and level_of(core) == 254


# --- ustawienia w urządzeniu ------------------------------------------------------------------------


@pytest.mark.parametrize("attribute", [ON_LEVEL, STARTUP_LEVEL])
@pytest.mark.parametrize("percent", [96, 10])
async def test_settings_are_scaled_both_ways(data_dir, attribute, percent):
    snapshot = bulb_snapshot()
    snapshot["endpoints"]["1"]["in"]["8"][str(attribute)] = 254
    path = f"1/8/{attribute}"
    async with lamp(data_dir, snapshot, percent) as (core, cluster, service):
        assert core.nodes[BULB_KEY]["attributes"][path] == 254
        for wanted in (254, 127, 13):
            await service.write_attribute(BULB_KEY, path, wanted)
            assert cluster.get(attribute) == zm.to_raw_level(wanted, zm.limit_level(percent))
            assert await service.read_attribute(BULB_KEY, path) == wanted
            await service.reconcile()
            assert core.nodes[BULB_KEY]["attributes"][path] == wanted
        await service.write_attribute(BULB_KEY, path, None)
        assert cluster.get(attribute) == 0xFF and await service.read_attribute(BULB_KEY, path) is None
        await service.reconcile()
        assert core.nodes[BULB_KEY]["attributes"][path] is None
        if attribute == STARTUP_LEVEL:
            await service.write_attribute(BULB_KEY, path, 0)
            assert cluster.get(attribute) == 0 == await service.read_attribute(BULB_KEY, path)


async def test_setting_from_panel_is_confirmed(data_dir):
    snapshot = bulb_snapshot()
    snapshot["endpoints"]["1"]["in"]["8"][str(ON_LEVEL)] = 255
    async with lamp(data_dir, snapshot, 50) as (core, cluster, service):
        for wanted in range(1, 101):
            result, = await core.apply_setting(core.devices[0], "on_level", wanted)
            assert result["status"] == "ok" and result["value"] == wanted, result
            assert cluster.get(ON_LEVEL) <= 127


# --- grupy ------------------------------------------------------------------------------------------


async def test_group_with_different_limits_uses_separate_level_commands(data_dir):
    async with pair(data_dir, {BULB_IEEE: {"1": 96}}) as (core, recorder, gateway, service, native):
        await core.handle_mqtt("m2s/group/salon/set", b"100 0")
        first, second = [gateway.devices[i].cluster(1, 8) for i in (BULB_IEEE, BULB2_IEEE)]
        assert not native.calls
        assert [c.calls[-1][1]["level"] for c in (first, second)] == [244, 254]
        await service.reconcile()
        assert recorder.last("m2s/group/salon/state").split()[:2] == ["1", "100"]
        with pytest.raises(zm.ZigbeeError, match="maksymalną jasność"):
            await service.group_command("salon", [], 8, "MoveToLevel", {"level": 100})
        assert not native.calls
        await core.handle_mqtt("m2s/group/salon/set", b"0 0")
        assert [name for _, name, _ in native.calls] == ["off"]
        assert not gateway.devices[BULB_IEEE].cluster(1, 6).calls


async def test_group_with_equal_limits_sends_one_raw_frame(data_dir):
    limits = {BULB_IEEE: {"1": 90}, BULB2_IEEE: {"1": 90}}
    async with pair(data_dir, limits) as (core, recorder, gateway, service, native):
        for percent in (100, 42):
            await core.handle_mqtt("m2s/group/salon/set", b"%d 0" % percent)
            raw = zm.to_raw_level(light.percent_to_level(percent), 229)
            assert native.calls[-1][2]["level"] == raw
            await service.reconcile()
            assert recorder.last("m2s/group/salon/state").split()[:2] == ["1", str(percent)]
            for ieee in limits:
                assert gateway.devices[ieee].cluster(1, 8).get(0) == raw
                assert not gateway.devices[ieee].cluster(1, 8).calls
        assert len(native.calls) == 2


async def test_unavailable_member_with_other_limit_blocks_multicast(data_dir):
    limits = {BULB_IEEE: {"1": 90}, BULB2_IEEE: {"1": 90}}
    async with pair(data_dir, limits, third=True) as (core, _, gateway, service, native):
        await core.handle_mqtt("m2s/group/salon/set", b"100 0")
        assert not native.calls
        assert [gateway.devices[i].cluster(1, 8).calls[-1][1]["level"] for i in limits] == [229, 229]


# --- zmiana ustawienia, zapis, usunięcie ------------------------------------------------------------


async def test_new_limit_dims_brighter_light_once(data_dir):
    async with lamp(data_dir, bulb_snapshot(level=254), None) as (core, cluster, service):
        assert await service.set_max_brightness(BULB_KEY, 1, 90) is None
        (name, args), = cluster.calls
        assert name == "move_to_level" and args["level"] == 229
        await service.reconcile()
        assert level_of(core) == 254
        assert await service.set_max_brightness(BULB_KEY, 1, 95) is None  # luźniejsze - bez komendy
        await service.reconcile()
        assert len(cluster.calls) == 1 and level_of(core) == 241  # 229 z 241


async def test_new_limit_republishes_and_skips_dark_light(data_dir):
    async with lamp(data_dir, bulb_snapshot(level=127), None) as (core, cluster, service):
        await service.set_max_brightness(BULB_KEY, 1, 50)
        assert level_of(core) == 254 and not cluster.calls
        await service.set_max_brightness(BULB_KEY, 1, 100)
        assert level_of(core) == 127 and not cluster.calls
    async with lamp(data_dir, bulb_snapshot(on=False, level=254), 50) as (core, cluster, service):
        assert not cluster.calls


async def test_radio_error_keeps_setting(data_dir):
    async with lamp(data_dir, bulb_snapshot(level=254), None) as (core, cluster, service):
        cluster.fail = TimeoutError()
        assert await service.set_max_brightness(BULB_KEY, 1, 90)
        assert service.max_brightness(BULB_KEY, 1) == 90
        assert json.loads((data_dir / LIMITS_NAME).read_text()) == {BULB_IEEE: {"1": 90}}


async def test_limit_survives_restart_and_is_removed_with_device(data_dir):
    async with lamp(data_dir):
        assert (data_dir / LIMITS_NAME).stat().st_mode & 0o077 == 0
    async with lamp(data_dir, bulb_snapshot(level=244), None) as (core, cluster, service):
        assert service.max_brightness(BULB_KEY, 1) == 96
        assert level_of(core) == 254  # już pierwszy stan po starcie jest przeliczony
        assert service.diagnostics(BULB_KEY)["max_brightness"] == {"1": 96}
        await service.remove(BULB_KEY)
        assert service.max_brightness(BULB_KEY, 1) == 100
        assert json.loads((data_dir / LIMITS_NAME).read_text()) == {}


@pytest.mark.parametrize("text", [
    "nie json", "[]", json.dumps({BULB_IEEE: 5}),
    json.dumps({BULB_IEEE: {"1": 5, "x": 90, "2": True, "3": "90", "4": 100}}),
])
async def test_damaged_file_is_ignored(data_dir, text):
    (data_dir / LIMITS_NAME).write_text(text)
    async with lamp(data_dir, percent=None) as (_, _, service):
        assert not service._limits


# --- API --------------------------------------------------------------------------------------------


async def test_panel_api(tmp_path):
    gateway = FakeGateway([bulb_snapshot(level=254), bulb_snapshot(BULB2_IEEE), plug_snapshot()])
    manager, service, task = await make_manager(tmp_path, gateway)
    client = await web_client(manager)
    url = f"/api/nodes/{BULB_KEY}/max-brightness"
    try:
        for percent in (9, 101, 95.5, "90", True):
            r = await client.post(url, json={"endpoint": 1, "percent": percent})
            assert r.status == 400 and "10-100" in (await r.json())["error"], percent
        for endpoint in (None, "1", True):
            assert (await client.post(url, json={"endpoint": endpoint, "percent": 90})).status == 400
        r = await client.post(url, json={"endpoint": 7, "percent": 90})
        assert r.status == 400 and "regulacji jasności" in (await r.json())["error"]
        r = await client.post(f"/api/nodes/{PLUG_KEY}/max-brightness", json={"endpoint": 1, "percent": 90})
        assert r.status == 400 and "regulacji jasności" in (await r.json())["error"]
        await manager.core.matter_connected(manager.matter_client, [bulb_node(3)])
        r = await client.post("/api/nodes/3/max-brightness", json={"endpoint": 1, "percent": 90})
        assert r.status == 400 and "Zigbee" in (await r.json())["error"]
        assert not (tmp_path / "zigbee" / LIMITS_NAME).exists()

        r = await client.post(url, json={"endpoint": 1, "percent": 96})
        data = await r.json()
        assert r.status == 200 and data["ok"] and data["percent"] == 96
        views = {d["node_id"]: d for d in (await (await client.get("/api/state")).json())["devices"]}
        assert views[str(BULB_KEY)]["max_brightness"] == 96 and views[str(BULB_KEY)]["can_set_max_brightness"]
        assert "max_brightness" not in views[str(PLUG_KEY)]
        assert not any("max_brightness" in v for v in views.values() if v["transport"] == "matter")

        gateway.devices[BULB_IEEE].cluster(1, 8).fail = TimeoutError()
        r = await client.post(url, json={"endpoint": 1, "percent": 50})
        data = await r.json()
        assert r.status == 200 and not data["ok"] and "Zapisano, ale" in data["message"]
        assert service.max_brightness(BULB_KEY, 1) == 50
        r = await client.post(url, json={"endpoint": 1, "percent": None})
        assert (await r.json())["ok"] and service.max_brightness(BULB_KEY, 1) == 100
    finally:
        await client.close()
        await finish(task)


async def test_group_members_carry_the_setting(tmp_path):
    gateway = FakeGateway([bulb_snapshot(), bulb_snapshot(BULB2_IEEE)])
    manager, service, task = await make_manager(tmp_path, gateway, auto_add=False)
    try:
        await manager.create_group("Salon", [(BULB_KEY, 1), (BULB2_KEY, 1)])
        await manager.set_max_brightness(BULB_KEY, 1, 90)
        view = next(d for d in manager.snapshot()["devices"] if d.get("members"))
        assert [m["device"]["max_brightness"] for m in view["members"]] == [90, 100] and "max_brightness" not in view
        with pytest.raises(ManagerError):
            await manager.set_max_brightness(3, 1, 90)
    finally:
        await finish(task)


async def test_panel_api_needs_password(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from m2s_bridge.web import create_app

    manager, service, task = await make_manager(tmp_path, FakeGateway([bulb_snapshot()]))
    client = TestClient(TestServer(create_app(manager, None)))
    await client.start_server()
    try:
        r = await client.post(f"/api/nodes/{BULB_KEY}/max-brightness", json={"endpoint": 1, "percent": 90})
        assert r.status == 403 and service.max_brightness(BULB_KEY, 1) == 100
    finally:
        await client.close()
        await finish(task)


# --- samo włączenie światła pamiętającego poziom ponad maksimum -----------------------------------


@pytest.mark.parametrize("command", ["On", "Toggle"])
async def test_plain_on_does_not_restore_level_above_limit(data_dir, command):
    async with lamp(data_dir, bulb_snapshot(on=False, level=254), 50) as (core, cluster, service):
        await service.device_command(BULB_KEY, 1, 6, command)
        (name, args), = cluster.calls
        assert name == "move_to_level_with_on_off" and args["level"] == 127
        await service.reconcile()
        assert level_of(core) == 254 and core.nodes[BULB_KEY]["attributes"]["1/6/0"] is True
        await service.device_command(BULB_KEY, 1, 6, "Off")
        await service.device_command(BULB_KEY, 1, 6, "On")  # poziom już w granicy - zwykłe On
        assert len(cluster.calls) == 1


async def test_plain_on_within_limit_stays_on(data_dir):
    async with lamp(data_dir, bulb_snapshot(on=False, level=100), 50) as (core, cluster, service):
        await service.device_command(BULB_KEY, 1, 6, "On")
        assert not cluster.calls


async def test_group_on_goes_separately_while_member_is_above_limit(data_dir):
    async with pair(data_dir, {BULB_IEEE: {"1": 50}}) as (core, recorder, gateway, service, native):
        level = gateway.devices[BULB_IEEE].cluster(1, 8)
        assert not service.group_over_limit("salon")
        level.update_attribute(0, 254)
        assert service.group_over_limit("salon")
        with pytest.raises(zm.ZigbeeError, match="ponad swoje maksimum"):
            await service.group_command("salon", [], 6, "On")
        group = next(d for d in core.devices if d.name == "salon")
        assert await core.send_command(group, "On")
        assert not native.calls
        assert level.calls[-1][1]["level"] == 127
        assert not service.group_over_limit("salon")

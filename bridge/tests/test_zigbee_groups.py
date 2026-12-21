# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Wspólne polecenia grup świateł Matter i Zigbee na atrapach kontrolerów."""

import asyncio
from types import SimpleNamespace

import pytest

from m2s_bridge import light
from m2s_bridge.zigbee import ZigbeeService

from test_light_rgb import cws_at
from test_zigbee_service import BULB_KEY, SETTINGS, MatterSender, bulb_service, make_core, started, stop
from test_zigbee_service import data_dir  # noqa: F401 (fixture)
from zigbee_fakes import BULB_IEEE, BULB2_IEEE, FakeGateway, bulb_snapshot, dimmer_snapshot, factory_for


@pytest.mark.parametrize(
    ("kind", "first_zigbee", "first_endpoint", "state", "native_commands", "matter_commands"),
    [
        (
            "light_dimmer_group", dimmer_snapshot, 11, "1 100",
            ["move_to_level_with_on_off"], ["MoveToLevelWithOnOff"],
        ),
        (
            "light_group", bulb_snapshot, 1, "1 50 75",
            ["move_to_color_temp", "move_to_level_with_on_off"],
            ["MoveToColorTemperature", "MoveToLevelWithOnOff"],
        ),
    ],
)
async def test_mixed_group_sends_one_native_frame_per_shared_control(
    data_dir, kind, first_zigbee, first_endpoint, state, native_commands, matter_commands,
):
    first = first_zigbee()
    core, recorder = make_core({
        "name": "salon", "type": kind, "supla_channel": 0,
        "members": [
            {"ieee": first["ieee"], "endpoint": first_endpoint},
            {"ieee": BULB2_IEEE, "endpoint": 1},
            {"node_id": 4, "endpoint": 1},
        ],
    })
    gateway = FakeGateway([first, bulb_snapshot(BULB2_IEEE)])
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    matter = MatterSender()
    await core.matter_connected(matter, [cws_at(4, **{"1/768/8": light.COLOR_MODE_HS, "1/8/0": 64})])
    assert recorder.last("m2s/group/salon/state").split()[:2] == ["1", "25"]
    task = await started(service)
    try:
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        assert native.name == "m2s:salon" and len(native.members) == 2
        assert recorder.last("m2s/group/salon/state") == state
        await core.handle_mqtt("m2s/group/salon/set", b"42 95")
        assert [command for _, command, _ in native.calls] == native_commands
        assert [(node, command) for node, _, command, _ in matter.sent] == [
            (4, command) for command in matter_commands
        ]
        assert gateway.devices[first["ieee"]].cluster(first_endpoint, 8).calls == []
        assert gateway.devices[BULB2_IEEE].cluster(1, 8).calls == []
        assert gateway.devices[BULB2_IEEE].cluster(1, 768).calls == []
        assert native.calls[-1][2]["level"] == matter.sent[-1][3]["level"] == light.percent_to_level(42)
    finally:
        await stop(task)


def tradfri(ieee=BULB_IEEE, *, temperature=350):
    return {**bulb_snapshot(ieee, on=False, level=8, mireds=temperature),
            "manufacturer": "IKEA of Sweden", "model": "TRADFRI bulb GU10 WS 345lm"}


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("same", [(8, 3)]),
        ("compact", [(8, 3)]),
        ("unknown_mode", [(768, 0), (8, 3)]),
        ("unconfirmed", [(768, 0), (8, 3)]),
        ("invalid", [(768, 0), (8, 3)]),
        ("different", [(768, 0), (8, 3)]),
        ("color", [(768, 0), (8, 3)]),
        ("missing", [(768, 0), (8, 3)]),
        ("offline", [(768, 0), (8, 3)]),
        ("other_vendor", [(768, 3), (8, 3)]),
    ],
)
async def test_tradfri_group_avoids_two_simultaneous_transitions(data_dir, other, expected):
    """SUPLA wysyła obie liczby także przy samym rozjaśnianiu grupy."""
    first, second = tradfri(), bulb_snapshot(BULB2_IEEE, on=False, mireds=350)
    if other == "other_vendor":
        first["manufacturer"] = "Synthetic"
    elif other == "compact":
        first["model"] = "TRADFRIbulbGU10WS345lm"
    color = second["endpoints"]["1"]["in"]["768"]
    if other == "color":
        color.update({"0": 42, "1": 80, "8": 0, "16394": 17})
    elif other == "different":
        color["7"] = 454
    elif other == "missing":
        del color["7"]
    elif other == "unknown_mode":
        del color["8"]
    elif other == "invalid":
        first["endpoints"]["1"]["in"]["768"]["7"] = 454
        color["7"] = 500
    bulbs = [first, second]
    if other == "offline":
        bulbs.append({**tradfri("00:11:22:33:44:55:66:06"), "available": False})
    core, _ = make_core({
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"ieee": bulb["ieee"], "endpoint": 1} for bulb in bulbs],
    })
    gateway = FakeGateway(bulbs)
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    try:
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        assert len(native.members) == len(bulbs)
        for bulb, event in zip((first, second), ("attribute_report", "attribute_read")):
            if other == "unconfirmed" and bulb is second:
                continue
            cluster = gateway.devices[bulb["ieee"]].cluster(1, 768)
            data = SimpleNamespace(device_ieee=bulb["ieee"], endpoint_id=1, attribute_id=7,
                                   value=cluster.get(7), data_type=int)
            for cb in cluster.listeners[event]:
                cb(data)
        message = b"100 0" if other == "invalid" else b"100 51"
        await core.handle_mqtt("m2s/group/salon/set", message)
        assert [(cluster, args["transition_time"]) for cluster, _, args in native.calls] == expected
        assert native.calls[-1][2]["level"] == 254
        if other == "different":
            # Pamięć po multicast wskazuje zadaną biel, ale żadna lampa jej nie potwierdziła.
            await service.reconcile()
            native.calls.clear()
            await core.handle_mqtt("m2s/group/salon/set", message)
            assert [(cluster, args["transition_time"]) for cluster, _, args in native.calls] == expected
        # Sama biel nadal korzysta z czasu przejścia, zgaszenie to tylko Off.
        native.calls.clear()
        group, = core.devices
        await core.set_light(group, None, 25)
        await core.set_light(group, 0, 25)
        assert [(command, args.get("transition_time")) for _, command, args in native.calls] == [
            ("move_to_color_temp", 3), ("off", None),
        ]
    finally:
        await stop(task)


@pytest.mark.parametrize(("color", "rgb"), [(False, None), (True, None), (True, (255, 0, 0))])
async def test_tradfri_unicast_combined_change_only_shortens_color(data_dir, color, rgb):
    from test_zigbee_service import BULB_DEVICE

    bulb = tradfri()
    if color:
        bulb["endpoints"]["1"]["in"]["768"].update({"0": 42, "1": 80, "16394": 17})
    dev = {**BULB_DEVICE, "type": "light_rgb" if color else "light_cct", "transition": 9}
    core, gateway, service, task = await bulb_service(data_dir, bulb, devices=(dev,))
    try:
        lamp, = core.devices
        if color:
            await core.set_light_rgb(lamp, 82, 25, rgb)
        else:
            await core.set_light(lamp, 82, 25)
        target = gateway.devices[BULB_IEEE]
        color_cmd, = target.cluster(1, 768).calls
        level_cmd, = target.cluster(1, 8).calls
        assert color_cmd[0] == ("move_to_hue_and_saturation" if rgb else "move_to_color_temp")
        assert color_cmd[1]["transition_time"] == 0
        assert level_cmd[1]["transition_time"] == 9
        await service.reconcile()
        if color:
            await core.set_light_rgb(lamp, 82, 76, None)
        else:
            await core.set_light(lamp, 82, 76)
        assert target.cluster(1, 768).calls[-1][1]["transition_time"] == 9
        assert len(target.cluster(1, 8).calls) == 1
    finally:
        await stop(task)


@pytest.mark.parametrize("transition", [0, 7])
async def test_tradfri_in_rgb_group_keeps_matter_transitions(data_dir, transition):
    first, second = tradfri(), tradfri(BULB2_IEEE)
    for bulb in (first, second):
        bulb["model"] = "TRADFRI bulb E27 CWS 806lm"
        bulb["endpoints"]["1"]["in"]["768"].update({"0": 45, "1": 40, "16394": 17})
    core, _ = make_core({
        "name": "salon", "type": "light_rgb_group", "supla_channel": 0, "transition": transition,
        "members": [{"ieee": bulb["ieee"], "endpoint": 1} for bulb in (first, second)]
                   + [{"node_id": 4, "endpoint": 1}],
    })
    gateway = FakeGateway([first, second])
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    matter = MatterSender()
    await core.matter_connected(matter, [cws_at(4)])
    task = await started(service)
    try:
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        await core.handle_mqtt("m2s/group/salon/set", b"2 57 50 255 0 0")
        assert [(command, args["transition_time"]) for _, command, args in native.calls] == [
            ("move_to_hue_and_saturation", 0), ("move_to_level_with_on_off", transition),
        ]
        assert [(command, args["transitionTime"]) for _, _, command, args in matter.sent] == [
            ("MoveToHueAndSaturation", transition), ("MoveToLevelWithOnOff", transition),
        ]
    finally:
        await stop(task)


async def test_different_white_ranges_keep_unicast_and_vendor_timing(data_dir):
    first, second = tradfri(), bulb_snapshot(BULB2_IEEE, on=False)
    second["endpoints"]["1"]["in"]["768"]["16395"] = 153
    core, _ = make_core({
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"ieee": bulb["ieee"], "endpoint": 1} for bulb in (first, second)],
    })
    gateway = FakeGateway([first, second])
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    try:
        await service.sync_groups()
        native, = gateway.application_controller.groups.values()
        await core.handle_mqtt("m2s/group/salon/set", b"100 70")
        assert not native.calls
        for ieee, low, fade in [(BULB_IEEE, 250, 0), (BULB2_IEEE, 153, 3)]:
            lamp = gateway.devices[ieee]
            (_, color), = lamp.cluster(1, 768).calls
            assert color["color_temp_mireds"] == light.temperature_to_mireds(70, low, 454)
            assert color["transition_time"] == fade
            assert lamp.cluster(1, 8).calls[0][1]["transition_time"] == 3
    finally:
        await stop(task)


async def settled(service):
    async with asyncio.timeout(2):
        while service._level_changes:
            await asyncio.sleep(0.005)
    await service.reconcile()


@pytest.mark.parametrize("final", [254, 94, None])
async def test_intermediate_level_never_becomes_group_memory(data_dir, monkeypatch, final):
    """Raport 6% pierwszej lampy po komendzie 100%, bez końcowego raportu."""
    monkeypatch.setattr("m2s_bridge.zigbee.LEVEL_REPORT_GRACE_SEC", 0.06)
    core, recorder = make_core({
        "name": "salon", "type": "light_group", "supla_channel": 0, "transition": 0,
        "members": [{"ieee": ieee, "endpoint": 1} for ieee in (BULB_IEEE, BULB2_IEEE)],
    })
    gateway = FakeGateway([bulb_snapshot(on=False), bulb_snapshot(BULB2_IEEE, on=False)])
    service = ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    try:
        await service.sync_groups()
        await core.handle_mqtt("m2s/group/salon/set", b"100 51")
        first, second = [gateway.devices[i].cluster(1, 8) for i in (BULB_IEEE, BULB2_IEEE)]
        if final is None:
            first.read_fail = TimeoutError()
        else:
            first.device[0] = final
        first.update_attribute(0, 15)
        second.update_attribute(0, 8)
        await service.reconcile()
        assert recorder.last("m2s/group/salon/state") == "1 100 51"
        second.update_attribute(0, 254)
        await settled(service)
        assert first.reads == [[0]] and not second.reads
        level = light.level_to_percent(final) if final else 100
        assert recorder.last("m2s/group/salon/state") == f"1 {level} 51"
        assert ("m2s/group/salon/state", "1 6 51") not in recorder.published
        # Rzeczywista zmiana z pilota po przejściu jest już wiążąca.
        first.update_attribute(0, 15)
        await service.reconcile()
        assert recorder.last("m2s/group/salon/state") == "1 6 51"
    finally:
        await stop(task)


async def test_single_lamp_new_level_and_off_supersede_old_check(data_dir):
    core, gateway, service, task = await bulb_service(data_dir)
    try:
        cluster = gateway.devices[BULB_IEEE].cluster(1, 8)
        for target in (254, 15):
            await service.device_command(BULB_KEY, 1, 8, "MoveToLevelWithOnOff",
                                         {"level": target, "transitionTime": 3})
            cluster.update_attribute(0, 75)
            await service.reconcile()
            assert core.nodes[BULB_KEY]["attributes"]["1/8/0"] == target
        await service.device_command(BULB_KEY, 1, 6, "Off")
        await settled(service)
        assert not cluster.reads
        assert core.nodes[BULB_KEY]["attributes"]["1/8/0"] == 15
        assert not core.nodes[BULB_KEY]["attributes"]["1/6/0"]
    finally:
        await stop(task)


async def test_new_level_while_reading_and_shutdown_cancel_check(data_dir, monkeypatch):
    monkeypatch.setattr("m2s_bridge.zigbee.LEVEL_REPORT_GRACE_SEC", 0.01)
    core, gateway, service, task = await bulb_service(data_dir)
    started_read = asyncio.Event()
    cancelled = asyncio.Event()

    async def delayed(*args, **kwargs):
        started_read.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    try:
        cluster = gateway.devices[BULB_IEEE].cluster(1, 8)
        monkeypatch.setattr(cluster, "read_attributes", delayed)
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevel", {"level": 254})
        cluster.update_attribute(0, 15)
        await asyncio.wait_for(started_read.wait(), 1)
        await service.device_command(BULB_KEY, 1, 8, "MoveToLevel", {"level": 30, "transitionTime": 40})
        await asyncio.wait_for(cancelled.wait(), 1)
        await service.reconcile()
        assert core.nodes[BULB_KEY]["attributes"]["1/8/0"] == 30
    finally:
        await stop(task)
    assert not service._level_changes

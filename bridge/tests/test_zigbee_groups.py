# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Wspólne polecenia grup świateł Matter i Zigbee na atrapach kontrolerów."""

import pytest

from m2s_bridge import light
from m2s_bridge.zigbee import ZigbeeService

from test_light_rgb import cws_at
from test_zigbee_service import SETTINGS, MatterSender, make_core, started, stop
from test_zigbee_service import data_dir  # noqa: F401 (fixture)
from zigbee_fakes import BULB2_IEEE, FakeGateway, bulb_snapshot, dimmer_snapshot, factory_for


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

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lokalne sterowanie nie wymaga konfiguracji SUPLA ani zapisu nowego kanału."""

import asyncio
import contextlib

from m2s_bridge import runner
from m2s_bridge.config import NO_CHANNEL, parse_config
from m2s_bridge.manager import Manager

from conftest import make_node
from test_cover import cover_node
from test_light import bulb_node
from test_manager import FakeMqtt, connect, sensor


async def test_first_report_enables_local_control_without_restart(tmp_path, matter_server):
    matter_server.nodes = [make_node(on=None)]
    manager = Manager(parse_config({"matter": {"url": matter_server.url}, "auto_add": False}), tmp_path / "devices.yaml")
    manager.mqtt = FakeMqtt()
    task = asyncio.create_task(runner._matter_loop(manager))
    try:
        async with asyncio.timeout(5):
            while not manager.core.nodes:
                await asyncio.sleep(0.02)
            assert manager.snapshot()["candidates"][0]["awaiting_details"]
            await matter_server.emit("attribute_updated", [1, "1/6/0", False])
            while not manager.core.devices:
                await asyncio.sleep(0.02)
            assert manager.snapshot()["candidates"][0]["control"]["state"] == "off"
            assert not manager.config.devices
            await matter_server.emit("node_removed", 1)
            while manager.core.devices:
                await asyncio.sleep(0.02)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_controls_after_network_only_import(tmp_path):
    manager = Manager(parse_config({"auto_add": False}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml")
    client = await connect(manager, make_node(), bulb_node(), cover_node(), sensor(9))
    assert await manager.auto_add() == []
    state = manager.snapshot()
    controls = {c["type"]: c["control"] for c in state["candidates"] if c["control"]}
    assert set(controls) == {"onoff", "light_cct", "cover"}
    assert all(c["supla_channel"] == NO_CHANNEL for c in controls.values())
    await manager.device_command(controls["onoff"]["name"], "on")
    await manager.set_light(controls["light_cct"]["name"], 40, None)
    await manager.set_cover(controls["cover"]["name"], command="stop")
    assert [args[2:4] for _, args in client.calls] == [(6, "On"), (8, "MoveToLevelWithOnOff"), (258, "StopMotion")]
    assert not state["devices"] and not manager.config.devices
    assert not (tmp_path / "devices.yaml").exists() and not (tmp_path / "supla").exists()
    plug = await manager.add_device(1, 1)
    assert plug.supla_channel == 0
    assert len([d for d in manager.core.devices if d.node_id == 1]) == 1


async def test_local_relay_does_not_control_other_candidates(tmp_path):
    manager = Manager(parse_config({"auto_add": False}), tmp_path / "devices.yaml")
    pair = make_node()
    pair["attributes"]["2/6/0"] = False
    await connect(manager, pair, cover_node(**{"1_258_65532": 2}))
    await manager.auto_add()
    rows = manager.snapshot()["candidates"]
    assert [c["type"] for c in rows if c["control"]] == ["onoff", "onoff"]
    assert {c["type"] for c in rows if not c["control"]} == {"cover", "cover_relays"}

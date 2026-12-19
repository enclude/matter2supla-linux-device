# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import asyncio
from types import SimpleNamespace

import pytest

from m2s_bridge import runner
from conftest import make_node
from test_manager import paths, manager, connect


@pytest.mark.parametrize("payload,retain,supported,expected", [
    (b"0", False, True, True),
    (b"0", True, True, False),
    (b"0", False, False, False),
    (b"1", False, True, False),
    (b"00", False, True, False),
    (b"0\n", False, True, False),
])
async def test_cloud_identify(manager, payload, retain, supported, expected):
    node = make_node(on=True)
    if supported:
        node["attributes"]["1/3/0"] = 0
    client = await connect(manager, node)
    await manager.auto_add()
    client.calls.clear()

    async def messages():
        yield SimpleNamespace(topic=runner.IDENTIFY_REQUEST, payload=payload, retain=retain)

    manager.mqtt.messages = messages()
    async with asyncio.TaskGroup() as tasks:
        await runner._mqtt_loop(manager.mqtt, manager, tasks)
    command = ("device_command", (1, 1, 3, "Identify", {"identifyTime": 15}))
    assert client.calls == ([command] if expected else [])

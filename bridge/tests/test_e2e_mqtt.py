# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Test całego łącznika z prawdziwym brokerem MQTT i fałszywym matter-server.

Wymaga brokera: M2S_TEST_MQTT=host:port (np. `docker run --rm -p 18883:1883 eclipse-mosquitto:2
mosquitto -c /mosquitto-no-auth.conf`). Bez tej zmiennej test jest pomijany.
"""

import asyncio
import contextlib
import json
import os

import aiomqtt
import pytest

from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.runner import run

from conftest import FakeMatterServer, make_node

BROKER = os.environ.get("M2S_TEST_MQTT")
pytestmark = pytest.mark.skipif(not BROKER, reason="ustaw M2S_TEST_MQTT=host:port")

PREFIX = f"m2s-test-{os.getpid()}"
STATE = f"{PREFIX}/1/1/onoff/state"
SET = f"{PREFIX}/1/1/onoff/set"
STATUS = f"{PREFIX}/bridge/status"


async def _next_state(messages, expected, timeout=10):
    async with asyncio.timeout(timeout):
        async for message in messages:
            if str(message.topic) == STATE and json.loads(message.payload)["state"] == expected:
                return


async def test_full_round_trip():
    host, port = BROKER.rsplit(":", 1)
    server = FakeMatterServer([make_node(on=False)])
    await server.start()
    config = parse_config(
        {
            "matter": {"url": server.url},
            "mqtt": {"host": host, "port": int(port), "topic_prefix": PREFIX},
            "heartbeat_sec": 1,
            "state_expiration_sec": 0,
            "auto_add": False,
            "web": {"enabled": False},
            "devices": [{"name": "plug", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0}],
        }
    )
    async with aiomqtt.Client(host, int(port)) as observer:
        await observer.subscribe(f"{PREFIX}/#", qos=1)
        bridge = asyncio.create_task(run(Manager(config)))
        try:
            # 1. stan początkowy z matter-server
            await _next_state(observer.messages, 0)
            # 2. SUPLA -> Matter: komenda ON trafia do urządzenia, a stan wraca po potwierdzeniu
            await observer.publish(SET, "ON", qos=1)
            await _next_state(observer.messages, 1)
            assert server.commands[-1]["args"]["command_name"] == "On"
            # 3. Matter -> SUPLA: zmiana przyciskiem na gniazdku
            server.nodes[0]["attributes"]["1/6/0"] = False
            await server.emit("attribute_updated", [1, "1/6/0", False])
            await _next_state(observer.messages, 0)
            # 4. heartbeat ponawia niezmieniony stan
            await _next_state(observer.messages, 0)
            await _next_state(observer.messages, 0)
            # 5. węzeł nieosiągalny -> stan -1 (kanał SUPLA offline)
            await server.emit("node_updated", make_node(on=False, available=False))
            await _next_state(observer.messages, -1)
            await server.emit("node_updated", make_node(on=True, available=True))
            await _next_state(observer.messages, 1)
            # 6. matter-server pada -> -1; po powrocie łącznik sam się łączy i publikuje stan
            port_before = server.port
            server.nodes[0] = make_node(on=True)
            await server.drop_clients()
            await server.stop()
            await _next_state(observer.messages, -1)
            await server.start(port_before)
            await _next_state(observer.messages, 1, timeout=20)
        finally:
            bridge.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await bridge
            await server.stop()

    # 7. po czystym zatrzymaniu zostają zachowane (retained) „niedostępny” i „offline”
    async with aiomqtt.Client(host, int(port)) as observer:
        await observer.subscribe(f"{PREFIX}/#", qos=1)
        retained = {}
        async with asyncio.timeout(5):
            async for message in observer.messages:
                retained[str(message.topic)] = message.payload.decode()
                if STATE in retained and STATUS in retained:
                    break
        assert json.loads(retained[STATE]) == {"state": -1}
        assert retained[STATUS] == "offline"
        # sprzątanie zachowanych wiadomości testowych
        for topic in retained:
            await observer.publish(topic, None, retain=True)


async def test_zigbee_cloud_pairing_round_trip(tmp_path, monkeypatch):
    """Prawdziwy broker testowy, atrapy radia i SUPLA. Bez połączenia z Matter."""
    from m2s_bridge import runner
    from test_zigbee_manager import finish, join, make
    from zigbee_fakes import FakeGateway, bulb_snapshot

    host, port = BROKER.rsplit(":", 1)
    monkeypatch.setattr(runner, "PAIR_REQUEST", f"{PREFIX}/pair/request")
    monkeypatch.setattr(runner, "PAIR_RESULT", f"{PREFIX}/pair/result")
    gateway = FakeGateway([])
    manager, _, radio = await make(tmp_path, gateway)
    try:
        async with aiomqtt.Client(host, int(port)) as broker, aiomqtt.Client(host, int(port)) as supla:
            await broker.subscribe(runner.PAIR_REQUEST, qos=0)
            await supla.subscribe(runner.PAIR_RESULT, qos=0)
            async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                loop = tasks.create_task(runner._mqtt_loop(broker, manager, tasks))
                await supla.publish(runner.PAIR_REQUEST, "1234567890abcdef")
                result = await anext(aiter(supla.messages))
                assert result.payload == b"1234567890abcdef started" and not result.retain
                await join(gateway, bulb_snapshot())
                result = await anext(aiter(supla.messages))
                assert result.payload == b"1234567890abcdef success" and not result.retain
                await supla.publish(runner.PAIR_REQUEST, "1234567890abcdef received")
                await manager.zigbee_join["cloud_received"].wait()
                loop.cancel()
    finally:
        await finish(radio)


async def test_midea_thermostat_and_temperature(tmp_path, monkeypatch):
    """Prawdziwy broker testowy. Urządzenie LAN jest atrapą, bez konta Midea i SUPLA."""
    from unittest.mock import AsyncMock

    from m2s_bridge import midea_lan, runner
    from test_midea_service import FakeAC, V3, pair

    host, port = BROKER.rsplit(":", 1)
    monkeypatch.setattr(midea_lan, "discover", AsyncMock(return_value=[V3]))
    monkeypatch.setattr(midea_lan, "Connection", FakeAC)
    manager = Manager(parse_config({"mqtt": {"topic_prefix": PREFIX}}), tmp_path / "devices.yaml")
    await pair(manager.midea)
    ac = f"{PREFIX}/midea/{V3.id}/midea_ac"
    temp = f"{PREFIX}/midea/{V3.id}/midea_temp"
    async with aiomqtt.Client(host, int(port)) as broker, aiomqtt.Client(host, int(port)) as supla:
        manager.mqtt = broker
        await supla.subscribe(f"{PREFIX}/midea/+/+/state", qos=1)
        await manager.add_midea_channels(V3.id, thermostat=True, thermometer=True)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            loop = tasks.create_task(runner._mqtt_loop(broker, manager, tasks))
            await supla.publish(f"{ac}/set", "COOL 2250", qos=0)
            for channel, payload in [(ac, b"1 COOL 2250"), (temp, b"1 2150")]:
                result = await anext(aiter(supla.messages))
                assert str(result.topic) == f"{channel}/state" and result.payload == payload
            # Po nowej subskrypcji pierwszy komunikat ma być nowym odczytem.
            await supla.unsubscribe(f"{PREFIX}/midea/+/+/state")
            await supla.subscribe(f"{ac}/state", qos=1)
            await supla.publish(f"{ac}/set", "OFF", qos=0)
            result = await anext(aiter(supla.messages))
            assert result.payload == b"1 OFF 2250" and not result.retain
            await manager.midea.settings(False)
            assert (await anext(aiter(supla.messages))).payload == b"-1"
            loop.cancel()

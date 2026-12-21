# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przełącznik na stronie kanałów, także dla urządzenia bez kanału SUPLA."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m2s_bridge import zigbee_switch as switch
from m2s_bridge.manager import ManagerError
from test_zigbee_manager import PLUG_KEY, finish, make, web_client
from zigbee_fakes import FakeGateway, PLUG_IEEE, plug_snapshot


class DeliveryError(Exception):
    def __init__(self, status):
        super().__init__("prywatny komunikat sterownika")
        self.status = status


@pytest.fixture
async def plug(tmp_path, monkeypatch):
    monkeypatch.setattr(switch, "RETRY_DELAY_SEC", 0)
    gateway = FakeGateway([plug_snapshot()])
    manager, service, task = await make(tmp_path, gateway, auto_add=False)
    service.settings = replace(service.settings, radio="m2s-ncp")
    cluster = gateway.devices[PLUG_IEEE].cluster(1, 6)
    name, = [c["control"]["name"] for c in manager.snapshot()["candidates"] if c.get("control")]
    try:
        yield manager, service, cluster, name
        assert not manager.config.devices
        assert not service._switches
    finally:
        await finish(task)


async def test_off_ack_and_route_retry_only(plug, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr("m2s_bridge.zigbee._request_nwk", lookup)
    manager, service, cluster, name = plug
    cluster.off = AsyncMock(side_effect=[DeliveryError(0xD0), SimpleNamespace(status=0)])
    await manager.device_command(name, "off")
    assert [c.kwargs for c in cluster.off.await_args_list] == [{"ask_for_ack": True, "retries": 0}] * 2
    assert not cluster.reads and not cluster.get(0)
    assert not service.tx_failures
    lookup.assert_awaited_once_with(service.gateway.application_controller, PLUG_IEEE)
    cluster.on = AsyncMock(side_effect=[DeliveryError(0xD0), SimpleNamespace(status=0)])
    await manager.device_command(name, "on")
    assert lookup.await_count == 1


@pytest.mark.parametrize("error", [TimeoutError(), DeliveryError(0xA7)])
async def test_lost_reply_verify_without_repeat(plug, error):
    manager, _, cluster, name = plug
    cluster.fail = error
    cluster.device[0] = 0
    cluster.read_attributes = AsyncMock(wraps=cluster.read_attributes)
    await manager.device_command(name, "off")
    assert [n for n, _ in cluster.calls] == ["off"]
    cluster.read_attributes.assert_awaited_once_with([0], allow_cache=False, retries=0)
    assert not cluster.get(0)


async def test_only_real_report_of_current_attribute_confirms(plug):
    manager, _, cluster, name = plug
    before = len(cluster.listeners["attribute_report"])

    async def lost(**kwargs):
        for callback in list(cluster.listeners["attribute_report"]):
            callback(SimpleNamespace(attribute_id=0, value=0))
        raise TimeoutError

    cluster.off = lost
    await manager.device_command(name, "off")
    assert not cluster.reads and not cluster.get(0)
    assert len(cluster.listeners["attribute_report"]) == before

    async def unrelated(**kwargs):
        for callback in list(cluster.listeners["attribute_report"]):
            callback(SimpleNamespace(attribute_id=0x4003, value=1))
        cluster.update_attribute(0, 1)
        raise TimeoutError

    cluster.on = unrelated
    cluster.read_fail = TimeoutError()
    with pytest.raises(ManagerError, match="Nie udało się potwierdzić"):
        await manager.device_command(name, "on")
    assert cluster.reads == [[0]]


async def test_conflicting_read_is_not_overwritten(plug):
    manager, _, cluster, name = plug
    cluster.fail = TimeoutError()
    cluster.device[0] = 1
    with pytest.raises(ManagerError, match="nadal.*włączone"):
        await manager.device_command(name, "off")
    assert cluster.get(0)
    assert len(cluster.calls) == 1


async def test_no_route_diagnostic_in_api(plug):
    manager, service, cluster, name = plug
    cluster.fail = DeliveryError(0xD0)
    cluster.read_fail = TimeoutError()
    client = await web_client(manager)
    try:
        response = await client.post(f"/api/devices/{name}/command", json={"command": "off"})
        message = (await response.json())["error"]
        assert response.status == 400
        assert "0xD0" in message and "trasy" in message and "prywatny" not in message and "Matter" not in message
        assert len(cluster.calls) == 2 and cluster.reads == [[0]]
        assert cluster.get(0) and len(service.tx_failures) == 1
    finally:
        await client.close()


async def test_rejected_command_no_retry_or_read(plug):
    manager, _, cluster, name = plug
    cluster.status = "UNSUP_CLUSTER_COMMAND"
    with pytest.raises(ManagerError, match="odrzuciło"):
        await manager.device_command(name, "off")
    assert len(cluster.calls) == 1 and not cluster.reads and cluster.get(0)


async def test_other_commands_unaffected(plug):
    manager, service, cluster, name = plug
    await manager.device_command(name, "toggle")
    await service.device_command(PLUG_KEY, 1, 6, "Off")
    assert cluster.calls == [("toggle", {}), ("off", {})]


async def test_newer_command_prevents_late_repeat(plug):
    manager, service, cluster, name = plug
    entered, finish_send = asyncio.Event(), asyncio.Event()

    async def blocked(**kwargs):
        entered.set()
        await finish_send.wait()
        raise DeliveryError(0xD0)

    cluster.off = AsyncMock(side_effect=blocked)
    pending = asyncio.create_task(manager.device_command(name, "off"))
    await asyncio.wait_for(entered.wait(), 1)
    await service.device_command(PLUG_KEY, 1, 6, "On")
    finish_send.set()
    with pytest.raises(ManagerError, match="przerwane"):
        await pending
    assert cluster.off.await_count == 1 and cluster.get(0) and not cluster.reads


async def test_cancellation_releases_report_subscription(plug):
    manager, _, cluster, name = plug
    count = len(cluster.listeners["attribute_report"])
    cluster.fail = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await manager.device_command(name, "on")
    assert len(cluster.listeners["attribute_report"]) == count and not cluster.reads


async def test_empty_reply_never_proves_execution(plug):
    manager, _, cluster, name = plug
    cluster.off = AsyncMock(return_value=None)
    cluster.read_fail = TimeoutError()
    with pytest.raises(ManagerError, match="Nie udało się potwierdzić"):
        await manager.device_command(name, "off")
    assert cluster.off.await_count == 1 and cluster.reads == [[0]] and cluster.get(0)


async def test_application_timeout_does_not_repeat_or_read_cache(plug, monkeypatch):
    manager, _, cluster, name = plug
    monkeypatch.setattr(switch, "SEND_SEC", 0.02)
    monkeypatch.setattr(switch, "READ_SEC", 0.02)
    never = asyncio.Event()

    async def blocked(*args, **kwargs):
        await never.wait()

    cluster.off = AsyncMock(side_effect=blocked)
    cluster.read_attributes = AsyncMock(side_effect=blocked)
    with pytest.raises(ManagerError, match="Nie udało się potwierdzić"):
        await asyncio.wait_for(manager.device_command(name, "off"), 2)
    assert cluster.off.await_count == cluster.read_attributes.await_count == 1
    assert cluster.get(0)

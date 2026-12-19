# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Parowanie podurządzeń SUPLA uruchamia wyłącznie Zigbee."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m2s_bridge import runner
from test_manager import FakeClient
from test_zigbee_manager import finish, join, make
from zigbee_fakes import FakeGateway, bulb_snapshot


REQUEST = b"0123456789abcdef"


async def send(manager, payload=REQUEST, retain=False):
    async def messages():
        yield SimpleNamespace(topic=runner.PAIR_REQUEST, payload=payload, retain=retain)

    manager.mqtt.messages = messages()
    async with asyncio.TaskGroup() as tasks:
        await runner._mqtt_loop(manager.mqtt, manager, tasks)


def results(manager):
    return [v for k, v in manager.mqtt.published if k == runner.PAIR_RESULT]


async def test_cloud_opens_only_zigbee_and_reports_new_device(tmp_path):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    manager.matter_client = FakeClient()
    before = manager.commission_state.copy()
    try:
        async with asyncio.timeout(3):
            request = asyncio.create_task(send(manager))
            while not results(manager):
                await asyncio.sleep(.01)
            assert results(manager) == ["0123456789abcdef started"]
            assert gateway.application_controller.permits == [254]
            assert service.permit_open
            await join(gateway, bulb_snapshot())
            await request
            assert not manager.config.devices
            await send(manager, b"fedcba9876543210 received")
            assert not manager.zigbee_join["cloud_received"].is_set()
            await send(manager, REQUEST + b" received")
            while not manager.config.devices:
                await asyncio.sleep(.01)
        assert results(manager)[-1] == "0123456789abcdef success"
        assert manager.config.devices[0].supla_channel == 0
        assert manager.commission_state == before and not manager.matter_client.calls
    finally:
        await finish(task)


async def test_cloud_respects_panel_and_ignores_stale_or_invalid_requests(tmp_path):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    try:
        await send(manager, retain=True)
        for payload in [b"", b"open", REQUEST + b"\n", b"z" * 16]:
            await send(manager, payload)
        assert not results(manager) and not service.permit_open
        await manager.start_zigbee_join(60, "none", "Lampka")
        await send(manager)
        assert results(manager) == ["0123456789abcdef busy"]
        assert gateway.application_controller.permits == [60]
        assert manager.zigbee_join["name"] == "Lampka" and manager.zigbee_join["target"] == "none"
    finally:
        await finish(task)


async def test_cloud_without_running_network(tmp_path):
    manager, _, task = await make(tmp_path, FakeGateway([]), setup=False)
    try:
        await send(manager)
        assert results(manager) == ["0123456789abcdef unavailable"]
        manager.zigbee = None
        assert not runner._local_zigbee(manager)
    finally:
        await finish(task)


async def test_panel_can_close_cloud_window(tmp_path):
    manager, service, task = await make(tmp_path, FakeGateway([]))
    try:
        async with asyncio.timeout(3):
            request = asyncio.create_task(send(manager))
            while not results(manager):
                await asyncio.sleep(.01)
            await manager.start_zigbee_join(0)
            await request
        assert results(manager) == ["0123456789abcdef started", "0123456789abcdef timeout"]
        assert not service.permit_open
    finally:
        await finish(task)


async def test_no_ack_attempts_to_close_radio(tmp_path, monkeypatch):
    gateway = FakeGateway([])
    manager, service, task = await make(tmp_path, gateway)
    monkeypatch.setattr("m2s_bridge.manager.CLOUD_PERMIT_TIMEOUT_SEC", .02)

    async def slow(time_s):
        if time_s:
            await asyncio.sleep(10)

    permit = gateway.application_controller.permit = AsyncMock(side_effect=slow)
    try:
        await send(manager)
        assert [c.kwargs["time_s"] for c in permit.await_args_list] == [254, 0]
        assert not service.permit_open and results(manager) == ["0123456789abcdef unavailable"]
    finally:
        await finish(task)


async def test_missing_result_ack_does_not_block_channel_creation(tmp_path):
    gateway = FakeGateway([])
    manager, _, task = await make(tmp_path, gateway)
    try:
        async with asyncio.timeout(4):
            request = asyncio.create_task(send(manager))
            while not results(manager):
                await asyncio.sleep(.01)
            await join(gateway, bulb_snapshot())
            await request
            while not manager.config.devices:
                await asyncio.sleep(.01)
        assert results(manager)[-1] == "0123456789abcdef success"
    finally:
        await finish(task)

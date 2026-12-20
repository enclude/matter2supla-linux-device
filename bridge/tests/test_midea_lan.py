# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Publiczne API bibliotek Midea i odczyt przykładowych odpowiedzi bez sieci."""

import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from yarl import URL

from m2s_bridge import midea_lan as lan

IP = "10.0.0.27"
UNIT = lan.Endpoint(IP, 123, 3, lan.AC)


@pytest.mark.parametrize("value", [None, 1, [], "::1", "localhost", "127.0.0.1", "169.254.1.1",
                                   "https://example.net", "172.32.0.1", "192.0.2.1", "0.0.0.0", "224.0.0.1"])
def test_only_lan(value):
    with pytest.raises(lan.MideaError):
        lan.local_ip(value)


async def test_user_selected_discovery_only(monkeypatch):
    closed = Mock()
    result = {"device_type": lan.AC, "port": 6444, "device_id": 123}
    info = AsyncMock(side_effect=[RuntimeError(), {**result, "port": 8080}, result])
    monkeypatch.setattr(lan.Discover, "_get_device_info", info)

    async def open_socket(factory, local_addr):
        protocol = factory()
        assert protocol._target == IP
        protocol.datagram_received(b"<v1/>", (IP, 6445))
        protocol.datagram_received(b"invalid", (IP, 6445))
        protocol.datagram_received(b"ZZ", ("10.0.0.3", 6445))
        for _ in range(3):
            protocol.datagram_received(b"\x83\x70", (IP, 6445))
        return SimpleNamespace(close=closed), protocol

    monkeypatch.setattr(asyncio.get_running_loop(), "create_datagram_endpoint", open_socket)
    assert await lan.discover(IP) == [UNIT]
    assert info.await_args_list == [call(IP, 3, b"\x83\x70")] * 3
    closed.assert_called_once()


async def test_broadcast_also_queries_saved_addresses_without_reusing_old_results(monkeypatch):
    transport = Mock()
    unused = "10.0.0.18"

    async def open_socket(factory, local_addr):
        protocol = factory()
        assert protocol._target == "255.255.255.255"
        protocol.responses.get = AsyncMock(side_effect=[(IP, b"\x83\x70"), TimeoutError()])
        return transport, protocol

    monkeypatch.setattr(asyncio.get_running_loop(), "create_datagram_endpoint", open_socket)
    record = {"device_type": lan.AC, "port": 6444, "device_id": 123}
    monkeypatch.setattr(lan.Discover, "_get_device_info", AsyncMock(return_value=record))
    assert await lan.discover(known_ips=(IP, unused, IP)) == [UNIT]
    assert transport.sendto.call_args_list == [
        call(lan.DISCOVERY_MSG, (ip, port)) for ip in (IP, unused) for port in (6445, 20086)
    ]
    transport.close.assert_called_once()


async def test_broadcast_keeps_both_types_only_once(monkeypatch):
    protocol = lan._Discovery(None)
    assert protocol._target == "255.255.255.255"
    first = {"device_type": lan.AC, "port": 6444, "device_id": 123}
    other = {**first, "device_type": lan.CC, "device_id": 789}
    info = AsyncMock(side_effect=[first, first, {**first, "device_type": 1}, other])
    monkeypatch.setattr(lan.Discover, "_get_device_info", info)
    protocol.responses.get = AsyncMock(side_effect=[
        ("127.0.0.1", b"ZZ"), (IP, b"\x83\x70"), (IP, b"\x83\x70"),
        ("10.1.2.3", b"ZZ"), ("172.16.0.3", b"ZZ"), TimeoutError(),
    ])
    found = await protocol.collect()
    assert [dev.kind for dev in found] == [lan.AC, lan.CC]
    assert [dev.version for dev in found] == [3, 2]
    assert info.await_count == 4
    assert found[0].id == lan.Endpoint("10.0.0.20", 123, 3, lan.AC).id
    assert "123" not in repr(UNIT)


def test_secrets_are_not_logged(caplog):
    pair = lan.Keys("ab" * 64, "cd" * 32)
    assert pair.token not in repr(pair) and pair.key not in repr(pair)
    with caplog.at_level(logging.DEBUG):
        logging.getLogger("msmart.lan").info("secret=%s", pair.key)
        logging.getLogger("midealocal.cloud").error("secret=%s", pair.token)
    assert pair.key not in caplog.text and pair.token not in caplog.text


@pytest.mark.skipif(not lan.CLOUD_AVAILABLE, reason="Konto Midea wymaga Pythona 3.12")
@pytest.mark.parametrize("provider", ["smarthome", "nethome"])
async def test_owner_keys_only_for_selected_appliance(monkeypatch, provider):
    from midealocal import cloud

    keys = lan.Keys("ab" * 64, "cd" * 32)
    session = None

    def fake(name, client, account, password):
        nonlocal session
        assert name == lan.PROVIDERS[provider]
        assert (account, password) == ("owner@example.invalid", "one-use")
        session = client
        return service

    service = SimpleNamespace(login=AsyncMock(return_value=True), get_device_info=AsyncMock(),
                              get_cloud_keys=AsyncMock(return_value={1: {"token": keys.token, "key": keys.key}}))
    monkeypatch.setattr(cloud, "get_midea_cloud", fake)
    for info in (None, {"type": lan.CC}):
        service.get_device_info.return_value = info
        with pytest.raises(lan.MideaError, match="nie znaleziono"):
            await lan.owner_keys(UNIT, provider, "owner@example.invalid", "one-use")
        assert session.closed
        service.get_cloud_keys.assert_not_awaited()
    service.get_device_info.return_value = {"type": lan.AC}
    assert await lan.owner_keys(UNIT, provider, "owner@example.invalid", "one-use") == [keys]
    assert session.closed
    service.get_device_info.assert_awaited_with(UNIT.device_id)
    service.get_cloud_keys.assert_awaited_once_with(UNIT.device_id)
    service.login.side_effect = ValueError(keys.key)
    with pytest.raises(lan.MideaError) as error:
        await lan.owner_keys(UNIT, provider, "owner@example.invalid", "one-use")
    assert keys.key not in str(error.value)
    assert session.closed


async def test_only_https_to_provider():
    handler = AsyncMock()
    for url in ("http://mapp.appsmb.com", "https://mapp.appsmb.com.invalid", "https://10.0.0.2",
                "https://mapp.appsmb.com:8443", "https://badappsmb.com"):
        with pytest.raises(lan.MideaError):
            await lan._check_cloud_host(SimpleNamespace(url=URL(url)), handler)
    handler.assert_not_awaited()
    await lan._check_cloud_host(SimpleNamespace(url=URL("https://mapp.appsmb.com")), handler)
    handler.assert_awaited_once()


async def test_every_tcp_connection_checks_the_discovered_identity(monkeypatch):
    discover = AsyncMock(side_effect=[[UNIT], [replace(UNIT, device_id=124)], [UNIT]])
    connect = AsyncMock()
    monkeypatch.setattr(lan, "discover", discover)
    monkeypatch.setattr(lan.LAN, "_connect", connect)
    transport = lan.Connection(UNIT)._lan

    await transport._connect()
    with pytest.raises(lan.MideaError, match="Wyszukaj"):
        await transport._connect()
    connect.assert_awaited_once()
    await transport._connect()
    assert connect.await_count == 2
    assert discover.await_args_list == [call(IP)] * 3


async def test_a_cancelled_sdk_read_stays_cancelled(monkeypatch):
    reading = asyncio.Event()

    async def sdk_send(self, data, retries):
        reading.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            raise TimeoutError("Read cancelled.") from None

    monkeypatch.setattr(lan.LAN, "send", sdk_send)
    transport = lan.Connection(UNIT)._lan
    task = asyncio.create_task(transport.send(b"odczyt"))
    await reading.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("mode,target", [("invalid", 21), (None, None), ("HEAT", False), ("HEAT", "23"),
                                         ("COOL", 22.1), ("DRY", 22), ("ON", 22), ("OFF", 23),
                                         ("AUTO", 30.5), (None, float("nan")), ("HEAT", 15)])
def test_bad_commands(mode, target):
    with pytest.raises(lan.MideaError):
        lan.Command(mode, target)


def _ac_state(mode=2, target=23.5):
    body = bytearray(22)
    body[0:4] = bytes([0xC0, 1, mode * 32 + int(target) - 16 + (16 if target % 1 else 0), 102])
    body[11:13] = bytes([95, 255])
    return lan.StateResponse(memoryview(body))


def _cc_state():
    body = bytearray(90)
    body[:2] = bytes([1, 254])
    body[8], body[11], body[13], body[31], body[34] = 1, 127, 225, 1, 8
    return lan.QueryResponse(memoryview(body))


async def test_native_target_outside_command_range_is_reported_as_is():
    conn = lan.Connection(lan.Endpoint(IP, 456, 2, lan.AC))
    ac = conn.ac
    ac._online = ac._supported = True
    ac._send_commands_get_responses = AsyncMock(return_value=[_ac_state(2, 31.5)])
    state = await conn.read()
    assert state.mode == "COOL" and state.target == 31.5 and state.maximum <= 30
    lan.Command("OFF", None).check(state)
    with pytest.raises(lan.MideaError):
        lan.Command("COOL", 31.5)
    assert lan._degrees(-51, -50) is None
    conn.close()


@pytest.mark.parametrize("kind,response,mode", [(lan.AC, _ac_state(), "COOL"), (lan.CC, _cc_state(), "FAN")])
async def test_actual_sdk_only_marks_fresh_state(kind, response, mode):
    conn = lan.Connection(lan.Endpoint(IP, 456, 2, kind))
    ac = conn.ac
    ac.get_capabilities = AsyncMock()
    ac._online = ac._supported = True
    ac._send_commands_get_responses = AsyncMock(return_value=[response])
    state = await conn.open(None)
    assert state.mode == mode
    assert state.indoor == 22.5 and state.target == 23.5
    assert "FAN" in state.modes
    ac._send_commands_get_responses.return_value = []
    with pytest.raises(lan.MideaError, match="Brak bieżącego"):
        await conn.read()
    conn.close()


async def test_write_after_refresh_once_and_confirm_via_read(monkeypatch):
    conn = lan.Connection(UNIT)
    ac = conn.ac
    ac._online = ac._supported = True
    ac._send_commands_get_responses = AsyncMock(side_effect=[[_ac_state()], [_ac_state(4, 21)]])
    sdk_send = AsyncMock(return_value=[])
    monkeypatch.setattr(lan.LAN, "send", sdk_send)

    async def apply():
        await conn._lan.send(b"zapis")

    ac.apply = AsyncMock(side_effect=apply)
    command = lan.Command("HEAT", 21.5)
    result = await conn.send(command)
    ac.apply.assert_awaited_once()
    await conn._lan.send(b"odczyt")
    assert sdk_send.await_args_list == [call(b"zapis", retries=1), call(b"odczyt", retries=lan.LAN.RETRIES)]
    assert result.mode == "HEAT" and result.target == 21
    assert not command.confirmed(result)
    with pytest.raises(lan.MideaError):
        lan.Command(None, 22.5).check(lan.Reading("OFF", 20, None, None, ("COOL",), 17, 30))
    with pytest.raises(lan.MideaError):
        lan.Command("HEAT", 22.5).check(lan.Reading("OFF", 20, None, None, ("COOL",), 17, 30))
    with pytest.raises(lan.MideaError):
        lan.Command("COOL", 16).check(lan.Reading("OFF", 20, None, None, ("COOL",), 17, 30))
    conn.close()


async def test_invalid_target_keeps_fresh_reading_after_change_to_fan():
    conn = lan.Connection(UNIT)
    state = lan.Reading("FAN", 20, 21, None, ("COOL", "FAN"), 17, 30)
    conn.read = AsyncMock(return_value=state)
    conn.ac.apply = AsyncMock()
    with pytest.raises(lan.CommandRejected) as rejected:
        await conn.send(lan.Command(None, 22))
    assert rejected.value.reading is state
    conn.ac.apply.assert_not_awaited()
    conn.close()

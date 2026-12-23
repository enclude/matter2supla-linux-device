# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bluetooth telefonu: kody parowania -> dane ogłoszenia, przekazywanie do `/ble` kontrolera (atrapa)."""

from __future__ import annotations

import asyncio
import base64
import json
import struct

import pytest
import websockets
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import ble_phone
from m2s_bridge.ble_phone import BlePhoneRelay, PairingCodeError, ble_url, parse_pairing_code
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.web import create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt


# --- kody parowania ------------------------------------------------------


@pytest.mark.parametrize("code,disc,short,vid,pid", [
    # wektory z connectedhomeip (chip-tool / przykłady): wyróżnik 3840, kod 20202021
    ("MT:Y.K9042C00KA0648G00", 3840, False, 0xFFF1, 0x8000),
    ("MT:-24J0AFN00KA0648G00", 3840, False, 0xFFF1, 0x8001),
    ("mt:y.k9042c00ka0648g00", 3840, False, 0xFFF1, 0x8000),
    ("34970112332", 15 << 8, True, None, None),
    ("3497-011-2332", 15 << 8, True, None, None),
    ("3497 011 2332", 15 << 8, True, None, None),
])
def test_pairing_codes(code, disc, short, vid, pid):
    info = parse_pairing_code(code)
    assert (info.discriminator, info.short, info.vendor_id, info.product_id) == (disc, short, vid, pid)
    data = info.service_data()
    assert len(data) == 8 and data[0] == 0 and data[7] == 0
    assert struct.unpack("<H", data[1:3])[0] == disc
    assert base64.b64decode(info.as_dict()["service_data"]) == data


def test_service_data_matches_controller_example():
    # przykład z analizy źródeł kontrolera: struct.pack("<BHHHB", 0, 3840, 0xFFF1, 0x8000, 0)
    assert parse_pairing_code("MT:Y.K9042C00KA0648G00").as_dict()["service_data"] == "AAAP8f8AgAA="


@pytest.mark.parametrize("code", ["", "MT:", "MT:ab$", "34970112333", "1234", "MT:Y.K9042C00KA0648G0"])
def test_bad_pairing_codes(code):
    with pytest.raises(PairingCodeError):
        parse_pairing_code(code)


def test_ble_url():
    assert ble_url("ws://127.0.0.1:5580/ws") == "ws://127.0.0.1:5580/ble"
    assert ble_url("ws://localhost:5580/ws/") == "ws://localhost:5580/ble"


# --- atrapa kontrolera z /ble ---------------------------------------------


class FakeBleController:
    """`/ble` jak w matterjs-server: hello -> hello_response, potem polecenia JSON i ramki binarne."""

    def __init__(self):
        self.received: list = []
        self.connections = 0
        self.closed = asyncio.Event()
        self._server = None
        self.port = 0

    async def start(self):
        self._server = await websockets.serve(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self):
        self._server.close()
        await self._server.wait_closed()

    async def _handle(self, ws):
        assert ws.request.path == "/ble"
        self.connections += 1
        try:
            hello = json.loads(await ws.recv())
            self.received.append(hello)
            await ws.send(json.dumps({"type": "hello_response", "version": 1}))
            await ws.send(json.dumps({"id": 1, "command": "start_scan",
                                      "args": {"service_uuids": ["fff6"], "allow_duplicates": False}}))
            async for msg in ws:
                self.received.append(msg if isinstance(msg, bytes) else json.loads(msg))
                if isinstance(msg, str) and json.loads(msg).get("id") == 1:
                    await ws.send(bytes([0x01, 0x00, 0x01]) + b"\x65\x6c\x04\x00")   # WRITE_DATA do C1
        finally:
            self.closed.set()


async def make(tmp_path, url, proxy=True, password=PANEL_PASSWORD):
    manager = Manager(parse_config({"matter": {"url": url}}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient(result={"node_id": 9})
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    manager.server_info = {"ble_proxy_enabled": proxy}
    client = TestClient(TestServer(create_app(manager, password)),
                        headers=PANEL_AUTH if password == PANEL_PASSWORD else None)
    await client.start_server()
    return manager, client


def origin(client):
    return {"Origin": f"http://{client.host}:{client.port}"}


async def test_phone_session_is_relayed_both_ways(tmp_path):
    fake = FakeBleController()
    await fake.start()
    manager, client = await make(tmp_path, f"ws://127.0.0.1:{fake.port}/ws")
    try:
        ws = await client.ws_connect("/api/ble-phone/ws", headers=origin(client))
        await ws.send_str(json.dumps({"type": "hello", "version": 1}))
        assert json.loads((await ws.receive()).data) == {"type": "hello_response", "version": 1}
        command = json.loads((await ws.receive()).data)
        assert command["command"] == "start_scan"
        state = await (await client.get("/api/state")).json()
        assert state["ble_phone"]["active"] is True and state["ble_phone"]["last_command"] == "start_scan"
        # drugi telefon w tym czasie - odmowa
        second = await client.get("/api/ble-phone/ws", headers=origin(client))
        assert second.status == 409
        await ws.send_str(json.dumps({"id": 1, "success": True, "result": {}}))
        await ws.send_str(json.dumps({"event": "device_discovered", "data": {
            "address": "abc", "connectable": True, "service_data": {"fff6": "AAAP8f8AgAA="}}}))
        frame = await ws.receive()
        assert frame.type == WSMsgType.BINARY and frame.data[0] == 0x01
        await ws.send_bytes(bytes([0x02, 0x00, 0x01, 0x65, 0x6c]))   # NOTIFICATION z C2
        for _ in range(50):
            if len(fake.received) >= 4:
                break
            await asyncio.sleep(0.02)
        assert fake.received[0] == {"type": "hello", "version": 1}
        assert fake.received[2]["event"] == "device_discovered"
        assert fake.received[3] == bytes([0x02, 0x00, 0x01, 0x65, 0x6c])
        await ws.close()
        await asyncio.wait_for(fake.closed.wait(), 5)   # zamknięcie telefonu zamyka połączenie z kontrolerem
        for _ in range(50):
            if not (await (await client.get("/api/state")).json())["ble_phone"]["active"]:
                break
            await asyncio.sleep(0.02)
        assert not (await (await client.get("/api/state")).json())["ble_phone"]["active"]
    finally:
        await client.close()
        await fake.stop()


async def test_relay_tells_bluetooth_loss_from_ordered_disconnect(tmp_path):
    relay = BlePhoneRelay("ws://127.0.0.1:1/ble")
    lost = {"event": "disconnected", "data": {"connection_handle": 1}}
    relay._from_controller({"id": 4, "command": "connect"})
    relay._from_phone({"id": 4, "success": True})
    assert relay.view()["lost"] is False
    relay._from_phone(lost)
    assert relay.view()["lost"] is True
    relay._from_controller({"id": 5, "command": "connect"})
    relay._from_phone({"id": 5, "success": False, "error": "connection_failed"})
    assert relay.view()["lost"] is True   # nieudane ponowienie niczego nie naprawia
    relay._from_controller({"id": 6, "command": "connect"})
    relay._from_phone({"id": 6, "success": True})
    assert relay.view()["lost"] is False
    relay._from_controller({"id": 7, "command": "disconnect"})
    relay._from_phone(lost)
    assert relay.view()["lost"] is False


async def test_closed_phone_page_counts_as_loss_until_next_pairing(tmp_path):
    fake = FakeBleController()
    await fake.start()
    manager, client = await make(tmp_path, f"ws://127.0.0.1:{fake.port}/ws")

    async def view():
        return (await (await client.get("/api/state")).json())["ble_phone"]

    try:
        ws = await client.ws_connect("/api/ble-phone/ws", headers=origin(client))
        await ws.send_str(json.dumps({"type": "hello", "version": 1}))
        await ws.receive()
        assert (await view())["lost"] is False
        await ws.close()
        await asyncio.wait_for(fake.closed.wait(), 5)
        for _ in range(50):
            if not (await view())["active"]:
                break
            await asyncio.sleep(0.02)
        assert (await view())["lost"] is True
        # Parowanie urządzenia z sieci, bez telefonu: stara sesja go nie dotyczy.
        r = await client.post("/api/commission", json={"code": "34970112332", "network_only": True},
                              headers=origin(client))
        assert r.status == 200, await r.text()
        assert (await view())["lost"] is False
    finally:
        await client.close()
        await fake.stop()


async def test_bad_frames_from_phone_end_session(tmp_path):
    fake = FakeBleController()
    await fake.start()
    manager, client = await make(tmp_path, f"ws://127.0.0.1:{fake.port}/ws")
    try:
        ws = await client.ws_connect("/api/ble-phone/ws", headers=origin(client))
        await ws.send_bytes(bytes([0x01, 0x00, 0x01, 0xFF]))   # WRITE_DATA płynie tylko od kontrolera
        msg = await ws.receive()
        assert msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING)
        await asyncio.wait_for(fake.closed.wait(), 5)
        ws = await client.ws_connect("/api/ble-phone/ws", headers=origin(client))
        await ws.send_str("[1, 2]")
        msg = await ws.receive()
        assert msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING)
    finally:
        await client.close()
        await fake.stop()


async def test_phone_session_refusals(tmp_path):
    fake = FakeBleController()
    await fake.start()
    url = f"ws://127.0.0.1:{fake.port}/ws"
    manager, client = await make(tmp_path / "a", url)
    try:
        r = await client.get("/api/ble-phone/ws")   # bez Origin
        assert r.status == 403
        r = await client.get("/api/ble-phone/ws", headers={"Origin": "https://obca.example"})
        assert r.status == 403
        manager.server_info = {"ble_proxy_enabled": False}
        r = await client.get("/api/ble-phone/ws", headers=origin(client))
        assert r.status == 409 and "ble-proxy" in (await r.json())["error"]
    finally:
        await client.close()
    tmp_path.joinpath("b").mkdir()
    manager, client = await make(tmp_path / "b", url, password=None)
    try:
        r = await client.get("/api/ble-phone/ws", headers=origin(client))   # bez hasła panel tylko do podglądu
        assert r.status == 403
    finally:
        await client.close()
    tmp_path.joinpath("c").mkdir()
    manager, client = await make(tmp_path / "c", url)
    try:
        async with TestClient(TestServer(create_app(manager, PANEL_PASSWORD))) as anon:
            r = await anon.get("/api/ble-phone/ws", headers=origin(anon))   # bez logowania
            assert r.status == 401
    finally:
        await client.close()
        await fake.stop()
    assert fake.connections == 0


async def test_controller_without_proxy_endpoint(tmp_path, unused_tcp_port):
    manager, client = await make(tmp_path, f"ws://127.0.0.1:{unused_tcp_port}/ws")
    try:
        ws = await client.ws_connect("/api/ble-phone/ws", headers=origin(client))
        msg = json.loads((await ws.receive()).data)
        assert msg["type"] == "m2s_error" and "BLE_PROXY" in msg["message"]
        assert (await ws.receive()).type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING)
    finally:
        await client.close()


async def test_advert_endpoint(tmp_path):
    manager, client = await make(tmp_path, "ws://127.0.0.1:1/ws")
    try:
        r = await client.post("/api/ble-phone/advert", json={"code": "MT:Y.K9042C00KA0648G00"})
        assert (await r.json())["service_data"] == "AAAP8f8AgAA="
        r = await client.post("/api/ble-phone/advert", json={"code": "123"})
        assert r.status == 400 and "kod" in (await r.json())["error"]
        state = await (await client.get("/api/state")).json()
        assert state["server"]["ble_proxy"] is True and state["ble_phone"]["active"] is False
    finally:
        await client.close()


async def test_probe_result_is_logged(tmp_path, caplog):
    manager, client = await make(tmp_path, "ws://127.0.0.1:1/ws", proxy=False)
    try:
        with caplog.at_level("INFO", logger="m2s_bridge.web"):
            r = await client.post("/api/ble-phone/probe", json={"secure": True, "web_bluetooth": True, "result": "ok"})
        assert r.status == 200
        assert any("próba" in rec.getMessage() and '"web_bluetooth": "True"' in rec.getMessage() for rec in caplog.records)
    finally:
        await client.close()

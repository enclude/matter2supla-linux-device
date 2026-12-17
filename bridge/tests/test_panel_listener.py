# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Limity połączeń gniazda panelu: bezczynne i niedokończone połączenia z sieci nie blokują panelu."""

from __future__ import annotations

import asyncio
import datetime as dt

import aiohttp
import pytest
from aiohttp import web

from m2s_bridge import panel_listener as pl
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.tls import PanelTls, TlsSettings

from test_tls import make_ca

LAN_A, LAN_B, LOCAL = "127.0.0.2", "127.0.0.3", "127.0.0.1"


def _app():
    async def hello(request):
        return web.Response(text="ok")

    async def slow_upload(request):
        data = await request.read()
        return web.Response(text=str(len(data)))

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        async for msg in sock:
            await sock.send_str(msg.data)
        return sock

    app = web.Application()
    app.router.add_get("/", hello)
    app.router.add_post("/upload", slow_upload)
    app.router.add_get("/ws", ws)
    return app


async def _start(tmp_path=None, tls=False):
    panel = None
    if tls:
        ca, _ = make_ca(tmp_path, clock=lambda: dt.datetime.now(dt.timezone.utc))
        panel = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca)
        assert panel.refresh() is True
    runner = web.AppRunner(_app())
    await runner.setup()
    listener = PanelListener(runner.server, panel, lambda h: True)
    # 127.0.0.1 to "pętla zwrotna", inne adresy 127.x udają klientów z sieci (z osobnymi limitami)
    listener.is_local = lambda remote: remote == LOCAL
    listener.plain_allowed = lambda remote: True
    await listener.start("127.0.0.1", 0)
    return runner, listener, listener.ports[0]


async def _stop(runner, listener):
    await listener.close()
    await runner.cleanup()


async def _open(port, source):
    return await asyncio.open_connection("127.0.0.1", port, local_addr=(source, 0))


async def _get(port, source):
    reader, writer = await asyncio.wait_for(_open(port, source), 2)
    try:
        writer.write(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()
        return await asyncio.wait_for(reader.read(), 3)
    finally:
        writer.close()


async def _closed_by_server(reader, timeout):
    try:
        return await asyncio.wait_for(reader.read(), timeout) == b""
    except (asyncio.TimeoutError, ConnectionError):
        return False


async def _settle(listener, expect, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if listener.stats()["lan"] == expect:
            return True
        await asyncio.sleep(0.05)
    return False


async def test_idle_connections_from_one_address_do_not_block_others():
    runner, listener, port = await _start()
    idle = []
    try:
        for _ in range(64):
            idle.append(await _open(port, LAN_A))
        await asyncio.sleep(0.2)
        # adres A zajął tylko swój limit, reszta jest odrzucana od razu
        assert listener.stats()["addresses"][LAN_A] == (pl.MAX_PENDING_PER_ADDRESS, pl.MAX_PENDING_PER_ADDRESS)
        # inny adres z sieci i pętla zwrotna dalej działają
        assert (await _get(port, LAN_B)).startswith(b"HTTP/1.1 200")
        assert (await _get(port, LOCAL)).startswith(b"HTTP/1.1 200")
    finally:
        for _, writer in idle:
            writer.close()
        await _stop(runner, listener)


async def test_loopback_has_its_own_budget(monkeypatch):
    monkeypatch.setattr(pl, "MAX_PENDING", 4)
    monkeypatch.setattr(pl, "MAX_PENDING_PER_ADDRESS", 2)
    runner, listener, port = await _start()
    idle = []
    try:
        for source in ("127.0.0.4", "127.0.0.5", "127.0.0.6", "127.0.0.7", "127.0.0.8"):
            for _ in range(2):
                idle.append(await _open(port, source))
        await asyncio.sleep(0.2)
        assert listener.stats()["lan"][0] == 4
        assert (await _get(port, LOCAL)).startswith(b"HTTP/1.1 200")
    finally:
        for _, writer in idle:
            writer.close()
        await _stop(runner, listener)


async def test_silent_connection_closed_after_sniff_timeout(monkeypatch):
    monkeypatch.setattr(pl, "SNIFF_TIMEOUT", 0.3)
    runner, listener, port = await _start()
    try:
        reader, writer = await _open(port, LAN_A)
        assert await _closed_by_server(reader, 2)
        writer.close()
        assert await _settle(listener, (0, 0))
    finally:
        await _stop(runner, listener)


async def test_incomplete_request_head_is_closed_and_slot_released(monkeypatch):
    monkeypatch.setattr(pl, "HEAD_TIMEOUT", 0.5)
    runner, listener, port = await _start()
    try:
        conns = []
        for _ in range(5):
            reader, writer = await _open(port, LAN_A)
            writer.write(b"G")
            await writer.drain()
            conns.append((reader, writer))
        await asyncio.sleep(0.2)
        assert listener.stats()["addresses"][LAN_A] == (0, 5)   # przekazane do aiohttp
        for reader, writer in conns:
            assert await _closed_by_server(reader, 3)
            writer.close()
        assert await _settle(listener, (0, 0))
        assert listener.stats()["addresses"] == {}
    finally:
        await _stop(runner, listener)


async def test_total_per_address_cap(monkeypatch):
    monkeypatch.setattr(pl, "MAX_PER_ADDRESS", 3)
    runner, listener, port = await _start()
    conns = []
    try:
        for _ in range(3):
            reader, writer = await _open(port, LAN_A)
            writer.write(b"G")
            conns.append((reader, writer))
        await asyncio.sleep(0.2)
        reader, writer = await _open(port, LAN_A)
        assert await _closed_by_server(reader, 2)   # czwarte od razu zamknięte
        writer.close()
        assert (await _get(port, LAN_B)).startswith(b"HTTP/1.1 200")
    finally:
        for _, writer in conns:
            writer.close()
        await _stop(runner, listener)


async def test_long_requests_survive_head_timeout(monkeypatch):
    """Po pełnym nagłówku limit nie działa: powolne wysyłanie i WebSocket trwają dłużej."""
    monkeypatch.setattr(pl, "HEAD_TIMEOUT", 0.4)
    runner, listener, port = await _start()
    try:
        reader, writer = await _open(port, LAN_A)
        writer.write(b"POST /upload HTTP/1.1\r\nHost: x\r\nContent-Length: 6\r\nConnection: close\r\n\r\nab")
        await writer.drain()
        await asyncio.sleep(1.0)
        writer.write(b"cdef")
        await writer.drain()
        answer = await asyncio.wait_for(reader.read(), 3)
        assert answer.startswith(b"HTTP/1.1 200") and answer.endswith(b"6")
        writer.close()

        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(f"http://127.0.0.1:{port}/ws") as sock:
                await asyncio.sleep(1.0)
                await sock.send_str("hej")
                assert (await sock.receive_str()) == "hej"
        assert await _settle(listener, (0, 0))
    finally:
        await _stop(runner, listener)


async def test_tls_handshake_that_never_finishes_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "HANDSHAKE_TIMEOUT", 0.4)
    runner, listener, port = await _start(tmp_path, tls=True)
    try:
        reader, writer = await _open(port, LAN_A)
        writer.write(b"\x16")
        await writer.drain()
        assert await _closed_by_server(reader, 3)
        writer.close()
        assert await _settle(listener, (0, 0))
    finally:
        await _stop(runner, listener)


@pytest.mark.parametrize("address,key", [
    ("192.168.1.5", "192.168.1.5"),
    ("::ffff:10.0.0.1", "10.0.0.1"),
    ("2001:db8::1", "2001:db8::/64"),
    ("fe80::1%eth0", "fe80::/64"),
])
def test_address_key(address, key):
    assert pl.address_key(address) == key

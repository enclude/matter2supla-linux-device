# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Mostek port szeregowy -> TCP (`m2s-bridge serial-tcp`) na pseudoterminalu zamiast płytki."""

import asyncio
import os

import pytest

from m2s_bridge import serial_tcp


class PtyPort:
    """Strona „płytki” to drugi koniec pseudoterminala; read/write jak w pyserial z timeout=0."""

    def __init__(self):
        self.master, self.slave = os.openpty()
        os.set_blocking(self.master, False)
        import tty

        tty.setraw(self.slave)
        tty.setraw(self.master)

    def fileno(self):
        return self.master

    def read(self, size):
        try:
            return os.read(self.master, size)
        except BlockingIOError:
            return b""

    def write(self, data):
        return os.write(self.master, data)


@pytest.mark.parametrize("value", ["6638", ":6638", "127.0.0.1:x", "127.0.0.1:70000"])
def test_parse_listen_rejects(value):
    with pytest.raises(ValueError):
        serial_tcp.parse_listen(value)


def test_parse_listen():
    assert serial_tcp.parse_listen("127.0.0.1:6638") == ("127.0.0.1", 6638)


async def test_bytes_both_ways_and_client_replacement():
    port = PtyPort()
    bridge = serial_tcp.SerialBridge(port)
    loop = asyncio.get_running_loop()
    loop.add_reader(port.fileno(), bridge._readable)
    server = await asyncio.start_server(bridge.handle, "127.0.0.1", 0)
    address = server.sockets[0].getsockname()
    try:
        reader, writer = await asyncio.open_connection(*address)
        writer.write(b"\x7e\x80\x02\x7e")
        await writer.drain()
        async with asyncio.timeout(2):
            received = b""
            while len(received) < 4:
                await asyncio.sleep(0.01)
                try:
                    received += os.read(port.slave, 16)
                except BlockingIOError:
                    pass
        assert received == b"\x7e\x80\x02\x7e"
        os.write(port.slave, b"\x7e\x81\x7e")
        async with asyncio.timeout(2):
            assert await reader.readexactly(3) == b"\x7e\x81\x7e"
        # drugi klient zastępuje pierwszego
        reader2, writer2 = await asyncio.open_connection(*address)
        async with asyncio.timeout(2):
            assert await reader.read() == b""
        await asyncio.sleep(0.05)
        os.write(port.slave, b"ok")
        async with asyncio.timeout(2):
            assert await reader2.readexactly(2) == b"ok"
        writer2.close()
    finally:
        loop.remove_reader(port.fileno())
        server.close()
        await server.wait_closed()
        os.close(port.master)
        os.close(port.slave)

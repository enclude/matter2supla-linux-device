# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Port szeregowy radia jako gniazdo TCP (`m2s-bridge serial-tcp`) - dla serwera Ziggurat.

Płytka ESP32 z mostkiem USB-UART (CH340, CH343, CP2102) ma układ auto-resetu na liniach DTR i RTS:
zwykłe otwarcie portu (także przez serwer Ziggurat) resetuje układ, czasem prosto w tryb programowania.
Ten program otwiera port z DTR i RTS wyłączonymi od pierwszej chwili (ustawione przed `open()`),
raz resetuje układ krótkim impulsem na EN i dalej tylko przekazuje bajty między portem a jednym
klientem TCP. Rozłączenie klienta nie resetuje radia; utrata portu kończy program (kontener wstaje
ponownie). Nasłuch tylko na podanym adresie - domyślnie 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from typing import Any

log = logging.getLogger(__name__)

RESET_PULSE_SEC = 0.1
BOOT_WAIT_SEC = 1.0
CHUNK = 4096


def open_port(device: str, baudrate: int, reset: bool = True) -> Any:
    """Otwiera port bez ruszania DTR/RTS przy otwarciu; `reset` - jeden impuls na EN (RTS) po otwarciu."""
    import serial

    port = serial.Serial()
    port.port = device
    port.baudrate = baudrate
    port.timeout = 0
    port.write_timeout = 2
    port.dtr = False  # przed open(): pyserial ustawia linie od razu przy otwarciu
    port.rts = False
    port.open()
    if reset:
        # Typowy układ auto-resetu: RTS aktywne przy nieaktywnym DTR = EN w stanie niskim (reset), a nóżka
        # wyboru trybu rozruchu pozostaje wysoko - układ startuje z flash, czyli z firmware radia.
        port.rts = True
        time.sleep(RESET_PULSE_SEC)
        port.rts = False
        time.sleep(BOOT_WAIT_SEC)
        port.reset_input_buffer()  # komunikaty startowe bootloadera to nie ramki Spinel
    return port


class SerialBridge:
    """Jeden klient TCP naraz; nowy klient zastępuje poprzedniego."""

    def __init__(self, port: Any) -> None:
        self.port = port
        self.writer: asyncio.StreamWriter | None = None
        self.failed = asyncio.Event()

    def _readable(self) -> None:
        try:
            data = self.port.read(CHUNK)
        except Exception as err:  # noqa: BLE001 - odłączony port
            log.error("port szeregowy: %s", err)
            self.failed.set()
            return
        if data and self.writer is not None and not self.writer.is_closing():
            self.writer.write(data)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        if self.writer is not None:
            log.info("nowy klient %s zastępuje poprzedniego", peer)
            self.writer.close()
        self.writer = writer
        log.info("klient %s połączony", peer)
        try:
            while data := await reader.read(CHUNK):
                await asyncio.to_thread(self.port.write, data)
        except (ConnectionError, OSError) as err:
            log.warning("klient %s: %s", peer, err)
        finally:
            if self.writer is writer:
                self.writer = None
            writer.close()
            log.info("klient %s rozłączony", peer)


async def serve(device: str, baudrate: int, host: str, port_number: int, reset: bool = True) -> int:
    port = await asyncio.to_thread(open_port, device, baudrate, reset)
    log.info("port %s (%d bodów) na %s:%d%s", device, baudrate, host, port_number, ", po resecie radia" if reset else "")
    bridge = SerialBridge(port)
    loop = asyncio.get_running_loop()
    loop.add_reader(port.fileno(), bridge._readable)
    server = await asyncio.start_server(bridge.handle, host, port_number)
    try:
        async with server:
            await bridge.failed.wait()
    finally:
        with contextlib.suppress(Exception):
            loop.remove_reader(port.fileno())
        port.close()
    return 1


def parse_listen(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"adres nasłuchu: host:port, np. 127.0.0.1:6638 (podano {value!r})")
    return host, int(port)


def main(device: str, baudrate: int, listen: str, reset: bool = True) -> int:
    host, port_number = parse_listen(listen)
    if not os.path.exists(device):
        log.error("brak urządzenia %s", device)
        return 1
    return asyncio.run(serve(device, baudrate, host, port_number, reset))

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Protokół M2S-ZNCP: łącznik <-> pudełko Zigbee z koordynatorem na układzie (rodzaj `zigbee-ncp`).

Pudełko (`radio-firmware/`, plik `main/zncp.c`) prowadzi sieć Zigbee stosem Espressifa; łącznik dostaje
ramki APS (ZCL w środku) i zdarzenia, a wysyła polecenia. Opis protokołu: `radio-firmware/README.md`,
„Protokół M2S-ZNCP”; ten moduł jest jego stroną serwerową i nie zależy od zigpy (sterownik zigpy jest w
`zncp_radio.py`), więc da się go sprawdzić bez bibliotek Zigbee.

Ramka (little-endian): `A5 5A | dł. treści u16 | typ u8 | polecenie u8 | id u32 | dane | CRC-16/CCITT-FALSE
treści`. Treść to typ, polecenie, id i dane. Typy: 1 zapytanie, 2 odpowiedź (to samo polecenie i id), 3 zdarzenie
(id = kolejny numer zdarzenia w pudełku).

Pudełko traktujemy jak drugą stronę, której nie ufamy bez reszty: każda odpowiedź i zdarzenie są sprawdzane co
do długości (`Reader` rzuca `ProtocolError`), uszkodzona ramka jest pomijana, a zła odpowiedź kończy tylko to
jedno zapytanie.

Łącza: port szeregowy (konsola pudełka, ramki obok dziennika - do prób i dla płytki przy serwerze) albo TLS po
Wi-Fi z przypiętym certyfikatem i tokenem (`box_link.connect_box`). `NcpClient` sam wznawia zerwane łącze i
dosyła numer ostatniego odebranego zdarzenia - pudełko dosyła zaległe zdarzenia z kolejki albo zgłasza lukę.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
import random
import re
import struct
import time
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

SYNC = b"\xa5\x5a"
HDR = 6  # typ, polecenie, id
OVERHEAD = 6  # synchronizacja, długość, CRC
MAX_BODY = 1024
MAX_ASDU = 256
PROTO = 1
HELLO_PREFIX = "M2S-ZNCP 1 "

REQ, RSP, EVT = 1, 2, 3

HELLO, NET_INFO, FORM, RESET, PERMIT, SEND, GROUP, PING = 1, 2, 3, 4, 5, 6, 7, 8
KEYS_GET, KEY_SET, NEIGHBORS, ENERGY_SCAN, LEAVE_DEVICE = 9, 0x0A, 0x0B, 0x0C, 0x0D

EV_APS, EV_JOIN, EV_ANNCE, EV_LEAVE, EV_PERMIT, EV_NET, EV_AUTH = 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87

OK, E_INVALID, E_NO_MEM, E_BUSY, E_STACK, E_NO_NETWORK, E_TIMEOUT, E_DELIVERY, E_UNKNOWN, E_VERSION, E_NOT_FOUND = range(11)

STATUS_TEXT = {
    E_INVALID: "nieprawidłowe zapytanie",
    E_NO_MEM: "brak pamięci w pudełku",
    E_BUSY: "pudełko zajęte",
    E_STACK: "błąd stosu Zigbee",
    E_NO_NETWORK: "brak sieci Zigbee",
    E_TIMEOUT: "brak potwierdzenia nadania",
    E_DELIVERY: "nadanie nieudane",
    E_UNKNOWN: "nieznane polecenie",
    E_VERSION: "niezgodna wersja protokołu",
    E_NOT_FOUND: "nie znaleziono",
}

ADDR_GROUP, ADDR_NWK, ADDR_IEEE = 1, 2, 3
TX_SECURITY, TX_ACK, TX_FRAG = 0x01, 0x04, 0x08

NET_NONE, NET_FORMING, NET_UP = 0, 1, 2

REQUEST_TIMEOUT_SEC = 10.0
SEND_TIMEOUT_SEC = 35.0  # pudełko samo kończy nadanie po 30 s
FORM_TIMEOUT_SEC = 90.0  # restart pudełka i utworzenie sieci
RECONNECT_SEC = (1.0, 8.0)  # sieć lokalna: po powrocie Wi-Fi pudełka najwyżej kilka sekund przerwy
SERIAL_BOOT_SEC = 3.0
REPLAY_MAX_AGE_SEC = 10.0  # dosłane polecenie klastra (np. przycisk pilota) starsze niż to - pomijane


class NcpError(Exception):
    """Pudełko odpowiedziało błędem (`status`) albo łącze nie działa (`status` = None)."""

    def __init__(self, text: str, status: int | None = None, stack_code: int = 0) -> None:
        super().__init__(text)
        self.status = status
        self.stack_code = stack_code


class ProtocolError(NcpError):
    """Odpowiedź albo zdarzenie w złym formacie."""


# --- ramki --------------------------------------------------------------------------------------------


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (wielomian 0x1021, początek 0xFFFF, bez odbicia, bez końcowego XOR)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def encode(ftype: int, cmd: int, fid: int, payload: bytes = b"") -> bytes:
    body = struct.pack("<BBI", ftype, cmd, fid & 0xFFFFFFFF) + payload
    if len(body) > MAX_BODY:
        raise ValueError(f"ramka za długa ({len(body)} B)")
    return SYNC + struct.pack("<H", len(body)) + body + struct.pack("<H", crc16(body))


@dataclasses.dataclass(frozen=True)
class Frame:
    type: int
    cmd: int
    id: int
    payload: bytes


class Decoder:
    """Ramki ze strumienia bajtów; bajty spoza ramek (dziennik konsoli) i uszkodzone ramki są pomijane."""

    def __init__(self, on_text: Callable[[bytes], None] | None = None) -> None:
        self.buf = bytearray()
        self.bad_frames = 0
        self.skipped = 0
        self.on_text = on_text  # bajty spoza ramek (dziennik konsoli pudełka przy łączu szeregowym)

    def _skip(self, n: int) -> None:
        if n <= 0:
            return
        self.skipped += n
        if self.on_text is not None:
            self.on_text(bytes(self.buf[:n]))
        del self.buf[:n]

    def feed(self, data: bytes) -> list[Frame]:
        self.buf += data
        out: list[Frame] = []
        while True:
            start = self.buf.find(SYNC)
            if start < 0:
                keep = 1 if self.buf.endswith(SYNC[:1]) else 0
                self._skip(len(self.buf) - keep)
                return out
            self._skip(start)
            if len(self.buf) < 4:
                return out
            (body_len,) = struct.unpack_from("<H", self.buf, 2)
            if body_len < HDR or body_len > MAX_BODY:
                self.bad_frames += 1
                self._skip(1)
                continue
            total = body_len + OVERHEAD
            if len(self.buf) < total:
                return out
            body = bytes(self.buf[4 : 4 + body_len])
            (crc,) = struct.unpack_from("<H", self.buf, 4 + body_len)
            if crc != crc16(body):
                self.bad_frames += 1
                self._skip(1)
                continue
            del self.buf[:total]
            ftype, cmd, fid = struct.unpack_from("<BBI", body)
            out.append(Frame(ftype, cmd, fid, body[HDR:]))


class Reader:
    """Odczyt pól z danych ramki; brak bajtów = ProtocolError."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise ProtocolError("za krótka ramka od pudełka")
        chunk = self.data[self.pos : self.pos + n]
        self.pos += n
        return chunk

    def u8(self) -> int:
        return self.take(1)[0]

    def i8(self) -> int:
        return struct.unpack("<b", self.take(1))[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def rest(self) -> bytes:
        return self.take(len(self.data) - self.pos)

    def done(self) -> None:
        if self.pos != len(self.data):
            raise ProtocolError("nadmiarowe bajty w ramce od pudełka")


# --- dane poleceń i zdarzeń -----------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Hello:
    proto: int
    boot_id: int
    resumed: bool
    next_event: int
    uptime_ms: int
    net_state: int
    ieee: bytes
    version: str


@dataclasses.dataclass(frozen=True)
class NetInfo:
    state: int
    channel: int
    pan_id: int
    ext_pan: bytes
    nwk: int
    ieee: bytes
    key: bytes = dataclasses.field(repr=False)
    key_seq: int
    frame_counter: int
    update_id: int
    tx_power: int
    permit_left: int
    children: int


@dataclasses.dataclass(frozen=True)
class KeyEntry:
    ieee: bytes
    key: bytes = dataclasses.field(repr=False)
    tx_counter: int
    rx_counter: int
    attr: int = 0


@dataclasses.dataclass(frozen=True)
class Neighbor:
    ieee: bytes
    nwk: int
    device_type: int  # 0 koordynator, 1 router, 2 urządzenie końcowe
    rx_on: bool
    relationship: int  # 0 rodzic, 1 dziecko, 2 rodzeństwo, ...
    lqi: int
    rssi: int
    depth: int


@dataclasses.dataclass(frozen=True)
class FormParams:
    channel: int
    pan_id: int
    ext_pan: bytes
    key: bytes = dataclasses.field(repr=False)
    key_seq: int = 0
    frame_counter: int = 0
    ieee: bytes = b"\x00" * 8  # same zera = adres fabryczny układu
    update_id: int = 0

    def encode(self) -> bytes:
        if not 11 <= self.channel <= 26 or not 0 <= self.pan_id < 0xFFFF:
            raise ValueError("kanał 11-26 i PAN ID 0x0000-0xFFFE")
        if len(self.ext_pan) != 8 or len(self.key) != 16 or len(self.ieee) != 8:
            raise ValueError("ext PAN i IEEE po 8 B, klucz 16 B")
        return (struct.pack("<BH", self.channel, self.pan_id) + self.ext_pan + self.key
                + struct.pack("<BI", self.key_seq, self.frame_counter & 0xFFFFFFFF) + self.ieee
                + bytes([self.update_id & 0xFF]))


@dataclasses.dataclass(frozen=True)
class SendParams:
    dst_mode: int
    dst: int | bytes  # adres NWK / grupa (int) albo IEEE (8 B)
    dst_ep: int
    src_ep: int
    profile: int
    cluster: int
    asdu: bytes
    tx_options: int = 0
    radius: int = 0

    def encode(self) -> bytes:
        if len(self.asdu) > MAX_ASDU:
            raise ValueError(f"ASDU za długie ({len(self.asdu)} B, najwyżej {MAX_ASDU})")
        if self.tx_options & ~(TX_SECURITY | TX_ACK | TX_FRAG):
            raise ValueError("nieznane opcje nadania")
        if self.dst_mode == ADDR_IEEE:
            if not isinstance(self.dst, (bytes, bytearray)) or len(self.dst) != 8:
                raise ValueError("adres IEEE: 8 B")
            dst = bytes(self.dst)
        elif self.dst_mode in (ADDR_NWK, ADDR_GROUP):
            dst = struct.pack("<H", int(self.dst))
        else:
            raise ValueError("nieznany tryb adresu")
        return (bytes([self.dst_mode]) + dst
                + struct.pack("<BBHHBBH", self.dst_ep, self.src_ep, self.profile, self.cluster,
                              self.tx_options, self.radius, len(self.asdu)) + self.asdu)


@dataclasses.dataclass(frozen=True)
class ApsEvent:
    src_nwk: int | None
    src_ieee: bytes | None
    dst_group: int | None
    dst_nwk: int | None
    dst_ep: int
    src_ep: int
    profile: int
    cluster: int
    lqi: int
    rssi: int
    security: int
    asdu: bytes


@dataclasses.dataclass(frozen=True)
class Event:
    id: int
    kind: int
    box_ms: int
    data: Any
    replayed: bool = False  # dosłane z kolejki po wznowieniu łącza


def parse_hello(data: bytes) -> Hello:
    r = Reader(data)
    _status(r)
    proto, boot, resumed, nxt, uptime, state = r.u16(), r.u32(), r.u8(), r.u32(), r.u32(), r.u8()
    ieee = r.take(8)
    version = r.take(r.u8()).decode("utf-8", errors="replace")
    r.done()
    return Hello(proto, boot, bool(resumed), nxt, uptime, state, ieee, version)


def parse_net_info(data: bytes) -> NetInfo:
    r = Reader(data)
    _status(r)
    state, channel, pan = r.u8(), r.u8(), r.u16()
    ext = r.take(8)
    nwk = r.u16()
    ieee = r.take(8)
    key = r.take(16)
    info = NetInfo(state, channel, pan, ext, nwk, ieee, key, r.u8(), r.u32(), r.u8(), r.i8(), r.u8(), r.u8())
    r.done()
    return info


def parse_keys(data: bytes) -> tuple[list[KeyEntry], bool]:
    r = Reader(data)
    _status(r)
    count, more = r.u8(), r.u8()
    keys = [KeyEntry(r.take(8), r.take(16), r.u32(), r.u32(), r.u8()) for _ in range(count)]
    r.done()
    return keys, bool(more)


def parse_neighbors(data: bytes) -> tuple[list[Neighbor], bool]:
    r = Reader(data)
    _status(r)
    count, more = r.u8(), r.u8()
    out = []
    for _ in range(count):
        ieee, nwk = r.take(8), r.u16()
        out.append(Neighbor(ieee, nwk, r.u8(), bool(r.u8()), r.u8(), r.u8(), r.i8(), r.u8()))
    r.done()
    return out, bool(more)


def parse_event(frame: Frame) -> Event:
    r = Reader(frame.payload)
    ts = r.u32()
    kind = frame.cmd
    data: Any
    if kind == EV_APS:
        src_mode = r.u8()
        src_nwk = src_ieee = None
        if src_mode == ADDR_IEEE:
            src_ieee = r.take(8)
        elif src_mode == ADDR_NWK:
            src_nwk = r.u16()
        else:
            raise ProtocolError("nieznany tryb adresu nadawcy")
        dst_mode = r.u8()
        dst_value = r.u16()
        if dst_mode not in (ADDR_GROUP, ADDR_NWK):
            raise ProtocolError("nieznany tryb adresu odbiorcy")
        dst_ep, src_ep, profile, cluster, lqi, rssi, security = r.u8(), r.u8(), r.u16(), r.u16(), r.u8(), r.i8(), r.u8()
        asdu = r.take(r.u16())
        data = ApsEvent(src_nwk, src_ieee, dst_value if dst_mode == ADDR_GROUP else None,
                        dst_value if dst_mode == ADDR_NWK else None, dst_ep, src_ep, profile, cluster, lqi, rssi,
                        security, asdu)
    elif kind == EV_ANNCE:
        data = {"ieee": r.take(8), "nwk": r.u16(), "capability": r.u8()}
    elif kind == EV_JOIN:
        data = {"ieee": r.take(8), "nwk": r.u16(), "parent": r.u16(), "status": r.u8(), "tc_action": r.u8()}
    elif kind == EV_LEAVE:
        data = {"ieee": r.take(8), "nwk": r.u16(), "leave_type": r.u8()}
    elif kind == EV_AUTH:
        data = {"ieee": r.take(8), "nwk": r.u16(), "type": r.u8(), "status": r.u8()}
    elif kind in (EV_PERMIT, EV_NET):
        data = r.u8()
    else:
        data = r.rest()  # nowsze zdarzenie - zostaje pominięte przez odbiorcę
    r.done()
    return Event(frame.id, kind, ts, data)


def _status(r: Reader) -> None:
    status = r.u8()
    if status != OK:
        stack = r.u8() if r.pos < len(r.data) else 0
        raise NcpError(STATUS_TEXT.get(status, f"błąd {status}"), status, stack)


def is_cluster_command(asdu: bytes) -> bool:
    """Ramka ZCL z poleceniem klastra (np. przycisk pilota), a nie ogólnym (raport, odczyt atrybutów)."""
    return bool(asdu) and (asdu[0] & 0x03) == 0x01


# --- łącza --------------------------------------------------------------------------------------------


class Link:
    box_identity: tuple[str, str] | None = None  # ID i przypięty certyfikat, jeśli łącze jest z pudełkiem

    """Otwarte łącze: `read()` (pusty bajt = koniec), `write()`, `close()`."""

    async def read(self) -> bytes:
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        raise NotImplementedError

    @property
    def label(self) -> str:
        return "?"


class StreamLink(Link):
    def __init__(
        self, reader: asyncio.StreamReader, writer: Any, label: str, box_identity: tuple[str, str] | None = None,
    ) -> None:
        self._reader, self._writer, self._label = reader, writer, label
        self.box_identity = box_identity

    async def read(self) -> bytes:
        return await self._reader.read(4096)

    def write(self, data: bytes) -> None:
        self._writer.write(data)

    async def drain(self) -> None:
        await self._writer.drain()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._writer.close()

    @property
    def label(self) -> str:
        return self._label


class SerialLink(Link):
    """Port szeregowy konsoli pudełka (pyserial, bez ruszania DTR/RTS - inaczej ESP32 wchodzi w programowanie)."""

    def __init__(self, path: str, baudrate: int = 115200) -> None:
        self.path, self.baudrate = path, baudrate
        self._serial: Any = None
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None

    async def open(self) -> "SerialLink":
        import serial  # pyserial (zależność zigpy)

        def _open() -> Any:
            port = serial.Serial()
            port.port, port.baudrate, port.timeout, port.write_timeout = self.path, self.baudrate, 0, 2
            port.exclusive = True
            # Mostek USB-UART płytek ESP32 (CH340, CP210x) steruje resetem przez DTR/RTS, a jądro przy otwarciu
            # portu podnosi obie linie. Na ESP32-C5 z CH340 trzyma to układ w resecie, a zgaszenie linii go
            # uruchamia - otwarcie portu zawsze restartuje pudełko (sieć jest w jego pamięci, wraca sama).
            # Bez zgaszenia linii pudełko stoi. Kolejność: RTS, potem DTR.
            port.open()
            port.rts = False
            port.dtr = False
            return port

        self._serial = await asyncio.to_thread(_open)
        self._loop = asyncio.get_running_loop()
        self._loop.add_reader(self._serial.fileno(), self._on_readable)
        return self

    def _on_readable(self) -> None:
        try:
            data = self._serial.read(self._serial.in_waiting or 1)
        except Exception as err:  # noqa: BLE001 - odłączony port
            log.warning("port %s: %s", self.path, err)
            data = b""
        if not data:
            self._detach()
        self._queue.put_nowait(data)

    def _detach(self) -> None:
        if self._loop is not None and self._serial is not None:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(self._serial.fileno())
        self._loop = None

    async def read(self) -> bytes:
        return await self._queue.get()

    def write(self, data: bytes) -> None:
        self._serial.write(data)

    def close(self) -> None:
        self._detach()
        if self._serial is not None:
            with contextlib.suppress(Exception):
                self._serial.close()
        self._queue.put_nowait(b"")

    @property
    def label(self) -> str:
        return self.path


LinkFactory = Callable[[], Awaitable[Link]]
EventHandler = Callable[[Event], None]


def serial_factory(path: str, baudrate: int = 115200) -> LinkFactory:
    async def factory() -> Link:
        link = SerialLink(path, baudrate)
        await link.open()
        # Otwarcie portu restartuje pudełko (wyżej) - czekamy na start stosu; dziennik startu pomija dekoder.
        await asyncio.sleep(SERIAL_BOOT_SEC)
        # Konsola mogła mieć urwaną linię - nowa linia, żeby ramka zaczęła się na początku linii.
        link.write(b"\n")
        await asyncio.sleep(0.05)
        return link

    return factory


def box_factory(radios_path: str) -> LinkFactory:
    """Pudełko wybrane jako radio Zigbee w `radios.json` (TLS z przypiętym certyfikatem i tokenem)."""
    from pathlib import Path

    from . import box_link

    async def factory() -> Link:
        target = await asyncio.to_thread(box_link.load_target, Path(radios_path), box_link.KIND_ZNCP)
        reader, writer, version = await box_link.connect_box(target, line=HELLO_PREFIX + "{token}\n")
        return StreamLink(reader, writer, f"{target.name} ({target.address}, {version or '?'})",
                          (target.box_id, target.pin))

    return factory


def link_factory(path: str, baudrate: int = 115200) -> LinkFactory:
    """`box:///config/radios.json` (pudełko po Wi-Fi), `serial:///dev/ttyUSB0` albo sama ścieżka portu."""
    if path.startswith("box://"):
        return box_factory(path[len("box://"):] or "/config/radios.json")
    if path.startswith("serial://"):
        path = path[len("serial://"):]
    return serial_factory(path, baudrate)


# --- klient -----------------------------------------------------------------------------------------


CONSOLE_OWN_RE = re.compile(r"^[EW] \(\d+\) m2s")      # ESP_LOGW/ESP_LOGE z kodu pudełka
CONSOLE_COLOR_RE = re.compile(r"\x1b\[[0-9;]*m")          # kolory dziennika ESP-IDF


class NcpClient:
    """Zapytania i zdarzenia M2S-ZNCP z samoczynnym wznawianiem łącza.

    - `start()` łączy się (pierwsze połączenie musi się udać) i uruchamia odczyt; po zerwaniu łącza klient sam
      łączy się ponownie (rosnąca przerwa), wysyła HELLO z numerem ostatniego zdarzenia i dostaje zaległe.
    - `on_event(Event)` - każde zdarzenie raz i po kolei (powtórzenia po wznowieniu są odrzucane).
    - `on_resync(powód)` - pudełko się zrestartowało albo część zdarzeń przepadła: stan urządzeń trzeba
      odświeżyć z sieci.
    - `on_link(bool)` - łącze wstało / padło.
    """

    def __init__(self, factory: LinkFactory, on_event: EventHandler | None = None,
                 on_resync: Callable[[str], None] | None = None, on_link: Callable[[bool], None] | None = None,
                 reconnect: tuple[float, float] = RECONNECT_SEC) -> None:
        self._factory = factory
        self.on_event = on_event
        self.on_resync = on_resync
        self.on_link = on_link
        self._reconnect = reconnect
        self._link: Link | None = None
        self._decoder = Decoder()
        self._pending: dict[tuple[int, int], asyncio.Future[bytes]] = {}
        self._next_id = random.randint(1, 0x7FFFFFFF)
        self._task: asyncio.Task[None] | None = None
        self._closing = False
        self._up = asyncio.Event()
        self.boot_id = 0
        self.last_event = 0
        self.hello: Hello | None = None
        self.reconnects = 0
        self.events_skipped = 0
        self._clock_offset = 0.0  # czas pudełka (ms) minus czas lokalny (ms) przy ostatnim HELLO
        self._console = bytearray()
        self.console_log = logging.getLogger(__name__ + ".console")

    @property
    def connected(self) -> bool:
        return self._up.is_set()

    @property
    def box_identity(self) -> tuple[str, str] | None:
        return self._link.box_identity if self._link is not None and self.connected else None

    @property
    def link_label(self) -> str:
        return self._link.label if self._link else ""

    async def start(self) -> Hello:
        await self._open()
        self._task = asyncio.create_task(self._run(), name="m2s-zncp")
        assert self.hello is not None
        return self.hello

    async def close(self) -> None:
        self._closing = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self._drop("zamknięte")

    def force_reconnect(self, why: str) -> None:
        """Zamyka bieżące łącze; `_run` łączy się od nowa ze wznowieniem zdarzeń (sieć w pudełku działa dalej).
        Dla łącza, które milczy - np. sesja TLS zawieszona po stronie Wi-Fi - bez czekania na limity TCP."""
        if self._link is not None and not self._closing:
            self._drop(why)

    async def wait_connected(self, timeout: float) -> bool:
        if self._up.is_set():
            return True
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._up.wait(), timeout)
        return self._up.is_set()

    async def _open(self) -> None:
        link = await self._factory()
        self._link = link
        self._decoder = Decoder(self._on_console)
        reader = asyncio.create_task(self._read_loop(link))
        try:
            payload = struct.pack("<HII", PROTO, self.boot_id, self.last_event)
            raw = await self._request_on(link, HELLO, payload, REQUEST_TIMEOUT_SEC, reader)
            hello = parse_hello(raw)
        except BaseException:
            reader.cancel()
            link.close()
            self._link = None
            raise
        self._reader_task = reader
        rebooted = self.boot_id != 0 and hello.boot_id != self.boot_id
        gap = self.boot_id != 0 and not rebooted and not hello.resumed
        self.boot_id = hello.boot_id
        self.last_event = hello.next_event - 1
        self.hello = hello
        self._clock_offset = hello.uptime_ms - time.monotonic() * 1000
        self._up.set()
        log.info("pudełko Zigbee: połączono przez %s, firmware %s, sieć %s%s", link.label, hello.version,
                 {NET_NONE: "brak", NET_FORMING: "w tworzeniu", NET_UP: "działa"}.get(hello.net_state, "?"),
                 " (bez luki w zdarzeniach)" if hello.resumed else "")
        if self.on_link:
            self.on_link(True)
        if rebooted and self.on_resync:
            self.on_resync("pudełko uruchomiło się ponownie")
        elif gap and self.on_resync:
            self.on_resync("część zdarzeń z pudełka przepadła (przerwa w łączu)")

    def _on_console(self, data: bytes) -> None:
        """Dziennik konsoli pudełka (łącze szeregowe) - linie do loggera `m2s_bridge.zncp.console`: ostrzeżenia
        i błędy samego firmware pudełka (znaczniki `m2s*`, np. utrata Wi-Fi) jako INFO, reszta DEBUG."""
        self._console += data
        while b"\n" in self._console:
            line, _, rest = bytes(self._console).partition(b"\n")
            self._console = bytearray(rest)
            text = CONSOLE_COLOR_RE.sub("", line.decode("utf-8", errors="replace")).strip()
            if text:
                level = logging.INFO if CONSOLE_OWN_RE.match(text) else logging.DEBUG
                self.console_log.log(level, "%s", text[:300])
        if len(self._console) > 1024:
            self._console.clear()

    async def _run(self) -> None:
        failures = 0
        while not self._closing:
            reader = getattr(self, "_reader_task", None)
            if reader is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await reader
            if self._closing:
                return
            self._drop("łącze z pudełkiem zerwane")
            while not self._closing:
                delay = min(self._reconnect[0] * (2 ** min(failures, 6)), self._reconnect[1])
                if failures:
                    await asyncio.sleep(delay)
                try:
                    await self._open()
                    self.reconnects += 1
                    failures = 0
                    break
                except (NcpError, OSError, asyncio.TimeoutError) as err:
                    failures += 1
                    if failures in (1, 5) or failures % 20 == 0:
                        log.warning("pudełko Zigbee: brak połączenia (%s) - ponawiam", err)
                except Exception as err:  # noqa: BLE001 - np. zły plik radios.json; ponawiamy
                    failures += 1
                    if failures in (1, 5) or failures % 20 == 0:
                        log.warning("pudełko Zigbee: %s - ponawiam", err)

    def _drop(self, why: str) -> None:
        was_up = self._up.is_set()
        self._up.clear()
        if self._link is not None:
            self._link.close()
            self._link = None
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(NcpError(why))
        self._pending.clear()
        if was_up:
            log.warning("pudełko Zigbee: %s", why)
            if self.on_link:
                self.on_link(False)

    async def _read_loop(self, link: Link) -> None:
        while True:
            data = await link.read()
            if not data:
                return
            for frame in self._decoder.feed(data):
                self._dispatch(frame)

    def _dispatch(self, frame: Frame) -> None:
        if frame.type == RSP:
            fut = self._pending.pop((frame.cmd, frame.id), None)
            if fut is not None and not fut.done():
                fut.set_result(frame.payload)
            return
        if frame.type != EVT:
            return
        if frame.id <= self.last_event:
            return  # powtórzenie
        if self.last_event and frame.id != self.last_event + 1:
            lost = frame.id - self.last_event - 1
            log.warning("pudełko Zigbee: przepadło %d zdarzeń", lost)
            if self.on_resync:
                self.on_resync(f"przepadło {lost} zdarzeń z pudełka")
        self.last_event = frame.id
        try:
            event = parse_event(frame)
        except ProtocolError as err:
            self.events_skipped += 1
            log.warning("pudełko Zigbee: pominięte zdarzenie 0x%02x: %s", frame.cmd, err)
            return
        age_ms = time.monotonic() * 1000 + self._clock_offset - event.box_ms
        if age_ms > REPLAY_MAX_AGE_SEC * 1000:
            event = dataclasses.replace(event, replayed=True)
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:  # noqa: BLE001 - błąd odbiorcy nie zatrzymuje odczytu
                log.exception("pudełko Zigbee: obsługa zdarzenia 0x%02x", frame.cmd)

    def event_age_sec(self, event: Event) -> float:
        return max(0.0, (time.monotonic() * 1000 + self._clock_offset - event.box_ms) / 1000)

    def _new_id(self) -> int:
        self._next_id = (self._next_id % 0xFFFFFFFF) + 1
        return self._next_id

    async def _request_on(self, link: Link, cmd: int, payload: bytes, timeout: float,
                          reader: asyncio.Task[None] | None = None) -> bytes:
        fid = self._new_id()
        fut: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._pending[(cmd, fid)] = fut
        try:
            link.write(encode(REQ, cmd, fid, payload))
            await link.drain()
            waiters: set[asyncio.Future[Any]] = {fut}
            if reader is not None:
                waiters.add(reader)
            done, _ = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if fut in done:
                return fut.result()
            if reader is not None and reader in done:
                raise NcpError("pudełko zamknęło łącze")
            raise NcpError(f"pudełko nie odpowiedziało w {timeout:.0f} s", E_TIMEOUT)
        except (OSError, ConnectionError) as err:
            raise NcpError(f"zapis do pudełka nieudany ({type(err).__name__})") from None
        finally:
            self._pending.pop((cmd, fid), None)

    async def request(self, cmd: int, payload: bytes = b"", timeout: float = REQUEST_TIMEOUT_SEC) -> bytes:
        """Odpowiedź z pierwszym bajtem statusu (parsery sprawdzają go same)."""
        link = self._link
        if link is None or not self._up.is_set():
            raise NcpError("brak łącza z pudełkiem Zigbee")
        return await self._request_on(link, cmd, payload, timeout)

    async def request_ok(self, cmd: int, payload: bytes = b"", timeout: float = REQUEST_TIMEOUT_SEC) -> bytes:
        """Jak `request`, ale błąd pudełka jako NcpError; zwraca dane po statusie."""
        r = Reader(await self.request(cmd, payload, timeout))
        _status(r)
        return r.rest()

    # --- polecenia ---

    async def net_info(self) -> NetInfo:
        return parse_net_info(await self.request(NET_INFO))

    async def permit(self, seconds: int) -> None:
        await self.request_ok(PERMIT, bytes([max(0, min(int(seconds), 254))]))

    async def send(self, params: SendParams, timeout: float = SEND_TIMEOUT_SEC) -> None:
        await self.request_ok(SEND, params.encode(), timeout)

    async def group(self, add: bool, group: int, endpoint: int = 1) -> None:
        await self.request_ok(GROUP, struct.pack("<BHB", 1 if add else 0, group, endpoint))

    async def ping(self) -> dict[str, int]:
        r = Reader(await self.request_ok(PING))
        out = {"uptime_ms": r.u32(), "stack_alive": r.u8(), "net_state": r.u8(), "free_heap": r.u32()}
        r.done()
        return out

    async def keys(self) -> list[KeyEntry]:
        out: list[KeyEntry] = []
        while True:
            chunk, more = parse_keys(await self.request(KEYS_GET, bytes([len(out) & 0xFF])))
            out += chunk
            if not more or not chunk or len(out) >= 255:
                return out

    async def key_set(self, entry: KeyEntry) -> None:
        await self.request_ok(KEY_SET, entry.ieee + entry.key + struct.pack("<II", entry.tx_counter, entry.rx_counter))

    async def neighbors(self) -> list[Neighbor]:
        out: list[Neighbor] = []
        while True:
            chunk, more = parse_neighbors(await self.request(NEIGHBORS, bytes([len(out) & 0xFF])))
            out += chunk
            if not more or not chunk or len(out) >= 255:
                return out

    async def leave_device(self, ieee: bytes, nwk: int) -> None:
        await self.request_ok(LEAVE_DEVICE, ieee + struct.pack("<H", nwk))

    async def form(self, params: FormParams, timeout: float = FORM_TIMEOUT_SEC) -> NetInfo:
        """Nowa sieć: pudełko zapisuje parametry, kasuje starą sieć i uruchamia się ponownie. Czeka na sieć."""
        await self.request_ok(FORM, params.encode())
        return await self._wait_network(timeout)

    async def reset(self, erase: bool = False) -> None:
        with contextlib.suppress(NcpError):
            await self.request_ok(RESET, bytes([1 if erase else 0]))

    async def _wait_network(self, timeout: float) -> NetInfo:
        deadline = time.monotonic() + timeout
        await asyncio.sleep(1.0)  # pudełko odpowiada przed restartem
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if await self.wait_connected(max(0.1, min(5.0, deadline - time.monotonic()))):
                try:
                    info = await self.net_info()
                    if info.state == NET_UP:
                        return info
                except NcpError as err:
                    last_err = err
            await asyncio.sleep(1.0)
        raise NcpError(f"pudełko nie utworzyło sieci w {timeout:.0f} s" + (f" ({last_err})" if last_err else ""),
                       E_TIMEOUT)


def random_ext_pan() -> bytes:
    return os.urandom(8)

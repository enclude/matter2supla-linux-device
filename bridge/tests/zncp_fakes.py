# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Atrapa pudełka Zigbee z koordynatorem (protokół M2S-ZNCP) do testów `zncp.py` i `zncp_radio.py`.

Zachowanie jak w `radio-firmware/thread-br/main/zncp.c` (HELLO z wznowieniem, kolejka zdarzeń z numerami,
FORM z restartem i nowym `boot_id`, SEND z potwierdzeniem), bez stosu Zigbee: sieć to kilka pól, a każde
nadanie zapisuje się w `sent`."""

from __future__ import annotations

import asyncio
import struct

from m2s_bridge import zncp


class FakeLink(zncp.Link):
    def __init__(self, box: "FakeBox") -> None:
        self.box = box
        self.inbox: asyncio.Queue[bytes] = asyncio.Queue()
        self.closed = False
        self.decoder = zncp.Decoder()

    async def read(self) -> bytes:
        return await self.inbox.get()

    def write(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("zamknięte")
        for frame in self.decoder.feed(data):
            self.box.handle(self, frame)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.inbox.put_nowait(b"")
        if self.box.link is self:
            self.box.link = None

    @property
    def label(self) -> str:
        return "atrapa"


class FakeBox:
    def __init__(self) -> None:
        self.boot_id = 1001
        self.uptime_ms = 500_000
        self.events: list[tuple[int, bytes]] = []  # (numer, ramka)
        self.next_event = 1
        self.keep_events = 1000
        self.link: FakeLink | None = None
        self.links = 0
        self.refuse = False
        self.state = zncp.NET_NONE
        self.channel, self.pan, self.ext = 0, 0xFFFF, b"\x00" * 8
        self.ieee = bytes.fromhex("fcc5c8feff8dbd44")
        self.key = b"\x00" * 16
        self.fc = 0
        self.keys: list[zncp.KeyEntry] = []
        self.neighbors: list[zncp.Neighbor] = []
        self.groups: set[tuple[int, int]] = set()
        self.keys_api = True  # False = firmware na stosie 2.0.5 (bez zapisu kluczy łącza)
        self.permit_s = 0
        self.sent: list[zncp.SendParams] = []
        self.send_status = zncp.OK
        self.send_stack_code = 0
        self.mute = False  # nie odpowiada (przekroczenie czasu)
        self.requests: list[int] = []
        self.leaves: list[tuple[bytes, int]] = []
        self.stack_alive = 1

    # --- łącze ---

    async def connect(self) -> FakeLink:
        if self.refuse:
            raise OSError("pudełko niedostępne")
        if self.link is not None:
            self.link.close()
        self.link = FakeLink(self)
        self.links += 1
        return self.link

    def drop(self) -> None:
        if self.link is not None:
            self.link.close()

    def reboot(self) -> None:
        self.drop()
        self.boot_id += 1
        self.events.clear()
        self.next_event = 1

    # --- zdarzenia ---

    def event(self, kind: int, data: bytes, box_ms: int | None = None) -> int:
        ts = self.uptime_ms if box_ms is None else box_ms
        fid = self.next_event
        self.next_event += 1
        frame = zncp.encode(zncp.EVT, kind, fid, struct.pack("<I", ts) + data)
        self.events.append((fid, frame))
        self.events = self.events[-self.keep_events:]
        if self.link is not None and getattr(self.link, "active", False):
            self.link.inbox.put_nowait(frame)
        return fid

    def aps(self, src_nwk: int, cluster: int, asdu: bytes, profile: int = 0x0104, src_ep: int = 1, dst_ep: int = 1,
            group: int | None = None, box_ms: int | None = None, dst_nwk: int = 0) -> int:
        dst = bytes([zncp.ADDR_GROUP]) + struct.pack("<H", group) if group is not None else \
            bytes([zncp.ADDR_NWK]) + struct.pack("<H", dst_nwk)
        data = (bytes([zncp.ADDR_NWK]) + struct.pack("<H", src_nwk) + dst
                + struct.pack("<BBHHBbB", dst_ep, src_ep, profile, cluster, 200, -50, 0)
                + struct.pack("<H", len(asdu)) + asdu)
        return self.event(zncp.EV_APS, data, box_ms)

    # --- zapytania ---

    def reply(self, link: FakeLink, frame: zncp.Frame, payload: bytes) -> None:
        link.inbox.put_nowait(zncp.encode(zncp.RSP, frame.cmd, frame.id, payload))

    def handle(self, link: FakeLink, frame: zncp.Frame) -> None:
        self.requests.append(frame.cmd)
        if self.mute:
            return
        p = frame.payload
        if frame.cmd == zncp.HELLO:
            proto, boot, last = struct.unpack("<HII", p)
            nxt = self.next_event
            resumed = False
            oldest = self.events[0][0] if self.events else self.next_event
            if boot == self.boot_id and last:
                if last + 1 >= oldest:
                    nxt, resumed = last + 1, True
            ver = b"fake-1"
            self.reply(link, frame, bytes([zncp.OK]) + struct.pack("<HIBII", zncp.PROTO, self.boot_id, resumed, nxt,
                                                                     self.uptime_ms)
                       + bytes([self.state]) + self.ieee + bytes([len(ver)]) + ver)
            link.active = True  # type: ignore[attr-defined]
            for fid, ev in self.events:
                if fid >= nxt:
                    link.inbox.put_nowait(ev)
        elif frame.cmd == zncp.NET_INFO:
            up = self.state == zncp.NET_UP
            self.reply(link, frame, bytes([zncp.OK, self.state, self.channel if up else 0])
                       + struct.pack("<H", self.pan if up else 0xFFFF) + self.ext + struct.pack("<H", 0)
                       + self.ieee + (self.key if up else b"\x00" * 16)
                       + struct.pack("<BIBbBB", 0, self.fc, 0, 10, self.permit_s, 0))
        elif frame.cmd == zncp.PING:
            self.reply(link, frame, bytes([zncp.OK]) + struct.pack("<IBBI", self.uptime_ms, self.stack_alive,
                                                                     self.state, 100000))
        elif frame.cmd == zncp.PERMIT:
            if self.state != zncp.NET_UP:
                self.reply(link, frame, bytes([zncp.E_NO_NETWORK]))
                return
            self.permit_s = p[0]
            self.reply(link, frame, bytes([zncp.OK]))
            self.event(zncp.EV_PERMIT, bytes([p[0]]))
        elif frame.cmd == zncp.FORM:
            r = zncp.Reader(p)
            channel, pan = r.u8(), r.u16()
            ext, key = r.take(8), r.take(16)
            _seq, fc = r.u8(), r.u32()
            ieee = r.take(8)
            self.reply(link, frame, bytes([zncp.OK]))
            self.reboot()
            self.state, self.channel, self.pan, self.ext, self.key, self.fc = zncp.NET_UP, channel, pan, ext, key, fc
            if ieee != b"\x00" * 8:
                self.ieee = ieee
            self.keys = []
        elif frame.cmd == zncp.SEND:
            r = zncp.Reader(p)
            mode = r.u8()
            dst: int | bytes = r.take(8) if mode == zncp.ADDR_IEEE else r.u16()
            dst_ep, src_ep, profile, cluster, txo, radius = r.u8(), r.u8(), r.u16(), r.u16(), r.u8(), r.u8()
            asdu = r.take(r.u16())
            r.done()
            self.sent.append(zncp.SendParams(mode, dst, dst_ep, src_ep, profile, cluster, asdu, txo, radius))
            if self.send_status != zncp.OK:
                self.reply(link, frame, bytes([self.send_status, self.send_stack_code]))
            else:
                self.reply(link, frame, bytes([zncp.OK, 0]))
        elif frame.cmd == zncp.GROUP:
            add, group, ep = struct.unpack("<BHB", p)
            (self.groups.add if add else self.groups.discard)((group, ep))
            self.reply(link, frame, bytes([zncp.OK]))
        elif frame.cmd == zncp.KEY_SET and not self.keys_api:
            self.reply(link, frame, bytes([zncp.E_UNKNOWN]))
        elif frame.cmd == zncp.KEY_SET:
            r = zncp.Reader(p)
            self.keys.append(zncp.KeyEntry(r.take(8), r.take(16), r.u32(), r.u32(), 2))
            self.reply(link, frame, bytes([zncp.OK]))
        elif frame.cmd == zncp.KEYS_GET:
            start = p[0]
            chunk = self.keys[start:start + 16]
            self.reply(link, frame, bytes([zncp.OK, len(chunk), int(start + 16 < len(self.keys))])
                       + b"".join(k.ieee + k.key + struct.pack("<IIB", k.tx_counter, k.rx_counter, k.attr) for k in chunk))
        elif frame.cmd == zncp.NEIGHBORS:
            start = p[0]
            chunk = self.neighbors[start:start + 40]
            self.reply(link, frame, bytes([zncp.OK, len(chunk), int(start + 40 < len(self.neighbors))])
                       + b"".join(n.ieee + struct.pack("<HBBBBbB", n.nwk, n.device_type, n.rx_on, n.relationship,
                                                       n.lqi, n.rssi, n.depth) for n in chunk))
        elif frame.cmd == zncp.LEAVE_DEVICE:
            self.leaves.append((p[:8], struct.unpack("<H", p[8:10])[0]))
            self.reply(link, frame, bytes([zncp.OK]))
        elif frame.cmd == zncp.RESET:
            self.reply(link, frame, bytes([zncp.OK]))
            if p[0] == 1:
                self.state = zncp.NET_NONE
            self.reboot()
        else:
            self.reply(link, frame, bytes([zncp.E_UNKNOWN]))

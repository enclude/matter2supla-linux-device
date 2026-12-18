# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Protokół M2S-ZNCP po stronie łącznika (`zncp.py`) z atrapą pudełka - bez bibliotek Zigbee."""

import asyncio
import struct

import pytest

from m2s_bridge import zncp

from zncp_fakes import FakeBox


def test_crc_matches_ccitt_false():
    assert zncp.crc16(b"123456789") == 0x29B1  # wartość kontrolna CRC-16/CCITT-FALSE


def test_frame_roundtrip_and_resync():
    frame = zncp.encode(zncp.REQ, zncp.PING, 7, b"\x01\x02")
    assert frame[:2] == zncp.SYNC and struct.unpack("<H", frame[2:4])[0] == 8
    text = []
    dec = zncp.Decoder(on_text=text.append)
    broken = bytearray(frame)
    broken[-1] ^= 0xFF
    out = dec.feed(b"I (123) log\n\xa5" + bytes(broken) + frame[:5])
    assert out == [] and dec.bad_frames == 1
    out = dec.feed(frame[5:] + b"tail\n")
    assert out == [zncp.Frame(zncp.REQ, zncp.PING, 7, b"\x01\x02")]
    assert b"".join(text).startswith(b"I (123) log\n")


def test_decoder_rejects_bad_length():
    dec = zncp.Decoder()
    assert dec.feed(zncp.SYNC + struct.pack("<H", 2000) + b"\x00" * 10) == []
    assert dec.bad_frames >= 1
    with pytest.raises(ValueError):
        zncp.encode(zncp.REQ, zncp.SEND, 1, b"\x00" * zncp.MAX_BODY)


def test_send_params_layout_matches_firmware():
    # Układ jak w m2s_zncp_parse_send (test_core.c): tryb, adres, ep, profil, klaster, opcje, promień, ASDU.
    p = zncp.SendParams(zncp.ADDR_NWK, 0xA228, 1, 1, 0x0104, 0x0006, b"\x01\x22\x02", zncp.TX_ACK, 0)
    raw = p.encode()
    assert raw == bytes([2]) + b"\x28\xa2" + bytes([1, 1]) + b"\x04\x01\x06\x00" + bytes([4, 0]) + b"\x03\x00\x01\x22\x02"
    assert raw[9] == zncp.TX_ACK
    with pytest.raises(ValueError):
        zncp.SendParams(zncp.ADDR_NWK, 1, 1, 1, 0, 0, b"", 0x80).encode()
    with pytest.raises(ValueError):
        zncp.SendParams(zncp.ADDR_IEEE, b"\x00" * 7, 1, 1, 0, 0, b"").encode()
    with pytest.raises(ValueError):
        zncp.SendParams(zncp.ADDR_NWK, 1, 1, 1, 0, 0, b"\x00" * 257).encode()


def test_form_params_layout():
    f = zncp.FormParams(12, 0xC915, bytes(range(8)), bytes(range(16)), 0, 131554)
    raw = f.encode()
    assert len(raw) == 41 and raw[0] == 12 and raw[1:3] == b"\x15\xc9" and raw[28:32] == struct.pack("<I", 131554)
    with pytest.raises(ValueError):
        zncp.FormParams(27, 1, bytes(8), bytes(16)).encode()
    with pytest.raises(ValueError):
        zncp.FormParams(11, 0xFFFF, bytes(8), bytes(16)).encode()


def test_parsers_reject_short_frames():
    with pytest.raises(zncp.ProtocolError):
        zncp.parse_net_info(bytes([zncp.OK, 2, 11]))
    with pytest.raises(zncp.ProtocolError):
        zncp.parse_event(zncp.Frame(zncp.EVT, zncp.EV_APS, 1, b"\x00\x00\x00\x00\x02\x01"))
    with pytest.raises(zncp.NcpError) as err:
        zncp.parse_net_info(bytes([zncp.E_BUSY]))
    assert err.value.status == zncp.E_BUSY


def _client(box, **kw):
    return zncp.NcpClient(box.connect, reconnect=(0.01, 0.05), **kw)


async def test_hello_requests_and_events():
    box = FakeBox()
    events, links = [], []
    c = _client(box, on_event=events.append, on_link=links.append)
    hello = await c.start()
    assert hello.boot_id == box.boot_id and hello.version == "fake-1" and links == [True]
    assert (await c.net_info()).state == zncp.NET_NONE
    with pytest.raises(zncp.NcpError) as err:
        await c.permit(60)
    assert err.value.status == zncp.E_NO_NETWORK
    info = await c.form(zncp.FormParams(15, 0x1234, bytes(8), bytes(range(16)), 0, 500))
    assert info.state == zncp.NET_UP and info.channel == 15 and info.pan_id == 0x1234 and info.frame_counter == 500
    await c.permit(300)  # przycięte do 254
    assert box.permit_s == 254
    box.aps(0xA228, 0x0006, b"\x18\x01\x0a\x00\x00\x10\x01")
    await asyncio.sleep(0.05)
    aps = [e for e in events if e.kind == zncp.EV_APS]
    assert len(aps) == 1 and aps[0].data.src_nwk == 0xA228 and aps[0].data.asdu.endswith(b"\x01")
    assert any(e.kind == zncp.EV_PERMIT and e.data == 254 for e in events)
    await c.close()


async def test_send_status_and_timeout():
    box = FakeBox()
    c = _client(box)
    await c.start()
    box.send_status, box.send_stack_code = zncp.E_DELIVERY, 0xA7
    with pytest.raises(zncp.NcpError) as err:
        await c.send(zncp.SendParams(zncp.ADDR_NWK, 1, 1, 1, 0x104, 6, b"\x01\x01\x02"))
    assert err.value.status == zncp.E_DELIVERY and err.value.stack_code == 0xA7
    box.mute = True
    with pytest.raises(zncp.NcpError) as err:
        await c.request_ok(zncp.PING, timeout=0.1)
    assert err.value.status == zncp.E_TIMEOUT
    await c.close()


async def test_reconnect_resumes_events_without_gap():
    box = FakeBox()
    events, resync = [], []
    c = _client(box, on_event=events.append, on_resync=resync.append)
    await c.start()
    box.aps(1, 6, b"\x18\x01\x0a")
    await asyncio.sleep(0.02)
    box.drop()
    box.aps(1, 6, b"\x18\x02\x0a")  # w czasie przerwy - czeka w kolejce pudełka
    box.aps(1, 6, b"\x18\x03\x0a")
    assert await c.wait_connected(2)
    await asyncio.sleep(0.05)
    assert [e.data.asdu[1] for e in events if e.kind == zncp.EV_APS] == [1, 2, 3]
    assert resync == [] and c.reconnects == 1
    await c.close()


async def test_reboot_and_lost_events_request_resync():
    box = FakeBox()
    resync = []
    c = _client(box, on_resync=resync.append)
    await c.start()
    box.aps(1, 6, b"\x18\x01\x0a")
    await asyncio.sleep(0.02)
    box.reboot()
    assert await c.wait_connected(2)
    await asyncio.sleep(0.02)
    assert resync and "ponownie" in resync[-1]
    # Kolejka w pudełku przepełniona w czasie przerwy - luka.
    box.keep_events = 2
    box.drop()
    for i in range(5):
        box.aps(1, 6, bytes([0x18, i, 0x0a]))
    await asyncio.sleep(0.01)
    assert await c.wait_connected(2)
    await asyncio.sleep(0.05)
    assert any("przepadł" in r for r in resync)
    await c.close()


async def test_pending_requests_fail_when_link_drops():
    box = FakeBox()
    c = _client(box)
    await c.start()
    box.mute = True
    task = asyncio.create_task(c.request_ok(zncp.PING, timeout=5))
    await asyncio.sleep(0.02)
    box.mute = False
    box.drop()
    with pytest.raises(zncp.NcpError):
        await task
    assert await c.wait_connected(2)
    await c.ping()
    await c.close()


async def test_old_cluster_command_is_marked_replayed():
    box = FakeBox()
    events = []
    c = _client(box, on_event=events.append)
    await c.start()
    box.aps(1, 6, b"\x01\x05\x02", box_ms=box.uptime_ms - 60_000)  # sprzed minuty
    box.aps(1, 6, b"\x01\x06\x02")
    await asyncio.sleep(0.05)
    flags = [e.replayed for e in events if e.kind == zncp.EV_APS]
    assert flags == [True, False]
    assert zncp.is_cluster_command(b"\x01\x05\x02") and not zncp.is_cluster_command(b"\x18\x01\x0a")
    await c.close()


def test_link_factory_paths():
    assert zncp.link_factory("box:///config/radios.json") is not None
    assert zncp.link_factory("/dev/ttyUSB0") is not None
    assert zncp.link_factory("serial:///dev/ttyUSB0") is not None


def test_console_lines_of_box_firmware_warnings_are_info(caplog):
    import logging

    client = zncp.NcpClient(lambda: None)
    caplog.set_level(logging.DEBUG, logger="m2s_bridge.zncp.console")
    client._on_console(b"\x1b[0;33mW (30201) m2s_wifi: brak po\xc5\x82\xc4\x85czenia z Wi-Fi (pow\xc3\xb3d 2)\x1b[0m\n"
                       b"W (7806) wifi:(cap)capinfo:0x1511\nI (3150) m2s_zncp: PAN ID\n")
    levels = [(r.levelno, r.getMessage()[:12]) for r in caplog.records]
    assert levels == [(logging.INFO, "W (30201) m2"), (logging.DEBUG, "W (7806) wif"), (logging.DEBUG, "I (3150) m2s")]

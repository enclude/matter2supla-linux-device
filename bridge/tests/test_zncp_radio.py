# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sterownik zigpy `m2s-ncp` (`zncp_radio.py`) z atrapą pudełka: tworzenie i odtwarzanie sieci, nadawanie,
odbiór ramek APS i zdarzeń, strażnik. Pomijany bez bibliotek Zigbee (dodatek `zigbee`)."""

import asyncio
from types import SimpleNamespace

import pytest

zigpy = pytest.importorskip("zigpy")
pytest.importorskip("zha")

import zigpy.backups  # noqa: E402
import zigpy.exceptions  # noqa: E402
import zigpy.state  # noqa: E402
import zigpy.types as t  # noqa: E402

from m2s_bridge import zigbee as zb  # noqa: E402
from m2s_bridge import zigbee_model as zm  # noqa: E402
from m2s_bridge import zncp  # noqa: E402
from m2s_bridge import zncp_radio  # noqa: E402

from zncp_fakes import FakeBox  # noqa: E402

BULB = t.EUI64.convert("1c:34:f1:ff:fe:76:7a:5f")


@pytest.fixture
def box(monkeypatch):
    fake = FakeBox()

    def factory(path, baudrate):
        return fake.connect

    monkeypatch.setattr(zncp_radio.ControllerApplication, "link_factory", staticmethod(factory))
    monkeypatch.setattr(zncp, "RECONNECT_SEC", (0.01, 0.05))
    return fake


def _config(tmp_path, channel=15):
    return {
        "database_path": str(tmp_path / "zigbee.db"),
        "device": {"path": "box:///config/radios.json"},
        "network": {"channel": channel, "channels": [channel]},
        "ota": {"enabled": False},
        "startup_energy_scan": False,
    }


async def _app(tmp_path, **kw):
    return await zncp_radio.ControllerApplication.new(config=_config(tmp_path, **kw), auto_form=True,
                                                      start_radio=True)


async def test_forms_network_when_box_has_none(box, tmp_path):
    app = await _app(tmp_path)
    try:
        assert box.state == zncp.NET_UP and box.channel == 15
        assert app.state.network_info.channel == 15
        assert app.state.network_info.pan_id == box.pan
        assert app.state.node_info.ieee == t.EUI64(box.ieee)
        assert app.state.network_info.network_key.key.serialize() == box.key
        assert zncp.FORM in box.requests
        assert app._device.model == "Zigbee NCP"
    finally:
        await app.shutdown()


@pytest.mark.parametrize("keys_api", [True, False])
async def test_restores_backup_with_keys(box, tmp_path, keys_api):
    box.keys_api = keys_api  # bez zapisu kluczy (stos 2.0.5) sieć ma się odtworzyć bez nich
    key = t.KeyData(bytes(range(16)))
    backup = zigpy.backups.NetworkBackup(
        node_info=zigpy.state.NodeInfo(nwk=t.NWK(0), ieee=t.EUI64(box.ieee), logical_type=0),
        network_info=zigpy.state.NetworkInfo(
            extended_pan_id=t.ExtendedPanId.convert("7b:6b:5a:73:04:ef:dc:91"), pan_id=t.PanId(0xC915),
            nwk_update_id=0, nwk_manager_id=t.NWK(0), channel=12,
            channel_mask=t.Channels.from_channel_list([12]), security_level=5,
            network_key=zigpy.state.Key(key=key, seq=0, tx_counter=31554),
            tc_link_key=zigpy.state.Key(key=zncp_radio.DEFAULT_TC_LINK_KEY, partner_ieee=t.EUI64(box.ieee)),
            key_table=[zigpy.state.Key(key=t.KeyData(b"\x11" * 16), partner_ieee=BULB, tx_counter=22009,
                                       rx_counter=139265)],
            children=[], nwk_addresses={BULB: t.NWK(0xA228)}))
    # Tablica większa niż jedna odpowiedź KEYS_GET (16 wpisów).
    for i in range(1, 60):
        backup.network_info.key_table.append(zigpy.state.Key(
            key=t.KeyData(bytes([i]) * 16), partner_ieee=t.EUI64(i.to_bytes(8, "little")),
            tx_counter=22009 + i, rx_counter=139265 + i))
    app = await zncp_radio.ControllerApplication.new(config=_config(tmp_path), auto_form=False, start_radio=False)
    try:
        await app.connect()
        await app.backups.restore_backup(backup)
        assert box.channel == 12 and box.pan == 0xC915
        assert box.ext == t.ExtendedPanId.convert("7b:6b:5a:73:04:ef:dc:91").serialize()
        assert box.key == bytes(range(16))
        assert box.fc >= 31554 + 10000  # zigpy dodaje zapas do licznika ramek
        if not keys_api:
            assert box.keys == []
            return
        assert len(box.keys) == 60
        await app.load_network_info(load_devices=True)
        restored = app.state.network_info.key_table
        assert len(restored) == 60
        for saved, original in zip(restored, backup.network_info.key_table, strict=True):
            assert saved.partner_ieee == original.partner_ieee
            assert saved.key == original.key
            assert (saved.tx_counter, saved.rx_counter) == (original.tx_counter, original.rx_counter)
    finally:
        await app.shutdown()


@pytest.mark.parametrize("failed", [False, True])
async def test_late_confirm_after_cancellation_counted_once(box, tmp_path, monkeypatch, failed):
    app = await _app(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def delayed(params):
        calls.append(params)
        started.set()
        await release.wait()
        if failed:
            raise zncp.NcpError("brak trasy", zncp.E_DELIVERY, 0xD0)

    try:
        app.add_device(BULB, t.NWK(0xA228))
        monkeypatch.setattr(app.client, "send", delayed)
        request = asyncio.create_task(app.send_packet(t.ZigbeePacket(
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(0xA228)), src_ep=1, dst_ep=1,
            profile_id=0x0104, cluster_id=0, data=t.SerializableBytes(bytes.fromhex("00 01 00 00 00")))))
        await asyncio.wait_for(started.wait(), 1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert str(BULB) not in app.device_transmission
        release.set()
        await asyncio.gather(*app._bg_tasks, return_exceptions=True)
        stats = app.device_transmission[str(BULB)]
        assert len(calls) == stats["sent"] == stats["late"] == 1
        assert stats["failed"] == int(failed)
        assert stats["traffic"]["basic_read"]["failed"] == int(failed)
        assert stats["traffic"]["basic_read"]["sent"] == 1
        if failed:
            assert stats["last_error"] == "APS 0xD0"
    finally:
        release.set()
        await app.shutdown()


async def test_send_packet_mapping_and_errors(box, tmp_path):
    app = await _app(tmp_path)
    try:
        app.add_device(BULB, t.NWK(0xA228))
        await app.send_packet(t.ZigbeePacket(
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(0xA228)), src_ep=1, dst_ep=1,
            profile_id=0x0104, cluster_id=0x0006, data=t.SerializableBytes(b"\x01\x22\x02"),
            tx_options=t.TransmitOptions.ACK, radius=0))
        await app.send_packet(t.ZigbeePacket(
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.Group, address=t.Group(0x0101)), src_ep=1,
            profile_id=0x0104, cluster_id=0x0006, data=t.SerializableBytes(b"\x01\x23\x01")))
        await app.send_packet(t.ZigbeePacket(
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.Broadcast, address=t.BroadcastAddress.RX_ON_WHEN_IDLE),
            src_ep=0, dst_ep=0, profile_id=0, cluster_id=0x0036, data=t.SerializableBytes(b"\x01\x00\x00"),
            tx_options=t.TransmitOptions.ACK))
        await app.send_packet(t.ZigbeePacket(
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.IEEE, address=BULB), src_ep=0, dst_ep=0,
            profile_id=0, cluster_id=0x0034, data=t.SerializableBytes(b"\x02" + BULB.serialize() + b"\x00")))
        uni, group, bcast, ieee = box.sent[-4:]
        assert (uni.dst_mode, uni.dst, uni.dst_ep, uni.tx_options) == (zncp.ADDR_NWK, 0xA228, 1, zncp.TX_ACK)
        assert (group.dst_mode, group.dst, group.dst_ep) == (zncp.ADDR_GROUP, 0x0101, 0)
        assert (bcast.dst, bcast.tx_options) == (0xFFFD, 0)  # rozgłoszenie bez potwierdzenia APS
        assert (ieee.dst_mode, ieee.dst) == (zncp.ADDR_IEEE, BULB.serialize())
        box.send_status, box.send_stack_code = zncp.E_DELIVERY, 0xA7
        with pytest.raises(zigpy.exceptions.DeliveryError) as err:
            await app.send_packet(t.ZigbeePacket(
                dst=t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(0xA228)), src_ep=1, dst_ep=1,
                profile_id=0x0104, cluster_id=6, data=t.SerializableBytes(b"\x01\x24\x02")))
        assert err.value.status == 0xA7
        # Dwa sukcesy i błąd do jednej żarówki. Bez grupy i rozgłoszenia.
        assert list(app.device_transmission) == [str(BULB)]
        stats = app.device_transmission[str(BULB)]
        assert (stats["sent"], stats["failed"], stats["last_error"]) == (3, 1, "APS 0xA7")
        assert stats["last_error_at"] > 0
    finally:
        await app.shutdown()


async def test_traffic_categories_and_retry(box, tmp_path):
    app = await _app(tmp_path)
    try:
        app.add_device(BULB, t.NWK(0xA228))
        for cluster, data, kind in [
            (0, bytes.fromhex("00 01 00 00 00"), "basic_read"),
            (6, bytes.fromhex("00 02 00 00 00"), "read"),
            (6, bytes.fromhex("10 03 0b 0a 00"), "default_response"),
            (8, bytes.fromhex("01 04 00 02 00 00"), "level"),
            (0x300, bytes.fromhex("05 34 12 05 0a"), "color"),
            (4, b"", "other"),
        ]:
            box.send_status, box.send_stack_code = zncp.E_DELIVERY, 0xA7
            with pytest.raises(zigpy.exceptions.DeliveryError):
                await app.send_packet(t.ZigbeePacket(
                    dst=t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(0xA228)), src_ep=1, dst_ep=1,
                    profile_id=0x0104, cluster_id=cluster, data=t.SerializableBytes(data),
                    tx_options=t.TransmitOptions.ACK | t.TransmitOptions.FORCE_ROUTE_DISCOVERY))
            stats = app.device_transmission[str(BULB)]
            assert stats["traffic"][kind] == {"sent": 1, "failed": 1, "retry": 1, "APS 0xA7": 1}
        assert stats["sent"] == stats["failed"] == 6
    finally:
        await app.shutdown()


async def test_received_frames_reach_zigpy(box, tmp_path, monkeypatch):
    app = await _app(tmp_path)
    got = []
    monkeypatch.setattr(zigpy.application.ControllerApplication, "packet_received",
                        lambda self, packet: got.append(packet))
    try:
        box.aps(0xA228, 0x0006, b"\x18\x01\x0a\x00\x00\x10\x01")
        box.aps(0xA228, 0x0006, b"\x01\x02\x02", group=0x0101)
        # Zapytanie ZDO do koordynatora - odpowiada pudełko, zigpy go nie dostaje.
        box.aps(0xA228, 0x0005, b"\x11\x00\x00", profile=0, src_ep=0, dst_ep=0)
        # Własne rozgłoszenie ZDO koordynatora (Mgmt_Permit_Joining_req) odbite przez stos - pominięte.
        box.aps(0x0000, 0x0036, b"\x05\xfe\x01" + bytes(9), profile=0, src_ep=0, dst_ep=0, dst_nwk=0xFFFC)
        # Przycisk pilota sprzed minuty (dosłany po przerwie) - pominięty.
        box.aps(0xA228, 0x0006, b"\x01\x03\x02", box_ms=box.uptime_ms - 60_000)
        await asyncio.sleep(0.05)
        assert [p.cluster_id for p in got] == [0x0006, 0x0006]
        assert got[0].src.address == 0xA228 and got[0].dst_ep == 1
        assert got[1].dst.addr_mode == t.AddrMode.Group and got[1].dst_ep is None
    finally:
        await app.shutdown()


@pytest.fixture
async def pending_remote(tmp_path, monkeypatch):
    """Rzeczywiste planowanie odczytów w zigpy, bez łączenia z radiem."""
    app = zncp_radio.ControllerApplication(_config(tmp_path))
    app.state.node_info.nwk = t.NWK(0)
    remote = app.add_device(t.EUI64.convert("00:11:22:33:44:55:66:77"), t.NWK(0x1234))
    service = zb.ZigbeeService(zm.ZigbeeSettings(), None, tmp_path)
    service.gateway = SimpleNamespace(application_controller=app, devices={})
    service.state = "running"
    service._listen_radio(app)
    service._join_entry(str(remote.ieee), "joining")
    attempts = []

    async def descriptor():
        gate = asyncio.Event()
        attempts.append(gate)
        await gate.wait()
        raise TimeoutError

    monkeypatch.setattr(remote, "get_node_descriptor", descriptor)

    def press():
        app.packet_received(t.ZigbeePacket(
            src=t.AddrModeAddress(t.AddrMode.NWK, remote.nwk), dst=t.AddrModeAddress(t.AddrMode.NWK, t.NWK(0)),
            src_ep=1, dst_ep=1, profile_id=0x0104, cluster_id=6, data=t.SerializableBytes(b"\x11\x01\x01"),
        ))

    try:
        yield service, app, remote, press, attempts
    finally:
        service._lost.set()
        if service._flush_handle:
            service._flush_handle.cancel()
        for unsub in service._unsubs:
            unsub()
        if remote.initializing:
            remote.cancel_initialization()
            await asyncio.gather(remote._initialize_task, return_exceptions=True)


async def test_wake_after_failure_uses_native_retry_once_even_after_history_expires(pending_remote):
    service, app, remote, press, attempts = pending_remote
    first = remote.schedule_initialize()
    await asyncio.sleep(0)
    attempts[0].set()
    await first
    assert service.status()["joining"][0]["status"] == "no_descriptor"
    service.joining[str(remote.ieee)]["_t"] -= zb.JOIN_HISTORY_SEC + 1
    assert not service.status()["joining"]
    press()
    retry = remote._initialize_task
    for _ in range(4):
        press()
    await asyncio.sleep(0)
    assert len(attempts) == 2 and service.status()["joining"][0]["status"] == "retrying"
    app.handle_join(nwk=remote.nwk, ieee=remote.ieee, parent_nwk=None)
    app.handle_join(remote.nwk, remote.ieee, None, handle_rejoin=False)
    await asyncio.sleep(0)
    assert remote._initialize_task is retry and not retry.done() and len(attempts) == 2
    attempts[1].set()
    await retry
    await asyncio.sleep(0)
    assert len(attempts) == 2 and not remote.initializing
    assert not service.permit_open


async def test_rejoin_same_address_resumes_after_failure_and_new_address_restarts(pending_remote):
    service, app, remote, _, attempts = pending_remote
    first = remote.schedule_initialize()
    await asyncio.sleep(0)
    attempts[0].set()
    await first
    app.handle_join(remote.nwk, remote.ieee, None)
    await asyncio.sleep(0)
    retry = remote._initialize_task
    assert len(attempts) == 2 and service.status()["joining"][0]["status"] == "retrying"
    app.handle_join(t.NWK(0x4567), remote.ieee, None)
    await asyncio.sleep(0)
    assert retry.cancelled() and len(attempts) == 3 and remote.nwk == 0x4567


@pytest.mark.parametrize("signal", ["press", "announce", "lookup", "old", "response", "no_signal"])
async def test_wake_during_descriptor_read_retries_only_on_recent_activity(pending_remote, signal):
    service, app, remote, press, attempts = pending_remote
    first = remote.schedule_initialize()
    await asyncio.sleep(0)
    if signal in ("press", "old"):
        press()
        press()
        if signal == "old":
            service.joining[str(remote.ieee)]["_wake_at"] -= zb.REMOTE_WAKE_SEC + 1
    elif signal == "response":
        app.listener_event("handle_message", remote, 260, 6, 1, 1, b"\x18\x01\x0b")
    elif signal in ("announce", "lookup"):
        app.handle_join(remote.nwk, remote.ieee, None, handle_rejoin=signal == "announce")
    assert remote._initialize_task is first
    attempts[0].set()
    await first
    await asyncio.sleep(0)
    if signal in ("press", "announce"):
        assert len(attempts) == 2 and service.status()["joining"][0]["status"] == "retrying"
        attempts[1].set()
        await remote._initialize_task
        await asyncio.sleep(0)
        assert len(attempts) == 2
    else:
        assert len(attempts) == 1
    assert service.status()["joining"][0]["status"] == "no_descriptor"
    assert not remote.initializing


@pytest.mark.parametrize("change", ["none", "ready", "interview", "left", "removed", "lost", "blocked", "replaced"])
async def test_deferred_remote_retry_respects_lifecycle(pending_remote, change):
    service, app, remote, _, attempts = pending_remote
    # Sterownik przekazał komendę, ale sam nie rozpoczął wywiadu.
    for _ in range(3):
        app.listener_event("handle_message", remote, 260, 8, 1, 1, b"\x11\x01\x03")
    if change == "lost":
        service._lost.set()
    elif change == "blocked":
        app._blocked_devices = frozenset({remote.ieee})
    elif change == "replaced":
        app.devices.pop(remote.ieee)
    elif change == "left":
        service._on_gateway_event(SimpleNamespace(event="device_left", ieee=remote.ieee))
    elif change != "none":
        service._join_entry(str(remote.ieee), change)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(attempts) == int(change == "none")
    assert not service.permit_open


async def test_old_join_notifications_do_not_wake_pending_device(pending_remote, monkeypatch):
    service, app, remote, _, attempts = pending_remote
    first = remote.schedule_initialize()
    await asyncio.sleep(0)
    attempts[0].set()
    await first
    monkeypatch.setattr(zncp_radio, "ANNCE_GRACE_SEC", 0)
    data = {"ieee": remote.ieee.serialize(), "nwk": remote.nwk, "parent": 0, "status": 1, "tc_action": 0,
            "capability": 0x80}
    for kind in (zncp.EV_JOIN, zncp.EV_ANNCE):
        app._on_event(zncp.Event(1, kind, 0, data, replayed=True))
    assert service.status()["joining"][0]["power"] == "Battery"   # flagi z ogłoszenia trafiają do wskazówek
    annce = b"\x01" + remote.nwk.serialize() + remote.ieee.serialize() + b"\x80"
    aps = zncp.ApsEvent(remote.nwk, None, None, 0xFFFD, 0, 0, 0, 0x0013, 100, -66, 0, annce)
    app._on_event(zncp.Event(2, zncp.EV_APS, 0, aps, replayed=True))
    for _ in range(4):
        await asyncio.sleep(0)
    assert len(attempts) == 1 and not remote.initializing
    app._on_event(zncp.Event(3, zncp.EV_JOIN, 0, dict(data, nwk=0x4567), replayed=True))
    await asyncio.sleep(0)
    assert remote.nwk == 0x4567 and len(attempts) == 2


async def test_join_and_leave_events(box, tmp_path, monkeypatch, caplog):
    caplog.set_level("INFO", logger=zncp_radio.__name__)
    app = await _app(tmp_path)
    joins, leaves = [], []
    monkeypatch.setattr(app, "handle_join", lambda nwk, ieee, parent_nwk: joins.append((nwk, ieee)))
    monkeypatch.setattr(app, "handle_leave", lambda nwk, ieee: leaves.append((nwk, ieee)))
    monkeypatch.setattr(zncp_radio, "DEVICE_JOIN_MAX_DELAY", 0.01)
    monkeypatch.setattr(zncp_radio, "ANNCE_GRACE_SEC", 0.01)
    try:
        import struct
        box.event(zncp.EV_JOIN, BULB.serialize() + struct.pack("<HHBB", 0x1234, 0, 1, 0))
        await asyncio.sleep(0.1)
        assert joins == [(0x1234, BULB)]
        assert "0x1234, rodzic 0x0000, stan 1, decyzja centrum zaufania 0" in caplog.text
        for status in (0, 1, 2):
            box.event(zncp.EV_AUTH, BULB.serialize() + struct.pack("<HBB", 0x1234, 3, status))
        await asyncio.sleep(0.05)
        for result in ("udana", "przekroczony czas", "nieudana"):
            assert f"0x1234, autoryzacja: {result} (rodzaj 3" in caplog.text
        assert str(BULB) not in "\n".join(r.message for r in caplog.records if r.name == zncp_radio.__name__)
        # powtórne skojarzenie pominięte przez centrum zaufania (decyzja 2) - nie jest nowym dołączeniem
        box.event(zncp.EV_JOIN, BULB.serialize() + struct.pack("<HHBB", 0x1234, 0, 1, 2))
        await asyncio.sleep(0.1)
        assert joins == [(0x1234, BULB)]
        box.event(zncp.EV_ANNCE, BULB.serialize() + struct.pack("<HB", 0x1234, 0x8E))
        await asyncio.sleep(0.1)
        assert len(joins) == 2
        assert "0x1234, ogłoszenie urządzenia" in caplog.text
        box.event(zncp.EV_LEAVE, BULB.serialize() + struct.pack("<HB", 0x1234, 0))
        await asyncio.sleep(0.05)
        assert leaves == [(0x1234, BULB)]
    finally:
        await app.shutdown()


async def test_coordinator_group_membership_goes_to_box_table(box, tmp_path):
    """zha dodaje koordynator do grupy pilota (Lightlink, 0x0000) przez add_to_group - ma to trafić do tablicy
    grup pudełka, a po restarcie łącznika (świeże pudełko) wrócić z bazy zigpy."""
    app = await _app(tmp_path)
    try:
        await app._device.add_to_group(0x0385, name="Piloty")
        assert (0x0385, 1) in box.groups
        assert 0x0385 in app.groups and app._device.endpoints[1].unique_id in app.groups[0x0385]
        await app._device.endpoints[1].remove_from_group(0x0385)
        assert (0x0385, 1) not in box.groups
        # Grupy 0 stos nie przyjmuje: odmowa bez udawania członkostwa (zha: grupa Lightlink pilota).
        assert await app._device.endpoints[1].add_to_group(0x0000, name="Lightlink Group") != 0
        assert (0x0000, 1) not in box.groups and 0x0000 not in app.groups
        await app._device.add_to_group(0x1234)
    finally:
        await app.shutdown()
    box.groups.clear()  # np. pudełko po wgraniu firmware
    app = await _app(tmp_path)
    try:
        assert (0x1234, 1) in box.groups
    finally:
        await app.shutdown()


async def test_watchdog_permit_groups_and_remove(box, tmp_path):
    app = await _app(tmp_path)
    try:
        await app._watchdog_feed()
        box.stack_alive = 0
        with pytest.raises(zncp.NcpError):
            await app._watchdog_feed()
        box.stack_alive = 1
        await app.permit_ncp(300)
        assert box.permit_s == 254
        await app._subscribe_to_multicast_group(t.Group(0x0101), 1)
        assert (0x0101, 1) in box.groups
        await app._unsubscribe_from_multicast_group(t.Group(0x0101), 1)
        assert not box.groups
        dev = app.add_device(BULB, t.NWK(0xA228))
        await app.force_remove(dev)
        assert box.leaves == [(BULB.serialize(), 0xA228)]
    finally:
        await app.shutdown()


async def test_link_drop_is_not_radio_loss(box, tmp_path, monkeypatch):
    app = await _app(tmp_path)
    lost = []
    monkeypatch.setattr(app, "connection_lost", lambda exc: lost.append(exc))
    try:
        assert await app.radio_link_ok()
        box.stack_alive = 0
        assert not await app.radio_link_ok()
        box.stack_alive = 1
        box.drop()
        await asyncio.sleep(0.2)
        await app._watchdog_feed()  # łącze wróciło samo
        assert lost == [] and app.client.reconnects >= 1
    finally:
        await app.shutdown()


async def test_silent_link_reconnects_before_radio_loss(box, tmp_path, monkeypatch):
    """PING bez odpowiedzi (np. zawieszona sesja TLS): nowe połączenie i drugie pytanie, bez utraty radia."""
    app = await _app(tmp_path)
    client = app.client
    real_ping = client.ping
    calls = []

    async def ping():
        calls.append(1)
        if len(calls) == 1:
            raise zncp.NcpError("pudełko nie odpowiedziało w 10 s", zncp.E_TIMEOUT)
        return await real_ping()

    monkeypatch.setattr(client, "ping", ping)
    try:
        before = client.reconnects
        await app._watchdog_feed()
        assert len(calls) == 2 and client.reconnects == before + 1 and app.link_retries == 1
        # Błąd zgłoszony przez samo pudełko (status) nie wywołuje ponownego połączenia.
        calls.clear()

        async def busy():
            raise zncp.NcpError("zajęte", zncp.E_BUSY)

        monkeypatch.setattr(client, "ping", busy)
        with pytest.raises(zncp.NcpError):
            await app._watchdog_feed()
        assert app.link_retries == 1
    finally:
        await app.shutdown()


def test_settings_and_gateway_class():
    s = zm.settings_from_env({"M2S_ZIGBEE_RADIO": "m2s-ncp"})
    assert s.radio == "m2s-ncp" and s.path == "box:///config/radios.json"
    assert zb._controller_class("m2s-ncp") is zncp_radio.ControllerApplication
    gw = zncp_radio.gateway_class()
    assert gw.radio_type.fget(None).controller is zncp_radio.ControllerApplication
    assert zncp_radio.RadioTypeInfo().pretty_name == zncp_radio.DISPLAY_NAME


async def test_discovery_requests_current_nwk_and_waits_for_response(box, tmp_path, monkeypatch):
    app = await _app(tmp_path)
    try:
        await zb._request_nwk(app, str(BULB))
        frame = box.sent[-1]
        assert (frame.dst, frame.profile, frame.cluster, frame.src_ep, frame.dst_ep) == (0xFFFD, 0, 0, 0, 0)
        assert frame.asdu[1:] == BULB.serialize() + bytes([0, 0])
        assert BULB not in app.devices
        joins = []
        monkeypatch.setattr(app, "handle_join", lambda **kwargs: joins.append(kwargs))
        response = frame.asdu[:1] + bytes([0]) + BULB.serialize() + t.NWK(0x1234).serialize()
        box.aps(0x1234, 0x8000, response, profile=0, src_ep=0, dst_ep=0)
        async with asyncio.timeout(1):
            while not joins:
                await asyncio.sleep(0.01)
        assert joins[0]["ieee"] == BULB and joins[0]["nwk"] == 0x1234
    finally:
        await app.shutdown()


async def test_radar_distance(box, tmp_path, monkeypatch):
    monkeypatch.setenv("M2S_ZIGBEE_DATA", str(tmp_path))
    (tmp_path / "limit-tuya-dp109").touch()
    app = await _app(tmp_path)
    try:
        dev = app.add_device(BULB, t.NWK(0xA228))
        dev.manufacturer, dev.model = "_TZE204_sxm7l9xa", "TS0601"
        received = []
        monkeypatch.setattr(app, "packet_received", received.append)

        async def report(seq, dp=109, value=0, status=0):
            raw = bytes([9, seq, 2, 0, seq, dp, 2, 0, 4, 0, 0, 0, value])
            aps = zncp.ApsEvent(0xA228, None, None, 0, 1, 1, 260, 0xEF00, 99, -50, 1, raw)
            app._on_aps(zncp.Event(seq, 0, 0, aps))
            assert received[-1].data.serialize() == raw
            await app.send_packet(t.ZigbeePacket(
                dst=received[-1].src, src_ep=1, dst_ep=1, profile_id=260, cluster_id=0xEF00,
                data=t.SerializableBytes(bytes([16, seq, 11, 2, status]))))

        await report(0)
        app._radars[str(BULB)].ready_at = 0
        start = len(box.sent)
        await report(1)
        await report(2)
        assert len(box.sent) == start + 1
        await report(3, status=1)
        await report(4, value=1)
        await report(5, dp=105)
        await report(6, dp=105)
        await report(7)
        await report(8)
        await report(8)  # ponowienie wyłącza ograniczenie
        await report(9)
        stats = app.device_transmission[str(BULB)]
        assert stats["sent"] == 9
        assert len(box.sent) == start + 8
        assert stats["radar"]["retry"] and stats["radar"]["presence"] == 2
        assert stats["radar"]["skipped"] == 2
        assert len(received) == 11
    finally:
        await app.shutdown()


def test_radar_strict_matching():
    raw = bytes.fromhex("09 44 02 00 04 6d 02 0004 00000000")
    reply = bytes.fromhex("10 44 0b 02 00")
    for enabled, frame, now, response in [
        (False, raw, 1, reply), (True, raw, 10, reply), (True, raw, 3, reply),
        (True, raw + raw[5:], 1, reply), (True, raw, 1, b"\x10\x45\x0b\x02\x00"),
        (True, raw[:6], 1, reply), (True, raw, 1, reply + b"\x00"),
    ]:
        radar = zncp_radio._Radar(enabled)
        radar.ready_at = 0
        radar.confirmed = (raw[-4:], 0)
        radar.receive(frame, 1 if now < 10 else 10)
        assert not radar.reply(response, now)

@pytest.mark.parametrize("confirm", ["report", "read", "reply"])
async def test_panel_off_zncp_only_unicast_onoff(box, tmp_path, monkeypatch, confirm):
    """Rzeczywisty zigpy i atrapa ZNCP. ZDO może pytać całą sieć, Off ma dokładnie jednego adresata."""
    from m2s_bridge import zigbee_switch

    app = await _app(tmp_path)
    try:
        dev = app.add_device(BULB, t.NWK(0xA228))
        dev.node_desc, _ = zigpy.zdo.types.NodeDescriptor.deserialize(bytes.fromhex(
            "01 40 8e 02 10 52 52 00 00 2c 52 00 00"))
        endpoint = dev.add_endpoint(11)
        endpoint.status = zigpy.endpoint.Status.ZDO_INIT
        endpoint.profile_id = 0x0104
        endpoint.device_type = 0x0101
        cluster = endpoint.add_input_cluster(6)
        cluster.update_attribute(0, 1)
        box.sent.clear()
        async def lookup():
            box.send_status = zncp.OK
            await zb._request_nwk(app, str(BULB))

        if confirm == "reply":
            box.send_status, box.send_stack_code = zncp.E_DELIVERY, 0xD0
        monkeypatch.setattr(zigbee_switch, "SEND_SEC", 0.4)
        monkeypatch.setattr(zigbee_switch, "READ_SEC", 0.6)
        monkeypatch.setattr(zigbee_switch, "RETRY_DELAY_SEC", 0.02)

        async def replies():
            while not box.sent:
                await asyncio.sleep(0.002)
            if confirm == "reply":
                while len(box.sent) < 3:
                    await asyncio.sleep(0.002)
                box.aps(0xA228, 6, bytes([0x18, box.sent[-1].asdu[1], 0x0B, 0, 0]), src_ep=11)
            elif confirm == "report":
                box.aps(0xA228, 6, bytes.fromhex("18 73 0a 00 00 10 00"), src_ep=11)
            else:
                while len(box.sent) < 2:
                    await asyncio.sleep(0.002)
                box.aps(0xA228, 6, bytes([0x18, box.sent[-1].asdu[1], 1, 0, 0, 0, 0x10, 0]), src_ep=11)

        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(replies())
                result = await zigbee_switch.execute(
                    cluster, False, lambda: True, "test", lookup)
        if confirm == "reply":
            assert result.status == 0
            assert [(s.profile, s.cluster) for s in box.sent] == [(260, 6), (0, 0), (260, 6)]
            assert BULB.serialize() in box.sent[1].asdu
        else:
            assert cluster.get(0) == 0
            assert len(box.sent) == (1 if confirm == "report" else 2)
        for packet in box.sent:
            if packet.profile == 260:
                assert (packet.dst_mode, packet.dst, packet.dst_ep) == (zncp.ADDR_NWK, 0xA228, 11)
                if packet.asdu[0] & 1:
                    assert packet.tx_options & zncp.TX_ACK
                    assert packet.asdu[2:] == b"\x00"
    finally:
        await app.shutdown()

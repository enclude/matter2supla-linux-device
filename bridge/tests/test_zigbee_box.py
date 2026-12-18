# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełko radiowe Zigbee (rodzaj `zigbee-rcp`): przejęcie, wybór jako radio Zigbee, OTA właściwego
rodzaju i `m2s-bridge radio-link` (strumień Spinel przez TLS z przypiętym certyfikatem i tokenem) -
z atrapą pudełka (radio_fakes.py: FakeBox, FakeSpinel)."""

import asyncio
import json
import logging

import pytest

from m2s_bridge import box_link, radios
from conftest import PANEL_AUTH

from radio_fakes import BOX_ID, OTHER_ID, FakeBox, FakeSpinel, ota_image


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(radios, "BUSY_DELAY_SEC", 0.01)
    monkeypatch.setattr(radios, "OTA_POLL_SEC", 0.01)


@pytest.fixture
async def zbox():
    fake = FakeBox(kind="zigbee-rcp", chip="esp32c5")
    await fake.start()
    spinel = FakeSpinel(fake)
    await spinel.start()
    yield fake
    await spinel.stop()
    await fake.stop()


def service(tmp_path):
    return radios.RadioService(radios.RadioStore(tmp_path / "radios.json"), discovery_factory=None,
                               otbr_url="", infra_if="eth0")


async def adopted(tmp_path, box):
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await svc.adopt(BOX_ID)
    return svc


async def test_zigbee_box_adopt_view_and_select(tmp_path, zbox):
    svc = await adopted(tmp_path, zbox)
    stored = svc.store.radios[BOX_ID]
    assert stored.kind == "zigbee-rcp" and stored.spinel_port == zbox.spinel.port
    await svc.poll_once()
    item = svc.view()["boxes"][0]
    assert item["supported"] and item["kind"] == "zigbee-rcp" and not item["zigbee_radio"]
    assert item["rcp"]["port"] == zbox.spinel.port and item["rcp"]["connected"] is False
    assert item["wifi_channel"] == 6
    # Pudełko Zigbee nie jest routerem granicznym Thread.
    with pytest.raises(radios.RadioError, match="routerem granicznym"):
        await svc.prepare_thread(BOX_ID, "new")
    assert "radiem Zigbee bramki" in svc.set_zigbee_radio(BOX_ID)
    saved = json.loads((tmp_path / "radios.json").read_text())
    assert saved["zigbee_radio"] == BOX_ID and saved["radios"][0]["spinel_port"] == zbox.spinel.port
    assert svc.view()["zigbee_radio"] == BOX_ID and svc.view()["boxes"][0]["zigbee_radio"]
    assert service(tmp_path).store.zigbee_radio == BOX_ID  # po restarcie łącznika
    svc.set_zigbee_radio(None)
    assert svc.store.zigbee_radio is None
    svc.set_zigbee_radio(BOX_ID)
    text = await svc.release(BOX_ID)
    assert "radio Zigbee bramki" in text and "sieć Thread" not in text.lower().replace("sieć zigbee", "")
    assert svc.store.zigbee_radio is None


async def test_thread_box_cannot_be_zigbee_radio(tmp_path):
    box = FakeBox()
    await box.start()
    try:
        svc = await adopted(tmp_path, box)
        with pytest.raises(radios.RadioError, match="nie jest radiem Zigbee"):
            svc.set_zigbee_radio(BOX_ID)
        with pytest.raises(radios.RadioError, match="rodzaju „zigbee-rcp”"):
            await svc.ota(BOX_ID, ota_image(project="m2s_zigbee_rcp"))
    finally:
        await box.stop()


async def test_zigbee_box_ota_checks_kind(tmp_path, zbox):
    svc = await adopted(tmp_path, zbox)
    with pytest.raises(radios.RadioError, match="rodzaju „thread-br”"):
        await svc.ota(BOX_ID, ota_image(chip_id=0x17))
    with pytest.raises(radios.RadioError, match="esp32c6"):
        await svc.ota(BOX_ID, ota_image(project="m2s_zigbee_rcp"))
    assert zbox.ota_received is None
    assert "Wgrano firmware" in await svc.ota(BOX_ID, ota_image(chip_id=0x17, project="m2s_zigbee_rcp"))
    assert zbox.ota_received is not None


def test_parse_zigbee_record():
    rec = FakeBox(kind="zigbee-rcp").record(port=443, sp="7000", link="1")
    advert = radios.parse_box_record(rec)
    assert advert.kind == "zigbee-rcp" and advert.spinel_port == 7000 and advert.link is True
    assert advert.role == "unknown"
    rec = FakeBox(kind="zigbee-rcp").record(port=443, sp="99999", link="x")
    advert = radios.parse_box_record(rec)
    assert advert.spinel_port is None and advert.link is None


# --- radio-link ---

async def _link(tmp_path, **kwargs):
    link = box_link.BoxLink(tmp_path / "radios.json", **kwargs)
    server = await asyncio.start_server(link.handle, "127.0.0.1", 0)
    return link, server, server.sockets[0].getsockname()[1]


async def test_radio_link_end_to_end(tmp_path, zbox, caplog):
    caplog.set_level(logging.DEBUG)
    svc = await adopted(tmp_path, zbox)
    svc.set_zigbee_radio(BOX_ID)
    token = svc.store.radios[BOX_ID].token
    link, server, port = await _link(tmp_path)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        frame = bytes.fromhex("7e800102eaf07e")
        writer.write(frame)
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(len(frame)), 5) == frame
        assert zbox.spinel.hellos == [f"M2S-SPINEL 1 {token}\n".encode()]
        assert zbox.spinel.received == frame and link.sessions == 1
        # Drugi klient zastępuje pierwszego (jak pudełko: jeden naraz).
        reader2, writer2 = await asyncio.open_connection("127.0.0.1", port)
        writer2.write(b"\x7e\x81\x02\x7e")
        await writer2.drain()
        assert await asyncio.wait_for(reader2.readexactly(4), 5) == b"\x7e\x81\x02\x7e"
        assert await asyncio.wait_for(reader.read(), 5) == b""  # pierwszy rozłączony
        writer2.close()
        writer.close()
    finally:
        server.close()
        await server.wait_closed()
    assert token not in caplog.text


async def test_radio_link_box_drop_closes_client(tmp_path, zbox):
    svc = await adopted(tmp_path, zbox)
    svc.set_zigbee_radio(BOX_ID)
    link, server, port = await _link(tmp_path)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"x")
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(1), 5) == b"x"
        zbox.spinel.writer.close()  # pudełko zrywa (restart, utrata Wi-Fi)
        assert await asyncio.wait_for(reader.read(), 5) == b""
        writer.close()
    finally:
        server.close()
        await server.wait_closed()


async def test_radio_link_wrong_certificate_sends_nothing(tmp_path, zbox):
    svc = await adopted(tmp_path, zbox)
    svc.set_zigbee_radio(BOX_ID)
    svc.store.radios[BOX_ID].cert_sha256 = "ab" * 32  # inny przypięty odcisk
    svc.store.save()
    link, server, port = await _link(tmp_path, backoff=(0.01, 0.05))
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"\x7e")
        assert await asyncio.wait_for(reader.read(), 5) == b""
        writer.close()
    finally:
        server.close()
        await server.wait_closed()
    await asyncio.sleep(0.05)
    assert zbox.spinel.hellos == [] and zbox.spinel.received == b"" and link.failures == 1


async def test_radio_link_rejected_token_backs_off(tmp_path, zbox, caplog):
    svc = await adopted(tmp_path, zbox)
    svc.set_zigbee_radio(BOX_ID)
    zbox.unclaim()  # pudełko zresetowane
    link, server, port = await _link(tmp_path, backoff=(0.01, 0.05))
    try:
        for _ in range(3):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            assert await asyncio.wait_for(reader.read(), 5) == b""
            writer.close()
    finally:
        server.close()
        await server.wait_closed()
    assert zbox.spinel.rejected == 3 and link.failures == 3 and link._delay() == 0.04
    assert "przejmij je ponownie" in caplog.text


async def test_radio_link_ends_session_when_selection_changes(tmp_path, zbox):
    svc = await adopted(tmp_path, zbox)
    svc.set_zigbee_radio(BOX_ID)
    link, server, port = await _link(tmp_path, watch_sec=0.02)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"x")
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(1), 5) == b"x"
        svc.set_zigbee_radio(None)
        assert await asyncio.wait_for(reader.read(), 5) == b""
        writer.close()
    finally:
        server.close()
        await server.wait_closed()


def test_load_target_errors(tmp_path):
    path = tmp_path / "radios.json"
    with pytest.raises(box_link.LinkError, match="przejmij pudełko"):
        box_link.load_target(path)
    path.write_text("{")
    with pytest.raises(box_link.LinkError, match="JSONDecodeError"):
        box_link.load_target(path)
    entry = {"id": OTHER_ID, "token": "a" * 64, "cert_sha256": "b" * 64, "address": "192.0.2.10",
             "spinel_port": 0, "kind": "zigbee-rcp", "confirmed": True, "name": "Radio"}
    path.write_text(json.dumps({"radios": [entry]}))
    with pytest.raises(box_link.LinkError, match="Użyj jako radio Zigbee"):
        box_link.load_target(path)
    path.write_text(json.dumps({"zigbee_radio": OTHER_ID, "radios": [entry]}))
    target = box_link.load_target(path)
    assert target.port == box_link.DEFAULT_SPINEL_PORT and target.address == "192.0.2.10"
    assert "a" * 64 not in repr(target)
    for change, phrase in (({"kind": "thread-br"}, "zigbee-rcp"), ({"cert_sha256": ""}, "przypiętego"),
                           ({"confirmed": False}, "w pełni"), ({"address": ""}, "adresu")):
        path.write_text(json.dumps({"zigbee_radio": OTHER_ID, "radios": [{**entry, **change}]}))
        with pytest.raises(box_link.LinkError, match=phrase):
            box_link.load_target(path)


def test_radio_link_refuses_public_listen():
    assert box_link.main("/nonexistent", "0.0.0.0:6638") == 1


async def test_web_zigbee_route(tmp_path, zbox):
    from test_radios import make_web

    manager, client = await make_web(tmp_path)
    try:
        manager.radios.on_record(radios.SERVICE_TYPE, zbox.record()["name"], zbox.record())
        await manager.radios.poll_once()
        shown = (await (await client.get("/api/radios")).json())["boxes"][0]["cert_sha256"]
        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": shown})
        assert r.status == 200, await r.text()
        r = await client.post(f"/api/radios/{BOX_ID}/zigbee", json={"use": "tak"})
        assert r.status == 400
        r = await client.post(f"/api/radios/{BOX_ID}/zigbee", json={"use": False})
        assert r.status == 400
        r = await client.post(f"/api/radios/{BOX_ID}/zigbee", json={"use": True})
        assert r.status == 200 and manager.radios.store.zigbee_radio == BOX_ID
        view = await (await client.get("/api/radios")).json()
        assert view["zigbee_radio"] == BOX_ID and view["boxes"][0]["rcp"] is not None
        r = await client.post(f"/api/radios/{BOX_ID}/zigbee", json={"use": False})
        assert r.status == 200 and manager.radios.store.zigbee_radio is None
    finally:
        await client.close()
    assert PANEL_AUTH


# --- pudełko z koordynatorem (zigbee-ncp) ---

@pytest.fixture
async def ncpbox():
    """Pudełko `zigbee-ncp` z łączem M2S-ZNCP przez TLS; po tokenie sesję prowadzi atrapa z zncp_fakes.py."""
    import zncp_fakes

    fake = FakeBox(kind="zigbee-ncp", chip="esp32c5")
    fake.ncp = zncp_fakes.FakeBox()
    await fake.start()

    async def session(reader, writer):
        link = zncp_fakes.FakeLink(fake.ncp)
        if fake.ncp.link is not None:
            fake.ncp.link.close()
        fake.ncp.link = link
        fake.ncp.links += 1

        async def to_client():
            while data := await link.read():
                writer.write(data)
                await writer.drain()

        out = asyncio.ensure_future(to_client())
        try:
            while data := await reader.read(4096):
                link.write(data)
        finally:
            link.close()
            out.cancel()

    server = FakeSpinel(fake, prefix=b"M2S-ZNCP", session=session)
    await server.start()
    yield fake
    await server.stop()
    await fake.stop()


def test_parse_ncp_record():
    rec = FakeBox(kind="zigbee-ncp").record(port=443, zp="7001", link="1", net="1")
    advert = radios.parse_box_record(rec)
    assert advert.kind == "zigbee-ncp" and advert.zncp_port == 7001 and advert.link is True
    assert advert.zigbee_net is True and advert.network_name is None   # `net` to stan sieci, nie nazwa
    advert = radios.parse_box_record(FakeBox(kind="zigbee-ncp").record(port=443, zp="0", net="x"))
    assert advert.zncp_port is None and advert.zigbee_net is None


async def test_ncp_box_adopt_view_select_and_release(tmp_path, ncpbox):
    svc = await adopted(tmp_path, ncpbox)
    ncpbox.zigbee_net = True   # bramka wgrała sieć po przejęciu
    stored = svc.store.radios[BOX_ID]
    assert stored.kind == "zigbee-ncp" and stored.zncp_port == ncpbox.spinel.port
    await svc.poll_once()
    item = svc.view()["boxes"][0]
    assert item["supported"] and item["rcp"] is None and item["network_name"] is None
    assert item["zncp"]["port"] == ncpbox.spinel.port and item["zncp"]["network"] == "up"
    assert item["zncp"]["channel"] == 12 and item["zncp"]["connected"] is False
    with pytest.raises(radios.RadioError, match="routerem granicznym"):
        await svc.prepare_thread(BOX_ID, "new")
    text = svc.set_zigbee_radio(BOX_ID)
    assert "docker-compose.zigbee-ncp.yml" in text and "--zigbee=ncp" in text
    saved = json.loads((tmp_path / "radios.json").read_text())
    assert saved["zigbee_radio"] == BOX_ID and saved["radios"][0]["zncp_port"] == ncpbox.spinel.port
    assert service(tmp_path).store.radios[BOX_ID].zncp_port == ncpbox.spinel.port   # po restarcie łącznika
    text = await svc.release(BOX_ID)
    assert "kasuje sieć Zigbee" in text and "sieć działa dalej" in text


async def test_ncp_box_ota_checks_kind(tmp_path, ncpbox):
    svc = await adopted(tmp_path, ncpbox)
    with pytest.raises(radios.RadioError, match="rodzaju „zigbee-rcp”"):
        await svc.ota(BOX_ID, ota_image(chip_id=0x17, project="m2s_zigbee_rcp"))
    assert "Wgrano firmware" in await svc.ota(BOX_ID, ota_image(chip_id=0x17, project="m2s_zigbee_ncp"))


async def test_ncp_box_with_network_cannot_be_claimed_over_network(tmp_path, ncpbox):
    ncpbox.zigbee_net = True   # sieć Zigbee na pudełku bez właściciela (np. wgrana z konsoli)
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, ncpbox.record()["name"], ncpbox.record())
    with pytest.raises(radios.RadioError, match="ma sieć Zigbee.*unclaim yes"):
        await svc.adopt(BOX_ID)
    assert BOX_ID not in svc.store.radios


async def test_ncp_link_over_tls_with_pinned_certificate(tmp_path, ncpbox):
    """Radio `m2s-ncp`: `box://` czyta wybór z radios.json, łączy się przez TLS z przypiętym odciskiem,
    wysyła `M2S-ZNCP 1 <token>` i rozmawia protokołem M2S-ZNCP (HELLO, NET_INFO, zdarzenie)."""
    from m2s_bridge import zncp

    svc = await adopted(tmp_path, ncpbox)
    svc.set_zigbee_radio(BOX_ID)
    token = svc.store.radios[BOX_ID].token
    events = []
    client = zncp.NcpClient(zncp.link_factory(f"box://{tmp_path / 'radios.json'}"), on_event=events.append)
    try:
        hello = await asyncio.wait_for(client.start(), 10)
        assert ncpbox.spinel.hellos == [f"M2S-ZNCP 1 {token}\n".encode()]
        assert hello.boot_id == ncpbox.ncp.boot_id
        info = await client.net_info()
        assert info.state == zncp.NET_NONE
        ncpbox.ncp.event(zncp.EV_PERMIT, bytes([30]))
        async with asyncio.timeout(5):
            while not events:
                await asyncio.sleep(0.01)
        assert events[0].kind == zncp.EV_PERMIT
    finally:
        await client.close()
    # Inny certyfikat pod tym adresem: token nie wychodzi.
    data = json.loads((tmp_path / "radios.json").read_text())
    data["radios"][0]["cert_sha256"] = "0" * 64
    (tmp_path / "radios.json").write_text(json.dumps(data))
    with pytest.raises(box_link.LinkError, match="inny certyfikat"):
        await zncp.link_factory(f"box://{tmp_path / 'radios.json'}")()
    assert len(ncpbox.spinel.hellos) == 1


async def test_rcp_box_reflashed_as_ncp_keeps_claim_and_follows_kind(tmp_path, ncpbox):
    """Pudełko przejęte jako zigbee-rcp, potem przewgrane kablem na zigbee-ncp (NVS z właścicielem
    i certyfikatem zostaje): po odczycie stanu przez przypiętą sesję radios.json ma nowy rodzaj, a łącze
    m2s-ncp znajduje pudełko."""
    ncpbox.kind = "zigbee-rcp"
    svc = await adopted(tmp_path, ncpbox)
    svc.set_zigbee_radio(BOX_ID)
    assert svc.store.radios[BOX_ID].kind == "zigbee-rcp"
    ncpbox.kind = "zigbee-ncp"
    await svc.poll_once()
    assert svc.store.radios[BOX_ID].kind == "zigbee-ncp"
    target = box_link.load_target(tmp_path / "radios.json", box_link.KIND_ZNCP)
    assert target.port == ncpbox.spinel.port and svc.store.zigbee_radio == BOX_ID

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ta sama pamięć koordynatora na obydwu łączach. Bez urządzeń szeregowych."""

import asyncio
import json

import pytest

pytest.importorskip("zigpy")
pytest.importorskip("zha")

from m2s_bridge import radios, zigbee, zigbee_model as zm, zigbee_transfer as transfer, zncp, zncp_radio
from zncp_fakes import FakeBox

BOX_ID = "a1b2c3d4e5f6"
PIN = "a1" * 32


@pytest.fixture
def radio(tmp_path, monkeypatch):
    box = FakeBox()
    box.state = zncp.NET_UP
    box.channel, box.pan, box.fc = 17, 0x1234, 7912
    box.ext = bytes(range(8))
    box.key = bytes(range(16))
    box.keys.append(zncp.KeyEntry(b"Z" * 8, b"L" * 16, 5, 6))

    def factory(path, baudrate):
        async def open_link():
            link = await box.connect()
            if path.startswith("box://"):
                link.box_identity = (BOX_ID, PIN)
            return link

        return open_link

    monkeypatch.setattr(zncp_radio.ControllerApplication, "link_factory", staticmethod(factory))
    monkeypatch.setenv("M2S_ZIGBEE_DATA", str(tmp_path))
    monkeypatch.setenv("M2S_ZIGBEE_PATH", "/dev/zigbee")
    monkeypatch.setenv("M2S_ZIGBEE_RADIO", "m2s-ncp")
    (tmp_path / zm.DB_NAME).touch()
    store = radios.RadioStore(tmp_path / radios.FILE_NAME)
    store.zigbee_radio = BOX_ID
    store.put(radios.StoredRadio(id=BOX_ID, token="d2" * 32, cert_sha256=PIN, kind=radios.KIND_ZIGBEE_NCP,
                                 address="192.0.2.11"))
    yield box
    assert not set(box.requests).intersection({zncp.FORM, zncp.KEY_SET, zncp.RESET, zncp.LEAVE_DEVICE})


@pytest.mark.parametrize("usb_first", [False, True])
async def test_real_gateway_switches_link_without_forming(tmp_path, radio, monkeypatch, usb_first):
    def link(usb):
        monkeypatch.setenv("M2S_ZIGBEE_PATH", "/dev/zigbee" if usb else "box:///config/radios.json")

    link(usb_first)
    await transfer.prepare(str(tmp_path / "devices.yaml"))
    guard = transfer.load_guard(tmp_path)
    assert guard["network"]["network_key"]["frame_counter"] == radio.fc
    assert len(guard["network"]["devices"]) == 1
    assert (tmp_path / transfer.GUARD).stat().st_mode & 0o777 == 0o600
    link(not usb_first)
    radio.fc += 1
    radio.state = zncp.NET_NONE  # ponowny rozruch CH340
    asyncio.get_running_loop().call_later(0.07, setattr, radio, "state", zncp.NET_UP)
    from test_zigbee_service import make_core
    core, _ = make_core()
    service = zigbee.ZigbeeService(zm.settings_from_env(), core, tmp_path)
    try:
        async with asyncio.timeout(25):
            await service._start()
        assert json.loads((tmp_path / transfer.READY).read_text()) == {"via": "wifi" if usb_first else "usb"}
    finally:
        await service.stop()


@pytest.mark.parametrize("bad", ["pan", "key", "fc", "keys", "rx", "pin", "permit"])
async def test_refuse_different_network_or_missing_keys(tmp_path, radio, bad, monkeypatch):
    await transfer.prepare(str(tmp_path / "devices.yaml"))
    guard = transfer.load_guard(tmp_path)
    if bad == "keys":
        radio.keys.clear()
    elif bad == "rx":
        radio.keys[0] = zncp.KeyEntry(b"Z" * 8, b"L" * 16, 5, 4)
    elif bad == "pin":
        guard["pin"] = "04" * 32
    elif bad == "permit":
        radio.permit_s = 15
    else:
        setattr(radio, bad, b"K" * 16 if bad == "key" else 7)
    monkeypatch.setenv("M2S_ZIGBEE_PATH", "box:///config/radios.json")
    async with zigbee.diagnostic_controller(zm.settings_from_env(), tmp_path) as controller:
        with pytest.raises(zm.ZigbeeError):
            await transfer.verify(controller, guard, True)
    assert not (tmp_path / transfer.READY).exists()


async def test_conflict_with_import_before_opening_port(tmp_path, radio):
    (tmp_path / zigbee.TAKEOVER_NAME).write_text("{}")
    with pytest.raises(zm.ZigbeeError):
        await transfer.prepare(str(tmp_path / "devices.yaml"))
    assert not radio.requests


async def test_corrupt_guard_prevents_creation(tmp_path, radio):
    (tmp_path / transfer.GUARD).write_text("{}")
    with pytest.raises(zm.ZigbeeError):
        await zigbee.create_gateway(zm.settings_from_env(), tmp_path, 15)
    assert not radio.requests

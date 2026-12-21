# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ta sama pamięć koordynatora na obydwu łączach. Bez urządzeń szeregowych."""

import asyncio
import json

import pytest

pytest.importorskip("zigpy")
pytest.importorskip("zha")

from m2s_bridge import cli, radios, zigbee, zigbee_model as zm, zigbee_transfer as transfer, zigbee_z2s, zncp, zncp_radio
from zncp_fakes import FakeBox

BOX_ID = "a1b2c3d4e5f6"
PIN = "a1" * 32
TOKEN = "d2" * 32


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
    store.put(radios.StoredRadio(id=BOX_ID, token=TOKEN, cert_sha256=PIN, kind=radios.KIND_ZIGBEE_NCP,
                                 address="192.0.2.11"))
    yield box
    assert not set(box.requests).intersection({zncp.FORM, zncp.KEY_SET, zncp.RESET, zncp.LEAVE_DEVICE})


@pytest.fixture
async def existing_backup(tmp_path, radio):
    async with zigbee.diagnostic_controller(zm.settings_from_env(), tmp_path) as controller:
        await controller.load_network_info(load_devices=True)
        backup = controller.backups.from_network_state().as_open_coordinator_json()
    (tmp_path / zm.BACKUP_NAME).write_text(json.dumps(backup))
    radio.requests.clear()
    return backup


@pytest.mark.parametrize("wifi", [False, True])
async def test_arm_before_opening_then_refresh_from_live_radio(tmp_path, radio, existing_backup, monkeypatch, wifi):
    if wifi:
        monkeypatch.setenv("M2S_ZIGBEE_PATH", f"box://{tmp_path / radios.FILE_NAME}")
    config = str(tmp_path / "devices.yaml")
    links = radio.links
    assert await asyncio.to_thread(cli.main, ["--config", config, "zigbee-checkpoint", "--arm"]) == 0
    assert radio.links == links and not radio.requests
    path = tmp_path / transfer.GUARD
    saved = transfer.load_guard(tmp_path)
    assert saved["provisional"] is True
    assert saved["network"] == existing_backup
    assert TOKEN not in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600

    radio.fc += 1
    assert await asyncio.to_thread(cli.main, ["--config", config, "zigbee-checkpoint"]) == 0
    assert radio.requests
    guard = transfer.load_guard(tmp_path)
    assert guard.keys() == {"box", "pin", "network"}
    assert guard["network"]["network_key"]["frame_counter"] == radio.fc


@pytest.mark.parametrize("problem", ["db", "missing", "backup", "frame_counter", "takeover", "import", "ready"])
async def test_arm_rejects_missing_or_inconsistent_local_state(tmp_path, radio, existing_backup, problem):
    if problem == "db":
        (tmp_path / zm.DB_NAME).unlink()
    elif problem == "missing":
        (tmp_path / zm.BACKUP_NAME).unlink()
    elif problem == "backup":
        (tmp_path / zm.BACKUP_NAME).write_text("{}")
    elif problem == "frame_counter":
        existing_backup["network_key"]["frame_counter"] = "7912"
        (tmp_path / zm.BACKUP_NAME).write_text(json.dumps(existing_backup))
    elif problem == "takeover":
        (tmp_path / zigbee.TAKEOVER_NAME).write_text("{}")
    elif problem == "import":
        (tmp_path / zigbee_z2s.STATE).write_text(json.dumps({
            "archive": zigbee_z2s.PREFIX + "12345678", "at": 0, "phase": "pending", "had_network": True,
            "radio_id": BOX_ID, "pin": PIN,
        }))
    else:
        (tmp_path / transfer.READY).write_text("{}")
    with pytest.raises(zm.ZigbeeError):
        await transfer.prepare(str(tmp_path / "devices.yaml"), arm=True)
    assert not radio.requests
    assert not (tmp_path / transfer.GUARD).exists()


@pytest.mark.parametrize("bad", ["token", "pin", "box", "radio", "retry"])
async def test_failure_retains_the_original_provisional_guard(tmp_path, radio, existing_backup, bad):
    config = str(tmp_path / "devices.yaml")
    await transfer.prepare(config, arm=True)
    path = tmp_path / transfer.GUARD
    before = path.read_bytes()
    if bad == "radio":
        radio.fc -= 1
    elif bad != "retry":
        registry = tmp_path / radios.FILE_NAME
        data = json.loads(registry.read_text())
        if bad == "token":
            data["radios"][0]["token"] = "e3" * 32
        elif bad == "pin":
            data["radios"][0]["cert_sha256"] = "1b" * 32
        else:
            data["zigbee_radio"] = data["radios"][0]["id"] = "010203040506"
        registry.write_text(json.dumps(data))
    with pytest.raises(zm.ZigbeeError):
        await transfer.prepare(config, arm=bad == "retry")
    assert bool(radio.requests) is (bad == "radio")
    assert path.read_bytes() == before


async def test_checkpoint_does_not_replace_a_final_guard(tmp_path, radio):
    config = str(tmp_path / "devices.yaml")
    await transfer.prepare(config)
    path = tmp_path / transfer.GUARD
    before = path.read_bytes()
    radio.requests.clear()
    for arm in (False, True):
        with pytest.raises(zm.ZigbeeError):
            await transfer.prepare(config, arm=arm)
    assert not radio.requests
    assert path.read_bytes() == before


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

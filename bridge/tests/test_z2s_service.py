# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przejęcie Z2S na atrapie radia i bazy Zigbee."""

import asyncio
import copy
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from m2s_bridge import zigbee as zb, zigbee_model as zm, zigbee_z2s as z2s, zncp
from test_zigbee_model import BACKUP
from test_zigbee_service import make_core, started, stop
from zigbee_fakes import FakeGateway

RADIO_ID = "001122334455"
PIN = "a" * 64


def test_rollback_checks_network_identity_and_frame_counter():
    current = copy.deepcopy(BACKUP)
    state = SimpleNamespace(as_open_coordinator_json=lambda: current)
    app = SimpleNamespace(backups=SimpleNamespace(from_network_state=lambda: state))
    assert zb._restored_network_matches(app, BACKUP, 0)
    assert not zb._restored_network_matches(app, BACKUP, zb.RESTORE_COUNTER_MARGIN)
    current["network_key"]["frame_counter"] += zb.RESTORE_COUNTER_MARGIN
    assert zb._restored_network_matches(app, BACKUP, zb.RESTORE_COUNTER_MARGIN)
    current["network_key"]["key"] = "1" * 32
    assert not zb._restored_network_matches(app, BACKUP, 0)


@pytest.fixture
def radio(tmp_path, monkeypatch):
    root = tmp_path / "zigbee"
    root.mkdir()
    radio_config = tmp_path / "radios.json"
    payload = {"zigbee_radio": RADIO_ID, "radios": [
        {"id": RADIO_ID, "token": "b" * 64, "cert_sha256": PIN, "address": "box.invalid", "kind": "zigbee-ncp"},
    ]}
    radio_config.write_text(json.dumps(payload))
    settings = zm.ZigbeeSettings(radio="m2s-ncp", path=f"box://{radio_config}", ping_sec=0)
    state = SimpleNamespace(
        network=zncp.NET_UP, starts=[], gateways=[], restored=[], revisions=[], box_identity=(RADIO_ID, PIN),
    )

    async def net_info():
        return SimpleNamespace(state=state.network, permit_left=0)

    async def create_backup(*, load_devices):
        assert load_devices
        data = copy.deepcopy(BACKUP)
        data["network_key"]["frame_counter"] = 1234 + len(state.revisions)
        state.revisions.append(data)
        return SimpleNamespace(as_open_coordinator_json=lambda: data)

    @asynccontextmanager
    async def controller(settings, directory):
        yield SimpleNamespace(
            client=SimpleNamespace(net_info=net_info, box_identity=state.box_identity),
            backups=SimpleNamespace(create_backup=create_backup),
        )

    async def factory(settings, data_dir, channel, *, auto_form=True):
        assert state.network == zncp.NET_UP
        state.starts.append((channel, auto_form, (data_dir / zm.DB_NAME).exists()))
        gateway = FakeGateway([])
        gateway.application_controller.client = SimpleNamespace(net_info=net_info, box_identity=state.box_identity)
        gateway.application_controller.backups = SimpleNamespace(create_backup=create_backup)
        state.gateways.append(gateway)
        return gateway

    async def restorer(settings, data_dir, backup):
        assert not (data_dir / zm.DB_NAME).exists()
        state.restored.append(backup)
        state.network = zncp.NET_UP

    def service():
        core, _ = make_core()
        return zb.ZigbeeService(settings, core, root, restorer=restorer)

    monkeypatch.setattr(zb, "create_gateway", factory)
    monkeypatch.setattr(zb, "diagnostic_controller", controller)
    return SimpleNamespace(root=root, make_service=service, state=state, config=radio_config, payload=payload)


async def test_live_unconfigured_radio_requires_replacement(radio):
    service = radio.make_service()

    async def upload():
        pytest.fail("nie wolno zmieniać działającej sieci bez potwierdzenia")

    assert not service.configured()
    with pytest.raises(zm.ZigbeeError, match="potwierdź"):
        await service.import_z2s(replace=False, radio_id=RADIO_ID, upload=upload)
    assert not service.z2s_status()["available"]
    assert not radio.state.revisions


async def test_live_session_bound_to_another_box_refuses_import(radio):
    (radio.root / zm.SETUP_NAME).write_text('{"mode":"new","channel":20}')
    radio.state.box_identity = ("aabbccddeeff", "c" * 64)
    service = radio.make_service()
    task = await started(service)

    async def upload():
        pytest.fail("nie wolno użyć kopii z innego radia")

    try:
        with pytest.raises(zm.ZigbeeError, match="innym pudełkiem"):
            await service.import_z2s(replace=True, radio_id=RADIO_ID, upload=upload)
        assert service.running
        assert not radio.state.revisions
    finally:
        await stop(task)


async def test_running_network_import_and_rollback_preserve_sqlite(radio):
    root, state = radio.root, radio.state
    (root / zm.SETUP_NAME).write_text('{"mode":"new","channel":20}')
    (root / zm.DB_NAME).write_bytes(b"old sqlite")
    (root / f"{zm.DB_NAME}-wal").write_bytes(b"old wal")
    (root / zm.BACKUP_NAME).write_text('{"stale":true}')
    service = radio.make_service()
    task = await started(service)

    async def upload():
        assert state.gateways[0].stopped
        assert service.z2s_status()["pending"]
        record = z2s.load_state(root)
        archive = root / record["archive"]
        assert archive.stat().st_mode & 0o077 == 0
        assert all(path.stat().st_mode & 0o077 == 0 for path in archive.iterdir())
        assert json.loads((archive / zm.BACKUP_NAME).read_text()) == BACKUP
        assert (archive / zm.DB_NAME).read_bytes() == b"old sqlite"
        assert (archive / f"{zm.DB_NAME}-wal").read_bytes() == b"old wal"
        with pytest.raises(zm.ZigbeeError, match="trwa inna operacja"):
            await service.rollback_z2s()

    try:
        await service.import_z2s(replace=True, radio_id=RADIO_ID, upload=upload)
        assert service.running
        assert state.starts == [(20, True, True), (None, False, False)]
        assert service.setup_choice()["mode"] == "z2s"
        assert service.z2s_status()["available"]
        assert service.z2s_status()["radio_id"] == RADIO_ID
        assert not service.z2s_status()["pending"]
        assert not (root / f"{zm.DB_NAME}-wal").exists()
        await service.rollback_z2s()
        assert service.running
        assert state.restored == [BACKUP]
        assert state.starts[-1] == (20, False, True)
        assert (root / zm.DB_NAME).read_bytes() == b"old sqlite"
        assert (root / f"{zm.DB_NAME}-wal").read_bytes() == b"old wal"
        assert service.setup_choice()["mode"] == "new"
        assert not service.z2s_status()["available"]
    finally:
        await stop(task)


async def test_failed_import_persists_hold_and_rollback_for_empty_radio(radio, monkeypatch):
    state = radio.state
    state.network = zncp.NET_NONE
    service = radio.make_service()

    async def upload():
        state.network = zncp.NET_UP
        raise zm.ZigbeeError("błąd migracji")

    with pytest.raises(zm.ZigbeeError, match="błąd migracji"):
        await service.import_z2s(replace=False, radio_id=RADIO_ID, upload=upload)
    service = radio.make_service()
    task = asyncio.create_task(service.run())
    await asyncio.sleep(0)
    assert state.starts == []
    assert service.state == "error"
    assert service.z2s_status()["pending"]
    assert service.z2s_status()["available"]
    with pytest.raises(zm.ZigbeeError):
        await service.setup_new(20)

    async def erase(box_identity):
        assert box_identity == (RADIO_ID, PIN)
        state.network = zncp.NET_NONE

    monkeypatch.setattr(service, "_z2s_erase_network", erase)
    try:
        radio.payload["radios"][0]["cert_sha256"] = "c" * 64
        radio.config.write_text(json.dumps(radio.payload))
        with pytest.raises(zm.ZigbeeError, match="inny certyfikat"):
            await service.rollback_z2s()
        assert state.network == zncp.NET_UP and service.z2s_status()["pending"]
        radio.payload["radios"][0]["cert_sha256"] = PIN
        radio.config.write_text(json.dumps(radio.payload))
        await service.rollback_z2s()
        assert state.network == zncp.NET_NONE and service.state == "setup"
        assert not service.z2s_status()["available"]
    finally:
        await stop(task)

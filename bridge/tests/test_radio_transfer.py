# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zmiana roli Thread na tej samej płytce. Lokalna atrapa HTTPS z prawdziwym TLS."""

from unittest.mock import AsyncMock

import pytest

from m2s_bridge import radio_transfer as transfer, radios
from radio_fakes import BOX_ID, OTHER_ID, FakeBox, dataset_hex


@pytest.fixture
async def radio(tmp_path, monkeypatch):
    monkeypatch.setattr(radios, "ATTACH_POLL_SEC", 0.01)
    svc = radios.RadioService(radios.RadioStore(tmp_path / radios.FILE_NAME), discovery_factory=None)
    svc.set_controller_dataset = AsyncMock()
    box = FakeBox()
    await box.start()
    try:
        yield svc, box
    finally:
        await box.stop()


async def test_cable_pin_and_active_network_roundtrip(radio, tmp_path):
    svc, box = radio
    svc.store.zigbee_radio = OTHER_ID
    svc.store.put(radios.StoredRadio(id=OTHER_ID, token="d3" * 32, kind=radios.KIND_ZIGBEE_NCP,
                                     cert_sha256="b4" * 32, address="192.0.2.10"))
    svc.store.previous_pins[BOX_ID] = "01" * 32  # przed zmianą firmware
    active = dataset_hex()
    await transfer.attach_thread(svc, BOX_ID, box.fingerprint, "127.0.0.1", active, box.port)
    svc.set_controller_dataset.assert_awaited_once_with(active)
    assert await transfer.active_dataset(svc) == active
    assert await transfer.active_dataset(svc, (BOX_ID, box.fingerprint)) == active
    for expected in [(OTHER_ID, box.fingerprint), (BOX_ID, "ab" * 32)]:
        with pytest.raises(transfer.TransferError, match="zmieniło"):
            await transfer.active_dataset(svc, expected)
    assert svc.store.thread_radio == BOX_ID
    assert svc.store.radios[BOX_ID].console_verified
    with pytest.raises(transfer.TransferError):
        transfer.detach_thread(svc, OTHER_ID, box.fingerprint, active)
    assert svc.store.thread_radio == BOX_ID
    transfer.detach_thread(svc, BOX_ID, box.fingerprint, active)
    saved = radios.RadioStore(tmp_path / radios.FILE_NAME)
    assert saved.thread_radio is None and saved.thread_dataset == active
    assert saved.previous_pins[BOX_ID] == box.fingerprint and BOX_ID not in saved.radios
    assert saved.zigbee_radio == OTHER_ID and saved.radios[OTHER_ID].token == "d3" * 32
    assert box.dataset == active and box.is_claimed()  # bez unclaim i bez resetu


@pytest.mark.parametrize("reason", ["wrong-pin", "different-box", "network", "other-selection"])
async def test_no_claim_when_preconditions_do_not_match(radio, reason):
    svc, box = radio
    pin, identity = box.fingerprint, BOX_ID
    if reason == "wrong-pin":
        pin = "f1" * 32
    elif reason == "different-box":
        identity = OTHER_ID
    elif reason == "network":
        box.dataset = dataset_hex(channel=24)
    else:
        svc.store.thread_radio = OTHER_ID
    with pytest.raises((radios.RadioError, transfer.TransferError)):
        await transfer.attach_thread(svc, identity, pin, "127.0.0.1", dataset_hex(), box.port)
    assert not box.is_claimed()
    svc.set_controller_dataset.assert_not_awaited()


async def test_matter_probe_requires_prior_node_without_waking_sleepy_device():
    client = AsyncMock()
    client.command.return_value = [
        {"node_id": 1, "available": True, "attributes": {"0/53/1": 2}},
        {"node_id": 2, "available": True, "attributes": {"0/53/1": 6}},
        {"node_id": 3, "available": False, "attributes": {"0/53/1": 5}},
        {"node_id": 4, "available": True, "attributes": {"0/40/1": "Wi-Fi"}},
    ]
    client.server_info = {"thread_credentials_set": True}
    client.read_attribute.return_value = 5
    before = await transfer.matter_proof(client)
    assert before == {"nodes": [1, 2, 3, 4], "responding": [2]}
    client.read_attribute.assert_awaited_once_with(2, "0/53/1")
    assert await transfer.matter_proof(client, before) == before
    client.read_attribute.side_effect = TimeoutError()
    with pytest.raises(transfer.TransferError, match="odpowiedzi"):
        await transfer.matter_proof(client, before)
    client.command.return_value.pop()
    with pytest.raises(transfer.TransferError, match="parowań"):
        await transfer.matter_proof(client, before)

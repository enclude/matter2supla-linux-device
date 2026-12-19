# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Kontrakt panelu z koordynatorem Z2S. Wyłącznie dane syntetyczne."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m2s_bridge import z2s
from m2s_bridge.radios import BoxUnreachable
from m2s_bridge.zigbee_model import ZigbeeSettings, ZigbeeError
from test_web import make

BOX = "0123456789ab"
IMAGE = bytes(range(256)) * 64
PATH = "/api/zigbee/import-z2s"


def setup(manager, network):
    service = manager.zigbee = SimpleNamespace(
        enabled=True, settings=ZigbeeSettings(radio="m2s-ncp", path="box:///config/radios.json"),
        configured=lambda: network, z2s_status=lambda: {}, import_z2s=AsyncMock(),
        rollback_z2s=AsyncMock(), status=lambda: {"enabled": True})
    radio = SimpleNamespace(confirmed=True, kind="zigbee-ncp", cert_sha256="a" * 64)
    status = {"zigbee": {"network": "up" if network else "none", "z2s": "ready"}}
    manager.radios = SimpleNamespace(
        store=SimpleNamespace(zigbee_radio=BOX, radios={BOX: radio}), busy={}, problems={}, status_error={},
        status={BOX: status}, refresh_status=AsyncMock(return_value=status), check_token=AsyncMock(return_value=True))
    data = {"image": base64.b64encode(IMAGE).decode(), "ieee": "1234567890abcdef", "stopped": True,
            "replace": network, "confirm": "ZASTĄP" if network else "", "radio_id": BOX,
            "network_id": manager.zigbee_view()["z2s"]["network_id"]}
    return service, data


@pytest.mark.parametrize("network", [True, False])
async def test_import_only_after_confirmation(tmp_path, network):
    m, client = await make(tmp_path)
    try:
        service, data = setup(m, network)
        for invalid in [{"replace": not network}, {"stopped": False}, {"network_id": "other"},
                        {"radio_id": "other"}, {"image": "bad"}, {"ieee": "0"*16},
                        {"image": base64.b64encode(bytes(16384)).decode()}]:
            assert (await client.post(PATH, json={**data, **invalid})).status == 400
        if network:
            assert (await client.post(PATH, json={**data, "confirm": ""})).status == 400
        assert (await client.post(PATH, json=data, headers={"Origin": "https://other.invalid"})).status == 403
        assert (await client.post(PATH, json=data, headers={"X-Real-IP": "example"})).status == 403
        service.import_z2s.assert_not_called()
        assert (await client.post(PATH, json=data)).status == 200
        assert service.import_z2s.await_args.kwargs["radio_id"] == BOX
        assert service.import_z2s.await_args.kwargs["replace"] is network
        assert not m.z2s.busy and not m.radios.busy
    finally:
        await client.close()


async def test_rollback_only_same_radio(tmp_path):
    m, client = await make(tmp_path)
    try:
        service, data = setup(m, True)
        path = "/api/zigbee/rollback-z2s"
        data["confirm"] = "PRZYWRÓĆ"
        service.z2s_status = lambda: dict(available=True, pending=True, radio_id="another")
        assert (await client.post(path, json=data)).status == 400
        service.z2s_status = lambda: dict(available=True, pending=True, radio_id=BOX)
        assert (await client.post(path, json={**data, "confirm": ""})).status == 400
        assert (await client.post(PATH, json={**data, "confirm": "ZASTĄP"})).status == 400
        assert (await client.post(path, json=data)).status == 200
        service.rollback_z2s.assert_awaited_once()
    finally:
        await client.close()


async def test_live_radio_check(tmp_path):
    m, client = await make(tmp_path)
    try:
        service, data = setup(m, False)
        m.radios.refresh_status.return_value = {"zigbee": {"network": "up", "z2s": "ready"}}
        assert (await client.post(PATH, json=data)).status == 400
        service.import_z2s.assert_not_called()
        m.radios.status[BOX]["zigbee"].pop("z2s")
        assert not m.zigbee_view()["z2s"]["ready"]
        m.z2s.busy = True
        assert (await client.post("/api/zigbee/setup", json={"mode": "new"})).status == 409
    finally:
        await client.close()


@pytest.mark.parametrize("outcome", ["ok", "failed"])
async def test_lost_reply_is_not_replayed(monkeypatch, outcome):
    monkeypatch.setattr(z2s, "POLL_SECONDS", 0)
    monkeypatch.setattr(z2s.secrets, "randbelow", lambda n: 1)
    request = AsyncMock(side_effect=BoxUnreachable("restart"))
    radios = SimpleNamespace(store=SimpleNamespace(zigbee_radio=BOX), client=lambda _: SimpleNamespace(request=request),
                             check_token=AsyncMock(return_value=True), refresh_status=AsyncMock(side_effect=[
                                 None, {"zigbee": {"network": "up", "z2s": "ok", "z2s_id": "00000001"}},
                                 {"zigbee": {"network": "up", "z2s": outcome, "z2s_id": "00000002"}}]))
    ieee, image = z2s.decode_backup(dict(image=base64.b64encode(IMAGE).decode(), ieee="0123456789abcdef"))
    call = z2s.upload_and_wait(radios, BOX, ieee, image, True)
    if outcome == "ok":
        await call
    else:
        with pytest.raises(ZigbeeError):
            await call
    request.assert_awaited_once_with("POST", "/api/zigbee/import-z2s", auth=True, timeout=45, retries=0,
                                     data=bytes.fromhex("0000000201efcdab8967452301") + IMAGE)
    assert radios.refresh_status.await_count == 3

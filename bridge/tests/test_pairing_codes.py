# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zapisane kody parowania Matter: plik, zapis po parowaniu, przejście za egzemplarzem, API panelu i obraz QR."""

from __future__ import annotations

import json
import logging
import os
import stat

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import pairing_codes as pc
from m2s_bridge.ble_phone import _B38, parse_pairing_code
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.matter_client import MatterError
from m2s_bridge.qr import decode_matter_qr
from m2s_bridge.web import create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt

QR = "MT:Y.K9042C00KA0648G00"   # kod z przykładów connectedhomeip (20202021, wyróżnik 3840), nie z urządzenia
QR_OTHER_PID = "MT:-24J0AFN00KA0648G00"
MANUAL = "34970112332"
FP = "0123456789abcdef"


def qr_payload(vendor, product, flow, discriminator, passcode, rendezvous=2):
    bits = (vendor << 3) | (product << 19) | (flow << 35) | (rendezvous << 37) | (discriminator << 45) | (passcode << 57)
    raw = bits.to_bytes(11, "little")
    out = ""
    for start in range(0, len(raw), 3):
        chunk = raw[start:start + 3]
        value = int.from_bytes(chunk, "little")
        for _ in range({3: 5, 2: 4, 1: 2}[len(chunk)]):
            out += _B38[value % 38]
            value //= 38
    return "MT:" + out


# --- kody ----------------------------------------------------------------


def test_manual_code_from_qr():
    assert pc.normalize(QR) == (QR, MANUAL)
    assert pc.normalize(" mt:y.k9042c00ka0648g00 ") == (QR, MANUAL)
    assert pc.normalize("3497-011-2332") == (None, MANUAL)
    assert pc.format_manual(MANUAL) == "3497-011-2332"


def test_long_manual_code_carries_vendor_and_product():
    payload = qr_payload(4476, 4096, 2, 0xABC, 12345678)
    _, manual = pc.normalize(payload)
    assert len(manual) == 21
    info = parse_pairing_code(manual)   # sprawdza cyfrę kontrolną Verhoeffa
    assert (info.vendor_id, info.product_id, info.discriminator) == (4476, 4096, 0xA00)
    assert pc.format_manual(manual).count("-") == 4
    # standardowy tryb parowania: 11 cyfr, ten sam wyróżnik i kod
    _, short = pc.normalize(qr_payload(4476, 4096, 0, 0xABC, 12345678))
    assert len(short) == 11 and parse_pairing_code(short).discriminator == 0xA00


@pytest.mark.parametrize("code", ["", "MT:ABC", "34970112333", "1234", "MT:Y.K9042C00KA0648G0", "x" * 600, None])
def test_invalid_codes_rejected(code):
    with pytest.raises(pc.PairingCodesError):
        pc.normalize(code)


# --- plik ----------------------------------------------------------------


def test_store_file_is_private_and_survives_reload(tmp_path):
    path = tmp_path / pc.FILE_NAME
    store = pc.PairingCodeStore(path)
    entry = store.save(QR, pc.DeviceInfo(node_id=5, vendor_id=0xFFF1, product="Lampa"))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = pc.PairingCodeStore(path)
    assert again.entries == [entry] and again.enabled
    again.set_enabled(False)
    assert pc.PairingCodeStore(path).enabled is False
    assert not (tmp_path / (pc.FILE_NAME + ".tmp")).exists()


def test_broken_file_is_not_overwritten(tmp_path):
    path = tmp_path / pc.FILE_NAME
    path.write_text("{nie json", encoding="utf-8")
    store = pc.PairingCodeStore(path)
    assert store.error and store.entries == []
    with pytest.raises(pc.PairingCodesError, match="popraw albo usuń"):
        store.save(QR, pc.DeviceInfo(node_id=5))
    assert path.read_text(encoding="utf-8") == "{nie json"


def test_bad_entries_skipped(tmp_path):
    path = tmp_path / pc.FILE_NAME
    good = {"id": "a" * 12, "manual": MANUAL, "payload": QR, "node_id": 3, "fingerprint": None, "saved": "2026-12-17T10:00:00Z"}
    bad = [{"id": "zz", "manual": MANUAL}, {"id": "b" * 12, "manual": "123"}, {**good, "payload": "MT:<script>"}, "x"]
    path.write_text(json.dumps({"enabled": True, "codes": [good, *bad]}), encoding="utf-8")
    assert [e.id for e in pc.PairingCodeStore(path).entries] == ["a" * 12]


def test_same_device_updates_entry():
    store = pc.PairingCodeStore()
    first = store.save(MANUAL, pc.DeviceInfo(node_id=5))
    # ten sam kod po ponownym parowaniu (nowy węzeł) - ten sam wpis, teraz z kodem QR
    second = store.save(QR, pc.DeviceInfo(node_id=9))
    assert second.id == first.id and second.node_id == 9 and second.payload == QR and len(store.entries) == 1
    # odcisk odczytany później: wpis go dostaje; inny wpis z tym samym odciskiem (stary) znika
    other = store.save(qr_payload(1, 2, 0, 5, 7654321), pc.DeviceInfo(node_id=4, fingerprint=FP))
    store.attach_fingerprint(9, FP)
    assert [e.id for e in store.entries] == [first.id] and store.entries[0].fingerprint == FP
    assert other.id not in [e.id for e in store.entries]


# --- łącznik ---------------------------------------------------------------


@pytest.fixture
async def manager(tmp_path):
    m = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "s.yaml", "s", "m")
    m.mqtt = FakeMqtt()
    return m


async def commission(manager, code, node_id=7, error=None, name="", on=False):
    manager.matter_client = FakeClient(result=make_node(node_id=node_id, on=on), error=error)
    manager.start_commission(code, False, "channel", name)
    await manager._commission_task
    return manager.commission_state


async def test_saved_after_successful_pairing_only(manager, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    state = await commission(manager, "MT:Y.K9042C00KA0648G00", error=MatterError(3, "passcode-mismatch"))
    assert state["error"] and manager.pairing_codes.entries == []
    state = await commission(manager, QR, name="Gniazdko biurko")
    assert "Kod parowania zapisany w bramce." in state["message"]
    [entry] = manager.pairing_codes.entries
    assert (entry.node_id, entry.payload, entry.manual, entry.source) == (7, QR, MANUAL, "pairing")
    assert (entry.vendor, entry.product, entry.vendor_id, entry.product_id, entry.name) == (
        "IKEA of Sweden", "GRILLPLATS", 4476, 4096, "Gniazdko biurko")
    assert (tmp_path / pc.FILE_NAME).exists()
    # kod nie trafia do dziennika ani do stanu dla panelu
    assert QR not in caplog.text and MANUAL not in caplog.text
    snapshot = json.dumps(manager.snapshot())
    assert QR not in snapshot and MANUAL not in snapshot
    [item] = manager.snapshot()["pairing_codes"]["entries"]
    assert item["paired"] and item["node_id"] == "7" and item["has_qr"]


async def test_toggle_off_stores_nothing(manager):
    manager.set_pairing_codes_enabled(False)
    state = await commission(manager, QR)
    assert state["message"] == "Sparowano węzeł 7." and manager.pairing_codes.entries == []


async def test_repairing_updates_and_removal_keeps_code(manager):
    # urządzenie bez obsługiwanych funkcji (bez kanału) - można je usunąć z kontrolera
    await commission(manager, QR, node_id=7, on=None)
    await manager.core.matter_connected(manager.matter_client, [make_node(node_id=7, on=None)])
    await manager.set_name(7, 0, "Stary czujnik")
    old = manager.pairing_codes.entries[0]
    await manager.remove_node(7)
    # kod zostaje, z ostatnią nazwą z panelu
    [kept] = manager.pairing_codes.entries
    assert kept.id == old.id and kept.name == "Stary czujnik"
    assert manager.snapshot()["pairing_codes"]["entries"][0]["paired"] is False
    # ponowne parowanie tego samego urządzenia (nowy węzeł) aktualizuje wpis
    await commission(manager, MANUAL, node_id=12)
    [again] = manager.pairing_codes.entries
    assert again.id == old.id and again.node_id == 12 and again.payload is None and again.manual == MANUAL


async def test_fingerprint_follows_entry(manager):
    await commission(manager, QR, node_id=7)
    manager._remember_fingerprint(7, FP)
    assert manager.pairing_codes.entries[0].fingerprint == FP


async def test_add_code_manually(manager):
    await manager.core.matter_connected(FakeClient(), [make_node(node_id=4, on=False)])
    with pytest.raises(Exception, match="innego modelu"):
        manager.add_pairing_code(4, QR)   # kod QR producenta 0xFFF1 - gniazdko to IKEA
    with pytest.raises(Exception, match="tylko sparowanemu"):
        manager.add_pairing_code(99, MANUAL)
    entry = manager.add_pairing_code(4, "3497 011 2332")
    assert entry.source == "manual" and entry.node_id == 4 and entry.product == "GRILLPLATS"
    assert manager.reveal_pairing_code(entry.id)["manual_formatted"] == "3497-011-2332"
    with pytest.raises(Exception, match="tylko kod numeryczny"):
        manager.pairing_code_qr(entry.id)


# --- panel ---------------------------------------------------------------


async def panel(tmp_path, password=PANEL_PASSWORD):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [make_node(node_id=1, on=False)])
    manager.pairing_codes.save(QR, pc.DeviceInfo(node_id=1))
    headers = PANEL_AUTH if password else None
    client = TestClient(TestServer(create_app(manager, password)), headers=headers)
    await client.start_server()
    return manager, client


async def test_api_reveal_qr_remove_export(tmp_path):
    manager, client = await panel(tmp_path)
    try:
        state_text = await (await client.get("/api/state")).text()
        assert QR not in state_text and MANUAL not in state_text
        [item] = json.loads(state_text)["pairing_codes"]["entries"]
        entry_id = item["id"]
        r = await client.post(f"/api/pairing-codes/{entry_id}/reveal", json={})
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        assert await r.json() == {"id": entry_id, "manual": MANUAL, "manual_formatted": "3497-011-2332", "payload": QR}
        r = await client.post(f"/api/pairing-codes/{entry_id}/qr", json={})
        assert r.status == 200 and r.content_type == "image/png"
        assert decode_matter_qr(await r.read()) == QR
        r = await client.post("/api/pairing-codes/export", json={})
        assert "attachment" in r.headers["Content-Disposition"]
        assert (await r.json())["codes"][0]["qr_code"] == QR
        # zły identyfikator, zły JSON, obca strona
        assert (await client.post("/api/pairing-codes/zzz/reveal", json={})).status == 400
        assert (await client.post(f"/api/pairing-codes/{'f' * 12}/reveal", json={})).status == 400
        assert (await client.post(f"/api/pairing-codes/{entry_id}/reveal", data="x")).status == 415
        r = await client.post(f"/api/pairing-codes/{entry_id}/reveal", json={}, headers={"Origin": "http://evil.example"})
        assert r.status == 403
        assert (await client.get(f"/api/pairing-codes/{entry_id}/reveal")).status == 405
        r = await client.post(f"/api/pairing-codes/{entry_id}/remove", json={})
        assert r.status == 200 and manager.pairing_codes.entries == []
    finally:
        await client.close()


async def test_api_add_and_settings(tmp_path):
    manager, client = await panel(tmp_path)
    try:
        r = await client.post("/api/pairing-codes", json={"node_id": "1", "code": "34970112333"})
        assert r.status == 400 and "cyfra kontrolna" in (await r.json())["error"]
        r = await client.post("/api/pairing-codes", json={"node_id": "1", "code": 5})
        assert r.status == 400
        r = await client.post("/api/pairing-codes", json={"node_id": "1", "code": "3497-011-2332"})
        assert r.status == 200 and manager.pairing_codes.entries[0].source == "manual"
        r = await client.post("/api/pairing-codes/settings", json={"enabled": "nie"})
        assert r.status == 400
        r = await client.post("/api/pairing-codes/settings", json={"enabled": False})
        assert r.status == 200 and not manager.pairing_codes.enabled
        assert (await (await client.get("/api/state")).json())["pairing_codes"]["enabled"] is False
    finally:
        await client.close()


async def test_api_requires_password(tmp_path):
    # Panel bez hasła (tylko podgląd): opis wpisów widać, kodów nie da się odczytać ani zmienić.
    manager, client = await panel(tmp_path, password=None)
    try:
        state = await (await client.get("/api/state")).json()
        entry_id = state["pairing_codes"]["entries"][0]["id"]
        for path in (f"/api/pairing-codes/{entry_id}/reveal", f"/api/pairing-codes/{entry_id}/qr",
                     "/api/pairing-codes/export", f"/api/pairing-codes/{entry_id}/remove", "/api/pairing-codes/settings"):
            r = await client.post(path, json={"enabled": False})
            assert r.status == 403, path
            assert QR not in await r.text() and MANUAL not in await r.text()
        assert len(manager.pairing_codes.entries) == 1 and manager.pairing_codes.enabled
    finally:
        await client.close()


async def test_api_wrong_password(tmp_path):
    manager, client = await panel(tmp_path)
    try:
        entry_id = manager.pairing_codes.entries[0].id
        r = await client.post(f"/api/pairing-codes/{entry_id}/reveal", json={}, headers={"Authorization": "Basic eDp5"})
        assert r.status == 401
    finally:
        await client.close()

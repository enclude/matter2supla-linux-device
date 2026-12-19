# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Import kopii bramki ESP z panelu: wysłanie, podgląd bez sekretów, warunki, zlecenie dla hosta, sprzątanie pliku."""

from __future__ import annotations

import base64
import os
import stat
import time
from pathlib import Path

import pytest

import esp_backup_builder as eb
from m2s_bridge import esp_import, esp_upload
from m2s_bridge import maintenance as mt
from m2s_bridge.config import parse_config

UNITS_ON = "backup=1\nmaintenance=1\nupdate=0\nesp_import=1\n"
OCTET = {"Content-Type": "application/octet-stream"}
UPLOAD = "/api/maintenance/esp-import/upload"
START = "/api/maintenance/esp-import/start"
CANCEL = "/api/maintenance/esp-import/cancel"
# Sekrety i dane konta z syntetycznej kopii (esp_backup_builder.minimal) - nie mogą wyjść z łącznika.
SECRETS = ("a0a1a2a3a4a5", "A0A1A2A3A4A5", "c0c1c2c3", "C0C1C2C3", "svr1.example.org", "test@example.org")


async def panel(tmp_path: Path, password: str | None = "tajne", units: str | None = UNITS_ON, matter: bool = True,
                devices: dict | None = None, login: bool = True):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    if units is not None:
        (config_dir / mt.HOST_UNITS_NAME).write_text(units)
    manager = Manager(parse_config(devices or {}), config_dir / "devices.yaml", config_dir / "supla" / "supla-device.yaml",
                      "s", "m")
    if matter:
        manager.core._matter = object()   # kontroler połączony, bez węzłów
    headers = {}
    if login and password:
        headers = {"Authorization": "Basic " + base64.b64encode(f"a:{password}".encode()).decode()}
    client = TestClient(TestServer(create_app(manager, password, tmp_path / "backups", None, tmp_path / "upd")),
                        headers=headers)
    await client.start_server()
    return client, config_dir, manager


def read_request(d: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in (d / mt.REQUEST_NAME).read_text().splitlines())


async def test_upload_stages_file_and_shows_preview_without_secrets(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    data = eb.full().build()
    try:
        r = await client.post(UPLOAD, data=data, headers=OCTET)
        text = await r.text()
        assert r.status == 200, text
        body = await r.json()
        assert body["ok"] is True
        preview = body["preview"]
        assert preview["firmware"] == "v0.1.38" and preview["problems"] == []
        stats = preview["stats"]
        assert stats["channels"] == 21 and stats["kinds"]["przekaźnik"] == 2 and stats["detached"] == 2
        assert stats["groups"] == 2 and stats["remotes"] >= 1 and stats["rules"] >= 1
        assert stats["supla_server"] == "s***.example.org" and stats["supla_mail"] == "t***@example.org"
        assert all(c["ok"] for c in body["conditions"])
        staged = cfg / esp_upload.UPLOAD_NAME
        assert staged.read_bytes() == data and stat.S_IMODE(staged.stat().st_mode) == 0o600
        assert not (cfg / esp_upload.UPLOAD_PART).exists()
        assert not (cfg / mt.REQUEST_NAME).exists()                    # nic nie zlecone przed potwierdzeniem
        state_text = await (await client.get("/api/state")).text()
        for secret in SECRETS:
            assert secret not in text and secret not in state_text, secret
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["host"] == "ok" and view["ready"] and view["staged"]["size"] == len(data)
        assert view["staged"]["preview"]["stats"]["channels"] == 21
    finally:
        await client.close()


@pytest.mark.parametrize("builder, message", [
    (lambda: eb.minimal().build()[:-1] + b"\x00", "suma kontrolna"),
    (lambda: eb.minimal(firmware="v9.0.0").build(), "nowszego"),
    (lambda: eb.minimal().remove("supla", "guid").build(), "GUID"),
    (lambda: b"nie kopia" * 20, "sygnatura"),
])
async def test_upload_refused_file_lists_reasons_and_is_not_kept(tmp_path, builder, message):
    client, cfg, _ = await panel(tmp_path)
    try:
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)    # poprzedni plik też znika
        r = await client.post(UPLOAD, data=builder(), headers=OCTET)
        assert r.status == 200
        body = await r.json()
        assert body["ok"] is False and any(message in p for p in body["preview"]["problems"]), body
        assert body["preview"]["stats"] == {}
        assert not (cfg / esp_upload.UPLOAD_NAME).exists() and not (cfg / esp_upload.UPLOAD_PART).exists()
    finally:
        await client.close()


async def test_upload_limits(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        r = await client.post(UPLOAD, data=b"x" * (esp_upload.UPLOAD_MAX + 1), headers=OCTET)
        assert r.status == 400 and "za duży" in (await r.json())["error"]
        r = await client.post(UPLOAD, data=b"", headers=OCTET)
        assert r.status == 400 and "pusty" in (await r.json())["error"]
        r = await client.post(UPLOAD, data=eb.minimal().build(), headers={"Content-Type": "text/plain"})
        assert r.status == 415
        assert not list(cfg.glob("esp-import-upload*"))
    finally:
        await client.close()


async def test_upload_needs_password_and_same_origin(tmp_path):
    client, cfg, _ = await panel(tmp_path, password=None)
    try:
        r = await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        assert r.status == 403 and "hasła" in (await r.json())["error"]
    finally:
        await client.close()
    client, cfg, _ = await panel(tmp_path / "b")
    try:
        r = await client.post(UPLOAD, data=eb.minimal().build(), headers={**OCTET, "Origin": "http://zla.example"})
        assert r.status == 403
        r = await client.post(START, json={"esp_off": True}, headers={"Origin": "http://zla.example"})
        assert r.status == 403
        assert not (cfg / esp_upload.UPLOAD_NAME).exists() and not (cfg / mt.REQUEST_NAME).exists()
    finally:
        await client.close()


@pytest.mark.parametrize("units, host", [
    ("backup=1\nmaintenance=0\nupdate=0\nesp_import=0\n", "disabled"),
    ("backup=1\nmaintenance=1\nupdate=0\n", "outdated"),
    (None, "missing"),
])
async def test_upload_needs_host_support(tmp_path, units, host):
    client, cfg, _ = await panel(tmp_path, units=units)
    try:
        assert (await (await client.get("/api/state")).json())["esp_import"]["host"] == host
        r = await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        assert r.status == 400 and "M2S_HOST_MAINTENANCE" in (await r.json())["error"]
        assert not (cfg / esp_upload.UPLOAD_NAME).exists()
    finally:
        await client.close()


async def test_start_writes_fixed_request_after_checks(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        r = await client.post(START, json={"esp_off": True})
        assert r.status == 400 and "brak wysłanej" in (await r.json())["error"]
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        for payload in ({}, {"esp_off": False}, {"esp_off": "tak"}, {"esp_off": 1}):
            r = await client.post(START, json=payload)
            assert r.status == 400 and "odłączona od zasilania" in (await r.json())["error"]
        assert not (cfg / mt.REQUEST_NAME).exists()
        r = await client.post(START, json={"esp_off": True, "with_wifi": True, "force_empty_check": True})
        assert r.status == 200, await r.text()
        req = read_request(cfg)
        assert set(req) == {"action", "with_wifi", "requested"} and req["action"] == "esp_import" and req["with_wifi"] == "1"
        assert (cfg / esp_upload.UPLOAD_NAME).exists()                 # plik czeka na hosta
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["pending"] and view["busy"]
        r = await client.post(START, json={"esp_off": True})
        assert r.status == 400 and "czeka" in (await r.json())["error"]
        r = await client.post(CANCEL, json={})
        assert r.status == 400 and (cfg / esp_upload.UPLOAD_NAME).exists()
        r = await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        assert r.status == 400                                          # nie podmieniamy pliku czekającego na hosta
    finally:
        await client.close()


@pytest.mark.parametrize("devices, matter, condition", [
    ({"devices": [{"name": "g", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0}]}, True, "brak kanałów"),
    (None, False, "kontroler Matter"),
])
async def test_start_refused_when_not_fresh_install(tmp_path, devices, matter, condition):
    client, cfg, _ = await panel(tmp_path, devices=devices, matter=matter)
    try:
        esp_upload.staged_path(cfg).write_bytes(eb.minimal().build())
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert not view["ready"] and any(not c["ok"] and condition in c["label"] for c in view["conditions"])
        r = await client.post(START, json={"esp_off": True})
        assert r.status == 400 and condition in (await r.json())["error"]
        assert not (cfg / mt.REQUEST_NAME).exists()
    finally:
        await client.close()


async def test_start_revalidates_staged_file(tmp_path):
    """Plik podmieniony po podglądzie (łącznik czyta go jeszcze raz przed zleceniem) - odmowa, plik usunięty."""
    client, cfg, _ = await panel(tmp_path)
    try:
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        esp_upload.staged_path(cfg).write_bytes(eb.minimal().build()[:-1] + b"\x00")
        r = await client.post(START, json={"esp_off": True})
        assert r.status == 400 and "suma kontrolna" in (await r.json())["error"]
        assert not (cfg / mt.REQUEST_NAME).exists() and not esp_upload.staged_path(cfg).exists()
        os.symlink("/etc/hostname", esp_upload.staged_path(cfg))
        r = await client.post(START, json={"esp_off": True})
        assert r.status == 400 and not (cfg / mt.REQUEST_NAME).exists()
    finally:
        await client.close()


async def test_cancel_and_expiry_remove_file(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        r = await client.post(CANCEL, json={})
        assert r.status == 200 and not esp_upload.staged_path(cfg).exists()
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        old = time.time() - esp_upload.STAGED_TTL_SEC - 5
        os.utime(esp_upload.staged_path(cfg), (old, old))
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["staged"] is None and not esp_upload.staged_path(cfg).exists()
    finally:
        await client.close()


async def test_file_does_not_survive_bridge_restart(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
    await client.close()
    assert esp_upload.staged_path(cfg).exists()
    client, cfg, _ = await panel(tmp_path)                             # nowy łącznik
    await client.close()
    assert not esp_upload.staged_path(cfg).exists()
    # ...chyba że czeka na niego zlecenie dla hosta
    esp_upload.staged_path(cfg).write_bytes(b"x")
    mt.write_request(cfg, {"action": "esp_import", "with_wifi": "0"})
    client, cfg, _ = await panel(tmp_path)
    await client.close()
    assert esp_upload.staged_path(cfg).exists()


async def test_result_from_host_shown_in_view(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        (cfg / mt.RESULT_NAME).write_bytes(
            '{"action": "esp_import", "state": "running", "message": "Uruchamiam kontroler Matter i łącznik", '
            f'"archive": "", "started": {int(time.time())}}}\n'.encode())
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["running"] and view["result"]["message"].startswith("Uruchamiam")
        # opis przycięty przez hosta w połowie polskiej litery - wynik nadal czytelny
        (cfg / mt.RESULT_NAME).write_bytes(b'{"action": "esp_import", "state": "error", "message": "b\xc5", "started": 1}\n')
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["result"]["state"] == "error" and not view["running"]
        (cfg / mt.RESULT_NAME).write_text('{"action": "factory", "state": "ok", "message": "x", "started": 1}\n')
        assert (await (await client.get("/api/state")).json())["esp_import"]["result"] is None
    finally:
        await client.close()


def test_mask_server_and_preview_without_secrets():
    assert esp_import.mask_server("svr12.supla.org") == "s***.supla.org"
    assert esp_import.mask_server("localhost") == "***"
    plan = esp_upload.plan_for(eb.minimal().build(), None)
    preview = esp_upload.preview(plan)
    assert preview["ok"] and preview["stats"]["nodes"] == 1 and preview["stats"]["thread_channel"] == 15
    assert not any(s in repr(preview) for s in SECRETS)
    assert esp_upload.preview(esp_upload.plan_for(b"x", None))["stats"] == {}


async def test_network_only_keeps_preview_mode_until_confirmation(tmp_path):
    client, cfg, _ = await panel(tmp_path, units=UNITS_ON.replace("esp_import=1", "esp_import=2"))
    try:
        backup = eb.full()
        backup.firmware = "0.1.40"
        r = await client.post(UPLOAD + "?network_only=1", data=backup.build(), headers=OCTET)
        assert r.status == 200
        preview = (await r.json())["preview"]
        assert preview["ok"] and preview["network_only"]
        assert preview["known_firmware"] == preview["firmware"] == "0.1.40"
        assert preview["stats"]["channels"] == 0 and preview["stats"]["nodes"] > 0
        assert not preview["stats"]["supla_mail"] and not preview["stats"]["supla_server"]
        view = (await (await client.get("/api/state")).json())["esp_import"]
        assert view["network_only_supported"] and view["staged"]["preview"] == preview
        for fields in ({}, {"network_only": False}, {"network_only": 1},
                       {"network_only": True, "with_wifi": True}):
            r = await client.post(START, json={"esp_off": True, **fields})
            assert r.status == 400 and not (cfg / mt.REQUEST_NAME).exists()
        r = await client.post(START, json={"esp_off": True, "network_only": True})
        assert r.status == 200, await r.text()
        req = read_request(cfg)
        assert req["action"] == "esp_import" and req["with_wifi"] == "0" and req["network_only"] == "1"
    finally:
        await client.close()


async def test_network_only_cannot_fall_back_to_full_import(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        assert not (await (await client.get("/api/state")).json())["esp_import"]["network_only_supported"]
        for query in ("network_only=1", "network_only=true", "network_only=0&network_only=1"):
            r = await client.post(UPLOAD + "?" + query, data=eb.minimal().build(), headers=OCTET)
            assert r.status == 400 and not esp_upload.staged_path(cfg).exists()
        await client.post(UPLOAD, data=eb.minimal().build(), headers=OCTET)
        r = await client.post(START, json={"esp_off": True, "network_only": True})
        assert r.status == 400 and not (cfg / mt.REQUEST_NAME).exists()
    finally:
        await client.close()


def test_network_only_cli(tmp_path, capsys):
    from m2s_bridge import cli

    backup = tmp_path / "source.m2s"
    backup.write_bytes(eb.full().build())
    target = tmp_path / "target"
    args = ["import-esp", str(backup), "--network-only", "--output-root", str(target)]
    assert cli.main([*args, "--dry-run"]) == 0 and not target.exists()
    target.mkdir()
    assert cli.main(args) == 0
    assert (target / "data/matter/chip.json").exists()
    assert (target / "data/otbr/dataset-active.txt").exists()
    assert not (target / "config/supla").exists() and not (target / "data/supla").exists()
    assert "M2S_IMPORT_NETWORK_ONLY=1" in (target / "data/esp-import/import.env").read_text()
    out = capsys.readouterr().out
    assert not any(secret in out for secret in SECRETS)

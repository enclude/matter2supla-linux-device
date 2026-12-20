# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import asyncio
import base64

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge.config import ConfigError, WebConfig, load_config, parse_config, save_config
from m2s_bridge.manager import Manager
from m2s_bridge.web import LoginLimiter, check_web_security, create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt


async def make(tmp_path, password=PANEL_PASSWORD, auto_add=True):
    manager = Manager(
        parse_config({"auto_add": auto_add}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m"
    )
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient(result={"node_id": 9})
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    await manager.auto_add()
    headers = PANEL_AUTH if password == PANEL_PASSWORD else None
    client = TestClient(TestServer(create_app(manager, password)), headers=headers)
    await client.start_server()
    return manager, client


async def test_page_and_state(tmp_path):
    manager, client = await make(tmp_path)
    try:
        page = await client.get("/")
        assert page.status == 200 and "Matter2Supla" in await page.text()
        state = await (await client.get("/api/state")).json()
        assert state["devices"][0]["name"] == "grillplats_1"
        assert state["devices"][0]["state"] == "off"
        assert state["matter_connected"] and state["mqtt_connected"]
    finally:
        await client.close()


async def test_command_and_caption(tmp_path):
    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/devices/grillplats_1/command", json={"command": "on"})
        assert r.status == 200
        assert manager.matter_client.calls[-1] == ("device_command", (1, 1, 6, "On"))
        r = await client.post("/api/devices/grillplats_1/caption", json={"caption": "Biurko"})
        assert r.status == 200 and manager.config.devices[0].caption == "Biurko"
        r = await client.post("/api/devices/brak/command", json={"command": "on"})
        assert r.status == 400 and "brak" in (await r.json())["error"]
    finally:
        await client.close()


async def test_manual_add_and_commission(tmp_path):
    manager, client = await make(tmp_path, auto_add=False)
    try:
        r = await client.post("/api/devices", json={"node_id": "1", "endpoint": 1})
        assert (await r.json())["supla_channel"] == 0
        r = await client.post("/api/devices", json={"node_id": "abc", "endpoint": 1})
        assert r.status == 400
        r = await client.post("/api/commission", json={"code": "MT:XYZ", "network_only": True})
        assert r.status == 200
        await manager._commission_task
        assert manager.matter_client.calls[-1] == ("commission_with_code", {"code": "MT:XYZ", "network_only": True})
        r = await client.post("/api/commission", json={"code": ""})
        assert r.status == 400
        r = await client.post("/api/thread-dataset", json={"dataset": "zz"})
        assert r.status == 400
    finally:
        await client.close()


async def test_cross_site_and_non_json_posts_are_rejected(tmp_path):
    manager, client = await make(tmp_path)
    try:
        calls = len(manager.matter_client.calls)
        r = await client.post(
            "/api/devices/grillplats_1/command", json={"command": "on"}, headers={"Origin": "http://evil.example"}
        )
        assert r.status == 403
        r = await client.post("/api/devices/grillplats_1/command", data={"command": "on"})
        assert r.status == 415
        assert len(manager.matter_client.calls) == calls
    finally:
        await client.close()


async def test_login_form_instead_of_browser_popup(tmp_path):
    manager, client = await make(tmp_path, password="tajne")
    try:
        r = await client.get("/api/state")
        assert r.status == 401 and "WWW-Authenticate" not in r.headers  # bez wyskakującego okienka
        r = await client.get("/", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/login"
        page = await client.get("/login")
        assert page.status == 200 and 'name="password"' in await page.text()
        r = await client.post("/api/devices/grillplats_1/command", json={"command": "on"})
        assert r.status == 401

        r = await client.post("/login", data={"password": "zle"}, allow_redirects=False)
        assert r.status == 401 and "Nieprawidłowe hasło" in await r.text()
        assert (await client.get("/api/state")).status == 401

        r = await client.post("/login", data={"password": "tajne"}, allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/"
        cookie = r.cookies["m2s_session"]
        assert cookie["httponly"] and cookie["samesite"] == "Strict"
        state = await client.get("/api/state")
        assert state.status == 200 and (await state.json())["auth"] is True
        assert (await client.get("/")).status == 200

        r = await client.post("/login", data={"password": "tajne"}, headers={"Origin": "http://evil.example"})
        assert r.status == 403

        assert (await client.post("/api/logout", json={})).status == 200
        assert (await client.get("/api/state")).status == 401
        # skrypty mogą nadal użyć nagłówka Basic
        good = {"Authorization": "Basic " + base64.b64encode(b"admin:tajne").decode()}
        assert (await client.get("/api/state", headers=good)).status == 200
    finally:
        await client.close()


async def test_no_login_without_password(tmp_path):
    manager, client = await make(tmp_path, password=None)
    try:
        r = await client.get("/login", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/"
        assert (await (await client.get("/api/state")).json())["auth"] is False
    finally:
        await client.close()


def test_network_binding_requires_password():
    check_web_security(WebConfig(host="127.0.0.1"), None)
    check_web_security(WebConfig(host="0.0.0.0", enabled=False), None)
    check_web_security(WebConfig(host="0.0.0.0"), "haslo")
    with pytest.raises(ConfigError):
        check_web_security(WebConfig(host="0.0.0.0"), None)


async def test_diagnostics_download(tmp_path):
    manager, client = await make(tmp_path)
    try:
        r = await client.get("/api/nodes/1/diagnostics")
        assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
        assert (await r.json())["summary"]["product"] == "GRILLPLATS"
        assert (await client.get("/api/nodes/77/diagnostics")).status == 400
    finally:
        await client.close()


async def test_qr_photo_upload(tmp_path):
    from test_qr import CODE, qr_photo

    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/qr", data=qr_photo(CODE), headers={"Content-Type": "image/jpeg"})
        assert r.status == 200 and (await r.json()) == {"code": CODE}
        r = await client.post("/api/qr", data=b"nie obraz", headers={"Content-Type": "image/jpeg"})
        assert r.status == 400 and "zdjęcia" in (await r.json())["error"]
        # zdjęcie przyjmuje tylko /api/qr
        r = await client.post("/api/commission", data=b"x", headers={"Content-Type": "image/jpeg"})
        assert r.status == 415
        # R4 L12: za duże zdjęcie odrzucone przed odczytem treści
        from m2s_bridge.qr import PHOTO_MAX_BYTES
        r = await client.post("/api/qr", data=b"\xff" * (PHOTO_MAX_BYTES + 1), headers={"Content-Type": "image/jpeg"})
        assert r.status == 413
    finally:
        await client.close()


async def test_qr_live_frame_endpoint(tmp_path, caplog):
    from test_qr import CODE, qr_photo

    caplog.set_level("DEBUG")
    manager, client = await make(tmp_path)
    try:
        frame = qr_photo(CODE, canvas=(1000, 750))
        r = await client.post("/api/qr/frame", data=frame, headers={"Content-Type": "image/jpeg"})
        assert r.status == 200 and (await r.json()) == {"code": CODE, "other": False}
        # zaraz kolejna klatka z tej samej sesji: za często
        r = await client.post("/api/qr/frame", data=frame, headers={"Content-Type": "image/jpeg"})
        assert r.status == 429 and (await r.json())["busy"] is True
        await asyncio.sleep(0.25)
        r = await client.post("/api/qr/frame", data=qr_photo("https://www.ikea.com/", canvas=(1000, 750)),
                              headers={"Content-Type": "image/jpeg"})
        assert (await r.json()) == {"code": None, "other": True}
        await asyncio.sleep(0.25)
        r = await client.post("/api/qr/frame", data=b"nie obraz", headers={"Content-Type": "image/jpeg"})
        assert r.status == 400 and "klatki" in (await r.json())["error"]
        await asyncio.sleep(0.25)
        r = await client.post("/api/qr/frame", data=b"x" * 1_600_000, headers={"Content-Type": "image/jpeg"})
        assert r.status == 413
        r = await client.post("/api/qr/frame", data=b"{}", headers={"Content-Type": "application/json"})
        assert r.status in (400, 415)
        assert CODE not in caplog.text   # kod parowania nie trafia do dziennika
    finally:
        await client.close()


async def test_qr_live_frame_requires_login(tmp_path):
    from test_qr import CODE, qr_photo

    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/qr/frame", data=qr_photo(CODE, canvas=(1000, 750)),
                              headers={"Content-Type": "image/jpeg", "Authorization": ""})
        assert r.status == 401
    finally:
        await client.close()


async def test_qr_check_endpoint(tmp_path):
    from test_qr import CODE

    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/qr/check", json={"text": CODE})
        assert r.status == 200 and (await r.json()) == {"code": CODE, "other": False}
        r = await client.post("/api/qr/check", json={"text": "MT:ABC"})
        assert (await r.json()) == {"code": None, "other": True}
        r = await client.post("/api/qr/check", json={"text": "x" * 2000})
        assert (await r.json()) == {"code": None, "other": True}
        r = await client.post("/api/qr/check", json={"text": 5})
        assert (await r.json())["code"] is None
    finally:
        await client.close()


async def test_supla_account_endpoint(tmp_path):
    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/supla", json={"server": "svr5.supla.org", "mail": "ja@example.org"})
        assert r.status == 200
        state = await (await client.get("/api/state")).json()
        assert state["supla"] == {"server": "svr5.supla.org", "mail": "ja@example.org"}
        r = await client.post("/api/supla", json={"mail": "ja@example.org"})
        assert r.status == 200 and manager.supla_error is None
        state = await (await client.get("/api/state")).json()
        assert state["supla"] == {"server": "", "mail": "ja@example.org"}
        assert "server: ''" in (tmp_path / "supla.yaml").read_text()
        r = await client.post("/api/supla", json={"server": "zły adres", "mail": "ja@example.org"})
        assert r.status == 400
    finally:
        await client.close()


async def test_backups_list_and_download(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "m2s-backup-20261126-033000.tar.gz").write_bytes(b"nowsza")
    (backups / "m2s-backup-20261125-033000.tar.gz").write_bytes(b"starsza")
    (backups / "m2s-backup-20261126-033000.tar.gz.tmp").write_bytes(b"w trakcie")
    (backups / "sekret.txt").write_text("nie do pobrania")
    manager, _ = await make(tmp_path)
    await _.close()
    client = TestClient(TestServer(create_app(manager, "tajne", backups)))
    await client.start_server()
    try:
        assert (await client.get("/api/backups/m2s-backup-20261126-033000.tar.gz")).status == 401
        auth = {"Authorization": "Basic " + base64.b64encode(b"a:tajne").decode()}
        state = await (await client.get("/api/state", headers=auth)).json()
        assert [b["name"] for b in state["backups"]] == [
            "m2s-backup-20261126-033000.tar.gz",
            "m2s-backup-20261125-033000.tar.gz",
        ]
        r = await client.get("/api/backups/m2s-backup-20261126-033000.tar.gz", headers=auth)
        assert r.status == 200 and await r.read() == b"nowsza"
        assert "attachment" in r.headers["Content-Disposition"]
        for bad in ("sekret.txt", "m2s-backup-20261126-033000.tar.gz.tmp", "..%2Fdevices.yaml", "m2s-backup-20990101-000000.tar.gz"):
            assert (await client.get(f"/api/backups/{bad}", headers=auth)).status == 404
    finally:
        await client.close()


async def test_light_endpoint(tmp_path):
    from test_light import bulb_node

    manager = Manager(
        parse_config({"lights_as_channels": False}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m"
    )
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [bulb_node()])
    await manager.auto_add()
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        name = (await (await client.get("/api/state")).json())["candidates"][0]["control"]["name"]
        r = await client.post(f"/api/devices/{name}/light", json={"temperature": 100})
        assert r.status == 200
        assert manager.matter_client.calls[-1][1][2:4] == (768, "MoveToColorTemperature")
        r = await client.post(f"/api/devices/{name}/light", json={"brightness": "jasno"})
        assert r.status == 400
        r = await client.post(f"/api/devices/{name}/command", json={"command": "off"})
        assert r.status == 200 and manager.matter_client.calls[-1][1][2:4] == (6, "Off")
    finally:
        await client.close()


async def test_state_reports_version(tmp_path, monkeypatch):
    monkeypatch.setenv("M2S_BUILD_VERSION", "0.2.0")
    monkeypatch.setenv("M2S_BUILD_REVISION", "0123456789abcdef")
    manager, client = await make(tmp_path)
    try:
        state = await (await client.get("/api/state")).json()
        assert state["version"] == {
            "current": "0.2.0",
            "revision": "0123456789abcdef",
            "latest": None,
            "update_available": False,
            "url": None,
        }
        manager.updates.latest = "0.3.0"
        manager.updates.release_url = "https://github.com/enclude/matter2supla-linux-device/releases/tag/v0.3.0"
        version = (await (await client.get("/api/state")).json())["version"]
        assert version["update_available"] is True and version["latest"] == "0.3.0"
        assert version["url"].endswith("/v0.3.0")
        page = await (await client.get("/")).text()
        assert "update-notice" in page and "sudo ./host/update.sh" in page
    finally:
        await client.close()


def test_sessions_survive_restart_and_follow_password(tmp_path, monkeypatch):
    from m2s_bridge import web as web_module
    from m2s_bridge.web import SessionStore

    path = tmp_path / "web-sessions.json"
    store = SessionStore("tajne", path)
    token = store.create()
    assert store.valid(token) and not store.valid("inny") and not store.valid("")
    assert token not in path.read_text(encoding="utf-8")  # w pliku tylko skrót

    assert SessionStore("tajne", path).valid(token)  # po restarcie łącznika
    assert not SessionStore("nowe-haslo", path).valid(token)  # zmiana hasła unieważnia sesje

    # przedłużanie: nie częściej niż raz na dobę
    assert store.renew(token) is False
    real_time = web_module.time.time
    monkeypatch.setattr(web_module.time, "time", lambda: real_time() + 2 * 24 * 3600)
    assert store.renew(token) is True and store.renew(token) is False
    monkeypatch.setattr(web_module.time, "time", lambda: real_time() + 181 * 24 * 3600)
    assert store.valid(token)  # przedłużona o 180 dni od dnia odnowienia
    monkeypatch.setattr(web_module.time, "time", lambda: real_time() + 183 * 24 * 3600)
    assert not store.valid(token) and store.renew(token) is False
    monkeypatch.setattr(web_module.time, "time", real_time)

    store.remove(token)
    assert not SessionStore("tajne", path).valid(token)

    path.write_text("to nie jest JSON", encoding="utf-8")
    broken = SessionStore("tajne", path)  # uszkodzony plik: po prostu ponowne logowanie
    assert broken.valid(broken.create())


async def test_unwritable_config_gives_readable_error(tmp_path, monkeypatch):
    # Katalog konfiguracji bez prawa zapisu: panel ma podać przyczynę, a nie gołe „błąd 500”.
    manager, client = await make(tmp_path)

    def fail(*args, **kwargs):
        raise PermissionError(13, "Permission denied", "/config/devices.yaml.tmp")

    monkeypatch.setattr("m2s_bridge.manager.save_config", fail)
    response = await client.post("/api/groups", json={"caption": "Salon", "members": []})
    assert response.status == 500
    assert "devices.yaml" in (await response.json())["error"]
    assert manager.groups() == []
    await client.close()


async def test_logs_endpoint(tmp_path, monkeypatch):
    import logging

    from m2s_bridge import logs

    logs.install("%(levelname)s %(name)s: %(message)s")
    manager, client = await make(tmp_path)
    logging.getLogger("m2s_bridge.test").warning("kod MT:Y.K9042C00KA0648G00 i klucz %s", "ab" * 40)
    data = await (await client.get("/api/logs?source=bridge&lines=5")).json()
    assert data["available"] and "MT:(ukryty)" in data["lines"][-1]
    assert "MT:Y" not in data["lines"][-1] and "abababababab…" in data["lines"][-1]

    # dziennik kontrolera: brak pliku -> podpowiedź, plik -> koniec pliku bez kodów sterujących terminala
    monkeypatch.setenv("M2S_MATTER_LOG", str(tmp_path / "matter.log"))
    data = await (await client.get("/api/logs?source=matter")).json()
    assert data["available"] is False and "LOG_FILE" in data["hint"]
    (tmp_path / "matter.log").write_text(
        "\n".join(f"\x1b[2K2026-11-26 20:0{i % 10}:00 INFO krok {i}" for i in range(50)) + "\n", encoding="utf-8"
    )
    data = await (await client.get("/api/logs?source=matter&lines=3")).json()
    assert data["lines"] == [f"2026-11-26 20:0{i % 10}:00 INFO krok {i}" for i in (47, 48, 49)]
    assert (await client.get("/api/logs?source=inne")).status == 400
    await client.close()


async def test_cloud_link_removed(tmp_path):
    """Odnośnik do kanału w SUPLA Cloud usunięty z panelu: brak API i pola w stanie, stary klucz pliku jest pomijany."""
    manager, client = await make(tmp_path)
    plug = manager.config.devices[0].name
    assert (await client.post(f"/api/devices/{plug}/cloud-id", json={"id": "12345"})).status in (404, 405)
    assert "cloud_id" not in (await (await client.get("/api/state")).json())["devices"][0]
    raw = yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))
    raw["devices"][0]["cloud_id"] = 12345  # plik ze starszej wersji
    (tmp_path / "devices.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    config = load_config(tmp_path / "devices.yaml")
    save_config(config, tmp_path / "devices.yaml")
    assert "cloud_id" not in (tmp_path / "devices.yaml").read_text(encoding="utf-8")
    await client.close()


async def test_manual_backup_request(tmp_path):
    import os
    import time

    manager = Manager(parse_config({}), tmp_path / "config" / "devices.yaml", tmp_path / "config" / "supla.yaml", "s", "m")
    (tmp_path / "config").mkdir()
    backups = tmp_path / "backups"
    backups.mkdir()
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD, backups)), headers=PANEL_AUTH)
    await client.start_server()
    state = (await (await client.get("/api/state")).json())["backup_request"]
    assert state == {"supported": True, "pending": False, "stale": False, "last_result": None}

    assert (await client.post("/api/backups", json={})).status == 200
    request = tmp_path / "config" / "backup-request"
    assert request.exists()  # zlecenie dla hosta; samą kopię robi host/backup.sh
    assert (await (await client.get("/api/state")).json())["backup_request"]["pending"] is True
    assert (await client.post("/api/backups", json={})).status == 400  # już w toku

    # host skończył: zlecenie zdjęte, wynik zapisany, kopia ręczna na liście z datą wygaśnięcia
    request.unlink()
    (tmp_path / "config" / "backup-result").write_text("success\n")
    (backups / "m2s-manual-20261126-210000.tar.gz").write_bytes(b"x" * 10)
    (backups / "m2s-backup-20261126-033000.tar.gz").write_bytes(b"x" * 10)
    old = time.time() - 3600
    os.utime(backups / "m2s-backup-20261126-033000.tar.gz", (old, old))
    data = await (await client.get("/api/state")).json()
    assert data["backup_request"] == {"supported": True, "pending": False, "stale": False, "last_result": "success"}
    manual, scheduled = data["backups"]
    assert manual["manual"] is True and manual["expires"] == manual["time"] + 3 * 86400
    assert "manual" not in scheduled
    # kolejność z nazwy pliku, nie z czasu zapisu: dwie kopie zapisane w tej samej sekundzie
    (backups / "m2s-manual-20261126-205900.tar.gz").write_bytes(b"x")
    os.utime(backups / "m2s-manual-20261126-205900.tar.gz", (manual["time"], manual["time"]))
    names = [b["name"] for b in (await (await client.get("/api/state")).json())["backups"]]
    assert names == sorted(names, key=lambda n: n.split("-", 2)[2], reverse=True) and names[0].endswith("210000.tar.gz")
    (backups / "m2s-manual-20261126-205900.tar.gz").unlink()
    assert (await client.get("/api/backups/m2s-manual-20261126-210000.tar.gz")).status == 200   # z hasłem
    assert (await client.post("/api/backups", json={})).status == 400  # dopiero co była kopia

    # zlecenie, którego host nie podjął (brak jednostki systemd): po 2 minutach można zlecić ponownie
    os.utime(backups / "m2s-manual-20261126-210000.tar.gz", (old, old))
    # LOW: nieudana kopia (wynik bez nowego pliku) też liczy się do odstępu - bez kolejnych kopii co chwilę
    assert (await client.post("/api/backups", json={})).status == 400
    os.utime(tmp_path / "config" / "backup-result", (old, old))
    assert (await client.post("/api/backups", json={})).status == 200
    os.utime(request, (old, old))
    assert (await (await client.get("/api/state")).json())["backup_request"]["stale"] is True
    assert (await client.post("/api/backups", json={})).status == 200
    await client.close()


async def test_device_updates_endpoints(tmp_path):
    offer = {"software_version": 20, "software_version_string": "2.0", "update_source": "main-net-dcl"}
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient(result=offer)
    node = make_node(on=False)
    node["attributes"].update({"0/40/9": 10, "0/40/10": "1.0", "0/42/2": 1})
    await manager.core.matter_connected(manager.matter_client, [node])
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        data = await (await client.get("/api/device-updates")).json()
        assert data["devices"][0]["version"] == "1.0" and data["devices"][0]["supported"] is True
        r = await client.post("/api/device-updates/check", json={"node_id": "1"})
        assert r.status == 200 and (await r.json())["devices"][0]["offer"]["version_string"] == "2.0"
        assert manager.matter_client.calls[-1] == ("check_node_update", {"node_id": 1})
        state = await (await client.get("/api/state")).json()
        assert state["device_updates"] == {"available_count": 1, "job": None}
        # bez potwierdzenia nic nie rusza
        r = await client.post("/api/device-updates/1/start", json={})
        assert r.status == 400 and not any(c[0] == "update_node" for c in manager.matter_client.calls)
        assert (await client.post("/api/device-updates/x/start", json={"confirm": True})).status == 400
        r = await client.post("/api/device-updates/1/start", json={"confirm": True})
        assert r.status == 200
        assert manager.matter_client.calls[-1] == ("update_node", {"node_id": 1, "software_version": 20})
        assert (await r.json())["job"]["target_string"] == "2.0"
        r = await client.post("/api/device-updates/1/start", json={"confirm": True})
        assert r.status == 400 and "naraz" in (await r.json())["error"]
        assert (await client.post("/api/device-updates/forget", json={})).status == 200
        assert (await client.post("/api/device-updates/forget", json={})).status == 400
    finally:
        await client.close()


def test_login_limiter_backoff_and_global_limit():
    now = [1000.0]
    limiter = LoginLimiter(clock=lambda: now[0])
    for _ in range(LoginLimiter.FREE - 1):
        limiter.failure("192.0.2.1")
    assert limiter.retry_after("192.0.2.1") == 0
    limiter.failure("192.0.2.1")
    assert limiter.retry_after("192.0.2.1") == LoginLimiter.BASE_SEC
    assert limiter.retry_after("192.0.2.2") == 0                       # inny adres może próbować
    now[0] += LoginLimiter.BASE_SEC
    limiter.failure("192.0.2.1")                                       # kolejna nieudana: dwa razy dłużej
    assert limiter.retry_after("192.0.2.1") == 2 * LoginLimiter.BASE_SEC
    for _ in range(20):
        limiter.failure("192.0.2.1")
    assert limiter.retry_after("192.0.2.1") == LoginLimiter.MAX_SEC
    limiter.success("192.0.2.1")
    assert limiter.retry_after("192.0.2.1") == 0
    # wiele adresów: limit wspólny spowalnia (próby po jednej), ale nie blokuje nowego adresu na stałe
    fresh = LoginLimiter(clock=lambda: now[0])
    for i in range(LoginLimiter.GLOBAL_LIMIT + 1):
        fresh.failure(f"10.0.{i // 250}.{i % 250}")
    assert fresh.overloaded() and fresh.retry_after("198.51.100.7") == 0
    # pamięć ograniczona
    many = LoginLimiter(clock=lambda: now[0])
    for i in range(LoginLimiter.MAX_ADDRESSES + 50):
        many.failure(f"a{i}")
        now[0] += 0.001
    assert len(many._by_address) <= LoginLimiter.MAX_ADDRESSES


async def test_login_attempts_are_limited(tmp_path):
    """L8: po kilku nieudanych próbach logowanie z tego adresu jest wstrzymane - także poprawnym hasłem,
    także przez nagłówek Basic; X-Forwarded-For nie zmienia adresu."""
    manager, client = await make(tmp_path, password="tajne")
    try:
        bad = {"Authorization": "Basic " + base64.b64encode(b"admin:zle").decode()}
        good = {"Authorization": "Basic " + base64.b64encode(b"admin:tajne").decode()}
        assert (await client.get("/api/state", headers=good)).status == 200
        for i in range(LoginLimiter.FREE - 1):
            assert (await client.get("/api/state", headers={**bad, "X-Forwarded-For": f"203.0.113.{i}"})).status == 401
        r = await client.post("/login", data={"password": "zle"}, allow_redirects=False)
        assert r.status == 401
        r = await client.get("/api/state", headers=good)
        assert r.status == 429 and int(r.headers["Retry-After"]) > 0
        r = await client.post("/login", data={"password": "tajne"}, headers={"X-Forwarded-For": "198.51.100.1"},
                              allow_redirects=False)
        assert r.status == 429 and "Za dużo nieudanych prób" in await r.text()
        assert "m2s_session" not in r.cookies
    finally:
        await client.close()


def test_login_limiter_survives_100k_attempts_and_ipv6_rotation():
    """M2: 2**n przepełniał float od ok. 1029. próby (od tej chwili brak limitu); adresy z jednej sieci /64
    dostawały osobne limity; limit globalny nie może odciąć właściciela."""
    now = [1000.0]
    limiter = LoginLimiter(clock=lambda: now[0])
    for i in range(100_000):
        limiter.attempt("192.0.2.1")
        if i >= LoginLimiter.FREE:
            assert limiter.retry_after("192.0.2.1") > 0
        now[0] += 0.01
    assert limiter.retry_after("192.0.2.1") == pytest.approx(LoginLimiter.MAX_SEC, abs=0.1)
    for i in range(LoginLimiter.FREE + 1):
        limiter.failure(f"2001:db8:1:2::{i:x}")                           # inny adres w tej samej /64
    assert limiter.retry_after("2001:db8:1:2:ffff::1") > 0 and limiter.retry_after("2001:db8:1:3::1") == 0
    assert limiter.retry_after("::ffff:192.0.2.1") > 0                    # IPv4 zapisany jako IPv6
    assert len(limiter._recent) <= 10 * LoginLimiter.GLOBAL_LIMIT + 1   # pamięć ograniczona


async def test_login_attempt_counted_before_body(tmp_path):
    """M2: próba liczy się przed odczytem treści - połączenia zerwane po nagłówkach nie omijają limitu."""
    manager = Manager(parse_config({}), None, None, "s", "m")
    client = TestClient(TestServer(create_app(manager, "tajne")))
    await client.start_server()
    try:
        for _ in range(LoginLimiter.FREE):
            reader, writer = await asyncio.open_connection(client.host, client.port)
            writer.write(b"POST /login HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: 999\r\n\r\npassword=")
            await writer.drain()
            await asyncio.sleep(0.05)
            writer.close()
        await asyncio.sleep(0.1)
        r = await client.post("/login", data={"password": "tajne"}, allow_redirects=False)
        assert r.status == 429
    finally:
        await client.close()


@pytest.mark.parametrize("host,status", [("127.0.0.1:8099", 200), ("[::1]:8099", 200), ("localhost:8099", 200),
                                         ("192.0.2.10", 200), ("panel.example:8099", 200),
                                         ("atak.example:8099", 421), ("rebind.attacker.test", 421)])
async def test_host_allow_list(tmp_path, monkeypatch, host, status):
    """M3: DNS rebinding - obca nazwa wskazująca na ten host nie dostaje żadnej trasy panelu."""
    monkeypatch.setenv("M2S_WEB_HOSTS", "panel.example")
    manager = Manager(parse_config({}), None, None, "s", "m")
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        for path in ("/api/state", "/login", "/"):
            r = await client.get(path, headers={"Host": host}, allow_redirects=False)
            assert (r.status == 421) == (status == 421), (path, r.status)
    finally:
        await client.close()


async def test_sensitive_actions_need_password(tmp_path):
    """M3: bez hasła panelu odtwarzanie, wysyłanie kopii, stan początkowy i pobieranie kopii są odrzucane."""
    manager = Manager(parse_config({}), tmp_path / "config" / "devices.yaml", tmp_path / "config" / "supla.yaml", "s", "m")
    (tmp_path / "config").mkdir()
    client = TestClient(TestServer(create_app(manager, None, tmp_path)))
    await client.start_server()
    try:
        for method, path in (("post", "/api/maintenance/restore"), ("post", "/api/maintenance/factory"),
                             ("post", "/api/maintenance/upload"), ("get", "/api/backups/m2s-backup-20261126-033000.tar.gz")):
            r = await getattr(client, method)(path, json={}) if method == "post" else await client.get(path)
            assert r.status == 403 and "hasła" in (await r.json())["error"], path
    finally:
        await client.close()


async def test_without_password_panel_is_read_only_until_first_password_set_locally(tmp_path):
    """LOW: bez hasła każde konto na tym urządzeniu mogło zmienić serwer SUPLA (wysyła tam GUID i AuthKey), tożsamość,
    Wi-Fi, sieć Thread, pudełka radiowe i zlecić kopię roota. Teraz bez hasła tylko podgląd; pierwsze hasło ustawia
    się z pętli zwrotnej (nie przez pośrednika), potem obowiązuje logowanie."""
    config = tmp_path / "config"
    config.mkdir()
    manager = Manager(parse_config({}), config / "devices.yaml", config / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    client = TestClient(TestServer(create_app(manager, None, tmp_path, config / "web-sessions.json")))
    await client.start_server()
    try:
        state = await (await client.get("/api/state")).json()
        assert state["auth"] is False and state["auth_setup"] is True
        for path, payload in (("/api/supla", {"server": "zly.example", "email": "a@b.c"}), ("/api/backups", {}),
                              ("/api/wifi", {"ssid": "x", "password": "y" * 8}), ("/api/radios/aabbccddeeff/release", {})):
            r = await client.post(path, json=payload)
            assert r.status == 403 and (await r.json())["setup"] is True, path
        assert not (config / "backup-request").exists()
        # przez pośrednika na tym samym hoście (nagłówki) - nie
        r = await client.post("/api/panel-password", json={"password": "dlugie-haslo-1"},
                              headers={"X-Forwarded-For": "192.0.2.7"})
        assert r.status == 403 and not (config / "web-password.json").exists()
        assert (await client.post("/api/panel-password", json={"password": "krotkie"})).status == 400
        r = await client.post("/api/panel-password", json={"password": "dlugie-haslo-1"})
        assert r.status == 200 and "m2s_session" in {c.key for c in client.session.cookie_jar}
        stored = (config / "web-password.json").read_text()
        assert "dlugie-haslo-1" not in stored and oct((config / "web-password.json").stat().st_mode & 0o777) == "0o600"
        assert (await client.post("/api/panel-password", json={"password": "inne-haslo-22"})).status == 409
        assert (await client.post("/api/backups", json={})).status == 200     # zalogowany przez ustawienie hasła
        client.session.cookie_jar.clear()
        assert (await client.get("/api/state")).status == 401
        bad = {"Authorization": "Basic " + base64.b64encode(b"admin:zle-haslo").decode()}
        assert (await client.get("/api/state", headers=bad)).status == 401
        good = {"Authorization": "Basic " + base64.b64encode(b"admin:dlugie-haslo-1").decode()}
        assert (await client.get("/api/state", headers=good)).status == 200
    finally:
        await client.close()
    # po restarcie łącznika hasło z pliku nadal obowiązuje
    again = TestClient(TestServer(create_app(manager, None, tmp_path, config / "web-sessions.json")))
    await again.start_server()
    try:
        assert (await again.get("/api/state")).status == 401
    finally:
        await again.close()


async def test_login_queue_under_overload_is_bounded(monkeypatch):
    """MEDIUM-3: przy przeciążeniu jeden adres nie ustawia w kolejce dowolnie wielu prób, z których każda omijałaby
    jego blokadę; kolejka ma limit, a reszta dostaje od razu 429."""
    now = [1000.0]
    limiter = LoginLimiter(clock=lambda: now[0])
    monkeypatch.setattr(LoginLimiter, "GLOBAL_DELAY_SEC", 0.05)
    for i in range(LoginLimiter.GLOBAL_LIMIT + 1):
        limiter.failure(f"10.1.{i // 250}.{i % 250}")
    assert limiter.overloaded()

    async def one(address):
        limiter.attempt(address)
        return await limiter.throttle(address)

    same = await asyncio.gather(*(one("192.0.2.50") for _ in range(20)))
    assert same.count(True) <= 1                                        # jeden adres - jedna próba w kolejce
    many = await asyncio.gather(*(one(f"198.51.100.{i}") for i in range(20)))
    assert many.count(True) <= LoginLimiter.MAX_WAITING
    assert limiter.retry_after("192.0.2.50") > 0                        # odrzucone próby też się liczą
    assert not limiter._waiting


async def test_device_settings_endpoints(tmp_path, matter_server):
    """Ustawienia w urządzeniu przez panel, z prawdziwym klientem WebSocket i atrapą kontrolera."""
    from m2s_bridge.matter_client import MatterClient

    matter_server.nodes[0]["attributes"]["1/6/16387"] = None
    manager, client = await make(tmp_path)
    matter = MatterClient(matter_server.url)
    await matter.connect()
    try:
        manager.matter_client = matter
        await manager.core.matter_connected(matter, await matter.start_listening())
        state = await (await client.get("/api/state")).json()
        assert state["devices"][0]["settings"] == {"startup_onoff": {"value": "previous"}}
        r = await client.post("/api/devices/grillplats_1/settings", json={"key": "startup_onoff", "value": "on"})
        data = await r.json()
        assert r.status == 200 and data["ok"] and "potwierdzone" in data["message"]
        assert matter_server.nodes[0]["attributes"]["1/6/16387"] == 1
        r = await client.post("/api/devices/grillplats_1/startup", json={"mode": "toggle"})
        assert r.status == 200 and matter_server.nodes[0]["attributes"]["1/6/16387"] == 2
        matter_server.write_status["1/6/16387"] = 0x87
        r = await client.post("/api/devices/grillplats_1/settings", json={"key": "startup_onoff", "value": "off"})
        assert r.status == 400 and "CONSTRAINT_ERROR" in (await r.json())["error"]
        r = await client.post("/api/devices/grillplats_1/settings", json={"key": "startup_level", "value": 50})
        assert r.status == 400 and "nie ma tego ustawienia" in (await r.json())["error"]
        r = await client.post("/api/devices/grillplats_1/settings/read", json={})
        assert r.status == 200 and "przełącz" in (await r.json())["message"]
        r = await client.post("/api/devices/grillplats_1/transition", json={"seconds": 1})
        assert r.status == 400 and "światła" in (await r.json())["error"]
        r = await client.post("/api/nodes/1/zigbee-reconfigure", json={})
        assert r.status == 400 and "Zigbee" in (await r.json())["error"]
    finally:
        await matter.close()
        await client.close()


async def test_device_settings_need_password(tmp_path):
    manager, client = await make(tmp_path, password=None)
    try:
        r = await client.post("/api/devices/grillplats_1/settings", json={"key": "startup_onoff", "value": "on"})
        assert r.status == 403 and "podglądu" in (await r.json())["error"]
    finally:
        await client.close()


async def test_nan_and_infinity_in_json_are_bad_requests(tmp_path):
    """R4: NaN/Infinity w JSON (moduł json je przyjmuje) dawały 500 przy światłach i roletach - teraz 400."""
    manager, client = await make(tmp_path)
    name = manager.config.devices[0].name
    try:
        for path in (f"/api/devices/{name}/light", f"/api/devices/{name}/cover", f"/api/devices/{name}/transition"):
            for value in ("Infinity", "-Infinity", "NaN"):
                r = await client.post(path, data='{"brightness": %s, "position": %s, "seconds": %s}' % ((value,) * 3),
                                      headers={"Content-Type": "application/json"})
                assert r.status == 400 and value.lstrip("-") in (await r.json())["error"], (path, value)
    finally:
        await client.close()


async def test_session_renewed_when_password_was_set_in_panel(tmp_path, monkeypatch):
    """R4: sesje przedłużały się tylko przy haśle z .env; przy haśle ustawionym w panelu wygasały po 180 dniach."""
    from m2s_bridge import web as web_module

    config = tmp_path / "config"
    config.mkdir()
    manager = Manager(parse_config({}), config / "devices.yaml", config / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    client = TestClient(TestServer(create_app(manager, None, tmp_path, config / "web-sessions.json")))
    await client.start_server()
    try:
        assert (await client.post("/api/panel-password", json={"password": "dlugie-haslo-1"})).status == 200
        real_time = web_module.time.time
        monkeypatch.setattr(web_module.time, "time", lambda: real_time() + 2 * 24 * 3600)
        r = await client.get("/")
        assert r.status == 200 and "m2s_session" in r.cookies
    finally:
        await client.close()

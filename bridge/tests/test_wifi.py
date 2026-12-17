# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sieć Wi-Fi dla urządzeń Matter over Wi-Fi: zapis w łączniku, przekazanie kontrolerowi, brak wycieku hasła."""

import asyncio
import json
import logging

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import cli, logs, runner, wifi
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.matter_client import MatterClient, MatterError
from m2s_bridge.web import create_app

from test_manager import FakeClient, FakeMqtt

PASSWORD = "Tajne-Haslo-123"
SSID = "DomowaSiec"


def make_manager(tmp_path, client=None, url=None):
    raw = {"matter": {"url": url}} if url else {}
    manager = Manager(parse_config(raw), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = client
    return manager


def file_of(tmp_path):
    return tmp_path / wifi.WIFI_FILE_NAME


def test_validation():
    for ssid, password in [("", PASSWORD), ("x" * 33, PASSWORD), ("Sie\nć", PASSWORD), (SSID, "krótkie"),
                           (SSID, "x" * 65), (SSID, "ąęśćżźół" * 5), (SSID, "zła\tlinia12")]:
        with pytest.raises(wifi.WifiError) as err:
            wifi.validate(ssid, password)
        assert PASSWORD not in str(err.value)
    creds = wifi.validate(f" {SSID} ", PASSWORD)
    assert creds.ssid == SSID and creds.secret == PASSWORD
    assert PASSWORD not in repr(creds)


def test_file_is_private_and_roundtrips(tmp_path):
    path = file_of(tmp_path)
    wifi.save(path, wifi.WifiCredentials(SSID, PASSWORD))
    assert (path.stat().st_mode & 0o777) == 0o600
    assert wifi.load(path) == wifi.WifiCredentials(SSID, PASSWORD)
    assert not path.with_name(path.name + ".tmp").exists()
    path.write_text("{zepsuty", encoding="utf-8")
    with pytest.raises(wifi.WifiError):
        wifi.load(path)
    wifi.remove(path)
    assert wifi.load(path) is None


async def test_set_sends_first_then_saves(tmp_path):
    client = FakeClient()
    manager = make_manager(tmp_path, client)
    assert await manager.set_wifi(SSID, PASSWORD) is True
    assert client.calls == [("set_wifi_credentials", {"ssid": SSID, "credentials": PASSWORD})]
    assert json.loads(file_of(tmp_path).read_text(encoding="utf-8")) == {"ssid": SSID, "password": PASSWORD}
    assert (file_of(tmp_path).stat().st_mode & 0o777) == 0o600
    view = manager.snapshot()["wifi"]
    assert view["ssid"] == SSID and view["password_set"] and view["synced"]
    assert PASSWORD not in json.dumps(manager.snapshot())

    # ta sama nazwa i puste hasło: zostaje zapisane hasło (panel go nie zna)
    client.calls.clear()
    await manager.set_wifi(SSID, "")
    assert client.calls == [("set_wifi_credentials", {"ssid": SSID, "credentials": PASSWORD})]
    # inna sieć bez hasła: błąd
    with pytest.raises(ManagerError):
        await manager.set_wifi("InnaSiec", "")


async def test_rejected_by_controller_is_not_saved(tmp_path):
    manager = make_manager(tmp_path, FakeClient(error=MatterError(8, "WiFi password is required")))
    with pytest.raises(ManagerError, match="odrzucił"):
        await manager.set_wifi(SSID, PASSWORD)
    assert not file_of(tmp_path).exists() and not manager.snapshot()["wifi"]["password_set"]


async def test_saved_without_controller_and_sent_on_connect(tmp_path, matter_server):
    manager = make_manager(tmp_path)
    assert await manager.set_wifi(SSID, PASSWORD) is False  # kontroler niedostępny: tylko plik
    assert file_of(tmp_path).exists()

    # po restarcie łącznika dane wracają z pliku i trafiają do kontrolera przy połączeniu
    again = make_manager(tmp_path)
    async with MatterClient(matter_server.url) as client:
        again.server_info = client.server_info
        await again.sync_wifi(client)
        sent = [c for c in matter_server.commands if c["command"] == "set_wifi_credentials"]
        assert [c["args"] for c in sent] == [{"ssid": SSID, "credentials": PASSWORD}]
        # drugi raz w tym samym uruchomieniu, gdy kontroler ma już tę sieć: bez ponownego wysyłania
        client.server_info = dict(matter_server.info)
        await again.sync_wifi(client)
        assert len([c for c in matter_server.commands if c["command"] == "set_wifi_credentials"]) == 1
        # kontroler stracił dane (np. nowy katalog data/matter): wysyłamy ponownie
        client.server_info = {**matter_server.info, "wifi_credentials_set": False}
        await again.sync_wifi(client)
        assert len([c for c in matter_server.commands if c["command"] == "set_wifi_credentials"]) == 2


async def test_runner_sends_wifi_on_connect(tmp_path, matter_server):
    wifi.save(file_of(tmp_path), wifi.WifiCredentials(SSID, PASSWORD))
    manager = make_manager(tmp_path, url=matter_server.url)
    task = asyncio.create_task(runner._matter_loop(manager))
    try:
        for _ in range(100):
            if any(c["command"] == "set_wifi_credentials" for c in matter_server.commands):
                break
            await asyncio.sleep(0.02)
        commands = [c["command"] for c in matter_server.commands]
        assert commands[:2] == ["start_listening", "set_wifi_credentials"]
        assert manager.wifi_view()["synced"]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_controller_error_on_connect_is_reported(tmp_path):
    wifi.save(file_of(tmp_path), wifi.WifiCredentials(SSID, PASSWORD))
    manager = make_manager(tmp_path)
    client = FakeClient(error=MatterError(9, "Invalid command set_wifi_credentials"))
    client.server_info = {}
    await manager.sync_wifi(client)
    view = manager.wifi_view()
    assert "odrzucił" in view["error"] and not view["synced"] and PASSWORD not in json.dumps(view)


async def test_clear_needs_controller(tmp_path):
    manager = make_manager(tmp_path, FakeClient())
    await manager.set_wifi(SSID, PASSWORD)
    manager.matter_client = None
    with pytest.raises(ManagerError):
        await manager.clear_wifi()
    assert file_of(tmp_path).exists()
    manager.matter_client = FakeClient()
    await manager.clear_wifi()
    assert manager.matter_client.calls == [("remove_wifi_credentials", {})]
    assert not file_of(tmp_path).exists() and not manager.wifi_view()["password_set"]


async def test_file_changed_by_cli_is_picked_up(tmp_path):
    manager = make_manager(tmp_path, FakeClient())
    await manager.set_wifi(SSID, PASSWORD)
    wifi.save(file_of(tmp_path), wifi.WifiCredentials("Druga", PASSWORD + "x"))
    assert manager.wifi_view()["ssid"] == "Druga" and not manager.wifi_view()["synced"]


async def test_password_never_logged_or_shown_in_log_tab(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    manager = make_manager(tmp_path, FakeClient())
    await manager.set_wifi(SSID, PASSWORD)
    await manager.clear_wifi()
    assert SSID in caplog.text and PASSWORD not in caplog.text
    # dziennik w panelu wycina hasło, gdyby pojawiło się w czyimś wpisie (np. kontrolera)
    assert logs.clean(f"Set config key wifiCredentials to {PASSWORD}") == "Set config key wifiCredentials to (ukryte)"


async def test_web_api_never_returns_password(tmp_path):
    manager = make_manager(tmp_path, FakeClient())
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        r = await client.post("/api/wifi", json={"ssid": SSID, "password": PASSWORD})
        body = await r.text()
        assert r.status == 200 and PASSWORD not in body
        assert json.loads(body)["wifi"] == {
            "ssid": SSID, "password_set": True, "controller_set": False, "controller_ssid": "", "synced": True, "error": None,
        }
        state = await client.get("/api/state")
        assert PASSWORD not in await state.text()
        r = await client.post("/api/wifi", json={"ssid": SSID, "password": "krótkie"})
        assert r.status == 400 and "krótkie" not in await r.text()
        r = await client.post("/api/wifi", json={"ssid": SSID, "password": 12345678})
        assert r.status == 400
        r = await client.post("/api/wifi/remove", json={})
        assert r.status == 200 and not (await r.json())["wifi"]["password_set"]
    finally:
        await client.close()


async def test_cli_set_and_remove(tmp_path, matter_server, monkeypatch, capsys):
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": PASSWORD)
    config = str(tmp_path / "devices.yaml")
    code = await asyncio.to_thread(
        cli.main, ["--config", config, "--matter-url", matter_server.url, "set-wifi-credentials", SSID]
    )
    assert code == 0 and PASSWORD not in capsys.readouterr().out
    assert wifi.load(file_of(tmp_path)) == wifi.WifiCredentials(SSID, PASSWORD)
    assert matter_server.info["wifi_ssid"] == SSID
    code = await asyncio.to_thread(
        cli.main, ["--config", config, "--matter-url", matter_server.url, "set-wifi-credentials", "--remove"]
    )
    assert code == 0 and not file_of(tmp_path).exists() and not matter_server.info["wifi_credentials_set"]
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "krótkie")
    code = await asyncio.to_thread(
        cli.main, ["--config", config, "--matter-url", matter_server.url, "set-wifi-credentials", SSID]
    )
    assert code == 2 and not file_of(tmp_path).exists()


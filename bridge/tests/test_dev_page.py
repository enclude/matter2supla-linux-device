# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Strona /dev panelu (dev_report.py, web.py): logowanie, CSP z jednym dodatkowym adresem, dane diagnostyczne
ze znacznikiem i bez sekretów, anonimizacja, zrzut węzła, podgląd na żywo, tematy MQTT, poziom dziennika."""

from __future__ import annotations

import base64
import logging

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import dev_report, logs
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.web import create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt

SERIAL = "SN-ZZ-48151623"
WIFI_SSID = "Siec-Testowa-Kowalskich"
SUPLA_SERVER = "svr91.supla.org"
SUPLA_MAIL = "tester@example.com"


@pytest.fixture(autouse=True)
def memory_log(monkeypatch):
    """Dziennik łącznika w pamięci jak w prawdziwej pracy (cli.main woła logs.install)."""
    handler = logs.MemoryLog()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    monkeypatch.setattr(logs, "memory_log", handler)
    root = logging.getLogger()
    root.addHandler(handler)
    yield handler
    root.removeHandler(handler)


async def make(tmp_path, password=PANEL_PASSWORD):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla.yaml",
                      SUPLA_SERVER, SUPLA_MAIL)
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient(result={"node_id": 9})
    node = make_node(on=False)
    node["attributes"].update({"0/40/15": SERIAL, "0/40/10": 17, "0/40/5": "Etykieta z innej aplikacji"})
    manager.server_info = {"sdk_version": "matterjs/0.15", "schema_version": 11, "wifi_credentials_set": True,
                           "wifi_ssid": WIFI_SSID, "compressed_fabric_id": 1234567890123456789, "fabric_id": 1}
    await manager.core.matter_connected(manager.matter_client, [node])
    await manager.auto_add()
    await manager.set_caption("grillplats_1", "Biurko Jana")
    headers = PANEL_AUTH if password == PANEL_PASSWORD else None
    client = TestClient(TestServer(create_app(manager, password)), headers=headers)
    await client.start_server()
    return manager, client


async def test_dev_page_requires_login_and_extends_csp_only_there(tmp_path):
    manager, client = await make(tmp_path, password="tajne-haslo")
    try:
        r = await client.get("/dev", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/login"
        for path in ("/api/dev/overview", "/api/dev/report", "/api/dev/mqtt", "/api/dev/live?s=" + "a" * 32):
            assert (await client.get(path)).status == 401, path
        auth = {"Authorization": "Basic " + base64.b64encode(b"x:tajne-haslo").decode()}
        r = await client.get("/dev", headers=auth)
        assert r.status == 200 and "Diagnostyka" in await r.text()
        csp = r.headers["Content-Security-Policy"]
        connect = next(p for p in csp.split(";") if p.strip().startswith("connect-src"))
        assert dev_report.DIAG_SITE in connect and "script-src 'nonce-" in csp
        assert r.headers["X-Robots-Tag"] == "noindex"
        main = await client.get("/", headers=auth)
        assert dev_report.DIAG_SITE not in main.headers["Content-Security-Policy"]
        assert 'href="/dev"' in await main.text()   # odnośnik w zakładce System
    finally:
        await client.close()


async def test_overview(tmp_path):
    manager, client = await make(tmp_path)
    try:
        data = await (await client.get("/api/dev/overview")).json()
        titles = [s["title"] for s in data["sections"]]
        assert titles[:4] == ["Łącznik", "Kontroler Matter", "SUPLA", "MQTT"] and "Radia" in titles
        assert data["service"]["upload"] == "https://matter2supla.zjawa.tech/api/diag"
        assert data["nodes"][0]["node_id"] == "1" and data["nodes"][0]["channel"]
        assert data["auth"] is True
        flat = str(data)
        assert PANEL_PASSWORD not in flat
    finally:
        await client.close()


async def test_report_has_marker_and_no_secrets(tmp_path, monkeypatch):
    manager, client = await make(tmp_path)
    monkeypatch.setattr(logs, "_secrets", set())
    logs.add_secret("haslo-wifi-tajne-123")
    log = logging.getLogger("m2s_bridge.test")
    log.warning("test: hasło Wi-Fi haslo-wifi-tajne-123, kod MT:Y.K9042C00KA0648G00, klucz 00112233445566778899aabbccddeeff, "
                "panel %s, sieć %s", PANEL_PASSWORD, WIFI_SSID)
    try:
        for anon in ("1", "0"):
            r = await client.get("/api/dev/report?anon=" + anon)
            assert r.status == 200 and r.headers["Content-Type"].startswith("text/plain")
            text = await r.text()
            assert text.startswith(dev_report.MARKER)
            for secret in ("haslo-wifi-tajne-123", "MT:Y.K9042C00KA0648G00", "00112233445566778899aabbccddeeff",
                           PANEL_PASSWORD):
                assert secret not in text, (anon, secret)
            assert "=== Kanały SUPLA ===" in text and "=== Dziennik łącznika" in text
            assert "GRILLPLATS" in text and "VID 4476" in text
            assert len(text.encode()) <= dev_report.REPORT_MAX_BYTES
        anon_text = await (await client.get("/api/dev/report")).text()   # domyślnie z anonimizacją
        for private in (WIFI_SSID, SUPLA_SERVER, SUPLA_MAIL, "Biurko Jana", "1234567890123456789"):
            assert private not in anon_text, private
        assert "ukrywanie danych prywatnych: tak" in anon_text
        full = await (await client.get("/api/dev/report?anon=0")).text()
        assert SUPLA_SERVER in full and "Biurko Jana" in full
        assert SERIAL not in full   # lista urządzeń nigdy nie zawiera numeru seryjnego
        r = await client.get("/api/dev/report?download=1")
        assert 'filename="matter2supla-diag-anon.txt"' in r.headers["Content-Disposition"]
    finally:
        await client.close()


async def test_report_size_limit_trims_oldest_log_lines(tmp_path, monkeypatch):
    manager, client = await make(tmp_path)
    monkeypatch.setattr(dev_report, "REPORT_MAX_BYTES", 40 * 1024)
    log = logging.getLogger("m2s_bridge.test")
    for i in range(600):
        log.warning("wiersz %04d %s", i, "x" * 200)
    try:
        text = await (await client.get("/api/dev/report")).text()
        assert len(text.encode()) <= 40 * 1024
        assert "wiersz 0599" in text and "wiersz 0000" not in text and "starszych wierszy" in text
    finally:
        await client.close()


async def test_node_dump(tmp_path):
    manager, client = await make(tmp_path)
    try:
        text = await (await client.get("/api/dev/report?only=node&node=1")).text()
        assert text.startswith(dev_report.MARKER) and "zawartość: sam zrzut urządzenia" in text
        assert '"1/6/0"' in text and SERIAL not in text and "Etykieta z innej aplikacji" not in text
        assert "=== Dziennik" not in text
        with_dump = await (await client.get("/api/dev/report?node=1")).text()
        assert "=== Zrzut urządzenia" in with_dump and "=== Dziennik łącznika" in with_dump
        assert (await client.get("/api/dev/report?only=node")).status == 400
        assert (await client.get("/api/dev/report?node=abc")).status == 400
        assert (await client.get("/api/dev/report?node=77")).status == 400
    finally:
        await client.close()


async def test_live_chunks_follow_position_and_hide_data(tmp_path, monkeypatch):
    manager, client = await make(tmp_path)
    matter_log = tmp_path / "matter-server.log"
    matter_log.write_text("stary wiersz kontrolera\n", encoding="utf-8")
    monkeypatch.setenv("M2S_MATTER_LOG", str(matter_log))
    log = logging.getLogger("m2s_bridge.test")
    session = "ab" * 16
    try:
        assert (await client.get("/api/dev/live?s=zz")).status == 400
        first = await (await client.get(f"/api/dev/live?s={session}")).json()
        log.warning("nowy wiersz dla podglądu, sieć %s, serwer %s", WIFI_SSID, SUPLA_SERVER)
        with matter_log.open("a", encoding="utf-8") as handle:
            handle.write("kontroler: Network Key: 00112233445566778899aabbccddeeff\nniepełny")
        nxt = await (await client.get(f"/api/dev/live?s={session}&b={first['bridge']}&m={first['matter']}")).json()
        joined = "\n".join(nxt["lines"])
        assert "nowy wiersz dla podglądu" in joined and WIFI_SSID not in joined and SUPLA_SERVER not in joined
        assert "[matter] kontroler: Network Key: [ukryte]" in joined and "niepełny" not in joined
        assert nxt["bridge"] > first["bridge"]
        again = await (await client.get(f"/api/dev/live?s={session}&b={nxt['bridge']}&m={nxt['matter']}")).json()
        assert not any("nowy wiersz dla podglądu" in line for line in again["lines"])
        raw = await (await client.get(f"/api/dev/live?s={session}&anon=0&b={first['bridge']}")).json()
        assert any(WIFI_SSID in line for line in raw["lines"])
    finally:
        await client.close()


async def test_mqtt_snapshot(tmp_path):
    manager, client = await make(tmp_path)
    try:
        data = await (await client.get("/api/dev/mqtt")).json()
        assert data["connected"] and any(t.endswith("/onoff/state") for t in data["topics"])
    finally:
        await client.close()


async def test_log_level_needs_password_and_restores(tmp_path):
    manager, client = await make(tmp_path, password=None)
    try:
        r = await client.post("/api/dev/log-level", json={"level": "debug"})
        assert r.status == 403   # bez hasła panel tylko do podglądu
    finally:
        await client.close()
    (tmp_path / "b").mkdir()
    manager, client = await make(tmp_path / "b")
    logger = logging.getLogger("m2s_bridge")
    try:
        r = await client.post("/api/dev/log-level", json={"level": "debug"}, headers={"Origin": "http://evil.example"})
        assert r.status == 403
        assert (await client.post("/api/dev/log-level", json={"level": "trace"})).status == 400
        r = await client.post("/api/dev/log-level", json={"level": "debug"})
        assert (await r.json())["log_level"] == "DEBUG" and logger.level == logging.DEBUG
        r = await client.post("/api/dev/log-level", json={"level": "default"})
        assert logger.level == logging.NOTSET and (await r.json())["debug_until"] is None
    finally:
        logger.setLevel(logging.NOTSET)
        await client.close()


async def test_report_without_password_is_readable(tmp_path):
    manager, client = await make(tmp_path, password=None)
    try:
        r = await client.get("/api/dev/report")
        assert r.status == 200 and (await r.text()).startswith(dev_report.MARKER)
        assert "tylko podgląd" in await r.text()
    finally:
        await client.close()

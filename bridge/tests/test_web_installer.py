# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pierwsza instalacja WWW bez urządzeń. HTTPS na loopback i skrypty w izolowanym drzewie."""

from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import socket
import ssl
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from test_wizard import Env, FakeBox, FakePanel, fake

HOST = Path(__file__).resolve().parents[2] / "host"
web = SimpleNamespace(**runpy.run_path(str(HOST / "web-installer.py")))
setup = web.setup
NET = [dict(name="eth0", address="192.0.2.10", ipv6=True)]


def options(**changes):
    defaults = dict(iface="eth0", panel="lan", password=secrets.token_urlsafe(17), importEsp=False,
                    importZigbee="none", thread="none", threadPort="", boxThread="none", zigbee="none",
                    zigbeePort="", zigbeeRadio="znp", boxWifi="keep", wifiSsid="", wifiPassword="",
                    adopt=False, bluetooth="phone", suplaServer="", suplaMail="", backup="03:30",
                    maintenance=False, panelUpdate=True, updateCheck=True, channelDeletion="auto",
                    flashPorts=[], confirmed=True)
    return {**defaults, **changes}


@pytest.mark.parametrize("changes", [
    {"password": "short"}, {"backup": "25:00"}, {"updateCheck": 1}, {"confirmed": False},
    {"importEsp": True}, {"importEsp": True, "maintenance": True, "boxThread": "new"},
    {"importEsp": True, "maintenance": True, "suplaServer": "example.org", "suplaMail": "test@example.org"},
    {"importZigbee": "z2m"}, {"importZigbee": "z2s", "zigbee": "usb"},
    {"thread": "usb"}, {"zigbee": "ncp-usb"}, {"thread": "box", "threadPort": "/dev/ttyUSB0"},
    {"iface": "eth1"}, {"panel": "local"}, {"password": "dane-do-testu\nSUPLA_MAIL=x"},
    {"flashPorts": ["ttyUSB0"]}, {"extra": "nieznane ustawienie"}, {"zigbeePort": None},
    {"suplaMail": "test@example", "suplaServer": "example.org"}, {"suplaServer": "example.org"},
    {"importEsp": True, "maintenance": True, "suplaMail": "test@example.org"},
])
def test_incomplete_or_conflicting_plan(changes):
    with pytest.raises(setup.SetupError):
        setup.validate(options(**changes), NET, {})


@pytest.mark.parametrize("server", ["", "example.org"])
def test_supla_mail_and_optional_host_are_passed_over_stdin(server):
    data = options(suplaMail="test@example.org", suplaServer=server)
    setup.validate(data, NET, {})
    flags, stdin = setup.arguments(data, {})
    assert "test@example.org" not in str(flags)
    assert f"SUPLA_SERVER={server}\nSUPLA_MAIL=test@example.org\n" in stdin


def test_only_selected_free_and_identified_radios():
    port = dict(id="ttyACM0", busy=False, kind="esp", probed=True, claimed=False, network=False,
                wifi=False, firmware="", usb="1a86:55d3")
    inventory = {port["id"]: (port, "known")}
    d = options(thread="usb", threadPort=port["id"], flashPorts=[port["id"]])
    selected, flash = setup.validate(d, NET, inventory)
    assert selected == inventory and flash == {"ttyACM0": "ot_rcp"}
    for change in (dict(busy=True), dict(claimed=True), dict(network=True), dict(probed=False),
                   dict(kind="other"), dict(firmware="ot_rcp")):
        with pytest.raises(setup.SetupError):
            setup.validate(d, NET, {"ttyACM0": ({**port, **change}, "known")})
    with pytest.raises(setup.SetupError):
        setup.validate(dict(d, zigbee="ncp", zigbeePort="ttyACM0"), NET, inventory)
    with pytest.raises(setup.SetupError):
        setup.validate(dict(d, flashPorts=[]), NET, inventory)


def test_confirm_over_private_socket_only():
    action = runpy.run_path(str(HOST / "flash-usb.py"))["confirm_write"]
    for word in (b"WGRYWAJ", b"tak", b""):
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with parent, child:
            parent.sendall(word or b"ANULUJ")
            ok = action("ttyACM0", "ESP32-C5", "4MB", True, "example.bin", "v1.0.0", child.detach())
            assert ok == (word == b"WGRYWAJ")
            assert json.loads(parent.recv(4096))["blank"] is True


def test_single_use_and_expiry(monkeypatch):
    monkeypatch.setattr(setup, "ports", lambda: {})
    app = web.Installer(NET)
    code = app.code
    for _ in range(5):
        assert app.call("/api/login", "", {"code": "x"})[0] == 401
    assert app.call("/api/login", "", {"code": code})[0] == 429
    app.blocked = 0
    status, data = app.call("/api/login", "", {"code": code})
    assert status == 200 and app.code is None
    bearer = "Bearer " + data["token"]
    assert app.call("/api/login", "", {"code": code})[0] == 429
    assert app.call("/api/confirm", bearer, {"word": "WGRYWAJ"})[0] != 200
    app.deadline = 0
    assert app.call("/api/state", bearer, {})[0] == 401


@contextmanager
def installation(env, panel):
    # Osobny proces uruchamia ten sam serwer i proces bez uprawnień, na wolnym porcie loopback.
    assert os.geteuid() != 0
    code = """import runpy, sys
runpy.run_path('host/web-installer.py')['serve']('127.0.0.1', sys.stdout, None, 0)
"""
    proc = subprocess.Popen([sys.executable, "-I", "-S", "-u", "-c", code], env=env.env(M2S_PANEL_URL=panel.url),
                            cwd=env.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        # Osobny odczyt bajtów pozwala uniknąć przechwytywania kodu jednorazowego przez log.
        text = b""
        while b"Zostaw ten terminal" not in text:
            assert select.select([proc.stdout], [], [], 12)[0], "Instalator nie odpowiedział"
            part = os.read(proc.stdout.fileno(), 4096)
            if not part:
                raise RuntimeError(proc.stderr.read().decode()[:500])
            text += part
        lines = text.decode()
        url = re.search(r"https://127\.0\.0\.1:\d+", lines)[0]
        fingerprint = re.search(r"(?m)^[A-F0-9]{64}$", lines)[0]
        pin = re.search(r"15 minut\): ([0-9 ]+)", lines)[1]
        yield url, fingerprint, pin, proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=20)
        proc.stdout.close()
        proc.stderr.close()


class Browser:
    def __init__(self, url, fingerprint):
        self.url = url
        self.fingerprint = fingerprint
        self.auth = ""

    def request(self, path, body=None, *, status=200, **headers):
        target = urlsplit(self.url)
        # Testujemy jednorazowy certyfikat serwera lokalnego i porównujemy jego odcisk przed wysłaniem kodu.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with closing(http.client.HTTPSConnection(target.hostname, target.port, context=ctx, timeout=10)) as conn:
            conn.connect()
            assert hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest().upper() == self.fingerprint
            h = {"Origin": self.url, "Authorization": self.auth, "Content-Type": "application/json", **headers}
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
            response = conn.getresponse()
            assert response.status == status
            assert response.headers["Cache-Control"] == "no-store"
            assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw.decode()

    def wait(self, *statuses):
        start = time.monotonic()
        while time.monotonic() - start < 50:
            state = self.request("/api/state")
            if state["status"] in statuses:
                return state
            assert state["status"] != "error", state["message"]
            time.sleep(0.15)
        raise AssertionError("Przekroczono czas oczekiwania na instalator.")


def test_https_first_install_no_radios(tmp_path):
    env = Env(tmp_path)
    with closing(FakePanel(env)) as panel, installation(env, panel) as (url, fingerprint, code, proc):
        client = Browser(url, fingerprint)
        assert "web-installer.js" in client.request("/")
        client.request("/api/state", status=401)
        client.request("/api/login", {"code": code}, status=403, Origin="https://example.invalid")
        client.auth = "Bearer " + client.request("/api/login", {"code": code})["token"]
        client.request("/api/state", status=403, Host="example.invalid")
        assert client.wait("ready")["ports"] == []
        client.request("/api/install", options(importEsp=True), status=400)
        assert not (env.root / ".env").exists()
        data = options(importEsp=True, importZigbee="z2s", zigbee="ncp", maintenance=True)
        client.request("/api/install", data)
        client.request("/api/install", data, status=409)
        result = client.wait("done")
        assert result["panelReady"] and result["url"] == "https://192.0.2.10:8099/#start-esp-z2s"
        assert data["password"] not in json.dumps(result) + env.everything_logged()
        assert env.env_file()["M2S_HOST_MAINTENANCE"] == "1"
        assert env.env_file()["COMPOSE_FILE"].endswith("zigbee-ncp.yml")
        client.request("/api/close", {})
        assert proc.wait(5) == 0


def login(url, fingerprint, code):
    client = Browser(url, fingerprint)
    client.auth = "Bearer " + client.request("/api/login", {"code": code})["token"]
    return client


def test_two_radios_wifi_and_usb(tmp_path):
    env = Env(tmp_path)
    with closing(FakeBox(kind="thread-br")) as box, closing(FakeBox(kind="zigbee-ncp")) as ncp, \
            closing(FakePanel(env)) as panel:
        env.add_port("ttyACM0", box.path, "1a86:55d3", "USB Single Serial")
        env.add_port("ttyUSB1", ncp.path, "1a86:7523", "USB Serial")
        with installation(env, panel) as (url, fingerprint, code, _):
            client = login(url, fingerprint, code)
            before = client.wait("ready")
            assert len(before["ports"]) == 2 and not box.raw and not ncp.raw
            client.request("/api/scan", {"probe": True})
            radio_state = client.wait("ready")
            assert [r["firmware"] for r in radio_state["ports"]] == ["thread-br", "zigbee-ncp"]
            assert "fingerprint" not in json.dumps(radio_state)
            data = options(thread="box", threadPort="ttyACM0", boxThread="new", zigbee="ncp-usb",
                           zigbeePort="ttyUSB1", adopt=True, boxWifi="ask", wifiSsid="demo",
                           wifiPassword=secrets.token_urlsafe(15))
            client.request("/api/install", data)
            result = client.wait("done")
            assert result["panelReady"] and result["url"] == "https://192.0.2.10:8099/"
            assert panel.adopted and box.wifi_set == ("demo", data["wifiPassword"])
            assert env.env_file()["COMPOSE_FILE"].endswith("zigbee-ncp-usb.yml")
            assert data["wifiPassword"] not in env.everything_logged() + json.dumps(result)


@pytest.mark.parametrize("consent", [False, True])
def test_programming_confirmation_and_stop(tmp_path, consent):
    env = Env(tmp_path)
    marker = tmp_path / "written"
    # Zamiast esptool jedynie wymiana komunikatów z istniejącym gniazdem i aktywacja atrapy Thread BR.
    helper = env.root / "host/lib-usb-flash.sh"
    fake(helper, """#!/bin/bash
[[ $0 == "${BASH_SOURCE[0]}" ]] || return 0
python3 -I -S - "$1" "$2" "$5" <<'TEST'
import json,socket,sys,pathlib
port,role,fd=sys.argv[1:]
assert role=="thread-br"
with socket.socket(fileno=int(fd)) as channel:
    channel.sendall(json.dumps(dict(port=port, chip="ESP32-C5",size="4MB",blank=False,
                                    image="m2s-thread-br-esp32c5.bin",version="v1.2.3")).encode())
    if channel.recv(16)!=b"WGRYWAJ": sys.exit(4)
    pathlib.Path("../written").touch()
TEST
""")
    with closing(FakeBox(flash_marker=marker)) as box, closing(FakePanel(env)) as panel:
        env.add_port("ttyACM0", box.path, "1a86:55d3", "USB Single Serial")
        with installation(env, panel) as (url, fingerprint, code, _):
            client = login(url, fingerprint, code)
            client.request("/api/scan", {"probe": True})
            ports = client.wait("ready")["ports"]
            assert ports[0]["probed"] and not ports[0]["firmware"]
            data = options(thread="box", threadPort="ttyACM0", adopt=True, boxWifi="ask",
                           wifiSsid="demo", wifiPassword=secrets.token_urlsafe(15), flashPorts=["ttyACM0"])
            client.request("/api/install", data)
            status = client.wait("flash")
            assert status["flash"]["blank"] is False
            ticket = status["flash"]["id"]
            client.request("/api/confirm", {"id": "stare", "word": "WGRYWAJ"}, status=400)
            client.request("/api/confirm", {"id": ticket, "word": "tak"}, status=400)
            assert not marker.exists() and not (env.root / ".env").exists()
            client.request("/api/confirm", {"id": ticket, "word": "WGRYWAJ" if consent else ""})
            result = client.wait("done" if consent else "error")
            assert bool(marker.exists()) == consent
            assert bool((env.root / ".env").exists()) == consent
            if not consent:
                assert result["canRetry"]
                client.request("/api/scan", {"probe": False})
                assert client.wait("ready")["ports"][0]["probed"] is False


async def test_real_https_browser_first_start(tmp_path):
    api = pytest.importorskip("playwright.async_api")
    from test_channels_browser import browser_or_skip

    env = Env(tmp_path)
    with closing(FakePanel(env)) as panel, installation(env, panel) as (url, fingerprint, code, _):
        async with api.async_playwright() as pw:
            browser = await browser_or_skip(pw)
            page = await browser.new_page(viewport={"width": 412, "height": 915}, ignore_https_errors=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(12000)
            await page.goto(url)
            for width in (320, 412):
                await page.set_viewport_size({"width": width, "height": 915})
                assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            await page.get_by_label("Kod instalacji").fill(code)
            await page.get_by_role("button", name="Rozpocznij konfigurację").click()
            await page.get_by_role("heading", name="Jak chcesz zacząć?").wait_for()
            await page.reload()
            await page.locator("#importEsp").check()
            await page.locator("#maintenance").check()
            await page.locator("#importEsp").uncheck()
            assert not await page.evaluate("model.maintenance")
            await page.locator("#importEsp").check()
            assert not await page.locator("#maintenance").is_checked()
            await page.locator("#maintenance").check()
            await page.get_by_label("Istniejąca sieć Zigbee").select_option("z2s")
            for _ in range(3):
                await page.get_by_role("button", name="Dalej", exact=True).click()
            password = secrets.token_urlsafe(20)
            await page.get_by_label("Hasło panelu").fill(password)
            await page.get_by_role("button", name="Dalej", exact=True).click()
            assert password not in await page.locator("body").inner_text()
            await page.get_by_role("button", name="Zainstaluj bramkę").click()
            link = page.get_by_role("link", name="Otwórz panel")
            await link.wait_for(timeout=30000)
            assert await link.get_attribute("href") == "https://192.0.2.10:8099/#start-esp-z2s"
            await page.reload()
            await link.wait_for()
            assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert password not in await page.evaluate("JSON.stringify(sessionStorage) + JSON.stringify(localStorage)")
            assert not errors
            await browser.close()

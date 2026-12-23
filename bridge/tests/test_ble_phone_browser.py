# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Strona panelu w prawdziwym Chromium (bez okna): parowanie przez „telefon” od początku do końca.

Web Bluetooth podstawia atrapa (urządzenie Matter z usługą FFF6, C1 i C2), kontroler - atrapa `/ble` z
poleceniami w kolejności jak `matterjs-server` przy parowaniu. Sprawdza kod JavaScript strony (PhoneBle),
przekaźnik łącznika i HTTPS panelu razem. Bez Playwright i Chromium test jest pomijany (uruchomienie:
środowisko z `playwright` i `playwright install chromium` albo ścieżka do Chromium w `M2S_CHROMIUM`).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import json
import os

import pytest
import websockets
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.matter_client import MatterError
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.tls import LocalCA, PanelTls, TlsSettings
from m2s_bridge.web import create_app, host_allowed

from conftest import PANEL_PASSWORD, make_node, wait_js
from test_manager import FakeMqtt

C1 = "18ee2ef5-263d-4559-959f-4f9c429f9d11"
C2 = "18ee2ef5-263d-4559-959f-4f9c429f9d12"
CODE = "MT:Y.K9042C00KA0648G00"

FAKE_BLUETOOTH = """
(() => {
  window.__writes = [];
  const listeners = {};
  const c2 = { uuid: "%(c2)s", properties: { indicate: true }, _l: [],
    addEventListener(t, f) { this._l.push(f); },
    async startNotifications() { window.__notifying = true; },
    async stopNotifications() {},
    emit(bytes) { const v = new DataView(new Uint8Array(bytes).buffer); this._l.forEach((f) => f({ target: { value: v } })); } };
  const c1 = { uuid: "%(c1)s", properties: { write: true },
    async writeValueWithResponse(v) {
      window.__writes.push(Array.from(v));
      if (window.__writes.length === 1) setTimeout(() => c2.emit([0x65, 0x6c, 0x04, 0x00, 0xf4, 0x00]), 5);   // odpowiedź BTP
    },
    async writeValueWithoutResponse(v) { window.__writes.push(Array.from(v)); } };
  const service = { uuid: "0000fff6-0000-1000-8000-00805f9b34fb", async getCharacteristics() { return [c1, c2]; } };
  const server = { maxWriteWithoutResponseSize: 244,
    async getPrimaryServices() { return [service]; }, async getPrimaryService() { return service; } };
  const device = { id: "fake-device-id", name: "MATTER-0F00",
    gatt: { connected: false, async connect() { this.connected = true; return server; },
            disconnect() { this.connected = false; (listeners.gattserverdisconnected || []).forEach((f) => f()); } },
    addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); } };
  window.__device = device;
  Object.defineProperty(navigator, "bluetooth", { value: {
    async requestDevice(opts) { window.__requestOptions = opts; return device; },
    async getAvailability() { return true; } } });
})();
""" % {"c1": C1, "c2": C2}


class ScriptedController:
    """`/ble` z poleceniami parowania; zapisuje odpowiedzi telefonu."""

    def __init__(self):
        self.log: list = []
        self.done = asyncio.Event()
        self.error: str | None = None

    async def handle(self, ws):
        try:
            assert json.loads(await ws.recv()) == {"type": "hello", "version": 1}
            await ws.send(json.dumps({"type": "hello_response", "version": 1}))
            pending: dict[int, asyncio.Future] = {}
            binary: asyncio.Queue = asyncio.Queue()
            discovered: asyncio.Queue = asyncio.Queue()

            async def reader():
                async for msg in ws:
                    if isinstance(msg, bytes):
                        await binary.put(msg)
                        continue
                    data = json.loads(msg)
                    self.log.append(data)
                    if "id" in data and data["id"] in pending:
                        pending.pop(data["id"]).set_result(data)
                    elif data.get("event") == "device_discovered":
                        await discovered.put(data["data"])

            task = asyncio.create_task(reader())
            ids = iter(range(1, 100))

            async def call(command, **args):
                cid = next(ids)
                pending[cid] = asyncio.get_running_loop().create_future()
                await ws.send(json.dumps({"id": cid, "command": command, "args": args}))
                reply = await asyncio.wait_for(pending[cid], 10)
                assert reply["success"], reply
                return reply.get("result", {})

            await call("start_scan", service_uuids=["fff6"], allow_duplicates=False)
            seen = await asyncio.wait_for(discovered.get(), 10)
            assert seen["address"] == "fake-device-id" and seen["connectable"] is True
            assert seen["service_data"] == {"fff6": "AAAP8f8AgAA="}   # z kodu QR
            await call("stop_scan")
            conn = await call("connect", address="fake-device-id")
            assert conn == {"connection_handle": 1, "mtu": 247}
            services = await call("discover_services", connection_handle=1)
            assert any("fff6" in s["uuid"] for s in services["services"])
            chars = await call("discover_characteristics", connection_handle=1, service_uuid="fff6")
            props = {c["uuid"]: c["properties"] for c in chars["characteristics"]}
            assert props[C1] == ["write"] and props[C2] == ["indicate"]
            handshake = bytes([0x65, 0x6c, 0x04, 0x00, 0x00, 0x00, 0xf4, 0x00, 0xff])
            await call("write_and_subscribe", connection_handle=1, write_uuid=C1.upper(),
                       write_value=base64.b64encode(handshake).decode(), write_response=True, subscribe_uuid=C2)
            indication = await asyncio.wait_for(binary.get(), 10)
            assert indication == bytes([0x02, 0x00, 0x01, 0x65, 0x6c, 0x04, 0x00, 0xf4, 0x00])
            await ws.send(bytes([0x01, 0x00, 0x01, 0x05, 0x00, 0x01]))   # dalsze dane BTP do C1
            await asyncio.sleep(0.3)
            self.log.append({"after_write": True})
            await call("disconnect", connection_handle=1)
            task.cancel()
        except Exception as err:   # wynik dla testu
            self.error = f"{type(err).__name__}: {err}"
        finally:
            self.done.set()


class CommissionClient:
    """Kontroler /ws: commission_with_code kończy się, gdy skrypt /ble przejdzie wszystkie kroki."""

    def __init__(self, controller):
        self.controller = controller
        self.calls = []

    async def device_command(self, *args, **kwargs):
        self.calls.append(("device_command", args))

    async def command(self, name, timeout=None, **args):
        self.calls.append((name, args))
        if name == "commission_with_code":
            await asyncio.wait_for(self.controller.done.wait(), 30)
            return {"node_id": 7}
        return None


async def test_phone_pairing_page_end_to_end(tmp_path):
    controller = ScriptedController()
    ble = await websockets.serve(controller.handle, "127.0.0.1", 0)
    port = ble.sockets[0].getsockname()[1]
    manager = Manager(parse_config({"matter": {"url": f"ws://127.0.0.1:{port}/ws"}}),
                      tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = CommissionClient(controller)
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    manager.server_info = {"ble_proxy_enabled": True, "bluetooth_enabled": False, "sdk_version": "fake"}
    ca = LocalCA(tmp_path / "tls", names=lambda: ["localhost"], addresses=lambda: [],
                 clock=lambda: dt.datetime.now(dt.timezone.utc))
    panel_tls = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca)
    assert panel_tls.refresh()
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD, tls=panel_tls))
    await runner.setup()
    listener = PanelListener(runner.server, panel_tls, lambda h: host_allowed(h, {"localhost"}))
    await listener.start("127.0.0.1", 0)
    base = f"https://localhost:{listener.ports[0]}"
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:   # brak pobranego Chromium
                pytest.skip(f"Chromium niedostępny: {err}")
            context = await browser.new_context(ignore_https_errors=True, viewport={"width": 412, "height": 900})
            await context.add_init_script(FAKE_BLUETOOTH)
            page = await context.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            await page.goto(base + "/login")
            assert await page.locator("a[href='/api/tls/ca.crt']").count() == 1
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#parowanie")
            await page.wait_for_function("document.getElementById('ble-mode').textContent.includes('ten telefon')")
            diag = await page.evaluate("document.getElementById('ble-diag').textContent")
            assert "Web Bluetooth w przeglądarce: tak" in diag and "pośrednika (Bluetooth telefonu): tak" in diag
            assert await page.evaluate("window.isSecureContext") is True
            await page.fill("#code", CODE)
            await page.click("#commission-button")
            await asyncio.wait_for(controller.done.wait(), 30)
            assert controller.error is None, controller.error
            writes = await page.evaluate("window.__writes")
            assert writes[0] == [0x65, 0x6c, 0x04, 0x00, 0x00, 0x00, 0xf4, 0x00, 0xff]
            assert writes[1] == [0x05, 0x00, 0x01]
            assert await page.evaluate("window.__requestOptions") == {"acceptAllDevices": True, "optionalServices": [0xFFF6]}
            assert ("commission_with_code", {"code": CODE}) in manager.matter_client.calls
            # Ustawienia odsyłają do odcisku urzędu na stronie diagnostycznej.
            await page.goto(base + "/#system")
            assert await page.locator("#tls-section").count() == 0
            await page.get_by_role("link", name="certyfikat HTTPS", exact=True).click()
            await page.wait_for_url(base + "/dev#tls-section")
            await page.locator("#tls-ca").wait_for()
            assert ca.ca_fingerprint in await page.locator("#tls-fingerprint").inner_text()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
        ble.close()
        await ble.wait_closed()
    assert not errors, errors


class HeldController:
    """`/ble`, które po połączeniu z urządzeniem czeka na kolejne polecenia z testu."""

    def __init__(self):
        self.ws = None
        self.log: list = []
        self.connected = asyncio.Event()

    async def handle(self, ws):
        await ws.recv()
        await ws.send(json.dumps({"type": "hello_response", "version": 1}))
        self.ws = ws
        await self.connect(1)
        async for msg in ws:
            data = json.loads(msg)
            self.log.append(data)
            if data.get("id") and data.get("success"):
                self.connected.set()

    async def connect(self, cid):
        await self.ws.send(json.dumps({"id": cid, "command": "connect", "args": {"address": "fake-device-id"}}))


class HeldClient(CommissionClient):
    """Parowanie trwa, dopóki test nie poda wyniku."""

    def __init__(self):
        super().__init__(None)
        self.result: asyncio.Future = asyncio.get_running_loop().create_future()

    async def command(self, name, timeout=None, **args):
        self.calls.append((name, args))
        return await self.result if name == "commission_with_code" else None


@contextlib.asynccontextmanager
async def held_pairing(tmp_path):
    """Strona po „Sparuj” z nawiązanym Bluetoothem. HTTP na pętli zwrotnej to też bezpieczny kontekst."""
    controller, client = HeldController(), HeldClient()
    ble = await websockets.serve(controller.handle, "127.0.0.1", 0)
    manager = Manager(parse_config({"matter": {"url": f"ws://127.0.0.1:{ble.sockets[0].getsockname()[1]}/ws"}}),
                      tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = client
    await manager.core.matter_connected(client, [make_node(on=False)])
    manager.server_info = {"ble_proxy_enabled": True, "bluetooth_enabled": False, "sdk_version": "fake"}
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            context = await browser.new_context()
            await context.add_init_script(FAKE_BLUETOOTH)
            page = await context.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#parowanie")
            await wait_js(page, "document.getElementById('ble-mode').textContent.includes('ten telefon')")
            await page.fill("#code", CODE)
            await page.click("#commission-button")
            await asyncio.wait_for(controller.connected.wait(), 10)
            await wait_js(page, "document.getElementById('commission-button').textContent === 'Parowanie trwa…'")
            yield controller, client, page, base
            await browser.close()
    finally:
        if not client.result.done():
            client.result.cancel()
        await listener.close()
        await runner.cleanup()
        ble.close()
        await ble.wait_closed()
    assert not errors, errors


async def button_says(page, text):
    await wait_js(page, f"document.getElementById('commission-button').textContent === {json.dumps(text)}", 8000)


@pytest.mark.parametrize("paired", [True, False])
async def test_bluetooth_loss_is_shown_at_once_and_controller_decides(tmp_path, paired):
    async with held_pairing(tmp_path) as (controller, client, page, base):
        # Bez odświeżania stanu: komunikat pochodzi z samego zdarzenia przeglądarki.
        shown = await page.evaluate("""() => { window.__device.gatt.disconnect();
            return [document.getElementById('commission-button').textContent,
                    document.getElementById('commission-status').textContent]; }""")
        assert shown[0] == "Czekanie na kontroler…"
        assert "Bluetooth z urządzeniem zostało przerwane" in shown[1] and "czeka na wynik od kontrolera" in shown[1]
        await page.wait_for_timeout(2500)   # odświeżenie stanu nie przywraca „Parowanie trwa…”
        await button_says(page, "Czekanie na kontroler…")
        assert not client.result.done() and await page.locator("#commission-button").is_disabled()
        assert any(m.get("event") == "disconnected" for m in controller.log)
        # Po ponownym wczytaniu strony sesji już nie ma, ale łącznik nadal zna przyczynę.
        if not paired:
            await page.reload()
            await button_says(page, "Czekanie na kontroler…")
            client.result.set_exception(MatterError(1, "Commission failed"))
            await wait_js(page, "document.getElementById('commission-status').textContent.includes('nie powiodło się')")
        else:
            await page.wait_for_timeout(2500)
            client.result.set_result({"node_id": 7})
            await wait_js(page, "document.getElementById('commission-status').textContent.includes('Sparowano węzeł 7')")
        await button_says(page, "Sparuj")
        await wait_js(page, "document.getElementById('ble-phone-status').textContent === ''")


async def test_controller_reconnects_or_ends_bluetooth_itself(tmp_path):
    async with held_pairing(tmp_path) as (controller, client, page, base):
        await page.evaluate("window.__device.gatt.disconnect()")
        await button_says(page, "Czekanie na kontroler…")
        await controller.connect(2)
        await button_says(page, "Parowanie trwa…")
        # Rozłączenie na polecenie kontrolera to nie awaria.
        await controller.ws.send(json.dumps({"id": 3, "command": "disconnect", "args": {"connection_handle": 1}}))
        await wait_js(page,
            "document.getElementById('ble-phone-status').textContent.includes('Kontroler zakończył połączenie Bluetooth')")
        await page.wait_for_timeout(2500)
        await button_says(page, "Parowanie trwa…")
        client.result.set_result({"node_id": 7})
        await button_says(page, "Sparuj")


async def test_page_without_web_bluetooth_and_server_bluetooth(tmp_path):
    """Zwykły HTTP z pętli zwrotnej, Bluetooth serwera, przeglądarka bez Web Bluetooth: bez błędów JS."""
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = CommissionClient(ScriptedController())
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    manager.server_info = {"bluetooth_enabled": True, "sdk_version": "fake"}
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            context = await browser.new_context()
            await context.add_init_script("Object.defineProperty(navigator, 'bluetooth', { value: undefined });")
            page = await context.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#parowanie")
            await page.wait_for_function("document.getElementById('ble-mode').textContent.includes('serwer')")
            diag = await page.evaluate("document.getElementById('ble-diag').textContent")
            assert "Web Bluetooth w przeglądarce: nie" in diag
            await page.click("#ble-diag-details summary")
            await page.click("#ble-probe")
            await page.wait_for_function("document.getElementById('ble-probe-status').textContent.includes('Wynik')")
            await page.goto(base + "/#system")
            await page.get_by_role("link", name="certyfikat HTTPS", exact=True).click()
            await page.wait_for_url(base + "/dev#tls-section")
            await page.locator("#tls-status", has_text="wyłączone").wait_for()
            assert await page.locator("#tls-ca").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors

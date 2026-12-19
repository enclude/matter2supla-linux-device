# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Skanowanie kodu QR na żywo w prawdziwym Chromium (bez okna), panel po HTTPS.

Aparat podstawia Chromium (`--use-fake-device-for-media-stream` i plik Y4M z kodem QR wygenerowanym w teście),
więc ścieżka bez BarcodeDetector (klatki do `/api/qr/frame`, dekodowanie w łączniku) przechodzi od początku do
końca. Gałąź z BarcodeDetector sprawdza atrapa detektora. Bez Playwright i Chromium test jest pomijany
(uruchomienie: środowisko z `playwright` i `playwright install chromium` albo ścieżka do Chromium w `M2S_CHROMIUM`).
"""

from __future__ import annotations

import datetime as dt
import os

import pytest
import zxingcpp
from aiohttp import web
from PIL import Image

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.tls import LocalCA, PanelTls, TlsSettings
from m2s_bridge.web import create_app, host_allowed

from conftest import PANEL_PASSWORD, make_node, wait_js
from test_manager import FakeClient, FakeMqtt

CODE = "MT:Y.K9042C00KA0648G00"   # kod jednorazowy z testów, nie z prawdziwego urządzenia
OTHER = "https://www.ikea.com/"

# Wspólne dla obu testów: zapis strumieni aparatu i zapytań, sterowana widoczność strony, licznik wibracji.
WATCH = """
(() => {
  window.__streams = []; window.__fetches = []; window.__vibrations = 0; window.__hidden = false;
  const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
  navigator.mediaDevices.getUserMedia = async (c) => {
    if (window.__denyCamera) throw new DOMException("odmowa w teście", "NotAllowedError");
    const s = await gum(c); window.__streams.push(s); return s;
  };
  const f = window.fetch.bind(window);
  window.fetch = (url, opts) => { window.__fetches.push(String(url)); return f(url, opts); };
  navigator.vibrate = () => { window.__vibrations++; return true; };
  Object.defineProperty(document, "visibilityState", { get: () => (window.__hidden ? "hidden" : "visible") });
  window.__cameraOn = () => window.__streams.some((s) => s.getTracks().some((t) => t.readyState === "live"));
})();
"""

NO_DETECTOR = "delete window.BarcodeDetector;"

FAKE_DETECTOR = """
(() => {
  window.__detectCalls = 0; window.__detectTexts = [];
  window.BarcodeDetector = class {
    static async getSupportedFormats() { return ["qr_code", "ean_13"]; }
    constructor(opts) { window.__detectorFormats = opts.formats; }
    async detect(source) {
      window.__detectCalls++;
      if (!(source instanceof HTMLVideoElement)) throw new Error("oczekiwano elementu video");
      return window.__detectTexts.map((t) => ({ rawValue: t, format: "qr_code" }));
    }
  };
})();
"""


def write_y4m(path, text):
    """Plik Y4M (I420, 640x480, kilka jednakowych klatek) z kodem QR na szarym tle - „obraz z aparatu”."""
    code = zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode), scale=7)
    qr = Image.frombuffer("L", (code.shape[1], code.shape[0]), bytes(memoryview(code)))
    frame = Image.new("RGB", (640, 480), (200, 196, 188))
    frame.paste(qr.convert("RGB"), ((640 - qr.width) // 2, (480 - qr.height) // 2))
    y, cb, cr = frame.convert("YCbCr").split()
    planes = y.tobytes() + cb.resize((320, 240)).tobytes() + cr.resize((320, 240)).tobytes()
    with open(path, "wb") as out:
        out.write(b"YUV4MPEG2 W640 H480 F10:1 Ip A1:1 C420jpeg\n")
        for _ in range(5):
            out.write(b"FRAME\n" + planes)


async def start_panel(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    ca = LocalCA(tmp_path / "tls", names=lambda: ["localhost"], addresses=lambda: [],
                 clock=lambda: dt.datetime.now(dt.timezone.utc))
    panel_tls = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca)
    assert panel_tls.refresh()
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD, tls=panel_tls))
    await runner.setup()
    listener = PanelListener(runner.server, panel_tls, lambda h: host_allowed(h, {"localhost"}))
    await listener.start("127.0.0.1", 0)
    return runner, listener, f"https://localhost:{listener.ports[0]}"


async def open_pairing(p, base, video_file, init_scripts, errors):
    args = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            f"--use-file-for-fake-video-capture={video_file}"]
    try:
        browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None, args=args)
    except Exception as err:   # brak pobranego Chromium
        pytest.skip(f"Chromium niedostępny: {err}")
    context = await browser.new_context(ignore_https_errors=True, viewport={"width": 412, "height": 900})
    await context.grant_permissions(["camera"], origin=base)
    for script in init_scripts:
        await context.add_init_script(script)
    page = await context.new_page()
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    await page.goto(base + "/login")
    await page.fill("#password", PANEL_PASSWORD)
    await page.click("button")
    await page.wait_for_url(base + "/")
    await page.goto(base + "/#parowanie")
    await wait_js(page, "!document.getElementById('qr-live-button').hidden")
    assert await page.evaluate("window.isSecureContext") is True
    return browser, page


async def test_live_scan_through_server_frames(tmp_path):
    """Bez BarcodeDetector (jak Chrome na Linuksie i Windows): klatki do łącznika, kod w polu, aparat zwolniony."""
    video = tmp_path / "qr.y4m"
    write_y4m(video, CODE)
    runner, listener, base = await start_panel(tmp_path)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser, page = await open_pairing(p, base, video, [WATCH, NO_DETECTOR], errors)
            assert await page.evaluate("'BarcodeDetector' in window") is False
            assert await page.locator("#qr-live-unavailable").is_hidden()
            await page.click("#qr-live-button")
            await wait_js(page, f"document.getElementById('code').value === {CODE!r}", timeout=20000)
            status = await page.locator("#qr-status").inner_text()
            assert "Rozpoznano kod parowania Matter" in status
            assert await page.evaluate("window.__cameraOn()") is False
            assert await page.evaluate("document.getElementById('qr-live-video').srcObject") is None
            assert await page.locator("#qr-live").is_hidden()
            assert await page.evaluate("window.__vibrations") == 1
            frames = await page.evaluate("window.__fetches.filter((u) => u.includes('/api/qr/frame')).length")
            assert frames >= 1
            # zdjęcie i ręczne wpisywanie nadal są
            assert await page.locator("#qr-camera-button").is_visible()
            assert await page.locator("#qr-gallery-button").is_visible()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_live_scan_with_barcode_detector_and_camera_release(tmp_path):
    """Gałąź BarcodeDetector i zwalnianie aparatu po zmianie protokołu, zakładki, przejściu karty w tło i upływie czasu."""
    video = tmp_path / "blank.y4m"
    write_y4m(video, OTHER)   # obraz nie ma znaczenia - odczyt podaje atrapa detektora
    runner, listener, base = await start_panel(tmp_path)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser, page = await open_pairing(p, base, video, [WATCH, FAKE_DETECTOR], errors)
            camera_on = "window.__cameraOn() && !document.getElementById('qr-live').hidden"
            # Koordynator czekający na konfigurację wystarcza do wybrania protokołu Zigbee.
            async def zigbee_state(route):
                data = await (await route.fetch()).json()
                data["zigbee"] = {"enabled": True, "state": "setup", "radio": "ziggurat", "path": "<radio-testowe>"}
                await route.fulfill(json=data)

            await page.route("**/api/state", zigbee_state)
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await wait_js(page, "window.__detectCalls > 0")
            assert await page.evaluate("window.__detectorFormats") == ["qr_code"]
            await page.click("#pair-zigbee")
            await wait_js(page, "!window.__cameraOn()")
            assert await page.locator("#qr-live").is_hidden()
            assert await page.evaluate("document.getElementById('qr-live-video').srcObject") is None
            await page.click("#pair-matter")
            # zmiana zakładki też zwalnia aparat
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await page.click(".tabs button[data-tab='kanaly']")
            await wait_js(page, "!window.__cameraOn()")
            assert await page.locator("#qr-live").is_hidden()
            # przejście strony w tło
            await page.click("#add-device")
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await page.evaluate("window.__hidden = true; document.dispatchEvent(new Event('visibilitychange'))")
            await wait_js(page, "!window.__cameraOn()")
            assert "strona przeszła w tło" in await page.locator("#qr-status").inner_text()
            await page.evaluate("window.__hidden = false")
            # limit czasu
            await page.evaluate("QR_LIVE.timeoutMs = 1500")
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await wait_js(page, "document.getElementById('qr-status').textContent.includes('w ciągu 5 minut')")
            assert await page.evaluate("window.__cameraOn()") is False
            await page.evaluate("QR_LIVE.timeoutMs = 300000")
            # przycisk zamknięcia
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await page.click("#qr-live-close")
            await wait_js(page, "!window.__cameraOn()")
            # obcy kod: podpowiedź, skanowanie trwa; potem kod Matter
            await page.click("#qr-live-button")
            await wait_js(page, camera_on)
            await page.evaluate(f"window.__detectTexts = [{OTHER!r}]")
            await wait_js(page, "document.getElementById('qr-live-hint').textContent.includes('nie jest kod Matter')")
            assert await page.evaluate("window.__cameraOn()") is True
            await page.evaluate("window.__detectTexts = ['MT:ABC']")   # uszkodzony kod Matter też odrzucony
            calls = await page.evaluate("window.__detectCalls")
            await wait_js(page, f"window.__detectCalls > {calls + 2}")
            assert await page.evaluate("document.getElementById('code').value") == ""
            await page.evaluate(f"window.__detectTexts = [{OTHER!r}, {CODE!r}]")
            await wait_js(page, f"document.getElementById('code').value === {CODE!r}")
            assert "Rozpoznano kod parowania Matter" in await page.locator("#qr-status").inner_text()
            assert await page.evaluate("window.__cameraOn()") is False
            assert await page.evaluate("window.__vibrations") == 1
            fetches = await page.evaluate("window.__fetches")
            assert not any("/api/qr/frame" in u for u in fetches)   # z detektorem klatki nie idą do łącznika
            assert any("/api/qr/check" in u for u in fetches)
            # brak zgody na aparat
            await page.evaluate("window.__denyCamera = true")
            await page.click("#qr-live-button")
            await wait_js(page, "document.getElementById('qr-status').textContent.includes('Brak zgody')")
            assert await page.locator("#qr-live").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_live_scan_hidden_on_plain_http(tmp_path):
    """Po zwykłym HTTP (nie z pętli zwrotnej) przycisku nie ma, jest podpowiedź; zdjęcie zostaje."""
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            context = await browser.new_context()
            # Pętla zwrotna jest dla przeglądarki bezpieczna - udajemy stronę w LAN po http://.
            await context.add_init_script("Object.defineProperty(window, 'isSecureContext', { value: false });")
            page = await context.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#parowanie")
            await wait_js(page, "!document.getElementById('qr-live-unavailable').hidden")
            assert await page.locator("#qr-live-button").is_hidden()
            assert await page.locator("#qr-camera-button").is_visible()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors

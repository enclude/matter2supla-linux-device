# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zapisane kody parowania w prawdziwym Chromium (bez okna), pod CSP panelu: przełącznik z „i”, Pokaż (obraz QR
z łącznika), lista zapisanych kodów, Dodaj kod dla urządzenia bez kanału, panel bez hasła.

Bez Playwright i Chromium test jest pomijany (ścieżka do Chromium w `M2S_CHROMIUM`)."""

from __future__ import annotations

import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge import pairing_codes as pc
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD, make_node, wait_js
from test_manager import FakeClient, FakeMqtt

QR = "MT:Y.K9042C00KA0648G00"   # kod z przykładów connectedhomeip, nie z urządzenia


async def panel(tmp_path, password):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    # węzeł 1: gniazdko z kanałem i zapisanym kodem; węzeł 2: urządzenie bez kanału (nieobsługiwane), bez kodu
    sensor = make_node(node_id=2, on=None)
    sensor["attributes"]["0/40/3"] = "Nieznane"
    await manager.core.matter_connected(manager.matter_client, [make_node(node_id=1, on=False), sensor])
    await manager.auto_add()
    manager.pairing_codes.save(QR, pc.DeviceInfo(node_id=1, product="GRILLPLATS"))
    runner = web.AppRunner(create_app(manager, password))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, runner, listener


async def open_page(p, base, password, errors):
    try:
        browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
    except Exception as err:   # brak pobranego Chromium
        pytest.skip(f"Chromium niedostępny: {err}")
    page = await browser.new_page(viewport={"width": 1200, "height": 1000})
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    if password:
        await page.goto(base + "/login")
        await page.fill("#password", password)
        await page.click("button")
        await page.wait_for_url(base + "/")
    return browser, page


async def test_toggle_reveal_and_add(tmp_path):
    manager, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            base = f"http://127.0.0.1:{listener.ports[0]}"
            browser, page = await open_page(p, base, PANEL_PASSWORD, errors)
            await page.goto(base + "/#parowanie")
            await wait_js(page, "document.getElementById('pairing-codes-count').textContent === '(1)'")
            # przełącznik domyślnie włączony; „i” rozwija objaśnienie (dostępny przycisk, także dotykiem)
            assert await page.is_checked("#save-code") and await page.is_enabled("#save-code")
            info = page.locator("#save-code-info")
            assert await info.get_attribute("aria-label") and await info.get_attribute("aria-expanded") == "false"
            assert await page.is_hidden("#save-code-help")
            await info.click()
            assert await page.is_visible("#save-code-help") and await info.get_attribute("aria-expanded") == "true"
            assert "config/pairing-codes.json" in await page.inner_text("#save-code-help")
            await page.uncheck("#save-code")
            await wait_js(page, "!document.getElementById('save-code').dataset.pending")
            assert manager.pairing_codes.enabled is False
            await page.check("#save-code")
            await wait_js(page, "!document.getElementById('save-code').dataset.pending")
            assert manager.pairing_codes.enabled is True
            # lista zapisanych kodów
            await page.click("#pairing-codes-details summary")
            await page.locator("#pairing-codes-list .row").first.wait_for()
            assert "sparowane z tą bramką" in await page.inner_text("#pairing-codes-list")

            # szczegóły kanału: Pokaż -> obraz QR (blob: pod CSP) i kod numeryczny
            await page.goto(base + "/#kanaly")
            row = page.locator("#devices .item").first
            await row.locator("button.more").click()
            box = page.locator("#devices .pcode")
            await box.wait_for()
            assert "Kod parowania: zapisany" in await box.inner_text()
            await box.get_by_role("button", name="Pokaż").click()
            await box.locator(".pcode-shown img").wait_for()
            await wait_js(page, "document.querySelector('#devices .pcode-shown img').naturalWidth > 100")
            assert "3497-011-2332" in await box.inner_text() and QR in await box.inner_text()
            await box.get_by_role("button", name="Ukryj").click()
            await wait_js(page, "!document.querySelector('#devices .pcode-shown')")

            # urządzenie bez kanału: Dodaj kod (prompt), z kontrolą cyfry kontrolnej
            cand = page.locator("#candidates .pcode")
            await cand.wait_for()
            assert "nie zapisany" in await cand.inner_text()
            answers = ["34970112333", "3497-011-2332"]
            page.on("dialog", lambda d: d.accept(answers.pop(0)))
            await cand.get_by_role("button", name="Dodaj kod").click()
            await wait_js(page, "document.querySelector('#candidates .pcode .notice.bad') !== null")
            assert "cyfra kontrolna" in await cand.inner_text()
            await cand.get_by_role("button", name="Dodaj kod").click()
            await wait_js(page, "document.querySelector('#candidates .pcode').innerText.includes('zapisany ')")
            entry = manager.pairing_codes.for_node(2)
            assert entry is not None and entry.source == "manual" and entry.payload is None
            assert "(tylko kod numeryczny)" in await cand.inner_text()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not [e for e in errors if "status of 400" not in e], errors   # 400 = celowo zły kod przy „Dodaj kod”


async def test_read_only_panel_has_no_codes(tmp_path):
    manager, runner, listener = await panel(tmp_path, None)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            base = f"http://127.0.0.1:{listener.ports[0]}"
            browser, page = await open_page(p, base, None, errors)
            await page.goto(base + "/#kanaly")
            await page.locator("#devices .item button.more").first.click()
            box = page.locator("#devices .pcode")
            await box.wait_for()
            assert await box.get_by_role("button", name="Pokaż").is_disabled()
            assert "Panel bez hasła" in await box.inner_text()
            await page.goto(base + "/#parowanie")
            assert await page.is_disabled("#save-code")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not [e for e in errors if "403" not in e], errors

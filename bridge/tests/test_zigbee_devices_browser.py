# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lista urządzeń Zigbee (zakładka Urządzenia) w prawdziwym Chromium pod CSP panelu: urządzenia z kanałami i bez,
powód braku kanału, rozwinięte szczegóły, przejście do wiersza kanału, panel bez hasła tylko do podglądu.

Urządzenia syntetyczne (zigbee_fakes.py). Bez Playwright i Chromium test jest pomijany (`M2S_CHROMIUM`);
zrzut ekranu trafia do katalogu z `M2S_SHOT_DIR`, gdy jest ustawiony."""

from __future__ import annotations

import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD, wait_js
from test_channels_browser import browser_or_skip
from test_zigbee_manager import finish, join, make
from zigbee_fakes import BULB2_IEEE, BULB_IEEE, FakeGateway, PLUG_IEEE, bulb_snapshot, contact_snapshot, plug_snapshot

FRESH_IEEE = "00:11:22:33:44:55:66:09"


async def panel(tmp_path, password):
    other = {**bulb_snapshot(BULB2_IEEE), "model": "Mystery", "logical_type": "EndDevice", "power_source": "Battery",
             "endpoints": {"1": {"profile": 260, "device_type": 0x0007, "in": {"0": {}, "1": {"33": 150}}, "out": []}}}
    fresh = {**contact_snapshot(), "ieee": FRESH_IEEE, "model": None, "initialized": False}
    gateway = FakeGateway([plug_snapshot(), other, fresh])
    manager, service, task = await make(tmp_path, gateway)
    await manager.start_zigbee_join(60, "none", "Lampka")
    await join(gateway, bulb_snapshot())
    runner = web.AppRunner(create_app(manager, password))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, task, runner, listener


async def login(page, base):
    await page.goto(base + "/login")
    await page.fill("#password", PANEL_PASSWORD)
    await page.click("button")
    await page.wait_for_url(base + "/")


async def test_zigbee_device_list(tmp_path):
    manager, task, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    violations: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda m: violations.append(m.text)
                    if "Content Security Policy" in m.text or "Refused" in m.text else None)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await login(page, base)
            await page.goto(base + "/#parowanie")
            await wait_js(page, "document.querySelectorAll('#zb-devices .item').length === 4", 8000)
            assert await page.locator("#zb-dev-count").inner_text() == "4"
            await page.click("#pair-zigbee")
            assert await page.is_hidden("#commission-form")
            assert "Sieć otwarta jeszcze" in await page.locator("#zb-join-button").inner_text()
            await page.click("#zb-join-stop")
            await page.locator("#zb-join-button:enabled").wait_for(timeout=5000)
            assert await page.locator("#zb-join-button").inner_text() == "Otwórz sieć na 5 min"
            assert await page.is_hidden("#zigbee-radio")
            await page.click("#zigbee-panel a")
            await page.wait_for_selector("#zigbee-radio")
            assert await page.is_hidden("#zb-join-form")
            await page.click("#main-nav [data-tab=parowanie]")
            await page.click("#pair-matter")
            assert await page.is_visible("#commission-form")
            assert await page.is_hidden("#zb-join-form")
            plug = page.locator(f'#zb-devices .item[data-ieee="{PLUG_IEEE}"]')
            assert (await plug.locator(".chan").inner_text()).split() == ["kanał", "0,1"]
            assert "router · zasilanie sieciowe · Zigbee 00:11:22:33:44:55:66:01" in await plug.inner_text()
            assert "kanał 0 „Plug Z1”" in await plug.inner_text()
            lamp = page.locator(f'#zb-devices .item[data-ieee="{BULB_IEEE}"]')
            assert "bez kanału: bez kanału SUPLA (wybór w panelu)" in await lamp.inner_text()
            assert await lamp.locator("button", has_text="Znajdź").count() == 1
            mystery = page.locator(f'#zb-devices .item[data-ieee="{BULB2_IEEE}"]')
            assert "typ urządzenia jeszcze nieobsługiwany" in await mystery.inner_text()
            fresh = page.locator(f'#zb-devices .item[data-ieee="{FRESH_IEEE}"]')
            assert await fresh.locator(".badge", has_text="nierozpoznane").count() == 1
            # szczegóły: przycisk dodania kanału dla światła bez kanału, usuwanie zablokowane dla gniazdka z kanałami
            await lamp.locator("button.more").click()
            await wait_js(page, f"!!document.querySelector('#zb-devices .item[data-ieee=\"{BULB_IEEE}\"] .details')", 4000)
            assert await lamp.locator("button", has_text="Dodaj kanał: światło z regulacją bieli, ep 1").is_enabled()
            await plug.locator("button.more").click()
            await wait_js(page, f"!!document.querySelector('#zb-devices .item[data-ieee=\"{PLUG_IEEE}\"] .details')", 4000)
            assert await plug.locator("button", has_text="Usuń z sieci Zigbee").is_disabled()
            details = await plug.locator(".details").inner_text()
            assert "LQI 200" in details and "kanał 1 „Plug Z1 - licznik”" in details and "object" not in details
            # rozwinięcie przetrwa odświeżenie listy (co 2 s)
            await page.wait_for_timeout(2500)
            assert await lamp.locator(".details").count() == 1
            if os.environ.get("M2S_SHOT_DIR"):
                await page.locator("#zigbee-devices-section").screenshot(path=os.path.join(os.environ["M2S_SHOT_DIR"], "zigbee-devices.png"))
            # odnośnik do kanału: zakładka Kanały z rozwiniętym wierszem licznika
            await plug.locator("a", has_text="kanał 1").first.click()
            await wait_js(page, "location.hash === '#kanaly'", 4000)
            meter = manager.config.devices[1]
            assert meter.type == "meter"
            row = page.locator(f'#devices .item[data-key="{meter.name}"]')
            assert await row.locator(".details").count() == 1
            # filtr listy
            await page.goto(base + "/#parowanie")
            await wait_js(page, "!document.getElementById('zb-dev-filter').hidden", 8000)
            await page.fill("#zb-dev-filter", "mystery")
            await wait_js(page, "document.querySelectorAll('#zb-devices .item').length === 1", 4000)
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
        await finish(task)
    assert not violations, violations
    assert not errors, errors


async def test_zigbee_device_list_read_only_without_password(tmp_path):
    manager, task, runner, listener = await panel(tmp_path, None)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            page.on("pageerror", lambda err: errors.append(str(err)))
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/#parowanie")
            await wait_js(page, "document.querySelectorAll('#zb-devices .item').length === 4", 8000)
            lamp = page.locator(f'#zb-devices .item[data-ieee="{BULB_IEEE}"]')
            assert await lamp.locator("button", has_text="Znajdź").is_disabled()
            await lamp.locator("button.more").click()
            await wait_js(page, f"!!document.querySelector('#zb-devices .item[data-ieee=\"{BULB_IEEE}\"] .details')", 4000)
            for label in ("Dodaj kanał", "Zmień nazwę", "Rozpoznaj ponownie", "Usuń z sieci Zigbee"):
                assert await lamp.locator("button", has_text=label).is_disabled(), label
            assert await lamp.locator("a", has_text="Diagnostyka").count() == 1
            if os.environ.get("M2S_SHOT_DIR"):
                await page.locator("#zigbee-devices-section").screenshot(path=os.path.join(os.environ["M2S_SHOT_DIR"], "zigbee-devices-phone.png"))
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
        await finish(task)
    assert not errors, errors

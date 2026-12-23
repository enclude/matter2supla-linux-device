# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lista urządzeń Zigbee (zakładka Urządzenia) w prawdziwym Chromium pod CSP panelu: urządzenia z kanałami i bez,
powód braku kanału, rozwinięte szczegóły, przejście do wiersza kanału, panel bez hasła tylko do podglądu.
Na telefonie także formularze parowania i przewijanie do list Matter oraz Zigbee.

Urządzenia syntetyczne (zigbee_fakes.py). Bez Playwright i Chromium test jest pomijany (`M2S_CHROMIUM`);
zrzut ekranu trafia do katalogu z `M2S_SHOT_DIR`, gdy jest ustawiony."""

from __future__ import annotations

import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD, make_node, wait_js
from test_channels_browser import browser_or_skip
from test_manager import FakeClient
from test_zigbee_manager import finish, join, make
from zigbee_fakes import BULB2_IEEE, BULB_IEEE, FakeGateway, Info, PLUG_IEEE, bulb_snapshot, contact_snapshot, plug_snapshot

FRESH_IEEE = "00:11:22:33:44:55:66:09"


async def panel(tmp_path, password):
    other = {**bulb_snapshot(BULB2_IEEE), "model": "Mystery", "logical_type": "EndDevice", "power_source": "Battery",
             "endpoints": {"1": {"profile": 260, "device_type": 0x0007, "in": {"0": {}, "1": {"33": 150}}, "out": []}}}
    fresh = {**contact_snapshot(), "ieee": FRESH_IEEE, "model": None, "initialized": False}
    gateway = FakeGateway([plug_snapshot(), other, fresh])
    manager, service, task = await make(tmp_path, gateway)
    gateway.application_controller.device_transmission = {PLUG_IEEE: {
        "sent": 9, "failed": 3, "traffic": {
            "basic_read": {"sent": 7, "failed": 3, "APS 0xA7": 1, "APS 0xD0": 2},
            "default_response": {"sent": 2, "failed": 0},
        },
    }}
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
            service = manager.zigbee
            service._join_entry(FRESH_IEEE, "joining")
            service.gateway.application_controller.radio_listeners[0].device_init_failure(
                Info(ieee=FRESH_IEEE, node_desc=None)
            )
            await page.evaluate("refresh()")
            status = page.locator("#zb-joining li", has_text=FRESH_IEEE)
            assert "nie udało się odczytać opisu urządzenia" in await status.inner_text()
            both = await status.inner_text()
            assert "Jeśli urządzenie jest na baterii, wybudź" in both
            assert "Jeśli jest zasilane z sieci elektrycznej, zresetuj" in both
            service._note_capability(FRESH_IEEE, 0x8E)
            await page.evaluate("refresh()")
            await page.locator("#zb-joining li", has_text="Urządzenie zasilane z sieci").wait_for(timeout=5000)
            assert "bater" not in await status.inner_text()
            service._note_capability(FRESH_IEEE, 0x80)
            await page.evaluate("refresh()")
            await page.locator("#zb-joining li", has_text="Urządzenie na baterii").wait_for(timeout=5000)
            assert "zresetuj" not in await status.inner_text()
            # Kolejne dołączenia po ponad 45 s: status „dołącza…”, ale już ze wskazówką.
            service._join_entry(FRESH_IEEE, "joining")
            await page.evaluate("refresh()")
            await page.locator("#zb-joining li", has_text="dołącza…").wait_for(timeout=5000)
            assert "wybudź" not in await status.inner_text()
            service.joining[FRESH_IEEE]["_since"] -= 60
            service._join_entry(FRESH_IEEE, "joining")
            await page.evaluate("refresh()")
            await page.locator("#zb-joining li", has_text="Trwa to dłużej niż zwykle").wait_for(timeout=5000)
            assert "dołącza…" in await status.inner_text() and "wybudź" in await status.inner_text()
            service.joining.pop(FRESH_IEEE)
            service._join_retrying(FRESH_IEEE)
            await page.evaluate("refresh()")
            await page.locator("#zb-joining li", has_text="ponowne rozpoznawanie").wait_for(timeout=5000)
            assert "nie udało" not in await status.inner_text()
            assert "Akcje → Piloty" in await status.locator('a[href="#akcje"]').inner_text()
            await page.click("#zb-join-stop")
            await page.locator("#zb-join-button:enabled").wait_for(timeout=5000)
            assert await page.locator("#zb-join-button").inner_text() == "Otwórz sieć na 5 min"
            assert "bez ponownego otwierania" in await page.locator("#pair-zigbee-state").inner_text()
            assert await page.is_hidden("#zb-join-duration")
            service.joining.pop(FRESH_IEEE)
            assert await page.is_hidden("#zigbee-radio")
            await page.click('#zigbee-panel a[href="#zigbee"]')
            await page.wait_for_selector("#zigbee-radio")
            assert await page.is_hidden("#zb-join-form")
            await page.click("#main-nav [data-tab=parowanie]")
            await page.click("#pair-matter")
            assert await page.is_visible("#commission-form")
            assert await page.is_hidden("#zb-join-form")
            plug = page.locator(f'#zb-devices .item[data-ieee="{PLUG_IEEE}"]')
            # Dwa odświeżenia w tle nie mogą usuwać tekstu zaznaczonego do skopiowania.
            title = await plug.locator(".title").element_handle()
            selected = await title.evaluate("e => {getSelection().selectAllChildren(e); return getSelection().toString()}")
            assert selected
            await page.wait_for_timeout(4300)
            assert await page.evaluate("getSelection().toString()") == selected
            await page.evaluate("getSelection().removeAllRanges()")
            await page.wait_for_function("e => !e.isConnected", arg=title, timeout=6000)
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
            assert "Odczyt Basic" in details and "Błędy: 3 z 7 wysyłek" in details
            assert "brak potwierdzenia: 1" in details and "nie znaleziono trasy: 2" in details
            assert "Odpowiedź domyślna ZCL" not in details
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


async def test_pairing_forms_and_device_shortcuts_on_mobile(tmp_path):
    manager, task, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    try:
        await manager.start_zigbee_join(0)
        client = FakeClient()
        manager.matter_client = client
        await manager.core.matter_connected(client, [make_node(on=False)])
        radio = "ezsp"
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page.on("pageerror", lambda err: errors.append(str(err)))

            async def state(route):
                data = await (await route.fetch()).json()
                data["zigbee"]["radio"] = radio
                await route.fulfill(json=data)

            await page.route("**/api/state", state)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await login(page, base)
            await page.goto(base + "/#parowanie")
            expect = playwright_api.expect
            heading = page.locator("#pair-heading")
            await expect(heading).to_have_text("Dodaj urządzenie Matter")
            await expect(page.locator("#commission-target")).to_be_visible()
            await expect(page.locator("#commission-name")).to_be_visible()
            await expect(page.locator("#network-only")).to_be_hidden()
            await expect(page.locator("#commission-target")).to_have_value("channel")
            await expect(page.locator("#pair-matter-list")).to_be_visible()
            await expect(page.locator("#pair-zigbee-list")).to_be_visible()
            await expect(page.locator("#matter-dev-count")).to_have_text("1")
            await expect(page.locator("#zb-dev-count")).to_have_text("4")
            assert await page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")

            await page.locator("#commission-target").select_option("none")
            await page.locator("#commission-name").fill("Test Matter")
            code = "34970112332"  # kod z testów, bez urządzenia
            await page.locator("#code").fill(code)
            await page.locator("#pair-zigbee").click()
            await expect(heading).to_have_text("Dodaj urządzenie Zigbee")
            await expect(page.locator("#commission-form")).to_be_hidden()
            await expect(page.locator("#zb-join-target")).to_be_visible()
            await expect(page.locator("#zb-join-name")).to_be_visible()
            await expect(page.locator("#zb-join-target")).to_have_value("channel")
            await expect(page.locator("#zb-ziggurat-hint")).to_be_hidden()
            assert await page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
            radio = "ziggurat"
            await expect(page.locator("#zb-ziggurat-hint")).to_be_visible()
            radio = "m2s-ncp"
            await expect(page.locator("#zb-ziggurat-hint")).to_be_hidden()

            # Obie listy są dostępne podczas parowania Zigbee, a skrót przewija do nagłówka listy.
            for protocol in ("matter", "zigbee"):
                await page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                shortcut = page.locator(f"#pair-{protocol}-list")
                await expect(shortcut).to_be_in_viewport(ratio=1)
                await shortcut.tap()
                await wait_js(page, "window.scrollY > 0", timeout=5000)
                await expect(page.locator(f"#{protocol}-devices-section h2")).to_be_in_viewport(ratio=1)
                await expect(page.locator("#tab-parowanie")).to_be_visible()
                await expect(heading).to_have_text("Dodaj urządzenie Zigbee")

            await page.locator("#zb-join-target").select_option("none")
            await page.locator("#zb-join-name").fill("Test Zigbee")
            async with page.expect_response("**/api/zigbee/permit") as pending:
                await page.locator("#zb-join-button").click()
            response = await pending.value
            assert response.ok
            assert response.request.post_data_json == {"seconds": 300, "target": "none", "name": "Test Zigbee"}
            await expect(page.locator("#zb-join-name")).to_have_value("")
            await expect(page.locator("#zb-join-stop")).to_be_visible()

            await page.locator("#pair-matter").click()
            await expect(heading).to_have_text("Dodaj urządzenie Matter")
            await expect(page.locator("#zb-join-form")).to_be_hidden()
            await expect(page.locator("#commission-target")).to_have_value("none")
            await expect(page.locator("#commission-name")).to_have_value("Test Matter")
            await expect(page.locator("#code")).to_have_value(code)
            async with page.expect_response("**/api/commission") as pending:
                await page.locator("#commission-button").click()
            response = await pending.value
            assert response.ok
            assert response.request.post_data_json == {
                "code": code, "network_only": True, "target": "none", "name": "Test Matter",
            }
            await expect(page.locator("#commission-status")).to_have_text("Sparowano.")
            await expect(page.locator("#code")).to_have_value("")
            await expect(page.locator("#commission-name")).to_have_value("")
            assert ("commission_with_code", {"code": code, "network_only": True}) in client.calls
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
        await finish(task)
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


async def test_driver_without_channel_creates_and_joins_ww_group(tmp_path):
    from zigbee_fakes import dimmer_snapshot

    driver = dimmer_snapshot()
    driver.update(manufacturer="IKEA of Sweden", model="TRADFRI Driver 10W")
    driver["endpoints"]["1"] = driver["endpoints"].pop("11")
    gateway = FakeGateway([driver, dimmer_snapshot() | {"ieee": BULB2_IEEE}])
    manager, _, task = await make(tmp_path, gateway, auto_add=False)
    await manager.auto_add()
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915})
            page.set_default_timeout(5000)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            for model in ("TRADFRI Driver 10W", "Bulb W"):
                await page.goto(base + "/#kanaly")
                row = page.locator("#candidates .item", has_text=model)
                await row.get_by_text("Szczegóły", exact=True).click()
                await row.get_by_text("Przypisz do grupy").click()
                options = await page.locator("#lamp-group-target option").all_inner_texts()
                if model == "TRADFRI Driver 10W":
                    assert options == ["Nowa grupa WW"]
                    await page.fill("#lamp-group-caption", "Półki")
                    assert "Powstanie jeden" in await page.inner_text("#lamp-group-hint")
                else:
                    assert options == ["Półki · WW", "Nowa grupa WW"]
                    assert "zachowa kanał" in await page.inner_text("#lamp-group-hint")
                await page.click("#lamp-group-submit")
                await page.wait_for_url(base + "/#grupy")
                await page.locator("#groups summary", has_text="Półki").wait_for()
            group, = manager.config.devices
            assert group.type == "light_dimmer_group" and group.supla_channel == 0
            assert [ep for _, ep in group.members] == [1, 11]
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
        await finish(task)

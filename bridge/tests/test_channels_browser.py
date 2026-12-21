# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lista kanałów w prawdziwym Chromium (bez okna): suwaki w wierszu, wysyłka z opóźnieniem, lista nie jest
przebudowywana w trakcie przesuwania, pigułki filtrów, panel bez hasła tylko do podglądu.

Kontroler Matter to atrapa z żarówką KAJPLATS ze zrzutu. Bez Playwright i Chromium test jest pomijany
(ścieżka do Chromium w `M2S_CHROMIUM`)."""

from __future__ import annotations

import asyncio
import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.config import parse_config, zigbee_key
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD, make_node
from test_device_settings import SettingsClient, fixture_node
from test_manager import FakeMqtt


async def panel(tmp_path, password, *, auto_add=True):
    manager = Manager(parse_config({"auto_add": auto_add}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    lamp = fixture_node("ikea-kajplats-e27-ws.json", 3)
    client = SettingsClient([lamp])
    manager.matter_client = client
    await manager.core.matter_connected(client, [lamp])
    await manager.auto_add()
    runner = web.AppRunner(create_app(manager, password))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, client, runner, listener


async def browser_or_skip(p):
    try:
        return await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
    except Exception as err:   # brak pobranego Chromium
        pytest.skip(f"Chromium niedostępny: {err}")


MOVE = """([id, values]) => { const s = document.getElementById(id);
  for (const v of values) { s.value = v; s.dispatchEvent(new Event('input', { bubbles: true })); } }"""


async def test_inline_sliders(tmp_path):
    manager, client, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    sent: list[dict] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("request", lambda r: sent.append(r.post_data_json) if r.method == "POST" and r.url.endswith("/light") else None)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            dev = manager.config.devices[0]
            row = page.locator(".item", has_text=dev.caption or dev.name).first
            await row.locator(".ctls input[type=range]").first.wait_for()
            # suwaki w wierszu, z etykietami, bez rozwijania szczegółów
            assert await row.locator(".ctls label").all_inner_texts() == ["Jasność", "Biel"]
            assert await row.locator(".switch input[role=switch]").count() == 1
            assert not await page.locator("#chip-all").is_hidden()
            # urządzenie Matter z oznaczeniem; pigułka „Matter” tylko przy kanałach obu rodzajów
            assert await row.locator(".title .badge.matter").inner_text() == "Matter"
            assert await page.locator("#chip-matter").count() == 0
            bright = f"sl-{dev.name}-brightness"
            assert "%" not in await row.locator(".sum").inner_text()
            assert "węzeł" not in await row.inner_text()
            # seria ruchów: jedno polecenie po zatrzymaniu, z ostatnią wartością
            await page.evaluate(MOVE, [bright, [20, 30, 40, 55]])
            assert sent == []
            await page.wait_for_timeout(600)
            assert sent == [{"brightness": 55}]
            # w trakcie przesuwania (i chwilę po nim) lista nie jest przebudowywana - suwak zostaje tym samym elementem
            handle = await page.query_selector("#" + bright)
            before = len(sent)
            for value in range(60, 84, 2):   # 12 ruchów co 0,2 s - dłużej niż odświeżanie co 2 s
                await page.evaluate(MOVE, [bright, [value]])
                await page.wait_for_timeout(200)
            assert await handle.evaluate("e => e.isConnected")
            await page.wait_for_timeout(400)
            # przy długim przeciąganiu polecenie najwyżej co 0,7 s, a na końcu ostatnia wartość
            assert sent[-1] == {"brightness": 82} and 2 <= len(sent) - before <= 5, sent[before:]
            # po bezczynności lista odświeża się znowu
            await page.wait_for_function("e => !e.isConnected", arg=handle, timeout=6000)
            calls = [args for name, args in client.calls if name == "device_command" and args[3] == "MoveToLevelWithOnOff"]
            assert calls, client.calls
            # pigułki z liczbą kanałów; wybór filtruje listę i zostaje zapamiętany
            assert await page.locator("#chip-lights").inner_text() == "Światła1"
            await page.click("#chip-lights")
            assert await page.locator("#chip-lights").get_attribute("aria-pressed") == "true"
            assert await row.is_visible()
            assert await page.evaluate("localStorage.getItem('m2s-chip')") == "lights"
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_phone_menu_and_matter_list(tmp_path):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 320, "height": 720}, has_touch=True, is_mobile=True)
            page.on("pageerror", lambda err: errors.append(str(err)))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.locator("#devices .item").first.wait_for()
            assert await page.locator("#main-nav button:visible").count() == 4
            height = await page.locator("#main-nav").evaluate("nav => nav.offsetHeight")
            await page.click("#menu-toggle")
            await page.keyboard.press("Escape")
            assert await page.is_hidden("#more-nav")
            await page.click("#menu-toggle")
            await page.click("#main-nav [data-tab=system]")
            assert await page.is_hidden("#more-nav")
            await page.click("#settings-nav [data-tab=aktualizacje]")
            assert await page.is_visible("#tab-aktualizacje")
            assert await page.locator("#main-nav").evaluate("nav => nav.offsetHeight") == height
            await page.click("#main-nav [data-tab=kanaly]")
            await page.click("#add-device")
            assert await page.is_hidden("#protocols")
            assert await page.is_visible("#commission-form")
            assert await page.locator("#matter-dev-count").inner_text() == "1"
            await page.click("#matter-devices button")
            assert await page.is_visible("#devices .details")
            assert "węzeł" in await page.locator("#devices .details").inner_text()
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


@pytest.mark.parametrize("subdevice_id, other_channels", [(None, []), (7, []), (7, [14, 16])])
async def test_remove_supla_confirms_subdevice_channels(tmp_path, subdevice_id, other_channels):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    dev = manager.config.devices[0]
    channels = [dev.supla_channel, *other_channels] if subdevice_id else []
    dialogs = []
    requests = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()

            async def status(route):
                data = await (await route.fetch()).json()
                state = next(d for d in data["devices"] if d["name"] == dev.name)
                state.update(subdevice_id=subdevice_id, subdevice_channels=channels)
                await route.fulfill(json=data)

            async def remove(route):
                requests.append(route.request.post_data_json)
                await route.fulfill(json={"ok": True, "message": "Kanały wycofane"})

            async def answer(dialog):
                dialogs.append((dialog.type, dialog.message))
                await dialog.accept()

            await page.route("**/api/state", status)
            await page.route("**/api/devices/*/remove-supla", remove)
            page.on("dialog", answer)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            row = page.locator("#devices .item", has_text=dev.caption or dev.name).first
            await row.get_by_role("button", name="Szczegóły").click()
            group = row.get_by_role("button", name="Zamień w grupę")
            separate = row.get_by_role("link", name="utworzyć osobną grupę")
            if subdevice_id:
                assert await group.count() == 0
                assert await separate.get_attribute("href") == "#grupy"
            else:
                assert await group.is_visible()
                assert await separate.count() == 0
            async with page.expect_response("**/api/devices/*/remove-supla"):
                await row.get_by_role("button", name="Usuń z SUPLA…").click()
            assert requests == [{"confirm": True, "subdevice_channels": channels}]
            kind, message = dialogs[0]
            assert kind == "confirm"
            if other_channels:
                assert f"kanały {', '.join(map(str, channels))}" in message
                assert "SUPLA Cloud usuwa razem wszystkie kanały tego podurządzenia" in message
            else:
                assert f"Usunąć kanał {dev.supla_channel}" in message
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


async def test_inline_controls_read_only_without_password(tmp_path):
    manager, client, runner, listener = await panel(tmp_path, None)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda err: errors.append(str(err)))
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/#kanaly")
            dev = manager.config.devices[0]
            row = page.locator(".item", has_text=dev.caption or dev.name).first
            await row.locator(".ctls input[type=range]").first.wait_for()
            for slider in await row.locator(".ctls input[type=range]").all():
                assert await slider.is_disabled()
            assert await row.locator(".switch input").is_disabled()
            assert client.calls == [] or all(name != "device_command" for name, _ in client.calls)
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_panel_works_under_content_security_policy(tmp_path):
    """R4 L10: CSP z nonce dla skryptu i stylu, skróty atrybutów style - żadna zakładka nie łamie zasad."""
    manager, client, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    await manager.core.handle_event("node_added", fixture_node("ikea-grillplats-plug.json", 2))
    await manager.auto_add()
    violations: list[str] = []
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            page.on("console", lambda m: violations.append(m.text)
                    if "Content Security Policy" in m.text or "Refused" in m.text else None)
            page.on("pageerror", lambda err: errors.append(str(err)))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            response = await page.goto(base + "/login")
            assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            response = await page.goto(base + "/")
            headers = response.headers
            assert "script-src 'nonce-" in headers["content-security-policy"]
            assert headers["x-frame-options"] == "DENY" and headers["x-content-type-options"] == "nosniff"
            for tab in ("kanaly", "grupy", "energia", "radia", "mapa", "akcje", "parowanie", "system",
                        "aktualizacje", "logi"):
                await page.click(f'.tabs button[data-tab="{tab}"]')
                await asyncio.sleep(0.3)
            # atrybut style="margin-left:auto" działa (skrót w style-src)
            assert await page.evaluate("getComputedStyle(document.getElementById('logout')).marginLeft") != "0px"
            # zmiana (POST z nagłówkiem Origin) dalej przechodzi ochronę przed CSRF
            dev = manager.config.devices[0]
            status = await page.evaluate("""async (name) => (await fetch('/api/devices/' + name + '/caption',
                { method: 'POST', headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ caption: 'Lampa' }) })).status""", dev.name)
            assert status == 200
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not violations, violations
    assert not errors, errors


BADGE_STYLE = """(sel) => { const s = getComputedStyle(document.querySelector(sel));
  return [s.backgroundColor, s.color]; }"""


async def test_transport_badges(tmp_path):
    """Kanał Matter z oznaczeniem „Matter”, kanał Zigbee z „Zigbee”, w barwach znaków w jasnym i ciemnym motywie;
    pigułki filtrów obu rodzajów, kropki w pigułkach nagłówka."""
    from test_device_settings_browser import panel as mixed_panel
    manager, _, task, runner, listener = await mixed_panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            for scheme, matter_colors in (("light", ["rgb(19, 25, 38)", "rgb(243, 255, 255)"]),
                                          ("dark", ["rgb(243, 255, 255)", "rgb(19, 25, 38)"])):
                page = await browser.new_page(viewport={"width": 390, "height": 844}, color_scheme=scheme)
                page.on("pageerror", lambda err: errors.append(str(err)))
                base = f"http://127.0.0.1:{listener.ports[0]}"
                await page.goto(base + "/login")
                await page.fill("#password", PANEL_PASSWORD)
                await page.click("button")
                await page.wait_for_url(base + "/")
                await page.goto(base + "/#kanaly")
                matter = next(d for d in manager.config.devices if d.transport == "matter" and d.type != "meter")
                zigbee = next(d for d in manager.config.devices if d.transport == "zigbee")
                mrow = page.locator("#devices .item", has_text=matter.caption or matter.name).first
                zrow = page.locator("#devices .item", has_text=zigbee.caption or zigbee.name).first
                await mrow.locator(".title .badge").first.wait_for()
                assert await mrow.locator(".title .badge").all_inner_texts() == ["Matter"]
                assert await zrow.locator(".title .badge").all_inner_texts() == ["Zigbee"]
                assert await page.evaluate(BADGE_STYLE, "#devices .badge.matter") == matter_colors
                assert await page.evaluate(BADGE_STYLE, "#devices .badge.zigbee") == ["rgb(109, 63, 196)", "rgb(255, 255, 255)"]
                # filtr według rodzaju radia
                assert await page.locator("#chip-matter").inner_text() == "Matter1"
                await page.click("#chip-zigbee")
                await zrow.wait_for()
                assert await page.locator("#devices .item", has_text=matter.caption or matter.name).count() == 0
                await page.click("#chip-all")
                assert await page.locator("#pills .pill .tr-dot.matter").count() == 1
                assert await page.locator("#pills .pill .tr-dot.zigbee").count() == 1
                await page.close()
            await browser.close()
    finally:
        task.cancel()
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_energy_tab_and_disabled_zigbee_map(tmp_path):
    _, _, runner, listener = await panel(tmp_path, None)
    meter = False
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            page.set_default_timeout(6000)

            async def status(route):
                data = await (await route.fetch()).json()
                if meter:
                    data["devices"].append(dict(name="licznik", type="meter", supla_channel=1, detached=True,
                                                caption="Licznik", state="unavailable"))
                await route.fulfill(json=data)

            await page.route("**/api/state", status)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/#energia")
            await page.wait_for_url(base + "/#kanaly")
            assert await page.locator("#nav-energy").is_hidden()
            await page.goto(base + "/#mapa")
            await page.locator("#tab-mapa").wait_for()
            assert await page.locator("#map-net").is_hidden()
            meter = True
            await page.evaluate("refresh()")
            await page.locator("#nav-energy").click()
            await page.locator("#tab-energia").wait_for()
            await page.reload()
            await page.locator("#tab-energia").wait_for()
            meter = False
            await page.evaluate("refresh()")
            await page.wait_for_url(base + "/#kanaly")
            assert await page.locator("#nav-energy").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


async def test_imported_devices_without_channels(tmp_path):
    manager, client, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    try:
        for node in [make_node(8, on=None, available=False), make_node(9, on=None), make_node(10)]:
            await manager.core.handle_event("node_added", node)
        assert not await manager.auto_add()
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            await page.locator("#candidates-hint-offline a").wait_for()
            assert "Online: 3 z 4. Sterowanie bez kanału: 2." in await page.inner_text("#candidates-summary")
            assert await page.locator("#candidates-hint-offline a").get_attribute("href") == "#radia"
            assert await page.locator("#candidates-hint-unsupported").is_hidden()
            assert "Online -" in await page.inner_text("#candidates")
            assert "Offline -" in await page.inner_text("#candidates")
            assert "Sparuj urządzenie" not in await page.inner_text("#devices")
            rows = page.locator("#candidates .item")
            assert await rows.locator("input[role=switch]").count() == 2
            await page.fill("#candidate-filter", "kajplats")
            assert await rows.count() == 1
            assert " Matter" in await rows.locator("h3.title").text_content()
            assert "Jasność " in await rows.locator(".sl").first.text_content()
            await page.fill("#candidate-filter", "brak dopasowania")
            assert await rows.count() == 0
            await page.fill("#candidate-filter", "")
            lamp = rows.filter(has_text="KAJPLATS")
            assert await lamp.get_by_role("button", name="Dodaj kanał").is_visible()
            assert await lamp.locator(".ctls input").count() == 2
            await lamp.get_by_role("button", name="Szczegóły").click()
            for label in ("Zmień nazwę", "Diagnostyka", "Usuń z kontrolera"):
                assert await lamp.get_by_text(label, exact=True).is_visible()
            await lamp.locator(".switch").click()
            await page.wait_for_timeout(300)
            assert any(name == "device_command" and args[0] == 3 for name, args in client.calls)
            assert not manager.config.devices
            await manager.create_group("Salon", [(3, 1)])
            await page.locator("#devices .members summary").click()
            assert await lamp.count() == 0
            child = page.locator("#devices .members .child")
            assert await child.locator(".ctls input").first.is_visible()
            assert await child.get_by_role("button", name="Dodaj kanał").is_visible()
            await manager.create_virtual("virtual_switch", "Próba")
            await page.click("#chip-virtual")
            assert await lamp.locator(".ctls input").first.is_visible()
            await page.click("#chip-all")
            assert await lamp.count() == 0
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


@pytest.mark.parametrize("width", [320, 412, 1440])
async def test_zigbee_switch_status_during_refresh(tmp_path, monkeypatch, width):
    manager, client, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    plug = zigbee_key("00:11:22:33:44:55:66:01")
    lamp = zigbee_key("00:11:22:33:44:55:66:02")
    plug_attrs = {"0/40/3": "Gniazdko testowe", "1/3/0": 0, "1/6/0": False}
    lamp_attrs = {"0/40/3": "Lampa testowa", "1/6/0": True, "1/8/0": 120, "1/768/7": 370}
    releases = [asyncio.Event() for _ in range(3)]
    lamp_release = asyncio.Event()
    plug_calls = []
    error = "Zigbee: brak potwierdzenia odbioru (0xA7). <b>Sprawdź połączenie.</b>"
    try:
        await manager.core.zigbee_connected(client, {
            plug: {"available": True, "attributes": plug_attrs},
            lamp: {"available": True, "attributes": lamp_attrs},
        })
        lamp_device = await manager.add_device(lamp, 1)
        plug_name = next(c["control"]["name"] for c in manager.snapshot()["candidates"] if c["node_id"] == str(plug))

        async def command(name, value):
            if name == lamp_device.name:
                assert value == "off"
                await lamp_release.wait()
                await manager.core.zigbee_node(lamp, {"available": True, "attributes": {**lamp_attrs, "1/6/0": False}})
            else:
                assert name == plug_name
                plug_calls.append(value)
                await releases[len(plug_calls) - 1].wait()
                raise ManagerError(error)

        monkeypatch.setattr(manager, "device_command", command)
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 900}, has_touch=width < 720, is_mobile=width < 720)
            page.set_default_timeout(6000)
            dialogs = []

            async def close_dialog(dialog):
                dialogs.append(dialog.message)
                await dialog.dismiss()

            page.on("dialog", close_dialog)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            row = page.locator("#candidates .item", has_text="Gniazdko testowe")
            switch = row.get_by_role("switch")
            summary = row.locator(".sum")
            status = row.get_by_role("status")
            expect = playwright_api.expect
            await expect(summary).to_have_text("wyłączone")
            assert await summary.evaluate("""e => {
              const range = document.createRange();
              range.selectNodeContents(e);
              return range.getClientRects().length === 1;
            }""")
            assert await row.locator(".line").evaluate("e => e.scrollWidth <= e.clientWidth")

            await switch.click()
            await expect(status).to_have_text("Włączanie…")
            await expect(switch).to_be_disabled()
            await expect(switch).not_to_be_checked()
            await row.locator(".switch").click(force=True)  # ponowne kliknięcie w obszar zablokowanego przełącznika
            old_row = await row.element_handle()
            await page.wait_for_function("e => !e.isConnected", arg=old_row)
            await expect(status).to_have_text("Włączanie…")
            await expect(switch).to_be_disabled()
            assert plug_calls == ["on"]

            lamp_row = page.locator("#devices .item", has_text="Lampa testowa")
            other = lamp_row.get_by_role("switch")
            await other.click()
            await expect(lamp_row.locator(".switch-status").get_by_role("status")).to_have_text("Wyłączanie…")
            await expect(other).to_be_checked()
            lamp_release.set()
            await expect(other).not_to_be_checked()
            await expect(other).to_be_enabled()
            await expect(status).to_have_text("Włączanie…")

            releases[0].set()
            await expect(status).to_have_text(error)
            await expect(status.locator("b")).to_have_count(0)
            old_row = await row.element_handle()
            await page.wait_for_function("e => !e.isConnected", arg=old_row)
            await expect(status).to_have_text(error)
            await expect(summary).to_have_text("wyłączone")
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            await switch.click()
            await expect(status).to_have_text("Włączanie…")
            releases[1].set()
            await expect(status).to_have_text(error)
            await row.get_by_role("button", name="Zamknij komunikat: Gniazdko testowe").click()
            await expect(status).to_be_empty()

            await switch.click()
            await expect(status).to_have_text("Włączanie…")
            releases[2].set()
            await expect(status).to_have_text(error)
            await manager.core.zigbee_node(plug, {"available": True, "attributes": {**plug_attrs, "1/6/0": True}})
            await expect(switch).to_be_checked()
            await expect(status).to_be_empty()
            assert plug_calls == ["on", "on", "on"]
            assert not dialogs
            await browser.close()
    finally:
        lamp_release.set()
        for release in releases:
            release.set()
        await listener.close()
        await runner.cleanup()


async def test_manual_grillplats_pair_and_dual_relay_choice(tmp_path):
    from test_meter import plug_node
    from test_relay_cover import relay_node

    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    try:
        for node in (plug_node(), relay_node()):
            await manager.core.handle_event("node_added", node)
        await manager.auto_add()
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915})
            page.set_default_timeout(5000)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            rows = page.locator("#candidates .item", has_text="Dual Relay")
            await rows.first.wait_for()
            assert await rows.count() == 2
            assert await rows.get_by_text("Dodaj kanał", exact=True).count() == 2
            assert not await page.get_by_text("Dodaj jako roletę", exact=True).count()
            await rows.first.get_by_text("Szczegóły", exact=True).click()
            await rows.first.get_by_text("Dodaj jako roletę", exact=True).wait_for()
            assert not manager.config.devices
            paired = page.get_by_text("Dodaj z licznikiem", exact=True)
            meter = page.get_by_text("Dodaj licznik", exact=True)
            assert await paired.count() == 1
            assert await meter.count() == 0
            # Po wcześniejszym dodaniu samego gniazdka nadal można dodać brakujący licznik.
            await page.evaluate("""() => {
              const candidates = lastState.candidates.filter(c => !c.with_meter);
              renderCandidates({...lastState, candidates}, new Set());
            }""")
            assert await meter.count() == 1
            await page.evaluate("renderCandidates(lastState, new Set())")
            async with page.expect_event("dialog") as prompt:
                click = asyncio.create_task(paired.click())
            dialog = await prompt.value
            assert "dwa kanały" in dialog.message
            await dialog.accept()
            await click
            await page.locator("#devices .item.sub").wait_for()
            assert [d.type for d in manager.config.devices] == ["onoff", "meter"]
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


async def test_remote_last_gesture_while_editing(tmp_path):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    try:
        key = zigbee_key("00:11:22:33:44:55:66:77")
        manager.core.nodes[key] = {"node_id": key, "available": True, "attributes": {"0/40/3": "TRADFRI on/off switch"}}
        await manager.auto_add()
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915})
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#akcje")
            card = page.locator("#remotes-list .act-card", has_text="IKEA E1743")
            await card.wait_for(timeout=5000)
            assert "Brak gestów" in await card.locator(".remote-last").inner_text()
            await card.locator(".remote-last").evaluate("e => getSelection().selectAllChildren(e)")
            await page.evaluate("actionsLoad(false)")
            assert "Brak gestów" in await page.evaluate("getSelection().toString()")
            await page.evaluate("getSelection().removeAllRanges()")
            await card.get_by_text("Przypisania (0/5)", exact=True).click()
            picker = card.locator(".bind select").first
            await picker.focus()
            handle = await picker.element_handle()
            manager.remotes.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 6, "command": "on"})
            await card.locator(".remote-last", has_text="włącz (I)").wait_for(timeout=6000)
            assert await handle.evaluate("e => e === document.activeElement")
            assert await card.locator(".bind.hot").count() == 1
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

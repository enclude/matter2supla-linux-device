# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zakładka „Aktualizacje” z urządzeniami Zigbee w prawdziwym Chromium (bez okna, z CSP panelu):
przełącznik i źródła, sprawdzenie, okno potwierdzenia, postęp i przerwanie, plik właściciela, panel bez
hasła tylko do podglądu. Biblioteka Zigbee to atrapa (FakeOtaBackend). Bez Playwright i Chromium test
jest pomijany (ścieżka do Chromium w `M2S_CHROMIUM`)."""

from __future__ import annotations

import asyncio
import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.config import parse_config  # noqa: E402
from m2s_bridge.manager import Manager  # noqa: E402
from m2s_bridge.panel_listener import PanelListener  # noqa: E402
from m2s_bridge.web import create_app  # noqa: E402

from conftest import PANEL_PASSWORD, wait_js  # noqa: E402
from test_zigbee_updates import BULB, FakeOtaBackend, FakeZigbee, no_sleep  # noqa: E402


async def panel(tmp_path, password):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m", data_dir=tmp_path)
    manager.attach_zigbee(FakeZigbee())
    backend = FakeOtaBackend()
    manager.zigbee_updates.backend = backend
    manager.zigbee_updates._sleep = no_sleep
    runner = web.AppRunner(create_app(manager, password))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, backend, runner, listener


async def open_tab(p, listener, password, errors):
    try:
        browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
    except Exception as err:   # brak pobranego Chromium
        pytest.skip(f"Chromium niedostępny: {err}")
    page = await browser.new_page(viewport={"width": 1280, "height": 1100})
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    if password:
        await page.goto(base + "/login")
        await page.fill("#password", password)
        await page.click("button")
        await page.wait_for_url(base + "/")
    await page.goto(base + "/#aktualizacje")
    await page.wait_for_selector("#ota-devices .ota-row")
    return browser, page


async def test_zigbee_updates_tab(tmp_path):
    manager, backend, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    service = manager.zigbee_updates
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser, page = await open_tab(p, listener, PANEL_PASSWORD, errors)
            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
            rows = page.locator("#ota-devices .ota-row")
            assert await rows.count() == 3
            assert await page.locator("#ota-devices .badge.zigbee").count() == 3
            text = await page.locator("#ota-devices").inner_text()
            assert "nie obsługuje aktualizacji" in text and "na baterii" in text
            # przełącznik domyślnie wyłączony; włączenie zapisuje ustawienia na serwerze
            toggle = page.locator("#ota-zb-enabled")
            assert not await toggle.is_checked()
            await toggle.check()
            await wait_js(page, "!document.querySelector('#ota-zigbee-settings .sources input').disabled")
            assert service.settings.enabled is True and service.settings.sources == ["vendors"]
            z2m = page.locator("#ota-zigbee-settings .sources input[value=z2m]")
            await z2m.check()
            await wait_js(page, "document.querySelector('#ota-zigbee-settings .sources input[value=z2m]').checked")
            await asyncio.sleep(0.3)
            assert service.settings.sources == ["vendors", "z2m"]
            # sprawdzenie żarówki
            bulb = page.locator("#ota-devices > div", has_text="Bulb WS")
            await bulb.locator("button", has_text="Sprawdź").click()
            await wait_js(page, "document.querySelector('#ota-devices').textContent.includes('dostępna 0x21116780')")
            assert "społeczność" in await bulb.inner_text()
            assert await bulb.locator("details.notes").count() == 1
            # okno potwierdzenia, potem postęp i przerwanie
            backend.gate = asyncio.Event()
            await bulb.locator("button", has_text="Aktualizuj").click()
            dialog = page.locator("#confirm-dialog")
            await dialog.wait_for()
            body = await dialog.inner_text()
            assert "Źródło: indeks Zigbee2MQTT" in body and "zbioru społeczności" in body and "Nie wyłączaj zasilania" in body
            await page.click("#confirm-ok")
            await wait_js(page, "document.querySelector('#ota-zigbee-job').textContent.includes('Trwa aktualizacja Zigbee')")
            await wait_js(page, "document.querySelector('#ota-zigbee-job').textContent.includes('przesłano')")
            job_text = await page.locator("#ota-zigbee-job").inner_text()
            assert "50%" in job_text and "z 293 kB" in job_text
            assert await page.locator("#ota-zigbee-job progress").count() == 1
            await page.locator("#ota-zigbee-job button", has_text="Przerwij").click()
            await wait_js(page, "document.querySelector('#ota-history').textContent.includes('przerwana w panelu')")
            assert service.job is None
            assert await page.locator("#ota-history").is_visible()   # świeży wynik rozwija historię
            # plik właściciela: wybór pliku, opis z nagłówka, aktualizacja z pliku
            async with page.expect_file_chooser() as chooser_info:
                await bulb.locator("button", has_text="Plik…").click()
            chooser = await chooser_info.value
            await chooser.set_files({"name": "fw.ota", "mimeType": "application/octet-stream",
                                     "buffer": b"\x1e\xf1\xee\x0b" + b"\0" * 300})
            await wait_js(page, "document.querySelector('#ota-devices').textContent.includes('Plik lokalny')")
            assert "wersja 0x21116790" in await bulb.inner_text()
            backend.gate = None
            await bulb.locator("button", has_text="Aktualizuj z pliku").click()
            await dialog.wait_for()
            assert "Plik z dysku" in await dialog.inner_text()
            await page.click("#confirm-ok")
            await wait_js(page, "document.querySelector('#ota-history').textContent.includes('zaktualizowano do wersji 0x21116790')")
            assert backend.installs[-1] == (BULB, 0x21116790)
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_zigbee_updates_read_only(tmp_path):
    manager, backend, runner, listener = await panel(tmp_path, None)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            browser, page = await open_tab(p, listener, None, errors)
            assert await page.locator("#ota-zb-enabled").is_disabled()
            buttons = page.locator("#ota-devices button")
            assert await buttons.count() > 0
            for i in range(await buttons.count()):
                assert await buttons.nth(i).is_disabled()
            assert await page.locator("#ota-check-all").is_disabled()
            assert await page.locator("#ota-info").inner_text() == "nie sprawdzono jeszcze żadnego urządzenia"
            assert await page.locator("#ota-history-box").is_hidden()
            lines = await page.evaluate("""() => {
                const d = (o) => ({supported: true, checked: 1, offer: null, check_error: null, ...o});
                return [[d()], [d(), d({offer: {}})], [d(), d({check_error: "x"})], [d({supported: false})], [d({check_error: "x"})]].map(otaSummary);
            }""")
            assert lines == ["brak nowszych wersji", "dostępne aktualizacje: 1",
                             "brak nowszych wersji, bez wyniku sprawdzenia: 1", "", "sprawdzenie nie dało wyniku"]
            # Wcześniejszy udany wynik zostaje zwinięty, nieudany jest widoczny.
            shown = await page.evaluate("""() => [true, false].map((ok) => {
                otaUi.newest = undefined; $("ota-history-box").open = false;
                otaUi.data = {...otaUi.data, history: [{node_id: "1", label: "Lampa", ok, message: "wynik", finished: 1}]};
                otaRender();
                return [$("ota-history-box").hidden, $("ota-history-box").open];
            })""")
            assert shown == [[False, False], [False, True]]
            assert backend.checks == []
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors

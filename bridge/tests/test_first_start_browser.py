# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pierwsze uruchomienie panelu w Chromium z atrapami operacji importu."""

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


@pytest.mark.parametrize("fragment", ["start-esp", "start-z2m", "start-z2s", "start-esp-z2s", "start-esp-z2m", "start-esp-extra"])
async def test_first_start_login_keeps_only_supported_fragments(tmp_path, fragment):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            await page.goto(f"{base}/#{fragment}")
            await page.fill("#password", PANEL_PASSWORD)
            await page.get_by_role("button", name="Zaloguj").click()
            expected = "" if fragment.endswith("-extra") else f"#{fragment}"
            await page.wait_for_url(f"{base}/{expected}")
            if expected:
                await page.locator("#first-start").wait_for()
            else:
                assert await page.locator("#first-start").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


@pytest.mark.parametrize(("zigbee_kind", "account_from_backup"), [("z2s", False), ("z2m", True)])
async def test_first_start_import_order_and_resume(tmp_path, zigbee_kind, account_from_backup):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    progress = {"esp_done": False, "thread_pending": False, "radio_selected": False, "zigbee_done": False}
    writes = []

    async def status(route):
        response = await route.fetch()
        data = await response.json()
        data["esp_import"] = {"host": "ok", "ready": True, "network_only_supported": True}
        if progress["esp_done"]:
            data["esp_import"]["result"] = {"state": "ok", "message": "Import ukończony"}
        if progress["thread_pending"]:
            data["radios"]["esp_network"] = {"network_name": "Przykładowy Thread", "channel": 15}
        data["radios"]["zigbee_radio"] = "test-radio" if progress["radio_selected"] else None
        data["zigbee"] = dict(enabled=True, state="setup", radio="m2s-ncp", path="box:///test", z2s={
            "radio_id": "test-radio", "network_id": "test-network", "supported": True, "ready": True,
        })
        if progress["zigbee_done"]:
            data["zigbee"].update(state="running", setup={"mode": "z2s" if zigbee_kind == "z2s" else "takeover"})
        data["supla"] = {"server": "supla.test", "mail": "user@example.test"} if (
            account_from_backup and progress["esp_done"]
        ) else {"server": "", "mail": ""}
        await route.fulfill(json=data)

    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            page.on("request", lambda r: writes.append(r.url) if r.method == "POST" and "/api/" in r.url else None)
            await page.route("**/api/state", status)
            await page.goto(f"{base}/#start-esp-{zigbee_kind}")
            await page.fill("#password", PANEL_PASSWORD)
            await page.get_by_role("button", name="Zaloguj").click()

            form = page.locator("#first-start-form")
            await form.locator("#esp-pick").wait_for()
            assert await form.locator("#z2s-file").count() == 0
            assert await form.locator("#zb-backup-zip").count() == 0
            assert await page.locator("#first-start-steps [aria-current=step]").inner_text() == "Import z bramki Matter2Supla ESP"

            progress["esp_done"] = True
            progress["thread_pending"] = True
            await page.context.clear_cookies()
            await page.reload()
            await page.fill("#password", PANEL_PASSWORD)
            await page.get_by_role("button", name="Zaloguj").click()
            await form.locator("#radios-list").wait_for()
            await page.get_by_text("Wgraj sieć Thread z kopii ESP", exact=False).first.wait_for()
            progress["thread_pending"] = False
            await page.get_by_text("Użyj jako radio Zigbee", exact=False).wait_for()
            progress["radio_selected"] = True
            if zigbee_kind == "z2s":
                await form.locator("#z2s-file").wait_for()
                await page.fill("#z2s-ieee", "0011223344556677")
                await page.evaluate("refresh()")
                assert await page.input_value("#z2s-ieee") == "0011223344556677"
            else:
                await form.locator("#zb-backup-zip").wait_for()
                await page.select_option("#zb-takeover-format", "files")
                await page.evaluate("refresh()")
                assert await page.input_value("#zb-takeover-format") == "files"

            progress["zigbee_done"] = True
            if account_from_backup:
                await page.get_by_text("Konfiguracja zakończona.", exact=False).wait_for()
                assert await form.locator("#supla-form").count() == 0
            else:
                await form.locator("#supla-form").wait_for()
            await page.click("#first-start-exit")
            await page.wait_for_url(base + "/#kanaly")
            await page.locator("#first-start").wait_for(state="hidden")
            assert await page.locator("#tab-system #esp-section").count() == 1
            assert writes == []
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

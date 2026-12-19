# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Import Z2S w Chromium pod CSP panelu. Wyłącznie atrapy API, bez radia i prawdziwych kopii."""

import base64

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD, wait_js
from test_channels_browser import browser_or_skip, panel


@pytest.mark.parametrize("replace", [False, True])
async def test_z2s_import_and_partial_rollback(tmp_path, replace):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    state = dict(supported=True, ready=True, reason="Gotowe", replace=replace, busy=False,
                 available=False, radio_id="test-radio", network_id="test-network", message="")
    requests = []
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))

            async def status(route):
                response = await route.fetch()
                data = await response.json()
                data["zigbee"] = dict(enabled=True, state="running" if replace else "setup",
                                      radio="m2s-ncp", path="test", devices=0, z2s=state)
                await route.fulfill(json=data)

            async def operation(route):
                requests.append((route.request.url.rsplit("/", 1)[-1], route.request.post_data_json))
                await route.fulfill(json={"ok": True, "message": "Zakończono próbę"})

            await page.route("**/api/state", status)
            await page.route("**/api/zigbee/import-z2s", operation)
            await page.route("**/api/zigbee/rollback-z2s", operation)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#zigbee")
            await page.locator("#z2s-import summary").click()
            await page.click("#z2s-start")
            assert "16 KiB" in await page.locator("#z2s-status").inner_text()
            await page.set_input_files("#z2s-file", {"name": "test_zb_storage_backup.bin", "mimeType": "application/octet-stream", "buffer": bytes(16384)})
            await page.fill("#z2s-ieee", "0011223344556677")
            await page.click("#z2s-start")
            assert "wyłączenie" in await page.locator("#z2s-status").inner_text()
            await page.check("#z2s-stopped")
            if replace:
                await page.click("#z2s-start")
                assert "ZASTĄP" in await page.locator("#z2s-status").inner_text()
                await page.fill("#z2s-confirm", "ZASTĄP")
            # Odświeżanie statusu nie usuwa wybranego pliku ani potwierdzeń.
            await page.evaluate("refresh()")
            await page.click("#z2s-start")
            await wait_js(page, "document.getElementById('z2s-status').textContent === 'Zakończono próbę'")
            assert len(requests) == 1
            name, payload = requests[0]
            assert name == "import-z2s"
            assert payload == dict(image=base64.b64encode(bytes(16384)).decode(), ieee="0011223344556677",
                                   replace=replace, stopped=True, confirm="ZASTĄP" if replace else "",
                                   radio_id="test-radio", network_id="test-network")
            state["available"] = True
            await page.evaluate("refresh()")
            await page.locator("#z2s-rollback-start").wait_for()
            await page.click("#z2s-rollback-start")
            assert len(requests) == 1
            await page.fill("#z2s-rollback-confirm", "PRZYWRÓĆ")
            await page.click("#z2s-rollback-start")
            await wait_js(page, "document.getElementById('z2s-status').textContent === 'Zakończono próbę'")
            assert requests[1] == ("rollback-z2s", dict(confirm="PRZYWRÓĆ", radio_id="test-radio", network_id="test-network"))
            state["ready"] = False
            state["reason"] = "Wymagane jedno radio Wi-Fi m2s-ncp"
            await page.evaluate("refresh()")
            assert await page.locator("#z2s-start").is_disabled()
            assert "jedno radio" in await page.locator("#z2s-reason").inner_text()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors


async def test_z2s_readonly_controls(tmp_path):
    _, _, runner, listener = await panel(tmp_path, None)
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/")
            await wait_js(page, "typeof lastState !== 'undefined' && !!lastState")
            await page.evaluate("""renderZ2s({supported:true,ready:true,available:true,
                replace:true,busy:false,radio_id:'radio',network_id:'network'})""")
            assert await page.locator("#z2s-start").is_disabled()
            assert await page.locator("#z2s-rollback-start").is_disabled()
            assert await page.locator("#z2s-file").is_disabled()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

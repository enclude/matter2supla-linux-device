# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przełączanie anteny w Chromium. Tylko przykładowe stany i atrapa API."""

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


async def test_radio_antenna_control(tmp_path):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    box = dict(id="a1b2c3d4e5f6", name="XIAO ESP32-C6", supported=True, reachable=True, ours=True,
               zncp={"network": "up"}, antenna=dict(active="internal", pending=False, remaining_s=0))
    others = [dict(box, id=f"{i:012x}", name=f"Radio {i}", **changes) for i, changes in enumerate([
        {"antenna": None}, {"ours": False}, {"reachable": False}, {"problem": "token_rejected"},
    ])]
    requests = []
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 390, "height": 850})
            page.on("pageerror", lambda error: errors.append(str(error)))

            async def status(route):
                data = await (await route.fetch()).json()
                data["radios"] = {"boxes": [box, *others]}
                await route.fulfill(json=data)

            async def operation(route):
                payload = route.request.post_data_json
                requests.append((route.request.method, payload))
                box["antenna"].update(active=payload["active"], pending=True, remaining_s=23)
                await route.fulfill(json={"ok": True, "message": "Test połączenia"})

            await page.route("**/api/state", status)
            await page.route(f"**/api/radios/{box['id']}/antenna", operation)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#radia")
            control = page.locator(".radio-antenna")
            button = control.locator("button")
            await button.wait_for()
            assert await control.count() == 1
            assert "Antena wewnętrzna" in await control.inner_text()
            await button.click()
            assert "U.FL" in await page.locator("#confirm-body").inner_text()
            assert "30 s" in await page.locator("#confirm-body").inner_text()
            await page.click("#confirm-cancel")
            assert requests == []
            await button.click()
            await page.click("#confirm-ok")
            await control.get_by_text("za 23 s", exact=False).wait_for()
            assert requests == [("POST", {"active": "external"})]
            assert await button.is_disabled()
            assert "Antena zewnętrzna" in await control.inner_text()
            box["antenna"].update(pending=False, remaining_s=0)
            box["busy"] = "ota"
            await page.evaluate("refresh()")
            assert await button.is_disabled()
            box["busy"] = None
            await page.evaluate("refresh()")
            await button.click()
            assert "U.FL" not in await page.locator("#confirm-body").inner_text()
            await page.click("#confirm-ok")
            await control.get_by_text("za 23 s", exact=False).wait_for()
            assert requests[-1] == ("POST", {"active": "internal"})
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors

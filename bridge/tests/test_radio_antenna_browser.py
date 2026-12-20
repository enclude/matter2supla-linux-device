# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lista pudełek radiowych i przełączanie anteny w Chromium na danych testowych."""

from types import SimpleNamespace

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from m2s_bridge import radios
from radio_fakes import BOX_ID, OTHER_ID, FakeBox
from test_channels_browser import browser_or_skip, panel


async def test_radios_hide_after_quarter_hour(tmp_path, monkeypatch):
    now = radios.time.time()
    monkeypatch.setattr(radios, "time", SimpleNamespace(time=lambda: now))
    manager, _, runner, listener = await panel(tmp_path, None)
    service = manager.radios
    record = FakeBox().record(port=443)
    service.on_record(radios.SERVICE_TYPE, record["name"], record)
    service.store.radios[OTHER_ID] = radios.StoredRadio(OTHER_ID, "test", name="Zapamiętane pudełko")
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            now += 900
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/#radia")
            cards = page.locator("#radios-list .radio-card")
            await cards.nth(1).wait_for()
            assert await page.locator("#count-radia").text_content() == "2"

            service.problems[OTHER_ID] = "missing"
            now += 1
            await page.evaluate("refresh()")
            assert await cards.count() == 0
            assert await page.locator("#count-radia").text_content() == ""
            known = {box["id"]: box for box in service.view()["boxes"]}
            assert known[BOX_ID]["seen_mdns"]
            assert known[OTHER_ID]["seen_at"] is None
            assert OTHER_ID in service.store.radios
            pills = page.locator("#pills")
            assert "Zapamiętane pudełko" not in await pills.inner_text()
            for role in ("zigbee_radio", "thread_radio"):
                setattr(service.store, role, OTHER_ID)
                await page.evaluate("refresh()")
                assert await page.locator("#count-radia").text_content() == "!"
                assert "Zapamiętane pudełko" in await pills.inner_text()
                setattr(service.store, role, None)
            service.problems[OTHER_ID] = "cert_changed"
            await page.evaluate("refresh()")
            assert "Zapamiętane pudełko" in await pills.inner_text()
            service.problems[OTHER_ID] = "missing"

            service.on_record(radios.SERVICE_TYPE, record["name"], record)
            await page.evaluate("refresh()")
            assert await cards.count() == 1
            assert await page.locator("#count-radia").text_content() == "1"
            assert BOX_ID in service.boxes
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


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


async def test_imported_network_choice_without_dataset_in_browser(tmp_path):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    box = dict(id=BOX_ID, name="Radio", supported=True, reachable=True, ours=True, thread_radio=False)
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            page.set_default_timeout(5000)

            async def status(route):
                data = await (await route.fetch()).json()
                data["radios"] = {"boxes": [box], "esp_network": {"channel": 15}}
                data["esp_import"] = {"host": "ok", "network_only_supported": True}
                await route.fulfill(json=data)

            await page.route("**/api/state", status)
            url = f"**/api/radios/{BOX_ID}/thread"
            await page.route(url, lambda route: route.fulfill(json={"ok": True}))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            assert await page.locator("#esp-status a").get_attribute("href") == "#radia"
            await page.locator("#candidates-thread a").click()
            await page.wait_for_url(base + "/#radia")
            card = page.locator("#radios-list .radio-card")
            await card.locator("summary", has_text="Wgraj sieć Thread z kopii ESP").click()
            assert await card.locator('input[value="esp"]').is_checked()
            assert not await card.locator("textarea").is_visible()
            page.on("dialog", lambda dialog: dialog.accept())
            async with page.expect_request(url) as sent:
                await card.get_by_role("button", name="Wykonaj").click()
            assert (await sent.value).post_data_json == {"mode": "esp"}
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

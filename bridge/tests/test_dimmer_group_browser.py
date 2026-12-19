# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Grupa z samą regulacją jasności w Chromium z atrapą API grup."""

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


async def test_dimmer_group_controls(tmp_path):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    kind = "light_dimmer_group"
    group = dict(name="grupa-jasnosc", caption="Grupa z samą jasnością", type=kind,
                 supla_channel=-1, members=[], state="unavailable", can_command=False)
    lamp = dict(node_id="4", endpoint=1, kind=kind, label="TRÅDFRI WW", available=True, supla_channel=None)
    requests = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()

            async def status(route):
                data = await (await route.fetch()).json()
                if requests:
                    data["devices"].append(group)
                data["lights"].append(lamp)
                await route.fulfill(json=data)

            async def create(route):
                requests.append(route.request.post_data_json)
                await route.fulfill(json={"ok": True, "name": group["name"], "supla_channel": -1})

            async def members(route):
                payload = route.request.post_data_json
                requests.append(payload)
                group.update(members=payload["members"], supla_channel=1, state="on", brightness=75, can_command=True)
                await route.fulfill(json={"ok": True})

            await page.route("**/api/state", status)
            await page.route("**/api/groups", create)
            await page.route(f"**/api/groups/{group['name']}/members", members)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#grupy")
            await page.fill("#group-caption", group["caption"])
            await page.select_option("#group-kind", kind)
            await page.click("#group-preview-count")
            assert "TRÅDFRI WW" in await page.locator("#group-preview-list").inner_text()
            assert not requests
            await page.get_by_role("button", name="Utwórz grupę").click()
            await page.locator("#groups summary").click()
            boxes = page.locator("#groups input[type=checkbox]")
            assert await boxes.count() == 1
            await page.get_by_role("checkbox", name="TRÅDFRI WW", exact=False).check()
            page.once("dialog", lambda dialog: dialog.accept())
            await page.get_by_role("button", name="Zapisz skład").click()
            await page.locator("#groups summary", has_text="kanał 1").wait_for()
            assert requests == [
                {"caption": group["caption"], "members": [], "kind": kind},
                {"members": [{"node_id": "4", "endpoint": 1}]},
            ]
            for select in ("#commission-target", "#zb-join-target"):
                assert await page.locator(f'{select} option[value="group:{group["name"]}"]').count() == 1
            await page.locator('button[data-tab="kanaly"]').click()
            await page.click("#chip-lights")
            row = page.locator(f'.item[data-key="{group["name"]}"]')
            assert await row.locator(".ctls label").all_inner_texts() == ["Jasność"]
            assert await row.get_by_role("switch").is_enabled()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

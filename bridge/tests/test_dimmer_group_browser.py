# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zgodność świateł z grupami w Chromium z atrapą API."""

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


@pytest.mark.parametrize(("kind", "accepted"), [
    ("light_dimmer_group", ["WW", "WS", "CWS"]),
    ("light_group", ["WS", "CWS"]),
    ("light_rgb_group", ["CWS", "CWS ze starego API"]),
])
async def test_group_compatible_lights(tmp_path, kind, accepted):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    group = dict(name="grupa-testowa", caption="Grupa testowa", type=kind,
                 supla_channel=-1, members=[], state="unavailable", can_command=False)
    other = dict(group, name="inna-grupa", caption="Inna grupa", members=[{"node_id": "8", "endpoint": 1}])
    labels = ["WW", "WS", "CWS", "CWS ze starego API"]
    group_kinds = ["light_dimmer_group", "light_group", "light_rgb_group"]
    lights = [
        dict(node_id=str(index + 4), endpoint=1, kind=group_kinds[min(index, 2)],
             label=label, available=True, supla_channel=None)
        for index, label in enumerate(labels)
    ]
    for index, lamp in enumerate(lights[:3]):
        lamp["compatible_groups"] = group_kinds[:index + 1]
    lights.extend(
        dict(lights[2], node_id="8", endpoint=endpoint, label=f"Zajęta lampa, endpoint {endpoint}")
        for endpoint in (1, 2)
    )
    requests = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()

            async def status(route):
                data = await (await route.fetch()).json()
                data["devices"].append(other)
                if requests:
                    data["devices"].append(group)
                data["lights"] = lights
                await route.fulfill(json=data)

            async def create(route):
                requests.append(route.request.post_data_json)
                await route.fulfill(json={"ok": True, "name": group["name"], "supla_channel": -1})

            async def members(route):
                payload = route.request.post_data_json
                requests.append(payload)
                group.update(members=payload["members"], supla_channel=1, state="on", brightness=75, can_command=True)
                lamp = next(lamp for lamp in lights if lamp["label"] == accepted[0])
                lamp.update(available=False, compatible_groups=[])
                other["members"].append(payload["members"][0])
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
            preview = page.locator("#group-preview-list li")
            assert [text.split(" · ")[0] for text in await preview.all_inner_texts()] == accepted
            assert not requests
            await page.get_by_role("button", name="Utwórz grupę").click()
            details = page.locator("#groups details", has_text=group["caption"])
            await details.locator("summary").click()
            boxes = details.locator("label.check")
            assert [text.split(" · ")[0] for text in await boxes.all_inner_texts()] == accepted
            for box in await boxes.get_by_role("checkbox").all():
                await box.check()
            page.once("dialog", lambda dialog: dialog.accept())
            await details.get_by_role("button", name="Zapisz skład").click()
            await details.locator("summary", has_text="kanał 1").click()
            assert requests == [
                {"caption": group["caption"], "members": [], "kind": kind},
                {"members": [
                    {"node_id": lamp["node_id"], "endpoint": lamp["endpoint"]}
                    for lamp in lights if lamp["label"] in accepted
                ]},
            ]
            assert [text.split(" · ")[0] for text in await boxes.all_inner_texts()] == accepted
            for box in await boxes.get_by_role("checkbox").all():
                assert await box.is_checked()
            assert "niedostępne" in await boxes.first.inner_text()
            assert await preview.all_inner_texts() == ["Brak pasujących świateł."]
            for select in ("#commission-target", "#zb-join-target"):
                assert await page.locator(f'{select} option[value="group:{group["name"]}"]').count() == 1
            if kind == "light_dimmer_group":
                await page.locator('button[data-tab="kanaly"]').click()
                await page.click("#chip-lights")
                row = page.locator(f'.item[data-key="{group["name"]}"]')
                assert await row.locator(".ctls label").all_inner_texts() == ["Jasność"]
                assert await row.get_by_role("switch").is_enabled()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

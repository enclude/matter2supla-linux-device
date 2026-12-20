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
    lights[1]["product"] = "TRADFRI bulb GU10 WS 345lm"
    lights[2]["product"] = lights[2]["label"]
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
            if "WS" in accepted:
                assert "WS · TRADFRI bulb GU10 WS 345lm" in await preview.nth(accepted.index("WS")).inner_text()
            assert not requests
            await page.get_by_role("button", name="Utwórz grupę").click()
            details = page.locator("#groups details", has_text=group["caption"])
            await details.locator("summary").click()
            boxes = details.locator("label.check")
            # Odświeżenie dostępności w tle nie może zwinąć otwartej grupy ani rozwinąć sąsiedniej.
            lights[2]["available"] = False
            await boxes.filter(has_text="niedostępne").first.wait_for(timeout=7000)
            assert await details.evaluate("row => row.open")
            assert await page.locator("#groups details[open]").count() == 1
            assert [text.split(" · ")[0] for text in await boxes.all_inner_texts()] == accepted
            if "WS" in accepted:
                assert "WS · TRADFRI bulb GU10 WS 345lm" in await boxes.nth(accepted.index("WS")).inner_text()
            assert "CWS · CWS · CWS" not in await boxes.nth(accepted.index("CWS")).inner_text()
            for box in await boxes.get_by_role("checkbox").all():
                await box.check()
            page.once("dialog", lambda dialog: dialog.accept())
            await details.get_by_role("button", name="Zapisz skład").click()
            await details.locator("summary", has_text="kanał 1").wait_for()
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


async def test_rename_group_keeps_unsaved_selection(tmp_path):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    try:
        group = await manager.create_group("Salon", [])
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915})
            page.set_default_timeout(5000)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#grupy")
            row = page.locator("#groups details")
            await row.locator("summary").click()
            await row.get_by_role("checkbox").check()
            await row.get_by_text("Zmień nazwę").click()
            await page.fill("#group-rename-caption", "  ")
            await page.click("#group-rename .primary")
            assert await page.is_visible("#group-rename-status")
            await page.fill("#group-rename-caption", "  Stół  ")
            await page.click("#group-rename .primary")
            await row.locator("summary", has_text="Stół").wait_for()
            assert await row.get_by_role("checkbox").is_checked()
            assert manager.groups()[0].members == () and manager.groups()[0].supla_channel == -1
            for select in ("#commission-target", "#zb-join-target"):
                assert "Stół" in await page.locator(f'{select} option[value="group:{group.name}"]').inner_text()
            await page.reload()
            await row.locator("summary", has_text="Stół").wait_for()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


@pytest.mark.parametrize("width", [412, 1440])
async def test_group_disclosures_survive_refresh_and_reload(tmp_path, width):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    try:
        await manager.create_group("Salon", [(3, 1)])
        await manager.create_group("Biuro", [])
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 915}, has_touch=width == 412)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#grupy")
            rows = page.locator("#groups details")
            await rows.first.locator("summary").click()
            await page.locator("#group-preview-count").click()
            # Aktualizacja odczytów nie powinna wymieniać nagłówka ani odbierać mu fokusu.
            head = await rows.first.locator("summary").element_handle()
            await page.evaluate("""() => {
              const changed = structuredClone(lastState);
              changed.lights[0].available = false;
              renderGroups(changed);
            }""")
            assert await head.evaluate("e => e.isConnected")
            await page.evaluate("""() => {
              renderGroups({...lastState, devices: []});
              renderGroups(lastState);
            }""")
            assert await rows.evaluate_all("rows => rows.map(e => e.open)") == [True, False]
            await page.goto(base + "/#kanaly")
            members = page.locator("#devices details.members").first
            await members.locator("summary").wait_for()
            # Odświeżenie w tej samej turze, jeszcze przed dostarczeniem zdarzenia toggle.
            assert await members.evaluate("""e => {
              e.querySelector('summary').click();
              renderDevices(lastState);
              return document.querySelector('#devices details.members').open;
            }""")
            await page.reload()
            await members.wait_for()
            assert await members.evaluate("e => e.open")
            await page.goto(base + "/#grupy")
            await rows.first.wait_for()
            assert await rows.evaluate_all("rows => rows.map(e => e.open)") == [True, False]
            assert await page.locator("#group-preview").evaluate("e => e.open")
            await rows.first.locator("summary").click()
            await page.reload()
            await rows.first.wait_for()
            assert not await rows.first.evaluate("e => e.open")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

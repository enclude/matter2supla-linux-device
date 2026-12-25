# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Automatyzacje w Chromium na przykładowych pilotach, kanałach i zdarzeniach."""

import time

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


PILOT = str((1 << 64) + 0x0011223344556677)


class ActionsPanel:
    def __init__(self, snapshot):
        self.data = snapshot
        self.calls = []
        self.remote = {
            "node_id": PILOT, "transport": "zigbee", "name": "Pilot w salonie", "model_label": "IKEA E1743",
            "layout": "zigbee", "layout_label": "Pilot Zigbee", "online": True, "known": True, "battery": 75,
            "gestures": [
                {"key": "on", "label": "Włącz (I)", "binding": {"target": 1, "action": "on"}},
                {"key": "off", "label": "Wyłącz (O)", "binding": None},
            ],
            "last": None,
        }
        self.data["remotes"]["remotes"] = [self.remote]
        self.data["channels"] = [
            {"channel": 0, "caption": "Ruch w korytarzu", "binary": True, "type": "motion",
             "events": ["wykryto ruch", "brak ruchu"], "measures": [], "actions": []},
            {"channel": 1, "caption": "Lampa w salonie", "binary": True, "type": "light_cct",
             "events": ["włączono", "wyłączono"], "measures": [], "actions": ["on", "off", "level"]},
            {"channel": 2, "caption": "Licznik pralki", "binary": False, "type": "meter",
             "events": [], "measures": ["power"], "actions": []},
        ]
        self.log("Pilot gotowy do pracy")

    def log(self, text):
        self.data["log"].insert(0, {"time": time.time(), "kind": "pilot", "ok": True, "text": text})

    async def attach(self, page):
        await page.route("**/api/actions", lambda route: route.fulfill(json=self.data))
        for path in ("**/api/rules", "**/api/rules/*/*", "**/api/level-rules",
                     "**/api/remotes/*/*", "**/api/notify/rules"):
            await page.route(path, self.post)

    async def post(self, route):
        assert route.request.method == "POST"
        path = route.request.url.split("/api/")[1]
        data = route.request.post_data_json
        self.calls.append((path, data))
        if path in ("rules", "level-rules"):
            rules = self.data["rules"]["rules" if path == "rules" else "level_rules"]
            rule = {**data, "id": data.get("id", "r-demo"), "text": "Działanie w salonie",
                    "enabled": data.get("enabled", True), "extra": ["Warunek nocny"],
                    "usable": True, "paused": False, "waiting": False, "last_fired": None}
            rules[:] = [item for item in rules if item["id"] != rule["id"]] + [rule]
        elif path == "rules/r-demo/enable":
            self.data["rules"]["rules"][0]["enabled"] = data["enabled"]
        elif path == "rules/r-demo/test":
            self.log("Wysłano polecenie z reguły")
        elif path.endswith("/name"):
            self.remote["name"] = data["name"]
        elif path.endswith("/bindings"):
            for gesture in self.remote["gestures"]:
                gesture["binding"] = data["bindings"][gesture["key"]]
            self.log("Zapisano przypisania w salonie")
        elif path == "notify/rules":
            self.data["notify"]["rules"].append({
                **data, "id": "n-demo", "enabled": True, "description": "Gest pilota w salonie",
            })
        else:
            raise AssertionError(path)
        await route.fulfill(json={"ok": True})


async def open_actions(page, listener):
    base = f"http://127.0.0.1:{listener.ports[0]}"
    await page.goto(base + "/login")
    await page.get_by_label("Hasło").fill(PANEL_PASSWORD)
    await page.get_by_role("button", name="Zaloguj").click()
    await page.wait_for_url(base + "/")
    await page.goto(base + "/#akcje")
    return base


@pytest.mark.parametrize("width", [320, 412, 1280])
async def test_actions_layout_and_keyboard(tmp_path, width):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    api = ActionsPanel(manager.actions_view())
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 850},
                                          is_mobile=width < 500, has_touch=width < 500)
            page.set_default_timeout(7000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await api.attach(page)
            base = await open_actions(page, listener)
            card = page.locator("#remotes-list").get_by_role("article")
            await page.get_by_role("article", name="Pilot w salonie Zigbee").wait_for()
            assert await card.get_by_role("combobox").count() == 0
            saved = card.get_by_text("Zapisane akcje w tabeli")
            await saved.focus()
            await page.keyboard.press("Enter")
            assert await card.get_by_role("table").get_by_role("rowheader", name="Włącz (I)").is_visible()

            assignments = card.get_by_text("Przypisania (1/2)", exact=True)
            await assignments.focus()
            await page.keyboard.press("Enter")
            gesture = card.get_by_role("group", name="Wyłącz (O)")
            target = gesture.get_by_label("Kanał celu")
            await target.select_option("1")
            await gesture.get_by_label("Akcja").select_option("off")
            await target.focus()
            field = await target.element_handle()
            api.remote["last"] = {"key": "off", "label": "Wyłącz (O)", "time": time.time()}
            api.log("Wyłączono lampę w salonie")
            await page.evaluate("actionsLoad(false)")
            assert await field.evaluate("element => document.activeElement === element")
            assert "Wyłącz (O)" in await card.locator(".remote-last").inner_text()
            assert await page.get_by_text("Wyłączono lampę w salonie", exact=True).is_visible()

            await card.get_by_text("Zarządzaj pilotem", exact=True).click()
            page.once("dialog", lambda dialog: dialog.accept("Pilot przy lampie"))
            await card.get_by_role("button", name="Zmień nazwę").click()
            await page.get_by_role("article", name="Pilot przy lampie Zigbee").wait_for()
            assert await field.evaluate("element => element.isConnected && element.value === '1'")

            jump = page.get_by_role("navigation", name="Sekcje automatyzacji")
            await jump.get_by_role("link", name="Zmiana stanu").focus()
            await page.keyboard.press("Enter")
            await page.wait_for_url(base + "/#akcje-stan")
            await page.locator("#actions-rules-heading:focus").wait_for()
            assert await page.locator("#rule-form").count() == 0
            await page.get_by_text("Dodaj regułę", exact=True).focus()
            await page.keyboard.press("Enter")
            form = page.locator("#rule-form form")
            await form.get_by_label("Kanał źródłowy").select_option("0")
            await form.get_by_label("Kanał celu").select_option("1")
            await form.get_by_text("Dodatkowe warunki").click()
            await form.get_by_label("Wyłącz cel po (s)").fill("120")
            await form.get_by_label("Wyłącz cel po (s)").focus()
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await page.keyboard.press("Enter")
            await page.get_by_text("Dodano regułę.", exact=True).wait_for()
            assert api.calls[-1] == ("rules", {"source": 0, "event": "on", "target": 1, "action": "on",
                                               "condition": None, "window": None, "auto_off": 120})
            assert await page.locator("#rule-form").count() == 0
            assert await target.input_value() == "1"
            assert await gesture.get_by_label("Akcja").input_value() == "off"

            rule = page.get_by_role("article", name="Działanie w salonie")
            edit = rule.get_by_role("button", name="Edytuj regułę", exact=False)
            await edit.focus()
            await page.keyboard.press("Enter")
            assert await edit.get_attribute("aria-expanded") == "true"
            edit_form = rule.locator("form")
            await edit_form.get_by_label("Wyłącz cel po (s)").fill("180")
            await card.get_by_role("button", name="Zapisz przypisania").click()
            await page.get_by_text("Zapisano przypisania w salonie", exact=True).wait_for()
            assert await edit_form.get_by_label("Wyłącz cel po (s)").input_value() == "180"
            assert api.calls[-1][0] == f"remotes/{PILOT}/bindings"
            await edit_form.get_by_role("button", name="Anuluj").click()
            assert await edit.evaluate("element => document.activeElement === element")
            toggle = rule.get_by_role("switch")
            await toggle.focus()
            await page.keyboard.press("Space")
            await rule.get_by_text("Wyłączona", exact=True).wait_for()
            assert api.calls[-1] == ("rules/r-demo/enable", {"enabled": False})
            assert await toggle.evaluate("element => document.activeElement === element")
            await rule.get_by_role("button", name="Próba reguły", exact=False).focus()
            await page.keyboard.press("Enter")
            await page.locator("#rules-status").get_by_text("Zlecono próbę.").wait_for()
            assert api.calls[-1] == ("rules/r-demo/test", {})

            await jump.get_by_role("link", name="Progi pomiaru").click()
            await page.get_by_text("Dodaj regułę progową", exact=True).click()
            level = page.locator("#level-form form")
            await level.get_by_label("Kanał pomiaru").select_option("2")
            await level.get_by_label("Gdy wartość").select_option("below")
            await level.get_by_label("Próg").fill("5,5")
            await level.get_by_label("Przez (minuty, 0 = od razu)").fill("3")
            await level.get_by_label("Kanał celu").select_option("1")
            await level.get_by_label("Akcja").select_option("off")
            await level.get_by_role("button", name="Dodaj regułę").click()
            await page.locator("#level-status").get_by_text("Dodano regułę.").wait_for()
            assert api.calls[-1] == ("level-rules", {"source": 2, "measure": "power", "direction": "below",
                                                     "level": "5,5", "minutes": 3, "target": 1, "action": "off",
                                                     "condition": None, "window": None})

            await jump.get_by_role("link", name="Powiadomienia").click()
            await page.get_by_text("Dodaj regułę powiadomienia", exact=True).click()
            notify = page.locator("#notify-form form")
            await notify.get_by_label("Rodzaj").select_option("remote")
            await notify.get_by_label("Tekst wiadomości", exact=False).fill("Pilot w salonie")
            await notify.get_by_role("button", name="Dodaj regułę").click()
            await page.get_by_text("Dodano regułę powiadomienia.", exact=True).wait_for()
            assert api.calls[-1] == ("notify/rules", {"type": "remote", "node_id": PILOT, "gesture": "on",
                                                     "priority": 0, "text": "Pilot w salonie"})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await jump.get_by_role("link", name="Ostatnie zdarzenia").click()
            await page.get_by_role("list", name="Zdarzenia od najnowszego").wait_for()
            assert await page.locator("#actions-log li time[datetime]").count() == 4
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


@pytest.mark.parametrize("width", [320, 1280])
async def test_remote_name_folds_options(tmp_path, width):
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    api = ActionsPanel(manager.actions_view())
    api.data["remotes"]["remotes"].append(
        {**api.remote, "node_id": str(int(PILOT) + 1), "name": "PILOT_O_BARDZO_DŁUGIEJ_NAZWIE_W_SYPIALNI_NA_PIĘTRZE"})
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 850},
                                          is_mobile=width < 500, has_touch=width < 500)
            page.set_default_timeout(7000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await api.attach(page)
            await open_actions(page, listener)
            card = page.get_by_role("article", name="Pilot w salonie Zigbee")
            toggle = card.get_by_role("button", name="Pilot w salonie", exact=True)
            assignments = card.get_by_text("Przypisania (1/2)", exact=True)
            await assignments.click()
            assert await toggle.get_attribute("aria-expanded") == "true"
            target = card.get_by_role("group", name="Wyłącz (O)").get_by_label("Kanał celu")
            await target.select_option("1")

            await card.locator(".remote-name").click()
            assert await toggle.get_attribute("aria-expanded") == "false"
            options = page.locator("#" + await toggle.get_attribute("aria-controls"))
            assert await options.is_hidden() and await card.locator(".remote-last").is_visible()
            assert await page.locator(".remote-options:visible").count() == 1  # drugi pilot bez zmian
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if width < 500:
                assert (await toggle.bounding_box())["height"] >= 44

            # Niezapisany wybór przetrwał zwinięcie i odświeżenie widoku.
            await page.evaluate("actionsLoad(true)")
            assert await options.is_hidden()
            await toggle.focus()
            await page.keyboard.press("Enter")
            assert await toggle.get_attribute("aria-expanded") == "true"
            assert await target.input_value() == "1"
            await card.get_by_role("button", name="Anuluj zmiany").click()

            # Zwinięcie zostaje po przebudowie karty (nowe dane) i po ponownym otwarciu panelu.
            await toggle.focus()
            await page.keyboard.press("Space")
            assert await options.is_hidden()
            await toggle.evaluate("element => { element.dataset.old = '1'; }")
            api.remote["gestures"][1]["binding"] = {"target": 1, "action": "off"}
            await page.evaluate("actionsLoad(true)")
            assert await toggle.get_attribute("data-old") is None
            assert await toggle.evaluate("element => document.activeElement === element")
            assert await options.is_hidden() and await toggle.get_attribute("aria-expanded") == "false"
            await page.reload()
            await toggle.wait_for()
            assert await options.is_hidden()
            await toggle.click()
            await card.get_by_text("Przypisania (2/2)", exact=True).wait_for()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_actions_read_only_preview(tmp_path):
    manager, _, runner, listener = await panel(tmp_path, None)
    api = ActionsPanel(manager.actions_view())
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
            await api.attach(page)
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/#akcje-piloty")
            card = page.get_by_role("article", name="Pilot w salonie Zigbee")
            await card.wait_for()
            assert await card.get_by_text("Przypisania (1/2)", exact=True).count() == 0
            await card.get_by_text("Zapisane akcje w tabeli").click()
            assert await card.get_by_role("rowheader", name="Włącz (I)").is_visible()
            assert await page.locator("#rule-form-box").is_hidden()
            assert await page.locator("#level-form-box").is_hidden()
            assert await page.locator("#notify-form-box").is_hidden()
            assert not api.calls
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


async def test_wheel_channels_and_gesture_rows(tmp_path):
    from m2s_bridge.remotes import Remote, WHEEL

    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    api = ActionsPanel(manager.actions_view())
    wheel = Remote(42, WHEEL)
    api.remote.update(node_id="42", transport="matter", layout=WHEEL, layout_label="pokrętło (3 kanały)",
                      gestures=[{"key": k, "label": label, "binding": None} for k, label in wheel.gestures()])
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(6000)
            await api.attach(page)
            await open_actions(page, listener)
            await page.get_by_text("Przypisania (0/18)", exact=True).click()
            columns = page.locator(".wheel-channel")
            await columns.last.wait_for()
            assert await columns.count() == 3
            assert await columns.locator("select:visible").count() == 18
            gesture = page.get_by_role("group", name="Kanał 2", exact=True).locator('[data-gesture="2:right"]')
            await gesture.get_by_label("Kanał celu").select_option("1")
            await gesture.get_by_label("Akcja").select_option("level")
            await gesture.get_by_label("Wartość (%)").fill("65")
            for width in (1280, 860, 375, 320):
                await page.set_viewport_size({"width": width, "height": 900})
                boxes = [await col.bounding_box() for col in await columns.all()]
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if width >= 860:
                    assert len({b["x"] for b in boxes}) == 3
                    for i in range(6):
                        assert len({(await col.locator("fieldset").nth(i).bounding_box())["y"]
                                    for col in await columns.all()}) == 1
                else:
                    assert len({b["y"] for b in boxes}) == 3 and len({b["x"] for b in boxes}) == 1
            await page.get_by_role("button", name="Zapisz przypisania").click()
            await page.get_by_text("Przypisania (1/18)", exact=True).wait_for()
            bindings = api.calls[-1][1]["bindings"]
            assert len(bindings) == 18 and bindings["2:right"] == {"target": 1, "action": "level", "value": 65}
            assert await columns.get_by_role("button", name="Próba zapisanej akcji").count() == 1
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

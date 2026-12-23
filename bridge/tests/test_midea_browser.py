# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zakładka Midea w Chromium z atrapą API i przykładowymi klimatyzatorami."""

import asyncio
import time

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


DEVICE_ID = "010203040506"
LOCAL_ID = "010203040507"
DEVICE_IP = "192.0.2.10"
TOKEN = "ab" * 64
KEY = "cd" * 32


class MideaPanel:
    def __init__(self, *, enabled=False, cloud=True):
        self.enabled = enabled
        self.cloud = cloud
        self.paired = False
        self.calls = []
        self.devices = [
            {"id": DEVICE_ID, "ip": DEVICE_IP, "version": 3},
            {"id": LOCAL_ID, "ip": "192.0.2.11", "version": 2},
        ]
        self.device = {
            **self.devices[0], "name": "Klimatyzator", "mode": "OFF", "online": True,
            "target": 24, "indoor": 22.5, "outdoor": 8, "last_seen": time.time(),
            "min": 16, "max": 30, "modes": ["AUTO", "HEAT", "COOL", "DRY", "FAN"],
            "channel": None, "thermometer": None, "error": None,
        }

    async def attach(self, page):
        await page.route("**/api/state", self.state)
        await page.route("**/api/midea/*", self.action)

    async def state(self, route):
        response = await route.fetch()
        data = await response.json()
        data["midea"] = dict(enabled=self.enabled, cloud=self.cloud, error=None,
                             devices=[self.device] if self.paired else [])
        if self.device["channel"] is not None:
            ac = dict(
                name="salon_ac", caption=self.device["name"], type="midea_ac", transport="midea",
                node_id="midea_" + DEVICE_ID, midea_id=DEVICE_ID, supla_channel=self.device["channel"],
                state=("off" if self.device["mode"] == "OFF" else "on") if self.paired else "unavailable",
                mode=self.device["mode"], target=self.device["target"], indoor=self.device["indoor"], can_command=False,
            )
            data["devices"].append(ac)
            if self.device["thermometer"] is not None:
                data["devices"].append(dict(
                    ac, name="salon_temperature", type="midea_temp", supla_channel=self.device["thermometer"],
                    caption_linked=True, state="available" if self.paired else "unavailable",
                    temperature=self.device["indoor"],
                ))
        await route.fulfill(json=data)

    async def action(self, route):
        action = route.request.url.rsplit("/", 1)[-1]
        payload = route.request.post_data_json
        self.calls.append((action, payload))
        data = {"ok": True}
        if action == "settings":
            self.enabled = payload["enabled"]
        elif action == "discover":
            data["devices"] = [
                dict(device, paired=self.paired and device["id"] == DEVICE_ID)
                for device in self.devices if not payload.get("ip") or device["ip"] == payload["ip"]
            ]
        elif action == "pair":
            if payload["method"] == "smarthome":
                error = ("Na tym koncie nie znaleziono wybranego klimatyzatora." if payload["password"] != "próba-wycieku"
                         else payload["password"])
                await route.fulfill(status=400, json={"error": error})
                return
            self.paired = True
            self.device["name"] = payload["name"]
        elif action == "command":
            self.device.update({key: value for key, value in payload.items() if key != "id"})
        elif action == "refresh":
            self.device["indoor"] = 23
        elif action == "channels":
            if payload["thermostat"]:
                self.device["channel"] = 21
            if payload["thermometer"]:
                self.device["thermometer"] = 22
        elif action == "rename":
            self.device["name"] = payload["name"]
        elif action == "forget":
            self.paired = False
        await route.fulfill(json=data)


async def login(page, base, fragment):
    await page.goto(base + "/login")
    await page.fill("#password", PANEL_PASSWORD)
    await page.get_by_role("button", name="Zaloguj").click()
    await page.wait_for_url(base + "/")
    await page.goto(base + "/#" + fragment)


async def test_midea_discovery_control_and_channels(tmp_path):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = MideaPanel()
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("pageerror", lambda error: errors.append(str(error)))
            await api.attach(page)
            await login(page, base, "system")
            toggle = page.get_by_role("switch", name="Włącz integrację Midea")
            await toggle.wait_for()
            assert not await toggle.is_checked()
            assert await page.locator("#nav-midea").is_hidden()

            await toggle.click()
            await page.wait_for_url(base + "/#midea")
            results = page.locator("#midea-results")
            await results.get_by_role("rowheader", name=DEVICE_IP).wait_for()
            assert api.calls[:2] == [("settings", {"enabled": True}), ("discover", {})]
            assert await results.locator("thead th[scope=col]").all_inner_texts() == ["Adres IP", "Protokół", "Połączenie"]
            await results.get_by_role("row", name="192.0.2.11", exact=False).get_by_role("button").click()
            assert await page.locator("#midea-method-box").is_hidden()
            assert await page.locator("#midea-local-fields").is_hidden()
            await page.click("#midea-pair-cancel")
            await page.fill("#midea-ip", DEVICE_IP)
            await page.click("#midea-scan")
            await results.get_by_role("rowheader", name=DEVICE_IP).wait_for()
            assert api.calls[-1] == ("discover", {"ip": DEVICE_IP})
            await results.get_by_role("button").click()
            assert await page.locator("#midea-pair-submit").is_disabled()
            assert not await page.locator("#midea-account-fields").is_visible()

            await page.fill("#midea-name", "Salon")
            await page.select_option("#midea-method", "smarthome")
            await page.fill("#midea-account", "konto@example.test")
            password = page.locator("#midea-password")
            assert await password.get_attribute("type") == "password"
            await password.fill("tylko-do-testu")
            await page.click("#midea-pair-submit")
            await page.get_by_text("Na tym koncie nie znaleziono wybranego klimatyzatora.").wait_for()
            assert await password.input_value() == ""
            await page.fill("#midea-account", "konto@example.test")
            await password.fill("próba-wycieku")
            await page.click("#midea-pair-submit")
            await page.get_by_text("Połączenie nie powiodło się.", exact=False).wait_for()
            assert await password.input_value() == ""
            assert "tylko-do-testu" not in await page.locator("#tab-midea").inner_text()
            assert "próba-wycieku" not in await page.locator("#tab-midea").inner_text()

            await page.select_option("#midea-method", "manual")
            for selector, value in [("#midea-token", TOKEN), ("#midea-key", KEY)]:
                field = page.locator(selector)
                assert await field.get_attribute("type") == "password"
                await field.fill(value)
            await page.evaluate("refresh()")
            assert await page.input_value("#midea-name") == "Salon"
            assert await page.input_value("#midea-token") == TOKEN
            assert await page.input_value("#midea-key") == KEY
            await page.click("#midea-pair-submit")
            card = page.get_by_role("article", name="Salon")
            await card.wait_for()
            assert api.calls[-1] == ("pair", dict(id=DEVICE_ID, name="Salon", method="manual", token=TOKEN, key=KEY))
            assert await page.input_value("#midea-token") == ""
            assert await page.input_value("#midea-key") == ""
            assert TOKEN not in await page.content()
            assert KEY not in await page.content()
            assert await card.get_by_role("row", name="W pokoju 22,5 °C").count() == 1
            assert not await card.get_by_role("link", name="Otwórz kanały SUPLA").is_visible()
            await results.get_by_role("button", name="Autoryzuj ponownie").click()
            assert await page.input_value("#midea-name") == "Salon"
            await page.click("#midea-pair-cancel")

            await card.locator(".midea-mode").select_option("COOL")
            await card.locator(".midea-target").fill("23.5")
            await page.evaluate("refresh()")
            assert await card.locator(".midea-target").input_value() == "23.5"
            await card.get_by_role("button", name="Zastosuj").click()
            await card.get_by_role("row", name="Tryb pracy Chłodzenie").wait_for()
            assert api.calls[-1] == ("command", {"id": DEVICE_ID, "mode": "COOL", "target": 23.5})
            await card.locator(".midea-target").fill("22.5")
            await card.get_by_role("button", name="Zastosuj").click()
            await card.get_by_role("row", name="Temperatura zadana 22,5 °C").wait_for()
            assert api.calls[-1] == ("command", {"id": DEVICE_ID, "target": 22.5})
            await card.get_by_role("button", name="Odśwież stan").click()
            await card.get_by_role("row", name="W pokoju 23 °C").wait_for()
            await card.get_by_text("Zarządzaj połączeniem").click()
            await card.get_by_role("textbox", name="Nazwa klimatyzatora").fill("Salon góra")
            await card.get_by_role("button", name="Zapisz nazwę").click()
            card = page.get_by_role("article", name="Salon góra")
            await card.wait_for()

            add = card.get_by_role("button", name="Dodaj do SUPLA…")
            api.device["online"] = False
            await page.evaluate("refresh()")
            assert await add.is_disabled()
            api.device["online"] = True
            await page.evaluate("refresh()")
            await add.click()
            confirm = page.locator("#confirm-dialog")
            checkbox = confirm.get_by_role("checkbox", name="Termometr pokojowy", exact=False)
            assert "Termostat klimatyzatora" in await confirm.inner_text()
            assert await checkbox.is_checked()
            await confirm.get_by_role("button", name="Anuluj").click()
            assert not any(action == "channels" for action, _ in api.calls)
            await add.click()
            await checkbox.uncheck()
            await confirm.get_by_role("button", name="Dodaj do SUPLA").click()
            await card.get_by_role("row", name="Kanały SUPLA termostat 21").wait_for()
            assert api.calls[-1] == ("channels", {"id": DEVICE_ID, "confirm": True, "thermostat": True, "thermometer": False})
            assert api.device["thermometer"] is None
            await card.get_by_role("button", name="Dodaj termometr do SUPLA…").click()
            assert await confirm.get_by_role("checkbox").count() == 0
            assert "Termometr pokojowy" in await confirm.inner_text()
            await confirm.get_by_role("button", name="Dodaj do SUPLA").click()
            await card.get_by_role("row", name="Kanały SUPLA termostat 21 · termometr 22").wait_for()
            await card.get_by_role("link", name="Otwórz kanały SUPLA").click()
            assert api.calls[-1] == ("channels", {"id": DEVICE_ID, "confirm": True, "thermostat": False, "thermometer": True})
            row = page.locator('#devices .item[data-key="salon_ac"]')
            child = page.locator('#devices .item.child[data-key="salon_temperature"]')
            assert await row.locator(".badge.midea").inner_text() == "Midea"
            assert "23 °C" in await child.locator(".sum").inner_text()
            await page.reload()
            await row.get_by_role("button", name="Szczegóły").click()
            assert await row.get_by_role("button", name="Usuń z SUPLA…").is_visible()
            assert await row.get_by_role("link", name="Diagnostyka").count() == 0
            await row.get_by_role("button", name="Zmień nazwę").click()
            await page.wait_for_url(base + "/#midea")
            name = card.get_by_role("textbox", name="Nazwa klimatyzatora")
            assert await name.evaluate("field => field === document.activeElement")
            assert await name.input_value() == "Salon góra"
            await name.fill("Salon piętro")
            await card.get_by_role("button", name="Zapisz nazwę").click()
            card = page.get_by_role("article", name="Salon piętro")
            await card.wait_for()
            assert api.calls[-1] == ("rename", {"id": DEVICE_ID, "name": "Salon piętro"})

            await card.get_by_role("link", name="Otwórz kanały SUPLA").click()
            await row.get_by_role("link", name="Steruj w Midea").click()
            await card.get_by_role("button", name="Zapomnij klimatyzator…").click()
            await confirm.get_by_role("button", name="Zapomnij", exact=True).click()
            await card.wait_for(state="detached")
            assert api.calls[-1] == ("forget", {"id": DEVICE_ID})
            await page.goto(base + "/#kanaly")
            assert "offline" in await row.locator(".sum").inner_text()
            if not await row.get_by_role("button", name="Zmień nazwę").is_visible():
                await row.get_by_role("button", name="Szczegóły").click()
            assert await row.get_by_role("button", name="Zmień nazwę").is_disabled()
            await row.get_by_role("link", name="Połącz ponownie").click()
            assert await page.locator("#midea-ip").evaluate("field => field === document.activeElement")
            await page.goto(base + "/#system")
            await toggle.click()
            await page.get_by_text("Wyłączono integrację.").wait_for()
            assert await page.locator("#nav-midea").is_hidden()
            await page.goto(base + "/#midea")
            assert await page.locator("#midea-disabled").get_by_role("link", name="Ustawieniach → System").is_visible()
            assert api.calls[-1] == ("settings", {"enabled": False})
            await page.goto(base + "/#kanaly")
            await row.get_by_role("link", name="Włącz Midea").click()
            await page.wait_for_url(base + "/#system")
            assert not await toggle.is_checked()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_midea_disable_waits_for_state_and_ignores_late_response(tmp_path):
    """Potwierdzenie pojawia się z nowym stanem, a spóźniona starsza odpowiedź go nie cofa."""
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = MideaPanel(enabled=True)
    phase = "normal"
    held = asyncio.Event()
    release = asyncio.Event()
    finish = asyncio.Event()

    async def state(route):
        started = phase
        if started == "blocked":  # kolejne odświeżenie nie może ukryć cofnięcia stanu
            await finish.wait()
            await route.abort()
            return
        data = await (await route.fetch()).json()
        data["midea"] = dict(enabled=api.enabled, cloud=True, error=None, devices=[])
        if started == "hold":
            held.set()
            await release.wait()
        elif started == "slow":
            await asyncio.sleep(0.5)
        await route.fulfill(json=data)

    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1440, "height": 1000})
            await page.route("**/api/state", state)
            await page.route("**/api/midea/*", api.action)
            await login(page, base, "system")
            nav = page.locator("#nav-midea")
            await nav.wait_for()
            phase = "hold"
            await page.evaluate("() => { window.lateRefresh = refresh(); }")
            await asyncio.wait_for(held.wait(), 10)
            phase = "slow"
            await page.get_by_role("switch", name="Włącz integrację Midea").click()
            await page.get_by_text("Wyłączono integrację.").wait_for()
            assert await nav.is_hidden()
            phase = "blocked"
            release.set()
            await page.evaluate("window.lateRefresh")
            assert await nav.is_hidden()
            finish.set()
            await page.unroute_all(behavior="ignoreErrors")
            await browser.close()
    finally:
        release.set()
        finish.set()
        await listener.close()
        await runner.cleanup()


@pytest.mark.parametrize("width", [320, 412])
async def test_midea_phone_menu_and_manual_credentials(tmp_path, width):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = MideaPanel(enabled=True, cloud=False)
    api.device["indoor"] = None
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 800}, is_mobile=True, has_touch=True)
            await api.attach(page)
            await login(page, base, "system")
            await page.get_by_role("switch", name="Włącz integrację Midea").wait_for()
            assert await page.locator("#nav-midea").is_hidden()
            await page.click("#menu-toggle")
            await page.click("#nav-midea")
            await page.click("#midea-scan")
            await page.locator("#midea-results").get_by_role("row", name=DEVICE_IP, exact=False).get_by_role("button").click()
            assert await page.locator("#midea-method option:not([hidden])").all_text_contents() == [
                "Wybierz metodę", "Token i klucz (lokalnie)",
            ]
            await page.select_option("#midea-method", "manual")
            await page.fill("#midea-name", "Klimatyzator na piętrze")
            await page.fill("#midea-token", TOKEN)
            await page.fill("#midea-key", KEY)
            assert await page.evaluate("document.documentElement.scrollWidth === innerWidth")
            await page.click("#midea-pair-submit")
            card = page.get_by_role("article", name="Klimatyzator na piętrze")
            await card.wait_for()
            assert await page.evaluate("document.documentElement.scrollWidth === innerWidth")
            assert await card.locator(".midea-target").is_disabled()
            await card.get_by_role("button", name="Dodaj do SUPLA…").click()
            confirm = page.locator("#confirm-dialog")
            assert await confirm.locator("ul li").all_inner_texts() == ["Termostat klimatyzatora"]
            await confirm.get_by_role("button", name="Dodaj do SUPLA").click()
            await card.locator(".midea-no-reading").wait_for()
            assert api.calls[-1] == ("channels", {"id": DEVICE_ID, "confirm": True, "thermostat": True, "thermometer": False})
            assert api.device["thermometer"] is None
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


@pytest.mark.parametrize("width", [320, 412])
async def test_midea_fan_control(tmp_path, width):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = MideaPanel(enabled=True)
    api.paired = True
    with_channel = width == 412
    api.device.update(fan_speed="AUTO", fan_speeds=["AUTO", "SILENT", "HIGH", "L3"], fan_custom=not with_channel,
                      channel=21 if with_channel else None)
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": width, "height": 800}, is_mobile=True, has_touch=True)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await api.attach(page)
            await login(page, base, "kanaly" if with_channel else "midea")
            if with_channel:
                await page.get_by_role("link", name="Steruj w Midea").click()
            card = page.get_by_role("article", name="Klimatyzator")
            await card.wait_for()
            fan = card.get_by_role("combobox", name="Prędkość wentylatora")
            percent = card.get_by_role("spinbutton", name="Prędkość wentylatora (%)")
            mode = card.get_by_role("combobox", name="Tryb pracy")
            target = card.locator(".midea-target")
            apply = card.get_by_role("button", name="Zastosuj")
            assert await fan.is_disabled()
            assert await fan.input_value() == "AUTO"
            assert await fan.locator("option").all_text_contents() == [
                "Wybierz prędkość", "Automatyczna", "Cicha", "Wysoka", "Poziom 3",
                *([] if with_channel else ["Własna (%)"]),
            ]
            assert not api.calls
            await mode.select_option("ON")
            assert await fan.is_disabled()
            await mode.select_option("COOL")
            assert await fan.is_enabled()
            await target.fill("23.5")
            await fan.select_option("HIGH")
            await page.evaluate("refresh()")
            assert await fan.input_value() == "HIGH"
            assert await target.input_value() == "23.5"
            assert await mode.input_value() == "COOL"
            await apply.click()
            await card.get_by_role("row", name="Prędkość wentylatora Wysoka").wait_for()
            assert api.calls[-1] == ("command", {"id": DEVICE_ID, "mode": "COOL", "target": 23.5, "fan_speed": "HIGH"})

            if with_channel:
                await fan.select_option("L3")
                speed = "L3"
            else:
                await fan.select_option("custom")
                await percent.fill("37.5")
                assert await percent.evaluate("input => input.validity.stepMismatch")
                await apply.click()
                assert len(api.calls) == 1
                await percent.fill("37")
                speed = 37
            api.device.update(mode="HEAT", target=24)
            await page.evaluate("refresh()")
            assert await mode.input_value() == "HEAT"
            assert await target.input_value() == "24"
            if with_channel:
                assert await fan.input_value() == "L3"
            else:
                assert await percent.input_value() == "37"
            assert await page.evaluate("document.documentElement.scrollWidth === innerWidth")
            await apply.click()
            speed_label = "Poziom 3" if with_channel else "37%"
            await card.get_by_role("row", name=f"Prędkość wentylatora {speed_label}").wait_for()
            assert api.calls[-1] == ("command", {"id": DEVICE_ID, "fan_speed": speed})

            await fan.select_option("SILENT")
            await mode.select_option("DRY")
            assert await fan.is_disabled()
            await apply.click()
            await card.get_by_role("row", name="Tryb pracy Osuszanie").wait_for()
            assert api.calls[-1] == ("command", {"id": DEVICE_ID, "mode": "DRY"})
            assert await fan.is_disabled()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_midea_read_only(tmp_path):
    _, _, runner, listener = await panel(tmp_path, None)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = MideaPanel(enabled=True)
    api.paired = True
    api.device.update(mode="COOL", fan_speed=45, fan_speeds=["AUTO"], fan_custom=True)
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            await api.attach(page)
            await page.goto(base + "/#midea")
            card = page.get_by_role("article", name="Klimatyzator")
            await card.wait_for()
            assert await card.locator(".midea-mode").is_disabled()
            assert await card.locator(".midea-fan").is_disabled()
            assert await card.locator(".midea-fan-percent").is_disabled()
            assert await card.get_by_role("button", name="Odśwież stan").is_disabled()
            assert await card.get_by_role("button", name="Dodaj do SUPLA…").is_disabled()
            assert await page.locator("#midea-scan").is_disabled()
            await page.goto(base + "/#system")
            assert await page.get_by_role("switch", name="Włącz integrację Midea").is_disabled()
            assert not api.calls
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()


async def test_midea_with_real_panel_api_and_fake_lan(tmp_path, monkeypatch):
    """Przeglądarka, API, pliki i generator SUPLA razem. Tylko klimatyzator i broker są atrapami."""
    from unittest.mock import AsyncMock

    from m2s_bridge import midea_lan as lan
    from test_midea_service import FakeAC, KEYS, V3

    monkeypatch.setattr(lan, "discover", AsyncMock(return_value=[V3]))
    monkeypatch.setattr(lan, "Connection", FakeAC)
    monkeypatch.setattr(lan, "owner_keys", AsyncMock())
    manager, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD, auto_add=False)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 915}, has_touch=True, is_mobile=True)
            page.set_default_timeout(6000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await login(page, base, "system")
            await page.get_by_role("switch", name="Włącz integrację Midea").click()
            await page.locator("#midea-results").get_by_role("button").click()
            await page.fill("#midea-name", "Klimatyzacja")
            await page.select_option("#midea-method", "manual")
            await page.fill("#midea-token", KEYS.token)
            await page.fill("#midea-key", KEYS.key)
            await page.click("#midea-pair-submit")
            card = page.get_by_role("article", name="Klimatyzacja")
            await card.wait_for()
            assert not manager.config.devices
            await card.locator(".midea-mode").select_option("HEAT")
            await card.locator(".midea-target").fill("20.5")
            await card.get_by_role("button", name="Zastosuj").click()
            await card.get_by_role("row", name="Temperatura zadana 20,5 °C").wait_for()
            assert manager.midea.live[V3.id].connection.commands == [lan.Command("HEAT", 20.5)]
            await card.locator(".midea-add-channels").click()
            confirm = page.locator("#confirm-dialog")
            await confirm.get_by_role("checkbox").uncheck()
            await confirm.get_by_role("button", name="Dodaj do SUPLA").click()
            await card.get_by_role("row", name="Kanały SUPLA termostat 0", exact=True).wait_for()
            assert [d.type for d in manager.config.devices] == ["midea_ac"]
            await card.get_by_role("button", name="Dodaj termometr do SUPLA…").click()
            await confirm.get_by_role("button", name="Dodaj do SUPLA").click()
            await card.get_by_role("row", name="Kanały SUPLA termostat 0 · termometr 1").wait_for()
            await card.get_by_role("link", name="Otwórz kanały SUPLA").click()
            await page.reload()
            await page.locator("#devices .item.child").get_by_text("21,5 °C", exact=True).wait_for()
            assert len(manager.config.devices) == 2
            assert await page.evaluate("document.documentElement.scrollWidth === innerWidth")
            await page.locator("#devices .item:not(.child)").get_by_role("button", name="Szczegóły").click()
            await page.locator("#devices .item:not(.child)").get_by_role("button", name="Zmień nazwę").click()
            await card.get_by_role("textbox", name="Nazwa klimatyzatora").fill("Pokój na piętrze")
            await card.get_by_role("button", name="Zapisz nazwę").click()
            await page.get_by_role("article", name="Pokój na piętrze").wait_for()
            assert manager.config.devices[0].caption == "Pokój na piętrze"
            lan.owner_keys.assert_not_awaited()
            assert not errors
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

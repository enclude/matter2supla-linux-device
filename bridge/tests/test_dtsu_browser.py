# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Konfiguracja licznika DTSU i dwukierunkowa historia w Chromium z atrapą API."""

import time

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip, panel


IP = "192.168.10.20"
CHANNEL = 21


class DtsuPanel:
    def __init__(self):
        self.calls = []
        self.reject_channel = False
        self.plug_meter = False
        self.data = {
            "id": "dtsu", "enabled": False, "configured": False, "ip": "", "path": "/public",
            "order": "ABC", "energy_on_l3": False, "online": False, "reading": None, "channel": None,
            "last_seen": None, "age_sec": None, "error": None, "error_increase": 0, "total_errors": None,
        }

    async def attach(self, page):
        await page.route("**/api/state", self.state)
        await page.route("**/api/dtsu/*", self.action)
        await page.route("**/api/energy", self.meters)
        await page.route("**/api/energy/*", self.history)

    async def state(self, route):
        state = await (await route.fetch()).json()
        state["dtsu"] = self.data
        if self.data["channel"] is not None:
            state["devices"].append(dict(
                name="dtsu", caption="Licznik DTSU", type="dtsu_meter", transport="dtsu", supla_channel=CHANNEL,
                state="sensor" if self.data["online"] else "unavailable", last_seen=self.data["last_seen"],
            ))
        if self.plug_meter:
            state["devices"].append(dict(name="gniazdko", caption="Licznik gniazdka", type="meter", supla_channel=22,
                                         detached=True, state="unavailable"))
        await route.fulfill(json=state)

    def sample(self, order):
        phases = {letter: dict(letter=letter, voltage=230 + i, current=1 + i, power=100 * i - 250, power_factor=-0.75)
                  for i, letter in enumerate("ABC")}
        return dict(model="DTSU666CT", status="OK", read_time="14:05:12", queries=120, total_errors=2,
                    phases=[phases[letter] for letter in order], frequency=50.02, power=-450,
                    import_kwh=12.150, export_kwh=1.500)

    def fresh_sample(self):
        self.data.update(online=True, reading=self.sample(self.data["order"]), last_seen=time.time(),
                         age_sec=1, total_errors=2)

    async def action(self, route):
        path = route.request.url.rsplit("/", 1)[-1]
        payload = route.request.post_data_json
        assert route.request.method == "POST"
        self.calls.append((path, payload))
        result = {"ok": True}
        if path == "settings":
            self.data.update(enabled=payload["enabled"], online=False, reading=None, age_sec=None,
                             error=None, error_increase=0, total_errors=None)
        elif path == "check":
            result["preview"] = dict(self.data, **payload, online=True, reading=self.sample(payload["order"]), age_sec=0)
        elif path == "save":
            self.data.update(payload, configured=True, online=False)
        elif path == "channel" and self.reject_channel:
            await route.fulfill(status=409, json={"error": "Numer kanału jest zajęty."})
            return
        elif path == "channel" and payload == {"confirm": True}:
            self.data["channel"] = CHANNEL
        else:
            raise AssertionError((path, payload))
        await route.fulfill(json=result)

    async def meters(self, route):
        meters = [dict(channel=CHANNEL, caption="Licznik DTSU", available=self.data["online"], values={"power": -450},
                       counter_kwh=12.150, counter_export_kwh=1.5, today_wh=175, month_wh=350,
                       today_export_wh=450, month_export_wh=900)]
        if self.plug_meter:
            meters.append(dict(channel=22, caption="Licznik gniazdka", values={"power": 30}, available=True,
                               counter_kwh=5, today_wh=23, month_wh=400))
        await route.fulfill(json=dict(meters=meters, storage_error=None, raw_keep_days=90, hourly_keep_days=730))

    async def history(self, route):
        now = int(time.time())
        channel = int(route.request.url.split("/energy/")[-1].split("?")[0])
        dtsu = channel == CHANNEL
        slot = dict(t=now - 3600, label="18", title="18:00", wh=175, max_w=300)
        if dtsu:
            slot["export_wh"] = 450
        payload = dict(channel=channel, view="24h", now=now, start=now - 86400, end=now, tz="Europe/Warsaw",
                       bars=dict(step="hour", slots=[slot]), total_wh=175,
                       power=dict(step=300, points=[[now - 1200, -600 if dtsu else 60], [now - 900, 300]]))
        if dtsu:
            payload["total_export_wh"] = 450
        await route.fulfill(json=payload)


async def test_dtsu_settings_channel_and_history(tmp_path):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    api = DtsuPanel()
    errors = []
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 320, "height": 860})
            page.on("pageerror", lambda error: errors.append(str(error)))
            await api.attach(page)
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.get_by_role("button", name="Zaloguj").click()
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#system")
            toggle = page.get_by_role("switch", name="Włącz licznik trójfazowy DTSU")
            await toggle.wait_for()
            assert not await toggle.is_checked()
            assert await page.locator("#nav-energy").evaluate("button => button.hidden")
            assert await page.locator("#dtsu-form").is_hidden()
            assert not api.calls

            await toggle.click()
            form = page.locator("#dtsu-form")
            await form.wait_for()
            assert api.calls == [("settings", {"enabled": True})]
            assert await page.input_value("#dtsu-path") == "/public"
            assert await page.input_value("#dtsu-order") == "ABC"
            energy = form.get_by_role("checkbox", name="Przekazuj energię pobraną i oddaną do SUPLA (kWh)")
            assert not await energy.is_checked()
            assert "po 0 kWh na L1 i L2" in await form.locator("#dtsu-energy-hint").inner_text()
            assert await page.locator("#dtsu-order option").evaluate_all("options => options.map(o => o.value)") == [
                "ABC", "ACB", "BAC", "BCA", "CAB", "CBA",
            ]
            await page.fill("#dtsu-ip", IP)
            await page.fill("#dtsu-path", "/odczyt")
            await page.select_option("#dtsu-order", "ACB")
            check = form.get_by_role("button", name="Sprawdź połączenie")
            preview = page.locator("#dtsu-preview")
            await check.click()
            await preview.wait_for()
            payload = dict(ip=IP, path="/odczyt", order="ACB", energy_on_l3=False)
            assert api.calls[-1] == ("check", payload)
            assert await preview.locator("#dtsu-preview-energy").is_hidden()

            await energy.check()
            assert await preview.is_hidden()
            await page.evaluate("refresh()")
            assert await page.input_value("#dtsu-ip") == IP
            assert await page.input_value("#dtsu-path") == "/odczyt"
            assert await page.input_value("#dtsu-order") == "ACB"
            assert await energy.is_checked()
            payload["energy_on_l3"] = True
            await check.click()
            await preview.wait_for()
            assert api.calls[-1] == ("check", payload)
            assert await page.locator("#dtsu-live").is_hidden()
            assert not api.data["energy_on_l3"] and not api.data["configured"] and api.data["channel"] is None
            assert await preview.locator("table.data tbody th").all_inner_texts() == ["L1 · A", "L2 · C", "L3 · B"]
            assert "−450 W" in (await preview.inner_text()).replace("-", "−")
            assert "Energia oddana" in await preview.inner_text()
            assert "po zapisaniu ustawienia i dodaniu kanału" in await preview.locator("#dtsu-preview-energy").inner_text()
            for width in (320, 390, 412, 1440):
                await page.set_viewport_size({"width": width, "height": 860})
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            await page.set_viewport_size({"width": 320, "height": 860})
            await form.get_by_role("button", name="Zapisz", exact=True).click()
            await page.get_by_text("Zapisano ustawienia licznika.").wait_for()
            assert api.calls[-1] == ("save", payload)
            assert await preview.is_hidden()
            assert "po dodaniu kanału SUPLA" in await page.locator("#dtsu-live-energy").inner_text()

            await page.goto(base + "/#kanaly")
            card = page.get_by_role("article", name="Licznik trójfazowy DTSU")
            await card.wait_for()
            add = card.get_by_role("button", name="Dodaj kanał SUPLA")
            assert await add.is_disabled()
            api.fresh_sample()
            await page.evaluate("refresh()")
            assert await add.is_enabled()
            await add.click()
            confirm = page.locator("#confirm-dialog")
            assert "sumy energii pobranej i oddanej na L3 oraz po 0 kWh na L1 i L2" in await confirm.inner_text()
            await confirm.get_by_role("button", name="Anuluj").click()
            assert not any(action == "channel" for action, _ in api.calls)
            api.reject_channel = True
            await add.click()
            await confirm.get_by_role("button", name="Dodaj kanał SUPLA").click()
            await card.get_by_text("Numer kanału jest zajęty.").wait_for()
            assert await page.locator("#nav-energy").evaluate("button => button.hidden")
            api.reject_channel = False
            await add.click()
            await confirm.get_by_role("button", name="Dodaj kanał SUPLA").click()
            row = page.locator('#devices .item[data-key="dtsu"]')
            await row.wait_for()
            assert api.calls[-1] == ("channel", {"confirm": True})
            assert await card.is_hidden()
            assert await row.locator(".badge.dtsu").inner_text() == "DTSU"
            await row.get_by_role("button", name="Szczegóły").click()
            assert await row.get_by_text("Usuń z SUPLA…").count() == 0
            assert await row.get_by_text("Diagnostyka").count() == 0
            assert await row.get_by_text("Wysyłanie kWh do SUPLA na L3 jest włączone.").is_visible()
            assert await row.get_by_text("12,150 kWh", exact=True).is_visible()
            assert await row.get_by_text("1,500 kWh", exact=True).is_visible()
            for width in (320, 412, 1440):
                await page.set_viewport_size({"width": width, "height": 860})
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                assert await row.locator(".sum").evaluate(
                    "el => el.scrollWidth <= el.clientWidth && el.clientHeight <= Math.ceil(parseFloat(getComputedStyle(el).lineHeight))"
                ), width
            await page.set_viewport_size({"width": 320, "height": 860})
            await row.get_by_role("link", name="Ustawienia licznika").click()
            await page.wait_for_url(base + "/#system")
            assert await page.locator("#dtsu-saved-channel").inner_text() == "Otwórz kanał SUPLA 21"
            assert await energy.is_checked()
            live_energy = page.locator("#dtsu-live-energy")
            assert "na L3 jest włączone" in await live_energy.inner_text()

            await energy.uncheck()
            await form.get_by_role("button", name="Zapisz", exact=True).click()
            await page.get_by_text("Zapisano ustawienia licznika.").wait_for()
            assert api.calls[-1] == ("save", dict(payload, energy_on_l3=False))
            assert api.data["channel"] == CHANNEL
            assert "jest wyłączone" in await live_energy.inner_text()

            await energy.check()
            await form.get_by_role("button", name="Zapisz", exact=True).click()
            await page.get_by_text("Zapisano ustawienia licznika.").wait_for()
            assert api.calls[-1] == ("save", payload)
            assert api.data["channel"] == CHANNEL
            assert "na L3 jest włączone" in await live_energy.inner_text()

            api.data.update(online=False, reading=None, age_sec=16, error="Brak świeżych danych", error_increase=1)
            await page.evaluate("refresh()")
            assert "Offline" in await page.locator("#dtsu-live-state").inner_text()
            assert "16 s" in await page.locator("#dtsu-live-reading").inner_text()
            assert "+1" in await page.locator("#dtsu-live-reading").inner_text()
            await toggle.click()
            await page.get_by_text("Wyłączono licznik.").wait_for()
            assert await form.is_hidden()
            assert not await page.locator("#nav-energy").evaluate("button => button.hidden")
            assert await page.locator("#dtsu-saved-channel").is_visible()

            api.plug_meter = True
            await page.evaluate("refresh()")
            await page.locator("#dtsu-saved-channel").click()
            assert await row.locator(".sum").inner_text() == "Licznik wyłączony"
            await row.get_by_role("button", name="Wykres").click()
            await page.locator("#energy-export-bars svg").wait_for()
            assert await page.locator("#energy-meter").input_value() == str(CHANNEL)
            assert await page.locator("#energy-bars h3").inner_text() == "Energia pobrana na godzinę"
            assert await page.locator("#energy-export-bars h3").inner_text() == "Energia oddana na godzinę"
            assert "-600 W" in await page.locator("#energy-power svg").text_content()
            assert "450 Wh" in await page.locator("#energy-table tfoot").text_content()
            await page.select_option("#energy-meter", "22")
            await page.locator("#energy-export-bars").wait_for(state="hidden")
            assert await page.locator("#energy-bars h3").inner_text() == "Energia na godzinę"
            assert "Energia oddana" not in await page.locator("#energy-table thead").text_content()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_dtsu_read_only_panel(tmp_path):
    _, _, runner, listener = await panel(tmp_path, None)
    api = DtsuPanel()
    api.data.update(enabled=True, configured=True, ip=IP, energy_on_l3=True)
    api.fresh_sample()
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 412, "height": 860})
            await api.attach(page)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/#system")
            await page.locator("#dtsu-live").wait_for()
            assert "DTSU666CT" in await page.locator("#dtsu-live").inner_text()
            assert await page.locator("#dtsu-energy-on-l3").is_checked()
            for field in ("enabled", "ip", "path", "order", "energy-on-l3", "check", "save"):
                assert await page.locator(f"#dtsu-{field}").is_disabled()
            await page.goto(base + "/#kanaly")
            await page.locator("#dtsu-candidate").wait_for()
            assert await page.locator("#dtsu-add-channel").is_disabled()
            assert not api.calls
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

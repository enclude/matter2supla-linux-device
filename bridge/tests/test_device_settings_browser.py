# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ustawienia w urządzeniu w prawdziwym Chromium (bez okna): rozwinięcie szczegółów, zapis z listy i z pola,
czas przejścia bramki, szczegóły urządzenia Zigbee, panel bez hasła tylko do podglądu.

Kontroler Matter to atrapa z zapisem i odczytem atrybutów (żarówka KAJPLATS ze zrzutu), sieć Zigbee - atrapa
bramy zha. Bez Playwright i Chromium test jest pomijany (ścieżka do Chromium w `M2S_CHROMIUM`)."""

from __future__ import annotations

import asyncio
import json
import os

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge import zigbee as zb
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app
from m2s_bridge.zigbee_model import ZigbeeSettings

from conftest import PANEL_PASSWORD, wait_js
from test_device_settings import SettingsClient, fixture_node
from test_manager import FakeMqtt
from zigbee_fakes import FakeGateway, bulb_snapshot, factory_for


async def panel(tmp_path, password):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    lamp = fixture_node("ikea-kajplats-e27-ws.json", 3)
    client = SettingsClient([lamp])
    manager.matter_client = client
    await manager.core.matter_connected(client, [lamp])
    zdir = tmp_path / "zigbee"
    zdir.mkdir()
    (zdir / "setup.json").write_text(json.dumps({"mode": "new", "channel": 15}))
    snapshot = bulb_snapshot()
    snapshot["endpoints"]["1"]["in"]["6"]["16387"] = 255
    service = zb.ZigbeeService(ZigbeeSettings(radio="ziggurat", path="ws://127.0.0.1:9"), manager.core, zdir,
                               factory_for(FakeGateway([snapshot])))
    manager.attach_zigbee(service)
    task = asyncio.create_task(service.run())
    async with asyncio.timeout(2):
        while service.state != "running":
            await asyncio.sleep(0.01)
    await manager.auto_add()
    runner = web.AppRunner(create_app(manager, password))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, client, task, runner, listener


async def open_details(page, title):
    row = page.locator(".item", has_text=title).first
    await row.get_by_role("button", name="Szczegóły", exact=True).click()
    await row.locator(".dev-settings").wait_for()
    return row


async def test_settings_in_browser(tmp_path):
    manager, client, task, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:   # brak pobranego Chromium
                pytest.skip(f"Chromium niedostępny: {err}")
            page = await browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#kanaly")
            matter = manager.config.devices[0]
            row = await open_details(page, matter.caption or matter.name)
            box = row.locator(".dev-settings")
            labels = await box.locator(".ds-row label").all_inner_texts()
            assert labels[:2] == ["Po powrocie zasilania", "Jasność po powrocie zasilania"]
            assert any(t.startswith("Czas przejścia poleceń bramki") for t in labels)
            # lista: zapis od razu, wynik z potwierdzeniem odczytem zostaje po przebudowie listy
            first = box.locator(".ds-row").nth(0).locator("select")
            assert await first.input_value() == "on"
            await first.select_option("off")
            await wait_js(page, "document.querySelector('.dev-settings .ds-status').textContent.includes('potwierdzone')")
            assert client.writes[-1] == (3, "1/6/16387", 0)
            await page.wait_for_timeout(2300)   # odświeżenie co 2 s
            assert "potwierdzone" in await box.locator(".ds-status").inner_text()
            assert await box.locator(".ds-row").nth(0).locator("select").input_value() == "off"
            # „wartość %” - pole z fokusem, zapis Enterem
            level = box.locator(".ds-row").nth(1)
            await level.locator("select").select_option("value")
            field = level.locator("input[type=number]")
            await field.wait_for()
            await wait_js(page, "document.activeElement && document.activeElement.type === 'number'")
            await field.fill("40")
            await page.wait_for_timeout(2300)   # w trakcie wpisywania lista się nie przebudowuje
            assert await field.input_value() == "40"
            await field.press("Enter")
            await wait_js(page, "document.querySelector('.dev-settings .ds-status').textContent.includes('40%')")
            assert client.writes[-1] == (3, "1/8/16384", 102)
            # zła wartość nie idzie do urządzenia
            transition = box.locator(".ds-row", has_text="Czas przejścia poleceń bramki")
            await transition.locator("input").fill("99")
            await transition.locator("button", has_text="Zapisz").click()
            await wait_js(page, "document.querySelector('.dev-settings .ds-status').textContent.includes('0-60')")
            await transition.locator("input").fill("1.5")
            await transition.locator("button", has_text="Zapisz").click()
            await wait_js(page, "document.querySelector('.dev-settings .ds-status').textContent.includes('Zapisano')")
            assert manager.config.devices[0].transition == 15
            # urządzenie Zigbee: szczegóły sieci i przyciski
            zigbee = next(d for d in manager.config.devices if d.transport == "zigbee")
            zrow = await open_details(page, zigbee.caption or zigbee.name)
            table = zrow.locator("table.facts").first
            assert await table.locator("thead th[scope=col]").all_inner_texts() == ["Parametr", "Wartość"]
            assert await table.locator("tbody tr > th[scope=row] + td").count() > 0
            facts = await table.inner_text()
            assert "LQI 180" in facts and "RSSI -60 dBm" in facts and "router" in facts
            assert await zrow.locator("button", has_text="Rozpoznaj ponownie").count() == 1
            assert await zrow.locator("details.clusters summary").inner_text() == "Endpointy i klastry (1)"
            zbox = zrow.locator(".dev-settings")
            assert await zbox.locator(".ds-row").nth(0).locator("select").input_value() == "previous"
            await zbox.locator("button", has_text="Odczytaj z urządzenia").click()
            await zrow.locator(".ds-status .notice").wait_for()
            await browser.close()
    finally:
        task.cancel()
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_settings_read_only_without_password(tmp_path):
    manager, client, task, runner, listener = await panel(tmp_path, None)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            page = await browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda err: errors.append(str(err)))
            await page.goto(f"http://127.0.0.1:{listener.ports[0]}/#kanaly")
            matter = manager.config.devices[0]
            row = await open_details(page, matter.caption or matter.name)
            box = row.locator(".dev-settings")
            assert await box.locator("select").first.is_disabled()
            assert "tylko podgląd" in await box.inner_text()
            assert client.writes == []
            await browser.close()
    finally:
        task.cancel()
        await listener.close()
        await runner.cleanup()
    assert not errors, errors

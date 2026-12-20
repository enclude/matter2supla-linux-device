# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sekcja „Import z bramki ESP” (zakładka System) w prawdziwym Chromium z CSP panelu: odrzucony plik z listą
powodów, podgląd poprawnej kopii bez sekretów, warunki, pole wyboru „bramka ESP odłączona”, okno potwierdzenia,
zlecenie dla hosta i wynik z pliku hosta. Host to atrapa. Bez Playwright i Chromium test jest pomijany."""

from __future__ import annotations

import os
import time

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

import esp_backup_builder as eb  # noqa: E402
from m2s_bridge import esp_upload  # noqa: E402
from m2s_bridge import maintenance as mt, manager as manager_module, zigbee_model  # noqa: E402
from m2s_bridge.config import parse_config  # noqa: E402
from m2s_bridge.manager import Manager  # noqa: E402
from m2s_bridge.panel_listener import PanelListener  # noqa: E402
from m2s_bridge.web import create_app  # noqa: E402

from conftest import PANEL_PASSWORD, wait_js  # noqa: E402


async def start_panel(cfg):
    manager = Manager(parse_config({}), cfg / "devices.yaml", cfg / "supla" / "supla-device.yaml", "s", "m")
    manager.core._matter = object()   # kontroler połączony, bez urządzeń
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD, None, cfg / "web-sessions.json"))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return runner, listener, manager


def text_of(element_id: str) -> str:
    return f"document.getElementById('{element_id}').textContent"


@pytest.mark.parametrize("network_only", [False, True])
async def test_esp_import_section_flow(tmp_path, network_only):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=1\nupdate=0\nesp_import=1\n")
    good = tmp_path / "bramka.m2s"
    good.write_bytes(eb.full().text("supla", "wifissid", "Siec-Testowa").text("supla", "wifipasswd", "haslo-testowe-1").build())
    bad = tmp_path / "zla.m2s"
    bad.write_bytes(eb.minimal(firmware="v9.0.0").build())
    runner, listener, _ = await start_panel(cfg)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:   # brak pobranego Chromium
                pytest.skip(f"Chromium niedostępny: {err}")
            page = await browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#system")
            await wait_js(page, "!document.getElementById('esp-actions').hidden")
            conditions = await page.locator("#esp-conditions").inner_text()
            assert "tak - świeża instalacja" in conditions and "nie -" not in conditions
            mode = page.locator("#esp-mode")
            assert await mode.is_disabled() and await mode.input_value() == "full"
            assert "aktualizacji hosta" in await page.locator("#esp-mode-hint").inner_text()
            (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=1\nupdate=0\nesp_import=2\n")
            await page.reload()
            await wait_js(page, "!document.getElementById('esp-mode').disabled")
            assert await mode.input_value() == "full"
            if network_only:
                await mode.select_option("network")
            # plik z nowszego firmware: lista powodów, nic nie zostaje
            await page.set_input_files("#esp-file", str(bad))
            await wait_js(page, text_of("esp-status") + ".includes('Kopia odrzucona')")
            assert "nowszego" in await page.locator("#esp-status").inner_text()
            assert not (cfg / esp_upload.UPLOAD_NAME).exists()
            assert await page.locator("#esp-preview").is_hidden()
            # poprawna kopia: podgląd bez sekretów, import dopiero po zaznaczeniu pola
            await page.set_input_files("#esp-file", str(good))
            await wait_js(page, "!document.getElementById('esp-preview').hidden")
            preview = await page.locator("#esp-preview-body").inner_text()
            assert await mode.is_disabled()
            if network_only:
                assert "Urządzenia Matter:" in preview and "Sieć Thread z kopii" in preview
                assert "Konto SUPLA:" not in preview and "s***.example.org" not in preview and "undefined" not in preview
                assert await page.locator("#esp-wifi-label").is_hidden()
                await page.reload()
                await wait_js(page, "!document.getElementById('esp-preview').hidden")
                assert await mode.input_value() == "network"
            else:
                assert "Kanały SUPLA: 21" in preview and "przekaźnik: 2" in preview and "s***.example.org" in preview
                assert await page.locator("#esp-wifi-label").is_visible()
            assert "svr1.example.org" not in preview and "test@example.org" not in preview
            assert "Kopia odrzucona" not in await page.locator("#esp-status").inner_text()
            assert await page.locator("#esp-start").is_disabled()
            await page.check("#esp-off")
            await wait_js(page, "!document.getElementById('esp-start').disabled")
            if not network_only:
                await page.check("#esp-wifi")
            await page.click("#esp-start")
            dialog = page.locator("#confirm-dialog")
            await dialog.wait_for()
            body = await dialog.inner_text()
            assert "nie włączaj już nigdy" in body
            if network_only:
                assert "Kanały dodasz ręcznie" in body and "tym samym urządzeniem" not in body
                assert "dane Wi-Fi bramki ESP zostaną pominięte" in body
            else:
                assert "tym samym urządzeniem w SUPLA Cloud" in body
                assert "sieć Wi-Fi bramki ESP zostanie zapisana" in body
            await page.click("#confirm-cancel")
            assert not (cfg / mt.REQUEST_NAME).exists()
            await page.click("#esp-start")
            await dialog.wait_for()
            await page.click("#confirm-ok")
            await wait_js(page, text_of("esp-status") + ".includes('Zlecenie przekazane hostowi')")
            request = dict(line.split("=", 1) for line in (cfg / mt.REQUEST_NAME).read_text().splitlines())
            assert request["action"] == "esp_import" and request["with_wifi"] == ("0" if network_only else "1")
            assert request.get("network_only", "0") == ("1" if network_only else "0")
            assert await page.locator("#esp-pick").is_disabled() and await page.locator("#esp-start").is_disabled()
            # host podejmuje zlecenie (plik i zlecenie znikają), postęp, potem wynik
            (cfg / mt.REQUEST_NAME).unlink()
            (cfg / esp_upload.UPLOAD_NAME).unlink()
            now = int(time.time())
            (cfg / mt.RESULT_NAME).write_text(
                '{"action": "esp_import", "state": "running", "message": "Uruchamiam kontroler Matter i łącznik", '
                f'"archive": "", "started": {now}}}\n')
            await wait_js(page, text_of("esp-status") + ".includes('Import w toku: Uruchamiam kontroler')")
            (cfg / mt.RESULT_NAME).write_text(
                '{"action": "esp_import", "state": "ok", "message": "Import zakończony. SUPLA: Registered and ready.", '
                f'"archive": "", "started": {now}, "finished": {now + 120}}}\n')
            await wait_js(page, text_of("esp-status") + ".includes('Import zakończony')")
            assert await page.locator("#esp-preview").is_hidden()
            assert "Import z bramki ESP" in await page.locator("#maint-status").inner_text()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_esp_import_disabled_host_shows_how_to_enable(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=0\nupdate=0\nesp_import=0\n")
    runner, listener, _ = await start_panel(cfg)
    errors: list[str] = []
    try:
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            page = await browser.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#system")
            await wait_js(page, text_of("esp-status") + ".includes('M2S_HOST_MAINTENANCE=1')")
            status = await page.locator("#esp-status").inner_text()
            assert "wyłączony" in status and "sudo ./host/import-esp.sh" in status
            assert await page.locator("#esp-actions").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_esp_import_hides_form_for_existing_network(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=1\nupdate=0\nesp_import=2\n")
    matter = tmp_path / "matter"
    matter.mkdir()
    monkeypatch.setattr(manager_module, "_MATTER_DATA", matter)
    monkeypatch.setenv("M2S_ZIGBEE_DATA", str(tmp_path))
    runner, listener, manager = await start_panel(cfg)
    try:
        # Sama obecność kontrolera i wybór koordynatora nie oznaczają skonfigurowanej sieci.
        manager.server_info["thread_credentials_set"] = True
        monkeypatch.setattr(manager, "zigbee_view", lambda: {"enabled": True, "state": "starting"})
        async with playwright_api.async_playwright() as p:
            try:
                browser = await p.chromium.launch(executable_path=os.environ.get("M2S_CHROMIUM") or None)
            except Exception as err:
                pytest.skip(f"Chromium niedostępny: {err}")
            page = await browser.new_page()
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#system")
            section = page.locator("#esp-section")
            await section.wait_for()

            # Węzeł Matter potwierdzony przez kontroler.
            manager.core._store_node({"node_id": 42, "available": True, "attributes": {}})
            await page.evaluate("refresh()")
            assert await section.is_hidden()

            # Zapis prawdziwej sieci Zigbee pozostaje dowodem po utracie radia.
            manager.core._nodes.clear()
            backup = tmp_path / zigbee_model.BACKUP_NAME
            backup.write_text("{}")
            await page.evaluate("refresh()")
            assert await section.is_hidden()
            backup.unlink()

            # Restart łącznika przy niedostępnym kontrolerze. Pusty plik fabric nie jest siecią.
            manager.core._matter = None
            node_file = matter / "fedcba9876543210.json"
            node_file.write_text('{"nodes": {}}')
            await page.evaluate("refresh()")
            assert await section.is_visible()
            node_file.write_text('{"nodes": {"42": {}}}')
            await page.evaluate("refresh()")
            assert await section.is_hidden()

            # Trwający import ma pozostać widoczny także po pojawieniu się sieci.
            now = int(time.time())
            (cfg / mt.RESULT_NAME).write_text(
                f'{{"action": "esp_import", "state": "running", "message": "Kończę import", "started": {now}}}'
            )
            await page.evaluate("refresh()")
            assert await section.is_visible()
            assert "Kończę import" in await page.locator("#esp-status").inner_text()
            assert await page.locator("#esp-actions").is_hidden()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

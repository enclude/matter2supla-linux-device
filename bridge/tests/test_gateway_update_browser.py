# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przycisk „Aktualizuj” (wersja bramki) w prawdziwym Chromium z CSP panelu: okno potwierdzenia, zlecenie,
postęp z pliku stanu hosta, zniknięcie łącznika w trakcie (restart usług) i powrót w nowej wersji z wynikiem.
Host to atrapa (test sam zapisuje config/update-status.json). Bez Playwright i Chromium test jest pomijany."""

from __future__ import annotations

import json
import os
import time

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge import gateway_update as gu  # noqa: E402
from m2s_bridge import maintenance as mt  # noqa: E402
from m2s_bridge.config import parse_config  # noqa: E402
from m2s_bridge.manager import Manager  # noqa: E402
from m2s_bridge.panel_listener import PanelListener  # noqa: E402
from m2s_bridge.web import create_app  # noqa: E402

from conftest import PANEL_PASSWORD, wait_js  # noqa: E402


async def start_panel(cfg, current, latest, port=0):
    manager = Manager(parse_config({}), cfg / "devices.yaml", cfg / "supla" / "supla-device.yaml", "s", "m")
    manager.updates.current, manager.updates.latest = current, latest
    manager.updates.release_url = "https://github.com/enclude/matter2supla-linux-device/releases/tag/v" + latest
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD, None, cfg / "web-sessions.json"))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", port)
    return runner, listener


async def stop_panel(runner, listener):
    await listener.close()
    await runner.cleanup()


def text_of(element_id: str) -> str:
    return f"document.getElementById('{element_id}').textContent"


async def test_gateway_update_button_flow(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=0\nupdate=1\n")
    runner, listener = await start_panel(cfg, "0.6.0", "0.7.0")
    port = listener.ports[0]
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
            base = f"http://127.0.0.1:{port}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            # komunikat u góry ma przycisk prowadzący do zakładki
            await wait_js(page, "!!document.querySelector('#update-notice button')")
            await page.goto(base + "/#aktualizacje")
            await wait_js(page, "!document.getElementById('gw-update').disabled")
            assert await page.locator("#gw-update").inner_text() == "Aktualizuj do 0.7.0…"
            assert "Zainstalowana: 0.6.0" in await page.locator("#gw-info").inner_text()
            assert await page.locator("#gw-auto").is_disabled()
            assert "nie ma jeszcze obsługi" in await page.locator("#gw-auto-reason").inner_text()
            # okno potwierdzenia: skok wersji, kopia, przerwa ok. minuty, wycofanie
            await page.click("#gw-update")
            dialog = page.locator("#confirm-dialog")
            await dialog.wait_for()
            body = await dialog.inner_text()
            assert "z wersji 0.6.0 do 0.7.0" in body and "kopię zapasową" in body and "około minutę" in body
            assert "wróci do wersji 0.6.0" in body and "Opis wydania" in body
            await page.click("#confirm-cancel")
            assert not (cfg / gu.REQUEST_NAME).exists()
            await page.click("#gw-update")
            await dialog.wait_for()
            await page.click("#confirm-ok")
            await wait_js(page, text_of("gw-status") + ".includes('Zlecenie przekazane hostowi')")
            request = dict(line.split("=", 1) for line in (cfg / gu.REQUEST_NAME).read_text().splitlines())
            assert request["action"] == "update" and request["target"] == "0.7.0"
            assert await page.locator("#gw-update").is_disabled()
            # host podejmuje zlecenie: postęp z pliku stanu
            (cfg / gu.REQUEST_NAME).unlink()
            now = int(time.time())
            running = {"state": "running", "from": "0.6.0", "to": "0.7.0", "requested": now, "started": now,
                       "finished": None, "phase": "3/6 Kopia zapasowa do /opt/matter2supla/backups-update",
                       "message": "", "backup": None}
            (cfg / gu.STATUS_NAME).write_text(json.dumps({"version": 1, "last": running, "refused": None, "history": []}))
            await wait_js(page, text_of("gw-status") + ".includes('w toku: 3/6 Kopia zapasowa')")
            # łącznik znika (restart usług w trakcie aktualizacji) - panel mówi, że to część aktualizacji
            await stop_panel(runner, listener)
            await wait_js(page, text_of("gw-status") + ".includes('łącznik uruchamia się ponownie')")
            # host kończy aktualizację, łącznik wraca w nowej wersji z tą samą sesją
            ok = {**running, "state": "ok", "finished": now + 60, "phase": "", "message": "Zaktualizowano do 0.7.0",
                  "backup": "m2s-backup-20261218-101010.tar.gz"}
            (cfg / gu.STATUS_NAME).write_text(json.dumps({"version": 1, "last": ok, "refused": None, "history": [ok]}))
            (cfg / gu.LOG_NAME).write_text("== 6/6 Sprawdzenie\nAktualizacja zakończona.\n")
            runner, listener = await start_panel(cfg, "0.7.0", "0.7.0", port)
            await wait_js(page, text_of("gw-status") + ".includes('Zaktualizowano 0.6.0 → 0.7.0')")
            status = await page.locator("#gw-status").inner_text()
            assert "m2s-backup-20261218-101010.tar.gz" in status
            assert await page.locator("#gw-status button", has_text="Odśwież stronę").count() == 1
            # nic do aktualizacji: jedna linia stanu bez przycisku, historia zwinięta
            assert (await page.locator("#gw-info").inner_text()).startswith("Bramka jest aktualna (0.7.0) · zaktualizowano ")
            assert await page.locator("#gw-update").is_hidden()
            assert await page.locator("#gw-hint").inner_text() == ""
            assert await page.locator("#gw-history").is_hidden()
            await page.click("#gw-history-box summary")
            history = await page.locator("#gw-history").inner_text()
            assert "zaktualizowano" in history and "m2s-backup-20261218-101010.tar.gz" in history
            await page.wait_for_timeout(2500)
            assert await page.locator("#gw-history").is_visible()   # odświeżanie nie zwija historii
            await page.click("#gw-log-box summary")
            await wait_js(page, text_of("gw-log") + ".includes('Aktualizacja zakończona')")
            # po wczytaniu nowej strony dawny sukces nie jest już banerem
            await page.reload()
            await wait_js(page, text_of("gw-info") + ".includes('Bramka jest aktualna')")
            assert await page.locator("#gw-status").inner_text() == ""
            # nieudana aktualizacja nadal ma komunikat, także gdy nie ma nowszego wydania
            bad = {**ok, "state": "error", "message": "brak miejsca na dysku"}
            (cfg / gu.STATUS_NAME).write_text(json.dumps({"version": 1, "last": bad, "refused": None, "history": [bad]}))
            await wait_js(page, text_of("gw-status") + ".includes('brak miejsca na dysku')")
            await browser.close()
    finally:
        await stop_panel(runner, listener)
    assert not errors, errors


async def test_gateway_update_disabled_host_shows_command(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=0\nupdate=0\nauto_update=1\n")
    runner, listener = await start_panel(cfg, "0.6.0", "0.7.0")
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
            await page.goto(base + "/#aktualizacje")
            await wait_js(page, text_of("gw-hint") + ".includes('M2S_PANEL_UPDATE=1')")
            assert await page.locator("#gw-update").is_disabled()
            assert "wyłączona" in await page.locator("#gw-hint").inner_text()
            assert "sudo ./host/update.sh" in await page.locator("#update-notice").inner_text()
            toggle = page.get_by_role("checkbox", name="Automatycznie aktualizuj bramkę")
            assert await toggle.is_checked()
            assert "04:15" in await page.locator("#gw-auto-schedule").inner_text()
            await toggle.click()
            await wait_js(page, "!document.getElementById('gw-auto').checked")
            assert (cfg / gu.AUTO_UPDATE_DISABLED_NAME).read_bytes() == b"1\n"
            await toggle.click()
            await wait_js(page, "document.getElementById('gw-auto').checked")
            assert not (cfg / gu.AUTO_UPDATE_DISABLED_NAME).exists()
            assert "Zapisano" in await page.locator("#gw-auto-status").inner_text()
            await browser.close()
    finally:
        await stop_panel(runner, listener)
    assert not errors, errors

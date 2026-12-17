# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Strona /dev w prawdziwym Chromium (bez okna), pod CSP panelu: przegląd, przygotowanie danych, wysyłka
z oknem zgody, zrzut urządzenia, podgląd na żywo (pasek „udostępniasz”, link, zakończenie) i odmowa usługi.

Usługa zgłoszeń strony wgrywania jest podstawiona (`page.route`) - test nie łączy się z Internetem. Bez
Playwright i Chromium test jest pomijany (ścieżka do Chromium w `M2S_CHROMIUM`)."""

from __future__ import annotations

import json
import logging

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge import dev_report, logs
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD, make_node, wait_js
from test_channels_browser import browser_or_skip
from test_manager import FakeClient, FakeMqtt

CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type, X-Live-Key",
        "Access-Control-Allow-Methods": "POST, OPTIONS"}


@pytest.fixture(autouse=True)
def memory_log(monkeypatch):
    handler = logs.MemoryLog()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    monkeypatch.setattr(logs, "memory_log", handler)
    logging.getLogger().addHandler(handler)
    yield handler
    logging.getLogger().removeHandler(handler)


async def panel(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "svr91.supla.org", "a@example.com")
    manager.mqtt = FakeMqtt()
    client = FakeClient(result={"node_id": 9})
    manager.matter_client = client
    await manager.core.matter_connected(client, [make_node(on=False)])
    await manager.auto_add()
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    return manager, runner, listener


async def login(page, base):
    await page.goto(base + "/login")
    await page.fill("#password", PANEL_PASSWORD)
    await page.click("button")
    await page.wait_for_url(base + "/")


async def test_dev_page_report_dump_and_live(tmp_path):
    manager, runner, listener = await panel(tmp_path)
    errors: list[str] = []
    uploads: list[str] = []
    live_sent: list[tuple[str, str]] = []
    live_end: list[str] = []
    logging.getLogger("m2s_bridge.test").warning("wiersz testowy z serwera svr91.supla.org")

    async def diag(route):
        if route.request.method == "OPTIONS":
            return await route.fulfill(status=204, headers=CORS)
        uploads.append(route.request.post_data)
        await route.fulfill(status=201, headers=CORS, content_type="application/json", body=json.dumps({"id": "20261217-221000-abc123"}))

    async def live(route):
        if route.request.method == "OPTIONS":
            return await route.fulfill(status=204, headers=CORS)
        key = route.request.headers.get("x-live-key", "")
        if route.request.url.endswith("/end"):
            live_end.append(key)
        else:
            live_sent.append((key, route.request.post_data or ""))
        await route.fulfill(status=200, headers=CORS, content_type="application/json", body=json.dumps({"id": "f" * 32}))

    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page(viewport={"width": 1100, "height": 900})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            await page.route(dev_report.DIAG_UPLOAD, diag)
            await page.route(dev_report.DIAG_SITE + "/api/live/**", live)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await login(page, base)
            await page.goto(base + "/#system")
            await page.click("a[href='/dev']")
            await page.wait_for_url(base + "/dev")
            await wait_js(page, "document.querySelectorAll('#overview table').length >= 5")
            assert "GRILLPLATS" in await page.locator("#report-node").inner_text()

            # dane diagnostyczne: podgląd, okno zgody z tym samym tekstem, numer zgłoszenia
            await page.click("#report-prepare")
            await wait_js(page, "!document.getElementById('report-preview').hidden")
            preview = await page.input_value("#report-preview")
            assert preview.startswith(dev_report.MARKER) and "svr91.supla.org" not in preview
            await page.fill("#report-desc", "Gniazdko nie wraca po restarcie.")
            await page.click("#report-send")
            await wait_js(page, "document.getElementById('send-dialog').open")
            shown = await page.locator("#send-text").inner_text()
            assert "Gniazdko nie wraca" in shown and dev_report.MARKER in shown
            await page.click("#send-ok")
            await wait_js(page, "document.getElementById('report-msg').textContent.includes('20261217-221000-abc123')")
            assert len(uploads) == 1 and uploads[0] == shown
            assert uploads[0].index(dev_report.MARKER) < 200   # znacznik w pierwszych 4 KB (usługa to sprawdza)

            # anulowanie w oknie zgody niczego nie wysyła
            await page.click("#report-send")
            await wait_js(page, "document.getElementById('send-dialog').open")
            await page.click("#send-dialog button[value=cancel]")
            assert len(uploads) == 1

            # zrzut urządzenia
            await page.select_option("#dump-node", "1")
            await page.click("#dump-read")
            await wait_js(page, "!document.getElementById('dump-preview').hidden")
            assert '"1/6/0"' in await page.locator("#dump-preview").inner_text()

            # podgląd na żywo: zgoda, pasek, link, zakończenie
            await page.click("#live-start")
            await wait_js(page, "document.getElementById('send-dialog').open")
            await page.click("#send-ok")
            await wait_js(page, "!document.getElementById('live-banner').hidden")
            await wait_js(page, "!document.getElementById('live-link-row').hidden")
            assert await page.input_value("#live-link") == dev_report.LIVE_VIEW + "f" * 32
            assert await page.is_disabled("#anon")    # ustawienie zablokowane w trakcie udostępniania
            assert (await page.title()).startswith("●")
            key = live_sent[0][0]
            assert len(key) == 64 and all(k == key for k, _ in live_sent)
            sent = "".join(text for _, text in live_sent)
            assert "wiersz testowy z serwera" in sent and "svr91.supla.org" not in sent
            await page.click("#live-banner-stop")
            await wait_js(page, "document.getElementById('live-banner').hidden")
            for _ in range(40):
                if live_end:
                    break
                await page.wait_for_timeout(50)
            assert live_end == [key]

            # tematy MQTT
            await page.click("#mqtt-read")
            await wait_js(page, "!document.getElementById('mqtt-table').hidden")
            assert "/onoff/state" in await page.locator("#mqtt-table").inner_text()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()
    assert not errors, errors


async def test_live_sharing_reports_refused_service(tmp_path):
    """Usługa bez nagłówków CORS dla panelu (albo bez Internetu): czytelny komunikat, udostępnianie wyłączone."""
    manager, runner, listener = await panel(tmp_path)
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            await page.route(dev_report.DIAG_SITE + "/**", lambda route: route.abort("failed"))
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await login(page, base)
            await page.goto(base + "/dev")
            await wait_js(page, "document.querySelectorAll('#overview table').length >= 5")
            await page.click("#live-start")
            await wait_js(page, "document.getElementById('send-dialog').open")
            await page.click("#send-ok")
            await wait_js(page, "document.getElementById('live-msg').textContent.includes('nie przyjęła połączenia')")
            assert await page.is_hidden("#live-banner") and not await page.is_disabled("#anon")
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

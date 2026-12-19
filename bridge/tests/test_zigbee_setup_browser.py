# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Kreator przejęcia Zigbee w Chromium z atrapą API."""

import io
import json
import zipfile

import pytest

playwright_api = pytest.importorskip("playwright.async_api")

from conftest import PANEL_PASSWORD, wait_js
from test_channels_browser import browser_or_skip, panel


@pytest.mark.parametrize("use_zip", [True, False])
async def test_zigbee_takeover_formats(tmp_path, use_zip):
    _, _, runner, listener = await panel(tmp_path, PANEL_PASSWORD)
    backup = {"metadata": {"format": "zigpy/open-coordinator-backup"}}
    names = "devices: {}\n"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as copied_files:
        copied_files.writestr("coordinator_backup.json", json.dumps(backup))
        copied_files.writestr("configuration.yaml", names)
    requests = []
    dialogs = []

    async def status(route):
        response = await route.fetch()
        data = await response.json()
        data["zigbee"] = dict(enabled=True, state="setup", radio="znp", path="test", devices=0)
        await route.fulfill(json=data)

    async def setup(route):
        requests.append(route.request)
        await route.fulfill(json={"ok": True, "summary": {"channel": 20, "pan_id": "5678", "devices": 1, "names": 1}})

    async def on_dialog(dialog):
        dialogs.append((dialog.type, dialog.message))
        if sum(kind == "confirm" for kind, _ in dialogs) == 2:
            await dialog.accept()
        else:
            await dialog.dismiss()

    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            page.on("dialog", on_dialog)
            await page.route("**/api/state", status)
            await page.route("**/api/zigbee/setup", setup)
            await page.route("**/api/zigbee/setup/zip", setup)
            base = f"http://127.0.0.1:{listener.ports[0]}"
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.click("button")
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#zigbee")
            await page.locator("#zb-backup-zip").wait_for()
            assert await page.input_value("#zb-takeover-format") == "zip"
            assert await page.locator("#zb-backup").is_hidden()

            if use_zip:
                await page.set_input_files("#zb-backup-zip", {
                    "name": "backup.zip", "mimeType": "application/zip", "buffer": bytes(8 * 1024 * 1024 + 1),
                })
                await page.click("#zb-takeover")
                await wait_js(page, "!busy")
                assert dialogs == [("alert", "archiwum ZIP może mieć najwyżej 8 MiB")]
                assert requests == []
                await page.set_input_files("#zb-backup-zip", {
                    "name": "backup.zip", "mimeType": "application/zip", "buffer": archive.getvalue(),
                })
            else:
                await page.select_option("#zb-takeover-format", "files")
                assert await page.locator("#zb-backup-zip").is_hidden()
                await page.set_input_files("#zb-backup", {
                    "name": "coordinator_backup.json", "mimeType": "application/json", "buffer": json.dumps(backup).encode(),
                })
                await page.set_input_files("#zb-names", {
                    "name": "configuration.yaml", "mimeType": "text/yaml", "buffer": names.encode(),
                })

            await page.click("#zb-takeover")
            await wait_js(page, "!busy")
            assert dialogs[-1][0] == "confirm" and "Zigbee2MQTT musi być zatrzymany" in dialogs[-1][1]
            assert requests == []
            await page.click("#zb-takeover")
            await wait_js(page, "document.getElementById('zb-setup-status').textContent.includes('kanał 20')")
            assert len(requests) == 1
            request = requests[0]
            assert request.method == "POST"
            if use_zip:
                assert request.url.endswith("/api/zigbee/setup/zip")
                assert request.headers["content-type"] == "application/zip"
                assert request.post_data_buffer == archive.getvalue()
            else:
                assert request.url.endswith("/api/zigbee/setup")
                assert request.headers["content-type"] == "application/json"
                assert request.post_data_json == dict(mode="takeover", backup=backup, names=names)
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

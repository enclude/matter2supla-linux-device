# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Lista kopii w Chromium z atrapami plików kopii i bez zleceń dla hosta."""

import pytest
from aiohttp import web

playwright_api = pytest.importorskip("playwright.async_api")

from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.panel_listener import PanelListener
from m2s_bridge.web import create_app

from conftest import PANEL_PASSWORD
from test_channels_browser import browser_or_skip


async def test_backups_show_three_latest_and_keep_older_open(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    names = [f"m2s-backup-202612{day:02d}-033000.tar.gz" for day in range(14, 20)]
    for name in names[:-1]:
        (backups / name).write_bytes(b"test")

    manager = Manager(parse_config({}))
    runner = web.AppRunner(create_app(manager, PANEL_PASSWORD, backups))
    await runner.setup()
    listener = PanelListener(runner.server, None, lambda h: True)
    await listener.start("127.0.0.1", 0)
    base = f"http://127.0.0.1:{listener.ports[0]}"
    try:
        async with playwright_api.async_playwright() as p:
            browser = await browser_or_skip(p)
            page = await browser.new_page()
            await page.goto(base + "/login")
            await page.fill("#password", PANEL_PASSWORD)
            await page.get_by_role("button", name="Zaloguj").click()
            await page.wait_for_url(base + "/")
            await page.goto(base + "/#system")
            newest = page.locator("#backups-recent .row")
            older = page.locator("#backups-older")
            await older.wait_for()
            assert await newest.count() == 3
            assert names[-2] in await newest.first.inner_text()
            older_rows = page.locator("#backups-older-list .row")
            assert await older_rows.count() == 2
            assert await older_rows.first.is_hidden()

            await older.locator("summary").click()
            assert await older_rows.first.is_visible()
            (backups / names[-1]).write_bytes(b"test")
            await page.evaluate("refresh()")
            assert await older.evaluate("(details) => details.open")
            assert await newest.count() == 3
            assert names[-1] in await newest.first.inner_text()
            assert await older_rows.count() == 3
            assert await older_rows.first.is_visible()
            await browser.close()
    finally:
        await listener.close()
        await runner.cleanup()

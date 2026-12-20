#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zapisz zrzuty kreatora WWW w Chromium, z atrapą API bez dostępu do hosta.

    /tmp/m2s-shot-venv/bin/python docs/img/make_web_installer_screenshots.py
"""

import argparse
from pathlib import Path
import secrets
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

IMAGES = Path(__file__).resolve().parent
HOST = IMAGES.parents[1] / "host"
ORIGIN = "https://instalator.example.invalid:8098"
TOKEN = secrets.token_urlsafe(32)
CODE = f"{secrets.randbelow(10**12):012d}"
SUPLA_MAIL = "konto@example.invalid"
SHOTS = ("logowanie", "import", "radia", "radia-telefon", "porty", "panel", "panel-telefon",
         "podsumowanie", "firmware", "gotowe")
FILES = {
    "/": ("web-installer.html", "text/html"),
    "/web-installer.css": ("web-installer.css", "text/css"),
    "/web-installer.js": ("web-installer.js", "application/javascript"),
}


class Installer:
    """Przykładowe odpowiedzi zgodne z API kreatora."""

    def __init__(self) -> None:
        self.probed = False
        self.status = "ready"
        self.installed = None
        self.confirmed = None
        self.requests = []

    def state(self) -> dict:
        return {
            "status": self.status,
            "message": "Bramka i panel są gotowe." if self.status == "done" else "",
            "percent": 100 if self.status == "done" else 60 if self.status == "flash" else 0,
            "interfaces": [{"name": "eth0", "address": "<adres-bramki>", "ipv6": True}],
            "defaultIface": "eth0",
            "bluetooth": False,
            "ports": [{
                "id": "ttyACM0", "path": "/dev/ttyACM0", "product": "USB Serial",
                "usb": "1a86:55d3", "kind": "esp", "busy": False, "probed": self.probed,
                "firmware": "", "chip": "", "claimed": False, "network": False, "wifi": False,
            }, {
                "id": "ttyUSB0", "path": "/dev/ttyUSB0", "product": "Dongle Zigbee",
                "usb": "10c4:ea60", "kind": "zigbee-znp", "busy": False, "probed": False,
                "firmware": "", "chip": "", "claimed": False, "network": False, "wifi": False,
            }],
            "flash": {
                "id": "plytka-testowa", "port": "/dev/ttyACM0", "chip": "ESP32-C6",
                "size": "4 MB", "blank": True, "image": "thread-br", "version": "wydanie projektu",
            } if self.status == "flash" else None,
            "url": self.destination() if self.status == "done" else "",
            "panelReady": self.status == "done",
            "canRetry": self.status == "error",
        }

    def destination(self) -> str:
        local = self.installed["panel"] == "local"
        url = "http://127.0.0.1:8099/" if local else "https://bramka.example.invalid:8099/"
        migration = [("esp" if self.installed["importEsp"] else ""), self.installed["importZigbee"]]
        suffix = "-".join(item for item in migration if item and item != "none")
        return url + ("#start-" + suffix if suffix else "")

    def route(self, route) -> None:
        request = route.request
        if not request.url.startswith(ORIGIN + "/"):
            route.abort()
            return
        path = urlparse(request.url).path
        if path in FILES:
            filename, content_type = FILES[path]
            route.fulfill(
                path=HOST / filename, content_type=content_type + "; charset=utf-8",
                headers={"Content-Security-Policy": "default-src 'self'; object-src 'none'; form-action 'none'; frame-ancestors 'none'"},
            )
            return
        if path == "/api/login" and request.post_data_json == {"code": CODE}:
            route.fulfill(json={"token": TOKEN})
            return
        if request.headers.get("authorization") != "Bearer " + TOKEN:
            route.fulfill(status=401, json={"error": "Sprawdź kod instalacji."})
            return
        self.requests.append(path)
        if path == "/api/state":
            route.fulfill(json=self.state())
            if self.status == "scanning":
                self.status = "ready"
            elif self.status == "installing":
                self.status = "flash" if self.installed["flashPorts"] else "done"
        elif path == "/api/scan":
            self.probed = request.post_data_json["probe"]
            self.status = "scanning"
            route.fulfill(json={"ok": True})
        elif path == "/api/install":
            self.installed = request.post_data_json
            self.status = "installing"
            route.fulfill(json={"ok": True})
        elif path == "/api/confirm":
            self.confirmed = request.post_data_json
            self.status = "done" if self.confirmed["word"] == "WGRYWAJ" else "error"
            route.fulfill(json={"ok": True})
        elif path == "/api/close":
            route.fulfill(json={"ok": True})
        else:
            route.fulfill(status=404, json={"error": "Brak takiego adresu."})


def screenshot(page, name: str, only: list[str] | None) -> None:
    if only and name not in only:
        return
    viewport = page.viewport_size
    selector = ".welcome" if name == "logowanie" else ".workspace"
    box = page.locator(selector).bounding_box()
    height = round(box["y"] + box["height"] + 48)
    page.set_viewport_size({"width": viewport["width"], "height": height})
    page.screenshot(path=IMAGES / f"instalator-www-{name}.png", full_page=True, animations="disabled")
    page.set_viewport_size(viewport)
    print(f"docs/img/instalator-www-{name}.png")


def capture(browser, only: list[str] | None = None) -> None:
    installer = Installer()
    page = browser.new_page(viewport={"width": 1440, "height": 940}, device_scale_factor=1)
    page.route("**/*", installer.route)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)

    def shot(name: str) -> None:
        screenshot(page, name, only)

    def next_step() -> None:
        page.get_by_role("button", name="Dalej", exact=True).click()

    page.goto(ORIGIN + "/")
    expect(page.get_by_role("heading", name="Otwórz kreator")).to_be_visible()
    shot("logowanie")
    page.get_by_label("Kod instalacji").fill(" ".join(CODE[i:i + 4] for i in range(0, 12, 4)))
    page.get_by_role("button", name="Rozpocznij konfigurację").click()
    expect(page.get_by_role("heading", name="Jak chcesz zacząć?")).to_be_visible()
    page.get_by_role("checkbox", name="Mam kopię bramki Matter2Supla ESP", exact=False).check()
    page.get_by_label("Istniejąca sieć Zigbee").select_option("z2m")
    shot("import")
    next_step()
    expect(page.get_by_role("alert", name="")).to_contain_text("osobna zgoda")
    page.get_by_role("checkbox", name="Zezwalam na import z panelu", exact=False).check()
    next_step()
    page.locator("#thread-box").check()
    page.locator("#zigbee-usb").check()
    expect(page.get_by_role("figure", name="Po zakończeniu instalacji")).to_be_visible()
    shot("radia")
    page.set_viewport_size({"width": 412, "height": 915})
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    shot("radia-telefon")
    page.set_viewport_size({"width": 1440, "height": 940})
    next_step()
    page.get_by_role("button", name="Sprawdź firmware").click()
    expect(page.get_by_role("button", name="Sprawdź firmware")).to_be_enabled()
    expect(page.get_by_text("Firmware nieustalony")).to_be_visible()
    page.get_by_label("Port USB · Thread").select_option("ttyACM0")
    page.get_by_label("Port USB · Zigbee").select_option("ttyUSB0")
    page.get_by_role("checkbox", name="Zaplanuj wgranie thread-br", exact=False).check()
    shot("porty")
    page.get_by_label("Nazwa sieci Wi-Fi (SSID)").fill("<nazwa-sieci>")
    page.get_by_label("Hasło sieci Wi-Fi").fill(secrets.token_urlsafe(18))
    next_step()
    expect(page.get_by_text("Przy pełnej migracji konto SUPLA", exact=False)).to_be_visible()
    page.get_by_label("Hasło panelu").fill(secrets.token_urlsafe(18))
    next_step()
    expect(page.get_by_role("heading", name="Sprawdź przed instalacją")).to_be_visible()
    shot("podsumowanie")
    page.get_by_role("button", name="Zainstaluj bramkę").click()
    expect(page.get_by_role("heading", name="Potwierdź wgranie firmware")).to_be_visible()
    expect(page.get_by_role("button", name="Wgraj firmware")).to_be_disabled()
    shot("firmware")
    page.get_by_label("Aby potwierdzić, wpisz WGRYWAJ").fill("WGRYWAJ")
    page.get_by_role("button", name="Wgraj firmware").click()
    expect(page.get_by_role("heading", name="Bramka jest gotowa")).to_be_visible()
    expect(page.get_by_role("link", name="Otwórz panel")).to_have_attribute("href", installer.state()["url"])
    shot("gotowe")
    assert installer.installed["flashPorts"] == ["ttyACM0"]
    assert installer.installed["zigbeePort"] == "ttyUSB0"
    assert installer.installed["confirmed"]
    assert installer.installed["importEsp"] and installer.installed["maintenance"]
    assert installer.installed["boxThread"] == "none"
    assert not installer.installed["suplaServer"] and not installer.installed["suplaMail"]
    assert installer.confirmed == {"id": "plytka-testowa", "word": "WGRYWAJ"}
    assert page.evaluate("Object.keys(sessionStorage)") == ["m2s-web-installer"]
    assert page.evaluate("Object.keys(localStorage)") == []
    assert not errors, errors
    page.reload()
    expect(page.get_by_role("link", name="Otwórz panel")).to_have_attribute("href", installer.state()["url"])
    expect(page.get_by_text("W panelu zaloguj się", exact=False)).to_be_visible()
    page.close()


def check_cancelled_flash(browser) -> None:
    installer = Installer()
    installer.status = "flash"
    page = browser.new_page(viewport={"width": 360, "height": 800})
    page.route("**/*", installer.route)
    page.goto(ORIGIN + "/")
    page.get_by_label("Kod instalacji").fill(CODE)
    page.get_by_label("Kod instalacji").press("Enter")
    page.get_by_role("button", name="Anuluj wgrywanie").click()
    page.get_by_role("button", name="Popraw ustawienia").click()
    expect(page.get_by_role("button", name="Dalej", exact=True)).to_be_enabled()
    expect(page.get_by_role("heading", name="Jak chcesz zacząć?")).to_be_visible()
    assert installer.confirmed["word"] == "" and installer.installed is None
    assert not installer.probed
    assert installer.requests.count("/api/confirm") == installer.requests.count("/api/scan") == 1
    page.close()


def check_local_panel(browser, only: list[str] | None = None) -> None:
    installer = Installer()
    page = browser.new_page(viewport={"width": 412, "height": 915}, device_scale_factor=1)
    page.route("**/*", installer.route)
    page.goto(ORIGIN + "/")
    page.get_by_label("Kod instalacji").fill(CODE)
    page.get_by_label("Kod instalacji").press("Enter")
    for _ in range(3):
        page.get_by_role("button", name="Dalej", exact=True).click()
    page.get_by_label("E-mail konta SUPLA").fill(SUPLA_MAIL)
    expect(page.get_by_label("Serwer SUPLA (opcjonalny)", exact=True)).to_have_value("")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    screenshot(page, "panel-telefon", only)
    page.set_viewport_size({"width": 1440, "height": 940})
    screenshot(page, "panel", only)
    page.set_viewport_size({"width": 412, "height": 915})
    page.get_by_label("Dostęp do panelu", exact=True).select_option("local")
    expect(page.get_by_label("Parowanie Matter przez Bluetooth")).to_have_value("none")
    page.get_by_role("button", name="Wylosuj hasło").click()
    expect(page.get_by_text("Zachowaj wylosowane hasło", exact=False)).to_be_visible()
    page.get_by_role("button", name="Ukryj hasło").click()
    expect(page.get_by_label("Hasło panelu", exact=True)).to_have_attribute("type", "password")
    page.get_by_role("button", name="Dalej", exact=True).click()
    expect(page.get_by_text("SUPLA Cloud (automatycznie)", exact=True)).to_be_visible()
    page.get_by_role("button", name="Zainstaluj bramkę").click()
    expect(page.get_by_role("link", name="Otwórz panel")).to_have_attribute("href", "http://127.0.0.1:8099/")
    expect(page.get_by_text("ssh -L 8099:", exact=False)).to_be_visible()
    assert installer.installed["suplaMail"] == SUPLA_MAIL and installer.installed["suplaServer"] == ""
    page.get_by_role("button", name="Zamknij instalator").click()
    expect(page.get_by_role("heading", name="Kreator zamknięty")).to_be_visible()
    expect(page.get_by_role("link", name="Otwórz panel")).to_be_visible()
    assert page.evaluate("Object.keys(sessionStorage)") == []
    page.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="ścieżka do programu Chromium, jeśli nie używasz wersji z Playwright")
    parser.add_argument("--only", nargs="+", choices=SHOTS, help="nazwy zrzutów bez prefiksu i końcówki .png")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium)
        capture(browser, args.only)
        check_cancelled_flash(browser)
        check_local_panel(browser, args.only)
        browser.close()


if __name__ == "__main__":
    main()

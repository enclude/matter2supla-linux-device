#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zapisz ekrany prawdziwego kreatora z atrapami radia Thread i Zigbee.

Uruchom w środowisku generatora zrzutów panelu
    /tmp/m2s-shot-venv/bin/python docs/img/make_wizard_screenshots.py
Skrypt korzysta z atrap testów kreatora i z Playwright z Chromium.
"""

from contextlib import closing
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import secrets
import signal
import sys
import time

from playwright.sync_api import sync_playwright

IMAGES = Path(__file__).resolve().parent
REPO = IMAGES.parents[1]
sys.path.insert(0, str(REPO / "bridge" / "tests"))

from test_wizard import BOX_ID, Env, FakeBox, Terminal, fake, wizard  # noqa: E402

CHOICE = "Wybór (numer, Enter = domyślny): "
WIFI_PASSWORD = secrets.token_urlsafe(18)
SUPLA_MAIL = "konto@example.invalid"


class ScreenshotEnv(Env):
    def env(self, **extra: str) -> dict[str, str]:
        values = super().env(**extra)
        keys = (
            "PATH", "LC_ALL", "FAKE_LOG", "FAKE_ARGV", "M2S_SYSFS", "M2S_DEV",
            "M2S_PROC", "M2S_SYSTEMD_DIR", "M2S_BOX_TIMEOUT_SCALE",
        )
        return {
            **{key: values[key] for key in keys},
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.base),
            "TERM": "dumb",
        }


class ScreenshotTerminal(Terminal):
    position = 0

    def expect(self, text: str, timeout: float = 25) -> None:
        deadline = time.monotonic() + timeout
        while (match := self.output.find(text, self.position)) < 0:
            if time.monotonic() > deadline or self.proc.poll() is not None:
                raise RuntimeError(f"Kreator nie zadał oczekiwanego pytania {text!r}")
            self._pump(0.1)
        self.position = match + len(text)


def capture(base: Path) -> dict[str, str]:
    env = ScreenshotEnv(base)
    blocked = '#!/bin/sh\necho "Generator przerwał niedozwoloną operację." >&2\nexit 88\n'
    fake(env.root / "host/install.sh", blocked)
    fake(env.root / "host/lib-usb-flash.sh", "m2s_usb_flash() { return 88; }\n")
    for command in ("curl", "wget", "esptool", "ssh"):
        fake(env.bin / command, blocked)
    screens = {}

    def screenshot(name: str, marker: str) -> None:
        # Zamiast ścieżek atrapy pokaż typowe ścieżki instalacji i symbol adresu.
        display = term.output.rsplit(marker, 1)
        if len(display) != 2 or not display[1]:
            raise RuntimeError(f"Brak początku zrzutu: {marker}")
        screens[name] = (
            (marker + display[1])
            .replace("\r\n", "\n")
            .replace(str(env.dev), "/dev")
            .replace(str(env.root), "/opt/matter2supla")
            .replace("192.0.2.10", "<adres-bramki>")
            .replace(BOX_ID, "<id-radia>")
            .replace(SUPLA_MAIL, "<e-mail-konta>")
        )

    # Pierwsza płytka milczy do czasu wgrania, druga jest gotowa do przejęcia.
    with (
        closing(FakeBox(flash_marker=base / "niewgrane")) as thread,
        closing(FakeBox(kind="zigbee-ncp")) as zigbee,
    ):
        env.add_port("ttyACM0", thread.path, "1a86:55d3", "USB Single Serial")
        env.add_port("ttyUSB0", zigbee.path, "1a86:7523", "USB Serial")
        term = ScreenshotTerminal(env, wizard(env), f"--log={env.log}")
        finished = False
        try:
            term.dialog([
                ("Interfejs, którym ten komputer jest w sieci lokalnej [eth0]: ", ""),
                (CHOICE, ""),
                (CHOICE, ""),
            ])
            term.expect("Czy przenosisz kopię z Matter2Supla ESP (.m2s)? (t/N): ")
            term.answer("")
            term.expect("Czy przenosisz sieć Zigbee?")
            term.expect(CHOICE)
            screenshot("import", "== Import po instalacji")
            term.answer("")
            term.expect("na razie bez radia Thread (tylko urządzenia Matter over Wi-Fi; radio można dodać później)")
            term.expect(CHOICE)
            screenshot("radio", "== 3. Radio Thread")
            term.answer("")
            term.expect("Które pudełko Thread ustawić?")
            term.expect(CHOICE)
            term.answer("1")
            term.expect(f"Zaplanować wgranie thread-br na {env.dev}/ttyACM0? (t/N): ")
            screenshot("firmware", "Które pudełko Thread ustawić?")
            term.answer("t")
            term.expect("pudełko Zigbee z koordynatorem w sieci Wi-Fi (ESP32-C5/C6) - bez urządzeń USB przy serwerze")
            term.expect(CHOICE)
            screenshot("zigbee", "== 4. Zigbee")
            term.answer("")
            term.dialog([
                ("Nazwa sieci Wi-Fi (SSID): ", "<nazwa-sieci>"),
                ("Hasło sieci Wi-Fi (Enter = sieć otwarta): ", WIFI_PASSWORD, True),
                ("Powtórz hasło: ", WIFI_PASSWORD, True),
                (f"Przejąć pudełko na {env.dev}/ttyACM0 w panelu po instalacji? (T/n): ", ""),
                (f"Przejąć pudełko na {env.dev}/ttyUSB0 w panelu po instalacji? (T/n): ", ""),
            ])
            term.expect("nic nie zmieniaj - zrobię to w panelu")
            term.expect(CHOICE)
            screenshot("wifi", "== 5. Wi-Fi dla pudełek radiowych")
            term.answer("")
            term.expect("bez Bluetootha (urządzenia udostępnione z innej aplikacji, Matter over Wi-Fi)")
            term.expect(CHOICE)
            term.answer("")
            term.expect("E-mail konta SUPLA: ")
            term.answer(SUPLA_MAIL)
            term.expect("Serwer SUPLA (opcjonalny, wpisz dla prywatnej instancji): ")
            screenshot("konto-supla", "== 7. Konto SUPLA")
            term.answer("")
            term.dialog([
                ("Włączyć import .m2s, odtwarzanie kopii i stan początkowy z panelu? (t/N): ", ""),
                ("Zmienić te ustawienia? (t/N): ", ""),
            ])
            term.expect("Zainstalować z tymi ustawieniami? (T/n): ")
            screenshot("podsumowanie", "== Podsumowanie")
            term.answer("n")
            code = term.finish(timeout=10)
            finished = True
            if code != 4 or "Przerwano - nic nie zostało zmienione." not in term.output:
                raise RuntimeError("Kreator nie potwierdził przerwania przed instalacją")
        finally:
            if term.proc.poll() is None:
                os.killpg(term.proc.pid, signal.SIGKILL)
                term.proc.wait()
            if not finished:
                os.close(term.master)

        if any(box.wifi_set or box.claim_windows for box in (thread, zigbee)) or (env.root / ".env").exists():
            raise RuntimeError("Kreator wykonał operację zamiast zatrzymać się przed instalacją")
        if WIFI_PASSWORD in term.output or any(str(base) in screen for screen in screens.values()):
            raise RuntimeError("Zrzut zawiera hasło lub ścieżkę roboczą")
    return screens


def html_for_screen(terminal: str) -> str:
    lines = terminal.splitlines()
    highlighted = []
    for line in lines:
        content = escape(line)
        if line.startswith("== "):
            content = f'<strong>{content}</strong>'
        elif line.lstrip().startswith("Wgranie firmware"):
            content = f'<span class="warning">{content}</span>'
        if line.startswith("  ") and len(line) > 90:
            content = f'<span class="wrapped">{content}</span>'
        highlighted.append(content)
    body = "\n".join(highlighted)
    fonts = (IMAGES.parent / "wspolne" / "fonts").as_uri()
    return f"""<!doctype html>
<html lang="pl">
<meta charset="utf-8">
<style>
@font-face {{
  font-family: Plex Mono; src: url("{fonts}/ibm-plex-mono-latin-400-normal.woff2");
  unicode-range: U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+2000-206F,U+2074,U+20AC,U+2122,U+2212,U+2215;
}}
@font-face {{
  font-family: Plex Mono; src: url("{fonts}/ibm-plex-mono-latin-ext-400-normal.woff2");
  unicode-range: U+0100-024F,U+1E00-1EFF;
}}
@font-face {{
  font-family: Plex Sans; src: url("{fonts}/ibm-plex-sans-latin-600-normal.woff2"); font-weight: 600;
}}
@font-face {{
  font-family: Plex Sans; src: url("{fonts}/ibm-plex-sans-latin-ext-600-normal.woff2"); font-weight: 600;
  unicode-range: U+0100-024F,U+1E00-1EFF;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #10191c; color: #e5eeec; }}
header {{
  display: flex; justify-content: space-between; align-items: center;
  font: 600 18px Plex Sans, sans-serif; background: #18272a;
  border-bottom: 1px solid #334344; padding: 14px 26px;
}}
header small {{ color: #b7ccc6; font-size: 15px; }}
pre {{
  margin: 0; padding: 22px 26px 26px; font: 17px/1.49 Plex Mono, monospace;
  white-space: pre-wrap; overflow-wrap: anywhere;
}}
strong {{ color: #91e6ba; font-weight: inherit; }}
.warning {{ color: #ffcd9b; }}
.wrapped {{ display: inline-block; padding-left: 4ch; text-indent: -4ch; max-width: 100%; }}
.cursor {{ display: inline-block; background: #91e6ba; width: 9px; height: 16px; vertical-align: -2px; }}
</style>
<main lang="pl" translate="no">
<header>Matter2Supla · Kreator instalacji <small>Dane przykładowe</small></header>
<pre>{body}<span class="cursor" aria-hidden="true"></span></pre>
</main>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="ścieżka do programu Chromium, jeśli nie używasz wersji z Playwright")
    parser.add_argument("--only", nargs="+", help="nazwy zrzutów bez prefiksu kreator- i końcówki .png")
    args = parser.parse_args()
    if os.geteuid() == 0:
        raise SystemExit("Uruchom generator bez sudo.")
    with TemporaryDirectory(prefix="m2s-wizard-screens-") as tmp:
        base = Path(tmp)
        screens = capture(base)
        if args.only and (unknown := set(args.only) - screens.keys()):
            parser.error("nieznane zrzuty: " + ", ".join(sorted(unknown)))
        preview = base / "terminal.html"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.chromium)
            page = browser.new_page(viewport={"width": 1184, "height": 720}, device_scale_factor=1.5)
            for name, transcript in screens.items():
                if args.only and name not in args.only:
                    continue
                preview.write_text(html_for_screen(transcript), encoding="utf-8")
                page.goto(preview.as_uri())
                page.evaluate("document.fonts.ready")
                destination = IMAGES / f"kreator-{name}.png"
                page.locator("main").screenshot(path=destination)
                print(destination.relative_to(REPO))
            browser.close()


if __name__ == "__main__":
    main()

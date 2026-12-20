# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wgranie z kreatora. Jedna sesja z ROM od identyfikacji układu do weryfikacji zapisu."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import socket
import subprocess
import sys
import termios
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
radio = SimpleNamespace(**runpy.run_path(str(HERE / "lib-radio-box.py")))
fw = SimpleNamespace(**runpy.run_path(str(HERE.parent / "webflasher" / "firmware_tool.py")))
RELEASES = "https://github.com/enclude/matter2supla-linux-device/releases"


def image_name(chip, kind, native):
    if chip not in fw.CHIPS:
        raise ValueError("obsługiwane są tylko ESP32-C5, C6 i H2")
    if kind == "ot_rcp":
        return f"ot_rcp-{chip}-{'usb' if native else 'uart'}.bin"
    if kind not in ("zigbee-ncp", "thread-br") or chip == "esp32h2":
        raise ValueError("brak odpowiedniego obrazu dla tego układu i roli")
    if native:
        raise ValueError("obraz pudełka z wydania wymaga konsoli UART. Użyj mostka USB-UART "
                         "albo wariantu dla swojej płytki z konsolą USB Serial/JTAG")
    return f"m2s-{kind}-{chip}.bin"


def download(url, path, limit):
    subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--max-time", "180",
                    "--max-filesize", str(limit), "-o", str(path), url], check=True)


def get_image(directory, name):
    manifest = directory / "firmware.json"
    download(f"{RELEASES}/latest/download/firmware.json", manifest, 256 * 1024)
    index = fw.load_index(manifest)
    tag = index["version"]
    if (index.get("project") != "matter2supla-linux-device" or index.get("channel") != "stable"
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)):
        raise ValueError("spis nie pochodzi ze stabilnego wydania Matter2Supla")
    entry = next((e for e in index["files"] if e["name"] == name), None)
    if entry is None:
        raise ValueError(f"wydanie {tag} nie zawiera {name}")
    path = directory / name
    download(f"{RELEASES}/download/{tag}/{name}", path, entry["size"])
    if path.stat().st_size != entry["size"] or fw.sha256_of(path) != entry["sha256"]:
        raise ValueError("niezgodny rozmiar lub SHA-256 obrazu")
    fw.inspect(path, entry)
    return tag, path.read_bytes()


def check_port(port, identity, stream=None):
    if radio.usb_identity(port) != identity:
        raise ValueError("zmieniła się płytka lub port USB")
    key = radio.device_key(port)
    if not key or key[0] != "chr" or any(k == key for _, k in radio.configured_ports()):
        raise ValueError("port nieprawidłowy lub przypisany do instalacji")
    if stream is not None and os.fstat(stream.fileno()).st_rdev != key[1]:
        raise ValueError("port zmienił się podczas pracy")
    radio.check_free(port)


def confirm_write(port, chip, size, blank, name, tag, web_fd=None):
    if web_fd is None:
        return input("Wpisz WGRYWAJ, aby kontynuować (Enter anuluje): ") == "WGRYWAJ"
    # Prywatne gniazdo lokalne od rodzica. Dane pochodzą z bieżącej sesji ROM.
    # Utrata połączenia, anulowanie i przekroczenie czasu zawsze oznaczają odmowę.
    with socket.socket(fileno=web_fd) as channel:
        if channel.family != socket.AF_UNIX or channel.type != socket.SOCK_SEQPACKET:
            raise ValueError("nieprawidłowy kanał potwierdzenia")
        channel.settimeout(310)
        channel.sendall(json.dumps(dict(port=port, chip=chip, size=size, blank=blank,
                                        image=name, version=tag)).encode())
        return channel.recv(16) == b"WGRYWAJ"


def program(tool, esp, port, identity, native, kind, web_fd=None):
    chip = esp.CHIP_NAME.lower().replace("-", "")
    name = image_name(chip, kind, native)
    if esp.secure_download_mode or esp.get_secure_boot_enabled() or esp.get_flash_encryption_enabled():
        raise ValueError("płytka ma aktywne zabezpieczenia pamięci lub rozruchu. Przerwano")
    esp = tool.run_stub(esp)
    tool.attach_flash(esp)
    size = tool.detect_flash_size(esp)
    if size not in ("2MB", "4MB", "8MB", "16MB", "32MB"):
        raise ValueError("nieobsługiwany rozmiar pamięci flash")
    mb = int(size[:-2])
    if mb < 4 and kind != "ot_rcp":
        raise ValueError("pudełko wymaga co najmniej 4 MB pamięci")
    # Porównanie całej pamięci ze skasowaną flash bez pobierania danych płytki.
    block = 1024 * 1024
    empty = hashlib.md5(b"\xff" * block, usedforsecurity=False).hexdigest()
    blank = all(esp.flash_md5sum(i * block, block) == empty for i in range(mb))
    print(f"{port}, {esp.CHIP_NAME}, {size}. " + ("Pamięć pusta." if blank else
          "Pamięć zawiera program lub dane. Nie potwierdzono rodzaju firmware."))
    tag, image = get_image(Path.cwd(), name)
    if len(image) > mb * block:
        raise ValueError("obraz nie mieści się w pamięci")
    print(f"Wgranie {name} ({tag}) skasuje całą pamięć płytki, w tym sieć i parowania.")
    if not confirm_write(port, esp.CHIP_NAME, size, blank, name, tag, web_fd):
        raise SystemExit(4)
    check_port(port, identity, esp._port)
    tool.write_flash(esp, [(0, image)], erase_all=True)
    tool.verify_flash(esp, [(0, image)])


def main():
    import esptool
    import serial

    port, kind, identity, *extra = sys.argv[1:]
    web_fd = None
    if extra:
        if len(extra) != 2 or extra[0] != "--web-fd" or not extra[1].isdigit():
            raise ValueError("nieprawidłowe źródło potwierdzenia")
        web_fd = int(extra[1])
    if (web_fd is None and not sys.stdin.isatty()) or kind not in ("ot_rcp", "zigbee-ncp", "thread-br"):
        raise ValueError("wymagany terminal i poprawny rodzaj firmware")
    check_port(port, identity)
    native = radio.usb_info(Path(port).resolve().name)["vid"] == "303a"
    with serial.Serial(port, baudrate=115200, exclusive=True) as stream:
        check_port(port, identity, stream)
        fcntl.ioctl(stream.fileno(), termios.TIOCEXCL)
        try:
            esp = esptool.detect_chip(stream)
            try:
                program(esptool, esp, port, identity, native, kind, web_fd)
            finally:
                esptool.reset_chip(esp)
        finally:
            fcntl.ioctl(stream.fileno(), termios.TIOCNXCL)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Przerwano wgrywanie: {exc}", file=sys.stderr)
        sys.exit(1)

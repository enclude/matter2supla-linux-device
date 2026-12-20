# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pierwsza instalacja WWW. Tylko lokalnie wykryte interfejsy i porty, stała lista opcji wizard.sh."""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

HOST = Path(__file__).resolve().parent
ROOT = HOST.parent
SYS = Path(os.environ.get("M2S_SYSFS", "/sys"))
PROC = Path(os.environ.get("M2S_PROC", "/proc"))
DEV = Path(os.environ.get("M2S_DEV", "/dev"))
FIRMWARE = {"usb": "ot_rcp", "box": "thread-br", "esp": "ot_rcp", "ncp": "zigbee-ncp", "ncp-usb": "zigbee-ncp"}
OPTIONS = dict(panel=("lan", "local"), importZigbee=("none", "z2m", "z2s"),
               thread=("usb", "box", "none"), boxThread=("none", "new"),
               zigbee=("none", "usb", "ncp-usb", "ncp", "esp"), zigbeeRadio=("znp", "ezsp"),
               boxWifi=("ask", "keep"), bluetooth=("phone", "host", "none"),
               channelDeletion=("auto", "on", "off"))
SWITCHES = {"importEsp", "adopt", "maintenance", "panelUpdate", "updateCheck", "confirmed"}
TEXT = {"iface", "password", "threadPort", "zigbeePort", "wifiSsid", "wifiPassword",
        "suplaServer", "suplaMail", "backup"}
PROGRESS = [
    ("== Wi-Fi pudełka", 24, "Łączę pudełko z Wi-Fi."),
    ("== Instalacja (host/install.sh)", 28, "Przygotowuję host."),
    ("== 1/7 ", 30, "Sprawdzam połączenie z siecią."),
    ("== 2/7 ", 36, "Przygotowuję Dockera."),
    ("== 3/7 ", 44, "Konfiguruję IPv6 i radio Thread."),
    ("== 4/7 ", 50, "Przypisuję porty USB."),
    ("== 5/7 ", 55, "Przygotowuję parowanie Matter."),
    ("== 6/7 ", 60, "Zapisuję ustawienia bramki."),
    ("== 7/7 ", 68, "Pobieram obrazy i uruchamiam usługi. Pierwszy start może potrwać kilka minut."),
    ("== Panel WWW", 85, "Czekam na odpowiedź panelu bramki."),
    ("== Przejęcie pudełka", 90, "Sprawdzam certyfikat i przejmuję radio."),
    ("== Sieć Thread na pudełku", 94, "Przygotowuję sieć Thread."),
    ("== Pudełko ", 96, "Wybieram koordynator Zigbee."),
]


class SetupError(Exception):
    """Komunikat dla użytkownika. Nie dodawaj danych formularza ani wyjścia podprocesów."""


def fresh():
    # Wznowienie po anulowaniu jest możliwe tylko do utworzenia instalacji.
    if any(os.path.lexists(ROOT / name) for name in (".env", "config", "data")):
        raise SetupError("Znaleziono istniejącą konfigurację lub dane. Użyj zwykłego panelu lub kreatora w terminalu.")


def output(*args):
    return subprocess.run(args, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors="replace", timeout=15)


def interfaces():
    route = output("ip", "-o", "route", "show", "default").stdout.split()
    preferred = route[4] if len(route) >= 5 else ""
    rows = []
    for path in sorted((SYS / "class/net").iterdir()):
        name = path.name
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._@-]{0,14}", name):
            continue
        if name == "lo" or name.startswith(("docker", "br-", "veth", "wpan", "otbr", "virbr", "tun", "wg", "tailscale")):
            continue
        ip = output("ip", "-o", "-4", "addr", "show", "dev", name).stdout.split()
        try:
            address = str(ipaddress.IPv4Interface(ip[3]).ip)
        except (ValueError, IndexError):
            continue
        disabled = PROC / "sys/net/ipv6/conf" / name / "disable_ipv6"
        rows.append(dict(name=name, address=address, ipv6=disabled.exists() and disabled.read_text().strip() == "0"))
    if not rows:
        raise SetupError("Brak interfejsu LAN z adresem IPv4. Podłącz host do sieci i spróbuj ponownie.")
    rows.sort(key=lambda row: row["name"] != preferred)
    return rows


def radio(*args):
    return output(sys.executable, "-I", "-S", str(HOST / "lib-radio-box.py"), *args)


def ports(probe=False):
    scan = radio("scan")
    if scan.returncode:
        raise SetupError("Nie udało się odczytać listy portów USB.")
    rows = {}
    for line in scan.stdout.splitlines():
        path, _, usb, product, kind, busy, _ = line.split("\t")
        key = Path(path).name
        if not re.fullmatch(r"tty(ACM|USB)[0-9]+", key) or str(DEV / key) != path:
            continue
        item = dict(id=key, path=path, product=product, usb=usb, kind=kind, busy=busy != "0",
                    probed=False, firmware="", chip="", claimed=False, network=False, wifi=False)
        identity = ""
        if not item["busy"] and kind != "other":
            identity = radio("usb-identity", path).stdout.strip()
            if not re.fullmatch("[0-9a-f]{64}", identity):
                item["busy"] = True
        if probe and not item["busy"] and kind == "esp":
            result = radio("identify", path)
            # 3 = port był wolny, ale nie odpowiedział ani przez Spinel, ani na status.
            if result.returncode not in (0, 3):
                item["busy"] = True
            else:
                fields = dict(s.split("=", 1) for s in result.stdout.splitlines() if "=" in s)
                firmware = fields.get("firmware", "")
                box = firmware in ("thread-br", "zigbee-ncp", "zigbee-rcp")
                item.update(probed=True, firmware=firmware, chip=fields.get("chip", ""),
                            claimed=box and fields.get("claimed") != "0",
                            network=box and fields.get("network") != "0",
                            wifi=fields.get("wifi") == "connected")
        rows[key] = (item, identity)
    return rows


def validate(data, net, inventory):
    if (set(data) != TEXT | SWITCHES | set(OPTIONS) | {"flashPorts"}
            or any(type(data[k]) is not bool for k in SWITCHES)
            or any(data[k] not in allowed for k, allowed in OPTIONS.items())
            or any(not isinstance(data[k], str) or not re.fullmatch(r"[^\x00-\x1f\x7f\ud800-\udfff]{0,254}", data[k])
                   for k in TEXT)
            or type(data["flashPorts"]) is not list or not all(isinstance(s, str) for s in data["flashPorts"])
            or not data["confirmed"]):
        raise SetupError("Sprawdź formularz i potwierdź plan instalacji.")
    if data["iface"] not in [row["name"] for row in net]:
        raise SetupError("Wybierz interfejs z listy hosta.")
    if data["panel"] == "local" and data["bluetooth"] == "phone":
        raise SetupError("Parowanie przez telefon wymaga panelu w sieci lokalnej.")
    unsafe = r"""[\s"'$#\\\x60]"""
    pw = data["password"]
    if not 10 <= len(pw) <= 128 or re.search(unsafe, pw):
        raise SetupError("Hasło panelu musi mieć 10-128 znaków bez spacji, cudzysłowów i znaków specjalnych powłoki.")
    server, mail = data["suplaServer"], data["suplaMail"]
    if server and not re.fullmatch(r"[a-zA-Z0-9]([a-zA-Z0-9.-]{0,62}[a-zA-Z0-9])?", server):
        raise SetupError("Podaj nazwę serwera SUPLA bez https:// i portu.")
    if (server or mail) and (len(mail.encode("utf-8")) > 254 or not re.fullmatch(r"[^@]+@[^@]+\.[^@]+", mail)
                             or re.search(unsafe, mail)):
        raise SetupError("Podaj poprawny e-mail konta SUPLA albo pozostaw oba pola puste.")
    if not re.fullmatch(r"off|(?:[01]\d|2[0-3]):[0-5]\d", data["backup"], re.ASCII):
        raise SetupError("Podaj godzinę kopii w formacie GG:MM.")
    if data["importEsp"] and (not data["maintenance"] or mail or data["boxThread"] != "none"):
        raise SetupError("Import ESP wymaga zgody na odtwarzanie z panelu. Odłóż konto SUPLA i tworzenie sieci Thread.")
    if data["importZigbee"] == "z2s" and data["zigbee"] != "ncp":
        raise SetupError("Z2S wymaga pudełka Zigbee z koordynatorem przez Wi-Fi.")
    if data["importZigbee"] == "z2m" and data["zigbee"] == "none":
        raise SetupError("Wybierz docelowe radio Zigbee dla kopii Zigbee2MQTT.")

    selected, flash, boxes = {}, {}, []
    for name in ("thread", "zigbee"):
        mode, port = data[name], data[name + "Port"]
        if not port:
            if mode not in ("none", "box", "ncp"):
                raise SetupError("Dla każdego radia USB wybierz port.")
            continue
        if port not in inventory or mode == "none" or port in selected:
            raise SetupError("Wybierz różne porty dla każdego radia.")
        row, identity = inventory[port]
        if row["busy"] or not identity or any(identity == s[1] for s in selected.values()):
            raise SetupError("Port jest zajęty lub nie można potwierdzić jego tożsamości.")
        selected[port] = (row, identity)
        if name == "zigbee" and mode == "usb":
            if row["kind"] != "zigbee-" + data["zigbeeRadio"]:
                raise SetupError("Wybierz rozpoznany dongle Zigbee.")
            continue
        if row["kind"] != "esp" or not row["probed"]:
            raise SetupError("Najpierw sprawdź oprogramowanie wybranych płytek ESP.")
        if row["claimed"]:
            raise SetupError("Płytka ma już właściciela. Zwolnij ją w poprzedniej bramce.")
        if mode in ("box", "ncp"):
            boxes.append(row)
        if row["firmware"] != FIRMWARE[mode]:
            if row["network"]:
                raise SetupError("Na płytce jest zapisana sieć. Nie można zmienić jej roli przez instalator.")
            if row["usb"] == "303a:1001" and FIRMWARE[mode] != "ot_rcp":
                raise SetupError("Dla pudełka z natywnym USB użyj obrazu z konsolą USB Serial/JTAG lub adaptera UART.")
            flash[port] = FIRMWARE[mode]
    if sorted(data["flashPorts"]) != sorted(flash):
        raise SetupError("Sprawdź, na których płytkach trzeba wgrać firmware.")
    if data["boxThread"] == "new" and not (data["adopt"] and data["thread"] == "box" and data["threadPort"]):
        raise SetupError("Nowa sieć wymaga przejęcia pudełka Thread podłączonego kablem.")
    if boxes and data["boxWifi"] == "ask":
        ssid, password = data["wifiSsid"], data["wifiPassword"]
        if not 1 <= len(ssid.encode()) <= 32 or (password and not 8 <= len(password.encode()) <= 63
                                                 and not re.fullmatch("[0-9a-fA-F]{64}", password)):
            raise SetupError("Sprawdź nazwę i hasło Wi-Fi. Nazwa może mieć do 32 bajtów, hasło 8-63 lub 64 cyfry hex.")
    elif data["wifiSsid"] or data["wifiPassword"] or any(not r["wifi"] or r["id"] in flash for r in boxes):
        raise SetupError("Podaj Wi-Fi dla podłączonych pudełek albo pozostaw pola puste, gdy zachowujesz ich sieć.")
    return selected, flash


def arguments(data, paths):
    # Żaden argument procesu nie pochodzi ze swobodnego pola tekstowego przeglądarki.
    flags = ["--yes", "--selected-ports-only", "--secrets-stdin"]
    for field, option in (("iface", "iface"), ("thread", "thread"), ("zigbee", "zigbee"),
                          ("panel", "panel"), ("bluetooth", "bluetooth"), ("backup", "backup"),
                          ("channelDeletion", "channel-deletion"), ("importZigbee", "import-zigbee"),
                          ("boxWifi", "box-wifi"), ("boxThread", "box-thread")):
        flags.append(f"--{option}={data[field]}")
    for field, option in (("importEsp", "import-esp"), ("maintenance", "host-maintenance"),
                          ("panelUpdate", "panel-update"), ("updateCheck", "update-check")):
        flags.append(f"--{option}={'on' if data[field] else 'off'}")
    if not data["adopt"]:
        flags.append("--no-adopt")
    if data["zigbee"] == "usb":
        flags.append("--zigbee-radio=" + data["zigbeeRadio"])
    if data["threadPort"]:
        flags.append(("--box-port=" if data["thread"] == "box" else "--thread-port=") + paths[data["threadPort"]])
    if data["zigbeePort"]:
        flags.append("--zigbee-port=" + paths[data["zigbeePort"]])
    lines = ["M2S_WEB_PASSWORD=" + data["password"]]
    if data["wifiSsid"]:
        lines += ["BOX_WIFI_SSID=" + data["wifiSsid"], "BOX_WIFI_PASSWORD=" + data["wifiPassword"]]
    if data["suplaMail"]:
        lines += ["SUPLA_SERVER=" + data["suplaServer"], "SUPLA_MAIL=" + data["suplaMail"]]
    return flags, "\n".join(lines) + "\n"


def resolve(identity, *, wait=False):
    for attempt in range(16 if wait else 1):
        if wait:
            time.sleep(1)
        result = radio("usb-resolve", identity)
        port = result.stdout.strip()
        if not result.returncode and not radio("check", port).returncode:
            return port
    raise SetupError("Wybrany port jest zajęty lub płytka zmieniła się od skanowania. Sprawdź USB.")


def flash_one(identity, kind, confirm):
    port = resolve(identity)
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with parent, child:
        fd = child.fileno()
        command = ["bash", str(HOST / "lib-usb-flash.sh"), port, kind, identity, "--web-fd", str(fd)]
        with subprocess.Popen(command, cwd=ROOT, pass_fds=(fd,), stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            child.close()
            # Nie ponawiaj zapisu ani nie przerywaj go z powodu rozłączenia przeglądarki.
            data = parent.recv(4096)
            if not data:
                raise SetupError("Nie udało się przygotować obrazu. Sprawdź zgodność płytki, kabel i dostęp do internetu.")
            if not confirm(json.loads(data)):
                parent.sendall(b"ANULUJ")
                raise SetupError("Wgranie anulowane. Jeśli wcześniej zaprogramowano inne płytki, zachowały nowy firmware.")
            parent.sendall(b"WGRYWAJ")
            if proc.wait():
                raise SetupError("Wgranie lub weryfikacja nie powiodły się. Przed kolejną próbą sprawdź stan pamięci płytki.")
    resolve(identity, wait=True)


def destination(data, net):
    address = next(row["address"] for row in net if row["name"] == data["iface"])
    url = f"https://{address}:8099/" if data["panel"] == "lan" else "http://127.0.0.1:8099/"
    imports = ("-esp" if data["importEsp"] else "")
    if data["importZigbee"] != "none":
        imports += "-" + data["importZigbee"]
    return url + ("#start" + imports if imports else "")


def install(data, selected, flash, progress, confirm):
    fresh()
    # Sprawdź obie płytki przed uruchomieniem pierwszego programatora.
    for row, identity in selected.values():
        if resolve(identity) != row["path"]:
            raise SetupError("Porty zmieniły się po wybraniu płytek. Sprawdź je jeszcze raz.")
    for key, kind in flash.items():
        progress(10, "Sprawdzam pamięć płytki i pobieram firmware. To może potrwać kilka minut.")
        flash_one(selected[key][1], kind, confirm)
    fresh()
    paths = {key: resolve(identity) for key, (_, identity) in selected.items()}
    flags, stdin = arguments(data, paths)
    progress(20, "Sprawdzam wybrane radia i ustawienia.")
    panel_ready = False
    current = "Sprawdź połączenie z radiami oraz ustawienia bramki."
    with subprocess.Popen(["bash", str(HOST / "wizard.sh"), *flags], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
        proc.stdin.write(stdin)
        proc.stdin.close()
        # Dziennik zostaje na hoście. Do przeglądarki trafiają wyłącznie opisy z listy.
        for line in proc.stdout:
            if line.strip() == "Panel odpowiada.":
                panel_ready = True
            if line.startswith("== "):
                for marker, percent, label in PROGRESS:
                    if line.startswith(marker):
                        current = label
                        progress(percent, label)
                        break
        if proc.wait():
            raise SetupError("Instalacja zatrzymana. Ostatni krok: " + current +
                             " Szczegóły są na hoście w /var/log/matter2supla-install.log.")
    return panel_ready

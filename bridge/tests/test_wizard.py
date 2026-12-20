# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Instalacja jednym poleceniem: install.sh (pobranie), host/wizard.sh (kreator), host/install.sh (opcje kreatora),
host/radio-box.sh i host/lib-radio-box.py - w drzewach tymczasowych z atrapami, bez roota, Dockera i systemd.

- terminal: pseudoterminal jako terminal sterujący kreatora (pytania czyta z /dev/tty), odpowiedzi wpisywane
  dopiero po pojawieniu się pytania, hasła dopiero po wyłączeniu echa (jak przy prawdziwym pisaniu),
- pudełko radiowe: druga strona pseudoterminala odpowiada jak konsola firmware (`status`, `wifi`, `claim-window`),
  porty USB z atrapy sysfs i /dev (M2S_SYSFS, M2S_DEV), dongle ot_rcp odpowiada na zapytanie Spinel,
- panel łącznika: serwer HTTP w teście (M2S_PANEL_URL) z Basic auth, /api/radios i przejęciem,
- argumenty procesów: wszystkie polecenia zewnętrzne kreatora i host/install.sh przechodzą przez atrapy, które
  zapisują argumenty - test sprawdza, że żaden sekret (hasło panelu, Wi-Fi, e-mail) w nich nie wystąpił.
"""

from __future__ import annotations

import base64
import fcntl
import http.server
import importlib.util
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FP = "ab" * 32
OTHER_FP = "cd" * 32
BOX_ID = "a1b2c3d4e5f6"
WIFI_PASSWORD = "Tajne-Haslo-Wifi-42"
MAIL = "wlasciciel@example.invalid"
PANEL_PASSWORD = "Moje-Haslo-Panelu-7"

pytestmark = pytest.mark.skipif(sys.platform != "linux" or shutil.which("bash") is None, reason="tylko Linux z bash")


def load_helper():
    spec = importlib.util.spec_from_file_location("m2s_radio_box", REPO / "host" / "lib-radio-box.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# --- atrapy ------------------------------------------------------------------------------------------------

LOGGED = ("awk", "sed", "grep", "tee", "head", "cut", "tr", "cat", "mv", "mktemp", "timeout", "find", "stat",
          "touch", "chmod", "rm", "mkdir", "date", "readlink", "sort", "wc", "base64", "dirname", "basename", "ls",
          "tail", "printf", "env", "git", "sleep")


def fake(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


class Env:
    """Drzewo projektu z atrapami poleceń, sysfs i /dev."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "m2s"
        self.bin = base / "fakebin"
        self.sys = base / "sys"
        self.dev = base / "dev"
        self.proc = base / "proc"
        self.units = base / "systemd"
        self.argv_log = base / "argv.log"
        self.calls = base / "calls.log"
        self.log = base / "install.log"
        for path in (self.bin, self.sys / "class/net/eth0", self.sys / "class/tty", self.dev / "serial/by-id",
                     self.proc / "sys/net/ipv6/conf/eth0", self.units):
            path.mkdir(parents=True, exist_ok=True)
        (self.proc / "sys/net/ipv6/conf/eth0/disable_ipv6").write_text("0\n")
        # Kod projektu: host/ i pliki czytane przez host/install.sh, prawa jak po git clone roota.
        (self.root / "host").mkdir(parents=True)
        for item in (REPO / "host").iterdir():
            if item.is_file():
                shutil.copyfile(item, self.root / "host" / item.name)
                (self.root / "host" / item.name).chmod(0o755 if item.suffix in (".sh", ".py") else 0o644)
        for name in (".env.example", "devices.example.yaml"):
            shutil.copyfile(REPO / name, self.root / name)
            (self.root / name).chmod(0o644)
        # Kroki z prawdziwym systemem: tylko zapis wywołania.
        fake(self.root / "host/setup-host.sh", '#!/bin/sh\necho "setup-host $*" >> "$FAKE_LOG"\n')
        fake(self.root / "host/init-thread.sh", '#!/bin/sh\necho "init-thread" >> "$FAKE_LOG"\n')
        fake(self.root / "host/use-radio-box.sh", '#!/bin/sh\necho "use-radio-box $*" >> "$FAKE_LOG"\n')
        for name in LOGGED:
            real = shutil.which(name)
            if real:
                fake(self.bin / name, f'#!/bin/sh\necho "{name} $*" >> "$FAKE_ARGV"\nexec {real} "$@"\n')
        real_py = sys.executable
        fake(self.bin / "python3", f'#!/bin/sh\necho "python3 $*" >> "$FAKE_ARGV"\nexec {real_py} "$@"\n')
        for name in ("docker", "systemctl", "udevadm", "apt-get", "rfkill", "chown", "sysctl"):
            fake(self.bin / name, f'#!/bin/sh\necho "{name} $*" >> "$FAKE_ARGV"\necho "{name} $*" >> "$FAKE_LOG"\nexit 0\n')
        fake(self.bin / "id", '#!/bin/sh\necho 0\n')
        fake(self.bin / "install", '#!/bin/bash\necho "install $*" >> "$FAKE_ARGV"\nargs=()\nwhile [ $# -gt 0 ]; do\n'
             '  case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac\ndone\nexec /usr/bin/install "${args[@]}"\n')
        fake(self.bin / "ip", '#!/bin/sh\necho "ip $*" >> "$FAKE_ARGV"\ncase "$*" in\n'
             '  *"route show default"*) echo "default via 192.0.2.1 dev eth0 proto dhcp" ;;\n'
             '  *"addr show dev eth0"*) echo "2: eth0    inet 192.0.2.10/24 brd 192.0.2.255 scope global eth0" ;;\nesac\n')

    def env(self, **extra: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("WSL_DISTRO_NAME", "COMPOSE_PROFILES", "COMPOSE_FILE")}
        env.update({"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_LOG": str(self.calls), "FAKE_ARGV": str(self.argv_log),
                    "M2S_SYSFS": str(self.sys), "M2S_DEV": str(self.dev), "M2S_PROC": str(self.proc),
                    "M2S_SYSTEMD_DIR": str(self.units), "M2S_BOX_TIMEOUT_SCALE": "0.2", "M2S_PANEL_WAIT": "20",
                    "M2S_BOX_WAIT": "20", "M2S_THREAD_WAIT": "20", "LC_ALL": "C.UTF-8"})
        env.update(extra)
        return env

    def add_port(self, name: str, target: str, usb: str, product: str, by_id: str | None = None) -> None:
        vid, pid = usb.split(":")
        dev_dir = self.sys / "devices/usb1" / name
        (dev_dir / f"{name}:1.0").mkdir(parents=True)
        (dev_dir / "idVendor").write_text(vid + "\n")
        (dev_dir / "idProduct").write_text(pid + "\n")
        (dev_dir / "product").write_text(product + "\n")
        (self.sys / "class/tty" / name).mkdir()
        (self.sys / "class/tty" / name / "device").symlink_to(dev_dir / f"{name}:1.0")
        (self.dev / name).symlink_to(target)
        if by_id:
            (self.dev / "serial/by-id" / by_id).symlink_to(self.dev / name)

    def text(self, rel: str) -> str:
        return (self.root / rel).read_text()

    def env_file(self) -> dict[str, str]:
        out = {}
        for line in self.text(".env").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                out[key] = value
        return out

    def everything_logged(self) -> str:
        return "".join(p.read_text(errors="replace") for p in (self.argv_log, self.calls, self.log) if p.exists())


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


class FakeBox(threading.Thread):
    """Konsola pudełka radiowego po drugiej stronie pseudoterminala (albo dongle ot_rcp: `rcp=True`)."""

    def __init__(self, kind: str = "thread-br", wifi: str = "nieustawione", fp: str = FP, rcp: bool = False,
                 flash_marker: Path | None = None) -> None:
        super().__init__(daemon=True)
        self.master, slave = pty.openpty()
        self.path = os.ttyname(slave)
        os.close(slave)   # port „wolny”: drugą stronę otwiera dopiero pomocnik
        self.kind, self.wifi, self.fp, self.rcp = kind, wifi, fp, rcp
        self.flash_marker = flash_marker
        self.received: list[str] = []
        self.raw = bytearray()   # wszystko, co przyszło na port (także ramki Spinel)
        self.wifi_set: tuple[str, str] | None = None
        self.claim_windows = 0
        self.stop = False
        self.start()

    def send(self, text: str) -> None:
        try:
            os.write(self.master, text.encode())
        except OSError:
            pass

    def status(self) -> None:
        name = {"thread-br": "Thread BR", "zigbee-ncp": "Zigbee NCP"}.get(self.kind, "Zigbee RCP")
        ip = "192.0.2.50" if self.wifi == "połączone" else "0.0.0.0"
        pretty = ":".join(self.fp[i:i + 2] for i in range(0, 64, 2)).upper()
        radio = ("Zigbee: brak sieci (utworzy ją łącznik)" if self.kind == "zigbee-ncp"
                 else "Thread: rola disabled, sieć (brak), kanał 0, ext PAN 0, router graniczny nie")
        self.send(f"> status\r\nMatter2Supla {name} v0.6.0-3-gabc (esp32c6), id {BOX_ID}, m2s-radio-d4e5f6.local\r\n"
                  f"Wi-Fi: {self.wifi} {ip}, RSSI -60\r\n{radio}\r\n"
                  f"Właściciel: brak, okno przejęcia: 30 s\r\nOTA: numer bezpieczeństwa 1, najwyższy potwierdzony 1, obrazy bez podpisu\r\n"
                  f"Certyfikat TLS (SHA-256): {pretty}\r\nAPI HTTPS: działa\r\n")

    def run(self) -> None:
        load = load_helper()
        buffer = b""
        while not self.stop:
            try:
                ready, _, _ = select.select([self.master], [], [], 0.1)
                if not ready:
                    continue
                data = os.read(self.master, 4096)
            except OSError:
                time.sleep(0.05)
                continue
            buffer += data
            self.raw += data
            if self.flash_marker is not None and not self.flash_marker.exists():
                buffer = b""
                continue
            if self.rcp:
                if b"\x7e" in buffer and buffer.count(b"\x7e") >= 2:
                    payload = bytes((0x81, 0x06, 0x02)) + b"OPENTHREAD/1.4.0; ESP32C6; Dec 17 2026\0"
                    self.send(load.hdlc(payload).decode("latin-1"))
                    os.write(self.master, load.hdlc(payload))
                    buffer = b""
                continue
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                line = raw.decode("utf-8", errors="replace").strip("\r ")
                if not line:
                    continue
                self.received.append(line)
                if line == "status":
                    self.status()
                elif line.startswith("wifi "):
                    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', line)
                    unq = [re.sub(r"\\(.)", r"\1", p) for p in parts]
                    self.wifi_set = (unq[0], unq[1] if len(unq) > 1 else "")
                    self.send('> wifi "..." "********"\r\nŁączenie...\r\n')
                    self.wifi = "połączone"
                    self.send("Wi-Fi połączone i zapisane\r\n")
                elif line == "claim-window":
                    self.claim_windows += 1
                    self.send("> claim-window\r\nOkno przejęcia otwarte na 15 min\r\n")

    def close(self) -> None:
        self.stop = True
        self.join(2)
        os.close(self.master)


class FakePanel:
    """Panel łącznika: Basic auth hasłem z .env drzewa, /api/state, /api/radios, przejęcie i sieć Thread."""

    def __init__(self, env: Env, seen_fp: str | None = FP, password: str | None = None) -> None:
        self.env, self.seen_fp, self.password = env, seen_fp, password
        self.requests: list[tuple[str, str, dict]] = []
        self.adopted = False
        self.job: dict = {}
        panel = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):   # noqa: D401 - cisza w testach
                pass

            def _auth(self) -> bool:
                expected = panel.password or panel.env.env_file().get("M2S_WEB_PASSWORD", "")
                header = self.headers.get("Authorization", "")
                ok = header == "Basic " + base64.b64encode((":" + expected).encode()).decode()
                if not ok:
                    self._json(401, {"error": "wymagane logowanie"})
                return ok

            def _json(self, code: int, data: dict) -> None:
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                panel.requests.append(("GET", self.path, {}))
                if not self._auth():
                    return
                if self.path == "/api/state":
                    return self._json(200, {"ok": True})
                if self.path == "/api/radios":
                    box = {"id": BOX_ID, "address": "192.0.2.50", "ours": panel.adopted, "claimed": panel.adopted,
                           "kind": "thread-br", "repin_required": False,
                           "cert_sha256": ":".join(panel.seen_fp[i:i + 2] for i in range(0, 64, 2)).upper() if panel.seen_fp else None}
                    return self._json(200, {"boxes": [box], "job": panel.job})
                self._json(404, {"error": "brak"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length) or b"{}")
                panel.requests.append(("POST", self.path, data))
                if not self._auth():
                    return
                if self.headers.get("Content-Type") != "application/json":
                    return self._json(415, {"error": "wymagany JSON"})
                if self.path == f"/api/radios/{BOX_ID}/adopt":
                    panel.adopted = True
                    return self._json(200, {"ok": True, "message": "Matter2Supla Radio d4e5f6 przejęte."})
                if self.path == f"/api/radios/{BOX_ID}/thread":
                    panel.job = {"box": BOX_ID, "running": False, "done": True, "error": None,
                                 "message": f"sieć Thread utworzona ({data.get('mode')})"}
                    return self._json(200, {"ok": True})
                if self.path == f"/api/radios/{BOX_ID}/zigbee":
                    return self._json(200, {"ok": True, "message": "radio Zigbee"})
                self._json(404, {"error": "brak"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def posts(self, suffix: str) -> list[dict]:
        return [data for method, path, data in self.requests if method == "POST" and path.endswith(suffix)]

    def close(self) -> None:
        self.server.shutdown()


# --- uruchamianie --------------------------------------------------------------------------------------------


def run_plain(env: Env, script: str, *args: str, stdin: str = "", extra: dict[str, str] | None = None,
              cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Bez terminala sterującego (start_new_session): /dev/tty niedostępne."""
    return subprocess.run(["bash", str(script), *args], input=stdin, text=True, capture_output=True, timeout=240,
                          env=env.env(**(extra or {})), start_new_session=True, cwd=cwd)


class Terminal:
    """Skrypt z pseudoterminalem jako terminalem sterującym; odpowiedzi po pytaniach."""

    def __init__(self, env: Env, script: Path, *args: str, extra: dict[str, str] | None = None) -> None:
        self.master, slave = pty.openpty()
        attrs = termios.tcgetattr(slave)
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        self.proc = subprocess.Popen(
            ["bash", str(script), *args], stdin=slave, stdout=slave, stderr=slave, env=env.env(**(extra or {})),
            start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0), close_fds=True)
        os.close(slave)
        self.output = ""

    def _pump(self, timeout: float) -> None:
        ready, _, _ = select.select([self.master], [], [], timeout)
        if ready:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                data = b""
            self.output += data.decode("utf-8", errors="replace")

    def expect(self, text: str, timeout: float = 60) -> None:
        start = len(self.output)
        deadline = time.monotonic() + timeout
        while text not in self.output[max(0, start - 400):]:
            if time.monotonic() > deadline or (self.proc.poll() is not None and not select.select([self.master], [], [], 0)[0]):
                raise AssertionError(f"brak „{text}” w wyjściu:\n{self.output[-3000:]}")
            self._pump(0.1)

    def answer(self, text: str, secret: bool = False) -> None:
        if secret:   # jak człowiek: hasło dopiero po wyłączeniu echa przez `read -s`
            deadline = time.monotonic() + 10
            while termios.tcgetattr(self.master)[3] & termios.ECHO:
                assert time.monotonic() < deadline, "echo nie zostało wyłączone przed hasłem"
                self._pump(0.02)
        os.write(self.master, (text + "\n").encode())

    def dialog(self, steps: list[tuple[str, str] | tuple[str, str, bool]]) -> None:
        for step in steps:
            self.expect(step[0])
            self.answer(step[1], secret=len(step) > 2 and bool(step[2]))

    def finish(self, timeout: float = 240) -> int:
        deadline = time.monotonic() + timeout
        while self.proc.poll() is None:
            assert time.monotonic() < deadline, self.output[-3000:]
            self._pump(0.1)
        for _ in range(20):
            before = len(self.output)
            self._pump(0.05)
            if len(self.output) == before:
                break
        os.close(self.master)
        return self.proc.returncode


def wizard(env: Env) -> Path:
    return env.root / "host" / "wizard.sh"


# --- pomocnik Pythona ------------------------------------------------------------------------------------------


def test_helper_wifi_line_quotes_and_limits():
    helper = load_helper()
    assert helper.wifi_line('Dom "A"', "p\\ss word") == b'wifi "Dom \\"A\\"" "p\\\\ss word"\r\n'
    assert helper.wifi_line("Otwarta", "") == b'wifi "Otwarta"\r\n'
    for ssid, password in (("", "12345678"), ("x" * 33, "12345678"), ("Dom", "krotkie"), ("Dom\n", "12345678"),
                           ("Dom", "a\x00bcdefgh")):
        with pytest.raises(ValueError):
            helper.wifi_line(ssid, password)


def test_helper_spinel_frame_and_fcs():
    helper = load_helper()
    assert helper._fcs(b"123456789") == 0x906E   # CRC-16/X-25 (FCS HDLC) - wektor kontrolny
    frame = helper.hdlc(bytes((0x81, 0x02, 0x02)))
    assert frame == bytes.fromhex("7e8102025e807e")
    tricky = bytes((0x7E, 0x7D, 0x11, 0x13, 0xF8, 0x41))
    assert helper.unhdlc(helper.hdlc(tricky)[1:-1]) == tricky
    assert helper.unhdlc(b"\x81\x02\x02\x00\x00") is None


def test_helper_scan_classifies_and_prefers_unique_by_id(env):
    targets = []
    for name in ("a", "b", "c"):
        targets.append(env.base / f"tty-{name}")
        targets[-1].write_text("")
    env.add_port("ttyUSB0", str(targets[0]), "1a86:55d3", "USB Single Serial", by_id="usb-1a86_USB_Single_Serial_5A-if00")
    env.add_port("ttyUSB1", str(targets[1]), "10c4:ea60", "Sonoff Zigbee 3.0 USB Dongle Plus", by_id="usb-ITead_Sonoff-if00")
    env.add_port("ttyACM0", str(targets[2]), "1a86:55d4", "SONOFF Zigbee 3.0 USB Dongle Plus V2")
    r = subprocess.run([sys.executable, "-I", "-S", str(REPO / "host/lib-radio-box.py"), "scan"], capture_output=True,
                       text=True, env=env.env(), timeout=30)
    rows = {line.split("\t")[0].rsplit("/", 1)[1]: line.split("\t") for line in r.stdout.splitlines()}
    assert rows["ttyUSB0"][4] == "esp" and rows["ttyUSB0"][1].endswith("usb-1a86_USB_Single_Serial_5A-if00")
    assert rows["ttyUSB1"][4] == "zigbee-znp" and rows["ttyACM0"][4] == "zigbee-ezsp"
    assert rows["ttyACM0"][1] == ""   # bez nazwy stałej (skrypt zapisze wtedy sam port)


HELPER = [sys.executable, "-I", "-S", str(REPO / "host/lib-radio-box.py")]


class Holder:
    """Inny proces z otwartym portem (jak zigbee-serial albo otbr). `bind=True`: w osobnej przestrzeni
    montowania (unshare -Urm) pod inną ścieżką, której w naszej przestrzeni nie ma jako urządzenia - tak
    widzi host proces w kontenerze (/proc/PID/fd wskazuje /dev/zigbee-rcp z kontenera)."""

    def __init__(self, path: str, base: Path, bind: bool = False) -> None:
        hold = "import os,sys,time; fd=os.open(sys.argv[1], os.O_RDWR|os.O_NOCTTY); print('ok', flush=True); time.sleep(60)"
        if bind:
            inner = base / "kontener-dev"
            inner.mkdir()
            (inner / "zigbee-rcp").write_text("")   # na hoście zwykły plik, w „kontenerze” - urządzenie
            target = str(inner / "zigbee-rcp")
            cmd = ["unshare", "-Urm", "sh", "-c", f'mount --bind "$1" "$2" && exec "$3" -c "$4" "$2"', "sh", path, target,
                   sys.executable, hold]
        else:
            cmd = [sys.executable, "-c", hold, path]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        ready = self.proc.stdout.readline().strip() == "ok"
        if not ready:
            self.close()
            pytest.skip("brak unshare -Urm (przestrzeni nazw użytkownika) - nie da się udać procesu w kontenerze")
        self.fd_links = [os.readlink(f"/proc/{self.proc.pid}/fd/{fd}") for fd in os.listdir(f"/proc/{self.proc.pid}/fd")]

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait(10)


@pytest.mark.parametrize("how", ["direct", "symlink", "container"])
def test_helper_port_held_by_other_process_is_never_opened(env, tmp_path, how):
    """Port otwarty przez inny proces: ani identify (kreator), ani probe nie otwiera go i nie wysyła ani
    bajtu; ustawienia portu (wspólne dla wszystkich, którzy go mają otwartego) zostają bez zmian."""
    dongle = FakeBox(rcp=True)
    holder = None
    try:
        env.add_port("ttyUSB0", dongle.path, "1a86:7523", "USB Serial", by_id="usb-1a86_USB_Serial-if00-port0")
        if how == "direct":
            holder = Holder(dongle.path, tmp_path)
        elif how == "symlink":   # trzymany przez dowiązanie (jak /dev/zigbee-rcp z udev)
            link = tmp_path / "zigbee-rcp"
            link.symlink_to(dongle.path)
            holder = Holder(str(link), tmp_path)
        else:
            holder = Holder(dongle.path, tmp_path, bind=True)
            # Dowód, że to ten przypadek: ścieżka w /proc/PID/fd to nie nasz port (stare porównanie napisów zawodziło).
            assert dongle.path not in holder.fd_links and any(x.endswith("kontener-dev/zigbee-rcp") for x in holder.fd_links)
        before = termios.tcgetattr(dongle.master)
        for command in ("identify", "probe", "rcp", "wifi", "claim-window", "check"):
            for port in (str(env.dev / "ttyUSB0"), str(env.dev / "serial/by-id/usb-1a86_USB_Serial-if00-port0")):
                r = subprocess.run([*HELPER, command, port], capture_output=True, text=True, timeout=30, input="Dom\nhaslo123\n",
                                   env={**env.env(), "M2S_PROC": "/proc"})
                assert r.returncode == 7, (command, r.stdout, r.stderr)
                assert "zajęty przez python" in r.stderr and f"pid {holder.proc.pid}" in r.stderr
                if how == "container":
                    assert "kontener" in r.stderr or "inna przestrzeń" in r.stderr
        time.sleep(0.2)
        assert bytes(dongle.raw) == b""
        assert termios.tcgetattr(dongle.master) == before
        # Kreator: port oznaczony w skanowaniu jako zajęty (stan 1, kto) - skrypty go nie otwierają.
        r = subprocess.run([*HELPER, "scan"], capture_output=True, text=True, timeout=30, env={**env.env(), "M2S_PROC": "/proc"})
        row = r.stdout.strip().split("\t")
        assert row[5] == "1" and f"pid {holder.proc.pid}" in row[6], r.stdout
    finally:
        if holder:
            holder.close()
        dongle.close()


def test_helper_holders_with_fake_proc(env, tmp_path):
    """Kto trzyma port - na atrapie /proc: liczy się urządzenie, do którego prowadzi deskryptor, nie napis
    ścieżki; procesy, których deskryptorów nie wolno czytać, są liczone osobno (bez roota = nie wiadomo)."""
    helper = load_helper()
    dongle = FakeBox(rcp=True)
    try:
        other = tmp_path / "inny-port"
        other.write_text("")
        container_path = tmp_path / "w-kontenerze"
        container_path.symlink_to(dongle.path)
        proc = tmp_path / "proc"
        for pid, target, comm in (("100", container_path, "m2s-bridge"), ("200", other, "inny"), ("300", None, "znikający")):
            (proc / pid / "fd").mkdir(parents=True)
            (proc / pid / "comm").write_text(comm + "\n")
            if target is not None:
                (proc / pid / "fd" / "6").symlink_to(target)
            (proc / pid / "fd" / "0").symlink_to("/dev/null")
        (proc / "300" / "fd" / "9").symlink_to(tmp_path / "nie-istnieje")
        (proc / "self").mkdir()
        helper.PROC = str(proc)
        found, unchecked = helper.holders(dongle.path)
        assert found == ["m2s-bridge, pid 100"] and unchecked == 0
        assert helper.holders(str(other)) == (["inny, pid 200"], 0)
        assert helper.holders(str(tmp_path / "brak")) == ([], 0)
        if os.geteuid() != 0:
            locked = proc / "400" / "fd"
            locked.mkdir(parents=True)
            locked.chmod(0)
            try:
                found, unchecked = helper.holders(str(tmp_path / "wolny"))
                (tmp_path / "wolny").write_text("")
                found, unchecked = helper.holders(str(tmp_path / "wolny"))
                assert found == [] and unchecked == 1
                with pytest.raises(helper.PortBusy) as err:
                    helper.check_free(str(tmp_path / "wolny"))
                assert not err.value.certain
            finally:
                locked.chmod(0o755)
    finally:
        dongle.close()


def test_usb_identity_renumbering_and_lxc_visibility(env):
    target = env.base / "serial"
    target.touch()
    env.add_port("ttyUSB0", str(target), "1a86:7523", "USB Serial")
    old = env.dev / "ttyUSB0"
    new = env.dev / "ttyUSB3"
    sysfs = env.sys / "class/tty"

    def run(*args):
        return subprocess.run([*HELPER, *args], env=env.env(), capture_output=True, text=True)

    identity = run("usb-identity", old).stdout.strip()
    assert re.fullmatch("[0-9a-f]{64}", identity)
    old.rename(new)
    (sysfs / old.name).rename(sysfs / new.name)
    assert run("usb-resolve", identity).stdout.strip() == str(new)
    # Sysfs hosta może być widoczny w kontenerze bez przekazanego węzła urządzenia.
    new.unlink()
    assert run("usb-resolve", identity).returncode != 0
    assert not run("scan").stdout.strip()


def test_helper_scan_marks_ports_used_by_this_install(env):
    targets = []
    for name in ("a", "b"):
        targets.append(env.base / f"tty-{name}")
        targets[-1].write_text("")
    env.add_port("ttyUSB0", str(targets[0]), "1a86:7523", "USB Serial", by_id="usb-1a86_USB_Serial-if00-port0")
    env.add_port("ttyACM0", str(targets[1]), "303a:1001", "USB JTAG/serial debug unit")
    configured = f"ZIGBEE_RCP_DEVICE={env.dev / 'serial/by-id/usb-1a86_USB_Serial-if00-port0'}\nRCP_DEVICE=/dev/brak-takiego"
    r = subprocess.run([*HELPER, "scan"], capture_output=True, text=True, timeout=30,
                       env=env.env(M2S_CONFIGURED_PORTS=configured))
    rows = {line.split("\t")[0].rsplit("/", 1)[1]: line.split("\t") for line in r.stdout.splitlines()}
    assert rows["ttyUSB0"][5:] == ["2", "ZIGBEE_RCP_DEVICE"]
    assert rows["ttyACM0"][5:] == ["0", ""]


def test_helper_identify_asks_spinel_first_and_never_sends_text_to_rcp(env):
    dongle, box = FakeBox(rcp=True), FakeBox(wifi="połączone")
    try:
        env.add_port("ttyUSB0", dongle.path, "1a86:7523", "USB Serial")
        env.add_port("ttyACM0", box.path, "303a:1001", "USB JTAG/serial debug unit")
        r = subprocess.run([*HELPER, "identify", str(env.dev / "ttyUSB0")], capture_output=True, text=True, timeout=30,
                           env=env.env())
        assert r.returncode == 0 and "firmware=ot_rcp" in r.stdout and "rcp=OPENTHREAD/1.4.0" in r.stdout, r.stderr
        time.sleep(0.2)
        # Do ot_rcp poszło wyłącznie zapytanie Spinel (bez tekstu konsoli): tylko pełne ramki HDLC.
        frames = [f for f in bytes(dongle.raw).split(b"\x7e") if f]
        assert frames and all(f == bytes.fromhex("8102025e80") for f in frames)
        assert b"status" not in dongle.raw and b"\r" not in dongle.raw and b"\n" not in dongle.raw
        r = subprocess.run([*HELPER, "identify", str(env.dev / "ttyACM0")], capture_output=True, text=True, timeout=30,
                           env=env.env())
        assert r.returncode == 0 and "firmware=thread-br" in r.stdout and f"id={BOX_ID}" in r.stdout, r.stderr
        # Pudełko dostało najpierw ramkę Spinel (dla konsoli to śmieci zakończone naszym \r\n), potem status.
        assert bytes(box.raw).startswith(bytes.fromhex("7e8102025e807e")) and "status" in box.received
        # probe na porcie ot_rcp: odmowa bez tekstu do radia.
        dongle.raw.clear()
        r = subprocess.run([*HELPER, "probe", str(env.dev / "ttyUSB0")], capture_output=True, text=True, timeout=30,
                           env=env.env())
        assert r.returncode == 3 and "ot_rcp" in r.stderr
        assert b"status" not in dongle.raw
    finally:
        dongle.close()
        box.close()


def test_helper_port_open_drops_dtr_rts_first_and_clears_hupcl(env, monkeypatch):
    """Kolejność przy otwarciu: pierwsze, co robimy z portem po open(), to wyłączenie DTR i RTS (jądro
    włącza je przy każdym otwarciu); termios bez HUPCL (zamknięcie nie rusza linii); blokada flock."""
    helper = load_helper()
    dongle = FakeBox(rcp=True)
    calls: list[tuple] = []
    real_ioctl, real_flock, real_tcsetattr = fcntl.ioctl, fcntl.flock, termios.tcsetattr

    class FakeFcntl:
        LOCK_EX, LOCK_NB, LOCK_UN = fcntl.LOCK_EX, fcntl.LOCK_NB, fcntl.LOCK_UN

        @staticmethod
        def ioctl(fd, request, arg=0):
            calls.append(("ioctl", request, arg))
            return real_ioctl(fd, request, arg)

        @staticmethod
        def flock(fd, op):
            calls.append(("flock", op))
            return real_flock(fd, op)

    class FakeTermios:
        def __getattr__(self, name):
            return getattr(termios, name)

        @staticmethod
        def tcsetattr(fd, when, attrs):
            calls.append(("tcsetattr", attrs[2]))
            return real_tcsetattr(fd, when, attrs)

    monkeypatch.setattr(helper, "fcntl", FakeFcntl)
    monkeypatch.setattr(helper, "termios", FakeTermios())
    helper.PROC = str(env.proc)
    try:
        port = helper.Port(dongle.path, helper.RCP_BAUD)
        port.close()
    finally:
        dongle.close()
    lines = struct.pack("I", termios.TIOCM_DTR | termios.TIOCM_RTS)
    assert calls[0] == ("ioctl", termios.TIOCMBIC, lines)
    assert calls[1] == ("flock", fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert ("ioctl", termios.TIOCEXCL, 0) in calls
    tcset = [c for c in calls if c[0] == "tcsetattr"]
    assert tcset and all(not c[1] & termios.HUPCL and c[1] & termios.CLOCAL for c in tcset)
    # Po każdej zmianie ustawień linie wyłączone ponownie (niektóre sterowniki włączają je przy zmianie prędkości).
    assert calls[calls.index(tcset[-1]) + 1] == ("ioctl", termios.TIOCMBIC, lines)


def test_radio_box_skips_ports_of_this_install_and_held_ports(env, tmp_path):
    """Jak na sprzęcie: radio Zigbee (ot_rcp) w użyciu przez kontener i pudełko obok. radio-box.sh znajduje
    pudełko, a port radia Zigbee pomija z wyjaśnieniem - radio nie dostaje ani bajtu."""
    zigbee, box = FakeBox(rcp=True), FakeBox(wifi="połączone")
    try:
        assert run_plain(env, env.root / "host/install.sh", "--lan", "--thread=box", "eth0").returncode == 0
        env.add_port("ttyUSB0", zigbee.path, "1a86:7523", "USB Serial", by_id="usb-1a86_USB_Serial-if00-port0")
        env.add_port("ttyACM0", box.path, "303a:1001", "USB JTAG/serial debug unit")
        with open(env.root / ".env", "a") as handle:
            handle.write("COMPOSE_FILE=docker-compose.yml:docker-compose.zigbee-esp.yml\n"
                         f"ZIGBEE_RCP_DEVICE={env.dev / 'serial/by-id/usb-1a86_USB_Serial-if00-port0'}\n")
        r = run_plain(env, env.root / "host/radio-box.sh", "--yes", "--wifi=keep", "--thread=none", "--no-adopt")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "ttyACM0" in r.stdout and BOX_ID in r.stdout
        assert "Pominięty: " + str(env.dev / "ttyUSB0") in r.stdout and "ZIGBEE_RCP_DEVICE w .env" in r.stdout
        time.sleep(0.2)
        assert bytes(zigbee.raw) == b""
        # Ten sam port trzymany przez inny proces (bez wpisu w .env): też pominięty, z nazwą procesu.
        env_text = (env.root / ".env").read_text().replace("zigbee-esp", "inny")
        (env.root / ".env").write_text(env_text)
        holder = Holder(zigbee.path, tmp_path)
        try:
            r = run_plain(env, env.root / "host/radio-box.sh", "--yes", "--wifi=keep", "--thread=none", "--no-adopt",
                          extra={"M2S_PROC": "/proc"})
        finally:
            holder.close()
        # Bez roota (testy) części procesów z prawdziwego /proc nie da się sprawdzić - wtedy port też jest
        # pomijany („uruchom przez sudo”), więc tu liczy się tylko port radia Zigbee.
        assert "zajęty przez python" in r.stdout and f"pid {holder.proc.pid}" in r.stdout, r.stdout + r.stderr
        assert bytes(zigbee.raw) == b""
    finally:
        zigbee.close()
        box.close()


def test_helper_probe_and_wifi_over_console(env):
    box = FakeBox()
    try:
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        port = str(env.dev / "ttyUSB0")
        helper = [sys.executable, "-I", "-S", str(REPO / "host/lib-radio-box.py")]
        r = subprocess.run([*helper, "probe", port], capture_output=True, text=True, env=env.env(), timeout=30)
        assert r.returncode == 0, r.stderr
        fields = dict(line.split("=", 1) for line in r.stdout.splitlines())
        assert fields["firmware"] == "thread-br" and fields["id"] == BOX_ID and fields["fingerprint"] == FP
        assert fields["wifi"] == "unset" and fields["claimed"] == "0" and fields["https"] == "1"
        for wrong_id, wrong_fp in (("other", FP), (BOX_ID, "a" * 64)):
            rejected = subprocess.run([*helper, "wifi", port, wrong_id, wrong_fp], input=f"Dom\n{WIFI_PASSWORD}\n",
                                      capture_output=True, text=True, env=env.env(), timeout=30)
            assert rejected.returncode == 3 and box.wifi_set is None
            assert WIFI_PASSWORD.encode() not in box.raw
            denied = subprocess.run([*helper, "claim-window", port, wrong_id, wrong_fp],
                                    capture_output=True, text=True, env=env.env(), timeout=30)
            assert denied.returncode == 3 and box.claim_windows == 0
        r = subprocess.run([*helper, "wifi", port, BOX_ID, FP], input=f'Dom "Test"\n{WIFI_PASSWORD}\n', capture_output=True,
                           text=True, env=env.env(), timeout=60)
        assert r.returncode == 0, r.stderr
        assert box.wifi_set == ('Dom "Test"', WIFI_PASSWORD)
        assert "result=ok" in r.stdout and "wifi=connected" in r.stdout and "ip=192.0.2.50" in r.stdout
        assert WIFI_PASSWORD not in r.stdout + r.stderr
    finally:
        box.close()


def test_helper_panel_refuses_remote_address():
    helper = [sys.executable, "-I", "-S", str(REPO / "host/lib-radio-box.py")]
    r = subprocess.run([*helper, "panel-wait", "https://192.0.2.77:8099"], input="haslo\n", capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 1 and "nie należy do tego hosta" in r.stderr


# --- kreator ---------------------------------------------------------------------------------------------------


def test_wizard_refuses_without_terminal(env):
    r = run_plain(env, wizard(env))
    assert r.returncode == 3 and "--yes" in r.stderr
    assert not (env.root / ".env").exists() and not env.calls.exists()


def test_wizard_unattended_defaults(env):
    panel = FakePanel(env)
    try:
        r = run_plain(env, wizard(env), "--yes", f"--log={env.log}", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
    assert r.returncode == 0, r.stdout + r.stderr
    values = env.env_file()
    assert values["INFRA_IF"] == "eth0" and values["COMPOSE_PROFILES"] == ""            # radio: pudełko w sieci
    assert values["COMPOSE_FILE"] == "docker-compose.yml:docker-compose.ble-proxy.yml"  # panel w LAN -> telefon
    password = values["M2S_WEB_PASSWORD"]
    assert len(password) == 20 and re.fullmatch(r"[A-Za-z0-9]+", password)
    assert "host: 192.0.2.10" in env.text("config/devices.yaml")
    assert oct((env.root / ".env").stat().st_mode & 0o777) == "0o600"
    # hasło wylosowane bez terminala nie jest wypisywane - tylko miejsce, gdzie jest
    assert password not in r.stdout + r.stderr and password not in env.everything_logged()
    assert "Hasło panelu: w" in r.stdout and "Gotowe." in r.stdout
    assert "setup-host --box eth0" in env.calls.read_text() and "init-thread" in env.calls.read_text()
    assert (env.units / "m2s-backup.timer").exists()
    assert any(p == "/api/state" for _, p, _ in panel.requests)   # sprawdzenie, że panel odpowiada


def test_wizard_unattended_rerun_is_idempotent(env):
    panel = FakePanel(env)
    try:
        first = run_plain(env, wizard(env), "--yes", extra={"M2S_PANEL_URL": panel.url})
        assert first.returncode == 0, first.stdout + first.stderr
        env_before = env.text(".env")
        devices_before = env.text("config/devices.yaml")
        second = run_plain(env, wizard(env), "--yes", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
    assert second.returncode == 0, second.stdout + second.stderr
    assert env.text(".env") == env_before and env.text("config/devices.yaml") == devices_before
    assert "istniejąca instalacja" in second.stdout


@pytest.mark.parametrize("server", ["", "svr9.supla.example"])
def test_wizard_secrets_never_in_arguments_or_logs(env, server):
    panel = FakePanel(env)
    secrets = f"M2S_WEB_PASSWORD={PANEL_PASSWORD}\nSUPLA_SERVER={server}\nSUPLA_MAIL={MAIL}\n"
    try:
        r = run_plain(env, wizard(env), "--yes", "--secrets-stdin", "--bluetooth=none", "--backup=04:15",
                      "--host-maintenance=on", "--channel-deletion=off", "--update-check=off", f"--log={env.log}",
                      stdin=secrets, extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
    assert r.returncode == 0, r.stdout + r.stderr
    values = env.env_file()
    assert values["M2S_WEB_PASSWORD"] == PANEL_PASSWORD and values["SUPLA_MAIL"] == MAIL
    assert values["SUPLA_SERVER"] == server and values["M2S_HOST_MAINTENANCE"] == "1"
    assert values["M2S_CHANNEL_DELETION"] == "off" and "COMPOSE_FILE" not in values
    assert "update_check: false" in env.text("config/devices.yaml")
    assert "OnCalendar=*-*-* 04:15:00" in (env.units / "m2s-backup.timer").read_text()
    logged = env.everything_logged() + r.stdout + r.stderr
    assert env.argv_log.read_text().count("\n") > 50          # atrapy naprawdę zapisują argumenty
    assert PANEL_PASSWORD not in logged and MAIL not in logged


def test_wizard_interactive_box_wifi_and_adoption(env):
    box = FakeBox()
    panel = FakePanel(env)
    try:
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial", by_id="usb-1a86_USB_Single_Serial_5A-if00")
        term = Terminal(env, wizard(env), f"--log={env.log}", extra={"M2S_PANEL_URL": panel.url})
        term.dialog([
            ("Interfejs, którym", ""),
            ("Wybór", ""),                       # panel w LAN
            ("Wybór", ""),                       # hasło: wylosuj
            ("Czy przenosisz kopię z Matter2Supla ESP", ""),
            ("Czy przenosisz sieć Zigbee?", ""),
            ("Wybór", ""),                       # radio Thread: pudełko (wykryte przy kablu)
            ("Wybór", ""),                       # Zigbee: bez
            ("Nazwa sieci Wi-Fi", "Dom-Test"),
            ("Hasło sieci Wi-Fi", WIFI_PASSWORD, True),
            ("Powtórz hasło", WIFI_PASSWORD, True),
            ("Przejąć pudełko na", ""),
            ("Wybór", ""),                       # sieć Thread na pudełku: nowa
            ("Wybór", ""),                       # Bluetooth: telefon
            ("E-mail konta SUPLA", ""),                # później w panelu
            ("Włączyć import .m2s", "t"),
            ("Zmienić te ustawienia", ""),
            ("Zainstalować z tymi ustawieniami", ""),
        ])
        code = term.finish()
    finally:
        panel.close()
        box.close()
    out = term.output
    assert code == 0, out[-4000:]
    assert box.wifi_set == ("Dom-Test", WIFI_PASSWORD)
    assert env.env_file()["M2S_HOST_MAINTENANCE"] == "1"
    adopt = panel.posts("/adopt")
    assert adopt == [{"console_fingerprint": FP, "cert_sha256": FP}]
    assert panel.posts("/thread") == [{"mode": "new"}]
    password = env.env_file()["M2S_WEB_PASSWORD"]
    assert f"Hasło panelu: {password}" in out                  # pokazane raz, na terminalu
    assert password not in env.log.read_text()                 # ...ale nie w dzienniku
    assert WIFI_PASSWORD not in out and WIFI_PASSWORD not in env.everything_logged()
    assert "AB:AB:AB" in out and "pudełko" in env.log.read_text().lower()
    assert env.env_file()["COMPOSE_PROFILES"] == ""
    assert "dongle USB (Sonoff" in out and "pudełko Zigbee z koordynatorem" in out
    assert "pudełko Zigbee w sieci Wi-Fi - bez zmian" not in out   # pudełko z samym radiem wycofane z menu (2026-12-18)


def test_wizard_interactive_migrations_defer_setup(env):
    panel = FakePanel(env)
    try:
        term = Terminal(
            env, wizard(env), f"--log={env.log}", "--iface=eth0", "--panel=lan", "--password=generate",
            "--thread=none", "--zigbee=ncp", "--bluetooth=none", extra={"M2S_PANEL_URL": panel.url},
        )
        term.dialog([
            ("Czy przenosisz kopię z Matter2Supla ESP", "t"),
            ("Czy przenosisz sieć Zigbee?", "2"),
            ("Włączyć import .m2s", "n"),
            ("Zmienić te ustawienia", ""),
            ("Zainstalować z tymi ustawieniami", ""),
        ])
        assert term.finish() == 0, term.output[-4000:]
    finally:
        panel.close()
    assert "E-mail konta SUPLA" not in term.output
    assert "https://192.0.2.10:8099/#start-esp-z2m" in term.output
    assert term.output.index("host/import-esp.sh <plik.m2s>") < term.output.index("Przejęcie sieci z Zigbee2MQTT")
    assert "sparuj pierwsze urządzenie" not in term.output
    assert "M2S_HOST_MAINTENANCE" not in env.env_file()


def test_wizard_selected_ports_only_never_opens_unselected_box(env):
    unused = FakeBox()
    selected = FakeBox(rcp=True)
    panel = FakePanel(env)
    try:
        env.add_port("ttyUSB0", unused.path, "1a86:55d3", "USB Single Serial")
        env.add_port("ttyUSB1", selected.path, "1a86:55d3", "USB Single Serial", by_id="thread")
        selected_port = env.dev / "serial/by-id/thread"
        result = run_plain(
            env, wizard(env), "--yes", "--selected-ports-only", "--thread=usb", f"--thread-port={selected_port}",
            "--zigbee=ncp", "--import-zigbee=z2s", f"--log={env.log}", extra={"M2S_PANEL_URL": panel.url},
        )
    finally:
        unused.close()
        selected.close()
        panel.close()
    assert result.returncode == 0, result.stdout
    assert not unused.raw
    assert selected.raw
    assert env.env_file()["RCP_DEVICE"] == str(selected_port)
    assert "/#start-z2s" in result.stdout


@pytest.mark.parametrize(("radio", "port_option"), [("--thread=usb", "--thread-port"), ("--zigbee=usb", "--zigbee-port")])
def test_wizard_selected_ports_only_requires_explicit_usb_port(env, radio, port_option):
    result = run_plain(env, wizard(env), "--yes", "--selected-ports-only", radio)
    assert result.returncode == 2, result.stdout
    assert f"wymaga jawnego {port_option}" in result.stderr


def test_wizard_web_is_only_for_first_installation(env):
    installer = env.root / "host/web-installer.py"
    installer.write_text(
        "import os\n"
        "os.fstat(int(os.environ['M2S_HOST_LOCK_FD']))\n"
        "print('Kreator WWW')\n"
    )
    installer.chmod(0o644)
    no_terminal = run_plain(env, wizard(env), "--web")
    assert no_terminal.returncode == 3 and "aktywnego terminala" in no_terminal.stderr
    launch = Terminal(env, wizard(env), "--web")
    assert launch.finish() == 0 and "Kreator WWW" in launch.output
    combined = run_plain(env, wizard(env), "--web", "--yes")
    assert combined.returncode == 2 and "Kreator WWW" not in combined.stdout + combined.stderr
    (env.root / ".env").touch()
    (env.root / ".env").chmod(0o600)
    existing = run_plain(env, wizard(env), "--web")
    assert existing.returncode == 2 and "tylko przy pierwszej instalacji" in existing.stderr


def test_wizard_refuses_adoption_when_network_certificate_differs(env):
    box = FakeBox(wifi="połączone")
    panel = FakePanel(env, seen_fp=OTHER_FP)
    try:
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        r = run_plain(env, wizard(env), "--yes", "--box-wifi=keep", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "INNYM certyfikatem" in r.stderr and "BŁĄD w kroku: Przejęcie pudełka" in r.stderr
    assert panel.posts("/adopt") == [] and panel.posts("/thread") == []


def test_wizard_usb_dongle_with_stable_path(env):
    dongle = FakeBox(rcp=True)
    panel = FakePanel(env)
    try:
        env.add_port("ttyUSB0", dongle.path, "1a86:7523", "USB Serial", by_id="usb-1a86_USB_Serial-if00-port0")
        r = run_plain(env, wizard(env), "--yes", "--thread=usb", "--panel=local", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        dongle.close()
    assert r.returncode == 0, r.stdout + r.stderr
    values = env.env_file()
    assert values["COMPOSE_PROFILES"] == "usb-thread"
    assert values["RCP_DEVICE"] == str(env.dev / "serial/by-id/usb-1a86_USB_Serial-if00-port0")
    assert "setup-host eth0" in env.calls.read_text()                  # dongle: z przekazywaniem pakietów
    assert "udevadm" not in env.calls.read_text()                       # ścieżka stała zamiast reguły udev
    assert "host: 127.0.0.1" in env.text("config/devices.yaml")


def test_wizard_moves_existing_usb_install_to_box(env):
    dongle_target = env.base / "tty-dongle"
    dongle_target.write_text("")
    first = run_plain(env, env.root / "host/install.sh", "--lan", "--thread=usb", f"--thread-device={dongle_target}", "eth0")
    assert first.returncode == 0, first.stdout + first.stderr
    assert env.env_file()["COMPOSE_PROFILES"] == "usb-thread"
    box = FakeBox(wifi="połączone")
    other = FakeBox(kind="zigbee-ncp")
    panel = FakePanel(env)
    try:
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        env.add_port("ttyUSB1", other.path, "1a86:7523", "USB Serial")
        r = run_plain(env, wizard(env), "--yes", "--thread=box", f"--box-port={env.dev}/ttyUSB0", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
        other.close()
    assert not other.raw
    assert r.returncode == 0, r.stdout + r.stderr
    assert panel.posts("/adopt") == [{"console_fingerprint": FP, "cert_sha256": FP}]
    assert panel.posts("/thread") == [{"mode": "move"}]
    assert "use-radio-box --yes" in env.calls.read_text()


def test_wizard_existing_thread_port_cannot_double_as_zigbee(env):
    target = env.base / "tty-dongle"
    target.touch()
    alias = env.base / "second-name"
    alias.symlink_to(target)
    result = run_plain(env, env.root / "host/install.sh", "--thread=usb", f"--thread-device={target}", "eth0")
    assert result.returncode == 0
    before = env.text(".env")
    result = run_plain(env, wizard(env), "--yes", "--zigbee=usb", f"--zigbee-port={alias}")
    assert result.returncode == 2 and "ten sam port" in result.stderr
    assert env.text(".env") == before


def test_wizard_rejects_bad_options(env):
    r = run_plain(env, wizard(env), "--yes", "--thread=wifi")
    assert r.returncode == 2 and not (env.root / ".env").exists()
    r = run_plain(env, wizard(env), "--yes", "--secrets-stdin", stdin="HASLO=x\n")
    assert r.returncode == 2 and "nieznany klucz HASLO" in r.stderr


# --- host/install.sh: opcje dla istniejącej instalacji -----------------------------------------------------------


def test_install_options_change_only_their_settings(env):
    panel_free = run_plain(env, env.root / "host/install.sh", "--lan", "--thread=box", "--bluetooth=host", "eth0")
    assert panel_free.returncode == 0, panel_free.stdout + panel_free.stderr
    assert env.env_file()["COMPOSE_FILE"] == "docker-compose.yml:docker-compose.bluetooth.yml"
    before = env.env_file()
    zig = env.dev / "serial/by-id/usb-ITead_Sonoff_Zigbee-if00"
    zig.symlink_to("/dev/null")
    r = run_plain(env, env.root / "host/install.sh", "--bluetooth=phone", "--zigbee=usb", f"--zigbee-device={zig}",
                  "--zigbee-radio=ezsp", "--channel-deletion=on")
    assert r.returncode == 0, r.stdout + r.stderr
    after = env.env_file()
    assert after["COMPOSE_FILE"] == "docker-compose.yml:docker-compose.ble-proxy.yml:docker-compose.zigbee-usb.yml"
    assert after["ZIGBEE_DEVICE"] == str(zig) and after["M2S_ZIGBEE_RADIO"] == "ezsp" and after["M2S_CHANNEL_DELETION"] == "on"
    for key in ("M2S_WEB_PASSWORD", "INFRA_IF", "COMPOSE_PROFILES"):
        assert after[key] == before[key]
    r = run_plain(env, env.root / "host/install.sh", "--zigbee=none", "--channel-deletion=auto")
    assert r.returncode == 0 and env.env_file()["COMPOSE_FILE"] == "docker-compose.yml:docker-compose.ble-proxy.yml"
    assert "M2S_CHANNEL_DELETION" not in env.env_file()


def test_zigbee_box_withdrawn_from_help_but_existing_install_keeps_it(env):
    """Pudełko Zigbee po Wi-Fi (zigbee-rcp) wycofane 2026-12-18: nie ma go w pomocy kreatora ani radio-box.sh,
    install.sh --zigbee=box działa z ostrzeżeniem, a ponowny kreator nie zmienia instalacji, która go używa."""
    help_wizard = run_plain(env, wizard(env), "--help")
    assert help_wizard.returncode == 0 and "--zigbee=none|ncp|ncp-usb|usb|esp " in help_wizard.stdout
    assert "|box" not in help_wizard.stdout.split("--zigbee=", 1)[1].split("\n", 1)[0]
    help_box = run_plain(env, env.root / "host/radio-box.sh", "--help")
    assert help_box.returncode == 0 and "zigbee-rcp" not in help_box.stdout and "z koordynatorem" in help_box.stdout
    r = run_plain(env, env.root / "host/install.sh", "--thread=box", "--zigbee=box", "eth0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "wycofane" in r.stderr and "--zigbee=usb albo --zigbee=esp" in r.stderr
    assert env.env_file()["COMPOSE_FILE"].endswith(":docker-compose.zigbee-box.yml")
    panel = FakePanel(env)
    try:
        again = run_plain(env, wizard(env), "--yes", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
    assert again.returncode == 0, again.stdout + again.stderr
    assert env.env_file()["COMPOSE_FILE"].endswith(":docker-compose.zigbee-box.yml")
    assert "wycofane" in again.stderr                       # ostrzeżenie install.sh, wywołanego przez kreator


def test_install_rejects_unsafe_secret_values(env):
    r = run_plain(env, env.root / "host/install.sh", "--secrets-stdin", "eth0", stdin="M2S_WEB_PASSWORD=ma spacje i $\n")
    assert r.returncode == 2 and "ma spacje" not in r.stderr
    assert not (env.root / ".env").exists()


# --- host/radio-box.sh -------------------------------------------------------------------------------------------


def test_radio_box_script_adopts_box_with_cable_fingerprint(env):
    box = FakeBox(wifi="połączone")
    panel = FakePanel(env)
    try:
        assert run_plain(env, env.root / "host/install.sh", "--lan", "--thread=box", "eth0").returncode == 0
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        r = run_plain(env, env.root / "host/radio-box.sh", "--yes", "--wifi=keep", "--thread=new",
                      extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert panel.posts("/adopt") == [{"console_fingerprint": FP, "cert_sha256": FP}]
    assert panel.posts("/thread") == [{"mode": "new"}]
    assert box.claim_windows == 1      # okno przejęcia (30 s) odnowione z konsoli przed przejęciem


def test_radio_box_script_adopts_ncp_box_as_zigbee_radio(env):
    box = FakeBox(kind="zigbee-ncp", wifi="połączone")
    panel = FakePanel(env)
    try:
        assert run_plain(env, env.root / "host/install.sh", "--lan", "--thread=box", "--zigbee=ncp", "eth0").returncode == 0
        assert env.env_file()["COMPOSE_FILE"].endswith(":docker-compose.zigbee-ncp.yml")
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        r = run_plain(env, env.root / "host/radio-box.sh", "--yes", "--wifi=keep", "--zigbee",
                      extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert panel.posts("/adopt") == [{"console_fingerprint": FP, "cert_sha256": FP}]
    assert panel.posts("/zigbee") == [{"use": True}] and panel.posts("/thread") == []
    assert "kopii bramki" in r.stdout and "wycofane" not in r.stdout


def test_wizard_picks_ncp_box_on_cable_for_zigbee(env):
    """Nowa instalacja z pudełkiem Thread i pudełkiem Zigbee z koordynatorem przy kablu: kreator bez pytań
    wybiera dodatek docker-compose.zigbee-ncp.yml i wskazuje pudełko jako radio Zigbee."""
    box = FakeBox(kind="zigbee-ncp", wifi="połączone")
    panel = FakePanel(env)
    try:
        env.add_port("ttyUSB0", box.path, "1a86:55d3", "USB Single Serial")
        r = run_plain(env, wizard(env), "--yes", "--thread=none", "--box-wifi=keep", extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert env.env_file()["COMPOSE_FILE"].endswith(":docker-compose.zigbee-ncp.yml")
    assert panel.posts("/zigbee") == [{"use": True}]


@pytest.fixture
def flash_marker(env):
    """Granica wgrywania. Zamiast pobierać obrazy lub używać esptool, zapisuje port i rodzaj firmware."""
    fake(env.root / "host/lib-usb-flash.sh", r'''#!/bin/bash
m2s_usb_flash() {
  M2S_USB_FLASH_PORT="$1"
  if [ -n "${FAKE_USB_PORT_AFTER_FLASH:-}" ]; then
    M2S_USB_FLASH_PORT="$FAKE_USB_PORT_AFTER_FLASH"
    mv -- "$1" "$M2S_USB_FLASH_PORT" || return 1
    mv -- "$M2S_SYSFS/class/tty/${1##*/}" "$M2S_SYSFS/class/tty/${M2S_USB_FLASH_PORT##*/}" || return 1
  fi
  printf '%s\t%s\n' "$1" "$2" > "${FAKE_LOG%/*}/flashed"
}
''')
    return env.base / "flashed"


@pytest.mark.parametrize("adopt", [True, False], ids=["przejmij", "pomiń-przejęcie"])
def test_wizard_programs_thread_box_with_optional_adoption(env, flash_marker, adopt):
    box = FakeBox(wifi="połączone", flash_marker=flash_marker)
    panel = FakePanel(env)
    port_after_flash = env.dev / "ttyACM1"
    try:
        env.add_port("ttyACM0", box.path, "1a86:55d3", "USB Single Serial")
        term = Terminal(
            env, wizard(env), f"--log={env.log}", "--iface=eth0", "--panel=local", "--password=generate",
            "--thread=box", "--zigbee=none", "--box-wifi=keep", "--box-thread=none", "--bluetooth=none",
            "--host-maintenance=off", extra={"M2S_PANEL_URL": panel.url,
                                            "FAKE_USB_PORT_AFTER_FLASH": str(port_after_flash)},
        )
        term.dialog([
            ("Czy przenosisz kopię z Matter2Supla ESP", ""),
            ("Czy przenosisz sieć Zigbee?", ""),
            ("Zaplanować wgranie thread-br", "t"),
            ("Przejąć pudełko na", "t" if adopt else "n"),
            ("E-mail konta SUPLA", ""),
            ("Zmienić te ustawienia", ""),
        ])
        term.expect("Zainstalować z tymi ustawieniami")
        assert not flash_marker.exists() and not (env.root / ".env").exists()
        assert not panel.requests and box.claim_windows == 0
        term.answer("")
        assert term.finish() == 0, term.output[-4000:]
    finally:
        panel.close()
        box.close()
    assert flash_marker.read_text().split() == [str(env.dev / "ttyACM0"), "thread-br"]
    assert not (env.dev / "ttyACM0").is_symlink() and port_after_flash.readlink() == Path(box.path)
    assert "status" in box.received and box.wifi_set is None
    assert panel.posts("/adopt") == ([{"console_fingerprint": FP, "cert_sha256": FP}] if adopt else [])


def test_wizard_final_refusal_leaves_planned_zigbee_flash_untouched(env, flash_marker):
    box = FakeBox(kind="zigbee-ncp", flash_marker=flash_marker)
    try:
        env.add_port("ttyACM0", box.path, "1a86:55d3", "USB Single Serial")
        term = Terminal(
            env, wizard(env), f"--log={env.log}", "--iface=eth0", "--panel=local", "--password=generate",
            "--thread=none", "--zigbee=ncp-usb", "--bluetooth=none", "--host-maintenance=off",
        )
        term.dialog([
            ("Czy przenosisz kopię z Matter2Supla ESP", ""),
            ("Czy przenosisz sieć Zigbee?", ""),
            ("Zaplanować wgranie zigbee-ncp", "t"),
            ("E-mail konta SUPLA", ""),
            ("Zmienić te ustawienia", ""),
        ])
        term.expect("Zainstalować z tymi ustawieniami")
        assert str(env.dev / "ttyACM0") in term.output
        term.answer("n")
        assert term.finish() == 4, term.output[-4000:]
    finally:
        box.close()
    assert not flash_marker.exists() and not (env.root / ".env").exists()


def test_wizard_yes_never_programs_unrecognized_thread_box(env, flash_marker):
    box = FakeBox(flash_marker=flash_marker)
    panel = FakePanel(env)
    try:
        env.add_port("ttyACM0", box.path, "1a86:55d3", "USB Single Serial")
        r = run_plain(env, wizard(env), f"--log={env.log}", "--yes", "--thread=box", "--zigbee=none",
                      extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not flash_marker.exists()
    assert panel.posts("/adopt") == []


def test_wizard_uses_existing_zigbee_ncp_directly_over_usb(env, flash_marker):
    box = FakeBox(kind="zigbee-ncp")
    panel = FakePanel(env)
    stable_id = "usb-Espressif_USB_JTAG-if00"
    try:
        env.add_port("ttyACM0", box.path, "303a:1001", "USB JTAG/serial debug unit", by_id=stable_id)
        r = run_plain(env, wizard(env), f"--log={env.log}", "--yes", "--thread=none", "--zigbee=ncp-usb",
                      extra={"M2S_PANEL_URL": panel.url})
    finally:
        panel.close()
        box.close()
    assert r.returncode == 0, r.stdout + r.stderr
    values = env.env_file()
    assert values["COMPOSE_FILE"].endswith(":docker-compose.zigbee-ncp-usb.yml")
    assert values["ZIGBEE_DEVICE"] == str(env.dev / "serial/by-id" / stable_id)
    assert not flash_marker.exists() and box.wifi_set is None and box.claim_windows == 0
    assert panel.posts("/adopt") == []


def test_install_ncp_usb_uses_given_port(env):
    port = env.base / "tty-c5"
    port.write_text("")
    r = run_plain(env, env.root / "host/install.sh", "--thread=box", "--zigbee=ncp-usb", f"--zigbee-device={port}", "eth0")
    assert r.returncode == 0, r.stdout + r.stderr
    values = env.env_file()
    assert values["COMPOSE_FILE"].endswith(":docker-compose.zigbee-ncp-usb.yml") and values["ZIGBEE_DEVICE"] == str(port)
    assert "Płytka Zigbee z koordynatorem" in r.stdout


# --- install.sh (pobranie) ---------------------------------------------------------------------------------------


@pytest.fixture
def origin(tmp_path):
    """Atrapa repozytorium z tagami bez kreatora, z kreatorem tekstowym i z instalatorem WWW."""
    repo = tmp_path / "origin"
    (repo / "host").mkdir(parents=True)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "host/install.sh").write_text("#!/bin/sh\n")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "0.5.1"], check=True)
    subprocess.run([*git, "tag", "v0.5.1"], check=True)
    fake(repo / "host/wizard.sh", '#!/bin/sh\necho "KREATOR $*" > "$FAKE_WIZARD"\n')
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "0.6.0"], check=True)
    subprocess.run([*git, "tag", "v0.6.0"], check=True)
    (repo / "host/web-installer.py").write_text("# kreator WWW\n")
    subprocess.run([*git, "add", "host/web-installer.py"], check=True)
    subprocess.run([*git, "commit", "-qm", "kreator WWW w main"], check=True)
    subprocess.run([*git, "tag", "v0.12.0"], check=True)
    return repo


def bootstrap_env(env: Env, origin: Path, os_id: str = "debian", osrelease: str = "6.12.0-rpi", tag: str = "v0.6.0"):
    fs = env.base / "fs"
    (fs / "etc").mkdir(parents=True, exist_ok=True)
    (fs / "etc/os-release").write_text(f'PRETTY_NAME="Test {os_id}"\nID={os_id}\n')
    (env.proc / "sys/kernel").mkdir(parents=True, exist_ok=True)
    (env.proc / "sys/kernel/osrelease").write_text(osrelease + "\n")
    fake(env.bin / "dpkg", "#!/bin/sh\necho arm64\n")
    fake(env.bin / "curl", f'#!/bin/sh\necho "curl $*" >> "$FAKE_LOG"\necho \'{{\'\necho \'  "tag_name": "{tag}",\'\necho \'}}\'\n')
    return {"M2S_REPO_URL": str(origin), "M2S_FS_ROOT": str(fs), "M2S_API_URL": "https://api.example.invalid/latest",
            "FAKE_WIZARD": str(env.base / "wizard.out")}


def test_bootstrap_clones_release_and_starts_wizard(env, origin):
    target = env.base / "opt" / "matter2supla"
    r = run_plain(env, REPO / "install.sh", f"--dir={target}", "--yes", "--iface=eth0", extra=bootstrap_env(env, origin))
    assert r.returncode == 0, r.stdout + r.stderr
    head = subprocess.run(["git", "-C", str(target), "describe", "--tags", "--exact-match"], capture_output=True, text=True)
    assert head.stdout.strip() == "v0.6.0" and "Pobrano: v0.6.0, commit" in r.stdout
    assert (env.base / "wizard.out").read_text().strip() == "KREATOR --yes --iface=eth0"
    assert not list(target.parent.glob(".matter2supla-new.*"))
    assert not (target.stat().st_mode & 0o022)


def test_bootstrap_web_requires_tty_and_compatible_version(env, origin):
    target = env.base / "opt" / "matter2supla"
    extra = bootstrap_env(env, origin)
    args = (env, REPO / "install.sh", f"--dir={target}", "--web")
    for option in ("--yes", "--update", "--panel=lan"):
        assert run_plain(*args, option, extra=extra).returncode == 2
    assert run_plain(*args, extra=extra).returncode == 3
    stable = Terminal(*args, extra=extra)
    assert stable.finish(20) == 3 and "0.12.0" in stable.output
    assert not target.exists()
    web = Terminal(*args, "--edge", extra=extra)
    assert web.finish(20) == 0, web.output
    assert (env.base / "wizard.out").read_text().strip() == "KREATOR --web"
    assert "Kontynuować?" not in web.output
    (env.base / "wizard.out").unlink()
    (target / ".env").write_text("INFRA_IF=eth0\n")
    assert Terminal(*args, extra=extra).finish(20) == 3
    assert not (env.base / "wizard.out").exists()
    assert (target / ".env").read_text() == "INFRA_IF=eth0\n"


def test_bootstrap_web_stable(env, origin):
    target = env.base / "opt" / "matter2supla"
    extra = bootstrap_env(env, origin, tag="v0.12.0")
    web = Terminal(env, REPO / "install.sh", f"--dir={target}", "--web", extra=extra)
    assert web.finish(20) == 0, web.output
    assert "Pobrano: v0.12.0, commit" in web.output
    assert (env.base / "wizard.out").read_text().strip() == "KREATOR --web"


def test_bootstrap_existing_install_is_not_clobbered(env, origin):
    target = env.base / "opt" / "matter2supla"
    extra = bootstrap_env(env, origin)
    assert run_plain(env, REPO / "install.sh", f"--dir={target}", "--yes", extra=extra).returncode == 0
    (target / ".env").write_text("INFRA_IF=eth0\n")
    (env.base / "wizard.out").unlink()
    r = run_plain(env, REPO / "install.sh", f"--dir={target}", "--yes", extra=extra)
    assert r.returncode == 0 and "już zainstalowana" in r.stdout
    assert (target / ".env").read_text() == "INFRA_IF=eth0\n" and (env.base / "wizard.out").exists()


@pytest.mark.parametrize("case", ["wsl", "fedora", "notty", "old-release"])
def test_bootstrap_refusals(env, origin, case):
    target = env.base / "opt" / "matter2supla"
    args = [f"--dir={target}", "--yes"]
    extra = bootstrap_env(env, origin,
                          os_id="fedora" if case == "fedora" else "debian",
                          osrelease="5.15.167.4-microsoft-standard-WSL2" if case == "wsl" else "6.12.0",
                          tag="v0.5.1" if case == "old-release" else "v0.6.0")
    if case == "notty":
        args = [f"--dir={target}"]
    r = run_plain(env, REPO / "install.sh", *args, extra=extra)
    assert r.returncode == 3, r.stdout + r.stderr
    expected = {"wsl": "WSL", "fedora": "nie jest obsługiwany", "notty": "terminala", "old-release": "nie ma jeszcze kreatora"}
    assert expected[case] in r.stdout + r.stderr
    assert not target.exists() and not list(target.parent.glob(".matter2supla-new.*")) if target.parent.exists() else True

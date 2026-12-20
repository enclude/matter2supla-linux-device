#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tymczasowy kreator pierwszej instalacji. Uruchom przez host/wizard.sh --web.

Proces bez uprawnień obsługuje HTTPS. Rodzic nie czyta HTTP, przyjmuje z lokalnego
gniazda tylko komunikaty JSON. Sprawdza sesję i plan, nie wykonuje poleceń klienta.
"""

from __future__ import annotations

import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import runpy
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

HOST = Path(__file__).resolve().parent
setup = SimpleNamespace(**runpy.run_path(str(HOST / "lib-web-setup.py")))
PORT = 8098
MAX_BODY = 16384
LOGIN_TTL = 900
SESSION_TTL = 1800
FLASH_TTL = 300
ASSETS = {"/": ("web-installer.html", "text/html"),
          "/web-installer.css": ("web-installer.css", "text/css"),
          "/web-installer.js": ("web-installer.js", "text/javascript")}
POST = {"/api/login", "/api/scan", "/api/install", "/api/confirm", "/api/close"}


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def error(code, message):
    return code, {"error": message}


class Installer:
    def __init__(self, interfaces, lock=None):
        self.lock_fd = lock
        self.code = f"{secrets.randbelow(10**12):012d}"
        self.token = None
        self.failed = 0
        self.blocked = 0.0
        self.deadline = time.monotonic() + LOGIN_TTL
        self.stopping = threading.Event()
        self.condition = threading.Condition()
        self.approved = None
        self.worker = None
        self.interfaces = interfaces
        self.inventory = setup.ports()
        self.state = dict(status="ready", message="", percent=0, flash=None, url="", panelReady=False,
                          interfaces=interfaces, defaultIface=interfaces[0]["name"],
                          bluetooth=(setup.SYS / "class/bluetooth/hci0").is_dir())

    def release(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    def login(self, data, now):
        if self.token or now < self.blocked:
            return error(429, "Kod został już użyty lub logowanie jest chwilowo zablokowane.")
        code = data.get("code")
        if isinstance(code, str):
            code = code.replace(" ", "").replace("-", "")
        if not isinstance(code, str) or not code.isascii() or not secrets.compare_digest(self.code, code):
            self.failed += 1
            if self.failed >= 5:
                self.blocked = now + 30
            return error(401, "Sprawdź jednorazowy kod w terminalu.")
        self.code = None
        self.token = secrets.token_urlsafe(32)
        self.deadline = now + SESSION_TTL
        return 200, {"token": self.token}

    def call(self, path, auth, data):
        if not isinstance(data, dict) or not isinstance(path, str) or not isinstance(auth, str):
            return error(400, "Niepoprawne żądanie.")
        now = time.monotonic()
        with self.condition:
            status = self.state["status"]
            if self.stopping.is_set() or (now >= self.deadline and status not in ("installing", "scanning", "flash")):
                return error(401, "Sesja instalatora wygasła.")
            if path == "/api/login":
                return self.login(data, now)
            if not self.token or not auth.isascii() or not secrets.compare_digest(auth, "Bearer " + self.token):
                return error(401, "Zaloguj się do instalatora.")
            if status == "ready":
                self.deadline = now + SESSION_TTL
            if path == "/api/state":
                return 200, dict(self.state, ports=[p for p, _ in self.inventory.values()])
            if path == "/api/confirm" and status == "flash" and self.approved is None:
                if data.get("id") != self.state["flash"]["id"] or data.get("word") not in ("", "WGRYWAJ"):
                    return error(400, "Sprawdź płytkę i wpisz WGRYWAJ albo anuluj.")
                self.approved = data["word"] == "WGRYWAJ"
                self.state.update(status="installing", flash=None,
                                  message="Wgrywam i sprawdzam firmware." if self.approved else "Anuluję wgranie.")
                self.condition.notify_all()
                return 200, {"ok": True}
            if status in ("installing", "flash", "scanning"):
                return error(409, "Poprzedni krok jest w toku.")
            if path == "/api/close" and not data:
                self.stopping.set()
                return 200, {"ok": True}
            if status == "done" or (status == "error" and not self.state["canRetry"]):
                return error(409, "Na hoście są już ustawienia bramki. Użyj zwykłego panelu.")
            try:
                if path == "/api/scan" and set(data) == {"probe"} and type(data["probe"]) is bool:
                    self.start("scanning", self.scan, data["probe"])
                elif path == "/api/install" and status == "ready":
                    selected, flash = setup.validate(data, self.interfaces, self.inventory)
                    self.start("installing", self.install, data, selected, flash)
                else:
                    return error(400, "Odśwież listę portów i sprawdź ustawienia.")
            except setup.SetupError as exc:
                return error(400, str(exc))
            return 200, {"ok": True}

    def start(self, status, job, *args):
        self.state.update(status=status, message="Sprawdzam sprzęt.", flash=None, percent=2)
        self.worker = threading.Thread(target=self.run, args=(job, *args))
        self.worker.start()

    def run(self, job, *args):
        try:
            job(*args)
            return
        except setup.SetupError as exc:
            message = str(exc)
        except Exception as exc:
            # Nie wypisuj wartości formularza ani parametrów procesów w diagnostyce.
            print("Błąd instalatora WWW:", type(exc).__name__, file=sys.stderr)
            message = "Instalacja przerwana. Sprawdź połączenie z płytkami i dziennik instalacji na hoście."
        with self.condition:
            self.deadline = time.monotonic() + SESSION_TTL
            try:
                setup.fresh()
                can_retry = True
            except setup.SetupError:
                can_retry = False
                self.release()
            self.state.update(status="error", flash=None, message=message, canRetry=can_retry)

    def scan(self, probe):
        setup.fresh()
        inventory = setup.ports(probe)
        with self.condition:
            self.inventory = inventory
            self.deadline = time.monotonic() + SESSION_TTL
            self.state.update(status="ready", message="", percent=0, canRetry=False)

    def progress(self, percent, message):
        with self.condition:
            self.state.update(percent=max(percent, self.state["percent"]), message=message)

    def confirm(self, info):
        with self.condition:
            self.approved = None
            self.state.update(status="flash", message="Potwierdź wgranie na tę płytkę.",
                              flash=dict(info, id=secrets.token_urlsafe(16)))
            self.condition.wait_for(lambda: self.approved is not None or self.stopping.is_set(), FLASH_TTL)
            self.state.update(status="installing", flash=None)
            return self.approved is True and not self.stopping.is_set()

    def install(self, data, selected, flash):
        ready = setup.install(data, selected, flash, self.progress, self.confirm)
        with self.condition:
            # Import w docelowym panelu musi już móc przejąć logs/host.lock.
            self.release()
            self.state.update(status="done", message="Instalacja zakończona.", percent=100,
                              url=setup.destination(data, self.interfaces), panelReady=ready)
            self.deadline = time.monotonic() + 600

    def serve(self, control):
        control.settimeout(0.5)
        while not self.stopping.is_set():
            if time.monotonic() >= self.deadline and self.state["status"] in ("ready", "done", "error"):
                break
            try:
                packet = control.recv(65536)
            except socket.timeout:
                continue
            if not packet:
                break
            try:
                request = json.loads(packet)
                if not isinstance(request, list) or len(request) != 3:
                    raise ValueError()
                result = self.call(*request)
                reply = encode(result)
            except (TypeError, ValueError, RecursionError):
                reply = encode(error(400, "Niepoprawne dane."))
            if len(reply) > 65535:
                reply = encode(error(413, "Zbyt dużo urządzeń. Podłącz tylko potrzebne radia."))
            control.sendall(reply)
            if self.stopping.is_set():
                # Po /close proces HTTPS musi zdążyć przekazać odpowiedź do przeglądarki.
                control.settimeout(3)
                try:
                    control.recv(16)
                except socket.timeout:
                    pass

    def stop(self):
        self.stopping.set()
        with self.condition:
            self.condition.notify_all()
        if self.worker:
            self.worker.join()
        self.release()


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_error(self, code, *args):
        self.respond(code, encode({"error": "Niepoprawne żądanie."}))

    def respond(self, code, body, mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def dispatch(self):
        if (self.headers.get_all("Host") != [self.server.authority]
                or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")):
            return self.send_error(403)
        if self.command == "GET" and self.path in self.server.assets:
            return self.respond(200, *self.server.assets[self.path])
        data = {}
        if self.command == "POST" and self.path in POST:
            if self.headers.get_all("Origin") != ["https://" + self.server.authority]:
                return self.send_error(403)
            length = self.headers.get("Content-Length", "")
            if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                    or self.headers.get_all("Content-Length") != [length] or not re.fullmatch("[0-9]{1,5}", length)
                    or int(length) > MAX_BODY):
                return self.send_error(400)
            try:
                raw = self.rfile.read(int(length))
                if len(raw) != int(length):
                    raise ValueError()
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                return self.send_error(400)
        elif self.command != "GET" or self.path != "/api/state":
            return self.send_error(404)
        try:
            auth = self.headers.get("Authorization", "")
            if len(auth) > 160 or not isinstance(data, dict):
                return self.send_error(400)
            packet = encode([self.path, auth, data])
            with self.server.control_lock:
                self.server.control.sendall(packet)
                result = self.server.control.recv(65536)
                code, reply = json.loads(result)
                if self.path == "/api/close" and code == 200:
                    self.respond(code, encode(reply))
                    self.wfile.flush()
                    self.server.control.sendall(b"closed")
                    return
            self.respond(code, encode(reply))
        except (ValueError, RecursionError):
            self.send_error(400)

    do_GET = do_POST = dispatch


class Server(ThreadingHTTPServer):
    def __init__(self, address, context, control, port=PORT):
        self.control = control
        self.control_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(16)
        self.assets = {url: ((HOST / filename).read_bytes(), mime) for url, (filename, mime) in ASSETS.items()}
        self.context = context
        super().__init__((address, port), WebHandler)
        self.authority = f"{address}:{self.server_port}"

    def get_request(self):
        conn, peer = super().get_request()
        conn.settimeout(8)
        return self.context.wrap_socket(conn, server_side=True, do_handshake_on_connect=False), peer

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            super().process_request(request, client_address)
        else:
            request.close()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, *_):
        # Żądania HTTPS ani błędy zawierające dane użytkownika nie trafiają do dziennika.
        pass


def tls(address):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(prefix="m2s-setup-") as work:
        cert, key = Path(work) / "cert.pem", Path(work) / "key.pem"
        subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-days", "1",
                        "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-subj", "/CN=Matter2Supla", "-addext", "subjectAltName=IP:" + address,
                        "-keyout", key, "-out", cert], check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest().upper()
        ctx.load_cert_chain(cert, key)
    return ctx, fingerprint


def isolate(control, listener, parent_pid):
    """Proces HTTPS nie dziedziczy terminala, blokady hosta ani uprawnień."""
    os.setsid()
    os.chdir("/")
    os.environ.clear()
    keep = {control.fileno(), listener.fileno()}
    for fd in os.listdir("/proc/self/fd"):
        if fd.isdigit() and int(fd) not in keep:
            try:
                os.close(int(fd))
            except OSError:
                pass
    null = os.open("/dev/null", os.O_RDWR)
    for fd in range(3):
        os.dup2(null, fd)
    libc = ctypes.CDLL(None, use_errno=True)
    user = pwd.getpwnam("nobody")
    if os.getuid() == 0:
        if not user.pw_uid or not user.pw_gid:
            raise OSError("brak konta bez uprawnień")
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    # Linux: PR_SET_NO_NEW_PRIVS, PR_SET_DUMPABLE, PR_SET_PDEATHSIG. Zmiana
    # uid kasuje sygnał śmierci rodzica, dlatego ustaw go po zrzuceniu uprawnień.
    if (os.geteuid() == 0 or libc.prctl(38, 1, 0, 0, 0) or libc.prctl(4, 0, 0, 0, 0)
            or libc.prctl(1, signal.SIGTERM, 0, 0, 0) or os.getppid() != parent_pid):
        raise OSError("nie udało się ograniczyć uprawnień procesu HTTPS")


def serve(address, terminal, lock, port=PORT):
    setup.fresh()
    ctx, fingerprint = tls(address)
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    server = Server(address, ctx, child, port)
    parent_pid = os.getpid()
    pid = os.fork()
    if not pid:
        try:
            parent.close()
            isolate(child, server, parent_pid)
            child.sendall(b"ready")
            server.serve_forever()
        finally:
            os._exit(1)
    child.close()
    server.server_close()
    app = None
    try:
        parent.settimeout(10)
        if parent.recv(16) != b"ready":
            raise setup.SetupError("Nie udało się uruchomić instalatora bez uprawnień.")
        app = Installer(setup.interfaces(), lock)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, lambda *_: app.stopping.set())
        print(f"\nOtwórz w przeglądarce https://{server.authority}/", file=terminal)
        if address == "127.0.0.1":
            print("Z innego komputera połącz się tunelem SSH z przekazaniem portu 8098 na 127.0.0.1:8098.", file=terminal)
        print("Sprawdź odcisk tymczasowego certyfikatu SHA-256 przed zaakceptowaniem go.", file=terminal)
        print(fingerprint, file=terminal)
        print("Jednorazowy kod (15 minut): " + " ".join(app.code[i:i + 4] for i in range(0, 12, 4)), file=terminal)
        print("Zostaw ten terminal otwarty do końca instalacji.\n", file=terminal, flush=True)
        app.serve(parent)
    finally:
        if app:
            app.stop()
        parent.close()
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


def main():
    if os.geteuid() != 0 or "M2S_HOST_LOCK_FD" not in os.environ:
        raise setup.SetupError("Uruchom przez sudo ./host/wizard.sh --web.")
    address = next((row["address"] for row in setup.interfaces()
                    if ipaddress.IPv4Address(row["address"]).is_private), "127.0.0.1")
    with open("/dev/tty", "w", encoding="utf-8") as terminal:
        serve(address, terminal, int(os.environ["M2S_HOST_LOCK_FD"]))
        print("Instalator WWW zakończył pracę.", file=terminal)


if __name__ == "__main__":
    try:
        main()
    except setup.SetupError as exc:
        sys.exit(str(exc))
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Nie udało się uruchomić kreatora WWW ({type(exc).__name__}). Sprawdź adres LAN, port 8098 i openssl.")

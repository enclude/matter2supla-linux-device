#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pomocnik host/wizard.sh i host/radio-box.sh: porty szeregowe USB, konsola pudełka radiowego przy kablu
i panel łącznika na tym hoście. Tylko biblioteka standardowa (uruchamiany jako `python3 -I -S`, także przed
instalacją pakietów). Wynik: wiersze `klucz=wartość` (wartości bez znaków sterujących) albo dla `scan`
wiersze pól rozdzielonych tabulatorem. Komunikaty dla człowieka - na standardowe wyjście błędów.

Polecenia:
  scan                      porty USB: port, ścieżka stała, VID:PID, produkt, rodzaj (esp/zigbee-znp/zigbee-ezsp/other), zajęty
  probe PORT                konsola pudełka (115200): firmware, id, Wi-Fi, właściciel, odcisk certyfikatu TLS
  wifi PORT                 standardowe wejście: nazwa sieci, hasło (dwa wiersze); polecenie `wifi` w konsoli
  claim-window PORT         `claim-window` w konsoli (pudełko bez właściciela), potem jak probe
  rcp PORT                  zapytanie Spinel o wersję (firmware ot_rcp, 460800 bodów)
  panel-wait URL            standardowe wejście: hasło panelu; czeka, aż panel odpowie
  panel-box URL ID          jak wyżej; czeka, aż łącznik zobaczy pudełko w sieci (mDNS)
  panel-adopt URL ID ODCISK przejęcie z odciskiem odczytanym kablem (odmowa, gdy łącznik widzi inny certyfikat)
  panel-thread URL ID TRYB  radio Thread na pudełku: new (nowa sieć) albo move (sieć z dongla USB)
  panel-zigbee URL ID       pudełko jako radio Zigbee bramki

Port szeregowy jest otwierany bez resetu płytki: DTR i RTS wyłączane od razu po otwarciu (jak pyserial
z dtr/rts=False przed open), bez HUPCL - zwykłe otwarcie z układem auto-resetu (CH340, CH343, USB-JTAG)
wprowadza ESP w tryb programowania. Port zajęty przez inny proces (np. otbr) nie jest otwierany.

Hasło sieci Wi-Fi i hasło panelu przychodzą wyłącznie przez standardowe wejście (nigdy w argumentach,
widocznych w /proc/*/cmdline) i nie są wypisywane. Panel: tylko adres tego hosta (sprawdzane przed
wysłaniem hasła), bez pośredników z http_proxy i bez przekierowań.

Kody wyjścia: 0 dobrze, 1 błąd, 2 złe użycie, 3 brak odpowiedzi pudełka / inny firmware, 4 złe hasło panelu,
5 inny certyfikat w sieci niż odczytany kablem (odmowa przejęcia), 6 panel wymaga potwierdzenia w przeglądarce.
"""

from __future__ import annotations

import base64
import errno
import fcntl
import json
import os
import re
import select
import socket
import ssl
import struct
import sys
import termios
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

SYSFS = os.environ.get("M2S_SYSFS", "/sys")
DEV = os.environ.get("M2S_DEV", "/dev")
PROC = os.environ.get("M2S_PROC", "/proc")
CONSOLE_BAUD = 115200
RCP_BAUD = 460800
TIMEOUT_SCALE = float(os.environ.get("M2S_BOX_TIMEOUT_SCALE", "1"))   # testy skracają oczekiwanie

ESP_BRIDGES = {"1a86:7523", "1a86:55d3", "1a86:55d4", "303a:1001", "10c4:ea60", "0403:6001", "0403:6010", "0403:6015"}
SAFE_VALUE = re.compile(r"[^A-Za-z0-9 ._:/@+=,()\[\]-]")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def safe(value: object, limit: int = 120) -> str:
    return SAFE_VALUE.sub("?", str(value))[:limit]


def printable(value: object, limit: int = 300) -> str:
    """Komunikat na terminal: polskie litery zostają, znaki sterujące (np. sekwencje terminala) nie."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(value))[:limit]


def emit(**fields: object) -> None:
    for key, value in fields.items():
        if value is None:
            value = ""
        if isinstance(value, bool):
            value = "1" if value else "0"
        print(f"{key}={safe(value)}")


# --- porty szeregowe ------------------------------------------------------------------------------------


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(256).strip()
    except OSError:
        return ""


def usb_info(tty: str) -> dict[str, str]:
    """VID, PID, produkt i ścieżka USB portu z sysfs (pierwszy przodek z idVendor)."""
    path = os.path.realpath(os.path.join(SYSFS, "class", "tty", tty, "device"))
    for _ in range(8):
        if os.path.exists(os.path.join(path, "idVendor")):
            return {"vid": _read(os.path.join(path, "idVendor")).lower(), "pid": _read(os.path.join(path, "idProduct")).lower(),
                    "product": _read(os.path.join(path, "product")), "manufacturer": _read(os.path.join(path, "manufacturer")),
                    "serial": _read(os.path.join(path, "serial"))}
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return {}


def classify(usb: str, product: str) -> str:
    text = product.lower()
    if "zigbee" in text or "sonoff" in text or "zbdongle" in text:
        if "v2" in text or "dongle-e" in text or usb == "1a86:55d4":
            return "zigbee-ezsp"
        return "zigbee-znp"
    return "esp" if usb in ESP_BRIDGES else "other"


def stable_paths(dev: str) -> tuple[str, str]:
    """Stałe nazwy portu z udev: /dev/serial/by-id/... i /dev/serial/by-path/... (puste, gdy ich nie ma)."""
    found = {"by-id": "", "by-path": ""}
    real = os.path.realpath(dev)
    for kind in found:
        folder = os.path.join(DEV, "serial", kind)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            link = os.path.join(folder, name)
            if os.path.realpath(link) == real:
                found[kind] = link
                break
    return found["by-id"], found["by-path"]


def busy(dev: str) -> bool:
    """Czy port ma otwarty inny proces (np. otbr albo serwer Ziggurat) - wtedy go nie dotykamy."""
    real = os.path.realpath(dev)
    try:
        pids = [p for p in os.listdir(PROC) if p.isdigit()]
    except OSError:
        return False
    me = str(os.getpid())
    for pid in pids:
        if pid == me:
            continue
        fd_dir = os.path.join(PROC, pid, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(os.path.join(fd_dir, fd)) == real:
                    return True
            except OSError:
                continue
    return False


def scan() -> int:
    try:
        ttys = sorted(t for t in os.listdir(os.path.join(SYSFS, "class", "tty")) if re.fullmatch(r"tty(USB|ACM)\d+", t))
    except OSError:
        ttys = []
    rows = []
    for tty in ttys:
        info = usb_info(tty)
        usb = f"{info.get('vid', '')}:{info.get('pid', '')}" if info else ""
        product = " ".join(x for x in (info.get("manufacturer", ""), info.get("product", "")) if x)
        dev = os.path.join(DEV, tty)
        by_id, by_path = stable_paths(dev)
        rows.append([dev, by_id, by_path, usb, product, classify(usb, product), "1" if busy(dev) else "0"])
    # Ścieżka stała do zapisu w .env: by-id, chyba że ten sam mostek ma kilka portów (płytki bez numeru
    # seryjnego, np. CH340, dostają w by-id jedną wspólną nazwę) - wtedy by-path (gniazdo USB).
    for row in rows:
        same = sum(1 for other in rows if other[3] == row[3])
        stable = row[1] if row[1] and same == 1 else (row[2] or row[1])
        print("\t".join(safe(x, 200) for x in (row[0], stable, row[3], row[4] or "-", row[5], row[6])))
    return 0


class Port:
    """Port szeregowy bez resetu płytki (DTR/RTS wyłączone, bez HUPCL), surowy tryb, wyłączny dostęp."""

    def __init__(self, path: str, baud: int) -> None:
        if busy(path):
            raise OSError(errno.EBUSY, f"port {path} jest używany przez inny proces (np. otbr) - nie otwieram")
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            self._lines_off()
            with _suppress():
                fcntl.ioctl(self.fd, termios.TIOCEXCL)
            attrs = termios.tcgetattr(self.fd)
            speed = {CONSOLE_BAUD: termios.B115200, RCP_BAUD: termios.B460800}[baud]
            cflag = attrs[2] & ~(termios.CSIZE | termios.PARENB | termios.CSTOPB | termios.HUPCL | getattr(termios, "CRTSCTS", 0))
            cc = list(attrs[6])
            cc[termios.VMIN], cc[termios.VTIME] = 0, 0
            termios.tcsetattr(self.fd, termios.TCSANOW,
                              [0, 0, cflag | termios.CS8 | termios.CREAD | termios.CLOCAL, 0, speed, speed, cc])
            self._lines_off()
            termios.tcflush(self.fd, termios.TCIFLUSH)
        except Exception:
            os.close(self.fd)
            raise
        self.buffer = b""

    def _lines_off(self) -> None:
        with _suppress():   # pty (testy) i porty bez linii modemu tego nie obsługują
            fcntl.ioctl(self.fd, termios.TIOCMBIC, struct.pack("I", termios.TIOCM_DTR | termios.TIOCM_RTS))

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        deadline = time.monotonic() + 5
        while view:
            try:
                sent = os.write(self.fd, view)
                view = view[sent:]
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise OSError(errno.ETIMEDOUT, "zapis do portu nie postępuje") from None
                select.select([], [self.fd], [], 0.2)

    def read(self, timeout: float) -> bytes:
        ready, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
        if not ready:
            return b""
        try:
            return os.read(self.fd, 4096)
        except BlockingIOError:
            return b""
        except OSError as err:
            if err.errno == errno.EIO:   # pty bez drugiej strony
                return b""
            raise

    def lines(self, timeout: float):
        """Kolejne wiersze (bez sekwencji ANSI) do upływu czasu."""
        deadline = time.monotonic() + timeout * TIMEOUT_SCALE
        while True:
            while b"\n" in self.buffer:
                raw, self.buffer = self.buffer.split(b"\n", 1)
                yield ANSI.sub("", raw.decode("utf-8", errors="replace")).strip("\r ")
            left = deadline - time.monotonic()
            if left <= 0:
                return
            self.buffer += self.read(min(left, 0.25))

    def close(self) -> None:
        with _suppress():
            fcntl.ioctl(self.fd, termios.TIOCNXCL)
        os.close(self.fd)


class _suppress:
    def __enter__(self) -> None:
        return None

    def __exit__(self, kind, value, tb) -> bool:
        return kind is not None and issubclass(kind, OSError)


FIRST = re.compile(r"Matter2Supla (Thread BR|Zigbee RCP) (\S+) \((\S+)\), id ([0-9a-f]{12}), (\S+?)\.local")
WIFI = re.compile(r"^Wi-Fi: (nieustawione|połączone|brak połączenia)\s*([0-9.]*)")
OWNER = re.compile(r"^Właściciel: (tak|brak), okno przejęcia: (-?\d+) s")
THREAD = re.compile(r"^Thread: rola (\S+), sieć (.*), kanał (\d+)")
CERT = re.compile(r"^Certyfikat TLS \(SHA-256\): ((?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2})\s*$")


def read_status(port: Port, timeout: float = 4.0) -> dict[str, object] | None:
    port.write(b"\r\n")
    time.sleep(0.1)
    port.write(b"status\r\n")
    found: dict[str, object] = {}
    for line in port.lines(timeout):
        if (m := FIRST.search(line)):
            found = {"firmware": "thread-br" if m.group(1) == "Thread BR" else "zigbee-rcp", "version": m.group(2),
                     "chip": m.group(3), "id": m.group(4), "hostname": m.group(5)}
        elif not found:
            continue
        elif (m := WIFI.match(line)):
            state = {"nieustawione": "unset", "połączone": "connected"}.get(m.group(1), "disconnected")
            ip = m.group(2) if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", m.group(2) or "") and m.group(2) != "0.0.0.0" else ""
            found.update(wifi=state, ip=ip)
        elif (m := OWNER.match(line)):
            found.update(claimed=m.group(1) == "tak", window=max(0, int(m.group(2))))
        elif (m := THREAD.match(line)):
            found.update(role=m.group(1), network=m.group(2) != "(brak)")
        elif (m := CERT.match(line)):
            found["fingerprint"] = m.group(1).replace(":", "").lower()
        elif line.startswith("Certyfikat TLS:"):
            found["fingerprint"] = ""
            found["https"] = False
            break
        elif line.startswith("API HTTPS:"):
            found["https"] = "działa" in line
            break
    return found or None


def print_status(found: dict[str, object]) -> None:
    emit(firmware=found.get("firmware"), version=found.get("version"), chip=found.get("chip"), id=found.get("id"),
         hostname=found.get("hostname"), wifi=found.get("wifi", "unknown"), ip=found.get("ip"),
         claimed=bool(found.get("claimed")), window=found.get("window", 0), network=bool(found.get("network")),
         role=found.get("role"), fingerprint=found.get("fingerprint"), https=bool(found.get("https")))


def probe(path: str, before: bytes = b"") -> int:
    port = Port(path, CONSOLE_BAUD)
    try:
        if before:
            port.write(before)
            for _ in port.lines(1.5):
                pass
        found = read_status(port)
    finally:
        port.close()
    if not found:
        say(f"{path}: brak odpowiedzi konsoli pudełka radiowego (inny firmware albo płytka bez firmware)")
        return 3
    print_status(found)
    return 0


def wifi_line(ssid: str, password: str) -> bytes:
    def quote(text: str) -> str:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    if not ssid or len(ssid.encode()) > 32:
        raise ValueError("nazwa sieci Wi-Fi: 1-32 bajty")
    if password and not 8 <= len(password.encode()) <= 64:
        raise ValueError("hasło Wi-Fi: 8-64 znaki (albo puste dla sieci otwartej)")
    if any(ord(c) < 32 or ord(c) == 127 for c in ssid + password):
        raise ValueError("nazwa albo hasło sieci zawiera znaki sterujące")
    line = ("wifi " + quote(ssid) + (" " + quote(password) if password else "")).encode()
    if len(line) > 250:
        raise ValueError("nazwa i hasło sieci są za długie dla konsoli pudełka")
    return line + b"\r\n"


def wifi(path: str) -> int:
    ssid = sys.stdin.readline().rstrip("\r\n")
    password = sys.stdin.readline().rstrip("\r\n")
    try:
        line = wifi_line(ssid, password)
    except ValueError as err:
        say(f"Błąd: {err}")
        return 2
    port = Port(path, CONSOLE_BAUD)
    try:
        if read_status(port) is None:
            say(f"{path}: to nie jest pudełko radiowe - nie wysyłam danych sieci")
            return 3
        port.write(b"\r\n")
        port.write(line)
        del line, password
        result = "timeout"
        for text in port.lines(45):
            if "Wi-Fi połączone i zapisane" in text:
                result = "ok"
                break
            if "Nie udało się połączyć" in text:
                result = "fail"
                break
            if text.startswith("Użycie: wifi") or text.startswith("Niezamknięty cudzysłów"):
                result = "rejected"
                break
        emit(result=result)
        found = read_status(port) if result == "ok" else None
    finally:
        port.close()
    if found:
        print_status(found)
    return 0 if result == "ok" else 1


def claim_window(path: str) -> int:
    return probe(path, before=b"\r\nclaim-window\r\n")


# --- Spinel (ot_rcp) ------------------------------------------------------------------------------------


def _fcs(data: bytes) -> int:
    fcs = 0xFFFF
    for byte in data:
        fcs ^= byte
        for _ in range(8):
            fcs = (fcs >> 1) ^ 0x8408 if fcs & 1 else fcs >> 1
    return fcs ^ 0xFFFF


def hdlc(payload: bytes) -> bytes:
    body = payload + struct.pack("<H", _fcs(payload))
    out = bytearray(b"\x7e")
    for byte in body:
        if byte in (0x7E, 0x7D, 0x11, 0x13, 0xF8):
            out += bytes((0x7D, byte ^ 0x20))
        else:
            out.append(byte)
    return bytes(out + b"\x7e")


def unhdlc(frame: bytes) -> bytes | None:
    out = bytearray()
    escape = False
    for byte in frame:
        if escape:
            out.append(byte ^ 0x20)
            escape = False
        elif byte == 0x7D:
            escape = True
        else:
            out.append(byte)
    if len(out) < 3 or _fcs(bytes(out[:-2])) != struct.unpack("<H", out[-2:])[0]:
        return None
    return bytes(out[:-2])


def rcp(path: str) -> int:
    """PROP_VALUE_GET(NCP_VERSION) - odpowiedź PROP_VALUE_IS z tekstem wersji = firmware ot_rcp."""
    port = Port(path, RCP_BAUD)
    try:
        port.write(hdlc(bytes((0x81, 0x02, 0x02))))
        data = b""
        deadline = time.monotonic() + 2 * TIMEOUT_SCALE
        while time.monotonic() < deadline:
            data += port.read(0.25)
            for chunk in data.split(b"\x7e"):
                payload = unhdlc(chunk) if chunk else None
                if payload and len(payload) > 3 and payload[1] == 0x06 and payload[2] == 0x02:
                    emit(rcp=payload[3:].split(b"\0")[0].decode("ascii", errors="replace"))
                    return 0
    finally:
        port.close()
    say(f"{path}: brak odpowiedzi Spinel (to nie jest ot_rcp przy 460800 bodów)")
    return 3


# --- panel łącznika -------------------------------------------------------------------------------------


class PanelError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):   # hasło nie idzie pod żaden inny adres
        return None


def ensure_local(host: str) -> None:
    """Adres panelu musi należeć do tego hosta: ruch do własnego adresu nie opuszcza jądra, więc hasło
    (i HTTPS bez sprawdzania certyfikatu - panel ma certyfikat własnego urzędu bramki) nie trafia do sieci."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as err:
        raise PanelError(f"nieznany adres panelu {safe(host)}: {err}") from None
    for family, kind, proto, _, address in infos:
        with socket.socket(family, kind, proto) as sock:
            try:
                sock.bind((address[0], 0) if family == socket.AF_INET else (address[0], 0, 0, address[3]))
            except OSError:
                raise PanelError(f"adres panelu {safe(host)} nie należy do tego hosta - nie wysyłam hasła") from None


class Panel:
    def __init__(self, url: str, password: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise PanelError(f"zły adres panelu: {safe(url)}", 2)
        ensure_local(parts.hostname)
        self.url = url.rstrip("/")
        handlers: list[urllib.request.BaseHandler] = [urllib.request.ProxyHandler({}), _NoRedirect()]
        if parts.scheme == "https":
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self.opener = urllib.request.build_opener(*handlers)
        self.auth = "Basic " + base64.b64encode((":" + password).encode()).decode()

    def call(self, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, method="GET" if body is None else "POST")
        request.add_header("Authorization", self.auth)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=timeout) as response:
                status, raw = response.status, response.read(4 << 20)
        except urllib.error.HTTPError as err:
            status, raw = err.code, err.read(1 << 20)
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            parsed = {}
        if status == 401:
            raise PanelError("panel odrzucił hasło (M2S_WEB_PASSWORD w .env albo hasło ustawione w panelu)", 4)
        if status == 429:
            raise PanelError("panel wstrzymał logowanie po nieudanych próbach - spróbuj za kilka minut", 4)
        return status, parsed if isinstance(parsed, dict) else {}

    def wait_up(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout * TIMEOUT_SCALE
        last = ""
        while True:
            try:
                status, _ = self.call("/api/state", timeout=10)
                if status == 200:
                    return
                last = f"HTTP {status}"
            except PanelError:
                raise
            except (OSError, urllib.error.URLError) as err:
                last = str(getattr(err, "reason", err))
            if time.monotonic() > deadline:
                raise PanelError(f"panel nie odpowiada ({safe(last)})")
            time.sleep(2 * TIMEOUT_SCALE)

    def box(self, box_id: str, timeout: float) -> dict:
        deadline = time.monotonic() + timeout * TIMEOUT_SCALE
        while True:
            status, data = self.call("/api/radios")
            if status != 200:
                raise PanelError(f"panel: /api/radios HTTP {status}")
            for item in data.get("boxes") or []:
                if isinstance(item, dict) and item.get("id") == box_id and (item.get("address") or item.get("ours")):
                    return item
            if time.monotonic() > deadline:
                raise PanelError("łącznik nie widzi pudełka w sieci (mDNS) - sprawdź, czy pudełko jest w tej samej sieci "
                                 "lokalnej co serwer i czy router nie izoluje klientów Wi-Fi")
            time.sleep(3 * TIMEOUT_SCALE)

    def job(self, box_id: str, timeout: float) -> str:
        deadline = time.monotonic() + timeout * TIMEOUT_SCALE
        while True:
            _, data = self.call("/api/radios")
            job = data.get("job") or {}
            if job.get("box") == box_id and not job.get("running"):
                if job.get("error"):
                    raise PanelError(str(job["error"]))
                return str(job.get("message") or "gotowe")
            if time.monotonic() > deadline:
                raise PanelError("przełączanie radia Thread trwa za długo - sprawdź zakładkę Radia w panelu")
            time.sleep(3 * TIMEOUT_SCALE)


def fingerprint(value: str) -> str:
    text = re.sub(r"[\s:]", "", value or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        raise PanelError("niepoprawny odcisk certyfikatu (oczekiwano 64 cyfr szesnastkowych)", 2)
    return text


def panel_main(command: str, args: list[str]) -> int:
    password = sys.stdin.readline().rstrip("\r\n")
    if not password:
        raise PanelError("brak hasła panelu", 4)
    panel = Panel(args[0], password)
    if command == "panel-wait":
        panel.wait_up(float(os.environ.get("M2S_PANEL_WAIT", "240")))
        emit(panel="ok")
        return 0
    box_id = args[1]
    if not re.fullmatch(r"[0-9a-f]{12}", box_id):
        raise PanelError("niepoprawny identyfikator pudełka", 2)
    if command == "panel-box":
        item = panel.box(box_id, float(os.environ.get("M2S_BOX_WAIT", "180")))
        emit(address=item.get("address"), ours=bool(item.get("ours")), claimed=bool(item.get("claimed")),
             kind=item.get("kind"), cert=re.sub(r"[^0-9a-f]", "", str(item.get("cert_sha256") or "").lower()),
             repin=bool(item.get("repin_required")), thread_radio=bool(item.get("thread_radio")),
             zigbee_radio=bool(item.get("zigbee_radio")))
        return 0
    if command == "panel-adopt":
        cable = fingerprint(args[2])
        item = panel.box(box_id, float(os.environ.get("M2S_BOX_WAIT", "180")))
        if item.get("ours"):
            emit(adopted="already")
            return 0
        seen = str(item.get("cert_sha256") or "")
        if seen and fingerprint(seen) != cable:
            raise PanelError("pod adresem pudełka w sieci odpowiada urządzenie z INNYM certyfikatem niż odczytany kablem "
                             "z konsoli pudełka - nie przejmuję (podszycie się w sieci lokalnej albo inne pudełko z tym "
                             "samym identyfikatorem)", 5)
        body = {"console_fingerprint": cable}
        if seen:
            body["cert_sha256"] = cable
        status, data = panel.call(f"/api/radios/{box_id}/adopt", body, timeout=90)
        if status != 200:
            raise PanelError(str(data.get("error") or f"HTTP {status}"), 5 if "certyfikat" in str(data.get("error")) else 1)
        say(str(data.get("message") or "przejęte"))
        emit(adopted="ok")
        return 0
    if command == "panel-thread":
        mode = args[2]
        if mode not in ("new", "move", "saved", "box"):
            raise PanelError("tryb: new, move, saved albo box", 2)
        body: dict[str, object] = {"mode": mode}
        if len(args) > 3 and args[3]:
            body["channel"] = int(args[3])
        status, data = panel.call(f"/api/radios/{box_id}/thread", body, timeout=60)
        if status == 409 and data.get("confirm"):
            raise PanelError(str(data.get("error")) + " - dokończ w panelu (zakładka Radia), który poprosi o potwierdzenie", 6)
        if status != 200:
            raise PanelError(str(data.get("error") or f"HTTP {status}"))
        say(panel.job(box_id, float(os.environ.get("M2S_THREAD_WAIT", "420"))))
        emit(thread="ok")
        return 0
    if command == "panel-zigbee":
        status, data = panel.call(f"/api/radios/{box_id}/zigbee", {"use": True})
        if status != 200:
            raise PanelError(str(data.get("error") or f"HTTP {status}"))
        say(str(data.get("message") or "gotowe"))
        emit(zigbee="ok")
        return 0
    raise PanelError(f"nieznane polecenie {command}", 2)


USAGE = {"scan": 0, "probe": 1, "wifi": 1, "claim-window": 1, "rcp": 1, "panel-wait": 1, "panel-box": 2,
         "panel-adopt": 3, "panel-thread": 3, "panel-zigbee": 2}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in USAGE or len(argv) - 1 < USAGE[argv[0]]:
        say(__doc__ or "")
        return 2
    command, args = argv[0], argv[1:]
    try:
        if command == "scan":
            return scan()
        if command.startswith("panel-"):
            return panel_main(command, args)
        return {"probe": probe, "wifi": wifi, "claim-window": claim_window, "rcp": rcp}[command](args[0])
    except PanelError as err:
        say(f"Błąd: {err}")
        return err.code
    except (OSError, ValueError, KeyError) as err:
        say(f"Błąd: {printable(err)}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

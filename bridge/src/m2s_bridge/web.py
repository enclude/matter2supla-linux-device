# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Panel WWW: stan, parowanie, lista kanałów. Domyślnie tylko na 127.0.0.1."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import time
from importlib import resources
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from aiohttp import web

from . import dev_report, dtsu, logs, midea
from .ble_phone import HEARTBEAT_SEC, BlePhoneRelay, PairingCodeError, ble_url, parse_pairing_code
from . import esp_upload
from . import gateway_update as gu
from . import maintenance as mt
from .config import ConfigError, WebConfig, ieee_of, is_zigbee
from .manager import Manager, ManagerError
from .panel_listener import KEEPALIVE_TIMEOUT, PanelListener, address_key
from . import qr as qr_codes
from .qr import QrError, decode_matter_qr
from .radios import ConfirmRequired, RadioError
from .tls import PanelTls, TlsError, TlsSettings
from .zigbee_model import ZigbeeError, z2m_names
from .zigbee_zip import MAX_Z2M_ZIP, read_z2m_zip

log = logging.getLogger(__name__)

Z2M_ZIP_PATH = "/api/zigbee/setup/zip"
SESSION_COOKIE = "m2s_session"
SESSION_TTL_SEC = 180 * 24 * 3600
SESSION_RENEW_SEC = 24 * 3600  # ważność przedłużana przy wejściu do panelu, nie częściej niż raz na dobę
SESSION_FILE_NAME = "web-sessions.json"
MAX_SESSIONS = 200
BACKUP_NAME = mt.BACKUP_NAME   # m2s-backup, m2s-manual, m2s-reset (przed resetem), m2s-upload (wysłane z przeglądarki)
# Kopia ręczna: panel zostawia zlecenie w pliku, a wykonuje je host (jednostka systemd .path z
# host/install-backup-timer.sh). Łącznik nie ma dostępu do Dockera ani do katalogu data/.
BACKUP_REQUEST_NAME = "backup-request"
BACKUP_RESULT_NAME = "backup-result"
BACKUP_STALE_SEC = 120      # po tym czasie uznajemy, że host nie obsługuje zleceń
BACKUP_MIN_GAP_SEC = 600    # odstęp między zleceniami kopii ręcznej (kopia zatrzymuje na chwilę kontroler);
                            # host/backup.sh pilnuje tego samego sam (M2S_MANUAL_GAP_MIN)
BACKUP_STATUS_NAME = "backup-status"   # host/backup.sh: „<nazwa kopii> <liczba pominiętych elementów>”
MANUAL_BACKUP_DAYS = 3
MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # zdjęcie kodu QR z telefonu, plik firmware pudełka radiowego
RADIO_OTA_PATH = re.compile(r"/api/radios/[0-9a-f]{12}/ota")
ZIGBEE_OTA_FILE_PATH = re.compile(r"/api/device-updates/[0-9]{1,20}/file")
ZIGBEE_OTA_FILE_MAX = 5 * 1024 * 1024   # jak IMAGE_MAX_BYTES w zigbee_ota.py
RESTORE_UPLOAD_PATH = "/api/maintenance/upload"
ESP_UPLOAD_PATH = "/api/maintenance/esp-import/upload"   # kopia bramki ESP (.m2s) do importu (esp_upload.py)
UPLOAD_CHUNK = 256 * 1024
UPLOAD_FREE_MARGIN = 200 * 1024 * 1024   # tyle miejsca musi zostać na dysku po zapisaniu kopii
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
UPDATE_CHECK_GAP_SEC = 60    # „Sprawdź teraz” (wersja bramki): najwyżej jedno zapytanie do GitHuba na minutę
NEW_IDENTITY_WORD = "NOWA"   # słowo potwierdzenia nowej tożsamości SUPLA (nowe urządzenie w SUPLA Cloud)
# Certyfikat urzędu bramki (tylko publiczny certyfikat, bez klucza) - do pobrania także przed logowaniem:
# telefon instaluje go, zanim ktokolwiek wpisze hasło na stronie z ostrzeżeniem przeglądarki.
CA_DOWNLOAD_PATHS = {"/api/tls/ca.crt": "der", "/api/tls/ca.pem": "pem"}
TLS_REFRESH_SEC = 3600       # sprawdzanie ważności certyfikatu i zmian adresów hosta
# Skanowanie kodu QR na żywo (POST /api/qr/frame): przeglądarka wysyła klatkę co ok. 0,5 s i czeka na odpowiedź.
QR_FRAME_PATH = "/api/qr/frame"
PAIRING_CODE_ID = re.compile(r"[0-9a-f]{12}")
QR_FRAME_MIN_GAP_SEC = 0.2   # najkrótszy odstęp między klatkami jednej sesji (albo jednego adresu)
QR_FRAME_SLOTS = 2           # tyle klatek dekoduje się naraz (wątki), kolejne dostają 429


def web_host_names(configured: str) -> set[str]:
    """Nazwy hosta, pod którymi panel odpowiada: pętla zwrotna, web.host, nazwa maszyny (także .local)
    i dodatkowe z M2S_WEB_HOSTS (po przecinku). Adresy IP są przyjmowane zawsze (host_allowed)."""
    names = {"localhost", configured.lower()}
    for name in (socket.gethostname(), socket.getfqdn()):
        if name:
            names |= {name.lower(), name.lower().split(".")[0] + ".local"}
    names |= {n.strip().lower() for n in os.environ.get("M2S_WEB_HOSTS", "").split(",") if n.strip()}
    return {n.rstrip(".") for n in names if n}


def host_allowed(host: str, names: set[str]) -> bool:
    """Nagłówek Host: adres IP (DNS rebinding wymaga nazwy) albo nazwa z listy; port nie ma znaczenia."""
    value = host.strip().lower()
    if value.startswith("["):
        value = value[1:value.find("]")] if "]" in value else value
    elif value.count(":") == 1:
        value = value.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(value.split("%")[0])
        return True
    except ValueError:
        return bool(value) and value.rstrip(".") in names


def check_web_security(config: WebConfig, password: str | None) -> None:
    """Panel pozwala parować i sterować - poza localhostem tylko z hasłem."""
    if config.enabled and config.host not in LOOPBACK_HOSTS and not password:
        raise ConfigError(
            f"web.host = {config.host}: panel dostępny z sieci wymaga hasła - ustaw M2S_WEB_PASSWORD w .env"
        )


PASSWORD_FILE_NAME = "web-password.json"
SETUP_PASSWORD_PATH = "/api/panel-password"


class PanelPassword:
    """Hasło panelu: M2S_WEB_PASSWORD z .env albo hasło ustawione w panelu przy pierwszym uruchomieniu - tylko
    z tego urządzenia (pętla zwrotna) i tylko gdy żadnego hasła jeszcze nie ma. W pliku jest skrót scrypt.
    Bez hasła panel działa tylko do podglądu: zmiany (konto SUPLA, tożsamość, Wi-Fi, Thread, pudełka radiowe,
    kopie, odtwarzanie) dawałyby każdemu kontu na tym urządzeniu kontrolę nad bramką i jej sekretami."""

    SCRYPT = {"n": 2**14, "r": 8, "p": 1}

    def __init__(self, env_password: str | None, path: Path | None) -> None:
        self.env = env_password or None
        self.path = path
        self._stored = self._load()

    def _load(self) -> dict[str, Any] | None:
        if self.path is None:
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            entry = raw["scrypt"]
            salt, digest = bytes.fromhex(entry["salt"]), bytes.fromhex(entry["hash"])
            if len(salt) < 16 or len(digest) != 32:
                raise ValueError("za krótki skrót")
            return {"salt": salt, "hash": digest}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as err:
            log.error("panel: plik hasła %s jest uszkodzony (%s) - panel tylko do podglądu", self.path, err)
            return None

    @property
    def configured(self) -> bool:
        return bool(self.env or self._stored)

    @property
    def secret(self) -> str:
        """Do kluczy sesji: zmiana hasła unieważnia sesje."""
        return self.env or (self._stored["hash"].hex() if self._stored else "")

    def _digest(self, given: str, salt: bytes) -> bytes:
        return hashlib.scrypt(given.encode(), salt=salt, dklen=32, maxmem=64 * 1024 * 1024, **self.SCRYPT)

    def verify(self, given: str) -> bool:
        if self.env:
            return hmac.compare_digest(given.encode(), self.env.encode())
        if self._stored:
            return hmac.compare_digest(self._digest(given, self._stored["salt"]), self._stored["hash"])
        return False

    def set_initial(self, new: str) -> None:
        if self.configured:
            raise ManagerError("hasło panelu jest już ustawione")
        if self.path is None:
            raise ManagerError("hasło wymaga katalogu konfiguracji na dysku")
        if not 10 <= len(new) <= 128 or not new.isprintable():
            raise ManagerError("hasło: 10-128 drukowalnych znaków")
        salt = secrets.token_bytes(16)
        digest = self._digest(new, salt)
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"scrypt": {"salt": salt.hex(), "hash": digest.hex(), **self.SCRYPT}}, handle)
        os.replace(tmp, self.path)
        self._stored = {"salt": salt, "hash": digest}


def is_loopback(address: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or bool(isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped and ip.ipv4_mapped.is_loopback)


def local_request(request: web.Request) -> bool:
    """Żądanie z tego urządzenia, wprost (nie przez pośrednika): adres i nazwa hosta z pętli zwrotnej, bez nagłówków
    pośrednika. Pośrednik na tym samym hoście (np. nginx) wygląda jak pętla zwrotna - nagłówki go zdradzają."""
    if any(h in request.headers for h in ("Forwarded", "X-Forwarded-For", "X-Real-IP", "X-Forwarded-Host")):
        return False
    host = urlsplit(f"//{request.host}").hostname or ""
    return is_loopback(request.remote) and host in LOOPBACK_HOSTS


def _authorized(request: web.Request, verify: Callable[[str], bool]) -> bool:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:], validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    _, _, given = decoded.partition(":")
    return verify(given)


_STYLE_ATTR_RE = re.compile(r'\sstyle="([^"]*)"')
_CSP_HOST_RE = re.compile(r"[A-Za-z0-9.\-:\[\]]{1,262}")
# Nagłówki każdej odpowiedzi panelu. Referrer-Policy `same-origin`, nie `no-referrer`: przy `no-referrer`
# przeglądarka wysyła w POST z tej samej strony `Origin: null`, a ochrona przed CSRF wymaga zgodnego Origin.
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
DEFAULT_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def html_with_csp(html: str, host: str, connect_extra: str = "") -> tuple[str, str]:
    """Strona panelu z nonce dla wbudowanych <script> i <style> oraz nagłówek Content-Security-Policy.

    Skrypty: tylko z tym nonce (bez zewnętrznych, bez `onclick=` i `javascript:`). Atrybuty `style="..."`
    w HTML: skróty SHA-256 z 'unsafe-hashes' (liczone z wysyłanej strony). Obrazy także `data:` i `blob:`
    (ikona strony, klatki aparatu), połączenia tylko do tej samej strony, także WebSocket (parowanie przez
    Bluetooth telefonu). Aparat (getUserMedia) i Web Bluetooth nie mają dyrektyw CSP. `connect_extra` - jeden
    dodatkowy adres dla `connect-src` (strona /dev: usługa zgłoszeń strony wgrywania)."""
    nonce = secrets.token_urlsafe(18)
    html = html.replace("<script>", f'<script nonce="{nonce}">').replace("<style>", f'<style nonce="{nonce}">')
    hashes = sorted({"'sha256-" + base64.b64encode(hashlib.sha256(v.encode()).digest()).decode() + "'"
                     for v in _STYLE_ATTR_RE.findall(html)})
    style = f"'self' 'nonce-{nonce}'" + (" 'unsafe-hashes' " + " ".join(hashes) if hashes else "")
    connect = "'self'"
    if _CSP_HOST_RE.fullmatch(host or ""):
        connect += f" wss://{host} ws://{host}"   # starsze przeglądarki nie liczą ws:// do 'self'
    if connect_extra:
        connect += f" {connect_extra}"
    csp = (f"default-src 'self'; script-src 'nonce-{nonce}'; style-src {style}; img-src 'self' data: blob:; "
           f"media-src 'self' blob:; connect-src {connect}; object-src 'none'; base-uri 'none'; "
           "form-action 'self'; frame-ancestors 'none'")
    return html, csp


async def _security_headers(request: web.Request, response: web.StreamResponse) -> None:
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    response.headers.setdefault("Content-Security-Policy", DEFAULT_CSP)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"niedozwolona liczba w JSON: {name}")


class LoginLimiter:
    """Ograniczenie prób logowania (formularz i nagłówek Basic), w pamięci.

    - Na adres (IPv6: na sieć /64): po `FREE` nieudanych próbach blokada na `BASE_SEC`, potem dwa razy
      dłużej przy każdej kolejnej (najwyżej `MAX_SEC`); udane logowanie zeruje licznik adresu, wpis wygasa
      po `FORGET_SEC` bez prób. Najwyżej `MAX_ADDRESSES` adresów (wypada najdawniej używany wpis).
    - Próba jest liczona jako nieudana, zanim panel przeczyta hasło (`attempt`), a udana ją cofa
      (`success`) - przerwane połączenie albo wyjątek nie omija limitu.
    - Razem: więcej niż `GLOBAL_LIMIT` nieudanych prób w `GLOBAL_WINDOW_SEC` z dowolnych adresów nie blokuje
      logowania (ktokolwiek mógłby wtedy odciąć właściciela), tylko je spowalnia: próby idą po jednej,
      co `GLOBAL_DELAY_SEC` (`throttle`). Czekać może najwyżej `MAX_WAITING` prób i jedna z danego adresu -
      reszta dostaje od razu 429 (bez kolejki bez końca, w której każda próba omijałaby blokadę adresu).
      Zalogowane sesje działają bez zmian.

    Adres to adres połączenia TCP (`request.remote`), nie nagłówek `X-Forwarded-For` - nagłówek może
    wpisać każdy. Za odwrotnym pośrednikiem wszystkie próby mają jego adres; wtedy działa to jak limit
    wspólny."""

    FREE = 5
    BASE_SEC = 30.0
    MAX_SEC = 3600.0
    FORGET_SEC = 3600.0
    MAX_ADDRESSES = 1024
    GLOBAL_LIMIT = 50
    GLOBAL_WINDOW_SEC = 600.0
    GLOBAL_DELAY_SEC = 2.0
    MAX_WAITING = 4
    MAX_EXPONENT = 16   # 30 s * 2**16 i tak przekracza MAX_SEC; bez limitu 2**n przepełnia float

    def __init__(self, clock: Any = time.monotonic):
        self._clock = clock
        self._by_address: dict[str, list[float]] = {}   # klucz -> [nieudane próby, zablokowany do, ostatnia próba]
        self._recent: list[float] = []                  # czasy nieudanych prób (wszystkie adresy)
        self.slow_lock = asyncio.Lock()                 # przy przeciążeniu próby idą po jednej
        self._waiting: set[str] = set()                 # klucze adresów z próbą w kolejce

    def retry_after(self, address: str | None) -> float:
        """Ile sekund do końca blokady adresu (0 = można próbować)."""
        entry = self._by_address.get(address_key(address))
        return max(0.0, (entry[1] if entry else 0.0) - self._clock())

    def overloaded(self) -> bool:
        now = self._clock()
        self._recent = [t for t in self._recent if now - t < self.GLOBAL_WINDOW_SEC]
        return len(self._recent) > self.GLOBAL_LIMIT

    def failures(self, address: str | None) -> float:
        entry = self._by_address.get(address_key(address))
        return entry[0] if entry else 0.0

    async def throttle(self, address: str | None) -> bool:
        """Po `attempt`: przy przeciążeniu czeka na swoją kolej. False - odrzucić od razu (429): kolejka pełna,
        adres ma już próbę w kolejce albo w czasie czekania inne próby z tego adresu założyły blokadę."""
        if not self.overloaded():
            return True
        key = address_key(address)
        if key in self._waiting or len(self._waiting) >= self.MAX_WAITING:
            return False
        seen = self.failures(address)
        self._waiting.add(key)
        try:
            async with self.slow_lock:
                await asyncio.sleep(self.GLOBAL_DELAY_SEC)
        finally:
            self._waiting.discard(key)
        return not (self.failures(address) > seen and self.retry_after(address) > 0)

    def attempt(self, address: str | None) -> None:
        """Próba logowania przed sprawdzeniem hasła: liczona jak nieudana do czasu `success`."""
        self.failure(address)

    def failure(self, address: str | None) -> None:
        now = self._clock()
        key = address_key(address)
        self._forget_old(now)
        entry = self._by_address.get(key)
        if entry is None:
            if len(self._by_address) >= self.MAX_ADDRESSES:
                self._by_address.pop(min(self._by_address, key=lambda k: self._by_address[k][2]))
            entry = self._by_address[key] = [0.0, 0.0, now]
        entry[0] += 1
        entry[2] = now
        if entry[0] >= self.FREE:
            exponent = min(entry[0] - self.FREE, self.MAX_EXPONENT)
            entry[1] = now + min(self.BASE_SEC * 2.0 ** exponent, self.MAX_SEC)
        self._recent = [t for t in self._recent if now - t < self.GLOBAL_WINDOW_SEC][-10 * self.GLOBAL_LIMIT:]
        self._recent.append(now)

    def success(self, address: str | None) -> None:
        self._by_address.pop(address_key(address), None)
        if self._recent:
            self._recent.pop()   # próba z `attempt` okazała się udana

    def _forget_old(self, now: float) -> None:
        for key in [k for k, e in self._by_address.items() if now - e[2] > self.FORGET_SEC and e[1] <= now]:
            self._by_address.pop(key, None)


class SessionStore:
    """Sesje panelu zapisane w pliku, żeby restart łącznika nie wylogowywał.

    W pliku są tylko skróty SHA-256 z hasła panelu i tokenu, nie same tokeny: odczytanie pliku
    nie pozwala się zalogować, a zmiana hasła unieważnia wszystkie sesje.
    """

    def __init__(self, password: str, path: Path | None = None) -> None:
        self._password = password
        self._path = path
        self._sessions: dict[str, float] = {}
        if path is not None:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                now = time.time()
                self._sessions = {
                    str(key): float(expires)
                    for key, expires in raw.get("sessions", {}).items()
                    if isinstance(expires, (int, float)) and expires > now
                }
            except FileNotFoundError:
                pass
            except (OSError, ValueError, AttributeError) as err:
                log.warning("panel: nie można odczytać sesji z %s (%s) - wymagane ponowne logowanie", path, err)

    def _key(self, token: str) -> str:
        return hashlib.sha256(f"{self._password}\0{token}".encode()).hexdigest()

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            tmp = self._path.with_name(self._path.name + ".tmp")
            tmp.write_text(json.dumps({"sessions": self._sessions}), encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(self._path)
        except OSError as err:  # sesja działa dalej w pamięci
            log.warning("panel: nie można zapisać sesji do %s: %s", self._path, err)

    def create(self) -> str:
        now = time.time()
        alive = sorted(((e, k) for k, e in self._sessions.items() if e > now), reverse=True)[: MAX_SESSIONS - 1]
        self._sessions = {key: expires for expires, key in alive}
        token = secrets.token_urlsafe(32)
        self._sessions[self._key(token)] = now + SESSION_TTL_SEC
        self._save()
        return token

    def valid(self, token: str) -> bool:
        expires = self._sessions.get(self._key(token)) if token else None
        return expires is not None and expires > time.time()

    def renew(self, token: str) -> bool:
        """Przedłuża ważną sesję; True, gdy ciasteczko trzeba wysłać ponownie."""
        if not self.valid(token):
            return False
        key = self._key(token)
        fresh = time.time() + SESSION_TTL_SEC
        if fresh - self._sessions[key] < SESSION_RENEW_SEC:
            return False
        self._sessions[key] = fresh
        self._save()
        return True

    def rekey(self, password: str) -> None:
        """Nowe hasło: dotychczasowe sesje tracą ważność."""
        self._password = password
        self._sessions = {}
        self._save()

    def remove(self, token: str) -> None:
        if token and self._sessions.pop(self._key(token), None) is not None:
            self._save()


def backup_skipped(config_dir: Path | None) -> dict[str, int]:
    """Ile elementów host/backup.sh pominął w ostatnich kopiach (kopia niepełna)."""
    if config_dir is None:
        return {}
    try:
        lines = (config_dir / BACKUP_STATUS_NAME).read_text(encoding="utf-8").splitlines()[-50:]
    except (OSError, UnicodeDecodeError):
        return {}
    result = {}
    for line in lines:
        name, _, count = line.partition(" ")
        if BACKUP_NAME.fullmatch(name) and count.isdigit():
            result[name] = int(count)
    return result


def list_backups(directory: Path | None, update_dir: Path | None = None,
                 config_dir: Path | None = None) -> list[dict[str, Any]]:
    """Kopie z backups/ i (osobno oznaczone, `source: update`) z backups-update/ - sprzed aktualizacji,
    stanu początkowego i odtworzenia."""
    items = []
    skipped = backup_skipped(config_dir)
    for source, folder in (("backups", directory), ("update", update_dir)):
        if folder is None or not folder.is_dir():
            continue
        for path in folder.iterdir():
            if not (BACKUP_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()):
                continue
            stat = path.stat()
            item: dict[str, Any] = {"name": path.name, "size": stat.st_size, "time": int(stat.st_mtime), "source": source}
            kind = path.name.split("-")[1]
            if kind != "backup":
                item["kind"] = kind
            if skipped.get(path.name):
                item["skipped"] = skipped[path.name]
            if kind in ("manual", "upload") and source == "backups":
                item["manual"] = kind == "manual"
                item["expires"] = int(stat.st_mtime) + MANUAL_BACKUP_DAYS * 86400
            items.append(item)
    # Najnowsze na górze według znacznika czasu z nazwy (ręczne i z harmonogramu razem). Nie według
    # czasu pliku: kopie powstałe w tej samej sekundzie nie miałyby wtedy ustalonej kolejności.
    return sorted(items, key=lambda item: item["name"].split("-", 2)[2], reverse=True)


def backup_request_state(config_dir: Path | None) -> dict[str, Any]:
    """Stan zlecenia kopii ręcznej dla panelu."""
    if config_dir is None:
        return {"supported": False, "pending": False, "stale": False, "last_result": None}
    pending, stale, result = False, False, None
    try:
        age = time.time() - (config_dir / BACKUP_REQUEST_NAME).stat().st_mtime
        pending, stale = True, age > BACKUP_STALE_SEC
    except OSError:
        pass
    try:
        result = (config_dir / BACKUP_RESULT_NAME).read_text(encoding="utf-8").strip()[:40] or None
    except OSError:
        pass
    return {"supported": True, "pending": pending, "stale": stale, "last_result": result}


def request_backup(config_dir: Path | None, backup_dir: Path | None) -> None:
    if config_dir is None:
        raise ManagerError("ręczna kopia wymaga katalogu konfiguracji na dysku")
    request = config_dir / BACKUP_REQUEST_NAME
    state = backup_request_state(config_dir)
    if state["pending"] and not state["stale"]:
        raise ManagerError("kopia jest już w toku")
    newest = max((b["time"] for b in list_backups(backup_dir) if b.get("manual")), default=0)
    try:   # także nieudane zlecenie (wynik bez nowej kopii)
        newest = max(newest, int((config_dir / BACKUP_RESULT_NAME).stat().st_mtime))
    except OSError:
        pass
    if time.time() - newest < BACKUP_MIN_GAP_SEC:
        raise ManagerError(f"kopię ręczną można zlecić najwyżej raz na {BACKUP_MIN_GAP_SEC // 60} minut")
    (config_dir / BACKUP_RESULT_NAME).unlink(missing_ok=True)
    request.unlink(missing_ok=True)   # przeterminowane zlecenie: zapis od nowa wyzwala hosta ponownie
    request.write_text(f"{int(time.time())}\n", encoding="utf-8")


def create_app(
    manager: Manager,
    password: str | None = None,
    backup_dir: Path | None = None,
    session_file: Path | None = None,
    update_dir: Path | None = None,
    upload_limit: int = mt.MAX_UPLOAD_BYTES,
    tls: PanelTls | None = None,
) -> web.Application:
    config_dir = manager.config_path.parent if manager.config_path else None
    auth = PanelPassword(password, config_dir / PASSWORD_FILE_NAME if config_dir else None)
    sessions = SessionStore(auth.secret, session_file)
    limiter = LoginLimiter()
    upload_lock = asyncio.Lock()
    frame_slots = asyncio.Semaphore(QR_FRAME_SLOTS)
    frame_last: dict[str, float] = {}
    ble_relay = BlePhoneRelay(ble_url(manager.config.matter.url))
    dev_live = dev_report.LiveSessions()
    dev_debug: dict[str, Any] = {"until": None, "handle": None}
    update_checked = {"at": -1e9}
    # Podgląd pliku .m2s czekającego na potwierdzenie importu (liczony raz na wersję pliku, bez sekretów).
    esp_staged: dict[str, Any] = {"stamp": None, "preview": None}
    if config_dir is not None and not mt.request_state(config_dir)["pending"]:
        esp_upload.clear(config_dir)   # plik z sekretami nie przeżywa restartu łącznika (chyba że czeka na niego host)

    def backup_folder(source: str) -> Path | None:
        return {"backups": backup_dir, "update": update_dir}.get(source)

    def set_session_cookie(request: web.Request, response: web.StreamResponse, token: str) -> None:
        # Secure po HTTPS: przeglądarka nie wyśle ciasteczka otwartym tekstem (np. po wyłączeniu HTTPS
        # albo na stronę podstawioną pod http:// w sieci). Po HTTP (pętla zwrotna, tunel SSH) bez Secure.
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_SEC, httponly=True, samesite="Strict",
                            secure=request.secure)

    def logged_in(request: web.Request) -> bool:
        return not auth.configured or sessions.valid(request.cookies.get(SESSION_COOKIE, ""))

    async def basic_login(request: web.Request) -> bool:
        """Nagłówek Basic - dla skryptów i curl; liczy się do limitu prób jak formularz."""
        assert auth.configured
        if "Authorization" not in request.headers or limiter.retry_after(request.remote) > 0:
            return False
        limiter.attempt(request.remote)   # liczona przed czekaniem w kolejce
        if not await limiter.throttle(request.remote):
            raise web.HTTPTooManyRequests(text='{"error": "za dużo prób logowania - spróbuj za chwilę"}',
                                          content_type="application/json", headers={"Retry-After": "10"})
        if _authorized(request, auth.verify):
            limiter.success(request.remote)
            return True
        log.warning("panel: nieudane logowanie (Basic) z %s", request.remote)
        return False

    allowed_hosts = web_host_names(manager.config.web.host)

    def sensitive(request: web.Request) -> bool:
        """Działania równoważne uprawnieniom roota na hoście albo ujawniające wszystkie sekrety."""
        return (request.method == "GET" and request.path.startswith("/api/backups/")) or (
            request.method == "POST" and request.path.startswith("/api/maintenance/"))

    def too_many(request: web.Request) -> float:
        wait = limiter.retry_after(request.remote)
        if wait > 0:
            log.warning("panel: logowanie z %s wstrzymane na %.0f s (za dużo nieudanych prób)", request.remote, wait)
        return wait

    def login_page(error: str = "", status: int = 200) -> web.Response:
        html = resources.files("m2s_bridge").joinpath("web_login.html").read_text(encoding="utf-8")
        block = f'<div class="error" role="alert">{error}</div>' if error else ""
        ca = ""
        if tls is not None and tls.settings.mode == "local-ca" and tls.context is not None:
            ca = ('<p class="ca">Ostrzeżenie przeglądarki o certyfikacie? '
                  '<a href="/api/tls/ca.crt">Pobierz certyfikat urzędu bramki</a> i zainstaluj go '
                  '(instrukcja w dokumentacji: Panel WWW, HTTPS).</p>')
        page, csp = html_with_csp(html.replace("<!--ERROR-->", block).replace("<!--CA-->", ca), "")
        return web.Response(
            text=page,
            status=status,
            content_type="text/html",
            headers={"Cache-Control": "no-store", "Content-Security-Policy": csp},
        )

    @web.middleware
    async def guard(request: web.Request, handler: Any) -> web.StreamResponse:
        # Ochrona przed DNS rebinding: obca nazwa wskazująca na ten host nie dostaje panelu (każda trasa).
        if not host_allowed(request.host, allowed_hosts):
            log.warning("panel: odrzucone żądanie z nagłówkiem Host %r (dozwolone nazwy: M2S_WEB_HOSTS)", request.host[:80])
            return web.json_response({"error": "nieznana nazwa hosta - dopisz ją do M2S_WEB_HOSTS"}, status=421)
        if request.method != "GET":
            # Ochrona przed żądaniami wysłanymi z obcej strony otwartej w tej samej przeglądarce.
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                return web.json_response({"error": "żądanie z obcej strony"}, status=403)
        if request.path == "/login" or (request.method == "GET" and request.path in CA_DOWNLOAD_PATHS):
            return await handler(request)
        if not logged_in(request) and not await basic_login(request):
            if "Authorization" in request.headers and (wait := too_many(request)):
                return web.json_response({"error": "za dużo nieudanych prób logowania - spróbuj później"},
                                         status=429, headers={"Retry-After": str(int(wait) + 1)})
            if request.path.startswith("/api/"):
                return web.json_response({"error": "wymagane logowanie"}, status=401)
            raise web.HTTPFound("/login")
        if not auth.configured and sensitive(request):
            return web.json_response({"error": "kopie zapasowe, odtwarzanie i stan początkowy wymagają hasła panelu "
                                      "(M2S_WEB_PASSWORD w .env) - dają pełny dostęp do hosta i jego sekretów"}, status=403)
        if not auth.configured and request.method != "GET" and request.path != SETUP_PASSWORD_PATH:
            # Bez hasła tylko podgląd: zmiany (np. serwer SUPLA - wysyła tam GUID i AuthKey) mógłby zrobić każdy,
            # kto ma konto na tym urządzeniu albo dostęp do pętli zwrotnej.
            return web.json_response({"error": "panel bez hasła działa tylko do podglądu - ustaw hasło (baner na górze "
                                      "panelu, tylko z tego urządzenia) albo M2S_WEB_PASSWORD w .env", "setup": True},
                                     status=403)
        if request.method != "GET":
            is_photo = request.path in ("/api/qr", QR_FRAME_PATH) and request.content_type.startswith("image/")
            is_firmware = (bool(RADIO_OTA_PATH.fullmatch(request.path)) or bool(ZIGBEE_OTA_FILE_PATH.fullmatch(request.path))) \
                and request.content_type == "application/octet-stream"
            is_backup = request.path in (RESTORE_UPLOAD_PATH, ESP_UPLOAD_PATH) and request.content_type == "application/octet-stream"
            if request.path == Z2M_ZIP_PATH:
                if request.content_type != "application/zip":
                    return web.json_response({"error": "wymagany ZIP"}, status=415)
            elif request.content_type != "application/json" and not is_photo and not is_firmware and not is_backup:
                return web.json_response({"error": "wymagany JSON"}, status=415)
        if (request.method != "GET" and manager.z2s.busy and
                request.path.startswith(("/api/radios/", "/api/zigbee/", "/api/maintenance/", "/api/updates/"))):
            return web.json_response({"error": "Trwa zmiana sieci Zigbee."}, status=409)
        try:
            return await handler(request)
        except ConfirmRequired as err:
            # Zmiana sieci Thread wymaga potwierdzenia: panel pyta i ponawia z `force`.
            return web.json_response({"error": str(err), "confirm": True}, status=409)
        except (ManagerError, QrError, RadioError, mt.MaintenanceError, gu.UpdateError, PairingCodeError,
                midea.MideaError, dtsu.DtsuError) as err:
            return web.json_response({"error": str(err)}, status=400)
        except (ConfigError, ValueError, KeyError, TypeError) as err:
            return web.json_response({"error": f"błędne dane: {err}"}, status=400)
        except OSError as err:
            # Najczęściej: katalog konfiguracji nie należy do użytkownika, na którym działa łącznik.
            log.error("panel: błąd zapisu lub odczytu pliku: %s", err)
            return web.json_response(
                {"error": f"nie udało się zapisać zmian na dysku: {err.strerror or err} ({err.filename or 'plik'})"},
                status=500,
            )

    async def index(request: web.Request) -> web.Response:
        html, csp = html_with_csp(resources.files("m2s_bridge").joinpath("web_ui.html").read_text(encoding="utf-8"),
                                  request.host)
        response = web.Response(text=html, content_type="text/html",
                                headers={"Cache-Control": "no-store", "Content-Security-Policy": csp})
        token = request.cookies.get(SESSION_COOKIE, "")
        if auth.configured and sessions.renew(token):   # także hasło ustawione w panelu (nie tylko z .env)
            set_session_cookie(request, response, token)
        return response

    async def login_form(request: web.Request) -> web.StreamResponse:
        if logged_in(request):
            raise web.HTTPFound("/")
        return login_page()

    async def login(request: web.Request) -> web.StreamResponse:
        if not auth.configured:
            raise web.HTTPFound("/")
        wait = too_many(request)
        if wait > 0:
            minutes = max(1, round(wait / 60))
            page = login_page(f"Za dużo nieudanych prób logowania. Spróbuj ponownie za ok. {minutes} min.", status=429)
            page.headers["Retry-After"] = str(int(wait) + 1)
            return page
        limiter.attempt(request.remote)   # liczona przed kolejką i odczytem treści: przerwane żądanie też się liczy
        if not await limiter.throttle(request.remote):
            page = login_page("Za dużo prób logowania naraz. Spróbuj ponownie za chwilę.", status=429)
            page.headers["Retry-After"] = "10"
            return page
        form = await request.post()
        given = str(form.get("password", ""))
        if not auth.verify(given):
            await asyncio.sleep(1)  # spowalnia zgadywanie hasła
            log.warning("panel: nieudane logowanie z %s", request.remote)
            return login_page("Nieprawidłowe hasło.", status=401)
        limiter.success(request.remote)
        response = web.Response(status=303, headers={"Location": "/"})
        set_session_cookie(request, response, sessions.create())
        return response

    async def logout(request: web.Request) -> web.Response:
        sessions.remove(request.cookies.get(SESSION_COOKIE, ""))
        response = web.json_response({"ok": True})
        response.del_cookie(SESSION_COOKIE)
        return response

    def tls_status(request: web.Request) -> dict[str, Any]:
        return {**(tls.info() if tls is not None else {"mode": "off", "active": False}),
                "secure": request.secure}

    async def state(request: web.Request) -> web.Response:
        data = manager.snapshot()
        data["auth"] = auth.configured
        data["midea"]["can_pair"] = request.secure or local_request(request)
        # pierwsze hasło: tylko gdy go nie ma i tylko z tego urządzenia (pętla zwrotna)
        data["auth_setup"] = not auth.configured and local_request(request)
        data["backups"] = list_backups(backup_dir, update_dir, config_dir)
        data["backup_request"] = backup_request_state(config_dir)
        data["maintenance"] = {**mt.request_state(config_dir), "upload_limit": upload_limit}
        data["gateway_update"] = gu.view(config_dir, manager.updates.info(), auth.configured)
        data["esp_import"] = await esp_import_view()
        data["esp_import"]["existing_network"] = await manager.has_import_network(data["zigbee"], data["radios"])
        data["tls"] = tls_status(request)
        data["ble_phone"] = ble_relay.view()
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def ble_phone_advert(request: web.Request) -> web.Response:
        """Dane ogłoszenia Bluetooth (usługa 0xFFF6) z kodu parowania - przeglądarka ich nie widzi."""
        info = parse_pairing_code(str((await body(request)).get("code", "")))
        return web.json_response(info.as_dict())

    async def ble_phone_probe(request: web.Request) -> web.Response:
        """Wynik próby Bluetooth z telefonu (zakładka Parowanie) - do dziennika, żeby był pod ręką przy diagnozie."""
        data = await body(request)
        summary = {str(k)[:40]: str(v)[:200] for k, v in list(data.items())[:20]}
        log.info("bluetooth telefonu: próba z %s: %s", request.remote, json.dumps(summary, ensure_ascii=False))
        return web.json_response({"ok": True})

    async def ble_phone_ws(request: web.Request) -> web.StreamResponse:
        """Telefon jako radio Bluetooth kontrolera: przekazywanie do `/ble` kontrolera na pętli zwrotnej."""
        # Połączenie WebSocket to GET - strażnik nie sprawdza mu Origin, więc tutaj obowiązkowo (obca strona
        # w tej samej przeglądarce nie może podpiąć się pod sesję panelu).
        origin = request.headers.get("Origin")
        if not origin or urlsplit(origin).netloc != request.host:
            return web.json_response({"error": "żądanie z obcej strony"}, status=403)
        if not auth.configured:
            return web.json_response({"error": "parowanie wymaga hasła panelu"}, status=403)
        if not manager.server_info.get("ble_proxy_enabled"):
            return web.json_response({"error": "kontroler nie działa w trybie pośrednika Bluetooth - dodaj "
                                      "docker-compose.ble-proxy.yml do COMPOSE_FILE"}, status=409)
        if ble_relay.active:
            return web.json_response({"error": "trwa już parowanie przez inny telefon"}, status=409)
        phone = web.WebSocketResponse(heartbeat=HEARTBEAT_SEC, max_msg_size=64 * 1024)
        await phone.prepare(request)
        await ble_relay.run(phone, request.remote)
        return phone

    async def ca_download(request: web.Request) -> web.Response:
        if tls is None or tls.ca is None or tls.ca.ca_cert is None:
            raise web.HTTPNotFound()
        if CA_DOWNLOAD_PATHS[request.path] == "der":
            # DER z rozszerzeniem .crt: Android, iOS i Windows rozpoznają go jako certyfikat urzędu.
            body, kind, name = tls.ca.ca_der, "application/x-x509-ca-cert", "matter2supla-ca.crt"
        else:
            body, kind, name = tls.ca.ca_pem, "application/x-pem-file", "matter2supla-ca.pem"
        return web.Response(body=body, content_type=kind, headers={
            "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    async def setup_password(request: web.Request) -> web.Response:
        if auth.configured:
            return web.json_response({"error": "hasło panelu jest już ustawione"}, status=409)
        if not local_request(request):
            return web.json_response({"error": "pierwsze hasło można ustawić tylko na tym urządzeniu: http://127.0.0.1:8099 "
                                      "(z innego komputera przez tunel SSH) albo w .env (M2S_WEB_PASSWORD)"}, status=403)
        auth.set_initial(str((await body(request)).get("password", "")))
        sessions.rekey(auth.secret)
        log.warning("panel: ustawiono hasło panelu (pierwsze uruchomienie)")
        response = web.json_response({"ok": True})
        set_session_cookie(request, response, sessions.create())
        return response

    async def body(request: web.Request) -> dict[str, Any]:
        # Bez NaN i Infinity (moduł json Pythona przyjmuje je domyślnie - dalej np. int(inf) to błąd 500).
        data = json.loads(await request.text(), parse_constant=_reject_constant)
        if not isinstance(data, dict):
            raise ValueError("oczekiwano obiektu JSON")
        return data

    # --- akcje lokalne (zakładka „Akcje”) ----------------------------------

    async def actions_get(request: web.Request) -> web.Response:
        return web.json_response(manager.actions_view(), headers={"Cache-Control": "no-store"})

    def remote_id(request: web.Request) -> int:
        raw = request.match_info["node_id"]
        if not raw.isdigit():
            raise ManagerError("błędny numer pilota")
        return int(raw)

    async def remote_bindings(request: web.Request) -> web.Response:
        data = await body(request)
        bindings = data.get("bindings")
        if not isinstance(bindings, dict):
            raise ManagerError("brak przypisań")
        manager.remote_call("set_bindings", remote_id(request), bindings)
        return web.json_response({"ok": True})

    async def remote_name(request: web.Request) -> web.Response:
        data = await body(request)
        manager.remote_call("rename", remote_id(request), str(data.get("name") or ""))
        return web.json_response({"ok": True})

    async def remote_remove(request: web.Request) -> web.Response:
        manager.remote_call("remove", remote_id(request))
        return web.json_response({"ok": True})

    async def remote_restore(request: web.Request) -> web.Response:
        manager.remote_call("restore", remote_id(request))
        return web.json_response({"ok": True})

    async def remote_copy(request: web.Request) -> web.Response:
        data = await body(request)
        source = str(data.get("from") or "")
        if not source.isdigit():
            raise ManagerError("wybierz pilota, z którego skopiować przypisania")
        manager.remote_call("copy", remote_id(request), int(source))
        return web.json_response({"ok": True})

    async def remote_test(request: web.Request) -> web.Response:
        data = await body(request)
        manager.remote_call("test", remote_id(request), str(data.get("gesture") or ""))
        return web.json_response({"ok": True})

    async def rule_save(request: web.Request) -> web.Response:
        rule = manager.rule_call("save_rule", await body(request))
        return web.json_response({"ok": True, "id": rule.id})

    async def level_rule_save(request: web.Request) -> web.Response:
        rule = manager.rule_call("save_level_rule", await body(request))
        return web.json_response({"ok": True, "id": rule.id})

    async def rule_remove(request: web.Request) -> web.Response:
        manager.rule_call("remove", request.match_info["rule_id"])
        return web.json_response({"ok": True})

    async def rule_enable(request: web.Request) -> web.Response:
        data = await body(request)
        manager.rule_call("set_enabled", request.match_info["rule_id"], bool(data.get("enabled")))
        return web.json_response({"ok": True})

    async def rule_test(request: web.Request) -> web.Response:
        manager.rule_call("test", request.match_info["rule_id"])
        return web.json_response({"ok": True})

    async def notify_account(request: web.Request) -> web.Response:
        data = await body(request)
        device = data.get("device")
        manager.notify_call("set_account", str(data.get("token") or ""), str(data.get("user") or ""),
                            None if device is None else str(device))
        return web.json_response({"ok": True})

    async def notify_account_clear(request: web.Request) -> web.Response:
        manager.notify_call("clear_account")
        return web.json_response({"ok": True})

    async def notify_settings(request: web.Request) -> web.Response:
        manager.notify_call("update_settings", await body(request))
        return web.json_response({"ok": True})

    async def notify_test(request: web.Request) -> web.Response:
        data = await body(request)
        rule = data.get("rule")
        manager.notify_call("test", None if rule is None else str(rule))
        return web.json_response({"ok": True})

    async def notify_rule_save(request: web.Request) -> web.Response:
        rule = manager.notify_call("save_rule", await body(request))
        return web.json_response({"ok": True, "id": rule.id})

    async def notify_rule_remove(request: web.Request) -> web.Response:
        manager.notify_call("remove_rule", request.match_info["rule_id"])
        return web.json_response({"ok": True})

    async def notify_rule_enable(request: web.Request) -> web.Response:
        data = await body(request)
        manager.notify_call("enable_rule", request.match_info["rule_id"], bool(data.get("enabled")))
        return web.json_response({"ok": True})

    async def commission(request: web.Request) -> web.Response:
        data = await body(request)
        name = data.get("name") or ""
        if not isinstance(name, str):
            raise ValueError("name musi być tekstem")
        manager.start_commission(
            str(data.get("code", "")), bool(data.get("network_only")), str(data.get("target") or "channel"), name
        )
        ble_relay.forget()
        return web.json_response({"ok": True})

    def members(data: dict[str, Any]) -> list[tuple[int, int]]:
        value = data.get("members", [])
        if not isinstance(value, list):
            raise ValueError("members musi być listą")
        return [(int(item["node_id"]), int(item["endpoint"])) for item in value]

    async def group_create(request: web.Request) -> web.Response:
        data = await body(request)
        group = await manager.create_group(str(data.get("caption", "")), members(data), str(data.get("kind") or "light_group"))
        return web.json_response({"ok": True, "name": group.name, "supla_channel": group.supla_channel})

    async def group_add_member(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.add_group_member(
            request.match_info["name"], int(data["node_id"]), int(data["endpoint"]), int(data["supla_channel"])
        )
        return web.json_response({"ok": True})

    async def group_members(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.set_group_members(request.match_info["name"], members(data))
        return web.json_response({"ok": True})

    async def virtual_create(request: web.Request) -> web.Response:
        data = await body(request)
        kind, caption = data.get("kind"), data.get("caption") or ""
        if not isinstance(kind, str) or not isinstance(caption, str):
            raise ValueError("kind i caption muszą być tekstem")
        dev, reused = await manager.create_virtual(kind, caption)
        return web.json_response({"ok": True, "name": dev.name, "supla_channel": dev.supla_channel, "reused": reused})

    async def virtual_remove(request: web.Request) -> web.Response:
        await body(request)
        dev = await manager.remove_virtual(request.match_info["name"])
        return web.json_response({"ok": True, "supla_channel": dev.supla_channel})

    async def thread_dataset(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.set_thread_dataset(str(data.get("dataset", "")))
        return web.json_response({"ok": True})

    async def wifi_set(request: web.Request) -> web.Response:
        data = await body(request)
        ssid, wifi_password = data.get("ssid", ""), data.get("password") or ""
        if not isinstance(ssid, str) or not isinstance(wifi_password, str):
            raise ValueError("ssid i password muszą być tekstem")
        sent = await manager.set_wifi(ssid, wifi_password)
        # w odpowiedzi tylko stan, nigdy hasło
        return web.json_response({"ok": True, "sent": sent, "wifi": manager.wifi_view()})

    async def wifi_remove(request: web.Request) -> web.Response:
        await body(request)
        await manager.clear_wifi()
        return web.json_response({"ok": True, "wifi": manager.wifi_view()})

    async def dtsu_action(request: web.Request) -> web.Response:
        service = manager.dtsu
        action = request.match_info["action"]
        data = await body(request)
        result: dict[str, Any] = {"ok": True}
        if action == "settings":
            await service.settings(data.get("enabled"))
        elif action == "channel":
            if data.get("confirm") is not True:
                raise dtsu.DtsuError("Potwierdź dodanie kanału licznika DTSU w SUPLA.")
            await manager.add_dtsu_channel()
        else:
            ip = data.get("ip")
            path = data.get("path", dtsu.DEFAULT_PATH)
            order = data.get("order", dtsu.DEFAULT_ORDER)
            energy_on_l3 = data.get("energy_on_l3")
            if "energy_on_l3" in data and type(energy_on_l3) is not bool:
                raise dtsu.DtsuError("Wybierz, czy przekazywać sumy energii do SUPLA.")
            if action == "check":
                result["preview"] = await service.check(ip, path, order, energy_on_l3=energy_on_l3)
            else:
                await service.save(ip, path, order, energy_on_l3=energy_on_l3)
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def midea_action(request: web.Request) -> web.Response:
        service = manager.midea
        action = request.match_info["action"]
        if action == "pair" and not (request.secure or local_request(request)):
            return web.json_response({"error": "Do połączenia klimatyzatora użyj panelu przez HTTPS."}, status=403)
        data = await body(request)
        result: dict[str, Any] = {"ok": True}
        if action == "settings":
            await service.settings(data.get("enabled"))
        elif action == "discover":
            result["devices"] = await service.discover(data.get("ip"))
        else:
            id_ = data.get("id")
            if not isinstance(id_, str) or not re.fullmatch(r"[a-f0-9]{12}", id_):
                raise midea.MideaError("Wybierz klimatyzator z listy.")
            if action == "pair":
                await service.pair(id_, data.get("name"), data.get("method"),
                                   account=data.get("account", ""), password=data.get("password", ""),
                                   token=data.get("token", ""), key=data.get("key", ""))
            elif action == "rename":
                await service.rename(id_, data.get("name"))
            elif action == "refresh":
                await service.exchange(id_)
            elif action == "command":
                await service.exchange(id_, midea.Command(data.get("mode"), data.get("target"),
                                                         data.get("fan_speed")))
            elif action == "forget":
                await service.forget(id_)
            elif action == "channels":
                if data.get("confirm") is not True:
                    raise midea.MideaError("Potwierdź dodanie kanałów SUPLA.")
                await manager.add_midea_channels(id_, thermostat=data.get("thermostat"),
                                                 thermometer=data.get("thermometer"))
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def add_device(request: web.Request) -> web.Response:
        data = await body(request)
        kind = data.get("type")
        down = data.get("endpoint_down")
        dev = await manager.add_device(
            int(data["node_id"]),
            int(data["endpoint"]),
            kind if isinstance(kind, str) else None,
            None if down is None else int(down),
            with_meter=data.get("with_meter") is True,
        )
        return web.json_response({"ok": True, "name": dev.name, "supla_channel": dev.supla_channel})

    async def device_command(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.device_command(request.match_info["name"], str(data.get("command", "")))
        return web.json_response({"ok": True})

    async def device_replace(request: web.Request) -> web.Response:
        data = await body(request)
        message = await manager.replace_device(request.match_info["name"], int(data["node_id"]))
        return web.json_response({"ok": True, "message": message})

    async def device_detach(request: web.Request) -> web.Response:
        data = await body(request)
        message = await manager.detach(request.match_info["name"], bool(data.get("remove")))
        return web.json_response({"ok": True, "message": message})

    async def device_remove_supla(request: web.Request) -> web.Response:
        """Usunięcie kanału z SUPLA z panelu (historia kanału w SUPLA przepada) - tylko z potwierdzeniem."""
        data = await body(request)
        if data.get("confirm") is not True:
            raise ManagerError("usunięcie kanału z SUPLA wymaga potwierdzenia")
        message = await manager.remove_channel(request.match_info["name"], data.get("subdevice_channels"))
        return web.json_response({"ok": True, "message": message})

    async def device_to_group(request: web.Request) -> web.Response:
        await body(request)
        group = await manager.convert_to_group(request.match_info["name"])
        return web.json_response({"ok": True, "name": group.name, "supla_channel": group.supla_channel})

    async def node_remove(request: web.Request) -> web.Response:
        await body(request)
        await manager.remove_node(int(request.match_info["node_id"]))
        return web.json_response({"ok": True})

    async def node_name(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.set_name(int(data["node_id"]), int(data.get("endpoint") or 0), str(data.get("caption", "")))
        return web.json_response({"ok": True})

    async def device_identify(request: web.Request) -> web.Response:
        await body(request)
        await manager.identify(request.match_info["name"])
        return web.json_response({"ok": True})

    async def device_startup(request: web.Request) -> web.Response:
        data = await body(request)
        result = await manager.set_startup(request.match_info["name"], str(data.get("mode", "")))
        return web.json_response(result)

    async def device_setting(request: web.Request) -> web.Response:
        """Zapis ustawienia w urządzeniu: {"key": "startup_level", "value": 40 | "previous" | "minimum" ...}."""
        data = await body(request)
        key, value = data.get("key"), data.get("value")
        if not isinstance(key, str):
            raise ValueError("key musi być tekstem")
        if value is not None and not isinstance(value, (str, int, float)):
            raise ValueError("value: tekst albo liczba")
        result = await manager.apply_setting(request.match_info["name"], key, value)
        return web.json_response(result)

    async def device_settings_read(request: web.Request) -> web.Response:
        await body(request)
        return web.json_response(await manager.read_settings(request.match_info["name"]))

    async def device_transition(request: web.Request) -> web.Response:
        """Czas przejścia komend łącznika: {"seconds": 0.5} albo {"seconds": null} (domyślny)."""
        data = await body(request)
        await manager.set_transition(request.match_info["name"], data.get("seconds"))
        return web.json_response({"ok": True})

    async def node_max_brightness(request: web.Request) -> web.Response:
        """Maksymalna jasność światła Zigbee: {"endpoint": 1, "percent": 96} albo {"percent": null} (100%)."""
        data = await body(request)
        endpoint = data.get("endpoint")
        if type(endpoint) is not int:
            raise ValueError("endpoint musi być liczbą całkowitą")
        return web.json_response(await manager.set_max_brightness(
            int(request.match_info["node_id"]), endpoint, data.get("percent")))

    async def zigbee_reconfigure(request: web.Request) -> web.Response:
        await body(request)
        message = await manager.zigbee_reconfigure(int(request.match_info["node_id"]))
        return web.json_response({"ok": True, "message": message})

    async def device_light(request: web.Request) -> web.Response:
        data = await body(request)

        def number(key: str) -> int | None:
            value = data.get(key)
            if value is None:
                return None
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} musi być liczbą")
            return int(value)

        color = data.get("color")
        if color is not None and not isinstance(color, str):
            raise ValueError("color musi być tekstem #rrggbb")
        await manager.set_light(request.match_info["name"], number("brightness"), number("temperature"), color)
        return web.json_response({"ok": True})

    async def device_cover(request: web.Request) -> web.Response:
        data = await body(request)
        command, position = data.get("command"), data.get("position")
        if command is not None and not isinstance(command, str):
            raise ValueError("command musi być tekstem: open, close albo stop")
        if position is not None and (isinstance(position, bool) or not isinstance(position, (int, float))):
            raise ValueError("position musi być liczbą 0-100")
        await manager.set_cover(
            request.match_info["name"], command, None if position is None else round(position)
        )
        return web.json_response({"ok": True})

    async def device_caption(request: web.Request) -> web.Response:
        data = await body(request)
        await manager.set_caption(request.match_info["name"], str(data.get("caption", "")))
        return web.json_response({"ok": True})

    async def supla_account(request: web.Request) -> web.Response:
        data = await body(request)
        server, mail = data.get("server", ""), data.get("mail", "")
        if not isinstance(server, str) or not isinstance(mail, str):
            raise ManagerError("Serwer i e-mail SUPLA muszą być tekstem.")
        await manager.set_supla_account(server, mail)
        return web.json_response({"ok": True})

    async def supla_new_identity(request: web.Request) -> web.Response:
        data = await body(request)
        if str(data.get("confirm") or "").strip().upper() != NEW_IDENTITY_WORD:
            raise ManagerError(f"nowa tożsamość wymaga potwierdzenia słowem {NEW_IDENTITY_WORD}")
        manager.request_new_identity()
        return web.json_response({"ok": True})

    async def qr(request: web.Request) -> web.Response:
        """Zdjęcie kodu QR: limit rozmiaru przed odczytem treści i to samo ograniczenie równoległych dekodowań
        (QR_FRAME_SLOTS, wątki) co przy klatkach podglądu - zdjęcia nie mogą zająć całej pamięci łącznika."""
        too_big = web.json_response({"error": "za duże zdjęcie (najwyżej 30 MB)"}, status=413)
        if (request.content_length or 0) > qr_codes.PHOTO_MAX_BYTES:
            return too_big
        if frame_slots.locked():
            return web.json_response({"error": "odczyt innego zdjęcia w toku - spróbuj za chwilę", "busy": True}, status=429)
        async with frame_slots:
            photo = bytearray()
            async for chunk in request.content.iter_chunked(64 * 1024):
                photo += chunk
                if len(photo) > qr_codes.PHOTO_MAX_BYTES:
                    return too_big
            code = await asyncio.to_thread(decode_matter_qr, bytes(photo))
        return web.json_response({"code": code})

    async def qr_frame(request: web.Request) -> web.Response:
        """Jedna klatka podglądu aparatu (skanowanie na żywo bez BarcodeDetector w przeglądarce).

        Lekkie: limit rozmiaru, odstęp między klatkami, najwyżej QR_FRAME_SLOTS dekodowań naraz poza pętlą
        zdarzeń. Brak kodu to zwykła odpowiedź (`code: null`), nie błąd; odczytany kod nie trafia do dziennika.
        """
        too_big = web.json_response({"error": "za duża klatka obrazu"}, status=413)
        if (request.content_length or 0) > qr_codes.FRAME_MAX_BYTES:
            return too_big
        key = request.cookies.get(SESSION_COOKIE) or str(request.remote)
        now = time.monotonic()
        if now - frame_last.get(key, 0.0) < QR_FRAME_MIN_GAP_SEC or frame_slots.locked():
            return web.json_response({"error": "za często - następna klatka za chwilę", "busy": True}, status=429)
        if len(frame_last) > 200:
            for old in [k for k, t in frame_last.items() if now - t > 60]:
                del frame_last[old]
        frame_last[key] = now
        data = bytearray()
        async for chunk in request.content.iter_chunked(64 * 1024):
            data += chunk
            if len(data) > qr_codes.FRAME_MAX_BYTES:
                return too_big
        async with frame_slots:
            code, other = await asyncio.to_thread(qr_codes.decode_matter_frame, bytes(data))
        return web.json_response({"code": code, "other": other}, headers={"Cache-Control": "no-store"})

    async def qr_check(request: web.Request) -> web.Response:
        """Treść kodu QR odczytana w przeglądarce (BarcodeDetector): czy to poprawny kod parowania Matter."""
        text = (await body(request)).get("text", "")
        if not isinstance(text, str) or len(text) > qr_codes.TEXT_MAX_LEN:
            return web.json_response({"code": None, "other": True})
        code, other = qr_codes.matter_code([text])
        return web.json_response({"code": code, "other": other}, headers={"Cache-Control": "no-store"})

    # --- zapisane kody parowania (pairing_codes.py) ------------------------------------------------
    # Wszystko przez POST: strażnik wymaga wtedy hasła panelu (bez hasła - tylko podgląd), zgodnego Origin
    # i JSON-a. Sam kod wychodzi z łącznika tylko w odpowiedzi na wyraźne żądanie (Pokaż, Kopiuj, obraz QR,
    # pobranie listy), bez zapisu w pamięci przeglądarki (no-store); w dzienniku tylko numer wpisu.

    def code_entry(request: web.Request) -> str:
        entry_id = request.match_info["entry_id"]
        if not PAIRING_CODE_ID.fullmatch(entry_id):
            raise ManagerError("nie ma takiego zapisanego kodu")
        return entry_id

    def require_password() -> None:
        if not auth.configured:   # strażnik już to zapewnia dla POST - tu na wypadek zmiany tras
            raise web.HTTPForbidden(text='{"error": "kody parowania wymagają hasła panelu"}', content_type="application/json")

    async def pairing_codes_settings(request: web.Request) -> web.Response:
        enabled = (await body(request)).get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("enabled musi być wartością true/false")
        manager.set_pairing_codes_enabled(enabled)
        return web.json_response({"ok": True, "enabled": enabled})

    async def pairing_code_add(request: web.Request) -> web.Response:
        require_password()
        data = await body(request)
        code = data.get("code")
        if not isinstance(code, str):
            raise ValueError("code musi być tekstem")
        entry = manager.add_pairing_code(int(str(data.get("node_id", ""))), code)
        return web.json_response({"ok": True, "id": entry.id})

    async def pairing_code_reveal(request: web.Request) -> web.Response:
        require_password()
        await body(request)
        entry_id = code_entry(request)
        revealed = manager.reveal_pairing_code(entry_id)
        log.info("panel: odczytano zapisany kod parowania (wpis %s) z %s", entry_id, request.remote)
        return web.json_response(revealed, headers={"Cache-Control": "no-store"})

    async def pairing_code_qr(request: web.Request) -> web.Response:
        require_password()
        await body(request)
        entry_id = code_entry(request)
        png = await asyncio.to_thread(qr_codes.encode_qr_png, manager.pairing_code_qr(entry_id))
        log.info("panel: obraz kodu QR zapisanego kodu parowania (wpis %s) dla %s", entry_id, request.remote)
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-store"})

    async def pairing_code_remove(request: web.Request) -> web.Response:
        require_password()
        await body(request)
        manager.remove_pairing_code(code_entry(request))
        return web.json_response({"ok": True})

    async def pairing_codes_export(request: web.Request) -> web.Response:
        require_password()
        await body(request)
        log.info("panel: pobrano listę zapisanych kodów parowania (%s)", request.remote)
        return web.json_response(
            manager.export_pairing_codes(),
            dumps=lambda data: json.dumps(data, ensure_ascii=False, indent=2),
            headers={"Content-Disposition": 'attachment; filename="kody-parowania-matter.json"',
                     "Cache-Control": "no-store"},
        )

    async def backup_create(request: web.Request) -> web.Response:
        await body(request)
        request_backup(config_dir, backup_dir)
        log.info("panel: zlecono ręczną kopię zapasową")
        return web.json_response({"ok": True})

    async def backup_download(request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        folder = backup_folder(request.query.get("source", "backups"))
        # Tylko nazwy w formacie skryptu kopii - żadnych ścieżek z zewnątrz.
        if folder is None or not BACKUP_NAME.fullmatch(name) or not (folder / name).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(
            folder / name,
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        )

    # --- odtworzenie i stan początkowy (maintenance.py, host/maintenance.sh) --------------------------

    def confirmed(value: Any, word: str) -> bool:
        return str(value or "").strip().upper() == word

    async def maintenance_restore(request: web.Request) -> web.Response:
        data = await body(request)
        scope = str(data.get("scope") or "full")
        if scope == "full" and not confirmed(data.get("confirm"), mt.RESTORE_WORD):
            raise ManagerError(f"odtworzenie wymaga potwierdzenia słowem {mt.RESTORE_WORD}")
        source, name = str(data.get("source") or ""), str(data.get("name") or "")
        folder = backup_folder(source)
        if folder is None or not BACKUP_NAME.fullmatch(name) or not (folder / name).is_file():
            raise ManagerError("nie ma takiej kopii")
        summary = await asyncio.to_thread(mt.check_archive, folder / name)
        if scope == "identity" and not summary.has_identity:
            raise ManagerError("w tej kopii nie ma tożsamości SUPLA")
        mt.request_restore(config_dir, source, name, scope)
        log.warning("panel: zlecono odtworzenie kopii %s (%s)", name, scope)
        return web.json_response({"ok": True, "summary": summary.as_dict()})

    async def maintenance_upload(request: web.Request) -> web.Response:
        """Kopia z przeglądarki: zapis strumieniowy z limitem, kontrola zawartości, zlecenie dla hosta."""
        scope = request.query.get("scope", "full")
        if scope not in ("full", "identity"):
            raise ManagerError("zakres: full albo identity")
        if scope == "full" and not confirmed(request.query.get("confirm"), mt.RESTORE_WORD):
            raise ManagerError(f"odtworzenie wymaga potwierdzenia słowem {mt.RESTORE_WORD}")
        if config_dir is None:
            raise ManagerError("odtworzenie wymaga katalogu konfiguracji na dysku")
        mt.check_ready(config_dir)   # przed zapisem: nie nadpisujemy kopii czekającej na hosta
        length = request.content_length
        if length is not None and length > upload_limit:
            raise ManagerError(f"plik jest za duży (najwyżej {upload_limit // (1024 * 1024)} MB)")
        if upload_lock.locked():
            raise ManagerError("inna kopia jest właśnie wysyłana")
        async with upload_lock:
            free = (await asyncio.to_thread(shutil.disk_usage, config_dir)).free
            if free < (length or upload_limit) + UPLOAD_FREE_MARGIN:
                raise ManagerError("za mało miejsca na dysku na wysłaną kopię")
            part = config_dir / mt.UPLOAD_PART
            size = 0
            try:
                with part.open("wb") as out:
                    os.chmod(part, 0o600)
                    async for chunk in request.content.iter_chunked(UPLOAD_CHUNK):
                        size += len(chunk)
                        if size > upload_limit:
                            raise ManagerError(f"plik jest za duży (najwyżej {upload_limit // (1024 * 1024)} MB)")
                        await asyncio.to_thread(out.write, chunk)
                if size == 0:
                    raise ManagerError("pusty plik")
                summary = await asyncio.to_thread(mt.check_archive, part)
                if scope == "identity" and not summary.has_identity:
                    raise ManagerError("w tej kopii nie ma tożsamości SUPLA")
                part.replace(config_dir / mt.UPLOAD_NAME)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            try:
                mt.request_restore(config_dir, "upload", "upload", scope)
            except mt.MaintenanceError:
                mt.clear_upload(config_dir)
                raise
        log.warning("panel: wysłano kopię do odtworzenia (%d B, %s)", size, scope)
        return web.json_response({"ok": True, "summary": summary.as_dict()})

    async def maintenance_factory(request: web.Request) -> web.Response:
        data = await body(request)
        if not confirmed(data.get("confirm"), mt.FACTORY_WORD):
            raise ManagerError(f"stan początkowy wymaga potwierdzenia słowem {mt.FACTORY_WORD}")
        keep_identity = data.get("keep_identity", True) is not False
        keep_thread = data.get("keep_thread", True) is not False
        mt.request_factory(config_dir, keep_identity, keep_thread)
        log.warning("panel: zlecono stan początkowy (tożsamość SUPLA: %s, sieć Thread: %s)",
                    "zostaje" if keep_identity else "usuwana", "zostaje" if keep_thread else "usuwana")
        return web.json_response({"ok": True})

    # --- import kopii bramki ESP (esp_upload.py, host/maintenance.sh -> host/import-esp.sh) -----------------

    def esp_existing_yaml() -> str | None:
        path = manager.config_path
        try:
            return path.read_text(encoding="utf-8") if path is not None and path.exists() else None
        except OSError:
            return None

    def esp_conditions() -> list[dict[str, Any]]:
        return esp_upload.preconditions(manager.config, manager.core.matter is not None, len(manager._matter_nodes()),
                                        auth.configured, mt.host_units(config_dir))

    def esp_stamp() -> tuple[int, int, int] | None:
        info = esp_upload.staged_info(config_dir)
        return (info.st_mtime_ns, info.st_size, info.st_ino) if info is not None else None

    async def esp_import_view() -> dict[str, Any]:
        esp_upload.expire(config_dir)
        stamp = esp_stamp()
        # Tryb wybiera użytkownik podczas wysyłania. Nie zakładaj pełnego importu po zmianie pliku.
        if stamp != esp_staged["stamp"]:
            esp_staged.update(stamp=None, preview=None)
        return esp_upload.view(config_dir, manager.config, manager.core.matter is not None,
                               len(manager._matter_nodes()), auth.configured,
                               esp_staged["preview"] if stamp is not None else None)

    async def esp_import_upload(request: web.Request) -> web.Response:
        """Kopia bramki ESP z przeglądarki: zapis z limitem (0600), kontrola i podgląd. Niczego jeszcze nie zleca."""
        if config_dir is None:
            raise ManagerError("import wymaga katalogu konfiguracji na dysku")
        if esp_upload.host_state(mt.host_units(config_dir)) != "ok":
            raise ManagerError("import z panelu wymaga zleceń dla hosta (M2S_HOST_MAINTENANCE=1) - opis w sekcji importu")
        modes = request.query.getall("network_only", ["0"])
        if modes not in (["0"], ["1"]):
            raise ManagerError("nieprawidłowy tryb importu")
        network_only = modes == ["1"]
        if network_only:
            esp_upload.check_network_only(config_dir)
        mt.check_ready(config_dir)   # nie podmieniamy pliku, gdy zlecenie czeka albo trwa
        limit = esp_upload.UPLOAD_MAX
        length = request.content_length
        if length is not None and length > limit:
            raise ManagerError(f"plik jest za duży jak na kopię bramki ESP (najwyżej {limit // 1024} kB)")
        if upload_lock.locked():
            raise ManagerError("inny plik jest właśnie wysyłany")
        async with upload_lock:
            part = config_dir / esp_upload.UPLOAD_PART
            chunks: list[bytes] = []
            size = 0
            try:
                async for chunk in request.content.iter_chunked(UPLOAD_CHUNK):
                    size += len(chunk)
                    if size > limit:
                        raise ManagerError(f"plik jest za duży jak na kopię bramki ESP (najwyżej {limit // 1024} kB)")
                    chunks.append(chunk)
                if size == 0:
                    raise ManagerError("pusty plik")
                data = b"".join(chunks)
                plan = await asyncio.to_thread(
                    esp_upload.plan_for, data, esp_existing_yaml(), network_only=network_only,
                )
                result = esp_upload.preview(plan)
                if not plan.ok:
                    esp_upload.clear(config_dir)   # także plik czekający z poprzedniej wysyłki
                    esp_staged.update(stamp=None, preview=None)
                    log.warning("panel: kopia bramki ESP odrzucona (%d problemów)", len(plan.problems))
                    return web.json_response({"ok": False, "preview": result})
                fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                with os.fdopen(fd, "wb") as out:
                    os.fchmod(out.fileno(), 0o600)
                    out.write(data)
                part.replace(esp_upload.staged_path(config_dir))
            except BaseException:
                part.unlink(missing_ok=True)
                raise
        esp_staged.update(stamp=esp_stamp(), preview=result)
        log.warning("panel: wysłano kopię bramki ESP do importu (%d B, firmware %s) - czeka na potwierdzenie",
                    size, result["firmware"])
        return web.json_response({"ok": True, "preview": result, "conditions": esp_conditions()})

    async def esp_import_start(request: web.Request) -> web.Response:
        """Potwierdzenie importu: kontrola pliku i warunków jeszcze raz, potem zlecenie dla hosta."""
        data = await body(request)
        if data.get(esp_upload.ESP_OFF_FIELD) is not True:
            raise ManagerError("potwierdź, że bramka ESP jest odłączona od zasilania i nie będzie już włączana")
        with_wifi = data.get("with_wifi") is True
        if config_dir is None:
            raise ManagerError("import wymaga katalogu konfiguracji na dysku")
        if upload_lock.locked():
            raise ManagerError("inny plik jest właśnie wysyłany")
        async with upload_lock:
            esp_upload.check_conditions(esp_conditions())
            mt.check_ready(config_dir)
            esp_upload.expire(config_dir)
            raw = await asyncio.to_thread(esp_upload.read_staged, config_dir)
            preview = esp_staged["preview"]
            network_only = data.get("network_only", False)
            if not preview or network_only is not preview["network_only"]:
                raise ManagerError("tryb importu nie zgadza się z podglądem - wyślij plik ponownie")
            if network_only:
                esp_upload.check_network_only(config_dir, with_wifi)
            plan = await asyncio.to_thread(esp_upload.plan_for, raw, esp_existing_yaml(), with_wifi, network_only)
            if not plan.ok:
                esp_upload.clear(config_dir)
                raise ManagerError("kopia odrzucona: " + "; ".join(plan.problems[:5]))
            if esp_stamp() != esp_staged["stamp"]:
                raise ManagerError("plik zmienił się po podglądzie - wyślij plik ponownie")
            esp_upload.request_import(config_dir, with_wifi, network_only)
        log.warning("panel: zlecono import kopii bramki ESP (firmware %s, sieć Wi-Fi: %s)",
                    plan.firmware[:40], "tak" if with_wifi else "nie")
        return web.json_response({"ok": True})

    async def esp_import_cancel(request: web.Request) -> web.Response:
        if upload_lock.locked():
            raise ManagerError("trwa wysyłanie lub sprawdzanie pliku")
        view = await esp_import_view()
        if view["pending"] or view["running"]:
            raise ManagerError("import jest już przekazany hostowi - plik usunie host")
        esp_upload.clear(config_dir)
        esp_staged.update(stamp=None, preview=None)
        log.info("panel: wysłana kopia bramki ESP usunięta (anulowano)")
        return web.json_response({"ok": True})

    # --- aktualizacja bramki (gateway_update.py, host/panel-update.sh) ------------------------------------

    async def gateway_update_start(request: web.Request) -> web.Response:
        data = await body(request)
        gu.request_update(config_dir, manager.updates.info(), data.get("target"), auth.configured)
        log.warning("panel: zlecono aktualizację bramki %s -> %s", manager.updates.current, data.get("target"))
        return web.json_response({"ok": True})

    async def gateway_update_automatic(request: web.Request) -> web.Response:
        data = await body(request)
        enabled = data.get("enabled")
        gu.set_auto_update(config_dir, enabled, auth.configured)
        log.info("panel: automatyczne aktualizacje bramki %s", "włączone" if enabled else "wyłączone")
        return web.json_response({"ok": True})

    async def gateway_update_check(request: web.Request) -> web.Response:
        """„Sprawdź teraz”: jedno zapytanie o najnowsze wydanie (najwyżej raz na minutę)."""
        await body(request)
        now = time.monotonic()
        if now - update_checked["at"] < UPDATE_CHECK_GAP_SEC:
            raise ManagerError("sprawdzanie najwyżej raz na minutę")
        update_checked["at"] = now
        if not await manager.updates.check():
            raise ManagerError("nie udało się odczytać najnowszego wydania z GitHuba (sieć albo limit zapytań) - spróbuj później")
        return web.json_response({"ok": True, "version": manager.updates.info()})

    async def gateway_update_log(request: web.Request) -> web.Response:
        return web.json_response({"text": gu.read_log(config_dir)}, headers={"Cache-Control": "no-store"})

    async def log_view(request: web.Request) -> web.Response:
        source = request.query.get("source", "bridge")
        if source not in ("bridge", "matter"):
            raise ValueError("source: bridge albo matter")
        count = int(request.query.get("lines", "300"))
        data = await asyncio.to_thread(logs.read, source, count)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def energy_list(request: web.Request) -> web.Response:
        data = await asyncio.to_thread(manager.energy_meters)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def energy_view(request: web.Request) -> web.Response:
        channel = int(request.match_info["channel"])
        view = request.query.get("view", "24h")
        anchor = request.query.get("at") or None
        if anchor is not None and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", anchor):
            raise ValueError("at: RRRR, RRRR-MM albo RRRR-MM-DD")
        data = await asyncio.to_thread(manager.energy_view, channel, view, anchor)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def thread_map_get(request: web.Request) -> web.Response:
        data = await manager.thread_map_view(refresh=False)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def thread_map_refresh(request: web.Request) -> web.Response:
        await body(request)
        data = await manager.thread_map_view(refresh=True)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def zigbee_permit(request: web.Request) -> web.Response:
        data = await body(request)
        name = data.get("name") or ""
        if not isinstance(name, str):
            raise ValueError("name musi być tekstem")
        seconds = data.get("seconds", 300)
        if isinstance(seconds, bool) or not isinstance(seconds, int):
            raise ValueError("seconds musi być liczbą")
        await manager.start_zigbee_join(seconds, str(data.get("target") or "channel"), name)
        return web.json_response({"ok": True})

    async def z2s_operation(request: web.Request) -> web.Response:
        if not request.secure and not local_request(request):
            return web.json_response({"error": "Przesłanie kopii Zigbee wymaga HTTPS."}, status=403)
        if request.content_length is None or request.content_length > 24576:
            raise ManagerError("Wymagana kopia zb_storage 16 KiB.")
        if request.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ManagerError("Prześlij kopię bez kompresji.")
        try:
            raw = await request.content.readexactly(request.content_length)
            data = json.loads(raw, parse_constant=_reject_constant)
        except (asyncio.IncompleteReadError, ValueError, RecursionError):
            raise ManagerError("Nieprawidłowe dane importu Z2S.") from None
        if not isinstance(data, dict):
            raise ManagerError("Oczekiwano obiektu JSON.")
        try:
            message = await manager.z2s.run(manager, data, rollback=request.path.endswith("/rollback-z2s"))
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        return web.json_response({"ok": True, "message": message})

    async def zigbee_setup(request: web.Request) -> web.Response:
        data = await body(request)
        mode = data.get("mode")
        if mode == "new":
            channel = data.get("channel")
            if isinstance(channel, bool) or not isinstance(channel, int):
                raise ValueError("channel musi być liczbą 11-26")
            await manager.zigbee_setup_new(channel)
            return web.json_response({"ok": True})
        if mode == "takeover":
            names = data.get("names")
            if names is not None and not isinstance(names, str):
                raise ValueError("names: treść pliku configuration.yaml albo devices.yaml Zigbee2MQTT")
            summary = await manager.zigbee_takeover(data.get("backup"), names)
            return web.json_response({"ok": True, "summary": summary})
        raise ValueError("mode: new albo takeover")

    async def zigbee_setup_zip(request: web.Request) -> web.Response:
        if (request.content_length or 0) > MAX_Z2M_ZIP:
            raise ManagerError("ZIP przekracza 8 MiB")
        raw = bytearray()
        async for chunk in request.content.iter_chunked(UPLOAD_CHUNK):
            if len(raw) + len(chunk) > MAX_Z2M_ZIP:
                raise ManagerError("ZIP przekracza 8 MiB")
            raw.extend(chunk)
        try:
            backup, names, devices = await asyncio.to_thread(read_z2m_zip, bytes(raw))
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        summary = await manager.zigbee_takeover(backup, names, devices=devices)
        return web.json_response({"ok": True, "summary": summary})

    async def zigbee_names(request: web.Request) -> web.Response:
        data = await body(request)
        text = data.get("text")
        if not isinstance(text, str):
            raise ValueError("text: treść pliku configuration.yaml albo devices.yaml Zigbee2MQTT")
        try:
            names = z2m_names(text)
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        return web.json_response({"ok": True, "found": len(names), "added": await manager.import_zigbee_names(names)})

    async def zigbee_energy_scan(request: web.Request) -> web.Response:
        await body(request)
        return web.json_response(await manager.zigbee_energy_scan())

    async def zigbee_channel(request: web.Request) -> web.Response:
        data = await body(request)
        channel = data.get("channel")
        if isinstance(channel, bool) or not isinstance(channel, int):
            raise ValueError("channel musi być liczbą 11-26")
        await manager.zigbee_change_channel(channel)
        return web.json_response({"ok": True})

    async def zigbee_devices(request: web.Request) -> web.Response:
        """Wszystkie urządzenia sieci Zigbee (także bez kanału SUPLA) - tylko odczyt."""
        return web.json_response(manager.zigbee_devices_view(), headers={"Cache-Control": "no-store"})

    async def zigbee_map_get(request: web.Request) -> web.Response:
        data = await manager.zigbee_map_view(refresh=False)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def zigbee_map_refresh(request: web.Request) -> web.Response:
        await body(request)
        data = await manager.zigbee_map_view(refresh=True)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    def radio_id(request: web.Request) -> str:
        box_id = request.match_info["box_id"]
        if not re.fullmatch(r"[0-9a-f]{12}", box_id):
            raise ValueError("niepoprawny identyfikator pudełka")
        return box_id

    async def radios_view(request: web.Request) -> web.Response:
        return web.json_response(manager.radios.view(), headers={"Cache-Control": "no-store"})

    async def radio_adopt(request: web.Request) -> web.Response:
        # cert_sha256: odcisk certyfikatu pokazany w panelu - przejęcie przypina dokładnie ten certyfikat
        # Obowiązkowy: bez niego przejęcie przypięłoby dowolny certyfikat, który akurat odpowie pod adresem z mDNS.
        # console_fingerprint: odcisk przepisany z konsoli pudełka - zamiast cert_sha256, gdy pudełko miało już
        # przypięty inny certyfikat (reset albo podszycie się; panel nie podpowiada wtedy odcisku).
        data = await body(request)
        cert, typed = data.get("cert_sha256"), data.get("console_fingerprint")
        if not (isinstance(cert, str) and cert) and not (isinstance(typed, str) and typed):
            return web.json_response({"error": "brak odcisku certyfikatu pudełka (cert_sha256) - odśwież stronę i porównaj "
                                      "odcisk z konsolą pudełka"}, status=400)
        message = await manager.radios.adopt(radio_id(request), cert if isinstance(cert, str) and cert else None,
                                             typed if isinstance(typed, str) and typed else None)
        return web.json_response({"ok": True, "message": message})

    async def radio_release(request: web.Request) -> web.Response:
        await body(request)
        return web.json_response({"ok": True, "message": await manager.radios.release(radio_id(request))})

    async def radio_reboot(request: web.Request) -> web.Response:
        await body(request)
        await manager.radios.reboot(radio_id(request))
        return web.json_response({"ok": True, "message": "Pudełko uruchamia się ponownie."})

    async def radio_antenna(request: web.Request) -> web.Response:
        data = await body(request)
        message = await manager.radios.set_antenna(radio_id(request), data.get("active", ""))
        return web.json_response({"ok": True, "message": message})

    async def radio_ota(request: web.Request) -> web.Response:
        box_id = radio_id(request)
        image = await request.read()
        return web.json_response({"ok": True, "message": await manager.radios.ota(box_id, image)})

    async def radio_thread(request: web.Request) -> web.Response:
        data = await body(request)
        channel, name, dataset = data.get("channel"), data.get("network_name"), data.get("dataset")
        if channel is not None and (isinstance(channel, bool) or not isinstance(channel, int)):
            raise ValueError("channel musi być liczbą 11-26")
        if name is not None and not isinstance(name, str):
            raise ValueError("network_name musi być tekstem")
        if dataset is not None and not isinstance(dataset, str):
            raise ValueError("dataset musi być tekstem (hex)")
        plan = await manager.radios.prepare_thread(
            radio_id(request), str(data.get("mode", "")), channel or None, (name or "").strip() or None,
            (dataset or "").strip() or None, bool(data.get("force")),
        )
        manager.radios.start_switch(plan)
        return web.json_response({"ok": True})

    async def radio_zigbee(request: web.Request) -> web.Response:
        # {"use": true} - to pudełko jest radiem Zigbee bramki; {"use": false} - żadne.
        use = (await body(request)).get("use", True)
        if not isinstance(use, bool):
            raise ValueError("use musi być true albo false")
        box_id = radio_id(request)
        if not use and manager.radios.store.zigbee_radio != box_id:
            raise ValueError("to pudełko nie jest radiem Zigbee bramki")
        return web.json_response({"ok": True, "message": manager.radios.set_zigbee_radio(box_id if use else None)})

    async def radio_diagnostics(request: web.Request) -> web.Response:
        box_id = radio_id(request)
        data = await manager.radios.refresh_diagnostics(box_id)
        if data is None:
            raise ManagerError("nie udało się odczytać diagnostyki pudełka")
        return web.json_response(data, headers={
            "Content-Disposition": f'attachment; filename="m2s-radio-{box_id}-diagnostyka.json"',
            "Cache-Control": "no-store",
        })

    # --- aktualizacje urządzeń (device_updates.py) --------------------------

    def node_id_of(request: web.Request) -> int:
        raw = request.match_info["node_id"]
        if not raw.isdigit() or len(raw) > 20:
            raise ManagerError("błędny numer węzła")
        return int(raw)

    async def device_updates_get(request: web.Request) -> web.Response:
        return web.json_response(manager.device_updates_view(), headers={"Cache-Control": "no-store"})

    async def device_updates_check(request: web.Request) -> web.Response:
        data = await body(request)
        node = data.get("node_id")
        if node is not None and not (isinstance(node, (int, str)) and str(node).isdigit()):
            raise ValueError("node_id musi być numerem węzła")
        await manager.device_update_check(None if node is None else int(node))
        return web.json_response({"ok": True, **manager.device_updates_view()})

    async def device_update_start(request: web.Request) -> web.Response:
        data = await body(request)
        if data.get("confirm") is not True:
            raise ManagerError("aktualizacja wymaga potwierdzenia")
        local = data.get("local", False)
        if not isinstance(local, bool):
            raise ValueError("local musi być true albo false")
        await manager.device_update_start(node_id_of(request), local=local)
        log.info("panel: zlecono aktualizację firmware węzła %s%s", request.match_info["node_id"], " z pliku" if local else "")
        return web.json_response({"ok": True, **manager.device_updates_view()})

    async def device_update_cancel(request: web.Request) -> web.Response:
        await body(request)
        manager.device_update_cancel()
        return web.json_response({"ok": True, **manager.device_updates_view()})

    async def zigbee_update_settings(request: web.Request) -> web.Response:
        manager.zigbee_update_settings(await body(request))
        return web.json_response({"ok": True, **manager.device_updates_view()})

    async def zigbee_update_file(request: web.Request) -> web.Response:
        node_id = node_id_of(request)
        if request.content_length is None or request.content_length > ZIGBEE_OTA_FILE_MAX:
            raise ManagerError(f"plik za duży (najwyżej {ZIGBEE_OTA_FILE_MAX // (1024 * 1024)} MB) albo bez długości")
        data = await request.read()
        name = request.headers.get("X-File-Name", "")[:200]
        offer = manager.zigbee_update_upload(node_id, data, unquote(name) if name else None)
        return web.json_response({"ok": True, "file": offer, **manager.device_updates_view()})

    async def zigbee_update_file_remove(request: web.Request) -> web.Response:
        await body(request)
        manager.zigbee_update_remove_file(node_id_of(request))
        return web.json_response({"ok": True, **manager.device_updates_view()})

    async def device_update_forget(request: web.Request) -> web.Response:
        await body(request)
        manager.device_update_forget()
        return web.json_response({"ok": True, **manager.device_updates_view()})

    # --- strona /dev (dev_report.py, redact.py) -----------------------------------------------------
    # Tylko odczyt: przegląd, dane diagnostyczne i dzienniki po ukryciu sekretów (zawsze) i danych prywatnych
    # (domyślnie). Łącznik niczego nie wysyła - zgłoszenie i podgląd na żywo wysyła przeglądarka do usługi
    # strony wgrywania (jedyny dodatkowy adres w CSP tej strony). Jedyna zmiana stanu: poziom dziennika.

    def dev_panel_info(request: web.Request) -> dict[str, Any]:
        mode = tls.info().get("mode") if tls is not None else None
        return {"password": auth.configured, "tls": mode if mode and mode != "off" else None,
                "debug_until": dev_debug["until"]}

    def dev_anonymize(request: web.Request) -> bool:
        return request.query.get("anon", "1") != "0"

    async def dev_page(request: web.Request) -> web.Response:
        html, csp = html_with_csp(resources.files("m2s_bridge").joinpath("web_dev.html").read_text(encoding="utf-8"),
                                  request.host, dev_report.DIAG_SITE)
        return web.Response(text=html, content_type="text/html", headers={
            "Cache-Control": "no-store", "Content-Security-Policy": csp, "X-Robots-Tag": "noindex"})

    async def dev_overview(request: web.Request) -> web.Response:
        nodes = []
        for node_id, node in sorted(manager.core.nodes.items()):
            s = dev_report.node_summary(node_id, node)
            in_use = any(d.node_id == node_id for d in manager.config.devices)
            nodes.append({"node_id": str(node_id), "zigbee": is_zigbee(node_id),
                          "label": " ".join(str(v) for v in (s["vendor"], s["product"]) if v) or "?",
                          "title": manager._node_title(node_id), "channel": in_use, "available": s["available"]})
        level = logging.getLevelName(logging.getLogger("m2s_bridge").getEffectiveLevel())
        return web.json_response({
            "sections": dev_report.overview(manager, dev_panel_info(request)),
            "tls": tls_status(request),
            "nodes": nodes,
            "log_level": level, "debug_until": dev_debug["until"], "debug_max_sec": dev_report.DEBUG_MAX_SEC,
            "auth": auth.configured,
            "service": {"site": dev_report.DIAG_SITE, "upload": dev_report.DIAG_UPLOAD, "live_send": dev_report.LIVE_SEND,
                        "live_end": dev_report.LIVE_END, "live_view": dev_report.LIVE_VIEW,
                        "max_bytes": dev_report.REPORT_MAX_BYTES},
        }, headers={"Cache-Control": "no-store"})

    async def dev_report_get(request: web.Request) -> web.Response:
        anonymize = dev_anonymize(request)
        node_raw = request.query.get("node", "")
        if node_raw and (not node_raw.isdigit() or len(node_raw) > 20):
            raise ManagerError("błędny numer węzła")
        node_id = int(node_raw) if node_raw else None
        only = request.query.get("only") == "node"
        if only and node_id is None:
            raise ManagerError("wybierz urządzenie")
        redactor = dev_report.redactor_for(manager, anonymize, password)
        text = await dev_report.build_report(manager, dev_panel_info(request), redactor, node_id, only)
        headers = {"Cache-Control": "no-store"}
        if request.query.get("download") == "1":
            name = ("matter2supla-zrzut-" + node_raw if only else "matter2supla-diag") + ("-anon" if anonymize else "")
            headers["Content-Disposition"] = f'attachment; filename="{name}.txt"'
        log.info("panel: dane diagnostyczne /dev (%s%s) dla %s", "anonimizowane" if anonymize else "pełne",
                 f", węzeł {node_id}" if node_id is not None else "", request.remote)
        return web.Response(text=text, content_type="text/plain", charset="utf-8", headers=headers)

    async def dev_mqtt(request: web.Request) -> web.Response:
        published = dict(getattr(manager.core, "_published", {}))
        return web.json_response({"connected": manager.mqtt is not None, "prefix": manager.config.mqtt.topic_prefix,
                                  "topics": dict(sorted(published.items()))}, headers={"Cache-Control": "no-store"})

    async def dev_live_get(request: web.Request) -> web.Response:
        session = request.query.get("s", "")
        if not dev_report.LIVE_ID.fullmatch(session):
            raise ManagerError("brak identyfikatora podglądu")

        def position(name: str) -> int | None:
            raw = request.query.get(name, "")
            return int(raw) if raw.lstrip("-").isdigit() and len(raw) < 20 else None

        anonymize = dev_anonymize(request)
        redactor = dev_report.redactor_for(manager, anonymize, password, dev_live.redactor(session, anonymize))
        data = await asyncio.to_thread(dev_report.live_chunk, redactor, position("b"), position("m"),
                                       request.query.get("matter", "1") != "0")
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    def dev_restore_level() -> None:
        logging.getLogger("m2s_bridge").setLevel(logging.NOTSET)
        dev_debug.update(until=None, handle=None)
        log.info("panel: szczegółowy dziennik łącznika wyłączony")

    async def dev_log_level(request: web.Request) -> web.Response:
        """Szczegółowy dziennik łącznika (DEBUG) na czas diagnozy - sam wraca po DEBUG_MAX_SEC; bez zapisu."""
        level = (await body(request)).get("level")
        if level not in ("debug", "default"):
            raise ValueError("level: debug albo default")
        if dev_debug["handle"] is not None:
            dev_debug["handle"].cancel()
        if level == "debug":
            logging.getLogger("m2s_bridge").setLevel(logging.DEBUG)
            dev_debug["until"] = time.time() + dev_report.DEBUG_MAX_SEC
            dev_debug["handle"] = asyncio.get_running_loop().call_later(dev_report.DEBUG_MAX_SEC, dev_restore_level)
            log.info("panel: szczegółowy dziennik łącznika włączony na %d min (%s)", dev_report.DEBUG_MAX_SEC // 60,
                     request.remote)
        else:
            dev_restore_level()
        return web.json_response({"ok": True, "log_level": logging.getLevelName(
            logging.getLogger("m2s_bridge").getEffectiveLevel()), "debug_until": dev_debug["until"]})

    async def diagnostics(request: web.Request) -> web.Response:
        node_id = int(request.match_info["node_id"])
        dump = manager.diagnostics(node_id, full=request.query.get("full") == "1")
        filename = f"zigbee-{ieee_of(node_id).replace(':', '')}.json" if is_zigbee(node_id) else f"matter-node-{node_id}.json"
        return web.json_response(
            dump,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD_BYTES)
    app.on_response_prepare.append(_security_headers)
    app.add_routes(
        [
            web.get("/", index),
            web.get("/login", login_form),
            web.post("/login", login),
            web.post(SETUP_PASSWORD_PATH, setup_password),
            web.post("/api/logout", logout),
            web.get("/api/state", state),
            web.get("/api/tls/ca.crt", ca_download),
            web.get("/api/ble-phone/ws", ble_phone_ws),
            web.post("/api/ble-phone/advert", ble_phone_advert),
            web.post("/api/ble-phone/probe", ble_phone_probe),
            web.get("/api/tls/ca.pem", ca_download),
            web.get("/api/logs", log_view),
            web.get("/api/energy", energy_list),
            web.get("/api/energy/{channel}", energy_view),
            web.get("/api/thread-map", thread_map_get),
            web.post("/api/thread-map/refresh", thread_map_refresh),
            web.get("/api/zigbee/devices", zigbee_devices),
            web.get("/api/zigbee-map", zigbee_map_get),
            web.post("/api/zigbee-map/refresh", zigbee_map_refresh),
            web.post("/api/zigbee/permit", zigbee_permit),
            web.post("/api/zigbee/setup", zigbee_setup),
            web.post(Z2M_ZIP_PATH, zigbee_setup_zip),
            web.post("/api/zigbee/import-z2s", z2s_operation),
            web.post("/api/zigbee/rollback-z2s", z2s_operation),
            web.post("/api/zigbee/names", zigbee_names),
            web.post("/api/zigbee/energy-scan", zigbee_energy_scan),
            web.post("/api/zigbee/channel", zigbee_channel),
            web.get("/api/nodes/{node_id}/diagnostics", diagnostics),
            web.get("/dev", dev_page),
            web.get("/api/dev/overview", dev_overview),
            web.get("/api/dev/report", dev_report_get),
            web.get("/api/dev/mqtt", dev_mqtt),
            web.get("/api/dev/live", dev_live_get),
            web.post("/api/dev/log-level", dev_log_level),
            web.get("/api/device-updates", device_updates_get),
            web.post("/api/device-updates/check", device_updates_check),
            web.post("/api/device-updates/forget", device_update_forget),
            web.post("/api/device-updates/cancel", device_update_cancel),
            web.post("/api/device-updates/zigbee", zigbee_update_settings),
            web.post("/api/device-updates/{node_id}/start", device_update_start),
            web.post("/api/device-updates/{node_id}/file", zigbee_update_file),
            web.post("/api/device-updates/{node_id}/file-remove", zigbee_update_file_remove),
            web.get("/api/radios", radios_view),
            web.get("/api/radios/{box_id}/diagnostics", radio_diagnostics),
            web.post("/api/radios/{box_id}/adopt", radio_adopt),
            web.post("/api/radios/{box_id}/release", radio_release),
            web.post("/api/radios/{box_id}/reboot", radio_reboot),
            web.post("/api/radios/{box_id}/antenna", radio_antenna),
            web.post("/api/radios/{box_id}/ota", radio_ota),
            web.post("/api/radios/{box_id}/thread", radio_thread),
            web.post("/api/radios/{box_id}/zigbee", radio_zigbee),
            web.get("/api/backups/{name}", backup_download),
            web.get("/api/update/log", gateway_update_log),
            web.get("/api/actions", actions_get),
            web.post("/api/remotes/{node_id}/bindings", remote_bindings),
            web.post("/api/remotes/{node_id}/name", remote_name),
            web.post("/api/remotes/{node_id}/remove", remote_remove),
            web.post("/api/remotes/{node_id}/restore", remote_restore),
            web.post("/api/remotes/{node_id}/copy", remote_copy),
            web.post("/api/remotes/{node_id}/test", remote_test),
            web.post("/api/rules", rule_save),
            web.post("/api/level-rules", level_rule_save),
            web.post("/api/rules/{rule_id}/remove", rule_remove),
            web.post("/api/rules/{rule_id}/enable", rule_enable),
            web.post("/api/rules/{rule_id}/test", rule_test),
            web.post("/api/notify/account", notify_account),
            web.post("/api/notify/account/clear", notify_account_clear),
            web.post("/api/notify/settings", notify_settings),
            web.post("/api/notify/test", notify_test),
            web.post("/api/notify/rules", notify_rule_save),
            web.post("/api/notify/rules/{rule_id}/remove", notify_rule_remove),
            web.post("/api/notify/rules/{rule_id}/enable", notify_rule_enable),
            web.post("/api/commission", commission),
            web.post("/api/backups", backup_create),
            web.post("/api/maintenance/restore", maintenance_restore),
            web.post(RESTORE_UPLOAD_PATH, maintenance_upload),
            web.post("/api/maintenance/factory", maintenance_factory),
            web.post(ESP_UPLOAD_PATH, esp_import_upload),
            web.post("/api/maintenance/esp-import/start", esp_import_start),
            web.post("/api/maintenance/esp-import/cancel", esp_import_cancel),
            web.post("/api/update/start", gateway_update_start),
            web.post("/api/update/automatic", gateway_update_automatic),
            web.post("/api/update/check", gateway_update_check),
            web.post("/api/qr", qr),
            web.post(QR_FRAME_PATH, qr_frame),
            web.post("/api/qr/check", qr_check),
            web.post("/api/pairing-codes", pairing_code_add),
            web.post("/api/pairing-codes/settings", pairing_codes_settings),
            web.post("/api/pairing-codes/export", pairing_codes_export),
            web.post("/api/pairing-codes/{entry_id}/reveal", pairing_code_reveal),
            web.post("/api/pairing-codes/{entry_id}/qr", pairing_code_qr),
            web.post("/api/pairing-codes/{entry_id}/remove", pairing_code_remove),
            web.post("/api/supla", supla_account),
            web.post("/api/supla/new-identity", supla_new_identity),
            web.post("/api/thread-dataset", thread_dataset),
            web.post("/api/wifi", wifi_set),
            web.post("/api/wifi/remove", wifi_remove),
            web.post("/api/dtsu/{action:settings|check|save|channel}", dtsu_action),
            web.post("/api/midea/{action:settings|discover|pair|refresh|command|rename|forget|channels}", midea_action),
            web.post("/api/devices", add_device),
            web.post("/api/groups", group_create),
            web.post("/api/names", node_name),
            web.post("/api/groups/{name}/members", group_members),
            web.post("/api/groups/{name}/members/add", group_add_member),
            web.post("/api/virtual", virtual_create),
            web.post("/api/virtual/{name}/remove", virtual_remove),
            web.post("/api/devices/{name}/command", device_command),
            web.post("/api/devices/{name}/caption", device_caption),
            web.post("/api/devices/{name}/identify", device_identify),
            web.post("/api/devices/{name}/startup", device_startup),
            web.post("/api/devices/{name}/settings", device_setting),
            web.post("/api/devices/{name}/settings/read", device_settings_read),
            web.post("/api/devices/{name}/transition", device_transition),
            web.post("/api/nodes/{node_id}/max-brightness", node_max_brightness),
            web.post("/api/nodes/{node_id}/zigbee-reconfigure", zigbee_reconfigure),
            web.post("/api/devices/{name}/light", device_light),
            web.post("/api/devices/{name}/cover", device_cover),
            web.post("/api/devices/{name}/replace", device_replace),
            web.post("/api/devices/{name}/detach", device_detach),
            web.post("/api/devices/{name}/remove-supla", device_remove_supla),
            web.post("/api/devices/{name}/to-group", device_to_group),
            web.post("/api/nodes/{node_id}/remove", node_remove),
        ]
    )
    return app


class PanelServer:
    """Działający panel: serwer aiohttp, gniazdo HTTP/HTTPS i okresowe odnawianie certyfikatu."""

    def __init__(self, runner: web.AppRunner, listener: PanelListener, tls: PanelTls | None) -> None:
        self.runner, self.listener, self.tls = runner, listener, tls
        self._task: asyncio.Task[None] | None = None
        if tls is not None and tls.enabled:
            self._task = asyncio.create_task(self._refresh_loop())

    async def _refresh_loop(self) -> None:
        assert self.tls is not None
        while True:
            await asyncio.sleep(TLS_REFRESH_SEC if self.tls.context is not None else 60)
            await asyncio.to_thread(self.tls.refresh)

    async def cleanup(self) -> None:
        if self._task is not None:
            self._task.cancel()
        await self.listener.close()
        await self.runner.cleanup()


def panel_tls_from_env(manager: Manager) -> PanelTls | None:
    config_dir = manager.config_path.parent if manager.config_path else None
    try:
        settings = TlsSettings.from_env(fallback_dir=config_dir)
    except TlsError as err:
        # Błędna wartość w .env: panel ma ruszyć (inaczej nie byłoby jak tego poprawić), ale głośno.
        log.error("https: %s - panel działa tylko po HTTP", err)
        return None
    return PanelTls(settings)


async def start_web(manager: Manager, password: str | None) -> PanelServer:
    config = manager.config.web
    check_web_security(config, password)
    backup_dir = Path(os.environ.get("M2S_BACKUP_DIR", "/backups"))
    update_dir = Path(os.environ.get("M2S_UPDATE_BACKUP_DIR", "/backups-update"))
    try:
        upload_limit = int(os.environ.get("M2S_RESTORE_MAX_MB", "")) * 1024 * 1024 or mt.MAX_UPLOAD_BYTES
    except ValueError:
        upload_limit = mt.MAX_UPLOAD_BYTES
    # Obok devices.yaml: katalog konfiguracji jest trwały i zapisywalny dla łącznika.
    session_file = manager.config_path.parent / SESSION_FILE_NAME if manager.config_path else None
    tls = panel_tls_from_env(manager)
    if tls is not None:
        await asyncio.to_thread(tls.refresh)
    runner = web.AppRunner(
        create_app(manager, password, backup_dir, session_file, update_dir, upload_limit, tls), access_log=None,
        keepalive_timeout=KEEPALIVE_TIMEOUT,
    )
    await runner.setup()
    names = web_host_names(config.host)
    listener = PanelListener(runner.server, tls, lambda host: host_allowed(host, names))
    try:
        await listener.start(config.host, config.port)
    except BaseException:
        await runner.cleanup()
        raise
    scheme = "https" if tls is not None and tls.context is not None else "http"
    log.info("panel WWW: %s://%s:%d%s", scheme, config.host, config.port,
             " (http:// z sieci przekierowuje na https://)" if scheme == "https" else "")
    if tls is not None and tls.ca is not None and tls.ca.ca_cert is not None:
        log.info("panel WWW: odcisk SHA-256 urzędu certyfikacji bramki: %s", tls.ca.ca_fingerprint)
    return PanelServer(runner, listener, tls)

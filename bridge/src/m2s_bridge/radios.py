# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełka radiowe w sieci: router graniczny Thread na ESP32 z Wi-Fi (`radio-firmware/`).

Kontrakt (API w wersji 1) opisuje `radio-firmware/README.md`:
- mDNS: usługa `_m2s-radio._tcp` z rekordami TXT (`id` z adresu MAC, `kind`, `fw`, `chip`, `api`,
  `claimed`, `role`, `net`, `xp`, `ch`); pudełko w sieci Thread ogłasza też standardowe `_meshcop._udp`,
- HTTP: `GET /api/status` bez tokenu; przejęcie `POST /api/claim` + potwierdzenie dowolnym zapytaniem
  z tokenem w 60 s (tu: `GET /api/claim`); dataset, nowa sieć, diagnostyka, OTA i restart z tokenem.

Łącznik zapamiętuje pudełko po `id` w `config/radios.json` (0600, zapis atomowy, poza repozytorium,
w kopii zapasowej razem z `config/`). Token nie trafia do odpowiedzi API ani do dziennika: jest tylko
w pliku, a `logs.add_secret` wycina go z dziennika pokazywanego w panelu.

Adres pudełka jest przypięty: zapytania (także bez tokenu) idą pod adres z przejęcia, a nie pod adres
z ostatniego ogłoszenia mDNS - ogłoszenie z cudzym `id` może nadać każdy w sieci lokalnej. Nowy adres
z mDNS łącznik przyjmuje dopiero wtedy, gdy pudełko pod nim udowodni znajomość tokenu (`GET /api/prove`,
HMAC z losowym nonce, bez wysyłania tokenu). Pudełko ze starszym firmware (bez `prove`) zmienia adres
tylko po potwierdzeniu w panelu. Pudełko z `prove` przed pierwszym zapytaniem z tokenem pod danym
adresem też musi dać poprawny dowód (wynik ważny `PROOF_TTL_SEC`, kasowany po błędzie połączenia
albo odrzuceniu tokenu).

Moduł widzi też inne routery graniczne Thread w sieci lokalnej (`_meshcop._udp`: Apple, Google,
DIRIGERA, `otbr`) - tylko do informacji w panelu.

Zakres tej wersji: pudełka rodzaju `thread-br`. Inne rodzaje (np. przyszły koordynator Zigbee) są
pokazywane jako „nieobsługiwane w tej wersji” - miejscem na ich obsługę jest `SUPPORTED_KINDS`.
Nic z tego modułu nie było uruchomione z prawdziwym pudełkiem (stan: testy z atrapą HTTP i mDNS).
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import struct
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import host_net, logs

log = logging.getLogger(__name__)

SERVICE_TYPE = "_m2s-radio._tcp.local."
MESHCOP_TYPE = "_meshcop._udp.local."
KIND_THREAD = "thread-br"
SUPPORTED_KINDS = (KIND_THREAD,)
API_VERSION = 1      # wersja kontraktu, którą zna ten łącznik
MIN_API_VERSION = 1  # pudełko ze starszym API trzeba zaktualizować
FILE_NAME = "radios.json"
FIRMWARE_PROJECT = "m2s_thread_br"
ATTACHED_ROLES = ("child", "router", "leader")

STATUS_POLL_SEC = 30.0
DIAG_POLL_SEC = 120.0
MISSING_AFTER_SEC = 120.0
HTTP_TIMEOUT_SEC = 8.0
OTA_TIMEOUT_SEC = 300.0
BUSY_RETRIES = 3
BUSY_DELAY_SEC = 1.0
ATTACH_TIMEOUT_SEC = 120.0
ATTACH_POLL_SEC = 3.0
DISCOVERY_RETRY_SEC = (5.0, 300.0)
MAX_OTA_BYTES = 4 * 1024 * 1024
PROOF_TTL_SEC = 600.0       # jak długo dowód tokenu pod danym adresem jest ważny bez ponownego sprawdzenia
MOVE_RETRY_SEC = 300.0      # co ile ponawiać dowód pod adresem, który go nie dał
CLAIM_CONFIRM_RETRIES = 3   # 500 storage_failed przy potwierdzeniu przejęcia: ponowienia (w 60 s przejęcia wstępnego)
OTA_CONFIRM_SEC = 300.0     # jak długo po OTA czekać na powrót pudełka (zapytanie z tokenem potwierdza obraz)
MAX_BOXES = 64              # najwięcej pudełek z ogłoszeń mDNS w pamięci (przejęte zawsze zostają)
MAX_BORDER_ROUTERS = 64     # najwięcej routerów granicznych `_meshcop._udp`
ADVERT_TTL_SEC = 3600.0     # ogłoszenie nieodnawiane tak długo znika z pamięci (przejęte pudełka zostają)
MAX_TEXT = 64               # najdłuższy tekst z TXT/nazwy usługi trzymany w pamięci
MAX_ADDRESSES = 8
PROVE_CONTEXT = "m2s-prove-v1"

ID_RE = re.compile(r"[0-9a-f]{12}")
TOKEN_RE = re.compile(r"[0-9a-f]{64}")
HEX_RE = re.compile(r"(?:[0-9a-fA-F]{2})+")

# Układy w nagłówku obrazu ESP-IDF (esp_app_format.h, esp_chip_id_t) - do kontroli pliku OTA przed wysłaniem.
CHIP_IDS = {0x0D: "esp32c6", 0x17: "esp32c5", 0x10: "esp32h2", 0x09: "esp32s3"}

# Komunikaty dla kodów błędów pudełka (README, „Kontrakt dla łącznika”).
ERRORS = {
    "unauthorized": "pudełko odrzuciło token - było zresetowane albo przejęte przez kogoś innego",
    "unclaimed": "pudełko nie ma właściciela (było zresetowane) - przejmij je ponownie",
    "busy": "pudełko jest zajęte (stos Thread nie odpowiedział) - spróbuj za chwilę",
    "already_claimed": "pudełko ma już właściciela",
    "claim_pending": "ktoś właśnie przejmuje to pudełko albo poprzednia próba czeka na potwierdzenie - spróbuj za minutę",
    "claim_window_closed": "okno przejęcia jest zamknięte",
    "no_dataset": "pudełko nie ma sieci Thread",
    "dataset_exists": "pudełko ma już sieć Thread",
    "invalid_tlvs": "pudełko odrzuciło dataset (błędny format TLV)",
    "incomplete_dataset": "dataset jest niepełny (brak klucza sieci, kanału, PAN ID, rozszerzonego PAN ID, "
                          "prefiksu mesh-local albo znacznika czasu)",
    "invalid_hex": "dataset nie jest poprawnym ciągiem szesnastkowym",
    "invalid_json": "pudełko nie zrozumiało zapytania",
    "invalid_channel": "kanał Thread musi być w zakresie 11-26",
    "invalid_network_name": "nazwa sieci Thread ma 1-16 bajtów UTF-8 (np. 16 liter bez polskich znaków albo 8 liter „ż”)",
    "invalid_replace": "pudełko nie zrozumiało zapytania (pole replace musi być true albo false)",
    "method_not_allowed": "pudełko nie obsługuje tej operacji w ten sposób (niezgodna wersja firmware?)",
    "wrong_chip": "plik firmware jest dla innego układu",
    "wrong_project": "plik nie jest firmware pudełka radiowego Matter2Supla",
    "not_an_app_image": "plik nie jest obrazem aplikacji ESP32 (do aktualizacji służy plik *-ota.bin)",
    "image_too_large": "plik firmware jest za duży",
    "image_too_small": "plik firmware jest za mały",
    "image_invalid": "obraz firmware jest uszkodzony",
    "receive_failed": "przesyłanie przerwane",
    "body_too_large": "zapytanie za duże",
    "not_found": "pudełko nie zna tej operacji (starsza wersja firmware?)",
    "has_network": "pudełko ma sieć Thread, więc nie da się go przejąć przez sieć - wpisz unclaim yes w jego "
                   "konsoli szeregowej (to skasuje sieć Thread pudełka) i przejmij je ponownie",
    "rate_limited": "pudełko odrzuca zbyt częste zapytania - spróbuj za kilka sekund",
    "storage_failed": "pudełko nie zapisało właściciela w pamięci - spróbuj ponownie za chwilę",
    "bad_host": "pudełko odrzuciło adres, pod którym łącznik się łączy (nagłówek Host) - połącz się adresem "
                "IP z mDNS albo nazwą .local",
    "bad_origin": "pudełko odrzuciło zapytanie (nagłówek Origin)",
    "invalid_nonce": "pudełko odrzuciło zapytanie o dowód tokenu (niepoprawny nonce)",
}

RESET_HELP = (
    "Żeby je odzyskać, potrzebny jest fizyczny dostęp: podłącz pudełko kablem USB do komputera, otwórz "
    "konsolę szeregową (115200 bodów) i wpisz unclaim yes - albo przytrzymaj przycisk pudełka przez 5 s, "
    "jeśli go ma - albo wgraj firmware od nowa z kasowaniem pamięci. Zwolnienie kasuje też sieć Thread "
    "pudełka; po ponownym przejęciu bramka może wgrać sieć ze swojej kopii. Potem przejmij je w ciągu 15 minut."
)
WINDOW_HELP = (
    "Okno przejęcia jest otwarte przez 15 minut od włączenia pudełka. Odłącz i podłącz jego zasilanie "
    "(albo wpisz claim-window w konsoli szeregowej) i spróbuj ponownie."
)


class RadioError(Exception):
    """Błąd dla użytkownika (treść po polsku, bez tokenu i klucza sieci)."""


class ConfirmRequired(RadioError):
    """Operacja zmienia sieć Thread w sposób, który wymaga wyraźnego potwierdzenia (`force`)."""


class BoxApiError(RadioError):
    def __init__(self, code: str, status: int):
        self.code, self.status = code, status
        super().__init__(ERRORS.get(code, f"pudełko zwróciło błąd {code} (HTTP {status})"))


class BoxUnreachable(RadioError):
    pass


class ProofFailed(RadioError):
    """Pod adresem odpowiada urządzenie, które nie udowodniło znajomości tokenu pudełka."""


def prove_digest(token: str, box_id: str, nonce: str) -> str:
    """Dowód tokenu jak w firmware (`radio-firmware/README.md`, „Dowód tokenu”): HMAC-SHA256 z kluczem
    SHA-256(token jako 64 małe cyfry hex) i treścią `m2s-prove-v1\\n<id>\\n<nonce małymi literami>`."""
    key = hashlib.sha256(token.encode()).digest()
    return hmac.new(key, f"{PROVE_CONTEXT}\n{box_id}\n{nonce.lower()}".encode(), hashlib.sha256).hexdigest()


# --- dataset Thread (TLV) -------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class DatasetInfo:
    """Jawne pola datasetu - bez klucza sieci."""

    channel: int | None
    pan_id: int | None
    ext_panid: str | None
    network_name: str | None
    complete: bool


# Kanał, PAN ID, rozszerzony PAN ID, klucz sieci, prefiks mesh-local, znacznik czasu - jak w firmware
# (`thread_set_dataset`), inaczej pudełko odpowie `incomplete_dataset`.
REQUIRED_TLVS = {0, 1, 2, 5, 7, 14}


def parse_dataset(hex_text: str) -> DatasetInfo:
    """Dataset w postaci `ot-ctl dataset active -x` (TLV szesnastkowo). Błąd - RadioError bez treści."""
    text = (hex_text or "").strip()
    if not HEX_RE.fullmatch(text):
        raise RadioError("dataset musi być ciągiem szesnastkowym (jak wynik ot-ctl dataset active -x)")
    data = bytes.fromhex(text)
    if len(data) > 254:
        raise RadioError("dataset jest za długi (najwyżej 254 bajty)")
    seen: set[int] = set()
    channel = pan_id = None
    ext_panid = name = None
    pos = 0
    while pos < len(data):
        if pos + 2 > len(data):
            raise RadioError("dataset ma uszkodzony format TLV")
        kind, length = data[pos], data[pos + 1]
        value = data[pos + 2:pos + 2 + length]
        if length == 0xFF or len(value) != length:
            raise RadioError("dataset ma uszkodzony format TLV")
        seen.add(kind)
        if kind == 0 and length == 3:
            channel = int.from_bytes(value[1:], "big")
        elif kind == 1 and length == 2:
            pan_id = int.from_bytes(value, "big")
        elif kind == 2 and length == 8:
            ext_panid = value.hex()
        elif kind == 3:
            name = value.decode("utf-8", errors="replace")
        pos += 2 + length
    return DatasetInfo(channel, pan_id, ext_panid, name, REQUIRED_TLVS <= seen)


def describe_dataset(info: DatasetInfo) -> str:
    parts = [f"„{info.network_name}”" if info.network_name else "bez nazwy"]
    if info.channel is not None:
        parts.append(f"kanał {info.channel}")
    if info.ext_panid:
        parts.append(f"rozszerzony PAN ID {info.ext_panid}")
    return ", ".join(parts)


# --- rekordy mDNS -----------------------------------------------------------------------------------

def _short(value: Any, limit: int = MAX_TEXT) -> str:
    return _text(value)[:limit]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


def _props(properties: dict[Any, Any]) -> dict[str, Any]:
    return {_text(k).lower(): v for k, v in (properties or {}).items()}


def _int_or_none(value: Any) -> int | None:
    try:
        return int(_text(value))
    except ValueError:
        return None


def instance_of(name: str, service_type: str) -> str:
    """„Matter2Supla Radio d4e5f6._m2s-radio._tcp.local.” -> „Matter2Supla Radio d4e5f6”."""
    suffix = "." + service_type
    return name[: -len(suffix)] if name.endswith(suffix) else name.rstrip(".")


def _sorted_addresses(addresses: list[Any]) -> list[str]:
    """IPv4 najpierw: API pudełka działa na adresie IPv4 z Wi-Fi, a IPv6 link-local wymaga strefy."""
    return sorted((str(a)[:MAX_TEXT] for a in addresses), key=lambda a: (":" in a, a))[:MAX_ADDRESSES]


@dataclasses.dataclass
class BoxAdvert:
    """Pudełko ogłoszone przez mDNS (`_m2s-radio._tcp`)."""

    instance: str
    id: str
    kind: str
    fw: str
    chip: str
    api: int | None
    port: int
    claimed: bool
    role: str
    network_name: str | None
    ext_panid: str | None
    channel: int | None
    addresses: list[str]
    hostname: str
    seen_at: float
    prove: bool = False  # TXT `prove=1`: firmware zna `GET /api/prove`


def parse_box_record(record: dict[str, Any], now: float | None = None) -> BoxAdvert | None:
    """Rekord z mDNS (`name`, `server`, `port`, `addresses`, `properties`) -> BoxAdvert; None, gdy niezgodny."""
    props = _props(record.get("properties") or {})
    box_id = _text(props.get("id")).lower()
    if not ID_RE.fullmatch(box_id):
        return None
    port = _int_or_none(props.get("port")) or int(record.get("port") or 80)
    if not 0 < port < 65536:
        port = 80
    ext = _text(props.get("xp")).lower() or None
    return BoxAdvert(
        instance=instance_of(str(record.get("name") or ""), SERVICE_TYPE)[:MAX_TEXT],
        id=box_id,
        kind=_short(props.get("kind")) or "unknown",
        fw=_short(props.get("fw")),
        chip=_short(props.get("chip")),
        api=_int_or_none(props.get("api")),
        port=port,
        claimed=_text(props.get("claimed")) == "1",
        role=_short(props.get("role")) or "unknown",
        network_name=_short(props.get("net")) or None,
        ext_panid=ext if ext and re.fullmatch(r"[0-9a-f]{16}", ext) else None,
        channel=_int_or_none(props.get("ch")),
        addresses=_sorted_addresses(record.get("addresses") or []),
        hostname=_short(record.get("server")).rstrip("."),
        seen_at=time.time() if now is None else now,
        prove=_text(props.get("prove")) == "1",
    )


@dataclasses.dataclass
class BorderRouterAdvert:
    """Router graniczny Thread ogłoszony przez `_meshcop._udp` (dowolny producent)."""

    instance: str
    network_name: str | None
    ext_panid: str | None
    vendor: str
    model: str
    thread_version: str
    addresses: list[str]
    seen_at: float


def parse_meshcop_record(record: dict[str, Any], now: float | None = None) -> BorderRouterAdvert:
    """TXT `_meshcop._udp`: `nn` nazwa sieci, `xp` rozszerzony PAN ID (8 bajtów binarnie), `vn`/`mn`
    producent i model, `tv` wersja Thread (klucze z pamięci według specyfikacji Thread / ot-br-posix;
    ogłoszeń innych producentów nie oglądano)."""
    props = _props(record.get("properties") or {})
    xp = props.get("xp")
    ext = None
    if isinstance(xp, (bytes, bytearray)) and len(xp) == 8:
        ext = bytes(xp).hex()
    elif isinstance(xp, (bytes, bytearray, str)) and re.fullmatch(r"[0-9a-fA-F]{16}", _text(xp)):
        ext = _text(xp).lower()  # część implementacji wpisuje tekst szesnastkowy
    return BorderRouterAdvert(
        instance=instance_of(str(record.get("name") or ""), MESHCOP_TYPE)[:MAX_TEXT],
        network_name=_short(props.get("nn")) or None,
        ext_panid=ext,
        vendor=_short(props.get("vn")),
        model=_short(props.get("mn")),
        thread_version=_short(props.get("tv")),
        addresses=_sorted_addresses(record.get("addresses") or []),
        seen_at=time.time() if now is None else now,
    )


# --- plik z pudełkami (config/radios.json) ----------------------------------------------------------

@dataclasses.dataclass
class StoredRadio:
    id: str
    token: str = dataclasses.field(repr=False)
    name: str = ""
    address: str = ""
    port: int = 80
    chip: str = ""
    kind: str = KIND_THREAD
    confirmed: bool = True  # False: token wydany, potwierdzenie przejęcia jeszcze trwa
    adopted_at: float = 0.0
    prove: bool = False     # pudełko dało już poprawny dowód tokenu - od tej pory zawsze go wymagamy


class RadioStore:
    """`radios.json`: przejęte pudełka, to, które jest radiem Thread, i kopia datasetu, który bramka
    wgrała albo utworzyła na pudełku (z kluczem sieci - dlatego plik ma 0600; jest w kopii zapasowej).
    Zwolnienie pudełka kasuje jego sieć Thread, a z tej kopii bramka może ją wgrać ponownie."""

    def __init__(self, path: Path | None):
        self.path = path
        self.radios: dict[str, StoredRadio] = {}
        self.thread_radio: str | None = None
        self.thread_dataset: str | None = None
        self.error: str | None = None
        self.load()

    def load(self) -> None:
        self.radios, self.thread_radio, self.thread_dataset, self.error = {}, None, None, None
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data.get("radios", []):
                radio = StoredRadio(
                    id=str(item["id"]), token=str(item["token"]), name=str(item.get("name", "")),
                    address=str(item.get("address", "")), port=int(item.get("port", 80)),
                    chip=str(item.get("chip", "")), kind=str(item.get("kind", KIND_THREAD)),
                    confirmed=bool(item.get("confirmed", True)), adopted_at=float(item.get("adopted_at", 0)),
                    prove=item.get("prove") is True,
                )
                if not ID_RE.fullmatch(radio.id) or not TOKEN_RE.fullmatch(radio.token):
                    raise ValueError("niepoprawny wpis")
                self.radios[radio.id] = radio
                logs.add_secret(radio.token)
            thread = data.get("thread_radio")
            self.thread_radio = str(thread) if thread in self.radios else None
            saved = data.get("thread_dataset")
            if isinstance(saved, str) and HEX_RE.fullmatch(saved):
                self.thread_dataset = saved.lower()
                logs.add_secret(self.thread_dataset)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            # Bez treści pliku w komunikacie - są w nim tokeny.
            self.radios, self.thread_radio, self.thread_dataset = {}, None, None
            self.error = f"nie można odczytać {self.path.name}: {type(err).__name__}"
            log.error("pudełka radiowe: %s", self.error)

    def save(self) -> None:
        if self.path is None:
            return
        if self.error is not None:
            # Uszkodzonego pliku nie nadpisujemy pustą listą - mogą w nim być jedyne kopie tokenów.
            raise RadioError(f"{self.error} - popraw albo usuń plik, potem uruchom łącznik ponownie")
        data = {
            "version": 1,
            "thread_radio": self.thread_radio,
            "thread_dataset": self.thread_dataset,
            "radios": [dataclasses.asdict(r) for r in sorted(self.radios.values(), key=lambda r: r.id)],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        os.chmod(tmp, 0o600)  # na wypadek nietypowej maski uprawnień
        tmp.replace(self.path)

    def put(self, radio: StoredRadio) -> None:
        logs.add_secret(radio.token)
        self.radios[radio.id] = radio
        self.save()

    def remove(self, box_id: str) -> None:
        self.radios.pop(box_id, None)
        if self.thread_radio == box_id:
            self.thread_radio = None
        self.save()


# --- klient API pudełka ---------------------------------------------------------------------------

class BoxClient:
    """Zapytania do API pudełka. Każde w osobnym połączeniu (bez utrzymywania): pudełko ma tylko
    4 gniazda HTTP. Odpowiedź 503 `busy` jest ponawiana, zapytania GET także po błędzie połączenia.

    aiohttp wysyła `Host` z adresu w URL (IPv4, IPv6 w nawiasach, także ze strefą `%eth0`; port tylko
    gdy inny niż 80) i nie wysyła `Origin` - dokładnie to, czego wymaga firmware.

    `verify` (ustawia RadioService): wywoływane przed pierwszym zapytaniem z tokenem - dowód, że pod
    tym adresem jest nasze pudełko. `on_auth_error`: po błędzie zapytania z tokenem (brak połączenia,
    401/403), żeby następne zapytanie znów wymagało dowodu."""

    def __init__(self, address: str, port: int = 80, token: str | None = None, timeout: float = HTTP_TIMEOUT_SEC):
        host = f"[{address}]" if ":" in address else address
        self.address, self.port = address, port
        self.base = f"http://{host}:{port}"
        self.token = token
        self.timeout = timeout
        self.verify: Callable[[BoxClient], Awaitable[None]] | None = None
        self.on_auth_error: Callable[[], None] | None = None
        self._verified = False

    async def request(
        self, method: str, path: str, *, auth: bool = False, payload: Any = None, data: bytes | None = None,
        timeout: float | None = None, retries: int | None = None,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if auth:
            if not self.token:
                raise RadioError("brak tokenu pudełka - najpierw je przejmij")
            if self.verify is not None and not self._verified:
                await self.verify(self)  # wyjątek = token nie wychodzi pod ten adres
                self._verified = True
            headers["Authorization"] = f"Bearer {self.token}"
            try:
                return await self._send(method, path, headers, payload, data, timeout, retries)
            except BoxUnreachable:
                self._auth_failed()
                raise
            except BoxApiError as err:
                if err.code in ("unauthorized", "unclaimed", "bad_host", "storage_failed"):
                    self._auth_failed()
                raise
        return await self._send(method, path, headers, payload, data, timeout, retries)

    def _auth_failed(self) -> None:
        self._verified = False
        if self.on_auth_error is not None:
            self.on_auth_error()

    async def _send(
        self, method: str, path: str, headers: dict[str, str], payload: Any, data: bytes | None,
        timeout: float | None, retries: int | None,
    ) -> dict[str, Any]:
        import aiohttp

        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
        attempts = (BUSY_RETRIES if retries is None else retries) + 1
        last: RadioError | None = None
        for attempt in range(attempts):
            try:
                connector = aiohttp.TCPConnector(force_close=True)
                client_timeout = aiohttp.ClientTimeout(total=timeout or self.timeout)
                async with aiohttp.ClientSession(connector=connector, timeout=client_timeout) as session:
                    async with session.request(
                        method, self.base + path, headers=headers, json=payload, data=data
                    ) as response:
                        try:
                            body = await response.json(content_type=None)
                        except ValueError:
                            body = None
                        if response.status >= 400:
                            code = body.get("error") if isinstance(body, dict) else None
                            raise BoxApiError(str(code or f"http_{response.status}"), response.status)
                        if not isinstance(body, dict):
                            raise RadioError("pudełko odpowiedziało w nieznanym formacie")
                        return body
            except BoxApiError as err:
                if err.code != "busy" or attempt + 1 >= attempts:
                    raise
                last = err
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
                last = BoxUnreachable(f"brak połączenia z pudełkiem ({type(err).__name__})")
                if method != "GET" or attempt >= 1 or attempt + 1 >= attempts:
                    raise last from None
            await asyncio.sleep(BUSY_DELAY_SEC)
        raise last or RadioError("pudełko nie odpowiada")

    async def status(self) -> dict[str, Any]:
        return await self.request("GET", "/api/status")

    async def claim_state(self) -> dict[str, Any]:
        return await self.request("GET", "/api/claim", auth=bool(self.token))

    async def prove(self, box_id: str, token: str) -> None:
        """`GET /api/prove` z nowym losowym nonce; ProofFailed, gdy odpowiedź nie zgadza się z tokenem.
        Sam token nie jest wysyłany. 404/405 = firmware bez tej funkcji (BoxApiError not_found/...)."""
        nonce = secrets.token_hex(16)
        body = await self.request("GET", f"/api/prove?nonce={nonce}", retries=1)
        proof = body.get("proof")
        if (body.get("id") != box_id or body.get("nonce") != nonce or not isinstance(proof, str)
                or not hmac.compare_digest(proof.encode(), prove_digest(token, box_id, nonce).encode())):
            raise ProofFailed(f"urządzenie pod adresem {self.address} nie potwierdziło tokenu pudełka {box_id}")

    async def claim(self) -> str:
        body = await self.request("POST", "/api/claim", retries=0)
        token = str(body.get("token", ""))
        if not TOKEN_RE.fullmatch(token):
            raise RadioError("pudełko zwróciło nieprawidłowy token")
        return token

    async def dataset(self) -> str | None:
        try:
            body = await self.request("GET", "/api/thread/dataset", auth=True)
        except BoxApiError as err:
            if err.code == "no_dataset":
                return None
            raise
        value = str(body.get("active_tlvs", ""))
        if not HEX_RE.fullmatch(value):
            raise RadioError("pudełko zwróciło nieprawidłowy dataset")
        return value.lower()

    async def set_dataset(self, active_tlvs: str) -> dict[str, Any]:
        return await self.request("PUT", "/api/thread/dataset", auth=True, payload={"active_tlvs": active_tlvs})

    async def form(self, channel: int | None = None, network_name: str | None = None) -> str:
        payload: dict[str, Any] = {}
        if channel:
            payload["channel"] = channel
        if network_name:
            payload["network_name"] = network_name
        body = await self.request("POST", "/api/thread/form", auth=True, payload=payload, retries=0)
        value = str(body.get("active_tlvs", ""))
        if not HEX_RE.fullmatch(value):
            raise RadioError("pudełko zwróciło nieprawidłowy dataset")
        return value.lower()

    async def diagnostics(self) -> dict[str, Any]:
        return await self.request("GET", "/api/thread/diagnostics", auth=True)

    async def ota(self, image: bytes) -> dict[str, Any]:
        return await self.request("POST", "/api/ota", auth=True, data=image, timeout=OTA_TIMEOUT_SEC, retries=0)

    async def reboot(self) -> dict[str, Any]:
        return await self.request("POST", "/api/reboot", auth=True, retries=0)


def check_ota_image(image: bytes, chip: str | None) -> str:
    """Wstępna kontrola pliku `*-ota.bin` przed wysłaniem (pudełko i tak sprawdza go samo).
    Zwraca wersję z opisu aplikacji. Układ według esp_app_format.h (ESP-IDF v5.5): esp_image_header_t
    (24 B, identyfikator układu pod przesunięciem 12), nagłówek segmentu (8 B), esp_app_desc_t (magic
    0xABCD5432 pod 32, wersja pod 48, nazwa projektu pod 80)."""
    if len(image) < 256:
        raise RadioError(ERRORS["image_too_small"])
    if len(image) > MAX_OTA_BYTES:
        raise RadioError(ERRORS["image_too_large"])
    if image[0] != 0xE9 or struct.unpack_from("<I", image, 32)[0] != 0xABCD5432:
        raise RadioError(ERRORS["not_an_app_image"])
    image_chip = CHIP_IDS.get(struct.unpack_from("<H", image, 12)[0])
    if chip and image_chip and image_chip != chip:
        raise RadioError(f"plik firmware jest dla układu {image_chip}, a pudełko ma {chip}")
    project = image[80:112].split(b"\0", 1)[0].decode("ascii", errors="replace")
    if project != FIRMWARE_PROJECT:
        raise RadioError(f"{ERRORS['wrong_project']} (projekt „{project}”)")
    return image[48:80].split(b"\0", 1)[0].decode("ascii", errors="replace")


# --- mDNS (python-zeroconf) -----------------------------------------------------------------------

RecordCallback = Callable[[str, str, "dict[str, Any] | None"], None]


class MdnsDiscovery:
    """Nasłuch `_m2s-radio._tcp` i `_meshcop._udp` przez python-zeroconf (asyncio).

    zeroconf otwiera port 5353 z SO_REUSEADDR i SO_REUSEPORT, więc działa obok avahi i obok mDNS
    kontrolera Matter (źródła zeroconf 0.154, `_utils/net.py`, `new_socket`; avahi nie może mieć
    `disallow-other-stacks=yes`). Domyślnie IPv4 na wszystkich interfejsach - API pudełka działa na
    adresie IPv4 z Wi-Fi.
    """

    def __init__(self, callback: RecordCallback):
        self._callback = callback
        self._zc: Any = None
        self._browser: Any = None
        self._removed: Any = None
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        from zeroconf import ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf

        self._removed = ServiceStateChange.Removed
        self._zc = AsyncZeroconf()
        self._browser = AsyncServiceBrowser(
            self._zc.zeroconf, [SERVICE_TYPE, MESHCOP_TYPE], handlers=[self._on_change]
        )

    def _on_change(self, zeroconf: Any, service_type: str, name: str, state_change: Any) -> None:
        if state_change is self._removed:
            self._callback(service_type, name, None)
            return
        task = asyncio.get_running_loop().create_task(self._resolve(service_type, name))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _resolve(self, service_type: str, name: str) -> None:
        from zeroconf.asyncio import AsyncServiceInfo

        info = AsyncServiceInfo(service_type, name)
        try:
            if not await info.async_request(self._zc.zeroconf, 3000):
                return
        except Exception as err:  # jedna odpowiedź nie może zatrzymać nasłuchu
            log.debug("mDNS: %s: %s", name, err)
            return
        self._callback(service_type, name, {
            "name": name,
            "server": info.server or "",
            "port": info.port or 0,
            "addresses": info.parsed_scoped_addresses(),
            "properties": dict(info.properties or {}),
        })

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._browser is not None:
            await self._browser.async_cancel()
        if self._zc is not None:
            await self._zc.async_close()
        self._zc = self._browser = None


# --- usługa ---------------------------------------------------------------------------------------

EventListener = Callable[[str, dict[str, Any]], "Awaitable[None] | None"]
EVENT_TEXT = {
    "missing": "zniknęło z sieci",
    "back": "znów odpowiada",
    "token_rejected": "odrzuca token bramki",
    "reset": "nie ma właściciela (zresetowane)",
}
TOKEN_PROBLEMS = ("token_rejected", "reset")
OTA_POLL_SEC = 5.0


class RadioService:
    """Wykrywanie, przejęcie i obsługa pudełek; Thread przez pudełko zamiast `otbr`."""

    def __init__(
        self,
        store: RadioStore,
        client_factory: Callable[..., BoxClient] = BoxClient,
        discovery_factory: Callable[[RecordCallback], Any] | None = MdnsDiscovery,
        infra_if: str | None = None,
        otbr_url: str | None = None,
        route_text: Callable[[], str | None] | None = None,
    ):
        self.store = store
        self.client_factory = client_factory
        self.discovery_factory = discovery_factory
        self.infra_if = infra_if if infra_if is not None else (os.environ.get("M2S_INFRA_IF") or None)
        url = os.environ.get("M2S_OTBR_REST", "http://127.0.0.1:8081") if otbr_url is None else otbr_url
        self.otbr_url = url.rstrip("/") or None
        self._route_text = route_text
        self.discovery_state = "disabled" if discovery_factory is None else "starting"
        self.discovery_error: str | None = None
        self.boxes: dict[str, BoxAdvert] = {}             # id -> ostatnie ogłoszenie
        self._box_names: dict[str, str] = {}              # nazwa usługi mDNS -> id (ogłoszenia aktualne)
        self.border_routers: dict[str, BorderRouterAdvert] = {}
        self.status: dict[str, dict[str, Any]] = {}       # id -> ostatni GET /api/status
        self.status_at: dict[str, float] = {}
        self.status_error: dict[str, str] = {}
        self.diagnostics: dict[str, dict[str, Any]] = {}
        self.diagnostics_at: dict[str, float] = {}
        self.problems: dict[str, str] = {}                # id -> missing | token_rejected | reset
        self.listeners: list[EventListener] = []          # punkt zaczepienia dla przyszłych powiadomień
        self.busy: dict[str, str] = {}                    # id -> trwająca operacja
        self.job: dict[str, Any] | None = None            # przełączanie radia Thread (w tle)
        self._job_task: asyncio.Task[None] | None = None
        self._discovery: Any = None
        self._started_at = time.time()
        self.otbr_info: DatasetInfo | None = None        # sieć z dongla USB (otbr), bez klucza - do porównań
        self._proven: dict[str, tuple[str, int, float]] = {}  # id -> adres i port z poprawnym dowodem tokenu, kiedy
        self.moved: dict[str, dict[str, Any]] = {}        # id -> nowy adres z mDNS, jeszcze nieprzyjęty
        self._tasks: set[asyncio.Task[None]] = set()
        # Do przełączania radia Thread - ustawia manager.py.
        self.set_controller_dataset: Callable[[str], Awaitable[None]] | None = None
        self.thread_node_count: Callable[[], int] = lambda: 0

    # --- zdarzenia ---

    async def _emit(self, event: str, box_id: str) -> None:
        info = {"id": box_id, "name": self.name_of(box_id), "event": event, "text": EVENT_TEXT.get(event, event)}
        log.warning("pudełko radiowe %s: %s", info["name"], info["text"])
        for listener in list(self.listeners):
            try:
                result = listener(event, info)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # odbiorca zdarzeń nie może zatrzymać obsługi pudełek
                log.exception("pudełka radiowe: błąd odbiorcy zdarzenia %s", event)

    async def _set_problem(self, box_id: str, problem: str | None) -> None:
        old = self.problems.get(box_id)
        if problem == old:
            return
        if problem is None:
            self.problems.pop(box_id, None)
            if old == "missing":
                await self._emit("back", box_id)
            return
        self.problems[box_id] = problem
        await self._emit(problem, box_id)

    # --- mDNS ---

    def on_record(self, service_type: str, name: str, record: dict[str, Any] | None, now: float | None = None) -> None:
        """Rekord z mDNS albo None (usługa zniknęła). Wywoływane przez MdnsDiscovery i testy."""
        if service_type == SERVICE_TYPE:
            if record is None:
                # Ogłoszenie zostaje w pamięci (ostatni adres do ponownych prób), ale nie jest już aktualne.
                self._box_names.pop(name, None)
                return
            advert = parse_box_record(record, now)
            if advert is None:
                log.debug("mDNS: %s - rekord bez poprawnego id, pomijam", name)
                return
            if not self._room_for(name, advert):
                log.debug("mDNS: za dużo pudełek w pamięci, pomijam %s", advert.id)
                return
            self._box_names[name] = advert.id
            self.boxes[advert.id] = advert
            stored = self.store.radios.get(advert.id)
            if stored is not None:
                self._note_address(stored, advert)
        elif service_type == MESHCOP_TYPE:
            if record is None:
                self.border_routers.pop(instance_of(name, MESHCOP_TYPE), None)
                return
            br = parse_meshcop_record(record, now)
            if br.instance not in self.border_routers and len(self.border_routers) >= MAX_BORDER_ROUTERS:
                oldest = min(self.border_routers.values(), key=lambda b: b.seen_at)
                self.border_routers.pop(oldest.instance, None)
            self.border_routers[br.instance] = br

    def _room_for(self, name: str, advert: BoxAdvert) -> bool:
        """Limit ogłoszeń w pamięci: przy pełnej liście wypada najstarsze nieprzejęte pudełko. Przejęte
        pudełka zawsze zostają (zalewanie ogłoszeniami w sieci lokalnej ich nie wypchnie)."""
        self.expire_adverts(advert.seen_at)
        if advert.id not in self.boxes and len(self.boxes) >= MAX_BOXES:
            spare = [a for i, a in self.boxes.items() if i not in self.store.radios]
            if not spare:
                return False
            self._forget_box(min(spare, key=lambda a: a.seen_at).id)
        if name not in self._box_names and len(self._box_names) >= MAX_BOXES:
            spare_names = [n for n, i in self._box_names.items() if i not in self.store.radios]
            if not spare_names:
                return False
            self._box_names.pop(min(spare_names, key=lambda n: getattr(self.boxes.get(self._box_names[n]), "seen_at", 0.0)))
        return True

    def _forget_box(self, box_id: str) -> None:
        self.boxes.pop(box_id, None)
        for names in [n for n, i in self._box_names.items() if i == box_id]:
            self._box_names.pop(names, None)
        for table in (self.status, self.status_at, self.status_error, self.problems):
            table.pop(box_id, None)

    def expire_adverts(self, now: float | None = None) -> None:
        """Usuwa nieprzejęte pudełka i routery graniczne, których ogłoszenie nie było odnawiane przez
        `ADVERT_TTL_SEC` (i które nie są już ogłaszane)."""
        now = time.time() if now is None else now
        current = set(self._box_names.values())
        for box_id, advert in list(self.boxes.items()):
            if box_id not in self.store.radios and box_id not in current and now - advert.seen_at > ADVERT_TTL_SEC:
                self._forget_box(box_id)
        for instance, br in list(self.border_routers.items()):
            if now - br.seen_at > ADVERT_TTL_SEC:
                self.border_routers.pop(instance, None)

    def _note_address(self, stored: StoredRadio, advert: BoxAdvert) -> None:
        """Ogłoszenie przejętego pudełka pod innym adresem niż przypięty: tylko zapis kandydata. Przyjęcie
        nowego adresu wymaga dowodu tokenu (`_check_moved`) albo potwierdzenia w panelu."""
        if not advert.addresses:
            return
        if stored.address in advert.addresses and stored.port == advert.port:
            self.moved.pop(stored.id, None)
            return
        candidate = (advert.addresses[0], advert.port)
        info = self.moved.get(stored.id)
        if info is not None and (info["address"], info["port"]) == candidate:
            info["prove"] = advert.prove
            return
        self.moved[stored.id] = {"address": candidate[0], "port": candidate[1], "prove": advert.prove,
                                 "state": "pending", "checked_at": 0.0, "error": None}

    async def start_discovery(self) -> None:
        if self.discovery_factory is None:
            self.discovery_state = "disabled"
            return
        discovery = self.discovery_factory(self.on_record)
        await discovery.start()
        self._discovery = discovery
        self.discovery_state, self.discovery_error = "running", None
        log.info("pudełka radiowe: nasłuch mDNS (%s, %s)", SERVICE_TYPE, MESHCOP_TYPE)

    async def run(self) -> None:
        """Nasłuch mDNS (z ponawianiem) i okresowy odczyt stanu pudełek. Błędy nie zatrzymują łącznika."""
        delay = DISCOVERY_RETRY_SEC[0]
        next_discovery = 0.0
        try:
            while True:
                if self.discovery_factory is not None and self._discovery is None and time.monotonic() >= next_discovery:
                    try:
                        await self.start_discovery()
                    except Exception as err:  # brak biblioteki, zajęty port 5353, brak multicastu
                        self.discovery_state, self.discovery_error = "error", f"{type(err).__name__}: {err}"
                        log.warning("pudełka radiowe: mDNS nie działa (%s) - ponowna próba za %.0f s",
                                    self.discovery_error, delay)
                        next_discovery = time.monotonic() + delay
                        delay = min(delay * 2, DISCOVERY_RETRY_SEC[1])
                try:
                    await self.poll_once()
                except Exception:  # odczyt stanu nie może zatrzymać pętli
                    log.exception("pudełka radiowe: błąd odczytu stanu")
                await asyncio.sleep(STATUS_POLL_SEC)
        finally:
            for task in list(self._tasks):
                task.cancel()
            if self._discovery is not None:
                try:
                    await self._discovery.stop()
                except Exception as err:
                    log.debug("mDNS: zatrzymanie: %s", err)
                self._discovery = None

    # --- stan pudełek ---

    def name_of(self, box_id: str) -> str:
        advert = self.boxes.get(box_id)
        stored = self.store.radios.get(box_id)
        return (advert.instance if advert else "") or (stored.name if stored else "") or f"pudełko {box_id}"

    def address_of(self, box_id: str) -> tuple[str, int] | None:
        """Przejęte pudełko: wyłącznie adres przypięty (z przejęcia, dowodu tokenu albo potwierdzenia
        w panelu). Nieprzejęte: adres z ostatniego ogłoszenia mDNS."""
        stored = self.store.radios.get(box_id)
        if stored is not None:
            return (stored.address, stored.port) if stored.address else None
        advert = self.boxes.get(box_id)
        if advert is not None and advert.addresses:
            return advert.addresses[0], advert.port
        return None

    def client(self, box_id: str, with_token: bool = True) -> BoxClient:
        target = self.address_of(box_id)
        if target is None:
            raise RadioError(f"nie znam adresu {self.name_of(box_id)} - pudełko nie jest widoczne w sieci")
        stored = self.store.radios.get(box_id)
        token = stored.token if with_token and stored is not None else None
        client = self.client_factory(target[0], target[1], token)
        if token is not None:
            client.verify = lambda c, b=box_id: self._verify(b, c)
            client.on_auth_error = lambda b=box_id: self._proven.pop(b, None)
        return client

    def _prove_capable(self, box_id: str, stored: StoredRadio) -> bool:
        """Czy wymagać dowodu: pudełko już go kiedyś dało albo stan z przypiętego adresu mówi `prove`."""
        return stored.prove or (self.status.get(box_id) or {}).get("prove") is True

    def _mark_proven(self, stored: StoredRadio, address: str, port: int) -> None:
        self._proven[stored.id] = (address, port, time.monotonic())
        if not stored.prove:
            stored.prove = True
            try:
                self.store.save()
            except (OSError, RadioError) as err:
                log.warning("pudełka radiowe: nie można zapisać pliku: %s", err)

    async def _verify(self, box_id: str, client: BoxClient) -> None:
        """Przed pierwszym zapytaniem z tokenem: dowód, że pod przypiętym adresem jest nasze pudełko."""
        stored = self.store.radios.get(box_id)
        if stored is None or (client.address, client.port) != (stored.address, stored.port):
            raise RadioError("adres pudełka zmienił się w trakcie operacji - spróbuj ponownie")
        cached = self._proven.get(box_id)
        if cached and cached[:2] == (client.address, client.port) and time.monotonic() - cached[2] < PROOF_TTL_SEC:
            return
        if not self._prove_capable(box_id, stored):
            return  # starszy firmware: adres przypięty przy przejęciu albo potwierdzony w panelu
        try:
            await self.client_factory(client.address, client.port, None).prove(box_id, stored.token)
        except BoxApiError as err:
            if err.code in ("not_found", "method_not_allowed") and not stored.prove:
                return  # stan mówił `prove`, ale funkcji nie ma - jak starszy firmware
            raise
        self._mark_proven(stored, client.address, client.port)

    async def _check_moved(self, box_id: str, now: float) -> None:
        """Nowy adres z mDNS: przyjęty po poprawnym dowodzie tokenu; bez `prove` czeka na potwierdzenie."""
        info, stored = self.moved.get(box_id), self.store.radios.get(box_id)
        if info is None or stored is None or not stored.confirmed:
            return
        if info["state"] != "pending" and now - info["checked_at"] < MOVE_RETRY_SEC:
            return
        info["checked_at"] = now
        if not (stored.prove or info["prove"]):
            info["state"] = "confirm"
            return
        try:
            await self.client_factory(info["address"], info["port"], None).prove(box_id, stored.token)
        except BoxApiError as err:
            if err.code in ("not_found", "method_not_allowed") and not stored.prove:
                info["state"] = "confirm"
                return
            self._move_unverified(box_id, info, str(err))
            return
        except RadioError as err:  # ProofFailed, BoxUnreachable
            self._move_unverified(box_id, info, str(err))
            return
        self._move_to(stored, info["address"], info["port"], proven=True)

    def _move_unverified(self, box_id: str, info: dict[str, Any], error: str) -> None:
        if info["state"] != "unverified":
            log.warning("pudełko radiowe %s: ogłoszenie pod adresem %s bez poprawnego dowodu tokenu (%s) - "
                        "bramka zostaje przy adresie %s", self.name_of(box_id), info["address"], error,
                        (self.address_of(box_id) or ("?",))[0])
        info["state"], info["error"] = "unverified", error

    def _move_to(self, stored: StoredRadio, address: str, port: int, proven: bool) -> None:
        old = stored.address
        stored.address, stored.port = address, port
        self.moved.pop(stored.id, None)
        self._proven.pop(stored.id, None)
        if proven:
            self._mark_proven(stored, address, port)
        try:
            self.store.save()
        except (OSError, RadioError) as err:
            log.warning("pudełka radiowe: nie można zapisać nowego adresu: %s", err)
        log.info("pudełko radiowe %s: nowy adres %s (był %s, %s)", self.name_of(stored.id), address, old or "-",
                 "dowód tokenu" if proven else "potwierdzone w panelu")

    async def confirm_address(self, box_id: str) -> str:
        """Przyjęcie nowego adresu z mDNS na prośbę użytkownika. Pudełko z dowodem tokenu musi go dać
        także tutaj; starszy firmware - tylko to samo `id` w `GET /api/status`."""
        stored = self._stored(box_id)
        info = self.moved.get(box_id)
        if info is None:
            raise RadioError("pudełko nie zgłosiło nowego adresu")
        address, port = info["address"], info["port"]
        probe = self.client_factory(address, port, None)
        if stored.prove or info["prove"]:
            try:
                await probe.prove(box_id, stored.token)
            except BoxApiError as err:
                if err.code not in ("not_found", "method_not_allowed") or stored.prove:
                    raise RadioError(f"urządzenie pod adresem {address} nie potwierdziło tokenu ({err}) - adres bez zmian") from None
            except RadioError as err:
                raise RadioError(f"{err} - adres bez zmian") from None
            else:
                self._move_to(stored, address, port, proven=True)
                return f"{self.name_of(box_id)}: nowy adres {address} potwierdzony dowodem tokenu."
        status = await probe.status()
        if status.get("id") != box_id:
            raise RadioError(f"pod adresem {address} odpowiada pudełko o innym identyfikatorze - adres bez zmian")
        self._move_to(stored, address, port, proven=False)
        return (f"{self.name_of(box_id)}: adres zmieniony na {address}. Zaktualizuj firmware pudełka - nowsze "
                "wersje potwierdzają swoją tożsamość same i nie trzeba tego robić ręcznie.")

    async def refresh_status(self, box_id: str, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        if box_id in self.moved:
            await self._check_moved(box_id, now)
        try:
            status = await self.client(box_id, with_token=False).status()
        except BoxApiError as err:
            # 503 busy (stos Thread chwilowo zajęty) i inne odpowiedzi HTTP: pudełko jest w sieci - to nie
            # jest zniknięcie, a ostatni stan zostaje (firmware nie zgłasza wtedy has_dataset: false).
            self.status_error[box_id] = str(err)
            if self.problems.get(box_id) == "missing":
                await self._set_problem(box_id, None)
            return None
        except RadioError as err:
            self.status_error[box_id] = str(err)
            last = self.status_at.get(box_id, self._started_at)
            if box_id in self.store.radios and now - last > MISSING_AFTER_SEC:
                await self._set_problem(box_id, "missing")
            return None
        self.status[box_id], self.status_at[box_id] = status, now
        self.status_error.pop(box_id, None)
        if self.problems.get(box_id) == "missing":
            await self._set_problem(box_id, None)
        return status

    @staticmethod
    def _rejection(state: dict[str, Any]) -> str:
        """Problem po odrzuceniu tokenu. `claim_pending: true` (brak pola = false, starsze firmware) to
        przejęcie wstępne po resecie pudełka - nie stałe odrzucenie: po 60 s wygasa (pudełko bez
        właściciela) albo zostaje zatwierdzone (wtedy `claim_pending: false` i dopiero token_rejected)."""
        if state.get("claimed") is False or state.get("claim_pending") is True:
            return "reset"
        return "token_rejected"

    async def check_token(self, box_id: str) -> bool | None:
        """True/False = token ważny/odrzucony; None = nie wiadomo (brak połączenia)."""
        try:
            state = await self.client(box_id).claim_state()
        except ProofFailed:
            # Pod przypiętym adresem nikt nie zna naszego tokenu: pudełko przejęte przez kogoś innego
            # (albo pod tym adresem jest inne urządzenie) - dla użytkownika to samo co odrzucenie tokenu.
            await self._token_problem(box_id, "unauthorized")
            return False
        except BoxApiError as err:
            if err.code == "unclaimed":  # dowód tokenu: pudełko bez zatwierdzonego właściciela
                await self._set_problem(box_id, "reset")
                return False
            return None
        except RadioError:
            return None
        if state.get("token_valid") is True:
            if self.problems.get(box_id) in TOKEN_PROBLEMS:
                await self._set_problem(box_id, None)
            return True
        await self._set_problem(box_id, self._rejection(state))
        return False

    async def _token_problem(self, box_id: str, code: str) -> None:
        """401/403 z zapytania z tokenem: przy 401 stan przejęcia z `GET /api/claim` rozstrzyga, czy
        pudełko zresetowano (przejęcie wstępne w toku), czy przejął je ktoś inny."""
        if code == "unclaimed":
            await self._set_problem(box_id, "reset")
            return
        try:
            state = await self.client(box_id, with_token=False).claim_state()
        except RadioError:
            state = self.status.get(box_id) or {}  # ostatni stan z GET /api/status (też ma claim_pending)
        await self._set_problem(box_id, self._rejection(state))

    async def refresh_diagnostics(self, box_id: str, now: float | None = None) -> dict[str, Any] | None:
        try:
            data = await self.client(box_id).diagnostics()
        except BoxApiError as err:
            if err.code in ("unauthorized", "unclaimed"):
                await self._token_problem(box_id, err.code)
            return None
        except ProofFailed:
            await self._token_problem(box_id, "unauthorized")
            return None
        except RadioError:
            return None
        if self.problems.get(box_id) in TOKEN_PROBLEMS:
            await self._set_problem(box_id, None)
        self.diagnostics[box_id] = data
        self.diagnostics_at[box_id] = time.time() if now is None else now
        return data

    async def poll_once(self, now: float | None = None) -> None:
        """Stan wszystkich pudełek (bez tokenu); przejętych - ważność tokenu albo diagnostyka radia Thread."""
        now = time.time() if now is None else now
        self.expire_adverts(now)
        if self.otbr_url:
            # Sieć z dongla USB: do oznaczenia „ta sama sieć” na liście routerów granicznych, a po
            # przełączeniu na pudełko - do przypomnienia, że otbr jeszcze działa (host/use-radio-box.sh).
            try:
                self.otbr_info = parse_dataset(await self.otbr_dataset())
            except RadioError:
                self.otbr_info = None  # otbr nie działa albo nie ma sieci - zwykły stan w trybie pudełka
        for box_id in sorted(set(self.boxes) | set(self.store.radios)):
            if box_id in self.busy:
                continue
            status = await self.refresh_status(box_id, now)
            stored = self.store.radios.get(box_id)
            if status is None or stored is None or not stored.confirmed:
                continue
            if box_id == self.store.thread_radio:
                if now - self.diagnostics_at.get(box_id, 0) >= DIAG_POLL_SEC:
                    await self.refresh_diagnostics(box_id, now)
            else:
                await self.check_token(box_id)

    # --- przejęcie ---

    def _advert(self, box_id: str) -> BoxAdvert:
        advert = self.boxes.get(box_id)
        if advert is None:
            raise RadioError("nie widzę takiego pudełka w sieci - sprawdź zasilanie i Wi-Fi pudełka")
        return advert

    @staticmethod
    def _check_supported(kind: str, api: int | None) -> None:
        if kind not in SUPPORTED_KINDS:
            raise RadioError(f"pudełka rodzaju „{kind}” są nieobsługiwane w tej wersji łącznika")
        if api is not None and api > API_VERSION:
            raise RadioError(f"pudełko ma nowsze API (wersja {api}) niż ten łącznik ({API_VERSION}) - zaktualizuj bramkę")
        if api is not None and api < MIN_API_VERSION:
            raise RadioError(f"pudełko ma za stare API (wersja {api}) - zaktualizuj jego firmware")

    async def adopt(self, box_id: str) -> str:
        """Przejęcie: POST /api/claim, zapis tokenu, potwierdzenie GET /api/claim z tokenem."""
        advert = self._advert(box_id)
        self._check_supported(advert.kind, advert.api)
        if box_id in self.busy:
            raise RadioError(f"trwa już operacja: {self.busy[box_id]}")
        stored = self.store.radios.get(box_id)
        self.busy[box_id] = "przejmowanie"
        try:
            if stored is not None and stored.confirmed and await self.check_token(box_id):
                return f"{advert.instance} jest już przejęte przez tę bramkę."
            if not advert.addresses:
                raise RadioError("pudełko nie podało adresu w ogłoszeniu mDNS")
            # Adres z ogłoszenia, pod które poszło przejęcie, zostaje przypięty (zaufanie przy pierwszym
            # kontakcie); token wraca tylko pod adres, który go wydał.
            address, port = advert.addresses[0], advert.port
            try:
                token = await self.client_factory(address, port, None).claim()
            except BoxApiError as err:
                if err.code == "already_claimed":
                    raise RadioError(f"{advert.instance} ma innego właściciela. {RESET_HELP}") from None
                if err.code == "claim_window_closed":
                    raise RadioError(f"{advert.instance}: okno przejęcia jest zamknięte. {WINDOW_HELP}") from None
                if err.code == "has_network":
                    raise RadioError(f"{advert.instance}: {ERRORS['has_network']}.") from None
                raise
            # Token zapisany przed potwierdzeniem: gdyby łącznik padł zaraz po potwierdzeniu, pudełko
            # miałoby właściciela, którego tokenu nikt nie zna.
            radio = StoredRadio(
                id=box_id, token=token, name=advert.instance, address=address, port=port, chip=advert.chip,
                kind=advert.kind, confirmed=False, adopted_at=time.time(),
            )
            self.store.put(radio)
            self.moved.pop(box_id, None)
            self._proven.pop(box_id, None)
            try:
                state = await self._confirm_claim(self.client_factory(address, port, token))
            except RadioError as err:
                self.store.remove(box_id)
                raise RadioError(f"przejęcie niepotwierdzone ({err}) - pudełko wycofa je samo po 60 s, spróbuj ponownie") from None
            if state.get("token_valid") is not True:
                self.store.remove(box_id)
                raise RadioError("pudełko nie potwierdziło przejęcia - spróbuj ponownie za minutę")
            radio.confirmed = True
            self.store.save()
            if advert.prove:
                try:
                    await self.client_factory(address, port, None).prove(box_id, token)
                    self._mark_proven(radio, address, port)
                except RadioError as err:
                    log.warning("pudełko radiowe %s: dowód tokenu po przejęciu nie powiódł się: %s", advert.instance, err)
            self.problems.pop(box_id, None)
            log.info("pudełko radiowe %s (%s) przejęte", advert.instance, box_id)
            text = f"{advert.instance} przejęte. Token jest zapisany w bramce (config/{FILE_NAME}, w kopii zapasowej)."
            if self.store.thread_dataset and advert.ext_panid is None:
                text += (" Bramka ma kopię sieci Thread, którą wcześniej wgrała na pudełko "
                         f"({describe_dataset(parse_dataset(self.store.thread_dataset))}) - możesz ją wgrać ponownie "
                         "(„Wgraj sieć z kopii bramki”), bez parowania urządzeń od nowa.")
            if not advert.prove:
                text += " Firmware pudełka nie potwierdza swojej tożsamości (brak dowodu tokenu) - zaktualizuj je."
            return text
        finally:
            self.busy.pop(box_id, None)

    async def _confirm_claim(self, client: BoxClient) -> dict[str, Any]:
        """`GET /api/claim` z tokenem zatwierdza przejęcie. 500 `storage_failed` (zapis w NVS się nie
        udał, pudełko nadal bez właściciela) da się ponowić w 60 s przejęcia wstępnego."""
        for attempt in range(CLAIM_CONFIRM_RETRIES + 1):
            try:
                return await client.claim_state()
            except BoxApiError as err:
                if err.code != "storage_failed" or attempt >= CLAIM_CONFIRM_RETRIES:
                    raise
            await asyncio.sleep(BUSY_DELAY_SEC)
        raise RadioError("pudełko nie potwierdziło przejęcia")  # nieosiągalne

    async def release(self, box_id: str) -> str:
        """Zapomina pudełko w łączniku. Pudełko zachowuje właściciela do `unclaim yes` w konsoli (to
        kasuje też jego sieć Thread). Kopia datasetu w `radios.json` zostaje."""
        if box_id not in self.store.radios:
            raise RadioError("ta bramka nie przejęła tego pudełka")
        name = self.name_of(box_id)
        was_thread = self.store.thread_radio == box_id
        self.store.remove(box_id)
        self.problems.pop(box_id, None)
        self.diagnostics.pop(box_id, None)
        self.moved.pop(box_id, None)
        self._proven.pop(box_id, None)
        log.info("pudełko radiowe %s zwolnione w łączniku", name)
        text = (f"{name}: bramka zapomniała token. Pudełko nadal uznaje stary token - żeby przejęła je inna "
                "bramka, wpisz unclaim yes w jego konsoli szeregowej albo przytrzymaj jego przycisk przez 5 s. "
                "Uwaga: to kasuje sieć Thread pudełka; jeśli było jedynym routerem granicznym, urządzenia Thread "
                "zostaną bez sieci, dopóki bramka nie przejmie pudełka ponownie i nie wgra sieci z kopii.")
        if was_thread:
            text += (" To było radio Thread bramki - urządzenia Thread działają dalej przez pudełko, ale bramka "
                     "nie widzi już jego stanu i nie zapisze datasetu do kopii zapasowej.")
        return text

    def _stored(self, box_id: str) -> StoredRadio:
        stored = self.store.radios.get(box_id)
        if stored is None or not stored.confirmed:
            raise RadioError("najpierw przejmij to pudełko")
        return stored

    async def reboot(self, box_id: str) -> None:
        self._stored(box_id)
        await self.client(box_id).reboot()
        log.info("pudełko radiowe %s: restart", self.name_of(box_id))

    async def ota(self, box_id: str, image: bytes) -> str:
        stored = self._stored(box_id)
        advert = self.boxes.get(box_id)
        chip = (advert.chip if advert else "") or stored.chip
        version = check_ota_image(image, chip or None)
        if box_id in self.busy:
            raise RadioError(f"trwa już operacja: {self.busy[box_id]}")
        self.busy[box_id] = "aktualizacja firmware"
        try:
            result = await self.client(box_id).ota(image)
        finally:
            self.busy.pop(box_id, None)
        new = result.get("version") or version
        log.info("pudełko radiowe %s: wgrano firmware %s, restart", self.name_of(box_id), new)
        task = asyncio.get_running_loop().create_task(self._confirm_after_ota(box_id, time.monotonic()))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return (f"Wgrano firmware {new}. Pudełko uruchamia się ponownie; jeśli nowa wersja nie połączy się "
                "z Wi-Fi w 10 minut, wróci samo do poprzedniej.")

    async def _confirm_after_ota(self, box_id: str, started: float) -> None:
        """Po OTA: gdy pudełko wróci po restarcie, jedno zapytanie z tokenem (`GET /api/claim`) - firmware
        potwierdza wtedy nowy obraz od razu, zamiast czekać na wygrzanie Wi-Fi."""
        try:
            while time.monotonic() - started < OTA_CONFIRM_SEC:
                await asyncio.sleep(OTA_POLL_SEC)
                if box_id not in self.store.radios:
                    return
                status = await self.refresh_status(box_id)
                uptime = (status or {}).get("uptime_s")
                if not isinstance(uptime, int) or uptime > time.monotonic() - started + OTA_POLL_SEC:
                    continue  # jeszcze stary obraz przed restartem albo brak odpowiedzi
                self._proven.pop(box_id, None)  # po restarcie nowy dowód tokenu
                if await self.check_token(box_id):
                    log.info("pudełko radiowe %s: nowy firmware odpowiada na zapytanie z tokenem", self.name_of(box_id))
                return
            log.warning("pudełko radiowe %s: nie wróciło po aktualizacji w %.0f s", self.name_of(box_id), OTA_CONFIRM_SEC)
        except Exception:  # zadanie w tle nie może zatrzymać łącznika
            log.exception("pudełka radiowe: sprawdzenie po aktualizacji")

    # --- radio Thread ---

    async def thread_dataset(self) -> str:
        """Dataset sieci Thread z pudełka będącego radiem Thread (dla kopii zapasowej)."""
        box_id = self.store.thread_radio
        if box_id is None:
            raise RadioError("żadne pudełko nie jest radiem Thread tej bramki")
        dataset = await self.client(box_id).dataset()
        if dataset is None:
            raise RadioError(f"{self.name_of(box_id)} nie ma sieci Thread")
        if dataset != self.store.thread_dataset:
            self._save_dataset(dataset)
        return dataset

    def _save_dataset(self, dataset: str) -> None:
        """Kopia datasetu radia Thread w `radios.json` (0600, w kopii zapasowej): zwolnienie pudełka
        kasuje jego sieć, a z kopii bramka wgra ją ponownie bez parowania urządzeń."""
        logs.add_secret(dataset)
        self.store.thread_dataset = dataset
        try:
            self.store.save()
        except (OSError, RadioError) as err:
            log.warning("pudełka radiowe: nie można zapisać kopii datasetu: %s", err)

    async def otbr_dataset(self) -> str:
        """Aktywny dataset z działającego `otbr`: REST ot-br-posix `GET /node/dataset/active` z
        `Accept: text/plain` daje TLV szesnastkowo, 204 = brak datasetu (openapi.yaml ot-br-posix,
        gałąź main; z obrazem `openthread/border-router` nieuruchamiane)."""
        import aiohttp

        if not self.otbr_url:
            raise RadioError("adres REST border routera nie jest ustawiony")
        try:
            timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SEC)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(f"{self.otbr_url}/node/dataset/active", headers={"Accept": "text/plain"}) as response:
                    if response.status == 204:
                        raise RadioError("border router otbr nie ma sieci Thread")
                    response.raise_for_status()
                    text = (await response.text()).strip().strip('"')
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
            raise RadioError(
                f"nie udało się odczytać datasetu z otbr ({type(err).__name__}) - czy kontener otbr działa? "
                "Możesz też wkleić dataset ręcznie (docker exec otbr ot-ctl dataset active -x)."
            ) from None
        if not HEX_RE.fullmatch(text):
            raise RadioError("otbr zwrócił dataset w nieznanym formacie - wklej go ręcznie")
        return text.lower()

    def _guard_paired(self, force: bool, what: str) -> None:
        count = self.thread_node_count()
        if count and not force:
            raise ConfirmRequired(
                f"Bramka ma sparowane urządzenia Thread ({count}). {what} - te urządzenia zostaną w dotychczasowej "
                "sieci i trzeba je będzie sparować od nowa. Żeby je zachować, wybierz „Przenieś sieć z dongla USB”."
            )

    async def prepare_thread(self, box_id: str, mode: str, channel: int | None = None,
                             network_name: str | None = None, dataset: str | None = None,
                             force: bool = False) -> dict[str, Any]:
        """Kontrole przed przełączeniem (z pytaniem o potwierdzenie); zwraca plan dla `start_switch`."""
        stored = self._stored(box_id)
        if self.job is not None and self.job.get("running"):
            raise RadioError("przełączanie radia Thread już trwa")
        if self.set_controller_dataset is None:
            raise RadioError("brak połączenia z kontrolerem Matter")
        status = await self.refresh_status(box_id)
        if status is None:
            raise RadioError(f"{self.name_of(box_id)} nie odpowiada")
        thread = status.get("thread") or {}
        name = stored.name or self.name_of(box_id)
        plan: dict[str, Any] = {"box": box_id, "mode": mode, "name": name}
        if mode == "new":
            if channel is not None and not 11 <= channel <= 26:
                raise RadioError(ERRORS["invalid_channel"])
            if network_name is not None and not 1 <= len(network_name.encode("utf-8")) <= 16:
                raise RadioError(ERRORS["invalid_network_name"])
            if thread.get("has_dataset"):
                raise RadioError(
                    f"{name} ma już sieć Thread „{thread.get('network_name')}” (kanał {thread.get('channel')}). "
                    "Wybierz „Użyj sieci pudełka” albo przenieś na pudełko sieć z dongla."
                )
            self._guard_paired(force, "Nowa sieć Thread ma nowy klucz")
            plan.update(channel=channel, network_name=network_name)
        elif mode == "box":
            if not thread.get("has_dataset"):
                raise RadioError(f"{name} nie ma jeszcze sieci Thread - wybierz „Nowa sieć Thread”")
            self._guard_paired(force, "Sieć pudełka to inna sieć niż dotychczasowa")
        elif mode in ("move", "restore", "saved"):
            if mode == "restore" and not dataset:
                raise RadioError("wklej dataset z kopii zapasowej (plik data/otbr/dataset-active.txt)")
            if mode == "saved":
                if not self.store.thread_dataset:
                    raise RadioError("bramka nie ma kopii sieci Thread pudełka")
                source = self.store.thread_dataset
            else:
                source = dataset.strip() if dataset else await self.otbr_dataset()
            info = parse_dataset(source)
            if not info.complete:
                raise RadioError(ERRORS["incomplete_dataset"])
            current = await self.client(box_id).dataset()
            if current is not None and current != source.lower() and not force:
                raise ConfirmRequired(
                    f"{name} ma inną sieć Thread ({describe_dataset(parse_dataset(current))}). Zastąpić ją siecią "
                    f"{describe_dataset(info)}? Urządzenia z dotychczasowej sieci pudełka przestaną działać."
                )
            plan.update(dataset=source.lower())
        else:
            raise RadioError("tryb: new, box, move, restore albo saved")
        return plan

    def start_switch(self, plan: dict[str, Any]) -> asyncio.Task[None]:
        self.job = {"running": True, "box": plan["box"], "mode": plan["mode"], "message": "Przełączanie radia Thread…",
                    "error": None, "done": False, "started": time.time()}
        self._job_task = asyncio.get_running_loop().create_task(self._switch(plan, self.job))
        return self._job_task

    async def _switch(self, plan: dict[str, Any], job: dict[str, Any]) -> None:
        box_id, mode = plan["box"], plan["mode"]
        self.busy[box_id] = "przełączanie radia Thread"
        try:
            client = self.client(box_id)
            if mode == "new":
                job["message"] = "Tworzenie nowej sieci Thread na pudełku…"
                dataset = await client.form(plan.get("channel"), plan.get("network_name"))
            elif mode == "box":
                dataset = await client.dataset()
                if dataset is None:
                    raise RadioError(ERRORS["no_dataset"])
            else:
                job["message"] = "Wysyłanie datasetu do pudełka…"
                dataset = plan["dataset"]
                await client.set_dataset(dataset)
            info = parse_dataset(dataset)
            job["message"] = "Czekam, aż pudełko dołączy do sieci Thread…"
            role = await self._wait_attached(box_id, info.ext_panid)
            job["message"] = "Przekazywanie datasetu kontrolerowi Matter…"
            assert self.set_controller_dataset is not None
            await self.set_controller_dataset(dataset)
            self.store.thread_radio = box_id
            logs.add_secret(dataset)
            self.store.thread_dataset = dataset
            self.store.save()
            self.diagnostics_at.pop(box_id, None)
            log.info("pudełko radiowe %s jest radiem Thread (%s, rola %s)", plan["name"], mode, role)
            job["message"] = f"{plan['name']} jest radiem Thread bramki (sieć {describe_dataset(info)}, rola {role})."
            job["done"] = True
        except RadioError as err:
            job["error"] = str(err)
            log.warning("pudełka radiowe: przełączenie radia Thread nie powiodło się: %s", err)
        except Exception as err:  # błąd kontrolera Matter i inne
            job["error"] = f"{type(err).__name__}: {err}"
            log.exception("pudełka radiowe: przełączenie radia Thread")
        finally:
            job["running"] = False
            self.busy.pop(box_id, None)

    async def _wait_attached(self, box_id: str, ext_panid: str | None) -> str:
        deadline = time.monotonic() + ATTACH_TIMEOUT_SEC
        role = "unknown"
        while True:
            status = await self.refresh_status(box_id)
            thread = (status or {}).get("thread") or {}
            role = str(thread.get("role", "unknown"))
            same = ext_panid is None or str(thread.get("ext_panid", "")).lower() == ext_panid
            if role in ATTACHED_ROLES and same:
                return role
            if time.monotonic() >= deadline:
                raise RadioError(f"pudełko nie dołączyło do sieci Thread w {ATTACH_TIMEOUT_SEC:.0f} s (rola: {role})")
            await asyncio.sleep(ATTACH_POLL_SEC)

    # --- dla mapy i panelu ---

    async def border_router_diagnostics(self, max_age: float = 60.0) -> dict[str, Any] | None:
        """Diagnostyka pudełka będącego radiem Thread (dla mapy sieci); None bez pudełka."""
        box_id = self.store.thread_radio
        if box_id is None:
            return None
        if time.time() - self.diagnostics_at.get(box_id, 0) > max_age:
            await self.refresh_diagnostics(box_id)
        data = self.diagnostics.get(box_id)
        if data is None:
            return None
        advert = self.boxes.get(box_id)
        stored = self.store.radios.get(box_id)
        return {"diagnostics": data, "name": self.name_of(box_id),
                "fw": advert.fw if advert else "", "chip": (advert.chip if advert else "") or (stored.chip if stored else "")}

    def route_check(self) -> dict[str, Any] | None:
        box_id = self.store.thread_radio
        if box_id is None:
            return None
        omr = ((self.status.get(box_id) or {}).get("thread") or {}).get("omr_prefix") or None
        text = self._route_text() if self._route_text is not None else None
        return host_net.diagnose(omr, self.infra_if, text)

    def _counters(self, box_id: str) -> dict[str, Any] | None:
        data = self.diagnostics.get(box_id)
        if not data:
            return None
        mac, mle = data.get("mac_counters") or {}, data.get("mle_counters") or {}
        keys = ("tx_total", "tx_retry", "tx_direct_max_retry_expiry", "tx_err_cca", "rx_total", "rx_err_fcs", "rx_err_other")
        return {**{k: mac.get(k) for k in keys},
                **{k: mle.get(k) for k in ("detached_role", "partition_id_changes", "parent_changes")},
                "at": self.diagnostics_at.get(box_id)}

    def _box_view(self, box_id: str) -> dict[str, Any]:
        advert = self.boxes.get(box_id)
        stored = self.store.radios.get(box_id)
        status = self.status.get(box_id) or {}
        thread = status.get("thread") or {}
        wifi = status.get("wifi") or {}
        kind = (advert.kind if advert else "") or status.get("kind") or (stored.kind if stored else "")
        api = advert.api if advert and advert.api is not None else status.get("api")
        claimed = status["claimed"] if "claimed" in status else (advert.claimed if advert else None)
        notes = []
        if kind and kind not in SUPPORTED_KINDS:
            notes.append(f"Rodzaj „{kind}” jest nieobsługiwany w tej wersji.")
        if isinstance(api, int) and api < MIN_API_VERSION:
            notes.append("Firmware pudełka jest starszy niż wymaga bramka - zaktualizuj go.")
        if isinstance(api, int) and api > API_VERSION:
            notes.append("Firmware pudełka jest nowszy niż ta bramka - zaktualizuj bramkę.")
        prove = bool((stored and stored.prove) or status.get("prove") is True
                     or (advert and advert.prove and stored is None))
        if stored is not None and stored.confirmed and not prove:
            notes.append("Firmware pudełka nie potwierdza swojej tożsamości (brak dowodu tokenu) - zaktualizuj je. "
                         "Do tego czasu nowy adres pudełka trzeba potwierdzać w panelu.")
        moved = self.moved.get(box_id)
        return {
            "id": box_id,
            "name": self.name_of(box_id),
            "kind": kind,
            "supported": kind in SUPPORTED_KINDS,
            "chip": (advert.chip if advert else "") or status.get("chip") or (stored.chip if stored else ""),
            "fw": (advert.fw if advert else "") or status.get("fw") or "",
            "api": api,
            "address": (self.address_of(box_id) or ("", 0))[0],
            "seen_mdns": box_id in self._box_names.values(),
            "seen_at": max(advert.seen_at if advert else 0, self.status_at.get(box_id, 0)) or None,
            "reachable": box_id in self.status and box_id not in self.status_error,
            "error": self.status_error.get(box_id),
            "claimed": claimed,
            "claim_window_s": status.get("claim_window_s"),
            "ours": stored is not None and stored.confirmed,
            "thread_radio": self.store.thread_radio == box_id,
            "problem": self.problems.get(box_id),
            "busy": self.busy.get(box_id),
            "role": thread.get("role") or (advert.role if advert else None),
            "network_name": thread.get("network_name") or (advert.network_name if advert else None),
            "ext_panid": thread.get("ext_panid") or (advert.ext_panid if advert else None),
            "channel": thread.get("channel") or (advert.channel if advert else None),
            "has_dataset": thread.get("has_dataset"),
            "omr_prefix": thread.get("omr_prefix") or None,
            "neighbors": thread.get("neighbors"),
            "children": thread.get("children"),
            "routers": thread.get("routers"),
            "wifi_rssi": wifi.get("rssi") if wifi.get("connected") else None,
            "uptime_s": status.get("uptime_s"),
            "reset_reason": status.get("reset_reason"),
            "heap_min_free": (status.get("heap") or {}).get("min_free"),
            "ota_pending_verify": (status.get("ota") or {}).get("pending_verify"),
            "notes": notes,
            "counters": self._counters(box_id),
            "prove": prove,
            "address_change": None if moved is None or stored is None else {
                "address": moved["address"], "state": moved["state"], "error": moved.get("error"),
            },
        }

    def view(self) -> dict[str, Any]:
        """Stan dla panelu - bez tokenów i datasetów."""
        ids = sorted(set(self.boxes) | set(self.store.radios),
                     key=lambda i: (i not in self.store.radios, self.name_of(i).lower()))
        boxes = [self._box_view(i) for i in ids]
        box_names = {b["name"] for b in boxes}
        ours = next((b["ext_panid"] for b in boxes if b["thread_radio"]), None)
        if ours is None and self.otbr_info is not None:
            ours = self.otbr_info.ext_panid
        routers = [{
            "name": br.instance,
            "network_name": br.network_name,
            "ext_panid": br.ext_panid,
            "vendor": br.vendor,
            "model": br.model,
            "thread_version": br.thread_version,
            "box": br.instance in box_names,
            "same_network": bool(ours and br.ext_panid == ours),
        } for br in sorted(self.border_routers.values(), key=lambda b: b.instance.lower())]
        return {
            "discovery": {"state": self.discovery_state, "error": self.discovery_error},
            "boxes": boxes,
            "border_routers": routers,
            "thread_radio": self.store.thread_radio,
            "store_error": self.store.error,
            "job": self.job,
            "route": self.route_check(),
            "api_version": API_VERSION,
            "otbr_network": None if self.otbr_info is None else {
                "network_name": self.otbr_info.network_name, "channel": self.otbr_info.channel,
                "ext_panid": self.otbr_info.ext_panid,
            },
            "saved_network": self._saved_network(),
        }

    def _saved_network(self) -> dict[str, Any] | None:
        """Kopia sieci Thread w bramce - bez klucza, do przycisku „Wgraj sieć z kopii bramki”."""
        if not self.store.thread_dataset:
            return None
        try:
            info = parse_dataset(self.store.thread_dataset)
        except RadioError:
            return None
        return {"network_name": info.network_name, "channel": info.channel, "ext_panid": info.ext_panid}

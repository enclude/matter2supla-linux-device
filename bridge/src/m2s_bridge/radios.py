# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełka radiowe w sieci: router graniczny Thread albo radio Zigbee na ESP32 z Wi-Fi (`radio-firmware/`).

Kontrakt (API w wersji 2) opisuje `radio-firmware/README.md`:
- mDNS: usługa `_m2s-radio._tcp` z rekordami TXT (`id` z adresu MAC, `kind`, `fw`, `chip`, `api`,
  `proto=https`, `port`, `claimed`, `role`, `net`, `xp`, `ch`); pudełko w sieci Thread ogłasza też
  standardowe `_meshcop._udp`,
- HTTPS (port 443) z certyfikatem, który pudełko wygenerowało przy pierwszym starcie (ECDSA P-256,
  w NVS, przeżywa OTA, nowy dopiero po resecie fabrycznym): `GET /api/status` bez tokenu; przejęcie
  `POST /api/claim` + potwierdzenie dowolnym zapytaniem z tokenem w 60 s (tu: `GET /api/claim`);
  dataset, nowa sieć, diagnostyka, OTA i restart z tokenem.

Certyfikat jest przypięty: przy przejęciu (w oknie przejęcia) łącznik odczytuje certyfikat z uzgadniania
TLS i zapisuje odcisk SHA-256 jego postaci DER razem z tokenem w `config/radios.json` (0600, zapis
atomowy, w kopii zapasowej razem z `config/`). Od tej pory każde połączenie z tym pudełkiem - pod
dowolnym adresem - musi przedstawić ten sam certyfikat (`aiohttp.Fingerprint`, sprawdzane zaraz po
uzgodnieniu TLS, zanim cokolwiek zostanie wysłane), więc token wychodzi wyłącznie w sesji TLS z tym
pudełkiem. Nazwa hosta i urzędy certyfikacji nie mają znaczenia. Nowy adres z mDNS (ogłoszenie może
nadać każdy w sieci lokalnej) łącznik przyjmuje sam, gdy pod nim odpowiada ten sam certyfikat. Inny
certyfikat pod znanym adresem to pudełko po resecie fabrycznym ALBO cudze urządzenie, które się pod nie
podszywa - problem `cert_changed`. Odcisk przypięty dla danego identyfikatora zostaje zapamiętany także po
zwolnieniu (`previous_pins`): przejęcie tego identyfikatora z innym certyfikatem wymaga wpisania odcisku
z konsoli szeregowej pudełka (`console_fingerprint`, co najmniej 16 pierwszych znaków; panel nie podpowiada
go), a wgranie mu sieci Thread bramki (`saved`, `move`, `restore`) - takiego potwierdzenia. Pudełek ze starszym firmware (HTTP, API 1) łącznik nie
przejmuje i nie wysyła im tokenu.

Zaufanie przy pierwszym kontakcie zostaje: kto w chwili przejęcia podszyje się w sieci lokalnej pod
pudełko w oknie przejęcia, dostanie token. Panel pokazuje odcisk certyfikatu przed przejęciem, a pudełko
wypisuje go w konsoli szeregowej (`status`) - ostrożny użytkownik może je porównać.

Token nie trafia do odpowiedzi API ani do dziennika: jest tylko w pliku, a `logs.add_secret` wycina go
z dziennika pokazywanego w panelu.

Moduł widzi też inne routery graniczne Thread w sieci lokalnej (`_meshcop._udp`: Apple, Google,
DIRIGERA, `otbr`) - tylko do informacji w panelu.

Rodzaje pudełek (`SUPPORTED_KINDS`): `thread-br` (router graniczny Thread), `zigbee-ncp` (koordynator
Zigbee na układzie: protokół M2S-ZNCP przez TLS na porcie z TXT `zp`, uwierzytelniony tym samym tokenem;
łączy się z nim radio `m2s-ncp` łącznika, `zncp.py`) i wycofany `zigbee-rcp` (samo radio 802.15.4 dla
serwera Ziggurat: strumień Spinel na porcie z TXT `sp`; łączy się z nim `m2s-bridge radio-link`,
`box_link.py`). Pudełko Zigbee wybrane jako radio Zigbee bramki to `zigbee_radio` w `radios.json`. Inne rodzaje są pokazywane jako
„nieobsługiwane w tej wersji”.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import re
import secrets
import ssl
import stat
import struct
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import host_net, logs

log = logging.getLogger(__name__)

SERVICE_TYPE = "_m2s-radio._tcp.local."
MESHCOP_TYPE = "_meshcop._udp.local."
KIND_THREAD = "thread-br"
KIND_ZIGBEE = "zigbee-rcp"
KIND_ZIGBEE_NCP = "zigbee-ncp"
ZIGBEE_KINDS = (KIND_ZIGBEE, KIND_ZIGBEE_NCP)
SUPPORTED_KINDS = (KIND_THREAD, KIND_ZIGBEE, KIND_ZIGBEE_NCP)
API_VERSION = 2      # wersja kontraktu, którą zna ten łącznik
MIN_API_VERSION = 2  # API 1 = HTTP bez certyfikatu: pudełko trzeba zaktualizować
DEFAULT_PORT = 443
FILE_NAME = "radios.json"
FIRMWARE_PROJECT = "m2s_thread_br"
FIRMWARE_PROJECTS = {KIND_THREAD: FIRMWARE_PROJECT, KIND_ZIGBEE: "m2s_zigbee_rcp",   # nazwa projektu w obrazie OTA
                     KIND_ZIGBEE_NCP: "m2s_zigbee_ncp"}
DEFAULT_SPINEL_PORT = 6638  # strumień Spinel pudełka Zigbee (TLS), gdy ogłoszenie nie podaje `sp`
DEFAULT_ZNCP_PORT = 6639    # protokół M2S-ZNCP pudełka z koordynatorem (TLS), gdy ogłoszenie nie podaje `zp`
ADDON_FILES = {KIND_ZIGBEE: "docker-compose.zigbee-box.yml", KIND_ZIGBEE_NCP: "docker-compose.zigbee-ncp.yml"}
ATTACHED_ROLES = ("child", "router", "leader")

STATUS_POLL_SEC = 60.0      # pudełko ma 1-2 sesje TLS: odczyt stanu raz na minutę w jednym połączeniu
DIAG_POLL_SEC = 120.0
MISSING_AFTER_SEC = 150.0
KEEPALIVE_SEC = 90.0        # połączenie z pudełkiem utrzymywane między odczytami (dłużej niż STATUS_POLL_SEC)
HTTP_TIMEOUT_SEC = 8.0
OTA_TIMEOUT_SEC = 300.0
BUSY_RETRIES = 3
BUSY_DELAY_SEC = 1.0
ATTACH_TIMEOUT_SEC = 120.0
ATTACH_POLL_SEC = 3.0
DISCOVERY_RETRY_SEC = (5.0, 300.0)
MAX_OTA_BYTES = 4 * 1024 * 1024
MOVE_RETRY_SEC = 300.0      # co ile ponawiać sprawdzenie adresu z mDNS, pod którym był inny certyfikat
CLAIM_CONFIRM_RETRIES = 3   # 500 storage_failed przy potwierdzeniu przejęcia: ponowienia (w 60 s przejęcia wstępnego)
OTA_CONFIRM_SEC = 300.0     # jak długo po OTA czekać na powrót pudełka (zapytanie z tokenem potwierdza obraz)
MAX_BOXES = 64              # najwięcej pudełek z ogłoszeń mDNS w pamięci (przejęte zawsze zostają)
MAX_BORDER_ROUTERS = 64     # najwięcej routerów granicznych `_meshcop._udp`
ADVERT_TTL_SEC = 3600.0     # ogłoszenie nieodnawiane tak długo znika z pamięci (przejęte pudełka zostają)
MAX_TEXT = 64               # najdłuższy tekst z TXT/nazwy usługi trzymany w pamięci
MAX_ADDRESSES = 8
PROBE_PARALLEL = 4   # nieprzejęte pudełka sprawdzane naraz w jednym obiegu
ALLOW_LOOPBACK_ADDRESSES = False   # tylko testy (atrapy pudełek na 127.0.0.1)

ID_RE = re.compile(r"[0-9a-f]{12}")
TOKEN_RE = re.compile(r"[0-9a-f]{64}")
FP_RE = re.compile(r"[0-9a-f]{64}")  # odcisk SHA-256 certyfikatu, małe litery bez dwukropków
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
    "invalid_antenna": "nieprawidłowa antena - wybierz wewnętrzną lub zewnętrzną",
    "antenna_trial_mismatch": "próba zmiany anteny wygasła albo dotyczy innej operacji - odśwież stan pudełka",
    "invalid_replace": "pudełko nie zrozumiało zapytania (pole replace musi być true albo false)",
    "method_not_allowed": "pudełko nie obsługuje tej operacji w ten sposób (niezgodna wersja firmware?)",
    "wrong_chip": "plik firmware jest dla innego układu",
    "wrong_project": "plik nie jest firmware pudełka radiowego Matter2Supla",
    "not_an_app_image": "plik nie jest obrazem aplikacji ESP32 (do aktualizacji służy plik *-ota.bin)",
    "image_too_large": "plik firmware jest za duży",
    "image_too_small": "plik firmware jest za mały",
    "image_invalid": "obraz firmware jest uszkodzony albo ma zły podpis (pudełko z firmware podpisanym przyjmuje tylko "
                     "obrazy podpisane kluczem właściciela)",
    "no_security_version": "obraz nie ma numeru bezpieczeństwa (starszy firmware) - pudełko go nie przyjmie, wgraj "
                           "nowszy plik *-ota.bin",
    "version_too_old": "obraz ma za niski numer bezpieczeństwa - pudełko nie wraca do wersji ze znanym błędem "
                       "bezpieczeństwa (anty-rollback); wgraj aktualne wydanie",
    "signature_mode_mismatch": "obraz jest podpisany, a firmware pudełka nie (albo odwrotnie) - przejście między "
                               "firmware niepodpisanym a podpisanym wymaga jednorazowego wgrania przez USB "
                               "(strona wgrywania albo esptool)",
    "write_failed": "pudełko nie zapisało firmware w pamięci - spróbuj ponownie",
    "no_ota_partition": "pudełko nie ma partycji na aktualizację (wgraj firmware przez USB)",
    "no_memory": "pudełku zabrakło pamięci - spróbuj ponownie po restarcie pudełka",
    "ota_begin_failed": "pudełko nie rozpoczęło aktualizacji - spróbuj ponownie",
    "ota_end_failed": "obraz firmware nie przeszedł kontroli pudełka (uszkodzony albo zły podpis)",
    "set_boot_failed": "pudełko nie ustawiło nowego firmware do uruchomienia - spróbuj ponownie",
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
}

FIRMWARE_HELP = ("pudełko ma starszy firmware (bez HTTPS) - zaktualizuj firmware pudełka przez stronę wgrywania, "
                 "potem przejmij je w panelu")
LEGACY_HELP = ("pudełko przejęto jeszcze bez HTTPS (starszy firmware) - zaktualizuj firmware pudełka przez stronę "
               "wgrywania z kasowaniem pamięci i przejmij je ponownie")
# Pudełko w mDNS, a HTTPS milczy: najczęściej firmware wyłączył API po błędzie zapisu albo odczytu certyfikatu TLS
# (nigdy nie zmienia klucza po cichu) - opis stanu jest w poleceniu status konsoli szeregowej pudełka.
HTTPS_DOWN_HELP = ("pudełko jest widoczne w sieci (mDNS), ale nie odpowiada przez HTTPS - jeśli to trwa, podłącz je "
                   "przez USB i wpisz status w konsoli szeregowej (115200 bodów): przy błędzie zapisu certyfikatu TLS "
                   "pudełko wyłącza API HTTPS i pokazuje tam przyczynę")
CERT_CHANGED_HELP = ("pudełko przedstawia inny certyfikat niż przy przejęciu - może to być reset fabryczny pudełka "
                     "ALBO inne urządzenie, które się pod nie podszywa. Bramka nie wysyła mu tokenu. Jeśli pudełko "
                     "zresetowano: przejmij je ponownie, wpisując odcisk z jego konsoli szeregowej (polecenie status)")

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


class CertificateMismatch(RadioError):
    """Urządzenie pod adresem przedstawiło inny certyfikat niż przypięty - nic nie zostało wysłane."""


def normalize_fingerprint(text: str | None) -> str | None:
    """Odcisk SHA-256 w dowolnej popularnej postaci (`AB:CD:…`, ze spacjami, małe/wielkie litery) ->
    64 małe cyfry szesnastkowe; None, gdy to nie jest odcisk SHA-256."""
    if not isinstance(text, str):
        return None
    value = re.sub(r"[\s:]", "", text).lower()
    return value if FP_RE.fullmatch(value) else None


CONSOLE_FP_MIN = 16  # tyle początkowych znaków odcisku z konsoli pudełka trzeba wpisać (64 bity)


def console_fingerprint_matches(typed: Any, seen: str) -> bool:
    """Odcisk przepisany z konsoli pudełka (cały albo co najmniej CONSOLE_FP_MIN początkowych znaków)."""
    if not isinstance(typed, str):
        return False
    value = re.sub(r"[\s:]", "", typed).lower()
    return (CONSOLE_FP_MIN <= len(value) <= 64 and re.fullmatch(r"[0-9a-f]+", value) is not None
            and seen.startswith(value))


def fingerprint_pretty(value: str) -> str:
    """Odcisk jak w konsoli pudełka i w `openssl x509 -fingerprint -sha256`: wielkie litery z dwukropkami."""
    return ":".join(value[i:i + 2] for i in range(0, len(value), 2)).upper()


def _tls_probe_context() -> ssl.SSLContext:
    """Kontekst wyłącznie do odczytu certyfikatu przy przejęciu (`probe_certificate`): bez weryfikacji,
    bo certyfikat pudełka jest samopodpisany - o zaufaniu decyduje odcisk, nie urząd certyfikacji."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


async def probe_certificate(address: str, port: int, timeout: float = HTTP_TIMEOUT_SEC) -> str:
    """Odcisk SHA-256 (DER) certyfikatu, który przedstawia urządzenie pod adresem. Samo uzgodnienie TLS:
    żadne dane aplikacji (zapytanie, token) nie są wysyłane, połączenie jest od razu zamykane."""
    writer: asyncio.StreamWriter | None = None
    der: bytes | None = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(address, port, ssl=_tls_probe_context(), server_hostname=""), timeout
        )
        sslobj = writer.get_extra_info("ssl_object")
        der = sslobj.getpeercert(binary_form=True) if sslobj is not None else None
    except (OSError, asyncio.TimeoutError) as err:  # ssl.SSLError jest podklasą OSError
        raise BoxUnreachable(f"brak połączenia TLS z pudełkiem ({type(err).__name__})") from None
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), 2)
    if not der:
        raise BoxUnreachable("pudełko nie przedstawiło certyfikatu TLS")
    return hashlib.sha256(der).hexdigest()


_FINGERPRINTS: dict[str, Any] = {}


def _fingerprint(pin: str) -> Any:
    """Jeden obiekt `aiohttp.Fingerprint` na odcisk: klucz puli połączeń aiohttp zawiera ten obiekt, więc
    połączenie sprawdzone jednym odciskiem nigdy nie trafi do zapytania z innym."""
    import aiohttp

    fp = _FINGERPRINTS.get(pin)
    if fp is None:
        fp = _FINGERPRINTS[pin] = aiohttp.Fingerprint(bytes.fromhex(pin))
    return fp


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


def _usable_address(text: str) -> bool:
    """Adres pudełka z ogłoszenia mDNS (może je nadać każdy w sieci): bez pętli zwrotnej (usługi hosta bez
    hasła), multicastu, adresów nieokreślonych i niepoprawnych."""
    import ipaddress

    try:
        ip = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ((ip.is_loopback and not ALLOW_LOOPBACK_ADDRESSES) or ip.is_multicast or ip.is_unspecified)


def _sorted_addresses(addresses: list[Any]) -> list[str]:
    """IPv4 najpierw: API pudełka działa na adresie IPv4 z Wi-Fi, a IPv6 link-local wymaga strefy."""
    usable = (str(a)[:MAX_TEXT] for a in addresses[:4 * MAX_ADDRESSES])
    return sorted((a for a in usable if _usable_address(a)), key=lambda a: (":" in a, a))[:MAX_ADDRESSES]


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
    https: bool = False  # TXT `proto=https`: API przez HTTPS z certyfikatem pudełka (API 2)
    spinel_port: int | None = None  # pudełko Zigbee: TXT `sp` - port strumienia Spinel (TLS)
    link: bool | None = None        # pudełko Zigbee: TXT `link` - czy serwer jest połączony ze strumieniem
    zncp_port: int | None = None    # pudełko z koordynatorem: TXT `zp` - port protokołu M2S-ZNCP (TLS)
    zigbee_net: bool | None = None  # pudełko z koordynatorem: TXT `net` - czy sieć Zigbee działa


def parse_box_record(record: dict[str, Any], now: float | None = None) -> BoxAdvert | None:
    """Rekord z mDNS (`name`, `server`, `port`, `addresses`, `properties`) -> BoxAdvert; None, gdy niezgodny."""
    props = _props(record.get("properties") or {})
    box_id = _text(props.get("id")).lower()
    if not ID_RE.fullmatch(box_id):
        return None
    port = _int_or_none(props.get("port")) or int(record.get("port") or DEFAULT_PORT)
    if not 0 < port < 65536:
        port = DEFAULT_PORT
    ext = _text(props.get("xp")).lower() or None
    spinel = _int_or_none(props.get("sp"))
    zncp = _int_or_none(props.get("zp"))
    link = _text(props.get("link"))
    kind = _short(props.get("kind")) or "unknown"
    net = _text(props.get("net"))
    return BoxAdvert(
        instance=instance_of(str(record.get("name") or ""), SERVICE_TYPE)[:MAX_TEXT],
        id=box_id,
        kind=kind,
        fw=_short(props.get("fw")),
        chip=_short(props.get("chip")),
        api=_int_or_none(props.get("api")),
        port=port,
        claimed=_text(props.get("claimed")) == "1",
        role=_short(props.get("role")) or "unknown",
        network_name=None if kind == KIND_ZIGBEE_NCP else _short(props.get("net")) or None,
        ext_panid=ext if ext and re.fullmatch(r"[0-9a-f]{16}", ext) else None,
        channel=_int_or_none(props.get("ch")),
        addresses=_sorted_addresses(record.get("addresses") or []),
        hostname=_short(record.get("server")).rstrip("."),
        seen_at=time.time() if now is None else now,
        https=_text(props.get("proto")) == "https",
        spinel_port=spinel if spinel is not None and 0 < spinel < 65536 else None,
        link=None if link not in ("0", "1") else link == "1",
        zncp_port=zncp if zncp is not None and 0 < zncp < 65536 else None,
        zigbee_net=None if kind != KIND_ZIGBEE_NCP or net not in ("0", "1") else net == "1",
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
    port: int = DEFAULT_PORT
    chip: str = ""
    kind: str = KIND_THREAD
    confirmed: bool = True  # False: token wydany, potwierdzenie przejęcia jeszcze trwa
    adopted_at: float = 0.0
    cert_sha256: str = ""   # przypięty odcisk certyfikatu pudełka; pusty = przejęte bez HTTPS (nie wysyłamy tokenu)
    spinel_port: int = 0    # pudełko Zigbee: port strumienia Spinel (0 = DEFAULT_SPINEL_PORT)
    zncp_port: int = 0      # pudełko z koordynatorem: port M2S-ZNCP (0 = DEFAULT_ZNCP_PORT)
    console_verified: bool = False  # odcisk przepisany z konsoli pudełka przy przejęciu


class RadioStore:
    """`radios.json`: przejęte pudełka, to, które jest radiem Thread, to, które jest radiem Zigbee, i kopia
    datasetu, który bramka wgrała albo utworzyła na pudełku (z kluczem sieci - dlatego plik ma 0600; jest
    w kopii zapasowej). Zwolnienie pudełka kasuje jego sieć Thread, a z tej kopii bramka może ją wgrać
    ponownie. Plik czyta też `m2s-bridge radio-link` (ten sam użytkownik, tylko odczyt)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.radios: dict[str, StoredRadio] = {}
        self.thread_radio: str | None = None
        self.zigbee_radio: str | None = None
        self.thread_dataset: str | None = None
        # id -> ostatni przypięty odcisk; zostaje po zwolnieniu (inny certyfikat pod tym id = reset albo podszycie)
        self.previous_pins: dict[str, str] = {}
        self.error: str | None = None
        self.load()

    def esp_dataset(self) -> str | None:
        """Oczekująca sieć z importu. Host może przekazać ją po starcie łącznika."""
        if self.path is None:
            return None
        try:
            fd = os.open(self.path.with_name("esp-thread.txt"), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            try:
                meta = os.fstat(fd)
                if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > 512:
                    return None
                text = os.read(fd, 513).decode("ascii").strip().lower()
            finally:
                os.close(fd)
            if not parse_dataset(text).complete:
                return None
        except (OSError, UnicodeError, RadioError):
            return None
        logs.add_secret(text)
        return text

    def load(self) -> None:
        self.radios, self.thread_radio, self.zigbee_radio, self.thread_dataset, self.error = {}, None, None, None, None
        self.previous_pins = {}
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data.get("radios", []):
                radio = StoredRadio(
                    id=str(item["id"]), token=str(item["token"]), name=str(item.get("name", "")),
                    address=str(item.get("address", "")), port=int(item.get("port", DEFAULT_PORT)),
                    chip=str(item.get("chip", "")), kind=str(item.get("kind", KIND_THREAD)),
                    confirmed=bool(item.get("confirmed", True)), adopted_at=float(item.get("adopted_at", 0)),
                    cert_sha256=normalize_fingerprint(item.get("cert_sha256")) or "",
                    spinel_port=int(item.get("spinel_port", 0)),
                    zncp_port=int(item.get("zncp_port", 0)),
                    console_verified=item.get("console_verified") is True,
                )
                if not 0 <= radio.spinel_port < 65536 or not 0 <= radio.zncp_port < 65536:
                    raise ValueError("niepoprawny port")
                if not ID_RE.fullmatch(radio.id) or not TOKEN_RE.fullmatch(radio.token):
                    raise ValueError("niepoprawny wpis")
                self.radios[radio.id] = radio
                logs.add_secret(radio.token)
            thread = data.get("thread_radio")
            self.thread_radio = str(thread) if thread in self.radios else None
            zigbee = data.get("zigbee_radio")
            self.zigbee_radio = str(zigbee) if zigbee in self.radios else None
            for box_id, pin in (data.get("previous_pins") or {}).items():
                if ID_RE.fullmatch(str(box_id)) and normalize_fingerprint(pin):
                    self.previous_pins[str(box_id)] = normalize_fingerprint(pin)
            for radio in self.radios.values():   # pliki sprzed `previous_pins`: przypięte odciski przejętych
                if radio.cert_sha256:
                    self.previous_pins.setdefault(radio.id, radio.cert_sha256)
            saved = data.get("thread_dataset")
            if isinstance(saved, str) and HEX_RE.fullmatch(saved):
                self.thread_dataset = saved.lower()
                logs.add_secret(self.thread_dataset)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            # Bez treści pliku w komunikacie - są w nim tokeny.
            self.radios, self.thread_radio, self.zigbee_radio, self.thread_dataset = {}, None, None, None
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
            "zigbee_radio": self.zigbee_radio,
            "thread_dataset": self.thread_dataset,
            "previous_pins": dict(sorted(self.previous_pins.items())),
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
        if self.zigbee_radio == box_id:
            self.zigbee_radio = None
        self.save()


# --- klient API pudełka ---------------------------------------------------------------------------

class BoxClient:
    """Zapytania do API pudełka przez HTTPS z przypiętym certyfikatem (`pin`: odcisk SHA-256 DER).
    Bez odcisku klienta nie da się utworzyć - nie ma trybu bez sprawdzania certyfikatu. aiohttp sprawdza
    odcisk zaraz po uzgodnieniu TLS (`aiohttp.Fingerprint`), przed wysłaniem zapytania; niezgodność to
    `CertificateMismatch` i nic (ani token) nie wychodzi. Przekierowania nie są śledzone.

    `session`: wspólna sesja aiohttp RadioService z utrzymywanym połączeniem (pudełko ma 1-2 sesje TLS,
    a uzgodnienie ECDSA kosztuje je ok. kilkuset ms). Bez niej (polecenia CLI) i dla operacji bez ponowień
    (przejęcie, OTA, restart, nowa sieć) - osobne połączenie na zapytanie, żeby zerwane w międzyczasie
    utrzymywane połączenie nie zgubiło takiej operacji. Odpowiedź 503 `busy` jest ponawiana, zapytania
    GET także po błędzie połączenia.

    aiohttp wysyła `Host` z adresu w URL (IPv4, IPv6 w nawiasach, także ze strefą `%eth0`; port tylko
    gdy inny niż 443) i nie wysyła `Origin` - dokładnie to, czego wymaga firmware."""

    def __init__(self, address: str, port: int = DEFAULT_PORT, token: str | None = None, *, pin: str,
                 timeout: float = HTTP_TIMEOUT_SEC, session: Any = None):
        normalized = normalize_fingerprint(pin)
        if normalized is None:
            raise RadioError("brak odcisku certyfikatu pudełka - przejmij je w panelu")
        host = f"[{address}]" if ":" in address else address
        self.address, self.port = address, port
        self.base = f"https://{host}:{port}"
        self.token = token
        self.pin = normalized
        self.timeout = timeout
        self.session = session

    async def request(
        self, method: str, path: str, *, auth: bool = False, payload: Any = None, data: bytes | None = None,
        timeout: float | None = None, retries: int | None = None,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if auth:
            if not self.token:
                raise RadioError("brak tokenu pudełka - najpierw je przejmij")
            headers["Authorization"] = f"Bearer {self.token}"
        return await self._send(method, path, headers, payload, data, timeout, retries)

    async def _send(
        self, method: str, path: str, headers: dict[str, str], payload: Any, data: bytes | None,
        timeout: float | None, retries: int | None,
    ) -> dict[str, Any]:
        import aiohttp

        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
        attempts = (BUSY_RETRIES if retries is None else retries) + 1
        pooled = self.session is not None and not self.session.closed and retries != 0
        last: RadioError | None = None
        for attempt in range(attempts):
            try:
                if pooled:
                    return await self._exchange(self.session, method, path, headers, payload, data, timeout)
                async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(force_close=True)) as session:
                    return await self._exchange(session, method, path, headers, payload, data, timeout)
            except BoxApiError as err:
                if err.code != "busy" or attempt + 1 >= attempts:
                    raise
                last = err
            except aiohttp.ServerFingerprintMismatch as err:
                got = err.got.hex() if isinstance(err.got, bytes) else "?"
                raise CertificateMismatch(
                    f"urządzenie pod adresem {self.address} przedstawiło inny certyfikat (odcisk {got[:16]}…) "
                    "niż przypięty przy przejęciu - nic nie zostało wysłane"
                ) from None
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
                last = BoxUnreachable(f"brak połączenia z pudełkiem ({type(err).__name__})")
                if method != "GET" or attempt >= 1 or attempt + 1 >= attempts:
                    raise last from None
            await asyncio.sleep(BUSY_DELAY_SEC)
        raise last or RadioError("pudełko nie odpowiada")

    async def _exchange(self, session: Any, method: str, path: str, headers: dict[str, str], payload: Any,
                        data: bytes | None, timeout: float | None) -> dict[str, Any]:
        import aiohttp

        async with session.request(
            method, self.base + path, headers=headers, json=payload, data=data, ssl=_fingerprint(self.pin),
            allow_redirects=False, timeout=aiohttp.ClientTimeout(total=timeout or self.timeout),
        ) as response:
            try:
                body = await response.json(content_type=None)
            except ValueError:
                body = None
            if response.status >= 400 or (path.startswith("/api/antenna") and response.status != 200):
                code = body.get("error") if isinstance(body, dict) else None
                raise BoxApiError(str(code or f"http_{response.status}"), response.status)
            if not isinstance(body, dict):
                raise RadioError("pudełko odpowiedziało w nieznanym formacie")
            return body

    async def status(self) -> dict[str, Any]:
        return await self.request("GET", "/api/status")

    async def claim_state(self) -> dict[str, Any]:
        return await self.request("GET", "/api/claim", auth=bool(self.token))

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


def check_ota_image(image: bytes, chip: str | None, kind: str = KIND_THREAD) -> str:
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
    expected = FIRMWARE_PROJECTS.get(kind, FIRMWARE_PROJECT)
    if project != expected:
        other = next((k for k, p in FIRMWARE_PROJECTS.items() if p == project), None)
        if other is not None:
            raise RadioError(f"plik jest firmware pudełka rodzaju „{other}”, a to pudełko jest rodzaju „{kind}”")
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

    MAX_RESOLVING = 32   # ogłoszenia rozwiązywane naraz; nadmiar (zalew ogłoszeń w sieci) jest pomijany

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
        if len(self._tasks) >= self.MAX_RESOLVING:
            log.debug("mDNS: za dużo ogłoszeń naraz - pomijam %s", name[:80])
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
    "cert_changed": ("inny certyfikat niż przy przejęciu - może to być reset pudełka ALBO podszycie się pod nie; "
                     "ponowne przejęcie wymaga odcisku z konsoli szeregowej pudełka"),
    "legacy": "przejęte bez HTTPS - zaktualizuj firmware i przejmij ponownie",
    "no_https": "widoczne w sieci, ale nie odpowiada przez HTTPS - sprawdź status w konsoli szeregowej pudełka",
}
TOKEN_PROBLEMS = ("token_rejected", "reset", "cert_changed")
OTA_POLL_SEC = 5.0
ANTENNA_SETTLE_SEC = 3.0
ANTENNA_POLL_SEC = 1.0
ANTENNA_TIMEOUT_SEC = 26.0  # pudełko samo wycofuje niepotwierdzoną próbę po 30 s
ANTENNAS = ("internal", "external")


def _antenna(status: dict[str, Any]) -> dict[str, Any] | None:
    """Tylko firmware XIAO ESP32-C6 zgłasza przełącznik anteny."""
    data = status.get("antenna")
    if status.get("chip") != "esp32c6" or not isinstance(data, dict):
        return None
    if data.get("active") not in ANTENNAS or type(data.get("pending")) is not bool:
        return None
    trial, seconds = data.get("trial_id"), data.get("remaining_s")
    if type(trial) is not int or not 0 <= trial <= 0x7fffffff or (data["pending"] and not trial):
        return None
    if type(seconds) is not int or not 0 <= seconds <= 30:
        return None
    return {key: data[key] for key in ("active", "pending", "remaining_s")}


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
        self.seen_certs: dict[str, tuple[str, int, str]] = {}  # nieprzejęte: id -> adres, port, odcisk z uzgodnienia TLS
        self.moved: dict[str, dict[str, Any]] = {}        # id -> nowy adres z mDNS, jeszcze nieprzyjęty
        self._session: Any = None                         # wspólna sesja HTTPS z utrzymywaniem połączeń (run)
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
            if old in ("missing", "no_https"):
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
        for table in (self.status, self.status_at, self.status_error, self.problems, self.seen_certs):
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
        """Ogłoszenie przejętego pudełka pod innym adresem niż znany: tylko zapis kandydata. Nowy adres
        jest przyjmowany (`_check_moved`), gdy odpowiada pod nim przypięty certyfikat."""
        if not advert.addresses:
            return
        if stored.address in advert.addresses and stored.port == advert.port:
            self.moved.pop(stored.id, None)
            return
        candidate = (advert.addresses[0], advert.port)
        info = self.moved.get(stored.id)
        if info is not None and (info["address"], info["port"]) == candidate:
            return
        self.moved[stored.id] = {"address": candidate[0], "port": candidate[1], "state": "pending",
                                 "checked_at": 0.0, "error": None}

    async def start_discovery(self) -> None:
        if self.discovery_factory is None:
            self.discovery_state = "disabled"
            return
        discovery = self.discovery_factory(self.on_record)
        await discovery.start()
        self._discovery = discovery
        self.discovery_state, self.discovery_error = "running", None
        log.info("pudełka radiowe: nasłuch mDNS (%s, %s)", SERVICE_TYPE, MESHCOP_TYPE)

    async def start_http(self) -> None:
        """Wspólna sesja HTTPS dla działającego łącznika: najwyżej jedno połączenie na pudełko, utrzymywane
        między odczytami stanu. Domyślny kontekst TLS złącza sprawdza certyfikat urzędem certyfikacji, więc
        zapytanie bez przypiętego odcisku (którego BoxClient i tak nie wyśle) nie przeszłoby z certyfikatem
        pudełka. Bez tej sesji (polecenia CLI) każde zapytanie ma własne połączenie."""
        import aiohttp

        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit_per_host=1, keepalive_timeout=KEEPALIVE_SEC)
            self._session = aiohttp.ClientSession(connector=connector)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def run(self) -> None:
        """Nasłuch mDNS (z ponawianiem) i okresowy odczyt stanu pudełek. Błędy nie zatrzymują łącznika."""
        delay = DISCOVERY_RETRY_SEC[0]
        next_discovery = 0.0
        await self.start_http()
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
            await self.close()

    # --- stan pudełek ---

    def name_of(self, box_id: str) -> str:
        """Przejęte: nazwa zapisana przy przejęciu (ogłoszenie mDNS może nadać każdy w sieci)."""
        advert = self.boxes.get(box_id)
        stored = self.store.radios.get(box_id)
        if stored is not None and stored.name:
            return stored.name
        return (advert.instance if advert else "") or f"pudełko {box_id}"

    def address_of(self, box_id: str) -> tuple[str, int] | None:
        """Przejęte pudełko: adres zapisany (z przejęcia albo przyjęty po sprawdzeniu certyfikatu).
        Nieprzejęte: adres z ostatniego ogłoszenia mDNS."""
        stored = self.store.radios.get(box_id)
        if stored is not None:
            return (stored.address, stored.port) if stored.address else None
        advert = self.boxes.get(box_id)
        if advert is not None and advert.addresses:
            return advert.addresses[0], advert.port
        return None

    def _make(self, address: str, port: int, token: str | None, pin: str) -> BoxClient:
        return self.client_factory(address, port, token, pin=pin, session=self._session)

    def client(self, box_id: str, with_token: bool = True) -> BoxClient:
        """Klient przejętego pudełka: zapisany adres i przypięty certyfikat."""
        stored = self.store.radios.get(box_id)
        if stored is None:
            raise RadioError("najpierw przejmij to pudełko")
        if not stored.cert_sha256:
            raise RadioError(LEGACY_HELP)
        if not stored.address:
            raise RadioError(f"nie znam adresu {self.name_of(box_id)} - pudełko nie jest widoczne w sieci")
        return self._make(stored.address, stored.port, stored.token if with_token else None, stored.cert_sha256)

    @staticmethod
    def _modern(advert: BoxAdvert) -> bool:
        return advert.https and isinstance(advert.api, int) and advert.api >= MIN_API_VERSION

    async def _seen_status(self, box_id: str) -> dict[str, Any]:
        """Stan pudełka bez przypiętego certyfikatu (nieprzejęte albo przejęte bez HTTPS): adres z mDNS,
        certyfikat odczytany z uzgodnienia TLS (do pokazania w panelu przed przejęciem); bez tokenu."""
        advert = self.boxes.get(box_id)
        if advert is None or not advert.addresses:
            raise RadioError(f"nie znam adresu {self.name_of(box_id)} - pudełko nie jest widoczne w sieci")
        if not self._modern(advert):
            raise RadioError(FIRMWARE_HELP)
        address, port = advert.addresses[0], advert.port
        for attempt in range(2):
            seen = self.seen_certs.get(box_id)
            if seen is None or seen[:2] != (address, port):
                seen = self.seen_certs[box_id] = (address, port, await probe_certificate(address, port))
            try:
                return await self._make(address, port, None, seen[2]).status()
            except CertificateMismatch:
                self.seen_certs.pop(box_id, None)  # pudełko zmieniło certyfikat (reset) - odczyt od nowa
                if attempt:
                    raise
        raise RadioError("pudełko nie odpowiada")  # nieosiągalne

    async def _pinned_status(self, box_id: str, now: float) -> dict[str, Any]:
        """Stan przejętego pudełka spod zapisanego adresu; gdy tam nie odpowiada albo odpowiada inny
        certyfikat - próba adresu z mDNS (z tym samym przypiętym certyfikatem)."""
        if box_id in self.moved:
            await self._check_moved(box_id, now)
        try:
            return await self.client(box_id, with_token=False).status()
        except (CertificateMismatch, BoxUnreachable):
            if box_id in self.moved and await self._check_moved(box_id, now, force=True):
                return await self.client(box_id, with_token=False).status()
            raise

    async def _check_moved(self, box_id: str, now: float, force: bool = False) -> bool:
        """Nowy adres z mDNS: przyjęty, gdy pod nim przypięty certyfikat daje poprawny stan pudełka. Inny
        certyfikat - zostajemy przy dotychczasowym. Błąd HTTP też nie przenosi adresu: pośrednik
        przekazujący surowe TCP do pudełka ma ten sam certyfikat, ale pudełko odrzuca go 421 `bad_host`
        (nagłówek Host z adresem pośrednika), więc łącznik nie zatrzyma się na takim adresie."""
        info, stored = self.moved.get(box_id), self.store.radios.get(box_id)
        if info is None or stored is None or not stored.confirmed or not stored.cert_sha256:
            return False
        if not force and info["state"] != "pending" and now - info["checked_at"] < MOVE_RETRY_SEC:
            return False
        info["checked_at"] = now
        try:
            status = await self._make(info["address"], info["port"], None, stored.cert_sha256).status()
        except RadioError as err:  # CertificateMismatch, BoxUnreachable, BoxApiError
            self._move_unverified(box_id, info, str(err))
            return False
        if status.get("id") != box_id:
            self._move_unverified(box_id, info, "pudełko pod tym adresem podaje inny identyfikator")
            return False
        self._move_to(stored, info["address"], info["port"])
        return True

    def _move_unverified(self, box_id: str, info: dict[str, Any], error: str) -> None:
        if info["state"] != "unverified":
            log.warning("pudełko radiowe %s: ogłoszenie pod adresem %s bez certyfikatu tego pudełka (%s) - "
                        "bramka zostaje przy adresie %s", self.name_of(box_id), info["address"], error,
                        (self.address_of(box_id) or ("?",))[0])
        info["state"], info["error"] = "unverified", error

    def _move_to(self, stored: StoredRadio, address: str, port: int) -> None:
        old = stored.address
        stored.address, stored.port = address, port
        self.moved.pop(stored.id, None)
        try:
            self.store.save()
        except (OSError, RadioError) as err:
            log.warning("pudełka radiowe: nie można zapisać nowego adresu: %s", err)
        log.info("pudełko radiowe %s: nowy adres %s (był %s, ten sam certyfikat)", self.name_of(stored.id), address,
                 old or "-")

    async def refresh_status(self, box_id: str, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        stored = self.store.radios.get(box_id)
        try:
            if stored is not None and stored.cert_sha256:
                status = await self._pinned_status(box_id, now)
            else:
                status = await self._seen_status(box_id)
        except BoxApiError as err:
            # 503 busy (stos Thread chwilowo zajęty) i inne odpowiedzi HTTP: pudełko jest w sieci - to nie
            # jest zniknięcie, a ostatni stan zostaje (firmware nie zgłasza wtedy has_dataset: false).
            self.status_error[box_id] = str(err)
            if self.problems.get(box_id) in ("missing", "no_https"):
                await self._set_problem(box_id, None)
            return None
        except CertificateMismatch as err:
            self.status_error[box_id] = str(err)
            if stored is not None and stored.cert_sha256:
                await self._set_problem(box_id, "cert_changed")
            return None
        except RadioError as err:
            in_mdns = isinstance(err, BoxUnreachable) and box_id in self._box_names.values()
            self.status_error[box_id] = f"{err} - {HTTPS_DOWN_HELP}" if in_mdns else str(err)
            last = self.status_at.get(box_id, self._started_at)
            if box_id in self.store.radios and now - last > MISSING_AFTER_SEC:
                await self._set_problem(box_id, "no_https" if in_mdns else "missing")
            return None
        self.status[box_id], self.status_at[box_id] = status, now
        self.status_error.pop(box_id, None)
        self._note_kind(box_id, status)
        self._note_link_port(box_id)
        if self.problems.get(box_id) in ("missing", "no_https", "cert_changed"):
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
        except CertificateMismatch:
            await self._set_problem(box_id, "cert_changed")  # token nie wyszedł
            return False
        except BoxApiError as err:
            if err.code == "unclaimed":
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
        except CertificateMismatch:
            await self._set_problem(box_id, "cert_changed")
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
        # Najpierw przejęte (po kolei), potem nieprzejęte ogłoszenia - równolegle, najwyżej PROBE_PARALLEL naraz:
        # zalew fałszywych ogłoszeń w sieci nie opóźnia obsługi własnych pudełek.
        others = [i for i in sorted(self.boxes) if i not in self.store.radios and i not in self.busy]
        for box_id in sorted(self.store.radios):
            if box_id in self.busy:
                continue
            stored = self.store.radios.get(box_id)
            if stored is not None and stored.confirmed and not stored.cert_sha256:
                await self._set_problem(box_id, "legacy")  # token tylko w sesji z przypiętym certyfikatem
            status = await self.refresh_status(box_id, now)
            if status is None or stored is None or not stored.confirmed or not stored.cert_sha256:
                continue
            if box_id == self.store.thread_radio:
                if now - self.diagnostics_at.get(box_id, 0) >= DIAG_POLL_SEC:
                    await self.refresh_diagnostics(box_id, now)
            else:
                await self.check_token(box_id)
        if others:
            slots = asyncio.Semaphore(PROBE_PARALLEL)

            async def probe(box_id: str) -> None:
                async with slots:
                    await self.refresh_status(box_id, now)

            await asyncio.gather(*(probe(i) for i in others))

    # --- przejęcie ---

    def _advert(self, box_id: str) -> BoxAdvert:
        advert = self.boxes.get(box_id)
        if advert is None:
            raise RadioError("nie widzę takiego pudełka w sieci - sprawdź zasilanie i Wi-Fi pudełka")
        return advert

    @staticmethod
    def _check_supported(advert: BoxAdvert) -> None:
        if advert.kind not in SUPPORTED_KINDS:
            raise RadioError(f"pudełka rodzaju „{advert.kind}” są nieobsługiwane w tej wersji łącznika")
        if advert.api is not None and advert.api > API_VERSION:
            raise RadioError(f"pudełko ma nowsze API (wersja {advert.api}) niż ten łącznik ({API_VERSION}) - zaktualizuj bramkę")
        if not RadioService._modern(advert):
            raise RadioError(f"{advert.instance}: {FIRMWARE_HELP}.")

    def previous_pin(self, box_id: str) -> str | None:
        stored = self.store.radios.get(box_id)
        return self.store.previous_pins.get(box_id) or (stored.cert_sha256 if stored and stored.cert_sha256 else None)

    async def adopt(self, box_id: str, cert_sha256: str | None = None, console_fingerprint: str | None = None) -> str:
        """Przejęcie: odczyt certyfikatu z uzgodnienia TLS (zaufanie przy pierwszym kontakcie, w oknie
        przejęcia), `POST /api/claim` w sesji z tym certyfikatem, zapis tokenu i odcisku, potwierdzenie
        `GET /api/claim` z tokenem. `cert_sha256`: odcisk pokazany użytkownikowi w panelu - przejęcie
        przypina dokładnie ten certyfikat, który mógł porównać z konsolą pudełka. `console_fingerprint`:
        odcisk przepisany przez właściciela z konsoli pudełka - wymagany, gdy ten identyfikator miał już
        przypięty inny certyfikat (reset pudełka albo podszycie się pod nie)."""
        advert = self._advert(box_id)
        self._check_supported(advert)
        expected = None
        if cert_sha256:
            expected = normalize_fingerprint(cert_sha256)
            if expected is None:
                raise RadioError("niepoprawny odcisk certyfikatu (oczekiwano SHA-256)")
        if box_id in self.busy:
            raise RadioError(f"trwa już operacja: {self.busy[box_id]}")
        stored = self.store.radios.get(box_id)
        self.busy[box_id] = "przejmowanie"
        try:
            if stored is not None and stored.confirmed and stored.cert_sha256 and await self.check_token(box_id):
                return f"{advert.instance} jest już przejęte przez tę bramkę."
            if not advert.addresses:
                raise RadioError("pudełko nie podało adresu w ogłoszeniu mDNS")
            address, port = advert.addresses[0], advert.port
            try:
                seen = await probe_certificate(address, port)
            except BoxUnreachable as err:
                raise BoxUnreachable(f"{err} - {HTTPS_DOWN_HELP}") from None
            old = self.previous_pin(box_id)
            verified = console_fingerprint is not None and console_fingerprint_matches(console_fingerprint, seen)
            if old is not None and old != seen and not verified:
                if console_fingerprint and len(re.sub(r"[\s:]", "", console_fingerprint)) < CONSOLE_FP_MIN:
                    raise RadioError(f"za krótki odcisk - wpisz co najmniej {CONSOLE_FP_MIN} pierwszych znaków z konsoli "
                                     "szeregowej pudełka")
                if console_fingerprint:
                    raise RadioError("wpisany odcisk nie zgadza się z certyfikatem, który przedstawia urządzenie pod "
                                     "adresem pudełka - nie przejmuję (podszycie się albo pomyłka w przepisywaniu)")
                raise RadioError("to pudełko było już przejęte z innym certyfikatem - może to być reset pudełka ALBO "
                                 "inne urządzenie, które się pod nie podszywa. Wpisz odcisk z konsoli szeregowej "
                                 f"pudełka (polecenie status, co najmniej {CONSOLE_FP_MIN} pierwszych znaków)")
            if expected is not None and seen != expected:
                raise RadioError("pudełko przedstawia inny certyfikat niż ten pokazany w panelu - odśwież stronę "
                                 "i porównaj odcisk ponownie")
            probe = self._make(address, port, None, seen)
            status = await probe.status()
            if status.get("id") != box_id:
                raise RadioError(f"pod adresem {address} odpowiada pudełko o innym identyfikatorze")
            reported = status.get("cert_sha256")
            if reported is not None and normalize_fingerprint(str(reported)) != seen:
                # Pośrednik, który zakończył TLS własnym certyfikatem i przekazał odpowiedź pudełka bez zmian.
                # Zręczny pośrednik poprawi i to pole - wtedy pomaga tylko porównanie odcisku z konsolą.
                raise RadioError("certyfikat połączenia nie zgadza się z tym, który zgłasza pudełko - w sieci może "
                                 "być pośrednik; przejęcie przerwane")
            try:
                token = await probe.claim()
            except BoxApiError as err:
                if err.code == "already_claimed":
                    raise RadioError(f"{advert.instance} ma innego właściciela. {RESET_HELP}") from None
                if err.code == "claim_window_closed":
                    raise RadioError(f"{advert.instance}: okno przejęcia jest zamknięte. {WINDOW_HELP}") from None
                if err.code == "has_network" and advert.kind == KIND_ZIGBEE_NCP:
                    raise RadioError(f"{advert.instance}: pudełko ma sieć Zigbee, więc nie da się go przejąć przez "
                                     "sieć - wpisz unclaim yes w jego konsoli szeregowej (to skasuje sieć Zigbee "
                                     "pudełka; bramka wgra ją potem ze swojej kopii) i przejmij je ponownie.") from None
                if err.code == "has_network":
                    raise RadioError(f"{advert.instance}: {ERRORS['has_network']}.") from None
                raise
            # Token zapisany przed potwierdzeniem: gdyby łącznik padł zaraz po potwierdzeniu, pudełko
            # miałoby właściciela, którego tokenu nikt nie zna.
            radio = StoredRadio(
                id=box_id, token=token, name=advert.instance, address=address, port=port, chip=advert.chip,
                kind=advert.kind, confirmed=False, adopted_at=time.time(), cert_sha256=seen,
                spinel_port=advert.spinel_port or 0, zncp_port=advert.zncp_port or 0, console_verified=verified,
            )
            self.store.put(radio)
            self.moved.pop(box_id, None)
            self.seen_certs.pop(box_id, None)
            try:
                state = await self._confirm_claim(self._make(address, port, token, seen))
            except RadioError as err:
                self.store.remove(box_id)
                raise RadioError(f"przejęcie niepotwierdzone ({err}) - pudełko wycofa je samo po 60 s, spróbuj ponownie") from None
            if state.get("token_valid") is not True:
                self.store.remove(box_id)
                raise RadioError("pudełko nie potwierdziło przejęcia - spróbuj ponownie za minutę")
            radio.confirmed = True
            self.store.previous_pins[box_id] = seen
            self.store.save()
            self.problems.pop(box_id, None)
            log.info("pudełko radiowe %s (%s) przejęte, certyfikat %s", advert.instance, box_id, fingerprint_pretty(seen))
            text = (f"{advert.instance} przejęte. Certyfikat pudełka (odcisk SHA-256 {fingerprint_pretty(seen)}) "
                    "jest przypięty: bramka nie wyśle tokenu urządzeniu z innym certyfikatem. Token jest zapisany "
                    f"w bramce (config/{FILE_NAME}, w kopii zapasowej).")
            if advert.kind in ZIGBEE_KINDS:
                text += " Żeby używać go jako radia Zigbee, wybierz „Użyj jako radio Zigbee”."
            elif self.store.esp_dataset():
                text += " Aby zachować sparowania, wybierz „Wgraj sieć Thread z kopii ESP”."
            elif self.store.thread_dataset and advert.ext_panid is None:
                text += (" Bramka ma kopię sieci Thread, którą wcześniej wgrała na pudełko "
                         f"({describe_dataset(parse_dataset(self.store.thread_dataset))}) - możesz ją wgrać ponownie "
                         "(„Wgraj sieć z kopii bramki”), bez parowania urządzeń od nowa.")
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
        if box_id in self.busy:
            raise RadioError("trwa operacja na radiu")
        if box_id not in self.store.radios:
            raise RadioError("ta bramka nie przejęła tego pudełka")
        name = self.name_of(box_id)
        was_thread = self.store.thread_radio == box_id
        was_zigbee = self.store.zigbee_radio == box_id
        kind = self.store.radios[box_id].kind
        self.store.remove(box_id)
        self.problems.pop(box_id, None)
        self.diagnostics.pop(box_id, None)
        self.moved.pop(box_id, None)
        log.info("pudełko radiowe %s zwolnione w łączniku", name)
        if kind == KIND_ZIGBEE_NCP:
            text = (f"{name}: bramka zapomniała token. Pudełko nadal uznaje stary token - żeby przejęła je inna "
                    "bramka, wpisz unclaim yes w jego konsoli szeregowej albo przytrzymaj jego przycisk przez 5 s. "
                    "Uwaga: to kasuje sieć Zigbee pudełka; bramka ma jej kopię i wgra ją po ponownym przejęciu "
                    "(urządzenia nie wymagają ponownego parowania).")
            if was_zigbee:
                text += " To było radio Zigbee bramki - sieć działa dalej na pudełku, ale bramka nie steruje nią."
            return text
        if kind == KIND_ZIGBEE:
            text = (f"{name}: bramka zapomniała token. Pudełko nadal uznaje stary token - żeby przejęła je inna "
                    "bramka, wpisz unclaim yes w jego konsoli szeregowej albo przytrzymaj jego przycisk przez 5 s. "
                    "Sieć Zigbee jest w bramce, nie w pudełku.")
            if was_zigbee:
                text += " To było radio Zigbee bramki - do czasu wybrania innego radia sieć Zigbee nie działa."
            return text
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

    async def _antenna_status(self, box_id: str, client: BoxClient, *, retry: bool = False) -> dict[str, Any]:
        # Nowe połączenie TLS po przełączeniu anteny sprawdza łączność niezależnie od puli.
        while True:
            try:
                status = await client.request("GET", "/api/status", timeout=3, retries=0)
                break
            except (BoxUnreachable, BoxApiError) as err:
                if not retry or (isinstance(err, BoxApiError) and err.code != "busy"):
                    raise
                await asyncio.sleep(ANTENNA_POLL_SEC)
        if status.get("id") != box_id or _antenna(status) is None:
            raise RadioError("brak obsługi anteny lub nieprawidłowy stan XIAO ESP32-C6")
        self.status[box_id], self.status_at[box_id] = status, time.time()
        self.status_error.pop(box_id, None)
        return status["antenna"]

    async def set_antenna(self, box_id: str, active: str) -> str:
        self._stored(box_id)
        if active not in ANTENNAS:
            raise RadioError(ERRORS["invalid_antenna"])
        if box_id in self.busy or (self.job and self.job.get("running") and self.job.get("box") == box_id):
            raise RadioError("trwa operacja na radiu")
        client = self.client(box_id)  # wyłącznie zapisany adres, token i przypięty certyfikat
        self.busy[box_id] = "sprawdzanie anteny"
        confirming = False
        try:
            before = await self._antenna_status(box_id, client)
            if before["pending"]:
                raise RadioError("pudełko czeka na potwierdzenie wcześniejszej zmiany anteny")
            if before["active"] == active:
                return "Ta antena jest już aktywna."
            trial = secrets.randbelow(0x7fffffff) + 1
            async with asyncio.timeout(ANTENNA_TIMEOUT_SEC):
                try:
                    reply = await client.request("POST", "/api/antenna", auth=True, retries=0, timeout=3,
                                                 payload={"active": active, "trial_id": trial})
                    if reply.get("ok") is not True:
                        raise RadioError("pudełko nie przyjęło zmiany anteny")
                except BoxUnreachable:
                    # Pierwsza odpowiedź może zginąć podczas przełączania. Nie ponawiaj POST.
                    pass
                await asyncio.sleep(ANTENNA_SETTLE_SEC)
                state = await self._antenna_status(box_id, client, retry=True)
                if (state["active"] != active or not state["pending"] or state["trial_id"] != trial
                        or not state["remaining_s"]):
                    raise RadioError(ERRORS["antenna_trial_mismatch"])
                confirming = True
                try:
                    reply = await client.request("POST", "/api/antenna/confirm", auth=True, retries=0, timeout=3,
                                                 payload={"trial_id": trial})
                    if reply.get("ok") is not True:
                        raise RadioError("pudełko nie potwierdziło zapisu anteny")
                except BoxUnreachable:
                    pass  # o wyniku zapisu rozstrzyga odczyt stanu
                final = await self._antenna_status(box_id, client, retry=True)
                if final["active"] != active or final["pending"] or final["trial_id"] not in (0, trial):
                    raise RadioError("pudełko nie potwierdziło trwałej zmiany anteny - sprawdź stan po 30 s")
        except TimeoutError:
            if confirming:
                raise RadioError("nie udało się sprawdzić wyniku zapisu anteny - odśwież stan pudełka") from None
            raise RadioError("brak łączności po zmianie anteny - po 30 s od próby pudełko przywróci poprzednią") from None
        except BoxApiError as err:
            if err.code == "storage_failed":
                raise RadioError("nie udało się zapisać ustawienia anteny w pamięci pudełka") from None
            if err.code == "busy":
                raise RadioError("pudełko jest zajęte - spróbuj zmienić antenę za chwilę") from None
            raise
        finally:
            self.busy.pop(box_id, None)
        return "Potwierdzono łączność i zapisano wybór anteny."

    async def reboot(self, box_id: str) -> None:
        self._stored(box_id)
        if box_id in self.busy:
            raise RadioError("trwa operacja na radiu")
        self.busy[box_id] = "restart"
        try:
            await self.client(box_id).reboot()
        finally:
            self.busy.pop(box_id, None)
        log.info("pudełko radiowe %s: restart", self.name_of(box_id))

    async def ota(self, box_id: str, image: bytes) -> str:
        stored = self._stored(box_id)
        status = self.status.get(box_id) or {}
        chip = status.get("chip") or stored.chip   # przejęte: nie z ogłoszenia mDNS
        kind = status.get("kind") or stored.kind
        version = check_ota_image(image, chip or None, kind)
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

    def check_dataset_target(self, box_id: str) -> None:
        """Sprawdź przypięcie certyfikatu także przy automatycznym imporcie z konsoli."""
        stored = self._stored(box_id)
        if stored.kind != KIND_THREAD:
            raise RadioError("to pudełko nie jest routerem granicznym Thread")
        name = stored.name or self.name_of(box_id)
        old = self.store.previous_pins.get(box_id)
        if old is not None and old != stored.cert_sha256 and not stored.console_verified:
            raise RadioError(f"{name} przejęto z innym certyfikatem niż wcześniej, bez odcisku z konsoli pudełka - "
                             "bramka nie wyśle mu klucza sieci Thread. Zwolnij je i przejmij ponownie z odciskiem "
                             "przepisanym z konsoli szeregowej (polecenie status).")

    async def prepare_thread(self, box_id: str, mode: str, channel: int | None = None,
                             network_name: str | None = None, dataset: str | None = None,
                             force: bool = False) -> dict[str, Any]:
        """Kontrole przed przełączeniem (z pytaniem o potwierdzenie); zwraca plan dla `start_switch`."""
        stored = self._stored(box_id)
        if stored.kind != KIND_THREAD:
            raise RadioError("to pudełko nie jest routerem granicznym Thread")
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
        elif mode in ("move", "restore", "saved", "esp"):
            self.check_dataset_target(box_id)
            if mode == "restore" and not dataset:
                raise RadioError("wklej dataset z kopii zapasowej (plik data/otbr/dataset-active.txt)")
            if mode == "esp":
                source = self.store.esp_dataset()
                if not source:
                    raise RadioError("brak sieci Thread z kopii ESP")
            elif mode == "saved":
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
            raise RadioError("tryb: new, box, move, restore, saved albo esp")
        return plan

    def start_switch(self, plan: dict[str, Any]) -> asyncio.Task[None]:
        if plan["box"] in self.busy:
            raise RadioError("trwa operacja na radiu")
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
            if mode == "esp" and self.store.path and self.store.esp_dataset() == dataset:
                try:
                    self.store.path.with_name("esp-thread.txt").unlink(missing_ok=True)
                except OSError:
                    log.warning("Nie udało się usunąć wykorzystanej kopii sieci ESP.")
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

    # --- radio Zigbee ---

    def set_zigbee_radio(self, box_id: str | None) -> str:
        """Pudełko Zigbee jako radio Zigbee bramki (None = żadne). Wybór z `radios.json` czyta przy każdym
        połączeniu radio `m2s-ncp` (pudełko z koordynatorem) albo `m2s-bridge radio-link` (zigbee-rcp)."""
        if box_id in self.busy or self.store.zigbee_radio in self.busy:
            raise RadioError("trwa operacja na radiu")
        if box_id is None:
            self.store.zigbee_radio = None
            self.store.save()
            return "Żadne pudełko nie jest radiem Zigbee bramki."
        stored = self._stored(box_id)
        if stored.kind not in ZIGBEE_KINDS:
            raise RadioError("to pudełko nie jest radiem Zigbee (rodzaj „zigbee-ncp”)")
        if not stored.cert_sha256:
            raise RadioError(LEGACY_HELP)
        self.store.zigbee_radio = box_id
        self.store.save()
        name = self.name_of(box_id)
        log.info("pudełko radiowe %s jest radiem Zigbee bramki", name)
        if stored.kind == KIND_ZIGBEE_NCP:
            return f"Zapisano wybór koordynatora Zigbee „{name}”."
        return (f"{name} jest radiem Zigbee bramki. Sieć Zigbee działa przez nie, gdy w .env jest dodatek "
                f"{ADDON_FILES[KIND_ZIGBEE]} (zamiast zigbee-esp albo zigbee-usb); sieć i sparowane urządzenia "
                "zostają, bo są w bazie bramki.")

    def spinel_port_of(self, box_id: str) -> int:
        stored = self.store.radios.get(box_id)
        advert = self.boxes.get(box_id)
        rcp = (self.status.get(box_id) or {}).get("rcp") or {}
        port = rcp.get("port") if isinstance(rcp.get("port"), int) else None
        return port or (advert.spinel_port if advert else None) or (stored.spinel_port if stored else 0) \
            or DEFAULT_SPINEL_PORT

    def _note_kind(self, box_id: str, status: dict[str, Any]) -> None:
        """Pudełko Zigbee przewgrane kablem z `zigbee-rcp` na `zigbee-ncp` (albo odwrotnie) zachowuje
        właściciela i certyfikat, więc zostaje przejęte - rodzaj w `radios.json` idzie za tym, co pudełko
        zgłasza w sesji z przypiętym certyfikatem. Tylko między rodzajami Zigbee (Thread to inne pudełko)."""
        stored = self.store.radios.get(box_id)
        kind = status.get("kind")
        if (stored is None or not stored.cert_sha256 or kind == stored.kind or kind not in ZIGBEE_KINDS
                or stored.kind not in ZIGBEE_KINDS):
            return
        log.info("pudełko radiowe %s: rodzaj %s -> %s (nowy firmware)", self.name_of(box_id), stored.kind, kind)
        stored.kind = str(kind)
        try:
            self.store.save()
        except (OSError, RadioError) as err:
            log.warning("pudełka radiowe: nie można zapisać rodzaju: %s", err)

    def zncp_port_of(self, box_id: str) -> int:
        stored = self.store.radios.get(box_id)
        advert = self.boxes.get(box_id)
        zigbee = (self.status.get(box_id) or {}).get("zigbee") or {}
        port = zigbee.get("port") if isinstance(zigbee.get("port"), int) and 0 < zigbee["port"] < 65536 else None
        return port or (advert.zncp_port if advert else None) or (stored.zncp_port if stored else 0) \
            or DEFAULT_ZNCP_PORT

    def _note_link_port(self, box_id: str) -> None:
        """Port łącza zgłoszony przez pudełko Zigbee trafia do `radios.json` (czyta go radio `m2s-ncp`
        albo radio-link)."""
        stored = self.store.radios.get(box_id)
        if stored is None or stored.kind not in ZIGBEE_KINDS:
            return
        field = "zncp_port" if stored.kind == KIND_ZIGBEE_NCP else "spinel_port"
        port = self.zncp_port_of(box_id) if stored.kind == KIND_ZIGBEE_NCP else self.spinel_port_of(box_id)
        if getattr(stored, field) != port:
            setattr(stored, field, port)
            try:
                self.store.save()
            except (OSError, RadioError) as err:
                log.warning("pudełka radiowe: nie można zapisać portu: %s", err)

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

    def _box_view(self, box_id: str, now: float) -> dict[str, Any]:
        advert = self.boxes.get(box_id)
        stored = self.store.radios.get(box_id)
        status = self.status.get(box_id) or {}
        thread = status.get("thread") or {}
        rcp = status.get("rcp") or {}
        zigbee = status.get("zigbee") or {}
        wifi = status.get("wifi") or {}
        pinned_box = stored is not None and bool(stored.cert_sha256)
        if pinned_box:
            # Przejęte: stan z sesji z przypiętym certyfikatem i dane z przejęcia mają pierwszeństwo przed mDNS.
            kind = status.get("kind") or stored.kind or (advert.kind if advert else "")
        else:
            kind = (advert.kind if advert else "") or status.get("kind") or (stored.kind if stored else "")
        api = advert.api if advert and advert.api is not None else status.get("api")
        claimed = status["claimed"] if "claimed" in status else (advert.claimed if advert else None)
        notes = []
        if kind and kind not in SUPPORTED_KINDS:
            notes.append(f"Rodzaj „{kind}” jest nieobsługiwany w tej wersji.")
        if isinstance(api, int) and api > API_VERSION:
            notes.append("Firmware pudełka jest nowszy niż ta bramka - zaktualizuj bramkę.")
        elif advert is not None and not self._modern(advert):
            notes.append("Pudełko ma starszy firmware (bez HTTPS) - zaktualizuj firmware pudełka przez stronę "
                         "wgrywania. Do tego czasu bramka nie przejmie go i nie wyśle mu tokenu.")
        pinned = stored.cert_sha256 if stored is not None and stored.cert_sha256 else None
        seen_cert = (self.seen_certs.get(box_id) or ("", 0, None))[2]
        cert = pinned or seen_cert
        old_pin = self.previous_pin(box_id)
        repin = self.problems.get(box_id) == "cert_changed" or bool(
            pinned is None and old_pin and seen_cert and seen_cert != old_pin)
        if repin and pinned is None:
            cert = None   # nowego odcisku nie podpowiadamy - właściciel przepisuje go z konsoli pudełka
        moved = self.moved.get(box_id)
        seen_at = max(advert.seen_at if advert else 0, self.status_at.get(box_id, 0)) or None
        return {
            "id": box_id,
            "name": self.name_of(box_id),
            "kind": kind,
            "supported": kind in SUPPORTED_KINDS,
            "chip": ((status.get("chip") or stored.chip or (advert.chip if advert else "")) if pinned_box
                     else (advert.chip if advert else "") or status.get("chip") or (stored.chip if stored else "")),
            "fw": ((status.get("fw") or (advert.fw if advert else "")) if pinned_box
                   else (advert.fw if advert else "") or status.get("fw") or ""),
            "api": api,
            "address": (self.address_of(box_id) or ("", 0))[0],
            "seen_mdns": box_id in self._box_names.values(),
            "seen_at": seen_at,
            # Po restarcie liczymy ciszę od startu, dopóki pudełko się nie odezwie.
            "seen_age_s": max(0.0, now - (seen_at or self._started_at)),
            "reachable": box_id in self.status and box_id not in self.status_error,
            "error": self.status_error.get(box_id),
            "claimed": claimed,
            "claim_window_s": status.get("claim_window_s"),
            "ours": stored is not None and stored.confirmed,
            "thread_radio": self.store.thread_radio == box_id,
            "zigbee_radio": self.store.zigbee_radio == box_id,
            "problem": self.problems.get(box_id),
            "busy": self.busy.get(box_id),
            "antenna": _antenna(status) if pinned_box and stored.confirmed else None,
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
            "wifi_channel": wifi.get("channel") if wifi.get("connected") else None,
            "rcp": None if kind != KIND_ZIGBEE else {
                "port": self.spinel_port_of(box_id),
                "connected": rcp.get("connected") if "connected" in rcp else (advert.link if advert else None),
                "client": rcp.get("client") or None,
                "connected_s": rcp.get("connected_s"),
                "sessions": rcp.get("sessions"),
                "rejected": rcp.get("rejected"),
                "resets": rcp.get("resets"),
                "overflows": rcp.get("overflows"),
                "last_end": rcp.get("last_end") or None,
            },
            "zncp": None if kind != KIND_ZIGBEE_NCP else {
                "port": self.zncp_port_of(box_id),
                "connected": zigbee.get("connected") if "connected" in zigbee else (advert.link if advert else None),
                "client": zigbee.get("client") or None,
                "link": zigbee.get("link") or None,
                "connected_s": zigbee.get("connected_s"),
                "sessions": zigbee.get("sessions"),
                "rejected": zigbee.get("rejected"),
                "events_lost": zigbee.get("events_lost"),
                "send_failed": zigbee.get("send_failed"),
                "last_end": zigbee.get("last_end") or None,
                "network": zigbee.get("network") or (
                    None if advert is None or advert.zigbee_net is None else "up" if advert.zigbee_net else "none"),
                "permit_s": zigbee.get("permit_s"),
                "channel": zigbee.get("channel"),
                "panid": zigbee.get("panid"),
                "neighbors": zigbee.get("neighbors"),
                "children": zigbee.get("children"),
            },
            "uptime_s": status.get("uptime_s"),
            "reset_reason": status.get("reset_reason"),
            "heap_min_free": (status.get("heap") or {}).get("min_free"),
            "ota_pending_verify": (status.get("ota") or {}).get("pending_verify"),
            "notes": notes,
            "counters": self._counters(box_id),
            "cert_sha256": fingerprint_pretty(cert) if cert else None,
            "cert_pinned": pinned is not None,
            "repin_required": repin,
            "address_change": None if moved is None or stored is None else {
                "address": moved["address"], "state": moved["state"], "error": moved.get("error"),
            },
        }

    def view(self) -> dict[str, Any]:
        """Stan dla panelu - bez tokenów i datasetów."""
        ids = sorted(set(self.boxes) | set(self.store.radios),
                     key=lambda i: (i not in self.store.radios, self.name_of(i).lower()))
        now = time.time()
        boxes = [self._box_view(i, now) for i in ids]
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
            "zigbee_radio": self.store.zigbee_radio,
            "store_error": self.store.error,
            "job": self.job,
            "route": self.route_check(),
            "api_version": API_VERSION,
            "otbr_network": None if self.otbr_info is None else {
                "network_name": self.otbr_info.network_name, "channel": self.otbr_info.channel,
                "ext_panid": self.otbr_info.ext_panid,
            },
            "saved_network": self._network_info(self.store.thread_dataset),
            "esp_network": self._network_info(self.store.esp_dataset()),
        }

    @staticmethod
    def _network_info(dataset: str | None) -> dict[str, Any] | None:
        """Kopia sieci Thread w bramce - bez klucza, do przycisku „Wgraj sieć z kopii bramki”."""
        if not dataset:
            return None
        try:
            info = parse_dataset(dataset)
        except RadioError:
            return None
        return {"network_name": info.network_name, "channel": info.channel, "ext_panid": info.ext_panid}

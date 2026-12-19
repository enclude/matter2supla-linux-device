# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Import kopii zapasowej bramki ESP (plik `.m2s`) do wersji Linux.

Oba tryby przenoszą kontroler Matter, listę węzłów i sieć Thread. Pełny import zachowuje to samo
urządzenie SUPLA i jego kanały. W trybie network_only lista kanałów pozostaje pusta.
Moduł składa się z czystych funkcji: czyta i sprawdza plik, dekoduje
rekordy i buduje kompletny plan importu (pliki docelowe z treścią, czytelne podsumowanie, lista
problemów). Import jest „wszystko albo nic”: gdy czegokolwiek nie da się odwzorować w Linuksie, plan
ma problemy i `write_plan` nie zapisuje niczego.

Format pliku (źródło: `gateway/main/m2s_backup.cpp` i edytor `webflasher/site/file.js` w repozytorium
bramki ESP): nagłówek 64 B (magia `M2SBAK1\\0`, format u32 = 1, wersja firmware jako tekst od bajtu 12,
rodzaj pliku w bajcie 63), wpisy NVS (długość przestrzeni 1 B, przestrzeń, długość klucza 1 B, klucz,
typ NVS 1 B, długość wartości u32 LE, wartość; bajt 0 kończy listę) i SHA-256 wszystkiego, co przed nim.

Co trafia gdzie (ścieżki względem katalogu projektu):
- `config/devices.yaml` - kanały w kolejności rejestru `devs` (indeks = numer kanału SUPLA), grupy,
  kanały odłączone (`detached`), żarówki bez kanału (`no_channel`); `auto_add: false`,
- `config/supla/` - `account.json` (serwer i e-mail z kopii), `supla-device.yaml` i `channels.lock.json`,
- `data/supla/guid_auth.yaml` - GUID i AUTHKEY (32 wielkie znaki hex, jak zapisuje supla-device),
  `m2s_relay_cover_<nr>.txt` - kalibracja rolet na dwóch przekaźnikach,
- `data/matter/chip.json` i `data/matter/<skrócony id fabric>.json` - tożsamość kontrolera Matter
  i lista węzłów w formacie, który `matterjs-server` przejmuje przy pierwszym starcie (migracja danych
  `python-matter-server`),
- `data/otbr/dataset-active.txt` - dataset sieci Thread (hex dla `ot-ctl dataset set active`),
- `config/virtual-state.json`, `fingerprints.json`, `remotes.json`, `rules.json`, `notify.json`,
  `pushover.json` i na życzenie `wifi.json`,
- `data/esp-import/import.env` - wartości dla `host/import-esp.sh` (bez sekretów).
Pomijane: hasło panelu, ustawienia radia (`phy`), liczniki, dzienniki restartów, ustawienia kanałów
z SUPLA Cloud (serwer przyśle je sam), dane Wi-Fi bramki (tylko na wyraźne życzenie).

Sekrety (klucze kontrolera Matter, GUID/AUTHKEY, klucz sieci Thread, klucze Pushover, hasło Wi-Fi)
trafiają wyłącznie do plików docelowych - nigdy do podsumowania ani do dziennika.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import logging
import os
import re
import struct
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from . import actions, notify, remotes, rules, window
from . import wifi as wifi_mod
from .config import (
    _FILE_HEADER,
    Config,
    ConfigError,
    Device,
    config_to_raw,
    node_token,
    parse_config,
)
from .supla_config import LOCK_FILE_NAME, build_supla_config, channel_deletion_enabled, check_lock, lock_entries

log = logging.getLogger(__name__)

# ---- zgodność z firmware ---------------------------------------------------------------------------------------------------

# Najnowsza wersja firmware ESP obsługiwana przy pełnej migracji z kanałami SUPLA.
# Plik z nowszej wersji jest odrzucany: nowy rodzaj kanału albo zmieniony rekord mógłby dać inne kanały SUPLA.
KNOWN_FIRMWARE = "0.1.38"
# Od 0.1.39 SUPLA pamięta usunięte numery kanałów. Rekordy sparowań Matter i sieci
# Thread pozostały zgodne, a import samej sieci nie odtwarza żadnych kanałów.
KNOWN_NETWORK_FIRMWARE = "0.1.40"

MAGIC = b"M2SBAK1\x00"
HEADER = 64
SHA_LEN = 32
NAME_MAX = 15
VALUE_MAX = 64 * 1024
FILE_MAX = 256 * 1024
FORMAT = 1
KIND_PANEL, KIND_RESET = 0, 1

T_U8, T_I8, T_U16, T_I16, T_U32, T_I32, T_U64, T_I64, T_STR, T_BLOB = (
    0x01, 0x11, 0x02, 0x12, 0x04, 0x14, 0x08, 0x18, 0x21, 0x42,
)
_INT_SIZES = {T_U8: 1, T_I8: 1, T_U16: 2, T_I16: 2, T_U32: 4, T_I32: 4, T_U64: 8, T_I64: 8}

# Rodzaje kanałów bramki ESP (Entry::kind, m2s_supla.h) -> typ łącznika. Numery są zapisane w NVS.
KIND_RELAY, KIND_METER, KIND_LIGHT, KIND_RGB_LIGHT = 1, 2, 3, 4
KIND_CLIMATE, KIND_THERMO, KIND_CO2, KIND_PM25, KIND_LEAK, KIND_MOTION, KIND_CONTACT = 5, 6, 7, 8, 9, 10, 11
KIND_GROUP, KIND_RGB_GROUP, KIND_COVER, KIND_COVER_RELAYS = 12, 13, 14, 15
KIND_VIRTUAL, KIND_VDIMMER, KIND_VLIGHT, KIND_VRGB = 16, 17, 18, 19

KIND_TYPES = {
    KIND_RELAY: "onoff", KIND_METER: "meter", KIND_LIGHT: "light_cct", KIND_RGB_LIGHT: "light_rgb",
    KIND_CLIMATE: "climate", KIND_THERMO: "thermo", KIND_CO2: "co2", KIND_PM25: "pm25",
    KIND_LEAK: "leak", KIND_MOTION: "motion", KIND_CONTACT: "contact",
    KIND_GROUP: "light_group", KIND_RGB_GROUP: "light_rgb_group",
    KIND_COVER: "cover", KIND_COVER_RELAYS: "cover_relays",
    KIND_VIRTUAL: "virtual_switch", KIND_VDIMMER: "virtual_dimmer", KIND_VLIGHT: "virtual_cct", KIND_VRGB: "virtual_rgb",
}
# Element supla-device, który dla danego rodzaju tworzy bramka ESP (m2s_supla.cpp, supla_task) -> typ kanału w pliku
# konfiguracji supla-device dla Linuksa. Ta sama klasa bazowa = ten sam typ kanału SUPLA; po zmianie odwzorowania
# w supla_config.py importer odmówi, zamiast zarejestrować inny typ kanału.
EXPECTED_SUPLA = {
    KIND_RELAY: "CustomRelay",                 # ESP: MatterRelay : VirtualRelay
    KIND_METER: "MatterMeter",                 # ESP: MatterMeter : ElectricityMeter, fazy 2 i 3 nieobsługiwane
    KIND_LIGHT: "MatterLight",                 # ESP: MatterLight(false) : LightingPwmBase, DIMMER | DIMMER_CCT
    KIND_RGB_LIGHT: "MatterRgbLight",          # ESP: MatterLight(true), pięć funkcji RGBW
    KIND_CLIMATE: "ThermHygroMeterParsed",     # ESP: MatterClimate : ThermHygroMeter
    KIND_THERMO: "ThermometerParsed",          # ESP: MatterThermo : Thermometer
    KIND_CO2: "GeneralPurposeMeasurementParsed",
    KIND_PM25: "GeneralPurposeMeasurementParsed",
    KIND_LEAK: "BinaryParsed",                 # ESP: MatterBinary : BinaryBase
    KIND_MOTION: "BinaryParsed",
    KIND_CONTACT: "BinaryParsed",
    KIND_GROUP: "MatterLight",
    KIND_RGB_GROUP: "MatterRgbLight",
    KIND_COVER: "MatterCover",                 # ESP: MatterCover : RollerShutterInterface
    KIND_COVER_RELAYS: "MatterRelayCover",     # ESP: MatterRelayCover : RollerShutter
    KIND_VIRTUAL: "CustomRelay",               # ESP: VirtualSwitch : VirtualRelay
    KIND_VDIMMER: "MatterDimmer",              # ESP: VirtualLight, kanał DIMMER
    KIND_VLIGHT: "MatterLight",
    KIND_VRGB: "MatterRgbLight",
}
KIND_LABELS = {
    1: "przekaźnik", 2: "licznik energii", 3: "światło (biel)", 4: "światło RGB", 5: "temperatura i wilgotność",
    6: "temperatura", 7: "CO2", 8: "pył PM2.5", 9: "czujnik zalania", 10: "czujnik ruchu", 11: "czujnik otwarcia",
    12: "grupa świateł (biel)", 13: "grupa świateł (RGB)", 14: "roleta", 15: "roleta (2 przekaźniki)",
    16: "przełącznik wirtualny", 17: "ściemniacz wirtualny", 18: "żarówka wirtualna (biel)", 19: "żarówka wirtualna RGB",
}
GROUP_MEMBER_KIND = {KIND_GROUP: KIND_LIGHT, KIND_RGB_GROUP: KIND_RGB_LIGHT}
VIRTUAL_KINDS = (KIND_VIRTUAL, KIND_VDIMMER, KIND_VLIGHT, KIND_VRGB)
ENTRY_DETACHED = 0x01
# Licznik ESP podaje napięcie, prąd, moc czynną i energię pobraną (MatterMeter::setVoltage/setCurrent/setPowerActive/setFwdActEnergy).
METER_MEASUREMENTS = ("voltage", "current", "power", "energy")

# Rozmiary rekordów (sizeof na ESP32-S3) i największa liczba rekordów - jak REC w file.js.
REC = {
    "devs": (16, 64), "groups": (136, 16), "remotes": (120, 8), "rules": (8, 32), "lrules": (16, 16),
    "rwin": (8, 32), "lwin": (8, 16), "pushr": (88, 24), "push": (104, 1), "devinfo": (96, 64),
    "loose": (16, 16), "spare": (8, 8), "devdac": (16, 64),
}
REMOTE_DUAL, REMOTE_WHEEL = 1, 2
NOTIFY_SENSOR, NOTIFY_REMOTE, NOTIFY_LEVEL = 1, 2, 3
NOTIFY_EV_OFFLINE, NOTIFY_EV_BATTERY, NOTIFY_EV_CRASH, NOTIFY_EV_UPDATE = 0x01, 0x02, 0x04, 0x08
RELAY_COVER_MAGIC = 0x4D325243  # "M2RC" (MatterRelayCover::Saved w m2s_supla.cpp)
RELAY_COVER_MAX_MS = 600_000     # RS_MAX_OPERATION_TIME_MS w supla-device (10 min)

# ---- Matter (CHIP) ---------------------------------------------------------------------------------------------------------

# Kontroler bramki ESP (esp_matter_controller, ExampleOperationalCredentialsIssuer z indeksem 0): klucze i certyfikaty CA
# w przestrzeni CHIP_KVS. Klucz o długości 16 znaków i więcej ESP zapisuje jako 15 pierwszych znaków hex SHA-1 nazwy
# (KeyValueStoreManagerImpl.cpp w connectedhomeip/src/platform/ESP32).
CHIP_NS = "CHIP_KVS"
OP_CREDS_NAMES = ("ExampleOpCredsCAKey", "ExampleOpCredsICAKey", "ExampleCARootCert", "ExampleCAIntermediateCert")
OP_CREDS_INDICES = range(0, 4)
CONTROLLER_NODE_ID = 112233      # esp_matter::controller init(112233, 1, ...) w bramce ESP - tylko do opisu
DEFAULT_VENDOR_ID = 65521        # VENDOR_ID matterjs-server bez zmiennej (wartość domyślna w compose)
DEFAULT_FABRIC_ID = 1
KVS_HASH_FROM = 16

# OpenThread w ESP-IDF: przestrzeń "openthread", klucz "OT%02x%02x" (klucz ustawień, indeks); aktywny dataset = klucz 1.
OT_NS = "openthread"
OT_ACTIVE_DATASET = "OT0100"
# Typy TLV datasetu MeshCoP.
TLV_CHANNEL, TLV_PANID, TLV_XPANID, TLV_NAME, TLV_PSKC, TLV_NETWORK_KEY, TLV_MESH_PREFIX = 0, 1, 2, 3, 4, 5, 7
TLV_ACTIVE_TIMESTAMP = 14

LINUX_UID = 1000                 # użytkownik kontenerów bridge, supla i matter-server

_HOSTNAME = re.compile(r"(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")
_MAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}")
_SLUG = re.compile(r"[^a-z0-9]+")
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:$|-)")


class EspImportError(ValueError):
    """Plik nie jest poprawną kopią bramki ESP albo nie da się go zaimportować - treść trafia do użytkownika."""


# ---- plik i wpisy NVS ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NvsEntry:
    ns: str
    key: str
    type: int
    value: bytes = field(repr=False)

    def int_value(self) -> int:
        size = _INT_SIZES[self.type]
        return int.from_bytes(self.value[:size], "little", signed=bool(self.type & 0x10))

    def text(self) -> str:
        return self.value.split(b"\x00", 1)[0].decode("utf-8", "replace")


@dataclass
class Backup:
    firmware: str
    kind: int
    entries: dict[tuple[str, str], NvsEntry]

    def get(self, ns: str, key: str) -> NvsEntry | None:
        return self.entries.get((ns, key))

    def blob(self, ns: str, key: str) -> bytes | None:
        entry = self.get(ns, key)
        return entry.value if entry is not None and entry.type in (T_BLOB, T_STR) else None

    def text(self, ns: str, key: str) -> str | None:
        entry = self.get(ns, key)
        return entry.text() if entry is not None and entry.type == T_STR else None

    def number(self, ns: str, key: str) -> int | None:
        entry = self.get(ns, key)
        return entry.int_value() if entry is not None and entry.type in _INT_SIZES else None


def parse_backup(data: bytes) -> Backup:
    """Sprawdza plik dokładnie tak jak odtwarzanie w bramce (walk w m2s_backup.cpp) i zwraca jego wpisy."""
    if len(data) < HEADER + 1 + SHA_LEN:
        raise EspImportError("plik jest za krótki - to nie jest kopia bramki ESP (.m2s)")
    if len(data) > FILE_MAX:
        raise EspImportError(f"plik jest za duży ({len(data)} B, najwyżej {FILE_MAX} B)")
    if data[:8] != MAGIC:
        raise EspImportError("zła sygnatura pliku - to nie jest kopia bramki ESP (.m2s)")
    fmt = struct.unpack_from("<I", data, 8)[0]
    if fmt != FORMAT:
        raise EspImportError(f"nieznany format pliku: {fmt} (znany: {FORMAT})")
    body, digest = data[:-SHA_LEN], data[-SHA_LEN:]
    if not hmac.compare_digest(hashlib.sha256(body).digest(), digest):
        raise EspImportError("zła suma kontrolna SHA-256 - plik jest uszkodzony albo był zmieniany")
    firmware = data[12:44].split(b"\x00", 1)[0].decode("utf-8", "replace")
    kind = data[63]
    entries: dict[tuple[str, str], NvsEntry] = {}
    pos, end, count = HEADER, len(body), 0
    while True:
        if pos >= end:
            raise EspImportError("brak znacznika końca listy wpisów")
        ns_len = body[pos]
        pos += 1
        if ns_len == 0:
            if pos != end:
                raise EspImportError("dane za znacznikiem końca listy wpisów")
            break
        where = f"wpis {count + 1}"
        if ns_len > NAME_MAX or pos + ns_len + 1 > end:
            raise EspImportError(f"{where}: zła długość przestrzeni")
        ns = body[pos:pos + ns_len]
        pos += ns_len
        key_len = body[pos]
        pos += 1
        if key_len == 0 or key_len > NAME_MAX or pos + key_len + 5 > end:
            raise EspImportError(f"{where}: zła długość klucza")
        key = body[pos:pos + key_len]
        pos += key_len
        vtype = body[pos]
        length = struct.unpack_from("<I", body, pos + 1)[0]
        pos += 5
        if length > VALUE_MAX or pos + length > end:
            raise EspImportError(f"{where}: zła długość wartości")
        size = _INT_SIZES.get(vtype)
        if (length != size) if size else vtype not in (T_STR, T_BLOB):
            raise EspImportError(f"{where}: nieznany typ albo zła długość liczby")
        if b"\x00" in ns or b"\x00" in key:
            raise EspImportError(f"{where}: bajt 0 w nazwie")
        try:
            name = (ns.decode("ascii"), key.decode("ascii"))
        except UnicodeDecodeError:
            raise EspImportError(f"{where}: nazwa spoza ASCII") from None
        entries[name] = NvsEntry(name[0], name[1], vtype, bytes(body[pos:pos + length]))
        pos += length
        count += 1
    if count == 0:
        raise EspImportError("kopia nie zawiera żadnych wpisów")
    return Backup(firmware=firmware, kind=kind, entries=entries)


def version_tuple(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.match(text.strip())
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def check_firmware(firmware: str, *, network_only: bool = False) -> tuple[list[str], list[str]]:
    """(problemy, uwagi) dla wersji firmware z nagłówka."""
    limit = KNOWN_NETWORK_FIRMWARE if network_only else KNOWN_FIRMWARE
    known = version_tuple(limit)
    found = version_tuple(firmware)
    if found is None:
        return [], [f"wersja firmware „{firmware}” nie jest numerem wydania (wersja rozwojowa?) - układ rekordów "
                    f"przyjęty jak w {limit}"]
    if known is not None and found > known:
        network_limit = version_tuple(KNOWN_NETWORK_FIRMWARE)
        if not network_only and network_limit is not None and found <= network_limit:
            return [f"pełny import z firmware nowszego niż {limit} nie obsługuje jeszcze usuniętych kanałów SUPLA. "
                    "Wybierz „Tylko sieć Thread i sparowane urządzenia Matter” i ponownie wskaż plik."], []
        return [f"kopia z firmware {firmware}, nowszego niż obsługiwany w tym trybie {limit} - "
                "zaktualizuj bramkę Linux"], []
    return [], []


# ---- rekordy przestrzeni m2s -----------------------------------------------------------------------------------------------


def _records(backup: Backup, key: str, problems: list[str]) -> list[bytes]:
    raw = backup.blob("m2s", key)
    if raw is None:
        return []
    size, maximum = REC[key]
    if len(raw) % size or len(raw) // size > maximum:
        problems.append(f"m2s/{key}: zła długość ({len(raw)} B, rekord {size} B, najwyżej {maximum})")
        return []
    if key == "push" and len(raw) != size:
        problems.append(f"m2s/{key}: zła długość ({len(raw)} B, oczekiwano {size} B)")
        return []
    return [raw[i:i + size] for i in range(0, len(raw), size)]


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


@dataclass(frozen=True)
class EspEntry:
    index: int
    node: int
    endpoint: int
    kind: int
    flags: int
    extra: int

    @property
    def detached(self) -> bool:
        return bool(self.flags & ENTRY_DETACHED)


@dataclass(frozen=True)
class EspGroup:
    kind: int
    members: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class EspRemote:
    node: int
    type: int
    endpoints: tuple[int, ...]
    rules: tuple[tuple[int, int], ...]  # (kanał albo -1, akcja) dla kolejnych gestów
    name: str


@dataclass(frozen=True)
class EspDevInfo:
    node: int
    vendor_id: int
    product_id: int
    vendor: str
    product: str
    software: str


def decode_entries(rows: list[bytes]) -> list[EspEntry]:
    out = []
    for i, r in enumerate(rows):
        node, endpoint, kind, flags, extra = struct.unpack_from("<QHBBI", r)
        out.append(EspEntry(i, node, endpoint, kind, flags, extra))
    return out


def decode_groups(rows: list[bytes], problems: list[str]) -> list[EspGroup]:
    out = []
    for g, r in enumerate(rows):
        kind, count = r[0], r[1]
        if count > 8:
            problems.append(f"grupa {g + 1}: {count} świateł (najwyżej 8)")
            count = 0
        out.append(EspGroup(kind, tuple(struct.unpack_from("<QH", r, 8 + k * 16) for k in range(count))))
    return out


def decode_remotes(rows: list[bytes]) -> list[EspRemote]:
    out = []
    for r in rows:
        node = struct.unpack_from("<Q", r, 0)[0]
        count = min(r[9], 9)
        gestures = tuple((struct.unpack_from("<b", r, 20 + g * 2)[0], r[21 + g * 2]) for g in range(15))
        out.append(EspRemote(node, r[8], tuple(r[10:10 + count]), gestures, _cstr(r[50:116])))
    return out


def decode_devinfo(rows: list[bytes]) -> dict[int, EspDevInfo]:
    out = {}
    for r in rows:
        node, _seq, vid, pid = struct.unpack_from("<QIHH", r)
        out[node] = EspDevInfo(node, vid, pid, _cstr(r[16:40]), _cstr(r[40:72]), _cstr(r[72:96]))
    return out


def _windows(rows: list[bytes]) -> list[dict[str, int] | None]:
    out: list[dict[str, int] | None] = []
    for r in rows:
        start, end, days = struct.unpack_from("<HHB", r)
        valid = start < 1440 and end < 1440 and days != 0 and not days & 0x80
        out.append({"from": start, "to": end, "days": days} if valid else None)
    return out


# ---- TLV Matter (minimalny dekoder) ----------------------------------------------------------------------------------------


class TlvError(ValueError):
    pass


TLV_MAX_DEPTH = 16       # certyfikaty i dane fabric Matter mają zagnieżdżenie 3-4
TLV_MAX_ITEMS = 4096     # najwięcej elementów jednego kontenera


def decode_tlv(data: bytes) -> Any:
    """Pierwszy element TLV Matter. Kontenery jako listy par (znacznik, wartość); znacznik kontekstowy to liczba."""
    value, _pos = _tlv_element(data, 0)
    return value[1]


def _tlv_element(data: bytes, pos: int, depth: int = 0) -> tuple[tuple[Any, Any], int]:
    if depth > TLV_MAX_DEPTH:
        raise TlvError("zbyt głębokie zagnieżdżenie TLV")
    if pos >= len(data):
        raise TlvError("koniec danych TLV")
    control = data[pos]
    pos += 1
    tag_control, etype = control >> 5, control & 0x1F
    tag: Any
    tag_len = (0, 1, 2, 4, 2, 4, 6, 8)[tag_control]
    if pos + tag_len > len(data):
        raise TlvError("ucięty znacznik TLV")
    if tag_control == 0:
        tag = None
    elif tag_control == 1:
        tag = data[pos]
    else:
        tag = ("profile", data[pos:pos + tag_len].hex())
    pos += tag_len
    if etype <= 0x07:
        size = 1 << (etype & 0x03)
        if pos + size > len(data):
            raise TlvError("ucięta liczba TLV")
        value: Any = int.from_bytes(data[pos:pos + size], "little", signed=etype < 0x04)
        return (tag, value), pos + size
    if etype in (0x08, 0x09):
        return (tag, etype == 0x09), pos
    if etype in (0x0A, 0x0B):
        size = 4 if etype == 0x0A else 8
        if pos + size > len(data):
            raise TlvError("ucięta liczba zmiennoprzecinkowa TLV")
        return (tag, struct.unpack_from("<f" if size == 4 else "<d", data, pos)[0]), pos + size
    if 0x0C <= etype <= 0x13:
        size = 1 << (etype & 0x03)
        if pos + size > len(data):
            raise TlvError("ucięta długość napisu TLV")
        length = int.from_bytes(data[pos:pos + size], "little")
        pos += size
        if pos + length > len(data):
            raise TlvError("ucięty napis TLV")
        raw = bytes(data[pos:pos + length])
        return (tag, raw.decode("utf-8", "replace") if etype < 0x10 else raw), pos + length
    if etype == 0x14:
        return (tag, None), pos
    if etype in (0x15, 0x16, 0x17):
        items = []
        while True:
            if pos >= len(data):
                raise TlvError("niezamknięty kontener TLV")
            if data[pos] == 0x18:
                return (tag, items), pos + 1
            if len(items) >= TLV_MAX_ITEMS:
                raise TlvError("za dużo elementów kontenera TLV")
            item, pos = _tlv_element(data, pos, depth + 1)
            items.append(item)
    raise TlvError(f"nieznany typ elementu TLV 0x{etype:02x}")


def tlv_field(container: Any, tag: int) -> Any:
    if isinstance(container, list):
        for item_tag, value in container:
            if item_tag == tag:
                return value
    return None


def cert_subject(cert_tlv: bytes) -> dict[int, Any]:
    """Pola podmiotu certyfikatu Matter w TLV (znacznik 6): 17 = node id, 19 = icac id, 20 = rcac id, 21 = fabric id."""
    subject = tlv_field(decode_tlv(cert_tlv), 6)
    if not isinstance(subject, list):
        raise TlvError("certyfikat bez podmiotu")
    return {tag: value for tag, value in subject if isinstance(tag, int)}


def cert_public_key(cert_tlv: bytes) -> bytes:
    key = tlv_field(decode_tlv(cert_tlv), 9)
    if not isinstance(key, bytes) or len(key) != 65 or key[0] != 0x04:
        raise TlvError("certyfikat bez klucza publicznego P-256")
    return key


def kvs_key(name: str) -> str:
    """Nazwa klucza w NVS, pod którą CHIP na ESP32 zapisuje klucz KVS o danej nazwie."""
    if len(name) >= KVS_HASH_FROM:
        return hashlib.sha1(name.encode()).hexdigest()[:15]
    return name


def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def compressed_fabric_id(root_public_key: bytes, fabric_id: int) -> int:
    """Skrócony identyfikator fabric (specyfikacja Matter 4.3.2.2): HKDF z klucza publicznego RCAC bez bajtu 0x04."""
    if len(root_public_key) != 65 or root_public_key[0] != 0x04:
        raise ValueError("klucz publiczny P-256 w postaci nieskompresowanej (65 B)")
    return int.from_bytes(hkdf_sha256(root_public_key[1:], fabric_id.to_bytes(8, "big"), b"CompressedFabric", 8), "big")


@dataclass
class MatterIdentity:
    sdk_config: dict[str, str] = field(repr=False)  # pełna nazwa klucza CHIP -> base64 (format chip.json)
    fabric_index: int
    vendor_id: int
    fabric_id: int
    node_id: int
    compressed_fabric_id: int
    label: str
    unknown_hashed: int  # klucze CHIP_KVS zapisane skrótem, których nazwy importer nie zna (sesje, liczniki - niepotrzebne)


def extract_matter(backup: Backup, problems: list[str]) -> MatterIdentity | None:
    """Tożsamość kontrolera Matter z przestrzeni CHIP_KVS w formacie chip.json (`sdk-config`)."""
    chip = {key: e for (ns, key), e in backup.entries.items() if ns == CHIP_NS}
    if not chip:
        problems.append("brak danych kontrolera Matter (przestrzeń CHIP_KVS) - bez nich trzeba by parować wszystko od nowa")
        return None
    names: dict[str, str] = {}
    for base in OP_CREDS_NAMES:
        for index in OP_CREDS_INDICES:
            names[kvs_key(f"{base}{index}")] = f"{base}{index}"
    sdk: dict[str, str] = {}
    unknown = 0
    for key, entry in chip.items():
        full = names.get(key)
        if full is None and (key.startswith("f/") or key.startswith("g/")):
            full = key
        if full is None:
            unknown += 1
            continue
        sdk[full] = base64.b64encode(entry.value).decode()
    raw = {k: base64.b64decode(v) for k, v in sdk.items()}
    cred_indices = sorted(i for i in OP_CREDS_INDICES if f"ExampleOpCredsCAKey{i}" in raw and f"ExampleCARootCert{i}" in raw)
    if not cred_indices:
        problems.append("brak klucza i certyfikatu głównego CA kontrolera Matter (ExampleOpCredsCAKey/ExampleCARootCert)")
        return None
    # matterjs-server bierze zestaw 1, a bez niego pierwszy - ESP ma zestaw 0.
    cred = 1 if 1 in cred_indices else cred_indices[0]
    ca_key = raw[f"ExampleOpCredsCAKey{cred}"]
    if len(ca_key) != 97 or ca_key[0] != 0x04:
        problems.append("klucz CA kontrolera Matter w nieznanym formacie (oczekiwano 97 B: klucz publiczny i prywatny P-256)")
        return None
    root_pub = ca_key[:65]
    if root_pub not in raw[f"ExampleCARootCert{cred}"]:
        problems.append("certyfikat główny CA nie pasuje do klucza CA kontrolera Matter")
        return None
    fabrics = sorted({int(m[1], 16) for k in raw if (m := re.match(r"^f/([0-9a-fA-F]+)/r$", k))})
    chosen = None
    for index in fabrics:
        try:
            if cert_public_key(raw[f"f/{index:x}/r"]) == root_pub:
                chosen = index
                break
        except (TlvError, struct.error, IndexError):
            continue
    if chosen is None:
        problems.append("w tabeli fabric kontrolera Matter nie ma fabric podpisanego przez jego CA")
        return None
    prefix = f"f/{chosen:x}"
    for sub in ("n", "m", "k/0"):
        if f"{prefix}/{sub}" not in raw:
            problems.append(f"brak wpisu {prefix}/{sub} kontrolera Matter")
            return None
    try:
        subject = cert_subject(raw[f"{prefix}/n"])
        node_id, fabric_id = subject.get(17), subject.get(21)
        meta = decode_tlv(raw[f"{prefix}/m"])
        vendor_id = tlv_field(meta, 0)
        label = tlv_field(meta, 1) or ""
        keyset = decode_tlv(raw[f"{prefix}/k/0"])
        keys = tlv_field(keyset, 3) or []
        has_key = any(isinstance(tlv_field(k, 6), bytes) and len(tlv_field(k, 6)) == 16 for _t, k in keys)
    except (TlvError, struct.error, IndexError) as err:
        problems.append(f"nie można odczytać danych fabric kontrolera Matter: {err}")
        return None
    if not isinstance(node_id, int) or not isinstance(fabric_id, int) or not isinstance(vendor_id, int):
        problems.append("certyfikat albo metadane fabric kontrolera Matter bez numeru węzła, fabric albo producenta")
        return None
    if not has_key:
        problems.append("brak klucza IPK w danych fabric kontrolera Matter")
        return None
    return MatterIdentity(
        sdk_config=sdk, fabric_index=chosen, vendor_id=vendor_id, fabric_id=fabric_id, node_id=node_id,
        compressed_fabric_id=compressed_fabric_id(root_pub, fabric_id), label=str(label), unknown_hashed=unknown,
    )


# ---- Thread ----------------------------------------------------------------------------------------------------------------


@dataclass
class ThreadDataset:
    hex: str = field(repr=False)
    name: str
    channel: int
    pan_id: int
    ext_pan_id: str


def parse_dataset(raw: bytes) -> ThreadDataset:
    """Sprawdza TLV datasetu MeshCoP; klucz sieci musi być w środku (ESP-IDF z mbedtls nie używa referencji kluczy)."""
    tlvs: dict[int, bytes] = {}
    pos = 0
    while pos < len(raw):
        if pos + 2 > len(raw):
            raise ValueError("ucięty TLV datasetu")
        t, length = raw[pos], raw[pos + 1]
        pos += 2
        if pos + length > len(raw):
            raise ValueError("ucięty TLV datasetu")
        tlvs[t] = raw[pos:pos + length]
        pos += length
    for t, label, size in ((TLV_CHANNEL, "kanał", 3), (TLV_PANID, "PAN ID", 2), (TLV_XPANID, "rozszerzony PAN ID", 8),
                           (TLV_NETWORK_KEY, "klucz sieci", 16), (TLV_MESH_PREFIX, "prefiks sieci", 8)):
        if len(tlvs.get(t, b"")) != size:
            raise ValueError(f"dataset bez pola: {label}")
    if TLV_NAME not in tlvs or not 1 <= len(tlvs[TLV_NAME]) <= 16:
        raise ValueError("dataset bez nazwy sieci")
    if TLV_ACTIVE_TIMESTAMP not in tlvs:
        raise ValueError("dataset bez znacznika czasu")
    return ThreadDataset(
        hex=raw.hex(), name=tlvs[TLV_NAME].decode("utf-8", "replace"), channel=int.from_bytes(tlvs[TLV_CHANNEL][1:], "big"),
        pan_id=int.from_bytes(tlvs[TLV_PANID], "big"), ext_pan_id=tlvs[TLV_XPANID].hex(),
    )


# ---- plan ------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanFile:
    path: str              # względem katalogu projektu, np. "config/devices.yaml"
    content: bytes = field(repr=False)
    mode: int = 0o644
    owner: int | None = LINUX_UID  # uid i gid; None = bez zmiany (root przy uruchomieniu z sudo)
    secret: bool = False


@dataclass
class ImportPlan:
    firmware: str
    files: list[PlanFile] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    # Podgląd dla panelu (liczby, adres serwera i e-mail częściowo ukryte) - bez sekretów i bez nazw kanałów.
    stats: dict[str, Any] = field(default_factory=dict)
    network_only: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems

    def file(self, path: str) -> PlanFile | None:
        return next((f for f in self.files if f.path == path), None)

    def text(self) -> str:
        lines = [f"Kopia bramki ESP, firmware {self.firmware}", *self.summary]
        if self.notes:
            lines += ["", "Uwagi:", *(f"- {n}" for n in self.notes)]
        if self.problems:
            lines += ["", "IMPORT NIEMOŻLIWY - problemy:", *(f"- {p}" for p in self.problems)]
        else:
            lines += ["", "Pliki do zapisania:", *(f"- {f.path}{' (sekrety, prawa 0600)' if f.secret else ''}" for f in self.files)]
        return "\n".join(lines) + "\n"


def mask_mail(mail: str) -> str:
    user, _, domain = mail.partition("@")
    return f"{user[:1]}***@{domain}" if domain else "***"


def mask_server(server: str) -> str:
    """Adres serwera SUPLA z ukrytą pierwszą częścią (numer serwera konta), np. `s***.supla.org`."""
    first, _, rest = server.partition(".")
    return f"{first[:1]}***.{rest}" if first and rest else "***"


def _slug(text: str) -> str:
    return _SLUG.sub("_", text.lower()).strip("_")


def _json_bytes(data: Any, indent: int = 1) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=indent) + "\n").encode()


@dataclass
class _Context:
    backup: Backup
    problems: list[str]
    notes: list[str]
    entries: list[EspEntry] = field(default_factory=list)
    groups: list[EspGroup] = field(default_factory=list)
    devinfo: dict[int, EspDevInfo] = field(default_factory=dict)
    remotes: list[EspRemote] = field(default_factory=list)
    devices: list[Device] = field(default_factory=list)


def _default_caption(e: EspEntry, info: EspDevInfo | None) -> str:
    """Nazwa domyślna z bramki ESP (supla_task), gdy użytkownik nie nadał własnej (klucz cn<nr>)."""
    if e.kind in VIRTUAL_KINDS:
        base = {KIND_VIRTUAL: "Przełącznik wirtualny", KIND_VDIMMER: "Ściemniacz wirtualny",
                KIND_VLIGHT: "Żarówka wirtualna", KIND_VRGB: "Żarówka wirtualna RGB"}[e.kind]
        return f"{base} {e.endpoint + 1}"
    if e.kind in (KIND_GROUP, KIND_RGB_GROUP):
        return f"Grupa {e.endpoint + 1} światło{' RGB' if e.kind == KIND_RGB_GROUP else ''}"
    suffix = {KIND_METER: "licznik", KIND_LIGHT: "światło", KIND_RGB_LIGHT: "światło RGB", KIND_CLIMATE: "klimat",
              KIND_THERMO: "temperatura", KIND_CO2: "CO2", KIND_PM25: "PM2.5", KIND_LEAK: "zalanie", KIND_MOTION: "ruch",
              KIND_CONTACT: "otwarcie", KIND_COVER: "roleta", KIND_COVER_RELAYS: "roleta"}.get(e.kind)
    return f"Matter {e.node} {suffix}" if suffix else f"Matter {e.node}/{e.endpoint}"


def _device_name(e: EspEntry, info: EspDevInfo | None, kind: str, taken: set[str], counters: dict[str, int]) -> str:
    if e.kind in VIRTUAL_KINDS:
        base = "wirtualny"
    elif e.kind in (KIND_GROUP, KIND_RGB_GROUP):
        base = "grupa"
    else:
        base = ""
    if base:
        n = counters.get(base, 0)
        while True:
            n += 1
            name = f"{base}_{n}"
            if name not in taken:
                counters[base] = n
                return name
    slug = _slug(info.product if info else "") or "matter"
    token = node_token(e.node)
    if kind in ("meter", "cover_relays", "leak", "climate", "co2", "pm25", "thermo", "motion", "contact"):
        name = f"{slug}_{token}_{kind}"
    else:
        name = f"{slug}_{token}" if e.endpoint == 1 else f"{slug}_{token}_e{e.endpoint}"
    candidate, n = name, 2
    while candidate in taken:
        candidate = f"{name}_{n}"
        n += 1
    return candidate


def _build_devices(ctx: _Context) -> None:
    taken: set[str] = set()
    counters: dict[str, int] = {}
    devices: list[Device] = []
    for e in ctx.entries:
        kind = KIND_TYPES.get(e.kind)
        where = f"kanał {e.index}"
        if kind is None:
            ctx.problems.append(f"{where}: nieznany rodzaj kanału {e.kind} (nowszy firmware?) - Linux nie wie, jaki typ "
                                "kanału SUPLA zarejestrować")
            continue
        info = ctx.devinfo.get(e.node)
        caption = ctx.backup.text("m2s", f"cn{e.index}") or _default_caption(e, info)
        name = _device_name(e, info, kind, taken, counters)
        taken.add(name)
        fields: dict[str, Any] = {"name": name, "type": kind, "supla_channel": e.index, "caption": caption[:100]}
        if e.kind in VIRTUAL_KINDS:
            fields.update(node_id=0, endpoint=0, detached=e.detached)
            if e.detached:
                fields["caption"] = None
        elif e.kind in GROUP_MEMBER_KIND:
            if e.endpoint >= len(ctx.groups):
                continue  # brak grupy zgłasza _nodes
            group = ctx.groups[e.endpoint]
            if group.kind != GROUP_MEMBER_KIND[e.kind]:
                ctx.problems.append(f"{where}: grupa {e.endpoint + 1} ma rodzaj świateł {group.kind}, a kanał - {e.kind}")
                continue
            if e.detached:
                ctx.notes.append(f"{where}: grupa była odłączona - w Linuksie zostaje jako grupa bez świateł")
            fields.update(node_id=0, endpoint=0, members=() if e.detached else group.members)
        elif e.detached:
            fields.update(node_id=0, endpoint=0, detached=True)
            if e.node:
                fields.update(former_node_id=e.node, former_endpoint=e.endpoint)
        else:
            if e.node == 0:
                ctx.problems.append(f"{where}: kanał bez węzła Matter, ale nieodłączony")
                continue
            fields.update(node_id=e.node, endpoint=e.endpoint)
            if kind == "meter":
                fields["measurements"] = METER_MEASUREMENTS
            if kind == "cover_relays":
                down = e.extra & 0xFFFF
                if down == e.endpoint:
                    ctx.problems.append(f"{where}: roleta na dwóch przekaźnikach bez endpointu „dół”")
                    continue
                fields["endpoint_down"] = down
        devices.append(Device(**fields))
    # Licznik ma w Linuksie nazwę od gniazdka na tym samym węźle (manager.link_meter_captions) - nazwa z ESP zostaje
    # tylko, gdy gniazdka nie ma. Nazwa trafia do SUPLA wyłącznie przy pierwszej rejestracji, więc tu niczego nie zmienia.
    plugs = {d.node_id: d for d in devices if d.type == "onoff" and d.has_node}
    for i, d in enumerate(devices):
        plug = plugs.get(d.node_id) if d.type == "meter" and d.has_node else None
        if plug is not None:
            caption = (plug.caption or plug.name) + " - licznik"
            if d.caption != caption and ctx.backup.text("m2s", f"cn{d.supla_channel}"):
                ctx.notes.append(f"kanał {d.supla_channel}: nazwa licznika w panelu Linux wynika z nazwy gniazdka "
                                 f"(„{caption}”); w SUPLA Cloud nazwa się nie zmienia")
            devices[i] = dataclasses.replace(d, caption=caption)
    ctx.devices = devices


def _base_config(existing: str | None, problems: list[str]) -> Config:
    """Ustawienia ogólne z devices.yaml świeżej instalacji (np. web.host po install.sh --lan); bez kanałów."""
    if not existing:
        return Config()
    try:
        current = parse_config(yaml.safe_load(existing) or {})
    except (ConfigError, yaml.YAMLError) as err:
        problems.append(f"istniejący config/devices.yaml jest błędny: {err}")
        return Config()
    if current.devices or current.no_channel or current.names:
        problems.append("config/devices.yaml ma już kanały albo urządzenia - import jest tylko do świeżej instalacji")
    return current


# Błędy, które mogą wyjść z dekodowania niespójnej (choć z poprawną sumą kontrolną) kopii - zamieniane na problem
# planu. Bez AttributeError (to raczej błąd w kodzie niż w danych); ślad stosu trafia do dziennika (bez treści błędu,
# która mogłaby zawierać dane z kopii), żeby błąd programu nie ginął jako „niespójne dane”.
_DATA_ERRORS = (struct.error, RecursionError, OverflowError, TypeError, ValueError, IndexError, KeyError, UnicodeError)


def build_plan(
    data: bytes,
    *,
    existing_devices_yaml: str | None = None,
    include_wifi: bool = False,
    network_only: bool = False,
    now: datetime | None = None,
) -> ImportPlan:
    """Plan importu z treści pliku `.m2s`. Nie dotyka dysku; `existing_devices_yaml` to obecny config/devices.yaml.
    Każdy błąd danych kończy się planem z problemem (nigdy wyjątkiem): plik pochodzi z zewnątrz."""
    try:
        return _build_plan(data, existing_devices_yaml=existing_devices_yaml, include_wifi=include_wifi,
                           network_only=network_only, now=now)
    except EspImportError as err:
        return ImportPlan(firmware="?", network_only=network_only, problems=[str(err)])
    except _DATA_ERRORS as err:
        log.warning("import kopii ESP: niespójne dane (%s) w:\n%s", type(err).__name__,
                    "".join(traceback.format_tb(err.__traceback__)[-6:]).rstrip())
        detail = str(err)[:200]
        return ImportPlan(firmware="?", network_only=network_only, problems=[
            f"kopia ma niespójne dane i nie da się jej zaimportować ({type(err).__name__}{': ' + detail if detail else ''})"])


def _build_plan(
    data: bytes,
    *,
    existing_devices_yaml: str | None,
    include_wifi: bool,
    network_only: bool,
    now: datetime | None,
) -> ImportPlan:
    try:
        backup = parse_backup(data)
    except EspImportError as err:
        return ImportPlan(firmware="?", network_only=network_only, problems=[str(err)])
    plan = ImportPlan(firmware=backup.firmware, network_only=network_only)
    problems, notes = plan.problems, plan.notes
    bad, extra = check_firmware(backup.firmware, network_only=network_only)
    problems += bad
    notes += extra
    if backup.kind == KIND_RESET:
        notes.append("plik zapisany przed przywróceniem ustawień fabrycznych bramki (rodzaj 1) - zawartość jak zwykła kopia")
    elif backup.kind != KIND_PANEL:
        notes.append(f"nieznany rodzaj pliku w nagłówku ({backup.kind})")
    if problems:
        return plan
    ctx = _Context(backup, problems, notes)
    ctx.entries = decode_entries(_records(backup, "devs", problems))
    ctx.groups = decode_groups(_records(backup, "groups", problems), problems)
    ctx.devinfo = decode_devinfo(_records(backup, "devinfo", problems))
    ctx.remotes = decode_remotes(_records(backup, "remotes", problems))
    loose = [struct.unpack_from("<QH", r) for r in _records(backup, "loose", problems)]
    spare = [struct.unpack_from("<Q", r)[0] for r in _records(backup, "spare", problems)]
    # --- Matter i Thread ---
    identity = extract_matter(backup, problems)
    dataset: ThreadDataset | None = None
    ot = backup.blob(OT_NS, OT_ACTIVE_DATASET)
    if ot is None:
        problems.append("brak datasetu sieci Thread (openthread/OT0100) - urządzenia zostałyby w sieci, której Linux nie zna")
    else:
        try:
            dataset = parse_dataset(ot)
        except ValueError as err:
            problems.append(f"dataset sieci Thread: {err}")

    # --- konfiguracja łącznika ---
    base = _base_config(existing_devices_yaml, problems)
    nodes = _nodes(ctx, loose, spare)
    if network_only:
        if include_wifi:
            problems.append("przy imporcie samej sieci Thread i urządzeń Matter nie można przenieść ustawień Wi-Fi")
        if problems:
            return plan
        assert identity is not None and dataset is not None
        config = dataclasses.replace(base, auto_add=False)
        config_text = _FILE_HEADER + yaml.safe_dump(config_to_raw(config), sort_keys=False, allow_unicode=True)
        plan.files.append(PlanFile("config/devices.yaml", config_text.encode()))
        _network_files(plan, ctx, identity, dataset, nodes, 0, now)
        plan.summary = [
            "Tylko sieć Thread i sparowane urządzenia Matter",
            f"Sieć Thread: kanał {dataset.channel}",
            f"Węzły Matter do przeniesienia: {len(nodes)}",
            "Konto, tożsamość i kanały SUPLA oraz ustawienia bramki ESP zostaną pominięte.",
        ]
        plan.stats = {
            "network_only": True, "nodes": len(nodes), "nodes_without_channel": len(nodes),
            "thread_channel": dataset.channel, "channels": 0, "kinds": {}, "detached": 0,
            "groups": 0, "remotes": 0, "rules": 0, "level_rules": 0, "notify_rules": 0,
            "pushover": False, "fingerprints": 0, "covers": 0, "supla_server": "", "supla_mail": "",
            "wifi_in_backup": False, "wifi": False,
        }
        notes.append("Po imporcie wybierz „Dodaj kanał” dla urządzeń, które chcesz udostępnić w SUPLA.")
        return plan

    dac = {struct.unpack_from("<Q", r)[0]: r[8:16].hex() for r in _records(backup, "devdac", problems)}
    if not ctx.entries and not problems:
        problems.append("kopia nie ma żadnych kanałów (m2s/devs) - nie ma czego przenosić do SUPLA")
    _build_devices(ctx)

    # --- SUPLA: tożsamość i konto ---
    guid = backup.blob("supla", "guid")
    authkey = backup.blob("supla", "authkey")
    server = (backup.text("supla", "suplaserver") or "").strip().lower()
    mail = (backup.text("supla", "email") or "").strip()
    if guid is None or len(guid) != 16 or authkey is None or len(authkey) != 16:
        problems.append("brak GUID albo AUTHKEY urządzenia SUPLA (supla/guid, supla/authkey) - bez nich powstałoby nowe "
                        "urządzenie w SUPLA Cloud")
    elif not any(guid) or not any(authkey):
        problems.append("GUID albo AUTHKEY urządzenia SUPLA są puste")
    if not _HOSTNAME.fullmatch(server):
        problems.append("brak albo błędny adres serwera SUPLA (supla/suplaserver)")
    if not _MAIL.fullmatch(mail):
        problems.append("brak albo błędny e-mail konta SUPLA (supla/email)")

    active = {(d.node_id, d.endpoint) for d in ctx.devices if d.has_node}
    active |= {(d.node_id, d.endpoint_down) for d in ctx.devices if d.has_node and d.endpoint_down is not None}
    no_channel: list[tuple[int, int]] = []
    for node, endpoint in loose:
        if (node, endpoint) not in active and (node, endpoint) not in no_channel:
            no_channel.append((node, endpoint))
    config = dataclasses.replace(base, devices=tuple(ctx.devices), no_channel=tuple(no_channel), names=(), auto_add=False)
    config_text = ""
    supla_text = lock_text = ""
    try:
        config = parse_config(config_to_raw(config))  # pełna kontrola, jak przy starcie łącznika
        config_text = _FILE_HEADER + yaml.safe_dump(config_to_raw(config), sort_keys=False, allow_unicode=True)
        if not problems:
            # Urządzenie bramki ESP jest już zarejestrowane bez flag usuwania kanałów: blokada w formacie 1
            # (niżej) zostawia je domyślnie wyłączone, więc i pierwszy plik ich nie wysyła.
            document = build_supla_config(config, server, mail,
                                          channel_deletion=channel_deletion_enabled(default=False))
            locked = lock_entries(config)
            check_lock(config, locked)
            for e in ctx.entries:
                got = locked.get(str(e.index), {}).get("type")
                if e.kind in EXPECTED_SUPLA and got != EXPECTED_SUPLA[e.kind]:
                    problems.append(f"kanał {e.index}: Linux zarejestrowałby {got}, a bramka ESP ma "
                                    f"{EXPECTED_SUPLA[e.kind]} - SUPLA zgłosiłaby konflikt kanałów")
            # Nagłówek jak w write_supla_config: łącznik po starcie nie przepisuje pliku bez potrzeby.
            supla_text = ("# Plik wygenerowany przez `m2s-bridge gen-supla-config` z devices.yaml - nie edytuj ręcznie.\n"
                          "# Zawiera e-mail konta SUPLA: nie umieszczaj go w repozytorium.\n"
                          + yaml.safe_dump(document, sort_keys=False, allow_unicode=True))
            lock_text = json.dumps({"channels": locked}, indent=2, ensure_ascii=False) + "\n"
    except (ConfigError, ValueError) as err:
        problems.append(f"kanały nie mieszczą się w konfiguracji Linux: {err}")

    by_channel = {d.supla_channel: d for d in config.devices}
    rules_data = _rules(ctx, by_channel)
    remotes_data = _remotes(ctx, by_channel)
    notify_settings, pushover = _notify(ctx, remotes_data)
    virtual_state = _virtual_state(ctx, by_channel)
    covers = _relay_covers(ctx, by_channel)
    wifi_file = _wifi(ctx) if include_wifi else None
    if not include_wifi and backup.text("supla", "wifissid"):
        notes.append("dane Wi-Fi bramki pominięte (opcja --with-wifi zapisze je jako sieć dla urządzeń Matter over Wi-Fi)")

    # --- węzły Matter ---
    otaprov = backup.number("m2s", "otaprov") or 0
    if otaprov and otaprov not in nodes:
        notes.append(f"węzeł {otaprov} (dostawca aktualizacji modułu radiowego ESP) nie jest przenoszony - w Linuksie "
                     "niepotrzebny; zostaje sparowany z siecią, ale nikt się z nim nie łączy")
    detached_nodes = sorted({d.former_node_id for d in config.devices if d.former_node_id} - set(nodes))
    if detached_nodes:
        notes.append("węzły kanałów odłączonych nie są przenoszone do kontrolera: "
                     + ", ".join(str(n) for n in detached_nodes))
    if problems:
        return plan

    assert identity is not None and dataset is not None and guid is not None and authkey is not None
    files = plan.files
    files.append(PlanFile("config/devices.yaml", config_text.encode()))
    files.append(PlanFile("config/supla/account.json", _json_bytes({"server": server, "mail": mail}, indent=None),
                          0o600, secret=True))
    files.append(PlanFile("config/supla/supla-device.yaml", supla_text.encode(), 0o600, secret=True))
    files.append(PlanFile(f"config/supla/{LOCK_FILE_NAME}", lock_text.encode()))
    files.append(PlanFile("data/supla/guid_auth.yaml",
                          f"guid: {guid.hex().upper()}\nauthkey: {authkey.hex().upper()}\n".encode(), 0o600, secret=True))
    for channel, text in covers.items():
        files.append(PlanFile(f"data/supla/m2s_relay_cover_{channel}.txt", text.encode()))
    _network_files(plan, ctx, identity, dataset, nodes, len(config.devices), now)
    if virtual_state:
        files.append(PlanFile("config/virtual-state.json", _json_bytes({"channels": virtual_state})))
    fingerprints = {str(n): fp for n, fp in sorted(dac.items()) if re.fullmatch(r"[0-9a-f]{16}", fp) and fp != "0" * 16}
    if fingerprints:
        files.append(PlanFile("config/fingerprints.json", _json_bytes({"nodes": fingerprints}), 0o600))
    if remotes_data:
        files.append(PlanFile("config/remotes.json", _json_bytes({"version": 1, "remotes": remotes_data, "ignored": []})))
    if rules_data["rules"] or rules_data["level_rules"]:
        files.append(PlanFile("config/rules.json", _json_bytes({"version": 1, **rules_data})))
    if notify_settings is not None:
        files.append(PlanFile("config/notify.json", _json_bytes(notify_settings)))
    if pushover is not None:
        files.append(PlanFile("config/pushover.json", _json_bytes(pushover), 0o600, secret=True))
    if wifi_file is not None:
        files.append(PlanFile("config/wifi.json", _json_bytes(wifi_file, indent=None), 0o600, secret=True))
    # --- podsumowanie (bez sekretów) ---
    s = plan.summary
    s.append(f"Konto SUPLA: serwer {server}, e-mail {mask_mail(mail)}; GUID i AUTHKEY z kopii (to samo urządzenie)")
    s.append(f"Kanały SUPLA: {len(config.devices)}")
    for d in sorted(config.devices, key=lambda d: d.supla_channel):
        esp = ctx.entries[d.supla_channel]
        target = ("odłączony" if d.detached else
                  f"świateł w grupie: {len(d.members)}" if d.members or esp.kind in GROUP_MEMBER_KIND else
                  "wirtualny" if esp.kind in VIRTUAL_KINDS else f"węzeł {d.node_id}/{d.endpoint}")
        s.append(f"  {d.supla_channel:>3}  {KIND_LABELS.get(esp.kind, esp.kind)} -> {d.type} ({target}): {d.caption or d.name}")
    s.append(f"Matter: producent {identity.vendor_id} (0x{identity.vendor_id:04X}), fabric {identity.fabric_id}, "
             f"kontroler węzeł {identity.node_id}, skrócony id fabric {identity.compressed_fabric_id:016X}")
    s.append(f"Węzły Matter do przeniesienia: {len(nodes)}" + (f" (w tym bez kanału: {len(spare)})" if spare else ""))
    s.append(f"Sieć Thread: „{dataset.name}”, kanał {dataset.channel}, PAN ID 0x{dataset.pan_id:04X}, "
             f"rozszerzony PAN ID {dataset.ext_pan_id}")
    extras = [f"grupy: {sum(1 for d in config.devices if d.members)}",
              f"piloty: {len(remotes_data)}", f"reguły: {len(rules_data['rules'])}",
              f"reguły progowe: {len(rules_data['level_rules'])}",
              f"powiadomienia: {len(notify_settings['rules']) if notify_settings else 0} reguł"
              + (", konto Pushover" if pushover else ""),
              f"odciski urządzeń: {len(fingerprints)}", f"kalibracje rolet: {len(covers)}",
              f"stany kanałów wirtualnych: {len(virtual_state)}"]
    s.append("Dodatkowo: " + ", ".join(extras))
    kinds: dict[str, int] = {}
    for e in ctx.entries:
        label = KIND_LABELS.get(e.kind, str(e.kind))
        kinds[label] = kinds.get(label, 0) + 1
    plan.stats = {
        "channels": len(config.devices),
        "kinds": kinds,
        "detached": sum(1 for d in config.devices if d.detached),
        "nodes": len(nodes),
        "nodes_without_channel": len(spare),
        "groups": sum(1 for d in config.devices if d.members),
        "remotes": len(remotes_data),
        "rules": len(rules_data["rules"]),
        "level_rules": len(rules_data["level_rules"]),
        "notify_rules": len(notify_settings["rules"]) if notify_settings else 0,
        "pushover": pushover is not None,
        "fingerprints": len(fingerprints),
        "covers": len(covers),
        "supla_server": mask_server(server),
        "supla_mail": mask_mail(mail),
        "thread_channel": dataset.channel,
        "wifi_in_backup": bool(backup.text("supla", "wifissid")),
        "wifi": wifi_file is not None,
    }
    notes.append("automatyczne dopisywanie kanałów wyłączone (auto_add: false): urządzenia bez kanału dodasz przyciskiem "
                 "„Dodaj kanał”; automat włączysz w config/devices.yaml po sprawdzeniu listy")
    if identity.unknown_hashed:
        notes.append(f"pominięto {identity.unknown_hashed} wpisów kontrolera Matter zapisanych skrótem (sesje, liczniki, "
                     "lista dostępu - niepotrzebne do przeniesienia)")
    if notify_settings is not None and (backup.blob("m2s", "push") or b"\x00" * 104)[101] & NOTIFY_EV_CRASH:
        notes.append("powiadomienie o restarcie bramki po awarii nie ma odpowiednika w Linuksie")
    return plan


def _network_files(plan: ImportPlan, ctx: _Context, identity: MatterIdentity, dataset: ThreadDataset,
                   nodes: list[int], channels: int, now: datetime | None) -> None:
    """Te same dane kontrolera i sieci w obu trybach, niezależnie od konfiguracji SUPLA."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    backup, files = ctx.backup, plan.files
    files.append(PlanFile("data/matter/chip.json", _json_bytes({"sdk-config": identity.sdk_config}, indent=2), 0o600,
                          secret=True))
    last_node = max([*nodes, backup.number("m2s", "lastnode") or 0, 0])
    node_file = {
        "vendor_info": {},
        "last_node_id": last_node,
        "nodes": {str(n): _node_entry(n, ctx.devinfo.get(n), moment) for n in sorted(nodes)},
    }
    files.append(PlanFile(f"data/matter/{identity.compressed_fabric_id}.json", _json_bytes(node_file, indent=2)))
    files.append(PlanFile("data/otbr/dataset-active.txt", (dataset.hex + "\n").encode(), 0o600, owner=None, secret=True))
    plan.env = {
        "MATTER_VENDOR_ID": str(identity.vendor_id),
        "MATTER_FABRIC_ID": str(identity.fabric_id),
        "M2S_IMPORT_NODES": str(len(nodes)),
        "M2S_THREAD_HANDOFF": "1",
        "M2S_IMPORT_CHANNELS": str(channels),
        "M2S_IMPORT_FIRMWARE": re.sub(r"[^A-Za-z0-9._-]", "_", backup.firmware) or "unknown",
    }
    if plan.network_only:
        plan.env["M2S_IMPORT_NETWORK_ONLY"] = "1"
    env_text = "".join(f"{k}={v}\n" for k, v in plan.env.items())
    files.append(PlanFile("data/esp-import/import.env", env_text.encode()))


def _node_entry(node: int, info: EspDevInfo | None, moment: datetime) -> dict[str, Any]:
    """Węzeł w pliku serwera `python-matter-server`. matterjs-server przenosi tylko węzły z co najmniej jednym atrybutem,
    więc każdy dostaje opis z BasicInformation (bramka ESP pamięta go w m2s/devinfo); resztę kontroler odczyta sam."""
    attributes: dict[str, Any] = {}
    if info is not None:
        if info.vendor:
            attributes["0/40/1"] = info.vendor
        if info.vendor_id:
            attributes["0/40/2"] = info.vendor_id
        if info.product:
            attributes["0/40/3"] = info.product
        if info.product_id:
            attributes["0/40/4"] = info.product_id
        if info.software:
            attributes["0/40/10"] = info.software
    if not attributes:
        attributes["0/40/3"] = ""
    stamp = moment.strftime("%Y-%m-%dT%H:%M:%S.%f")
    return {
        "node_id": node,
        "date_commissioned": stamp,
        "last_interview": stamp,
        "interview_version": 6,
        "available": False,
        "is_bridge": False,
        "attributes": attributes,
        "attribute_subscriptions": [],
    }


def _nodes(ctx: _Context, loose: list[tuple[int, int]], spare: list[int]) -> list[int]:
    """Odczytaj sparowania z rejestru, zanim powstaną kanały. Sam opis devinfo może być nieaktualny."""
    found: set[int] = set()
    for entry in ctx.entries:
        if entry.kind in GROUP_MEMBER_KIND:
            if entry.endpoint >= len(ctx.groups):
                ctx.problems.append(f"kanał {entry.index}: grupa świateł {entry.endpoint + 1} "
                                    "nie istnieje w kopii (m2s/groups)")
            elif not entry.detached:
                found.update(n for n, _e in ctx.groups[entry.endpoint].members)
        elif not entry.detached and entry.kind not in VIRTUAL_KINDS:
            found.add(entry.node)
    found.update(n for n, _e in loose)
    found.update(spare)
    found.update(r.node for r in ctx.remotes if r.node)
    found.discard(0)
    return sorted(found)


def _check_channel(channel: int, by_channel: dict[int, Device], what: str, notes: list[str]) -> bool:
    if channel in by_channel:
        return True
    notes.append(f"{what}: kanał {channel} nie istnieje - pominięto (w bramce ESP też nie działało)")
    return False


def _action(code: int, what: str, problems: list[str]) -> str | None:
    action = actions.ESP_ACTIONS.get(code)
    if action is None:
        problems.append(f"{what}: nieznana akcja {code}")
    return action


def _rules(ctx: _Context, by_channel: dict[int, Device]) -> dict[str, list[dict[str, Any]]]:
    problems, notes = ctx.problems, ctx.notes
    rwin = _windows(_records(ctx.backup, "rwin", problems))
    lwin = _windows(_records(ctx.backup, "lwin", problems))
    sensor_rules: list[dict[str, Any]] = []
    level_rules: list[dict[str, Any]] = []

    def common(what: str, dst: int, action_code: int, cond: int, cond_state: int, win: int, windows: list[Any],
               enabled: bool) -> dict[str, Any] | None:
        action = _action(action_code, what, problems)
        if action is None or not _check_channel(dst, by_channel, what, notes):
            return None
        data: dict[str, Any] = {"id": f"r{len(sensor_rules) + len(level_rules) + 1:08x}", "enabled": enabled,
                                "target": dst, "action": action}
        if cond:
            data["condition"] = {"channel": cond - 1, "state": 1 if cond_state else 0}
        if win:
            if win - 1 >= len(windows) or windows[win - 1] is None:
                problems.append(f"{what}: okno godzinowe {win} nie istnieje albo jest błędne")
                return None
            data["window"] = windows[win - 1]
        return data

    for i, r in enumerate(_records(ctx.backup, "rules", problems)):
        src, event, dst, action_code, flags, cond, cond_state, win = struct.unpack("<BBbBBBBB", r)
        what = f"reguła czujnika {i + 1}"
        if event not in (1, 2):
            problems.append(f"{what}: nieznane zdarzenie {event}")
            continue
        if not _check_channel(src, by_channel, what, notes):
            continue
        data = common(what, dst, action_code, cond, cond_state, win, rwin, bool(flags & 1))
        if data is None:
            continue
        data.update(source=src, event="on" if event == 1 else "off")
        try:
            rules.parse_sensor_rule(data)
        except (ValueError, window.WindowError) as err:
            problems.append(f"{what}: {err}")
            continue
        sensor_rules.append(data)
    # Pętla reguł (kanał steruje sam sobą przez inne reguły): panel by jej nie przyjął - reguła trafia jako wyłączona.
    parsed = [rules.parse_sensor_rule(d) for d in sensor_rules]
    for rule_id in rules.loop_rules(parsed):
        data = next(d for d in sensor_rules if d["id"] == rule_id)
        data["enabled"] = False
        notes.append(f"reguła czujnika (kanał {data['source']} -> {data['target']}) {rules.LOOP_DISABLED}")
    for i, r in enumerate(_records(ctx.backup, "lrules", problems)):
        src, what_code, direction, minutes, level, dst, action_code, flags, cond, cond_state, win = struct.unpack_from(
            "<BBBBibBBBBB", r)
        what = f"reguła progowa {i + 1}"
        measure = rules.ESP_MEASURES.get(what_code)
        if measure is None or direction not in (1, 2):
            problems.append(f"{what}: nieznany pomiar {what_code} albo kierunek {direction}")
            continue
        if not _check_channel(src, by_channel, what, notes):
            continue
        data = common(what, dst, action_code, cond, cond_state, win, lwin, bool(flags & 1))
        if data is None:
            continue
        data.update(source=src, measure=measure, direction="above" if direction == 1 else "below",
                    level=round(level / 100, 2), minutes=minutes)
        try:
            rules.parse_level_rule(data)
        except (ValueError, window.WindowError) as err:
            problems.append(f"{what}: {err}")
            continue
        level_rules.append(data)
    return {"rules": sensor_rules, "level_rules": level_rules}


def _remote_layout(r: EspRemote) -> str | None:
    return remotes.DUAL if r.type == REMOTE_DUAL else remotes.WHEEL if r.type == REMOTE_WHEEL else None


def _remotes(ctx: _Context, by_channel: dict[int, Device]) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(ctx.remotes):
        what = f"pilot {i + 1}"
        layout = _remote_layout(r)
        if layout is None or r.node == 0:
            ctx.problems.append(f"{what}: nieznany układ pilota {r.type}")
            continue
        bindings: dict[str, Any] = {}
        for g, (channel, action_code) in enumerate(r.rules):
            if channel < 0 or action_code == 0:
                continue
            key = remotes.esp_gesture_key(layout, g)
            action = _action(action_code, f"{what}, gest {g}", ctx.problems)
            if key is None or action is None:
                continue
            if _check_channel(channel, by_channel, f"{what}, gest {g}", ctx.notes):
                bindings[key] = {"target": channel, "action": action}
        item = {"node_id": r.node, "layout": layout, "name": r.name[:remotes.MAX_NAME],
                "endpoints": list(r.endpoints), "bindings": bindings}
        if not item["endpoints"]:
            del item["endpoints"]
        try:
            remotes.parse_remote(item)
        except (ValueError, KeyError, TypeError) as err:
            ctx.problems.append(f"{what}: {err}")
            continue
        out.append(item)
    return out


def _notify(ctx: _Context, remotes_data: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    problems, notes = ctx.problems, ctx.notes
    push = _records(ctx.backup, "push", problems)
    pushr = _records(ctx.backup, "pushr", problems)
    if not push and not pushr:
        return None, None
    settings = notify.Settings()
    account: dict[str, str] | None = None
    if push:
        p = push[0]
        token, user, device = _cstr(p[0:36]), _cstr(p[36:72]), _cstr(p[72:100])
        enabled, events, offline_min, battery_pct = p[100], p[101], p[102], p[103]
        settings.enabled = bool(enabled)
        settings.events["offline"] = bool(events & NOTIFY_EV_OFFLINE)
        settings.events["battery"] = bool(events & NOTIFY_EV_BATTERY)
        settings.events["update"] = bool(events & NOTIFY_EV_UPDATE)
        if 1 <= offline_min <= 240:
            settings.offline_min = offline_min
        if 1 <= battery_pct <= 90:
            settings.battery_pct = battery_pct
        if token or user:
            if notify.KEY_RE.fullmatch(token) and notify.KEY_RE.fullmatch(user) and (
                    not device or notify.DEVICE_RE.fullmatch(device)):
                account = {"token": token, "user": user, "device": device}
            else:
                notes.append("klucze Pushover w kopii są niepełne albo błędne - pominięto (wpisz je w panelu)")
    layouts = {int(r["node_id"]): r["layout"] for r in remotes_data}
    for i, r in enumerate(pushr):
        rtype, src, event, what_code = r[0], r[1], r[2], r[3]
        level = struct.unpack_from("<i", r, 4)[0]
        node = struct.unpack_from("<Q", r, 8)[0]
        priority = struct.unpack_from("<b", r, 16)[0]
        data: dict[str, Any] = {"id": f"n{i + 1:08x}", "priority": priority, "enabled": bool(r[17] & 1),
                                "text": _cstr(r[20:88])}
        what = f"reguła powiadomienia {i + 1}"
        if rtype == NOTIFY_SENSOR and event in (1, 2):
            data.update(type="sensor", source=src, event="on" if event == 1 else "off")
        elif rtype == NOTIFY_REMOTE:
            layout = layouts.get(node)
            key = remotes.esp_gesture_key(layout, event) if layout else None
            if key is None:
                notes.append(f"{what}: pilot {node} albo jego gest {event} nie istnieje - pominięto")
                continue
            data.update(type="remote", node_id=node, gesture=key)
        elif rtype == NOTIFY_LEVEL and what_code in rules.ESP_MEASURES and event in (1, 2):
            data.update(type="level", source=src, measure=rules.ESP_MEASURES[what_code],
                        direction="above" if event == 1 else "below", level=round(level / 100, 2), minutes=r[18])
        else:
            problems.append(f"{what}: nieznany rodzaj {rtype} albo zdarzenie {event}")
            continue
        try:
            settings.rules.append(notify.parse_rule(data))
        except (ValueError, KeyError, TypeError) as err:
            problems.append(f"{what}: {err}")
    return settings.as_dict(), account


def _virtual_state(ctx: _Context, by_channel: dict[int, Device]) -> dict[str, dict[str, Any]]:
    from .light import MODE_COLOR, MODE_WHITE
    from .virtual import VirtualState

    mask = ctx.backup.number("m2s", "vstate") or 0
    out: dict[str, dict[str, Any]] = {}
    for e in ctx.entries:
        dev = by_channel.get(e.index)
        if dev is None or e.kind not in VIRTUAL_KINDS or e.detached:
            continue
        if e.kind == KIND_VIRTUAL:
            out[dev.name] = VirtualState(on=bool(mask >> e.index & 1)).to_raw(dev.type)
            continue
        raw = ctx.backup.blob("m2s", f"vl{e.index}")
        if raw is None or len(raw) != 12:
            continue
        r, g, b, color, white, temp, last_color, last_white, parts = raw[:9]
        is_color = e.kind == KIND_VRGB and (color > 0 if (color or white) else bool(parts & 2) and not parts & 1)
        level = (color if is_color else white) or (last_color if is_color else last_white) or 100
        state = VirtualState(on=bool(color or white), brightness=max(1, min(100, level)),
                             temperature=max(0, min(100, temp)), mode=MODE_COLOR if is_color else MODE_WHITE, rgb=(r, g, b))
        out[dev.name] = state.to_raw(dev.type)
        if e.kind == KIND_VRGB and color and white:
            ctx.notes.append(f"kanał {e.index}: żarówka wirtualna świeciła bielą i kolorem naraz - w Linuksie zostaje biel")
    return out


def _relay_covers(ctx: _Context, by_channel: dict[int, Device]) -> dict[int, str]:
    out = {}
    for e in ctx.entries:
        if e.kind != KIND_COVER_RELAYS:
            continue
        raw = ctx.backup.blob("m2s", f"rc{e.index}")
        if raw is None:
            continue
        if len(raw) != 16:
            ctx.notes.append(f"kanał {e.index}: kalibracja rolety w nieznanym formacie - pominięto (ustaw czasy w SUPLA)")
            continue
        magic, closing, opening, position = struct.unpack_from("<IIIb", raw)
        if magic != RELAY_COVER_MAGIC or not 0 < closing <= RELAY_COVER_MAX_MS or not 0 < opening <= RELAY_COVER_MAX_MS:
            ctx.notes.append(f"kanał {e.index}: brak poprawnej kalibracji rolety - ustaw czasy przejazdu w SUPLA")
            continue
        if not -1 <= position <= 100:
            position = -1
        out[e.index] = f"1 {closing} {opening} {position}\n"
    return out


def _wifi(ctx: _Context) -> dict[str, str] | None:
    ssid = ctx.backup.text("supla", "wifissid") or ""
    password = ctx.backup.text("supla", "wifipasswd") or ""
    if not ssid:
        return None
    try:
        creds = wifi_mod.validate(ssid, password)
    except wifi_mod.WifiError as err:
        ctx.notes.append(f"sieć Wi-Fi z kopii pominięta: {err}")
        return None
    return {"ssid": creds.ssid, "password": creds.secret}


# ---- zapis -----------------------------------------------------------------------------------------------------------------

# Pliki, które świeża instalacja może już mieć i które import zastępuje bez `replace` (treść kontrolowana w build_plan).
REPLACEABLE = frozenset({"config/devices.yaml", "config/supla/account.json", "data/otbr/dataset-active.txt"})
_DIR_MODES = {"config/supla": 0o700, "data/supla": 0o700, "data/esp-import": 0o700}
_ROOT_OWNED_DIRS = ("data/otbr",)


def existing_targets(plan: ImportPlan, root: Path) -> list[str]:
    return [f.path for f in plan.files if (root / f.path).exists() and f.path not in REPLACEABLE]


def write_plan(plan: ImportPlan, root: Path, *, replace: bool = False) -> list[Path]:
    """Zapisuje pliki planu: najpierw wszystkie pliki tymczasowe (prawa i właściciel nadane przed wpisaniem treści),
    potem podmiana. Błąd przed podmianą zostawia katalog bez zmian."""
    if not plan.ok:
        raise EspImportError("plan ma problemy - nic nie zapisano")
    taken = existing_targets(plan, root)
    if taken and not replace:
        raise EspImportError("pliki już istnieją (świeża instalacja ich nie ma): " + ", ".join(taken))
    chown = hasattr(os, "geteuid") and os.geteuid() == 0
    temps: list[tuple[Path, Path]] = []
    try:
        for f in plan.files:
            target = root / f.path
            _make_dirs(root, target.parent, chown)
            tmp = target.with_name(f".{target.name}.m2s-import")
            tmp.unlink(missing_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, f.mode)
            temps.append((tmp, target))
            os.fchmod(fd, f.mode)
            if chown and f.owner is not None:
                os.fchown(fd, f.owner, f.owner)
            with os.fdopen(fd, "wb") as handle:
                handle.write(f.content)
                handle.flush()
                os.fsync(handle.fileno())
    except OSError:
        for tmp, _target in temps:
            tmp.unlink(missing_ok=True)
        raise
    written = []
    for tmp, target in temps:
        tmp.replace(target)
        written.append(target)
    return written


def _make_dirs(root: Path, directory: Path, chown: bool) -> None:
    missing = []
    current = directory
    while not current.exists() and current != root and root in current.parents:
        missing.append(current)
        current = current.parent
    for d in reversed(missing):
        rel = d.relative_to(root).as_posix()
        d.mkdir(mode=_DIR_MODES.get(rel, 0o755))
        os.chmod(d, _DIR_MODES.get(rel, 0o755))
        if chown and not any(rel == r or rel.startswith(r + "/") for r in _ROOT_OWNED_DIRS) and rel not in ("config", "data"):
            os.chown(d, LINUX_UID, LINUX_UID)

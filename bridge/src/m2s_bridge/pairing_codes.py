# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zapisane kody parowania urządzeń Matter (`config/pairing-codes.json`).

Kod z naklejki (QR `MT:…` i kod numeryczny) przydaje się po latach: naklejka ginie, a urządzenie po resecie
fabrycznym trzeba sparować ponownie, np. z nową bramką. Po udanym parowaniu z panelu łącznik zapisuje
użyty kod przy urządzeniu (przełącznik w zakładce Parowanie, domyślnie włączony); kod można też dopisać
ręcznie dla urządzenia sparowanego wcześniej.

Wpis jest związany z egzemplarzem: odciskiem certyfikatu DAC (identity.py), gdy jest znany, a do tego czasu
numerem węzła. Usunięcie urządzenia z kontrolera NIE usuwa kodu - służy właśnie przyszłemu parowaniu;
usuwa się go wyłącznie wprost („Usuń zapisany kod”). Ponowne parowanie tego samego urządzenia (ten sam kod
albo ten sam odcisk) aktualizuje wpis zamiast dopisywać nowy.

Kody nie trafiają do dziennika ani do `/api/state` - panel dostaje tylko opis wpisów (`view`), a sam kod
wyłącznie na wyraźne żądanie zalogowanego użytkownika (web.py). Plik ma uprawnienia 0600 i jest w kopii
zapasowej razem z `config/`.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import secrets
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .ble_phone import _VD, _VP, PairingCodeError, _base38_decode, parse_pairing_code

log = logging.getLogger(__name__)

FILE_NAME = "pairing-codes.json"
MAX_ENTRIES = 1000
MAX_FILE_BYTES = 1024 * 1024
MAX_PAYLOAD_LEN = 512          # kod QR wielu urządzeń (`MT:…*…`) bywa dłuższy niż jeden
MAX_TEXT_LEN = 120
_ID = re.compile(r"^[0-9a-f]{12}$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{16}$")
_PAYLOAD = re.compile(r"^MT:[0-9A-Z.\-*]{4,508}$")
_MANUAL = re.compile(r"^(?:\d{11}|\d{21})$")
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


class PairingCodesError(ValueError):
    """Błąd dla użytkownika (zły kod, brak wpisu, uszkodzony plik)."""


def _verhoeff_digit(digits: str) -> str:
    check = 0
    for i, ch in enumerate(reversed(digits)):
        check = _VD[check][_VP[(i + 1) % 8][int(ch)]]
    return str(_VERHOEFF_INV[check])


def manual_from_qr(payload: str) -> str:
    """Ręczny kod parowania (11 albo 21 cyfr) wyliczony z kodu QR `MT:…` (specyfikacja Matter, 5.1.4).

    Kod QR wielu urządzeń (`*`) - z pierwszego. 21 cyfr, gdy kod QR zapowiada inny niż standardowy tryb
    parowania (wtedy kod ręczny niesie też producenta i model), jak w generatorze connectedhomeip.
    """
    parse_pairing_code(payload)   # pełna kontrola poprawności, ten sam odczyt co przy parowaniu
    raw = _base38_decode(payload.strip()[3:].split("*")[0].upper())
    bits = int.from_bytes(raw[:11], "little")
    vendor = (bits >> 3) & 0xFFFF
    product = (bits >> 19) & 0xFFFF
    flow = (bits >> 35) & 0x3
    discriminator = (bits >> 45) & 0xFFF
    passcode = (bits >> 57) & 0x7FFFFFF
    short = discriminator >> 8
    long_code = flow != 0
    digits = f"{(int(long_code) << 2) | (short >> 2)}"
    digits += f"{((short & 0x3) << 14) | (passcode & 0x3FFF):05d}"
    digits += f"{passcode >> 14:04d}"
    if long_code:
        digits += f"{vendor:05d}{product:05d}"
    return digits + _verhoeff_digit(digits)


def normalize(code: str) -> tuple[str | None, str]:
    """(kod QR albo None, ręczny kod - same cyfry) z tego, co wpisał lub zeskanował użytkownik.

    Kod QR jest zapisywany tak, jak go podano (wielkie litery), a kod ręczny wyliczany z niego. Kod ręczny -
    same cyfry, bez myślników i spacji. Błąd: PairingCodesError z opisem (bez treści kodu).
    """
    if not isinstance(code, str):
        raise PairingCodesError("kod parowania musi być tekstem")
    code = code.strip()
    if len(code) > MAX_PAYLOAD_LEN:
        raise PairingCodesError("za długi kod parowania")
    try:
        if code.upper().startswith("MT:"):
            payload = "MT:" + code[3:].upper()
            if not _PAYLOAD.fullmatch(payload):
                raise PairingCodesError("niedozwolone znaki w kodzie QR")
            return payload, manual_from_qr(payload)
        parse_pairing_code(code)
    except PairingCodeError as err:
        raise PairingCodesError(str(err)) from None
    return None, "".join(ch for ch in code if ch.isdigit())


def format_manual(digits: str) -> str:
    """Kod ręczny do wyświetlenia: 1234-567-8901 (11 cyfr) albo 1234-567-8901-23456-78901 (21 cyfr)."""
    parts = [digits[:4], digits[4:7], digits[7:11]]
    if len(digits) == 21:
        parts += [digits[11:16], digits[16:21]]
    return "-".join(parts)


def code_ids(payload: str | None) -> tuple[int | None, int | None]:
    """Producent i model z kodu QR (None, gdy kod ich nie podaje)."""
    if payload is None:
        return None, None
    info = parse_pairing_code(payload)
    return info.vendor_id, info.product_id


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return "".join(ch for ch in value.strip() if ch.isprintable())[:MAX_TEXT_LEN] or None


def _small_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 0xFFFF else None


@dataclass(frozen=True)
class Entry:
    id: str
    manual: str
    payload: str | None
    node_id: int | None
    fingerprint: str | None
    vendor_id: int | None
    product_id: int | None
    vendor: str | None
    product: str | None
    name: str | None
    saved: str
    source: str            # "pairing" - zapisany przy parowaniu, "manual" - dopisany w panelu

    @classmethod
    def from_dict(cls, raw: Any) -> Entry | None:
        """Wpis z pliku albo None, gdy jest niepoprawny (taki wpis jest pomijany, nie psuje reszty)."""
        if not isinstance(raw, dict):
            return None
        entry_id, manual, payload = raw.get("id"), raw.get("manual"), raw.get("payload")
        node_id, fingerprint, saved = raw.get("node_id"), raw.get("fingerprint"), raw.get("saved")
        if not isinstance(entry_id, str) or not _ID.fullmatch(entry_id):
            return None
        if not isinstance(manual, str) or not _MANUAL.fullmatch(manual):
            return None
        if payload is not None and (not isinstance(payload, str) or not _PAYLOAD.fullmatch(payload)):
            return None
        if node_id is not None and (not isinstance(node_id, int) or isinstance(node_id, bool) or node_id < 0):
            return None
        if fingerprint is not None and (not isinstance(fingerprint, str) or not _FINGERPRINT.fullmatch(fingerprint)):
            return None
        return cls(
            id=entry_id, manual=manual, payload=payload, node_id=node_id, fingerprint=fingerprint,
            vendor_id=_small_int(raw.get("vendor_id")), product_id=_small_int(raw.get("product_id")),
            vendor=_text(raw.get("vendor")), product=_text(raw.get("product")), name=_text(raw.get("name")),
            saved=saved if isinstance(saved, str) and len(saved) <= 40 else "",
            source="manual" if raw.get("source") == "manual" else "pairing",
        )

    def same_code(self, payload: str | None, manual: str) -> bool:
        return self.manual == manual or (payload is not None and self.payload == payload)


@dataclass(frozen=True)
class DeviceInfo:
    """Opis urządzenia przy zapisie kodu (bez numeru seryjnego)."""
    node_id: int
    fingerprint: str | None = None
    vendor_id: int | None = None
    product_id: int | None = None
    vendor: str | None = None
    product: str | None = None
    name: str | None = None


class PairingCodeStore:
    """Wpisy w pliku obok devices.yaml; bez pliku (testy) - tylko w pamięci.

    Uszkodzony plik nie jest nadpisywany: zapis kodu kończy się błędem z opisem, a plik zostaje do naprawy.
    """

    def __init__(self, path: Path | None = None):
        self._path = path
        self.enabled = True
        self._entries: list[Entry] = []
        self.error: str | None = None
        self._broken = False
        self._load()

    # --- plik -------------------------------------------------------------

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            if self._path.is_symlink() or not self._path.is_file():
                raise ValueError("to nie jest zwykły plik")
            if self._path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("za duży plik")
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("codes", []), list):
                raise ValueError("nieznany format")
        except (OSError, ValueError, UnicodeDecodeError) as err:
            self.error = f"nie można odczytać {self._path.name}: {err}"
            self._broken = True
            log.error("kody parowania: %s", self.error)
            return
        self.enabled = data.get("enabled", True) is not False
        seen: set[str] = set()
        for raw in data.get("codes", [])[:MAX_ENTRIES]:
            entry = Entry.from_dict(raw)
            if entry is None or entry.id in seen:
                log.warning("kody parowania: pominięto niepoprawny wpis w %s", self._path.name)
                continue
            seen.add(entry.id)
            self._entries.append(entry)

    def _save(self) -> None:
        if self._broken:
            raise PairingCodesError(f"{self.error} - popraw albo usuń ten plik (kody w kopii zapasowej)")
        if self._path is None:
            return
        data = {"version": 1, "enabled": self.enabled, "codes": [asdict(e) for e in self._entries]}
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        tmp = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
            # Od razu 0600 i bez podążania za dowiązaniem; zamiana atomowa (rename) po zapisie na dysk.
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(text)
                out.flush()
                os.fsync(out.fileno())
            tmp.replace(self._path)
            self.error = None
        except OSError as err:
            self.error = f"nie można zapisać {self._path.name}: {err.strerror or err}"
            log.error("kody parowania: %s", self.error)
            raise PairingCodesError(self.error) from None

    def _commit(self, entries: list[Entry]) -> None:
        old = self._entries
        self._entries = entries
        try:
            self._save()
        except PairingCodesError:
            self._entries = old
            raise

    # --- odczyt -----------------------------------------------------------

    @property
    def entries(self) -> list[Entry]:
        return list(self._entries)

    def get(self, entry_id: str) -> Entry:
        for entry in self._entries:
            if entry.id == entry_id:
                return entry
        raise PairingCodesError("nie ma takiego zapisanego kodu")

    def for_node(self, node_id: int) -> Entry | None:
        for entry in self._entries:
            if entry.node_id == node_id:
                return entry
        return None

    # --- zmiany -----------------------------------------------------------

    def set_enabled(self, enabled: bool) -> None:
        old = self.enabled
        self.enabled = bool(enabled)
        try:
            self._save()
        except PairingCodesError:
            self.enabled = old
            raise

    def save(self, code: str, device: DeviceInfo, source: str = "pairing") -> Entry:
        """Zapisuje kod urządzenia; ten sam egzemplarz (odcisk, ten sam kod, ten sam węzeł) - aktualizacja wpisu."""
        payload, manual = normalize(code)
        vendor_id, product_id = code_ids(payload)
        fingerprint = device.fingerprint if device.fingerprint and _FINGERPRINT.fullmatch(device.fingerprint) else None

        def matches(entry: Entry) -> bool:
            if fingerprint and entry.fingerprint:
                return entry.fingerprint == fingerprint
            if entry.same_code(payload, manual):
                return True
            # ten sam węzeł bez odcisku (albo wpis bez odcisku) - urządzenie sparowane przed odczytem certyfikatu
            return entry.node_id == device.node_id

        old = next((e for e in self._entries if matches(e)), None)
        entry = Entry(
            id=old.id if old else secrets.token_hex(6),
            manual=manual,
            payload=payload,
            node_id=device.node_id,
            fingerprint=fingerprint or (old.fingerprint if old else None),
            vendor_id=_small_int(device.vendor_id) or vendor_id,
            product_id=_small_int(device.product_id) or product_id,
            vendor=_text(device.vendor) or (old.vendor if old else None),
            product=_text(device.product) or (old.product if old else None),
            name=_text(device.name) or (old.name if old else None),
            saved=_now(),
            source="manual" if source == "manual" else "pairing",
        )
        # inne wpisy tego węzła (np. kod sprzed ponownego przypisania) przestają na niego wskazywać
        rest = [
            e if e.node_id != device.node_id else replace(e, node_id=None)
            for e in self._entries if old is None or e.id != old.id
        ]
        if old is None and len(rest) >= MAX_ENTRIES:
            raise PairingCodesError(f"za dużo zapisanych kodów (najwyżej {MAX_ENTRIES}) - usuń niepotrzebne")
        self._commit([*rest, entry])
        return entry

    def attach_fingerprint(self, node_id: int, fingerprint: str) -> None:
        """Odcisk certyfikatu odczytany po zapisie kodu: wpis węzła dostaje go, starszy wpis tego egzemplarza znika."""
        if not _FINGERPRINT.fullmatch(fingerprint or ""):
            return
        entry = self.for_node(node_id)
        if entry is None or entry.fingerprint == fingerprint:
            return
        entries = [
            e for e in self._entries
            if e.id == entry.id or not (e.fingerprint == fingerprint and e.node_id != node_id)
        ]
        entries = [replace(e, fingerprint=fingerprint) if e.id == entry.id else e for e in entries]
        try:
            self._commit(entries)
        except PairingCodesError:
            pass   # opis błędu w `error`; odcisk dopisze się przy następnym odczycie

    def node_gone(self, node_id: int, name: str | None) -> None:
        """Urządzenie usunięte z kontrolera: kod zostaje, z ostatnią nazwą z panelu."""
        entry = self.for_node(node_id)
        if entry is None:
            return
        updated = replace(entry, name=_text(name) or entry.name)
        if updated == entry:
            return
        try:
            self._commit([updated if e.id == entry.id else e for e in self._entries])
        except PairingCodesError:
            pass

    def remove(self, entry_id: str) -> Entry:
        entry = self.get(entry_id)
        self._commit([e for e in self._entries if e.id != entry_id])
        return entry

    # --- dla panelu -------------------------------------------------------

    def view(self, paired: set[int], titles: dict[int, str]) -> dict[str, Any]:
        """Opis wpisów dla `/api/state` - BEZ kodów (te tylko przez `reveal`)."""
        items = []
        for e in sorted(self._entries, key=lambda e: e.saved, reverse=True):
            on_gateway = e.node_id is not None and e.node_id in paired
            items.append({
                "id": e.id,
                "node_id": None if e.node_id is None else str(e.node_id),
                "paired": on_gateway,
                "title": (titles.get(e.node_id) if on_gateway and e.node_id is not None else None)
                or e.name or e.product or "Urządzenie Matter",
                "vendor": e.vendor,
                "product": e.product,
                "saved": e.saved,
                "has_qr": e.payload is not None,
                "source": e.source,
            })
        return {"enabled": self.enabled, "error": self.error, "entries": items, "limit": MAX_ENTRIES}

    @staticmethod
    def reveal(entry: Entry) -> dict[str, Any]:
        return {"id": entry.id, "manual": entry.manual, "manual_formatted": format_manual(entry.manual),
                "payload": entry.payload}

    def export(self, paired: set[int], titles: dict[int, str]) -> dict[str, Any]:
        """Lista do pliku (pobranie z panelu): kody z opisem urządzeń."""
        described = {item["id"]: item for item in self.view(paired, titles)["entries"]}
        return {
            "format": "matter2supla-pairing-codes",
            "version": 1,
            "exported": _now(),
            "note": "Kody parowania urządzeń Matter. Kod działa tylko, gdy urządzenie jest w trybie parowania "
                    "(po resecie fabrycznym). Przechowuj ten plik jak naklejki z kodami.",
            "codes": [
                {
                    "name": described[e.id]["title"],
                    "vendor": e.vendor,
                    "product": e.product,
                    "vendor_id": e.vendor_id,
                    "product_id": e.product_id,
                    "manual_code": format_manual(e.manual),
                    "qr_code": e.payload,
                    "saved": e.saved,
                    "paired_now": described[e.id]["paired"],
                }
                for e in sorted(self._entries, key=lambda e: e.saved, reverse=True)
            ],
        }

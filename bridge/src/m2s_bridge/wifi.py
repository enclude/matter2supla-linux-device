# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sieć Wi-Fi dla urządzeń Matter over Wi-Fi: nazwa i hasło przekazywane kontrolerowi przed parowaniem.

Kontroler (`matterjs-server`) wysyła je urządzeniu przez Bluetooth w trakcie parowania. Łącznik
trzyma je w pliku `wifi.json` obok `devices.yaml` (katalog `config/`, poza repozytorium, w kopii
zapasowej, uprawnienia 0600) i przekazuje kontrolerowi po każdym połączeniu oraz po zmianie.
Hasło nie trafia do dziennika ani do odpowiedzi API - panel dostaje tylko nazwę sieci i informację,
czy hasło jest zapisane.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

WIFI_FILE_NAME = "wifi.json"
MAX_SSID_BYTES = 32       # limit nazwy sieci w Wi-Fi i w klastrze NetworkCommissioning
MIN_PASSWORD_LEN = 8      # WPA2/WPA3 Personal
MAX_PASSWORD_BYTES = 64   # klaster NetworkCommissioning: Credentials do 64 bajtów


class WifiError(Exception):
    """Błędne dane sieci Wi-Fi - treść trafia do użytkownika (bez hasła)."""


@dataclasses.dataclass(frozen=True)
class WifiCredentials:
    ssid: str
    # bez hasła w `repr`, żeby nie wyciekło przez przypadkowe wypisanie obiektu do dziennika
    secret: str = dataclasses.field(repr=False)


def validate(ssid: str, password: str) -> WifiCredentials:
    """Sprawdza nazwę i hasło; zwraca dane gotowe do zapisu."""
    ssid = ssid.strip()
    if not ssid:
        raise WifiError("podaj nazwę sieci Wi-Fi")
    if len(ssid.encode("utf-8")) > MAX_SSID_BYTES:
        raise WifiError(f"nazwa sieci Wi-Fi może mieć najwyżej {MAX_SSID_BYTES} bajty")
    if any(ord(ch) < 32 for ch in ssid):
        raise WifiError("nazwa sieci Wi-Fi zawiera niedozwolone znaki")
    if len(password) < MIN_PASSWORD_LEN or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise WifiError(
            f"hasło sieci Wi-Fi ma od {MIN_PASSWORD_LEN} do {MAX_PASSWORD_BYTES} znaków (WPA2/WPA3); "
            "sieci otwarte nie są obsługiwane"
        )
    if any(ord(ch) < 32 for ch in password):
        raise WifiError("hasło sieci Wi-Fi zawiera niedozwolone znaki")
    return WifiCredentials(ssid, password)


def load(path: Path | None) -> WifiCredentials | None:
    """Zapisane dane sieci albo None (brak pliku). Uszkodzony plik zgłasza WifiError bez treści pliku."""
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return WifiCredentials(str(data["ssid"]), str(data["password"]))
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise WifiError(f"nie można odczytać {path.name}: {type(err).__name__}") from None


def save(path: Path, credentials: WifiCredentials) -> None:
    """Zapis atomowy z uprawnieniami 0600 nadanymi przed wpisaniem hasła."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"ssid": credentials.ssid, "password": credentials.secret}, handle, ensure_ascii=False)
        handle.write("\n")
    os.chmod(tmp, 0o600)  # na wypadek nietypowej maski uprawnień
    tmp.replace(path)


def remove(path: Path | None) -> None:
    if path is not None:
        path.unlink(missing_ok=True)

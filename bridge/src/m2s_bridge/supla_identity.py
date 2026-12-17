# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ochrona tożsamości SUPLA - strona łącznika (panel). Samą ochronę wykonuje `supla-device/entrypoint.sh`.

Kontener `supla` zapisuje w katalogu konfiguracji SUPLA (`config/supla/`, obok `supla-device.yaml`):
- `identity.json` - odcisk zapamiętanej tożsamości (16 znaków SHA-256 z GUID, bez AuthKey),
- `identity-status.json` - stan dla panelu: `ok`, `adopted` (przyjęty istniejący plik), `changed` (plik
  z inną tożsamością - z odtworzonej albo zaimportowanej kopii), `new` (pierwsze uruchomienie albo nowa
  tożsamość na prośbę), `missing` / `damaged` (tożsamość zapamiętana, a `guid_auth.yaml` brak albo jest
  uszkodzony - supla-device wstrzymany).

Łącznik nie widzi katalogu danych SUPLA (`data/supla`). Świadomą zgodę na nową tożsamość przekazuje
plikiem `new-identity` z odciskiem zapamiętanej tożsamości: entrypoint przyjmuje go tylko w stanie
wstrzymania i tylko z tym odciskiem, więc stare albo przypadkowe zlecenie niczego nie zmieni.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

MARKER_NAME = "identity.json"
STATUS_NAME = "identity-status.json"
REQUEST_NAME = "new-identity"
STATES = ("ok", "adopted", "changed", "new", "missing", "damaged")
BLOCKED = ("missing", "damaged")
CHANGED_SHOW_SEC = 7 * 86400   # tak długo panel przypomina o zmianie tożsamości
_FINGERPRINT = re.compile(r"[0-9a-f]{16}")


class IdentityError(ValueError):
    pass


def _fingerprint(value: Any) -> str | None:
    return value if isinstance(value, str) and _FINGERPRINT.fullmatch(value) else None


def read_status(directory: Path | None) -> dict[str, Any] | None:
    """Stan z pliku zapisanego przez kontener `supla`; None, gdy go nie ma albo jest nieczytelny."""
    if directory is None:
        return None
    try:
        raw = json.loads((directory / STATUS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("state") not in STATES:
        return None
    moment = raw.get("time")
    return {
        "state": raw["state"],
        "fingerprint": _fingerprint(raw.get("fingerprint")),
        "expected": _fingerprint(raw.get("expected")),
        "time": moment if isinstance(moment, (int, float)) and not isinstance(moment, bool) else None,
    }


def remembered(directory: Path | None) -> str | None:
    """Odcisk zapamiętanej tożsamości (identity.json)."""
    if directory is None:
        return None
    try:
        return _fingerprint(json.loads((directory / MARKER_NAME).read_text(encoding="utf-8")).get("fingerprint"))
    except (OSError, ValueError, AttributeError):
        return None


def view(directory: Path | None, now: float | None = None) -> dict[str, Any]:
    """Dane dla panelu: czy supla-device jest wstrzymany, czy tożsamość niedawno się zmieniła."""
    status = read_status(directory)
    now = time.time() if now is None else now
    state = status["state"] if status else None
    changed_recently = bool(
        status and state == "changed" and status["time"] is not None and now - status["time"] < CHANGED_SHOW_SEC
    )
    return {
        "state": state,
        "blocked": state in BLOCKED,
        "changed": changed_recently,
        "fingerprint": status["fingerprint"] if status else None,
        "expected": (status["expected"] if status else None) or remembered(directory),
        "time": status["time"] if status else None,
        "request_pending": bool(directory and (directory / REQUEST_NAME).exists()),
    }


def blocked_message(info: dict[str, Any]) -> str | None:
    """Ostrzeżenie dla panelu i powiadomień, gdy supla-device czeka na decyzję o tożsamości."""
    if not info.get("blocked"):
        return None
    what = "plik guid_auth.yaml jest uszkodzony" if info.get("state") == "damaged" else "brak pliku guid_auth.yaml"
    return (
        f"Połączenie z SUPLA wstrzymane: tożsamość tej bramki w SUPLA jest zapamiętana, a {what}. "
        "Odtwórz tożsamość z kopii zapasowej albo świadomie utwórz nową (System, Tożsamość SUPLA)."
    )


def request_new_identity(directory: Path | None) -> str:
    """Zgoda na nową tożsamość - tylko gdy supla-device jest wstrzymany; zwraca odcisk porzucanej tożsamości."""
    info = view(directory)
    if directory is None or not info["blocked"]:
        raise IdentityError("nowej tożsamości nie trzeba tworzyć - supla-device nie czeka na decyzję")
    expected = info["expected"]
    if expected is None:
        raise IdentityError("brak zapamiętanego odcisku tożsamości - nie ma czego zastępować")
    tmp = directory / (REQUEST_NAME + ".tmp")
    tmp.write_text(expected + "\n", encoding="utf-8")
    tmp.replace(directory / REQUEST_NAME)
    return expected

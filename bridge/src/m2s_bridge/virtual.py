# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Kanały wirtualne: kanały SUPLA bez urządzenia, których stan trzyma łącznik.

Cztery rodzaje, jak w wersji ESP (te same typy kanałów SUPLA, żeby import kopii zachował kanały):
  `virtual_switch` - przełącznik (kanał przekaźnika, w supla-device `CustomRelay`),
  `virtual_dimmer` - ściemniacz (sama jasność, `MatterDimmer`),
  `virtual_cct`    - żarówka z regulacją bieli (`MatterLight`),
  `virtual_rgb`    - żarówka kolorowa (`MatterRgbLight`).
Stan ustawia SUPLA (aplikacja, harmonogram, scena) albo panel; łącznik zapisuje go w pliku
`config/virtual-state.json` (zapis atomowy) i publikuje jak stan zwykłego urządzenia. Kanał wirtualny
nie zależy od kontrolera Matter: jest dostępny zawsze, gdy działa łącznik.

Usunięcie kanału wirtualnego nie usuwa kanału SUPLA (do tego służy „Usuń z SUPLA”, `Manager.remove_channel`): wpis zostaje w `devices.yaml`
z `detached: true` (kanał bez źródła, offline), a następny kanał wirtualny tego samego rodzaju
przejmuje jego numer.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .light import DEFAULT_RGB, MODE_COLOR, MODE_WHITE

log = logging.getLogger(__name__)

VIRTUAL_SWITCH = "virtual_switch"
VIRTUAL_DIMMER = "virtual_dimmer"
VIRTUAL_CCT = "virtual_cct"
VIRTUAL_RGB = "virtual_rgb"
VIRTUAL_TYPES = (VIRTUAL_SWITCH, VIRTUAL_DIMMER, VIRTUAL_CCT, VIRTUAL_RGB)
VIRTUAL_LIGHT_TYPES = (VIRTUAL_DIMMER, VIRTUAL_CCT, VIRTUAL_RGB)
MAX_VIRTUAL = 16  # łącznie, wszystkie rodzaje (jak w wersji ESP); wolne kanały się nie liczą
STATE_FILE_NAME = "virtual-state.json"
# Nazwa początkowa kanału, gdy użytkownik nie poda własnej (z numerem kolejnym w rodzaju).
DEFAULT_CAPTION = {
    VIRTUAL_SWITCH: "Przełącznik wirtualny",
    VIRTUAL_DIMMER: "Ściemniacz wirtualny",
    VIRTUAL_CCT: "Żarówka wirtualna",
    VIRTUAL_RGB: "Żarówka wirtualna RGB",
}


@dataclass(frozen=True)
class VirtualState:
    """Stan kanału wirtualnego w skali SUPLA.

    `brightness` to ostatnia jasność (1-100) także przy wyłączonym świetle - do niej wraca „włącz”.
    `temperature`: biel 0 (ciepła) - 100 (zimna). `mode` i `rgb` dotyczą tylko żarówki RGB: jak prawdziwa
    żarówka Matter świeci w danej chwili albo bielą (`MODE_WHITE`), albo kolorem (`MODE_COLOR`).
    """

    on: bool = False
    brightness: int = 100
    temperature: int = 50
    mode: int = MODE_WHITE
    rgb: tuple[int, int, int] = DEFAULT_RGB

    def to_raw(self, kind: str) -> dict[str, Any]:
        raw: dict[str, Any] = {"on": self.on}
        if kind in VIRTUAL_LIGHT_TYPES:
            raw["brightness"] = self.brightness
        if kind in (VIRTUAL_CCT, VIRTUAL_RGB):
            raw["temperature"] = self.temperature
        if kind == VIRTUAL_RGB:
            raw["mode"] = "color" if self.mode == MODE_COLOR else "white"
            raw["rgb"] = list(self.rgb)
        return raw

    @classmethod
    def from_raw(cls, raw: Any) -> VirtualState:
        """Stan z pliku; brakujące lub błędne pola dostają wartości domyślne (plik mógł być edytowany ręcznie)."""
        if not isinstance(raw, dict):
            return cls()

        def number(key: str, low: int, high: int, default: int) -> int:
            value = raw.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                return default
            return max(low, min(high, value))

        rgb = raw.get("rgb")
        color = (
            tuple(max(0, min(255, c)) for c in rgb)
            if isinstance(rgb, list) and len(rgb) == 3 and all(isinstance(c, int) and not isinstance(c, bool) for c in rgb)
            else DEFAULT_RGB
        )
        return cls(
            on=raw.get("on") is True,
            brightness=number("brightness", 1, 100, 100),
            temperature=number("temperature", 0, 100, 50),
            mode=MODE_COLOR if raw.get("mode") == "color" else MODE_WHITE,
            rgb=color,  # type: ignore[arg-type]
        )


def apply(
    kind: str,
    state: VirtualState,
    *,
    on: bool | None = None,
    brightness: int | None = None,
    temperature: int | None = None,
    rgb: tuple[int, int, int] | None = None,
) -> VirtualState:
    """Nowy stan po poleceniu; pola, których rodzaj nie ma, są pomijane.

    `on` - włącz (z ostatnią jasnością) albo wyłącz. `brightness` 0 = wyłącz, 1-100 = włącz z tą jasnością.
    `temperature` (0-100) przy żarówce RGB przełącza na biel, `rgb` - na kolor; samo przełączenie trybu
    nie zapala zgaszonej żarówki (jak polecenie barwy dla prawdziwej żarówki).
    """
    if on is not None:
        state = replace(state, on=on)
    if kind not in VIRTUAL_LIGHT_TYPES:
        return state
    if brightness is not None:
        brightness = max(0, min(100, brightness))
        state = replace(state, on=False) if brightness == 0 else replace(state, on=True, brightness=brightness)
    if kind == VIRTUAL_RGB and rgb is not None:
        state = replace(state, mode=MODE_COLOR, rgb=tuple(max(0, min(255, c)) for c in rgb))  # type: ignore[arg-type]
    elif temperature is not None and kind in (VIRTUAL_CCT, VIRTUAL_RGB):
        state = replace(state, temperature=max(0, min(100, temperature)))
        if kind == VIRTUAL_RGB:
            state = replace(state, mode=MODE_WHITE)
    return state


def payload(kind: str, state: VirtualState | None) -> str:
    """Komunikat stanu dla supla-device; None = kanał wolny albo łącznik się zatrzymuje (offline)."""
    if kind == VIRTUAL_SWITCH:
        return json.dumps({"state": -1 if state is None else int(state.on)})
    if kind == VIRTUAL_DIMMER:
        # MatterDimmer: "S B"
        return "-1 0" if state is None else f"{int(state.on)} {state.brightness}"
    if kind == VIRTUAL_CCT:
        # MatterLight: "S B T"
        return "-1 0 0" if state is None else f"{int(state.on)} {state.brightness} {state.temperature}"
    # MatterRgbLight: "S M B T R G B"
    if state is None:
        return "-1 1 0 0 255 255 255"
    red, green, blue = state.rgb
    return f"{int(state.on)} {state.mode} {state.brightness} {state.temperature} {red} {green} {blue}"


class VirtualStore:
    """Stany kanałów wirtualnych (klucz: nazwa techniczna kanału) w pamięci i w pliku JSON.

    Bez ścieżki stan jest tylko w pamięci (testy, uruchomienie bez katalogu konfiguracji). Błąd zapisu
    nie zatrzymuje łącznika: stan działa dalej w pamięci, a błąd trafia do dziennika i do `error`.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._raw: dict[str, Any] = {}
        self.error: str | None = None
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            channels = data.get("channels") if isinstance(data, dict) else None
            if isinstance(channels, dict):
                self._raw = {str(k): v for k, v in channels.items() if isinstance(v, dict)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as err:
            self.error = f"nie można odczytać stanu kanałów wirtualnych ({err}) - kanały zaczynają jako wyłączone"
            log.error("kanały wirtualne: %s", self.error)

    def get(self, name: str) -> VirtualState:
        return VirtualState.from_raw(self._raw.get(name))

    def set(self, name: str, kind: str, state: VirtualState) -> None:
        raw = state.to_raw(kind)
        if self._raw.get(name) == raw:
            return
        self._raw[name] = raw
        self._save()

    def forget(self, name: str) -> None:
        """Kanał usunięty albo przejęty przez nowy kanał wirtualny: zaczyna od stanu początkowego."""
        if self._raw.pop(name, None) is not None:
            self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            text = json.dumps({"channels": self._raw}, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self._path)
            self.error = None
        except OSError as err:
            self.error = f"nie można zapisać stanu kanałów wirtualnych: {err.strerror or err}"
            log.error("kanały wirtualne: %s", self.error)

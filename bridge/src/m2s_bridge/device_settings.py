# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ustawienia zapisywane w samym urządzeniu (jak „power-on behavior” w Zigbee2MQTT), wspólne dla Matter i Zigbee.

Te same atrybuty standardowe są w klastrach ZCL i Matter (Matter przejął je z ZCL z tymi samymi numerami);
łącznik trzyma je w postaci Matter (`endpoint/klaster/atrybut`, wartość null = „poprzedni stan”), a
zigbee_model.py przelicza wartości specjalne ZCL (0xFF, 0xFFFF) na null i z powrotem.

| klucz                 | klaster / atrybut                    | wartości (postać Matter)                       |
| --------------------- | ------------------------------------ | ---------------------------------------------- |
| `startup_onoff`       | OnOff 0x0006 / StartUpOnOff 0x4003   | 0 wyłączone, 1 włączone, 2 przełącz, null poprzedni |
| `startup_level`       | LevelControl 0x0008 / StartUpCurrentLevel 0x4000 | 0 minimalna, 1-254 poziom, null poprzednia |
| `startup_temperature` | ColorControl 0x0300 / StartUpColorTemperatureMireds 0x4010 | miredy, null poprzednia     |
| `on_level`            | LevelControl 0x0008 / OnLevel 0x0011 | 1-254 poziom po włączeniu, null poprzedni       |
| `onoff_transition`    | LevelControl 0x0008 / OnOffTransitionTime 0x0010 | dziesiąte części sekundy (bez null) |

Sprawdzone w definicjach: zigpy (`OnOff.StartUpOnOff` z `PreviousValue = 0xFF`, `start_up_current_level`
uint8, `start_up_color_temperature` uint16, `on_level` uint8, `on_off_transition_time` uint16) i
connectedhomeip (`onoff-cluster.xml`: StartUpOnOffEnum 0-2, nullable; `level-control-cluster.xml`:
StartUpCurrentLevel i OnLevel nullable, OnOffTransitionTime bez null; `color-control-cluster.xml`:
StartUpColorTemperatureMireds nullable, 1-0xFEFF).

Wartość w panelu (`ui`) jest w skali panelu: jasność w %, biel 0 (ciepła) - 100 (zimna) w zakresie
urządzenia, czas w sekundach. Rodzaj kanału decyduje, które ustawienia mają sens (np. roleta nie dostaje
„po powrocie zasilania”, bo przekaźnik silnika nie powinien się sam włączać).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import light

ONOFF_CLUSTER = 0x0006
ATTRIBUTE_LIST = 0xFFFB  # Matter: lista atrybutów obsługiwanych przez klaster (65531)

STARTUP_ONOFF = "startup_onoff"
STARTUP_LEVEL = "startup_level"
STARTUP_TEMPERATURE = "startup_temperature"
ON_LEVEL = "on_level"
ONOFF_TRANSITION = "onoff_transition"

PREVIOUS = "previous"
MINIMUM = "minimum"
MIXED = "mixed"  # grupa: urządzenia mają różne wartości

ONOFF_NAMES = {0: "off", 1: "on", 2: "toggle"}
ONOFF_VALUES: dict[str, int | None] = {PREVIOUS: None, "off": 0, "on": 1, "toggle": 2}
MAX_TRANSITION_SEC = 60.0  # urządzenie przyjmie do 6553,5 s; dłuższe przejście nie ma sensu dla światła

# Rodzaje kanałów (core.py, config.py) - tu jako tekst, żeby moduł nie zależał od core.py.
_SWITCHES = ("onoff",)
_DIMMABLE = ("light_cct", "light_rgb", "light_dimmer", "light_group", "light_rgb_group", "light_dimmer_group")
_WHITE = ("light_cct", "light_rgb", "light_group", "light_rgb_group")


@dataclass(frozen=True)
class Setting:
    key: str
    cluster: int
    attribute: int
    label: str
    kinds: tuple[str, ...]  # rodzaje kanałów, dla których ustawienie jest pokazywane

    def path(self, endpoint: int) -> str:
        return f"{endpoint}/{self.cluster}/{self.attribute}"


SETTINGS: tuple[Setting, ...] = (
    Setting(STARTUP_ONOFF, ONOFF_CLUSTER, 0x4003, "Po powrocie zasilania", _SWITCHES + _DIMMABLE),
    Setting(STARTUP_LEVEL, light.LEVEL_CLUSTER, 0x4000, "Jasność po powrocie zasilania", _DIMMABLE),
    Setting(STARTUP_TEMPERATURE, light.COLOR_CLUSTER, 0x4010, "Barwa po powrocie zasilania", _WHITE),
    Setting(ON_LEVEL, light.LEVEL_CLUSTER, 0x0011, "Jasność po włączeniu", _DIMMABLE),
    Setting(ONOFF_TRANSITION, light.LEVEL_CLUSTER, 0x0010, "Czas włączania i wyłączania", _DIMMABLE),
)
BY_KEY = {s.key: s for s in SETTINGS}


def for_kind(kind: str) -> list[Setting]:
    """Ustawienia, które mają sens dla rodzaju kanału (bez sprawdzania urządzenia)."""
    return [s for s in SETTINGS if kind in s.kinds]


def supported(setting: Setting, attributes: dict[str, Any], endpoint: int) -> bool:
    """Czy urządzenie ma ten atrybut.

    Matter: lista atrybutów klastra (AttributeList), a bez niej - obecność wartości w zrzucie węzła.
    Zigbee: obecność w pamięci biblioteki (atrybut odczytany przy parowaniu; nieobsługiwany nie trafia
    do zrzutu, a „poprzedni stan” jest zapisany jako null)."""
    listed = attributes.get(f"{endpoint}/{setting.cluster}/{ATTRIBUTE_LIST}")
    if isinstance(listed, list) and listed:
        return setting.attribute in listed
    return setting.path(endpoint) in attributes


def _level(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def ui_value(setting: Setting, raw: Any, attributes: dict[str, Any], endpoint: int) -> Any:
    """Wartość z urządzenia (postać Matter) -> wartość dla panelu."""
    if setting.key == STARTUP_ONOFF:
        return PREVIOUS if raw is None else ONOFF_NAMES.get(raw, PREVIOUS)
    if setting.key in (STARTUP_LEVEL, ON_LEVEL):
        level = _level(raw)
        if level is None or level >= 255:
            return PREVIOUS
        if level == 0 and setting.key == STARTUP_LEVEL:
            return MINIMUM
        return light.level_to_percent(level)
    if setting.key == STARTUP_TEMPERATURE:
        mireds = _level(raw)
        if mireds is None or mireds <= 0 or mireds >= 0xFF00:
            return PREVIOUS
        low, high = light.mireds_range(attributes, endpoint)
        return light.mireds_to_temperature(mireds, low, high)
    if setting.key == ONOFF_TRANSITION:
        tenths = _level(raw)
        return None if tenths is None else round(tenths / 10, 1)
    raise KeyError(setting.key)


def kelvin(raw: Any) -> int | None:
    """Miredy -> kelwiny (do opisu w panelu)."""
    mireds = _level(raw)
    return round(1_000_000 / mireds) if mireds and 0 < mireds < 0xFF00 else None


def device_value(setting: Setting, value: Any, attributes: dict[str, Any], endpoint: int) -> Any:
    """Wartość z panelu -> wartość do zapisu w urządzeniu (postać Matter). ValueError z opisem po polsku."""
    if setting.key == STARTUP_ONOFF:
        if value not in ONOFF_VALUES:
            raise ValueError("dozwolone: previous, on, off, toggle")
        return ONOFF_VALUES[value]
    if value == PREVIOUS and setting.key != ONOFF_TRANSITION:
        return None
    if setting.key == STARTUP_LEVEL and value == MINIMUM:
        return 0
    if setting.key in (STARTUP_LEVEL, ON_LEVEL):
        percent = _whole(value, 1, 100, "jasność: 1-100 %")
        return light.percent_to_level(percent)
    if setting.key == STARTUP_TEMPERATURE:
        temperature = _whole(value, 0, 100, "biel: 0 (ciepła) - 100 (zimna)")
        low, high = light.mireds_range(attributes, endpoint)
        return light.temperature_to_mireds(temperature, low, high)
    if setting.key == ONOFF_TRANSITION:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_TRANSITION_SEC:
            raise ValueError(f"czas: 0-{MAX_TRANSITION_SEC:g} s")
        return round(value * 10)
    raise KeyError(setting.key)


def _whole(value: Any, low: int, high: int, message: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(message)
    return round(value)


def describe(setting: Setting, ui: Any, raw: Any = None) -> str:
    """Wartość w zdaniu dla komunikatu w panelu."""
    if ui == PREVIOUS:
        return "stan poprzedni" if setting.key == STARTUP_ONOFF else "poprzednia"
    if setting.key == STARTUP_ONOFF:
        return {"off": "wyłączona", "on": "włączona", "toggle": "przełącz"}.get(ui, str(ui))
    if ui == MINIMUM:
        return "minimalna"
    if setting.key in (STARTUP_LEVEL, ON_LEVEL):
        return f"{ui}%"
    if setting.key == STARTUP_TEMPERATURE:
        k = kelvin(raw)
        return f"biel {ui}" + (f" (ok. {k} K)" if k else "")
    if setting.key == ONOFF_TRANSITION:
        return f"{ui:g} s".replace(".", ",")
    return str(ui)

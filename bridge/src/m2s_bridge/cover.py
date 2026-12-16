# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Rolety Matter (klaster WindowCovering 0x0102) -> kanał MatterCover w supla-device.

Pozycją, kierunkiem ruchu i kalibracją zarządza samo urządzenie; łącznik tylko przekłada jego
atrybuty na format rozszerzenia MatterCover (supla-device/extensions/matter_cover):

  stan    `S P D C` - S: 1 = dostępna, -1 = niedostępna; P: pozycja 0 (otwarta) - 100
          (zamknięta), -1 = nieznana; D: 0 = stoi, 1 = otwiera się, 2 = zamyka się;
          C: 1 = urządzenie się kalibruje. Niedostępna: `-1 -1 0 0`.
  komenda `OPEN` | `CLOSE` | `STOP` | `1`..`99` (pozycja); łącznik przyjmuje też `0` (= OPEN)
          i `100` (= CLOSE).

Konwencja pozycji jest w Matter i w SUPLA ta sama: 0 = otwarta (podniesiona), 100 % = zamknięta
(Matter: Percent100ths 0 = całkiem otwarta, 10000 = całkiem zamknięta).
"""

from __future__ import annotations

from typing import Any

COVER_TYPE = "cover"
COVER_CLUSTER = 0x0102  # WindowCovering
DESCRIPTOR_CLUSTER = 0x001D
SERVER_LIST_ATTRIBUTE = 1  # Descriptor.ServerList: klastry endpointu

CONFIG_STATUS = 0x0007  # bitmapa; bit 0 = Operational (zgaszony w trakcie kalibracji)
LIFT_PERCENTAGE = 0x0008  # CurrentPositionLiftPercentage: 0-100, null = nieznana
OPERATIONAL_STATUS = 0x000A  # bity 0-1 całość, 2-3 podnoszenie: 1 = otwiera, 2 = zamyka
LIFT_PERCENT_100THS = 0x000E  # CurrentPositionLiftPercent100ths: 0-10000, null = nieznana
MODE = 0x0017  # bitmapa; bit 1 = CalibrationMode
FEATURE_MAP = 0xFFFC

FEATURE_LIFT = 0x1  # LF: podnoszenie (bez niego roleta ma tylko nachylenie lameli)
FEATURE_POSITION_AWARE_LIFT = 0x4  # PA_LF: zna pozycję i przyjmuje GoToLiftPercentage
MODE_CALIBRATION = 0x2
CONFIG_OPERATIONAL = 0x1

STOPPED, OPENING, CLOSING = 0, 1, 2
UNKNOWN_POSITION = -1
UNAVAILABLE_PAYLOAD = "-1 -1 0 0"

# Komendy klastra WindowCovering (nazwy jak w matter.js; matterjs-server sprowadza je do camelCase).
CMD_OPEN = "UpOrOpen"
CMD_CLOSE = "DownOrClose"
CMD_STOP = "StopMotion"
CMD_GO_TO = "GoToLiftPercentage"  # pole liftPercent100thsValue: 0-10000

OPEN, CLOSE, STOP = "open", "close", "stop"


def _path(endpoint: int, attribute: int) -> str:
    return f"{endpoint}/{COVER_CLUSTER}/{attribute}"


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def endpoints(attributes: dict[str, Any]) -> list[int]:
    """Endpointy z klastrem WindowCovering (z listy klastrów albo z obecnych atrybutów).

    Taki endpoint jest roletą także wtedy, gdy ma klaster OnOff - nie jest wtedy gniazdkiem.
    """
    found: set[int] = set()
    for path, value in attributes.items():
        parts = path.split("/")
        if len(parts) != 3 or not parts[0].isdigit() or parts[0] == "0":
            continue
        endpoint, cluster, attribute = int(parts[0]), parts[1], parts[2]
        if cluster == str(COVER_CLUSTER):
            found.add(endpoint)
        elif cluster == str(DESCRIPTOR_CLUSTER) and attribute == str(SERVER_LIST_ATTRIBUTE):
            if isinstance(value, list) and COVER_CLUSTER in value:
                found.add(endpoint)
    return sorted(found)


def is_cover_endpoint(attributes: dict[str, Any], endpoint: int) -> bool:
    return endpoint in endpoints(attributes)


def _feature_map(attributes: dict[str, Any], endpoint: int) -> int | None:
    return _int(attributes.get(_path(endpoint, FEATURE_MAP)))


def has_lift(attributes: dict[str, Any], endpoint: int) -> bool:
    """Czy roleta się podnosi (funkcja LF). Bez FeatureMap zakładamy, że tak."""
    features = _feature_map(attributes, endpoint)
    return features is None or bool(features & FEATURE_LIFT)


def can_position(attributes: dict[str, Any], endpoint: int) -> bool:
    """Czy roleta jedzie do zadanej pozycji (funkcja PA_LF). Bez FeatureMap zakładamy, że tak."""
    features = _feature_map(attributes, endpoint)
    return features is None or bool(features & FEATURE_POSITION_AWARE_LIFT)


def position(attributes: dict[str, Any], endpoint: int) -> int:
    """Pozycja 0 (otwarta) - 100 (zamknięta) albo -1, gdy nieznana.

    Pierwszeństwo ma dokładniejsza pozycja w setnych procenta; gdy urządzenie jej nie ma -
    pozycja w procentach. null (np. roleta nieskalibrowana) = nieznana.
    """
    precise = _path(endpoint, LIFT_PERCENT_100THS)
    if precise in attributes:
        value = _int(attributes[precise])
        if value is None or value < 0:
            return UNKNOWN_POSITION
        return (min(value, 10000) + 50) // 100
    value = _int(attributes.get(_path(endpoint, LIFT_PERCENTAGE)))
    if value is None or value < 0:
        return UNKNOWN_POSITION
    return min(value, 100)


def direction(attributes: dict[str, Any], endpoint: int) -> int:
    """Kierunek ruchu z OperationalStatus: 0 = stoi, 1 = otwiera się, 2 = zamyka się."""
    status = _int(attributes.get(_path(endpoint, OPERATIONAL_STATUS))) or 0
    lift = (status >> 2) & 3 or status & 3
    return lift if lift in (OPENING, CLOSING) else STOPPED


def calibrating(attributes: dict[str, Any], endpoint: int) -> bool:
    """Kalibracja w toku: Mode z bitem CalibrationMode albo ConfigStatus bez bitu Operational."""
    mode = _int(attributes.get(_path(endpoint, MODE)))
    config = _int(attributes.get(_path(endpoint, CONFIG_STATUS)))
    return (mode is not None and bool(mode & MODE_CALIBRATION)) or (
        config is not None and not config & CONFIG_OPERATIONAL
    )


def state(attributes: dict[str, Any], endpoint: int) -> dict[str, Any]:
    """Stan rolety dostępnego węzła (pozycja, kierunek, kalibracja, czy umie jechać do pozycji)."""
    return {
        "position": position(attributes, endpoint),
        "direction": direction(attributes, endpoint),
        "calibrating": calibrating(attributes, endpoint),
        "can_position": can_position(attributes, endpoint),
    }


def payload(current: dict[str, Any] | None) -> str:
    """Komunikat stanu `S P D C` dla MatterCover; None = niedostępna."""
    if current is None:
        return UNAVAILABLE_PAYLOAD
    return f"1 {current['position']} {current['direction']} {int(bool(current['calibrating']))}"


def parse_command(text: str) -> str | int | None:
    """`OPEN` / `CLOSE` / `STOP` albo pozycja 0-100 -> "open" / "close" / "stop" / 1-99; None = błędna."""
    word = text.strip().strip('"').strip().upper()
    if word in ("OPEN", "CLOSE", "STOP"):
        return word.lower()
    try:
        value = int(word)
    except ValueError:
        return None
    if value == 0:
        return OPEN
    if value == 100:
        return CLOSE
    if 0 < value < 100:
        return value
    return None

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zigbee bez biblioteki radia: zrzut urządzenia, przekład na atrybuty w postaci Matter, komendy, mapa sieci.

Moduł nie importuje `zha` ani `zigpy` - działa na zwykłym słowniku z opisem urządzenia (zrzut), który
buduje zigbee.py z obiektów biblioteki. Ten sam zrzut trafia do pliku diagnostycznego, więc urządzenie
bez obsługi można opisać testem bez sprzętu.

Zrzut urządzenia (`snapshot`):
  ieee, nwk, manufacturer, model, firmware, quirk, power_source (Mains | Battery | Unknown),
  logical_type (Coordinator | Router | EndDevice), available, initialized, last_seen (s epoki), lqi, rssi,
  endpoints: {"1": {"profile": 260, "device_type": 268, "in": {"6": {"0": true}}, "out": [25]}}
  (`in`: klastry serwera z atrybutami z pamięci biblioteki - tylko te, które urządzenie już podało).

Przekład na atrybuty Matter (`matter_attributes`): klastry ZCL o tych samych numerach i znaczeniu co
w Matter (OnOff, LevelControl, ColorControl, pomiary temperatury, wilgotności, obecności, WindowCovering,
Identify) przechodzą bez zmian - Matter przejął je z ZCL razem z numerami atrybutów. Przeliczane są:
  IAS Zone 0x0500     -> BooleanState 0x0045 (kontakt: true = zamknięte, zalanie: true = woda) albo
                         OccupancySensing 0x0406 (czujnik ruchu), typ urządzenia w Descriptor 0x001D
  PowerConfiguration  -> PowerSource 0x002F/0x000C (bateria 0-200, ta sama skala 0,5 %)
  Metering 0x0702     -> ElectricalEnergyMeasurement 0x0091/1 (mWh), moc chwilowa -> 0x0090/8 (mW)
  ElectricalMeasurement 0x0B04 -> ElectricalPowerMeasurement 0x0090 (mV, mA, mW, mHz) z mnożnikami
  Basic 0x0000        -> BasicInformation 0/40 (producent, model, wersja)
Dzięki temu rozpoznanie rodzaju kanału, stan i komendy w core.py, manager.py, sensor.py, meter.py,
light.py i cover.py są wspólne dla obu transportów.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any

import yaml


class ZigbeeError(Exception):
    """Błąd sieci Zigbee łącznika (komenda nie dotarła, radio niedostępne, zły plik kopii)."""


class UnsupportedAttribute(ZigbeeError):
    """Urządzenie odpowiedziało, że nie ma atrybutu (UNSUPPORTED_ATTRIBUTE)."""


# --- ustawienia ------------------------------------------------------------------------------

RADIO_TYPES = ("znp", "ziggurat", "ezsp", "m2s-ncp")
# Kanały 802.15.4 dla Zigbee; 11, 15, 20 i 25 najmniej kolidują z kanałami Wi-Fi 1, 6 i 11.
CHANNELS = tuple(range(11, 27))
PREFERRED_CHANNELS = (15, 20, 25, 11)
DEFAULT_BAUDRATE = {"znp": 115200, "ezsp": 115200, "ziggurat": 460800, "m2s-ncp": 115200}
DEFAULT_PATH = {"znp": "/dev/zigbee", "ezsp": "/dev/zigbee", "ziggurat": "ws://127.0.0.1:9999",
                "m2s-ncp": "box:///config/radios.json"}
DEFAULT_PING_SEC = 180
DEFAULT_PING_FAILURES = 4
DB_NAME = "zigbee.db"
BACKUP_NAME = "coordinator_backup.json"  # format Open Coordinator Backup (jak w Zigbee2MQTT)
SETUP_NAME = "setup.json"  # wybór z pierwszego uruchomienia: nowa sieć albo przejęcie z kopii


@dataclass(frozen=True)
class ZigbeeSettings:
    """Ustawienia radia ze zmiennych środowiskowych (plik .env i dodatek docker-compose.zigbee-*.yml)."""

    radio: str = ""  # puste = Zigbee wyłączone
    path: str = ""
    baudrate: int = 115200
    flow_control: str | None = None
    data_dir: str = "/zigbee"
    channel: int | None = None  # domyślny kanał nowej sieci w kreatorze
    mains_unavailable_sec: int = 600
    battery_unavailable_sec: int = 21600
    # Sprawdzanie urządzeń zasilanych z sieci (zigbee.py): po tylu sekundach ciszy łącznik pyta urządzenie
    # (0 = wyłączone, zostaje tylko `mains_unavailable_sec` biblioteki), po tylu nieudanych pytaniach z rzędu
    # urządzenie jest niedostępne.
    ping_sec: int = DEFAULT_PING_SEC
    ping_failures: int = DEFAULT_PING_FAILURES
    # Zwłoka „offline” po utracie radia (sekundy): tylko pudełko z koordynatorem, bo sieć działa w nim dalej.
    offline_grace_sec: int = 0

    @property
    def enabled(self) -> bool:
        return bool(self.radio)


def settings_from_env(env: dict[str, str] | None = None) -> ZigbeeSettings:
    """`M2S_ZIGBEE_RADIO` (znp | ziggurat | ezsp, puste = wyłączone), `M2S_ZIGBEE_PATH`, `M2S_ZIGBEE_BAUDRATE`,
    `M2S_ZIGBEE_FLOW_CONTROL` (hardware | software | puste), `M2S_ZIGBEE_DATA`, `M2S_ZIGBEE_CHANNEL`,
    `M2S_ZIGBEE_MAINS_TIMEOUT`, `M2S_ZIGBEE_BATTERY_TIMEOUT` (sekundy bez znaku życia do stanu „niedostępne”
    według biblioteki), `M2S_ZIGBEE_PING` (sekundy ciszy do sprawdzenia urządzenia zasilanego z sieci, 0 =
    wyłączone), `M2S_ZIGBEE_PING_FAILURES` (nieudane sprawdzenia z rzędu do stanu „niedostępne”),
    `M2S_ZIGBEE_OFFLINE_GRACE` (sekundy po utracie radia, zanim kanały przejdą w offline; domyślnie 90 dla
    `m2s-ncp`, gdzie sieć działa w pudełku bez łącznika, 0 dla pozostałych)."""
    env = dict(os.environ if env is None else env)
    radio = env.get("M2S_ZIGBEE_RADIO", "").strip().lower()
    if radio and radio not in RADIO_TYPES:
        raise ZigbeeError(f"M2S_ZIGBEE_RADIO: nieznane radio {radio!r} (dozwolone: {', '.join(RADIO_TYPES)})")

    def number(key: str, default: int | None, low: int, high: int) -> int | None:
        text = env.get(key, "").strip()
        if not text:
            return default
        if not text.isdigit() or not low <= int(text) <= high:
            raise ZigbeeError(f"{key}: oczekiwano liczby {low}-{high}, jest {text!r}")
        return int(text)

    flow = env.get("M2S_ZIGBEE_FLOW_CONTROL", "").strip().lower() or None
    if flow not in (None, "hardware", "software"):
        raise ZigbeeError("M2S_ZIGBEE_FLOW_CONTROL: hardware, software albo puste")
    ping = number("M2S_ZIGBEE_PING", DEFAULT_PING_SEC, 0, 3600)
    if ping is not None and 0 < ping < 30:
        raise ZigbeeError(f"M2S_ZIGBEE_PING: 0 (wyłączone) albo 30-3600, jest {ping}")
    return ZigbeeSettings(
        radio=radio,
        path=env.get("M2S_ZIGBEE_PATH", "").strip() or DEFAULT_PATH.get(radio, ""),
        baudrate=number("M2S_ZIGBEE_BAUDRATE", DEFAULT_BAUDRATE.get(radio, 115200), 9600, 4_000_000) or 115200,
        flow_control=flow,
        data_dir=env.get("M2S_ZIGBEE_DATA", "").strip() or "/zigbee",
        channel=number("M2S_ZIGBEE_CHANNEL", None, CHANNELS[0], CHANNELS[-1]),
        mains_unavailable_sec=number("M2S_ZIGBEE_MAINS_TIMEOUT", 600, 60, 86400) or 600,
        battery_unavailable_sec=number("M2S_ZIGBEE_BATTERY_TIMEOUT", 21600, 600, 7 * 86400) or 21600,
        ping_sec=DEFAULT_PING_SEC if ping is None else ping,
        ping_failures=number("M2S_ZIGBEE_PING_FAILURES", DEFAULT_PING_FAILURES, 1, 10) or DEFAULT_PING_FAILURES,
        offline_grace_sec=number("M2S_ZIGBEE_OFFLINE_GRACE", 90 if radio == "m2s-ncp" else 0, 0, 600) or 0,
    )


# --- identyfikatory klastrów -----------------------------------------------------------------

BASIC = 0x0000
POWER_CONFIGURATION = 0x0001
IDENTIFY = 0x0003
ONOFF = 0x0006
LEVEL = 0x0008
WINDOW_COVERING = 0x0102
COLOR = 0x0300
TEMPERATURE = 0x0402
HUMIDITY = 0x0405
OCCUPANCY = 0x0406
IAS_ZONE = 0x0500
METERING = 0x0702
ELECTRICAL_MEASUREMENT = 0x0B04

# Klastry Matter, na które przekładamy klastry Zigbee o innym numerze.
M_DESCRIPTOR = 0x001D
M_BASIC = 0x0028
M_POWER_SOURCE = 0x002F
M_BOOLEAN_STATE = 0x0045
M_POWER = 0x0090
M_ENERGY = 0x0091

# Klastry o tym samym numerze i układzie atrybutów w ZCL i w Matter - przechodzą bez zmian.
SAME_CLUSTERS = (IDENTIFY, 0x0004, 0x0005, ONOFF, LEVEL, WINDOW_COVERING, COLOR, TEMPERATURE, HUMIDITY, OCCUPANCY)

STARTUP_ON_OFF = 0x4003
STARTUP_PREVIOUS = 0xFF  # ZCL: poprzedni stan; w Matter null
# Ustawienia urządzenia (device_settings.py): (klaster, atrybut) -> wartość ZCL znacząca „poprzedni”
# (w Matter null). StartUpOnOff i StartUpCurrentLevel 0xFF, OnLevel 0xFF (nieużywany = poprzedni poziom),
# StartUpColorTemperatureMireds 0xFFFF - jak w ZCL i w definicjach klastrów zigpy.
NULLABLE_SETTINGS = {(ONOFF, STARTUP_ON_OFF): 0xFF, (LEVEL, 0x4000): 0xFF, (LEVEL, 0x0011): 0xFF, (COLOR, 0x4010): 0xFFFF}
# Atrybuty, które panel może zapisać: powyższe i OnOffTransitionTime (dziesiąte części sekundy, bez null).
WRITABLE_SETTINGS = {**NULLABLE_SETTINGS, (LEVEL, 0x0010): None}
_WRITE_LIMITS = {(ONOFF, STARTUP_ON_OFF): (0, 2), (LEVEL, 0x4000): (0, 254), (LEVEL, 0x0011): (1, 254),
                 (COLOR, 0x4010): (1, 0xFEFF), (LEVEL, 0x0010): (0, 0xFFFE)}

# IAS Zone: typ strefy (atrybut 0x0001) i bit alarmu 1 w stanie strefy (atrybut 0x0002).
ZONE_TYPE, ZONE_STATUS = 0x0001, 0x0002
ZONE_MOTION, ZONE_CONTACT, ZONE_DOOR_HANDLE, ZONE_WATER = 0x000D, 0x0015, 0x0016, 0x002A
ALARM1 = 0x0001
# Rodzaj strefy znanych modeli, gdy czujnik zasnął, zanim podał ZoneType. Odczytany typ ma pierwszeństwo.
IAS_MODEL_ZONES = {("EWELINK", "MS01"): ZONE_MOTION}  # czujnik ruchu, sprzedawany też jako SONOFF SNZB-03
# Typy urządzeń Matter, po których sensor.py rozpoznaje rodzaj czujnika.
M_CONTACT_SENSOR, M_LEAK_DETECTOR, M_OCCUPANCY_SENSOR = 0x0015, 0x0043, 0x0107

# Typy urządzeń (profil, typ) -> typ urządzenia Matter: tylko dla opisu i pewności rodzaju światła.
PROFILE_HA, PROFILE_ZLL = 0x0104, 0xC05E
M_ONOFF_LIGHT, M_DIMMABLE_LIGHT, M_CT_LIGHT, M_COLOR_LIGHT = 0x0100, 0x0101, 0x010C, 0x010D
M_ONOFF_PLUG, M_DIMMABLE_PLUG = 0x010A, 0x010B
DEVICE_TYPES = {
    (PROFILE_HA, 0x0100): M_ONOFF_LIGHT,
    (PROFILE_HA, 0x0101): M_DIMMABLE_LIGHT,
    (PROFILE_HA, 0x0102): M_COLOR_LIGHT,
    (PROFILE_HA, 0x010C): M_CT_LIGHT,
    (PROFILE_HA, 0x010D): M_COLOR_LIGHT,
    (PROFILE_HA, 0x0009): M_ONOFF_PLUG,
    (PROFILE_HA, 0x0051): M_ONOFF_PLUG,
    (PROFILE_HA, 0x010A): M_ONOFF_PLUG,
    (PROFILE_HA, 0x010B): M_DIMMABLE_PLUG,
    (PROFILE_ZLL, 0x0000): M_ONOFF_LIGHT,
    (PROFILE_ZLL, 0x0010): M_ONOFF_PLUG,
    (PROFILE_ZLL, 0x0100): M_DIMMABLE_LIGHT,
    (PROFILE_ZLL, 0x0110): M_DIMMABLE_PLUG,
    (PROFILE_ZLL, 0x0200): M_COLOR_LIGHT,
    (PROFILE_ZLL, 0x0210): M_COLOR_LIGHT,
    (PROFILE_ZLL, 0x0220): M_CT_LIGHT,
}
# Endpointy, które nie są funkcjami urządzenia: ZDO (0) i Green Power (242).
SKIPPED_ENDPOINTS = (0, 242)


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _attrs(endpoint: dict[str, Any], cluster: int) -> dict[int, Any] | None:
    clusters = endpoint.get("in") or {}
    raw = clusters.get(cluster, clusters.get(str(cluster)))
    if raw is None:
        return None
    return {int(k): v for k, v in raw.items()}


def endpoints_of(snapshot: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Endpointy aplikacyjne zrzutu (bez ZDO i Green Power), z kluczami liczbowymi."""
    result = {}
    for key, value in (snapshot.get("endpoints") or {}).items():
        endpoint = int(key)
        if endpoint not in SKIPPED_ENDPOINTS and isinstance(value, dict):
            result[endpoint] = value
    return dict(sorted(result.items()))


def _scaled(raw: Any, multiplier: Any, divisor: Any, invalid: tuple[int, ...] = ()) -> float | None:
    value = _number(raw)
    if value is None or (isinstance(raw, int) and raw in invalid):
        return None
    mult = _number(multiplier) or 1.0
    div = _number(divisor) or 1.0
    return value * mult / div


def _matter_endpoint(
    endpoint: int, data: dict[str, Any], attributes: dict[str, Any], model_zone: int | None = None
) -> None:
    servers: list[int] = []
    device_types: list[int] = []
    mapped = DEVICE_TYPES.get((_int(data.get("profile")) or 0, _int(data.get("device_type")) or -1))
    if mapped is not None:
        device_types.append(mapped)
    clusters = {int(k) for k in (data.get("in") or {})}
    for cluster in sorted(clusters):
        cache = _attrs(data, cluster) or {}
        if cluster in SAME_CLUSTERS:
            servers.append(cluster)
            for attribute, value in cache.items():
                if cluster == ONOFF and attribute == 0:
                    value = bool(value) if value is not None else None
                elif cluster == OCCUPANCY and attribute == 0 and isinstance(value, bool):
                    # Quirki Tuya mogą zapisać bool w atrybucie Occupancy. Matter używa bitmapy.
                    value = int(value)
                elif (cluster, attribute) in NULLABLE_SETTINGS:
                    value = zcl_to_matter(cluster, attribute, value)
                if value is not None or (cluster, attribute) in NULLABLE_SETTINGS:
                    attributes[f"{endpoint}/{cluster}/{attribute}"] = value
            if cluster == IDENTIFY and not cache:
                attributes[f"{endpoint}/{IDENTIFY}/0"] = 0  # klaster jest, więc „Znajdź” działa
        elif cluster == IAS_ZONE:
            _ias_zone(endpoint, cache, attributes, servers, device_types, OCCUPANCY in clusters, model_zone)
        elif cluster == POWER_CONFIGURATION:
            servers.append(M_POWER_SOURCE)
            battery = _int(cache.get(0x0021))
            if battery is not None and 0 <= battery <= 200:
                attributes[f"{endpoint}/{M_POWER_SOURCE}/12"] = battery
        elif cluster == METERING:
            _metering(endpoint, cache, attributes, servers, ELECTRICAL_MEASUREMENT in clusters)
        elif cluster == ELECTRICAL_MEASUREMENT:
            _electrical(endpoint, cache, attributes, servers)
    attributes[f"{endpoint}/{M_DESCRIPTOR}/0"] = [{"0": t, "1": 1} for t in dict.fromkeys(device_types)]
    attributes[f"{endpoint}/{M_DESCRIPTOR}/1"] = sorted(set(servers))
    # Klastry klienckie (wysyłane przez urządzenie, np. OnOff pilota) jak ClientList deskryptora Matter.
    clients = sorted({c for c in (_int(x) for x in data.get("out") or []) if c is not None})
    if clients:
        attributes[f"{endpoint}/{M_DESCRIPTOR}/2"] = clients


def _ias_zone(
    endpoint: int, cache: dict[int, Any], attributes: dict[str, Any], servers: list[int],
    device_types: list[int], has_occupancy: bool, model_zone: int | None = None,
) -> None:
    zone_type = _int(cache.get(ZONE_TYPE))
    if zone_type is None:
        zone_type = model_zone
    status = _int(cache.get(ZONE_STATUS))
    alarm = None if status is None else bool(status & ALARM1)
    if zone_type in (ZONE_CONTACT, ZONE_DOOR_HANDLE):
        servers.append(M_BOOLEAN_STATE)
        device_types.append(M_CONTACT_SENSOR)
        if alarm is not None:
            attributes[f"{endpoint}/{M_BOOLEAN_STATE}/0"] = not alarm  # alarm = otwarte; Matter: true = zamknięte
    elif zone_type == ZONE_WATER:
        servers.append(M_BOOLEAN_STATE)
        device_types.append(M_LEAK_DETECTOR)
        if alarm is not None:
            attributes[f"{endpoint}/{M_BOOLEAN_STATE}/0"] = alarm
    elif zone_type == ZONE_MOTION and not has_occupancy:
        servers.append(OCCUPANCY)
        if model_zone == ZONE_MOTION:
            device_types.append(M_OCCUPANCY_SENSOR)
        if alarm is not None:
            attributes[f"{endpoint}/{OCCUPANCY}/0"] = int(alarm)


def _metering(
    endpoint: int, cache: dict[int, Any], attributes: dict[str, Any], servers: list[int], has_electrical: bool
) -> None:
    unit = _int(cache.get(0x0300))
    if unit not in (None, 0, 0x80):  # 0 = kWh (0x80: to samo w zapisie BCD); inne jednostki to gaz, woda
        return
    servers.append(M_ENERGY)
    multiplier, divisor = cache.get(0x0301), cache.get(0x0302)
    energy = _scaled(cache.get(0x0000), multiplier, divisor)
    if energy is not None and energy >= 0:
        attributes[f"{endpoint}/{M_ENERGY}/1"] = {"0": round(energy * 1_000_000)}  # kWh -> mWh
    if not has_electrical:
        demand = _scaled(cache.get(0x0400), multiplier, divisor, invalid=(0x800000,))
        if demand is not None:
            servers.append(M_POWER)
            attributes[f"{endpoint}/{M_POWER}/8"] = round(demand * 1_000_000)  # kW -> mW


def _electrical(endpoint: int, cache: dict[int, Any], attributes: dict[str, Any], servers: list[int]) -> None:
    servers.append(M_POWER)
    # (atrybut ZCL, mnożnik, dzielnik, wartości „brak pomiaru”, atrybut Matter)
    for raw_id, mult_id, div_id, invalid, matter_id in (
        (0x0505, 0x0600, 0x0601, (0xFFFF,), 11),  # RMSVoltage -> mV
        (0x0508, 0x0602, 0x0603, (0xFFFF,), 12),  # RMSCurrent -> mA
        (0x050B, 0x0604, 0x0605, (-0x8000,), 8),  # ActivePower -> mW
        (0x0300, 0x0400, 0x0401, (0xFFFF,), 14),  # ACFrequency -> mHz
    ):
        value = _scaled(cache.get(raw_id), cache.get(mult_id), cache.get(div_id), invalid)
        if value is not None:
            attributes[f"{endpoint}/{M_POWER}/{matter_id}"] = round(value * 1000)


def model_zone_type(attributes: dict[str, Any]) -> int | None:
    """Typ strefy IAS według producenta i modelu z BasicInformation."""
    vendor = str(attributes.get(f"0/{M_BASIC}/1")).strip().upper()
    model = str(attributes.get(f"0/{M_BASIC}/3")).strip().upper()
    return IAS_MODEL_ZONES.get((vendor, model))


def matter_attributes(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Atrybuty urządzenia Zigbee w postaci węzła Matter (`endpoint/klaster/atrybut`)."""
    attributes: dict[str, Any] = {
        f"0/{M_BASIC}/1": snapshot.get("manufacturer") or None,
        f"0/{M_BASIC}/3": snapshot.get("model") or None,
    }
    if snapshot.get("firmware"):
        attributes[f"0/{M_BASIC}/10"] = str(snapshot["firmware"])
    # GL-SD-001P to ściemniacz fazowy. Zgłasza ColorControl mimo braku regulacji bieli.
    gledopto_dimmer = (
        str(snapshot.get("manufacturer")).strip().upper() == "GLEDOPTO"
        and str(snapshot.get("model")).strip().upper() == "GL-SD-001P"
    )
    model_zone = model_zone_type(attributes)
    for endpoint, data in endpoints_of(snapshot).items():
        if gledopto_dimmer and endpoint == 11:
            inputs = {k: v for k, v in (data.get("in") or {}).items() if int(k) != COLOR}
            data = {**data, "profile": PROFILE_HA, "device_type": 0x0101, "in": inputs}
        _matter_endpoint(endpoint, data, attributes, model_zone)
    return {k: v for k, v in attributes.items() if v is not None or _nullable_path(k)}


def _nullable_path(path: str) -> bool:
    parts = path.split("/")
    return len(parts) == 3 and (int(parts[1]), int(parts[2])) in NULLABLE_SETTINGS


def zcl_to_matter(cluster: int, attribute: int, value: Any) -> Any:
    """Wartość ustawienia z ZCL -> postać Matter (wartość „poprzedni” -> null); inne atrybuty bez zmian."""
    previous = NULLABLE_SETTINGS.get((cluster, attribute))
    if previous is not None and _int(value) == previous:
        return None
    return value


def node_of(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Węzeł dla core.py: dostępność, czas ostatniego znaku życia i atrybuty w postaci Matter."""
    return {
        "available": bool(snapshot.get("available")),
        "last_seen": snapshot.get("last_seen"),
        "attributes": matter_attributes(snapshot),
    }


# --- komendy ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ZclCommand:
    """Komenda ZCL: klaster, nazwa komendy w zigpy, argumenty i przewidywany stan po wykonaniu."""

    cluster: int
    name: str
    args: dict[str, Any]
    # (klaster, atrybut) -> wartość wpisywana do pamięci urządzenia po udanej komendzie, zanim urządzenie
    # samo zgłosi zmianę (stan w SUPLA nie wraca na chwilę do poprzedniego)
    expected: dict[tuple[int, int], Any]


def zcl_command(cluster: int, command: str, payload: dict[str, Any] | None, current: dict[str, Any] | None = None) -> ZclCommand:
    """Komenda Matter (nazwa i pola jak w core.py) -> komenda ZCL. ZigbeeError dla nieobsługiwanej."""
    p = payload or {}
    current = current or {}
    if cluster == ONOFF and command in ("On", "Off", "Toggle"):
        on = {"On": True, "Off": False}.get(command)
        if on is None:
            on = not bool(current.get("on"))
        return ZclCommand(ONOFF, command.lower(), {}, {(ONOFF, 0): on})
    if cluster == LEVEL and command in ("MoveToLevelWithOnOff", "MoveToLevel"):
        level = int(p["level"])
        name = "move_to_level_with_on_off" if command == "MoveToLevelWithOnOff" else "move_to_level"
        expected: dict[tuple[int, int], Any] = {(LEVEL, 0): level}
        if command == "MoveToLevelWithOnOff":
            expected[(ONOFF, 0)] = level > 1
        return ZclCommand(LEVEL, name, {"level": level, "transition_time": int(p.get("transitionTime") or 0)}, expected)
    if cluster == COLOR and command == "MoveToColorTemperature":
        mireds = int(p["colorTemperatureMireds"])
        return ZclCommand(
            COLOR, "move_to_color_temp",
            {"color_temp_mireds": mireds, "transition_time": int(p.get("transitionTime") or 0), **_options(p)},
            {(COLOR, 7): mireds, (COLOR, 8): 2},
        )
    if cluster == COLOR and command == "MoveToHueAndSaturation":
        hue, saturation = int(p["hue"]), int(p["saturation"])
        return ZclCommand(
            COLOR, "move_to_hue_and_saturation",
            {"hue": hue, "saturation": saturation, "transition_time": int(p.get("transitionTime") or 0), **_options(p)},
            {(COLOR, 0): hue, (COLOR, 1): saturation, (COLOR, 8): 0},
        )
    if cluster == IDENTIFY and command == "Identify":
        return ZclCommand(IDENTIFY, "identify", {"identify_time": int(p.get("identifyTime") or 0)}, {})
    if cluster == WINDOW_COVERING:
        simple = {"UpOrOpen": "up_open", "DownOrClose": "down_close", "StopMotion": "stop"}
        if command in simple:
            return ZclCommand(WINDOW_COVERING, simple[command], {}, {})
        if command == "GoToLiftPercentage":
            percent = max(0, min(100, round(int(p["liftPercent100thsValue"]) / 100)))
            return ZclCommand(WINDOW_COVERING, "go_to_lift_percentage", {"percentage_lift_value": percent}, {})
    raise ZigbeeError(f"komenda {command} klastra 0x{cluster:04x} nie jest obsługiwana dla urządzeń Zigbee")


# --- maksymalna jasność urządzenia ---------------------------------------------------------------
# Poziom „logiczny” 1-254 to skala dla core.py, SUPLA i panelu, „surowy” - to, co dostaje i zgłasza lampa.

LEVEL_LIMIT_RANGE = (10, 100)  # procent; 100 = bez ograniczenia
LEVEL_LIMITED_ATTRS = (0x0000, 0x4000, 0x0011)  # CurrentLevel, StartUpCurrentLevel, OnLevel
_MAX_LEVEL = 254


def limit_level(percent: int) -> int:
    """Najwyższy surowy poziom lampy z maksymalną jasnością `percent`."""
    return round(_MAX_LEVEL * percent / 100)


def to_raw_level(level: int, limit: int) -> int:
    """Poziom logiczny -> surowy. 0 i wartości specjalne (0xFF) przechodzą bez zmian.

    Surowe 1 to dla lampy poziom minimalny, przy którym MoveToLevelWithOnOff ją gasi (jak w `zcl_command`),
    więc przy niskim ograniczeniu poziomy 2 i wyższe nie schodzą poniżej 2."""
    if limit >= _MAX_LEVEL or not 0 < level <= _MAX_LEVEL:
        return level
    return max(min(2, level), round(level * limit / _MAX_LEVEL))


def to_logical_level(raw: int, limit: int) -> int:
    """Poziom surowy -> logiczny; powyżej ograniczenia (np. po pilocie) 254."""
    if limit >= _MAX_LEVEL or not 0 < raw <= _MAX_LEVEL:
        return raw
    return min(_MAX_LEVEL, max(1, round(raw * _MAX_LEVEL / limit)))


def _options(payload: dict[str, Any]) -> dict[str, int]:
    if "optionsMask" not in payload:
        return {}
    return {"options_mask": int(payload["optionsMask"]), "options_override": int(payload.get("optionsOverride") or 0)}


def setting_path(path: str) -> tuple[int, int, int]:
    """Ścieżka `endpoint/klaster/atrybut` ustawienia urządzenia; ZigbeeError dla innych atrybutów."""
    try:
        endpoint, cluster, attribute = (int(part) for part in path.split("/"))
    except ValueError:
        raise ZigbeeError(f"nieprawidłowa ścieżka atrybutu {path!r}") from None
    if (cluster, attribute) not in WRITABLE_SETTINGS:
        raise ZigbeeError(f"atrybut {path} nie jest ustawieniem obsługiwanym dla urządzeń Zigbee")
    return endpoint, cluster, attribute


def zcl_write(path: str, value: Any) -> tuple[int, int, int, Any]:
    """Zapis ustawienia podany jak w Matter (null = poprzedni) -> (endpoint, klaster, atrybut, wartość ZCL)."""
    endpoint, cluster, attribute = setting_path(path)
    previous = WRITABLE_SETTINGS[(cluster, attribute)]
    if value is None:
        if previous is None:
            raise ZigbeeError(f"atrybut {path} nie przyjmuje wartości „poprzedni”")
        return endpoint, cluster, attribute, previous
    number = _int(value)
    low, high = _WRITE_LIMITS[(cluster, attribute)]
    if number is None or not low <= number <= high:
        raise ZigbeeError(f"wartość {value!r} poza zakresem {low}-{high} dla atrybutu {path}")
    return endpoint, cluster, attribute, number


# --- diagnostyka ----------------------------------------------------------------------------------


def diagnostics(snapshot: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Zrzut urządzenia Zigbee do pliku: zrzut biblioteki, przekład na atrybuty Matter i podsumowanie.

    Adres IEEE zostaje (bez niego nie da się odtworzyć urządzenia w teście), ale zrzut nie zawiera kluczy
    sieci ani danych innych urządzeń."""
    from . import __version__

    attributes = matter_attributes(snapshot)
    return {
        "m2s_bridge": __version__,
        "transport": "zigbee",
        "summary": {
            "manufacturer": snapshot.get("manufacturer"),
            "model": snapshot.get("model"),
            "quirk": snapshot.get("quirk"),
            "power_source": snapshot.get("power_source"),
            "clusters_by_endpoint": {
                str(ep): sorted(int(c) for c in (data.get("in") or {})) for ep, data in endpoints_of(snapshot).items()
            },
        },
        "snapshot": snapshot,
        "matter_attributes": attributes,
        **(extra or {}),
    }


# --- mapa sieci ------------------------------------------------------------------------------------

COORDINATOR_ID = "br"  # ten sam identyfikator środka co border router na mapie Thread


def lqi_quality(lqi: Any) -> int | None:
    """LQI Zigbee 0-255 -> jakość łącza 0-3 jak na mapie Thread."""
    value = _int(lqi)
    if value is None:
        return None
    if value <= 0:
        return 0
    return 3 if value >= 170 else 2 if value >= 85 else 1


def build_map(
    devices: list[dict[str, Any]],
    coordinator_ieee: str | None,
    neighbors: dict[str, list[dict[str, Any]]],
    routes: dict[str, list[dict[str, Any]]],
    labels: dict[str, dict[str, str]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Mapa sieci Zigbee w tym samym modelu co thread_map.build (węzły, łącza, środek, uwagi).

    `devices`: zrzuty urządzeń (bez koordynatora), `neighbors` / `routes`: tablice z ostatniego skanu
    topologii (klucz: adres IEEE routera). Skan pyta tylko routery i koordynator - urządzenia na baterii
    nie są budzone, a ich rodzica widać w tablicy sąsiadów routera."""
    labels = labels or {}
    now = time.time() if now is None else now
    info: dict[str, dict[str, Any]] = {}
    by_nwk: dict[int, str] = {}
    if coordinator_ieee:
        info[COORDINATOR_ID] = {
            "id": COORDINATOR_ID, "label": "Koordynator (ten serwer)", "detail": "radio Zigbee łącznika",
            "kind": "border_router", "available": True, "ieee": coordinator_ieee, "nwk": 0, "external": False,
            "node_id": None,
        }
        by_nwk[0] = COORDINATOR_ID
    for snap in devices:
        ieee = str(snap.get("ieee"))
        if ieee == coordinator_ieee:
            continue
        key = f"z{ieee.replace(':', '')}"
        own = labels.get(ieee, {})
        logical = snap.get("logical_type")
        kind = "router" if logical == "Router" else (
            "sleepy" if snap.get("power_source") == "Battery" else "end_device" if logical == "EndDevice" else "unknown"
        )
        info[key] = {
            "id": key, "label": own.get("label") or str(snap.get("model") or ieee), "detail": own.get("detail", ""),
            "kind": kind, "available": bool(snap.get("available")), "ieee": ieee, "nwk": _int(snap.get("nwk")),
            "external": False, "node_id": own.get("node_id"),
        }
        if _int(snap.get("nwk")) is not None:
            by_nwk[int(snap["nwk"])] = key
    by_ieee = {item["ieee"]: key for key, item in info.items()}

    def resolve(ieee: str | None, nwk: int | None, device_type: str | None) -> str:
        key = by_ieee.get(ieee) if ieee else None
        if key is None and nwk is not None:
            key = by_nwk.get(nwk)
        if key is None:
            key = f"x{(ieee or f'{nwk:04x}').replace(':', '')}"
            kind = {"Router": "router", "EndDevice": "end_device", "Coordinator": "border_router"}.get(device_type or "", "unknown")
            info[key] = {
                "id": key, "label": "", "detail": "", "kind": kind if kind != "border_router" else "router",
                "available": True, "ieee": ieee, "nwk": nwk, "external": True, "node_id": None,
            }
            if ieee:
                by_ieee[ieee] = key
            if nwk is not None:
                by_nwk.setdefault(nwk, key)
        return key

    observations: dict[tuple[str, str], dict[str, Any]] = {}
    parent: dict[str, str] = {}
    scanned: set[str] = set()
    for router_ieee, table in neighbors.items():
        key = by_ieee.get(router_ieee)
        if key is None or not info[key]["available"]:
            continue
        scanned.add(key)
        for entry in table:
            other = resolve(entry.get("ieee"), _int(entry.get("nwk")), entry.get("device_type"))
            if other == key:
                continue
            observations[(key, other)] = {"lqi": entry.get("lqi"), "relationship": entry.get("relationship")}
            relation = entry.get("relationship")
            if relation == "Child":
                parent[other] = key
            elif relation == "Parent":
                parent.setdefault(key, other)
    via_route: set[tuple[str, str]] = set()
    for router_ieee, table in routes.items():
        key = by_ieee.get(router_ieee)
        if key is None or not info[key]["available"]:
            continue
        for entry in table:
            hop = _int(entry.get("next_hop"))
            if entry.get("status", "Active") != "Active" or hop is None or hop not in by_nwk:
                continue
            other = by_nwk[hop]
            if other != key and (key, other) not in observations and (other, key) not in observations:
                via_route.add(tuple(sorted((key, other))))  # type: ignore[arg-type]

    links: dict[tuple[str, str], dict[str, Any]] = {}
    for (a, b), obs in observations.items():
        first, second = sorted((a, b))
        link = links.setdefault((first, second), {
            "a": first, "b": second, "quality_ab": None, "quality_ba": None, "lqi_ab": None, "lqi_ba": None,
            "rssi_ab": None, "rssi_ba": None, "age_s": None, "child": False, "via": "neighbor",
        })
        side = "ab" if a == first else "ba"
        link[f"quality_{side}"] = lqi_quality(obs["lqi"])
        link[f"lqi_{side}"] = _int(obs["lqi"])
    for first, second in via_route:
        links.setdefault((first, second), {
            "a": first, "b": second, "quality_ab": None, "quality_ba": None, "lqi_ab": None, "lqi_ba": None,
            "rssi_ab": None, "rssi_ba": None, "age_s": None, "child": False, "via": "route",
        })
    for child, owner in parent.items():
        key = tuple(sorted((child, owner)))
        if key in links:
            links[key]["child"] = True  # type: ignore[index]
    kept = [
        link for link in links.values()
        if link["child"] or link["via"] == "route" or any((link[q] or 0) > 0 for q in ("quality_ab", "quality_ba"))
    ]

    result_nodes = []
    for key, item in info.items():
        kind = item["kind"]
        label = item["label"] or ("Router spoza łącznika" if kind == "router" else "Urządzenie spoza łącznika")
        result_nodes.append({
            "id": key,
            "label": label,
            "detail": item["detail"],
            "kind": kind,
            "role": {"border_router": "coordinator", "router": "router", "end_device": "end_device",
                     "sleepy": "sleepy_end_device"}.get(kind),
            "leader": False,
            "parent": parent.get(key) if kind in ("end_device", "sleepy", "unknown") else None,
            "address": item["ieee"],
            "short_address": None if item["nwk"] is None else f"0x{item['nwk']:04x}",
            "node_id": item["node_id"],
            "available": item["available"],
            "external": item["external"],
            "channel": None,
            "has_tables": key in scanned,
        })
    center = COORDINATOR_ID if COORDINATOR_ID in info else None
    order = {"border_router": 0, "router": 1, "end_device": 2, "sleepy": 2, "unknown": 3}
    result_nodes.sort(key=lambda n: (n["id"] != center, order[n["kind"]], n["external"], n["label"].lower()))
    notes = []
    if len(info) > 1 and not scanned:
        notes.append("Brak tablic sąsiadów - użyj „Odśwież” (skan pyta tylko koordynator i routery).")
    offline = sum(1 for item in info.values() if not item["available"])
    if offline:
        notes.append(f"Niedostępnych urządzeń: {offline} - bez ich łączy (dane byłyby nieaktualne).")
    kinds = {n["id"]: n["kind"] for n in result_nodes}
    return {
        "network": "zigbee",
        "built_at": now,
        "center": center,
        "nodes": result_nodes,
        "links": sorted(kept, key=lambda link: (kinds.get(link["a"]) != "border_router", link["a"], link["b"])),
        "notes": notes,
    }


# --- kopia sieci i przejęcie z Zigbee2MQTT ------------------------------------------------------------

_HEX = re.compile(r"^[0-9a-fA-F]+$")


def check_backup(data: Any) -> dict[str, Any]:
    """Sprawdza kopię sieci w formacie Open Coordinator Backup (`coordinator_backup.json` z Zigbee2MQTT).

    Zwraca podsumowanie bez klucza sieci (kanał, PAN ID, rozszerzony PAN ID, adres koordynatora, liczba
    urządzeń, program, który zapisał kopię). ZigbeeError z opisem przy złym pliku."""
    if not isinstance(data, dict):
        raise ZigbeeError("plik kopii nie jest obiektem JSON")
    meta = data.get("metadata")
    if not isinstance(meta, dict) or meta.get("format") != "zigpy/open-coordinator-backup":
        raise ZigbeeError("to nie jest kopia w formacie Open Coordinator Backup (metadata.format)")
    if meta.get("version") != 1:
        raise ZigbeeError(f"nieobsługiwana wersja formatu kopii: {meta.get('version')!r} (obsługiwana: 1)")
    missing = [k for k in ("coordinator_ieee", "pan_id", "extended_pan_id", "channel", "network_key") if k not in data]
    if missing:
        raise ZigbeeError(f"w kopii brakuje pól: {', '.join(missing)}")
    key = data["network_key"]
    if not isinstance(key, dict) or not isinstance(key.get("key"), str) or len(key["key"]) != 32 or not _HEX.match(key["key"]):
        raise ZigbeeError("klucz sieci w kopii ma zły format (oczekiwano 32 znaków hex)")
    for field_name, length in (("coordinator_ieee", 16), ("pan_id", 4), ("extended_pan_id", 16)):
        value = data[field_name]
        if not isinstance(value, str) or len(value) != length or not _HEX.match(value):
            raise ZigbeeError(f"pole {field_name} w kopii ma zły format")
    channel = data["channel"]
    if isinstance(channel, bool) or not isinstance(channel, int) or channel not in CHANNELS:
        raise ZigbeeError(f"kanał w kopii poza zakresem 11-26: {channel!r}")
    devices = data.get("devices") or []
    if not isinstance(devices, list):
        raise ZigbeeError("lista urządzeń w kopii ma zły format")
    return {
        "channel": channel,
        "pan_id": data["pan_id"].lower(),
        "extended_pan_id": data["extended_pan_id"].lower(),
        "coordinator_ieee": data["coordinator_ieee"].lower(),
        "devices": len(devices),
        "frame_counter": _int(key.get("frame_counter")),
        "source": str(meta.get("source") or "nieznany program"),
        "internal": data.get("stack_specific") is not None,
    }


def z2m_names(text: str) -> dict[str, str]:
    """Nazwy urządzeń z `configuration.yaml` albo `devices.yaml` Zigbee2MQTT: adres IEEE -> friendly_name.

    Czyta tylko sekcję urządzeń (adresy `0x...` z polem `friendly_name`); reszta pliku (hasła brokera,
    klucz sieci) jest pomijana i nigdzie nie trafia."""
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError):
        # Komunikat parsera może zawierać hasła z configuration.yaml.
        raise ZigbeeError("błąd składni YAML w pliku nazw Zigbee2MQTT") from None
    if not isinstance(data, dict):
        raise ZigbeeError("plik Zigbee2MQTT nie jest mapą YAML")
    section = data.get("devices") if isinstance(data.get("devices"), dict) else data
    names: dict[str, str] = {}
    for key, value in section.items():
        if isinstance(key, int) and not isinstance(key, bool) and 0 < key < 1 << 64:
            key = f"0x{key:016x}"  # adres bez cudzysłowów YAML czyta jako liczbę szesnastkową
        if not isinstance(key, str) or not key.lower().startswith("0x") or not isinstance(value, dict):
            continue
        name = value.get("friendly_name")
        hexed = key[2:].lower()
        if isinstance(name, str) and name.strip() and len(hexed) == 16 and _HEX.match(hexed):
            names[":".join(hexed[i:i + 2] for i in range(0, 16, 2))] = name.strip()[:100]
    return names

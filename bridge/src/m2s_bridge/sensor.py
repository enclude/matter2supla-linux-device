# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Czujniki Matter -> kanały SUPLA (kanały `...Parsed` w supla-device).

Typy urządzeń w devices.yaml i ich kanały SUPLA:

  leak     czujnik zalania (BooleanState, typ urządzenia 0x0043)   BinaryParsed
           stan `{"state": 1|0}` - 1 = wykryto wodę
  climate  temperatura i wilgotność (TemperatureMeasurement 0x0402 +   ThermHygroMeterParsed
           RelativeHumidityMeasurement 0x0405, mogą być na osobnych
           endpointach - TIMMERFLOTTE: temperatura na 1, wilgotność na 2)
           stan `{"temperature": °C, "humidity": %}`
  co2      stężenie CO2 (0x040D, ALPSTUGA)                          GeneralPurposeMeasurementParsed
           stan `{"value": ppm}`
  pm25     pył PM2.5 (0x042A, ALPSTUGA)                             GeneralPurposeMeasurementParsed
           stan `{"value": µg/m³}`
  thermo   sama temperatura (0x0402 na węźle bez 0x0405)            ThermometerParsed
           stan `{"temperature": °C}`
  motion   czujnik ruchu (OccupancySensing 0x0406, bit 0)           BinaryParsed (funkcja: ruch)
           stan `{"state": 1|0}` - 1 = wykryto ruch
  contact  czujnik otwarcia (BooleanState, typ urządzenia 0x0015)   BinaryParsed (funkcja: drzwi)
           stan `{"state": 1|0}` - 1 = zamknięte (tak jak w Matter i w SUPLA)
Jednostka stężenia (atrybut MeasurementUnit) jest przeliczana na ppm i µg/m³; inna - niedostępne.

Stan to JSON z dokładnie tymi kluczami, które są zapisane dla urządzenia, albo pusty komunikat,
gdy urządzenie jest niedostępne lub nie podaje któregoś z pomiarów (tak samo jak dla licznika:
supla-device odrzuca cały odczyt, gdy brakuje zmapowanego klucza). Poziom baterii (`battery`,
0-100) dochodzi do stanu tylko wtedy, gdy urządzenie go podaje - decyzja zapada przy dodaniu
kanału i jest zapisana w `measurements`.
"""

from __future__ import annotations

from typing import Any

from . import zigbee_model as zm

BOOLEAN_STATE_CLUSTER = 0x0045
TEMPERATURE_CLUSTER = 0x0402  # MeasuredValue: 0,01 °C, null = brak pomiaru
HUMIDITY_CLUSTER = 0x0405  # MeasuredValue: 0,01 %
CO2_CLUSTER = 0x040D  # CarbonDioxideConcentrationMeasurement
PM25_CLUSTER = 0x042A  # Pm25ConcentrationMeasurement
UNIT_ATTRIBUTE = 0x0008  # MeasurementUnit: 0 ppm, 1 ppb, 2 ppt, 3 mg/m3, 4 ug/m3, 5 ng/m3
AIR_QUALITY_DEVICE_TYPE = 0x002C
POWER_SOURCE_CLUSTER = 0x002F
BATTERY_ATTRIBUTE = 0x000C  # BatPercentRemaining: 0-200, jednostka 0,5 %
LEAK_DEVICE_TYPE = 0x0043  # Water Leak Detector
CONTACT_DEVICE_TYPE = 0x0015  # Contact Sensor
OCCUPANCY_CLUSTER = 0x0406  # OccupancySensing; Occupancy: bit 0 = wykryto obecność

SENSOR_TYPES = ("leak", "climate", "co2", "pm25", "thermo", "motion", "contact")

# jednostka (MeasurementUnit) -> mnożnik do ppm (CO2) albo ug/m3 (PM2.5); brak atrybutu = jednostka docelowa
_TO_PPM = {0: 1.0, 1: 1e-3, 2: 1e-6}
_TO_UGM3 = {3: 1000.0, 4: 1.0, 5: 1e-3}
BATTERY = "battery"


def slot_of(dev_type: str) -> str:
    """Miejsce urządzenia na endpoincie: licznik i czujniki mogą dzielić endpoint z innymi urządzeniami."""
    return dev_type if dev_type == "meter" or dev_type in SENSOR_TYPES else ""


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _device_types(attributes: dict[str, Any], endpoint: int) -> set[int]:
    listed = attributes.get(f"{endpoint}/29/0")
    types: set[int] = set()
    for item in listed if isinstance(listed, list) else []:
        if isinstance(item, dict) and isinstance(item.get("0"), int):
            types.add(item["0"])
    return types


def _endpoints(attributes: dict[str, Any]) -> list[int]:
    return sorted({int(path.split("/")[0]) for path in attributes if path.count("/") == 2})


def slots(attributes: dict[str, Any]) -> list[tuple[str, int]]:
    """Czujniki, które udostępnia węzeł, jako pary (typ, endpoint) - w stałej kolejności."""
    found: list[tuple[str, int]] = []
    for endpoint in _endpoints(attributes):
        if endpoint == 0:
            continue
        flag = attributes.get(f"{endpoint}/{BOOLEAN_STATE_CLUSTER}/0")
        types = _device_types(attributes, endpoint)
        if LEAK_DEVICE_TYPE in types and isinstance(flag, bool):
            found.append(("leak", endpoint))
        elif CONTACT_DEVICE_TYPE in types and isinstance(flag, bool):
            found.append(("contact", endpoint))
        # Znany model IAS może spać przed pierwszym raportem. Sam typ nie daje stanu ruchu.
        known_pir = (
            zm.M_OCCUPANCY_SENSOR in types
            and zm.model_zone_type(attributes) == zm.ZONE_MOTION
        )
        if known_pir or _occupancy(attributes, endpoint) is not None:
            found.append(("motion", endpoint))
    temperature = _first_endpoint(attributes, TEMPERATURE_CLUSTER)
    if temperature is not None:
        # Temperatura z wilgotnością to jeden kanał; sama temperatura - termometr. Kanał SUPLA jest
        # trwały, więc termometr powstaje dopiero, gdy z opisu węzła (Descriptor.ServerList) wynika,
        # że wilgotności na pewno nie ma - a nie tylko, że jej pomiar jeszcze nie dotarł.
        if _first_endpoint(attributes, HUMIDITY_CLUSTER) is not None:
            found.append(("climate", temperature))
        elif _has_no_cluster(attributes, HUMIDITY_CLUSTER):
            found.append(("thermo", temperature))
    for kind, cluster in (("co2", CO2_CLUSTER), ("pm25", PM25_CLUSTER)):
        endpoint = _first_endpoint(attributes, cluster)
        if endpoint is not None:
            found.append((kind, endpoint))
    return found


def _has_no_cluster(attributes: dict[str, Any], cluster: int) -> bool:
    """True, gdy każdy endpoint aplikacyjny ma listę klastrów i żadna nie zawiera `cluster`."""
    endpoints = [e for e in _endpoints(attributes) if e != 0]
    lists = [attributes.get(f"{e}/29/1") for e in endpoints]
    return bool(lists) and all(isinstance(item, list) and cluster not in item for item in lists)


def _occupancy(attributes: dict[str, Any], endpoint: int) -> int | None:
    raw = attributes.get(f"{endpoint}/{OCCUPANCY_CLUSTER}/0")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw & 1


def _first_endpoint(attributes: dict[str, Any], cluster: int) -> int | None:
    for endpoint in _endpoints(attributes):
        if endpoint != 0 and f"{endpoint}/{cluster}/0" in attributes:
            return endpoint
    return None


def humidity_endpoint(attributes: dict[str, Any], endpoint: int) -> int | None:
    """Endpoint z wilgotnością dla czujnika `climate` o temperaturze na `endpoint`."""
    if f"{endpoint}/{HUMIDITY_CLUSTER}/0" in attributes:
        return endpoint
    return _first_endpoint(attributes, HUMIDITY_CLUSTER)


def is_sensor_endpoint(attributes: dict[str, Any], endpoint: int) -> bool:
    """Endpoint czujnika - także wtedy, gdy ma klaster OnOff (np. dioda ALPSTUGA), więc nie jest gniazdkiem."""
    return AIR_QUALITY_DEVICE_TYPE in _device_types(attributes, endpoint) or any(
        e == endpoint for _, e in slots(attributes)
    )


def battery_percent(attributes: dict[str, Any]) -> int | None:
    """Poziom baterii węzła w procentach (PowerSource z dowolnego endpointu) albo None."""
    for endpoint in _endpoints(attributes):
        raw = _number(attributes.get(f"{endpoint}/{POWER_SOURCE_CLUSTER}/{BATTERY_ATTRIBUTE}"))
        if raw is not None:
            return max(0, min(100, round(raw / 2)))
    return None


def detect(attributes: dict[str, Any], dev_type: str, endpoint: int) -> tuple[str, ...]:
    """Pomiary dodatkowe urządzenia (dziś tylko bateria) - do zapisania przy tworzeniu kanału."""
    return (BATTERY,) if battery_percent(attributes) is not None else ()


def _main_values(attributes: dict[str, Any], dev_type: str, endpoint: int) -> dict[str, float | int] | None:
    if dev_type in ("leak", "contact"):
        flag = attributes.get(f"{endpoint}/{BOOLEAN_STATE_CLUSTER}/0")
        return {"state": int(flag)} if isinstance(flag, bool) else None
    if dev_type == "motion":
        occupied = _occupancy(attributes, endpoint)
        return {"state": occupied} if occupied is not None else None
    if dev_type == "thermo":
        temperature = _number(attributes.get(f"{endpoint}/{TEMPERATURE_CLUSTER}/0"))
        if temperature is None or not -10000 <= temperature <= 20000:
            return None
        return {"temperature": round(temperature / 100, 2)}
    if dev_type == "climate":
        humidity_at = humidity_endpoint(attributes, endpoint)
        temperature = _number(attributes.get(f"{endpoint}/{TEMPERATURE_CLUSTER}/0"))
        humidity = _number(attributes.get(f"{humidity_at}/{HUMIDITY_CLUSTER}/0")) if humidity_at is not None else None
        if temperature is None or humidity is None or not -10000 <= temperature <= 20000 or not 0 <= humidity <= 10000:
            return None
        return {"temperature": round(temperature / 100, 2), "humidity": round(humidity / 100, 2)}
    if dev_type in ("co2", "pm25"):
        cluster, factors = (CO2_CLUSTER, _TO_PPM) if dev_type == "co2" else (PM25_CLUSTER, _TO_UGM3)
        raw = _number(attributes.get(f"{endpoint}/{cluster}/0"))
        unit = attributes.get(f"{endpoint}/{cluster}/{UNIT_ATTRIBUTE}", 0 if dev_type == "co2" else 4)
        factor = factors.get(unit) if isinstance(unit, int) and not isinstance(unit, bool) else None
        if raw is None or factor is None or raw < 0:
            return None
        return {"value": round(raw * factor, 1)}
    return None


def values(
    attributes: dict[str, Any], dev_type: str, endpoint: int, measurements: tuple[str, ...]
) -> dict[str, float | int] | None:
    """Komplet wartości czujnika albo None, gdy brakuje któregokolwiek."""
    result = _main_values(attributes, dev_type, endpoint)
    if result is None:
        return None
    if BATTERY in measurements:
        level = battery_percent(attributes)
        if level is None:
            return None
        result[BATTERY] = level
    return result

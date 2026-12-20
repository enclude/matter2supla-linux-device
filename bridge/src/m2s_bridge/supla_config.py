# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Generator supla-device.yaml z pliku mapowania urządzeń.

Kanały SUPLA są trwałe: serwer rozpoznaje kanał po numerze, więc pod numerem nie wolno zmienić typu.
Nowy kanał dostaje zawsze kolejny numer (najwyższy użyty + 1), także po numerach usuniętych.
Generator zapisuje obok pliku wynikowego blokadę kanałów `channels.lock.json` i odmawia wygenerowania
konfiguracji, która złamałaby te zasady.

Usuwanie kanału (od wersji z rozszerzeniem supla-device `m2s_device`): bramka zgłasza serwerowi flagi
ALWAYS_ALLOW_CHANNEL_DELETION i BLOCK_ADDING_CHANNELS_AFTER_DELETION, więc każdy kanał da się usunąć
w SUPLA Cloud. Po usunięciu serwer odrzuca rejestrację z raportem kanałów, łącznik (supla_status.py)
sprawdza raport i wycofuje numer (`retire_channels`) - urządzenie zostaje sparowane, ale bez kanału.
Wycofany numer nie wraca: nowy kanał dostaje następny numer. Można też zacząć od panelu: łącznik
wycofuje numer, a serwer do czasu usunięcia kanału w Cloud odrzuca rejestrację („Konflikt” przy tym
kanale w Cloud, przycisk „Usuń”). Nie trzeba już usuwać całego urządzenia z Cloud.

Blokada (format 2, wcześniejszy plik z samym `channels` wczytuje się bez zmian):
- `channels` - kanały aktywne `{numer: {type, name}}` (ten sam kształt co w formacie 1),
- `retired` - numery wycofane `{numer: {type, name, time, reason}}`, `reason`: `cloud` albo `panel`,
- `registered` - numery, które serwer przyjął co najmniej raz (z pliku supla-status.json),
- `registered_for` - skrót serwera i GUID, dla których zebrano `registered` (pole `identity` z plików
  rozszerzenia m2s_device); po zmianie serwera albo tożsamości `registered` wraca do `new` - inny serwer
  nie przyjął tych kanałów, więc ich brak w jego raporcie nie znaczy, że ktoś je usunął,
- `new` - numery dopisane przez ten format i jeszcze nieprzyjęte (numery spoza obu list: stan
  nieznany, np. po przejściu z formatu 1),
- `hold_new` - po usunięciu kanału serwer blokuje dopisywanie kanałów do pierwszej udanej rejestracji,
  więc do tego czasu kanały z `new` nie trafiają do pliku supla-device,
- `awaiting_cloud` - numery wycofane z panelu, które trzeba jeszcze usunąć w SUPLA Cloud,
- `channel_deletion` - domyślne wysyłanie flag usuwania, gdy `M2S_CHANNEL_DELETION` nie jest ustawione:
  `false` dla instalacji sprzed flag (blokada w formacie 1 albo z importu bramki ESP - urządzenie było
  już zarejestrowane bez nich, a serwer nie pozwala ich cofnąć), brak pola = włączone.
- `subdevices` - opisy i zarezerwowane identyfikatory podurządzeń SUPLA. Kanał podurządzenia ma
  `subdevice_id` oraz opcjonalne `identify` w `channels`. Brak identyfikatora przy zastanym kanale
  pozostawia go samodzielnym.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from . import dtsu, subdevices
from .config import GROUP_TYPES, MAX_SUPLA_CHANNEL, MIDEA_EXPIRE_SEC, MIDEA_TYPES, VIRTUAL_TYPES, Config, Device
from .topics import command_topic, position_topic, set_topic, state_topic

LOCK_FILE_NAME = "channels.lock.json"
LOCK_VERSION = 2
# Flagi usuwania kanałów w SUPLA Cloud (rozszerzenie supla-device m2s_device): `M2S_CHANNEL_DELETION=on|off`;
# puste = domyślne instalacji (`channel_deletion` w blokadzie: nowe instalacje - włączone, sprzed flag -
# wyłączone). Serwer pamięta raz przyjęte flagi na zawsze - wyłączenie nie cofa ich w Cloud.
CHANNEL_DELETION_ENV = "M2S_CHANNEL_DELETION"
STATE_FILES_PATH = "/var/lib/supla-device"

# typ urządzenia w devices.yaml -> typ kanału supla-device
# Grupa świateł to dla SUPLA zwykłe światło: ten sam typ kanału i format tematów.
SUPLA_TYPES = {
    "onoff": "CustomRelay",
    "light_cct": "MatterLight",
    "light_rgb": "MatterRgbLight",
    # Światło z samą jasnością (typ urządzenia Dimmable Light): ten sam kanał co ściemniacz wirtualny.
    "light_dimmer": "MatterDimmer",
    "light_dimmer_group": "MatterDimmer",
    "meter": "MatterMeter",
    dtsu.METER_TYPE: "DtsuMeter",
    "midea_ac": "MideaThermostat",
    "midea_temp": "MideaThermometer",
    "light_group": "MatterLight",
    "light_rgb_group": "MatterRgbLight",
    "leak": "BinaryParsed",
    "climate": "ThermHygroMeterParsed",
    "co2": "GeneralPurposeMeasurementParsed",
    "pm25": "GeneralPurposeMeasurementParsed",
    "thermo": "ThermometerParsed",
    "motion": "BinaryParsed",
    "contact": "BinaryParsed",
    "cover": "MatterCover",
    "cover_relays": "MatterRelayCover",
    # Kanały wirtualne (virtual.py): te same typy kanałów SUPLA co w wersji ESP - przełącznik to kanał
    # przekaźnika (CustomRelay rejestruje się jak VirtualRelay z ESP), ściemniacz to MatterDimmer
    # (extensions/matter_light, typ SUPLA_CHANNELTYPE_DIMMER), żarówki jak prawdziwe światła.
    "virtual_switch": "CustomRelay",
    "virtual_dimmer": "MatterDimmer",
    "virtual_cct": "MatterLight",
    "virtual_rgb": "MatterRgbLight",
}
LIGHT_TYPES = ("light_cct", "light_rgb", "light_dimmer", *GROUP_TYPES, "virtual_dimmer", "virtual_cct", "virtual_rgb")

# Nazwy typów z YAML oznaczające ten sam typ kanału po stronie serwera SUPLA - przejście
# między nimi nie narusza trwałości kanałów (MatterMeter to jednofazowy ElectricityMeterParsed).
_SAME_SUPLA_TYPE = {"ElectricityMeterParsed": "MatterMeter"}

# pomiar licznika (klucz w komunikacie stanu) -> parametr fazy w ElectricityMeterParsed.
# Jednostki po stronie SUPLA: V, A, W, kWh; częstotliwość (Hz) jest parametrem całego kanału.
METER_PHASE_PARAMETERS = {
    "voltage": "voltage",
    "current": "current",
    "power": "power_active",
    "energy": "fwd_act_energy",
}

# Ściemniacz z regulacją bieli (DIMMER_CCT) istnieje od wersji 28 protokołu SUPLA.
PROTO_WITH_CCT = 28


class ChannelConflictError(ValueError):
    """Zmiana złamałaby trwałość kanałów SUPLA."""


def _extension_channel(config: Config, dev: Device) -> dict[str, Any]:
    """Kanał rozszerzenia odbierający stan wprost z MQTT."""
    prefix = config.mqtt.topic_prefix
    channel: dict[str, Any] = {
        "type": SUPLA_TYPES[dev.type],
        "name": dev.name,
        "channel_number": dev.supla_channel,
    }
    if dev.caption:
        channel["initial_caption"] = dev.caption
    channel["state_topic"] = state_topic(prefix, dev)
    if dev.type != "midea_temp":
        channel["set_topic"] = set_topic(prefix, dev)
    if dev.type in MIDEA_TYPES:
        channel["expiration_time_sec"] = MIDEA_EXPIRE_SEC
        return channel
    if dev.type == "cover_relays":
        # MatterRelayCover (extensions/matter_relay_cover): polecenia z panelu i raport pozycji.
        channel["command_topic"] = command_topic(prefix, dev)
        channel["position_topic"] = position_topic(prefix, dev)
    channel["expiration_time_sec"] = config.state_expiration_sec
    return channel


def _meter_channel(config: Config, dev: Device) -> dict[str, Any]:
    """Licznik jednofazowy: wszystkie pomiary w `phase_1`, stan to jeden dokument JSON.

    supla-device unieważnia odczyt, gdy brakuje któregoś zmapowanego klucza albo stan wygasł,
    więc mapowane są dokładnie te pomiary, które łącznik publikuje dla tego urządzenia.
    """
    if not dev.measurements:
        raise ValueError(f"{dev.name}: licznik bez listy pomiarów (`measurements`)")
    source: dict[str, Any] = {"type": "MQTT", "state_topic": state_topic(config.mqtt.topic_prefix, dev)}
    if config.state_expiration_sec:
        source["expiration_time_sec"] = config.state_expiration_sec
    channel: dict[str, Any] = {
        "type": SUPLA_TYPES[dev.type],
        "name": dev.name,
        "channel_number": dev.supla_channel,
    }
    if dev.caption:
        channel["initial_caption"] = dev.caption
    channel["source"] = source
    channel["parser"] = {"type": "Json", "refresh_time_ms": 1000}
    if "frequency" in dev.measurements:
        channel["frequency"] = "frequency"
    channel["phase_1"] = [
        {parameter: key} for key, parameter in METER_PHASE_PARAMETERS.items() if key in dev.measurements
    ]
    return channel


# Klucze komunikatu stanu czujnika -> parametry kanału ...Parsed (typ kanału wynika z SUPLA_TYPES).
SENSOR_PARAMETERS = {
    "leak": {"state": "state"},
    "climate": {"temperature": "temperature", "humidity": "humidity", "multiplier_temp": 1, "multiplier_humi": 1},
    # Jednostka i dokładność to wartości domyślne dla nowego kanału (w SUPLA Cloud można je zmienić).
    "co2": {"value": "value", "default_unit_after_value": "ppm", "default_value_precision": 0},
    "pm25": {"value": "value", "default_unit_after_value": "µg/m³", "default_value_precision": 1},
    "thermo": {"temperature": "temperature", "multiplier": 1},
    # Funkcja domyślna nowego kanału (w SUPLA Cloud można ją zmienić, np. drzwi na okno).
    "motion": {"state": "state", "default_function": "motion"},
    "contact": {"state": "state", "default_function": "opening_door"},
}


def _sensor_channel(config: Config, dev: Device) -> dict[str, Any]:
    """Czujnik: kanał ...Parsed czytający stan JSON z brokera (jak licznik energii)."""
    source: dict[str, Any] = {"type": "MQTT", "state_topic": state_topic(config.mqtt.topic_prefix, dev)}
    if config.state_expiration_sec:
        source["expiration_time_sec"] = config.state_expiration_sec
    channel: dict[str, Any] = {
        "type": SUPLA_TYPES[dev.type],
        "name": dev.name,
        "channel_number": dev.supla_channel,
    }
    if dev.caption:
        channel["initial_caption"] = dev.caption
    channel["source"] = source
    channel["parser"] = {"type": "Json", "refresh_time_ms": 1000}
    channel.update(SENSOR_PARAMETERS[dev.type])
    if "battery" in dev.measurements:
        channel["battery_level"] = "battery"
        channel["multiplier_battery_level"] = 1
    return channel


def _channel(config: Config, dev: Device) -> dict[str, Any]:
    if dev.type == dtsu.METER_TYPE:
        channel = {
            "type": SUPLA_TYPES[dev.type], "name": dev.name, "channel_number": dev.supla_channel,
            "source": {"type": "MQTT", "state_topic": state_topic(config.mqtt.topic_prefix, dev),
                       "expiration_time_sec": dtsu.EXPIRE_SEC},
        }
        if dev.caption:
            channel["initial_caption"] = dev.caption
        return channel
    if dev.type in SENSOR_PARAMETERS:
        return _sensor_channel(config, dev)
    if dev.type in LIGHT_TYPES or dev.type in ("cover", "cover_relays", *MIDEA_TYPES):
        # Roleta ma ten sam kształt kanału co światło. Nie wymaga protokołu 28 (wystarcza domyślny).
        return _extension_channel(config, dev)
    if dev.type == "meter":
        return _meter_channel(config, dev)
    prefix = config.mqtt.topic_prefix
    source: dict[str, Any] = {"type": "MQTT", "state_topic": state_topic(prefix, dev)}
    if config.state_expiration_sec:
        source["expiration_time_sec"] = config.state_expiration_sec
    channel: dict[str, Any] = {
        "type": SUPLA_TYPES[dev.type],
        "name": dev.name,
        "channel_number": dev.supla_channel,
    }
    if dev.caption:
        channel["initial_caption"] = dev.caption
    channel.update(
        {
            "state": "state",
            "offline_on_invalid_state": True,
            "turn_on_payload": "ON",
            "turn_off_payload": "OFF",
            "source": source,
            "parser": {"type": "Json", "refresh_time_ms": 1000},
            # supla-device przekazuje `qos` wprost jako flagi biblioteki MQTT-C: 1 oznacza tam
            # "retain" (z QoS 0), a dopiero 2 daje QoS 1. Zachowane polecenie wracałoby po
            # restarcie łącznika, więc używamy 2.
            "output": {"type": "MQTT", "control_topic": set_topic(prefix, dev), "qos": 2},
            "payload": {"type": "Simple"},
        }
    )
    return channel


def _ordered(config: Config) -> list[Device]:
    """Urządzenia z kanałem SUPLA rosnąco po numerze. Przerwy w numeracji są dozwolone (numery usunięte
    z SUPLA zostają wolne), powtórzony numer nie."""
    devices = sorted((d for d in config.devices if d.supla_channel >= 0), key=lambda d: d.supla_channel)
    numbers = [d.supla_channel for d in devices]
    if len(set(numbers)) != len(numbers):
        raise ChannelConflictError(f"numery supla_channel powtarzają się: {numbers}")
    if numbers and numbers[-1] > MAX_SUPLA_CHANNEL:
        raise ChannelConflictError(f"numer kanału SUPLA ponad {MAX_SUPLA_CHANNEL}: {numbers[-1]}")
    return devices


def channel_deletion_enabled(env: dict[str, str] | None = None, default: bool | None = None) -> bool:
    """Wartość z `M2S_CHANNEL_DELETION`; puste albo `auto` - `default` (z blokady kanałów), bez niego włączone."""
    value = (os.environ if env is None else env).get(CHANNEL_DELETION_ENV, "").strip().lower()
    if value in ("", "auto"):
        return True if default is None else default
    return value not in ("0", "off", "no", "false", "nie")


def build_supla_config(
    config: Config,
    server: str,
    mail: str,
    device_name: str = "Matter2Supla",
    exclude: Iterable[int] = (),
    channel_deletion: bool | None = None,
    *,
    lock: ChannelLock | None = None,
) -> dict[str, Any]:
    """Dokument supla-device.yaml. `exclude` - numery pominięte w tym pliku (kanały wstrzymane do
    pierwszej udanej rejestracji, patrz `hold_new` w blokadzie)."""
    if not mail:
        raise ValueError("wymagany SUPLA_MAIL (SUPLA_SERVER można pozostawić pusty dla SUPLA Cloud)")
    skipped = set(exclude)
    ordered = _ordered(config)
    if lock is not None:
        _check_subdevice_channels(ordered, lock)
    devices = [d for d in ordered if d.supla_channel not in skipped]
    if not devices:
        raise ValueError("brak urządzeń w konfiguracji - nie ma czego generować")
    mqtt: dict[str, Any] = {
        "host": config.mqtt.host,
        "port": config.mqtt.port,
        "client_name": "m2s-supla-device",
        "use_ssl": False,
    }
    if config.mqtt.username:
        mqtt["username"] = config.mqtt.username
    if config.mqtt.password:
        mqtt["password"] = config.mqtt.password
    # Pusta wartość zleca natywne autodiscover w supla-device. Nie pomijaj klucza.
    supla: dict[str, Any] = {"server": server, "mail": mail}
    if any(dev.type in LIGHT_TYPES for dev in devices):
        supla["proto"] = PROTO_WITH_CCT
    if channel_deletion is None:
        channel_deletion = channel_deletion_enabled()
    m2s: dict[str, Any] = {"channel_deletion": bool(channel_deletion)}
    grouped, captions = subdevices.render(devices, lock) if lock is not None else ([], {})
    if grouped:
        m2s["subdevices"] = grouped
    # Tylko jednoznaczne pary z tej samej rejestracji, bez zgadywania po kolejności kanałów.
    pairs: dict[int, dict[str, list[int]]] = {}
    for dev in ordered:
        if dev.has_node and dev.type in ("onoff", "meter"):
            pairs.setdefault(dev.node_id, {"onoff": [], "meter": []})[dev.type].append(dev.supla_channel)
    links = [{"relay": pair["onoff"][0], "meter": pair["meter"][0]} for pair in pairs.values()
             if len(pair["onoff"]) == len(pair["meter"]) == 1
             and pair["onoff"][0] not in skipped and pair["meter"][0] not in skipped]
    if links:
        m2s["meter_links"] = links
    thermometers = {d.midea_id: d.supla_channel for d in devices if d.type == "midea_temp"}
    channels = []
    for dev in devices:
        channel = _channel(config, dev)
        if dev.type == "midea_ac" and dev.midea_id in thermometers:
            channel["thermometer_channel"] = thermometers[dev.midea_id]
        if dev.supla_channel in captions:
            channel["initial_caption"] = captions[dev.supla_channel]
        channels.append(channel)
    return {
        "name": device_name,
        "state_files_path": STATE_FILES_PATH,
        "supla": supla,
        # Opcja rozszerzenia m2s_device (pozostałe części supla-device jej nie czytają).
        "m2s": m2s,
        "mqtt": mqtt,
        "channels": channels,
    }


def lock_entries(config: Config) -> dict[str, dict[str, str]]:
    return {
        str(dev.supla_channel): {"type": SUPLA_TYPES[dev.type], "name": dev.name}
        for dev in _ordered(config)
    }


@dataclasses.dataclass
class ChannelLock:
    """Blokada kanałów (opis formatu w docstringu modułu). Klucze słowników to numery jako int."""

    channels: dict[int, dict[str, Any]] = dataclasses.field(default_factory=dict)
    retired: dict[int, dict[str, Any]] = dataclasses.field(default_factory=dict)
    registered: set[int] = dataclasses.field(default_factory=set)
    new: set[int] = dataclasses.field(default_factory=set)
    hold_new: bool = False
    awaiting_cloud: set[int] = dataclasses.field(default_factory=set)
    channel_deletion: bool | None = None
    registered_for: str | None = None
    subdevices: dict[int, dict[str, str]] = dataclasses.field(default_factory=dict)

    @property
    def held(self) -> set[int]:
        """Numery pomijane w pliku supla-device do pierwszej udanej rejestracji. Gdy wszystkie kanały są
        nowe, nic nie czeka (supla-device nie zarejestruje się bez kanałów, a serwer i tak nie ma żadnego)."""
        if not self.hold_new:
            return set()
        held = {n for n in self.new if n in self.channels}
        return held if held != set(self.channels) else set()

    def used_numbers(self) -> set[int]:
        return set(self.channels) | set(self.retired)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": LOCK_VERSION,
            "channels": {str(n): self.channels[n] for n in sorted(self.channels)},
            "retired": {str(n): self.retired[n] for n in sorted(self.retired)},
            "registered": sorted(self.registered),
            "new": sorted(self.new),
            "hold_new": self.hold_new,
            "awaiting_cloud": sorted(self.awaiting_cloud),
            **({} if self.channel_deletion is None else {"channel_deletion": self.channel_deletion}),
            **({} if self.registered_for is None else {"registered_for": self.registered_for}),
            **({"subdevices": self.subdevices} if self.subdevices else {}),
        }


def _number(value: Any, where: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: numer kanału {value!r} nie jest liczbą") from None
    if isinstance(value, bool) or not 0 <= number <= MAX_SUPLA_CHANNEL or str(value).strip() != str(number):
        raise ValueError(f"{where}: niepoprawny numer kanału {value!r}")
    return number


def _entries(raw: Any, where: str) -> dict[int, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise ValueError(f"pole {where} nie jest słownikiem")
    result: dict[int, dict[str, Any]] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
            raise ValueError(f"{where}.{key}: brak typu kanału")
        result[_number(key, where)] = dict(entry)
    return result


def _numbers(raw: Any, where: str) -> set[int]:
    if raw is None:
        return set()
    if not isinstance(raw, list):
        raise ValueError(f"pole {where} nie jest listą")
    return {_number(item, where) for item in raw}


IDENTITY_RE = re.compile(r"[0-9a-f]{16}")


def _identity(raw: Any) -> str | None:
    """Skrót serwera i GUID (16 znaków szesnastkowych) albo None; inna wartość to brak skrótu."""
    return raw if isinstance(raw, str) and IDENTITY_RE.fullmatch(raw) else None


def parse_lock(data: Any) -> ChannelLock:
    """Blokada z JSON; format 1 (sam `channels`) wczytuje się bez zmian. ValueError przy błędzie."""
    if not isinstance(data, dict):
        raise ValueError("blokada nie jest obiektem JSON")
    lock = ChannelLock(
        channels=_entries(data.get("channels", {}), "channels"),
        retired=_entries(data.get("retired", {}), "retired"),
        registered=_numbers(data.get("registered"), "registered"),
        new=_numbers(data.get("new"), "new"),
        hold_new=data.get("hold_new") is True,
        awaiting_cloud=_numbers(data.get("awaiting_cloud"), "awaiting_cloud"),
        # Format 1 (bez `version`) to instalacja sprzed flag usuwania kanałów: urządzenie jest już w SUPLA
        # zarejestrowane bez nich, więc domyślnie zostaje bez nich (włączenie: M2S_CHANNEL_DELETION=on).
        channel_deletion=(data["channel_deletion"] if isinstance(data.get("channel_deletion"), bool)
                          else (False if "version" not in data and data.get("channels") else None)),
        registered_for=_identity(data.get("registered_for")),
    )
    saved = data.get("subdevices", {})
    if not isinstance(saved, dict):
        raise ValueError("pole subdevices nie jest słownikiem")
    for key, entry in saved.items():
        if (not str(key).isascii() or not str(key).isdecimal() or not 1 <= int(key) <= subdevices.MAX_ID
                or not isinstance(entry, dict) or not all(isinstance(value, str) for value in entry.values())):
            raise ValueError("nieprawidłowy opis podurządzenia")
        lock.subdevices[int(key)] = entry
    for entry in lock.channels.values():
        if "subdevice_id" in entry:
            identifier = entry["subdevice_id"]
            if type(identifier) is not int or identifier not in lock.subdevices:
                raise ValueError("kanał odwołuje się do nieznanego podurządzenia")
    both = set(lock.channels) & set(lock.retired)
    if both:
        raise ValueError(f"numery jednocześnie aktywne i wycofane: {sorted(both)}")
    return lock


def lock_path_for(output: str | Path) -> Path:
    return Path(output).parent / LOCK_FILE_NAME


def load_lock(output: str | Path) -> ChannelLock | None:
    """Blokada obok pliku SUPLA; None, gdy jej nie ma. Nieczytelna blokada to ChannelConflictError
    (nie wiadomo, czy zmiana jest bezpieczna)."""
    path = lock_path_for(output)
    if not path.exists():
        return None
    try:
        return parse_lock(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as err:
        raise ChannelConflictError(f"nie można odczytać {path.name} ({err}) - zmiana kanałów wstrzymana") from err


def save_lock(output: str | Path, lock: ChannelLock) -> None:
    _write_if_changed(lock_path_for(output), json.dumps(lock.to_json(), indent=2, ensure_ascii=False) + "\n")


def check_lock(config: Config, locked: dict[str, dict[str, str]], retired: Iterable[int] = ()) -> None:
    """`locked` - aktywne kanały z blokady (klucze tekstowe jak w pliku), `retired` - numery wycofane."""
    current = lock_entries(config)
    problems: list[str] = []
    for number, old in sorted(locked.items(), key=lambda kv: int(kv[0])):
        new = current.get(str(number))
        if new is None:
            problems.append(f"kanał {number} ({old.get('name')}) został usunięty")
        elif new["type"] != _SAME_SUPLA_TYPE.get(old.get("type"), old.get("type")):
            problems.append(f"kanał {number} zmienił typ z {old.get('type')} na {new['type']}")
    for number in sorted(set(retired)):
        if str(number) in current:
            problems.append(
                f"numer {number} jest wycofany (kanał usunięty z SUPLA) - nie wolno go użyć ponownie, "
                f"kanał „{current[str(number)]['name']}” potrzebuje nowego numeru"
            )
    if problems:
        raise ChannelConflictError(
            "zmiana złamałaby trwałość kanałów SUPLA (skutek: „Channel conflict” - bramka offline "
            "w SUPLA):\n  - "
            + "\n  - ".join(problems)
            + "\nNowe kanały dostają kolejne numery. Kanał usuwa się w SUPLA Cloud albo w panelu "
            "(Kanały, „Usuń kanał z SUPLA”) - wtedy łącznik sam wycofa jego numer."
        )


def check_lock_file(config: Config, output: str | Path) -> None:
    """Kontrola konfiguracji z blokadą kanałów obok pliku SUPLA (przed zapisem devices.yaml).
    Przy braku blokady sprawdza istniejący plik SUPLA."""
    lock = load_lock(output)
    if lock is None:
        existing, _ = _existing_config(Path(output))
        check_lock(config, {str(n): entry for n, entry in existing.items()})
        return
    check_lock(config, {str(n): e for n, e in lock.channels.items()}, lock.retired)
    _check_subdevice_channels(_ordered(config), lock)


def _check_subdevice_channels(devices: Iterable[Device], lock: ChannelLock) -> None:
    for dev in devices:
        entry = lock.channels.get(dev.supla_channel, {})
        if "subdevice_id" in entry and (dev.type in GROUP_TYPES or dev.type in VIRTUAL_TYPES):
            raise ChannelConflictError(
                f"kanał {dev.supla_channel} należy do podurządzenia SUPLA. "
                "Utwórz osobną grupę albo osobny kanał wirtualny."
            )


def next_channel_number(config: Config, output: str | Path | None, devices: Iterable[Device] | None = None) -> int:
    """Numer dla nowego kanału: najwyższy użyty (także wycofany) + 1. Wycofanych numerów nie używamy
    ponownie. ChannelConflictError po wyczerpaniu zakresu 0-127."""
    used = {d.supla_channel for d in (config.devices if devices is None else devices) if d.supla_channel >= 0}
    lock = load_lock(output) if output is not None else None
    if lock is not None:
        used |= lock.used_numbers()
    number = max(used, default=-1) + 1
    if number > MAX_SUPLA_CHANNEL:
        raise ChannelConflictError(
            f"wyczerpano numery kanałów SUPLA (0-{MAX_SUPLA_CHANNEL}); numery kanałów usuniętych z SUPLA "
            "nie są używane ponownie"
        )
    return number


def write_supla_config(
    config: Config, output: str | Path, server: str, mail: str, force: bool = False,
    *,
    nodes: Mapping[int, dict[str, Any]] | None = None,
    can_identify: Callable[[Device], bool] | None = None,
) -> Path:
    output = Path(output)
    old = load_lock(output) if not force else _load_lock_lenient(output)
    if old is not None and not force:
        check_lock(config, {str(n): e for n, e in old.channels.items()}, old.retired)
    lock = _next_lock(config, old, force)
    if old is not None:
        existing_numbers = old.used_numbers()
    else:
        existing, lock.channel_deletion = _existing_config(output)
        if not force:
            check_lock(config, {str(n): entry for n, entry in existing.items()})
        existing_numbers = set(existing)
    subdevices.update(config, _ordered(config), lock, existing_numbers, nodes or {}, can_identify)
    document = build_supla_config(config, server, mail, exclude=lock.held,
                                  channel_deletion=channel_deletion_enabled(default=lock.channel_deletion), lock=lock)
    output.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Plik wygenerowany przez `m2s-bridge gen-supla-config` z devices.yaml - nie edytuj ręcznie.\n"
        "# Zawiera e-mail konta SUPLA: nie umieszczaj go w repozytorium.\n"
    )
    yaml_text = header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    # Utrwal przypisania przed opublikowaniem konfiguracji używanej do rejestracji.
    save_lock(output, lock)
    _write_if_changed(output, yaml_text)
    return output


def _existing_config(output: Path) -> tuple[dict[int, dict[str, Any]], bool | None]:
    """Zastana konfiguracja bez blokady: zachowaj samodzielne kanały i ustawienie flag usuwania."""
    if not output.exists():
        return {}, None
    try:
        previous = yaml.safe_load(output.read_text(encoding="utf-8"))
    except yaml.YAMLError as err:
        raise ChannelConflictError(
            "nie można odczytać istniejącej konfiguracji SUPLA bez blokady. Przywróć pasującą kopię "
            f"{LOCK_FILE_NAME}"
        ) from err
    if not isinstance(previous, dict):
        raise ChannelConflictError("istniejąca konfiguracja SUPLA bez blokady nie jest mapą YAML")
    m2s = previous.get("m2s", {})
    if not isinstance(m2s, dict):
        raise ChannelConflictError("nieprawidłowa sekcja m2s w istniejącej konfiguracji SUPLA bez blokady")
    if "subdevices" in m2s:
        raise ChannelConflictError(
            "istniejąca konfiguracja SUPLA zawiera podurządzenia. Przywróć pasującą kopię "
            f"{LOCK_FILE_NAME}, aby zachować ich identyfikatory"
        )
    channel_deletion = m2s.get("channel_deletion", False)
    if not isinstance(channel_deletion, bool):
        raise ChannelConflictError("nieprawidłowe ustawienie flag usuwania kanałów w konfiguracji SUPLA")
    channels = previous.get("channels")
    if not isinstance(channels, list):
        raise ChannelConflictError("nieprawidłowa lista kanałów w istniejącej konfiguracji SUPLA bez blokady")
    entries = {}
    for index, entry in enumerate(channels):
        if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
            raise ChannelConflictError("brak typu kanału w istniejącej konfiguracji SUPLA bez blokady")
        try:
            number = _number(entry.get("channel_number", index), "konfiguracja SUPLA")
        except ValueError as err:
            raise ChannelConflictError(str(err)) from err
        if number in entries:
            raise ChannelConflictError(f"numer {number} powtarza się w istniejącej konfiguracji SUPLA bez blokady")
        entries[number] = entry
    return entries, channel_deletion


def _load_lock_lenient(output: Path) -> ChannelLock | None:
    try:
        return load_lock(output)
    except ChannelConflictError:
        return None


def _next_lock(config: Config, old: ChannelLock | None, force: bool) -> ChannelLock:
    active = {int(n): e for n, e in lock_entries(config).items()}
    if old is None:
        return ChannelLock(channels=active, new=set(active))
    for number in set(active) & set(old.channels):
        for key in ("subdevice_id", "identify"):
            if key in old.channels[number]:
                active[number][key] = old.channels[number][key]
    if force:
        # Świadome nadpisanie (np. po usunięciu całego urządzenia z SUPLA Cloud): kanały z pliku są
        # dla serwera nowe; wycofane numery dalej nie wracają, chyba że plik ich znowu używa.
        retired = {n: e for n, e in old.retired.items() if n not in active}
        return ChannelLock(channels=active, retired=retired, new=set(active), subdevices=old.subdevices)
    added = set(active) - set(old.channels)
    return ChannelLock(
        channels=active,
        retired=dict(old.retired),
        registered=set(old.registered),
        new=(old.new & set(active)) | added,
        hold_new=old.hold_new,
        awaiting_cloud=set(old.awaiting_cloud),
        channel_deletion=old.channel_deletion,
        registered_for=old.registered_for,
        subdevices=old.subdevices,
    )


def retire_channels(output: str | Path, numbers: Iterable[int], reason: str, now: float | None = None) -> str | None:
    """Wycofuje aktywne numery w blokadzie (przed zapisem devices.yaml bez tych kanałów). Zwraca
    poprzednią treść pliku blokady (do wycofania zmiany przy błędzie) albo None, gdy pliku nie było."""
    if reason not in ("cloud", "panel"):
        raise ValueError(f"nieznany powód wycofania: {reason}")
    path = lock_path_for(output)
    previous = path.read_text(encoding="utf-8") if path.exists() else None
    lock = load_lock(output) or ChannelLock()
    when = int(time.time() if now is None else now)
    for number in sorted(set(numbers)):
        entry = lock.channels.pop(number, None)
        if entry is None:
            if number in lock.retired:
                continue
            raise ChannelConflictError(f"kanał {number} nie jest aktywny w blokadzie kanałów")
        lock.retired[number] = {"type": entry["type"], "name": entry.get("name", ""), "time": when, "reason": reason}
        lock.new.discard(number)
        if reason == "panel":
            lock.awaiting_cloud.add(number)
    # Serwer po usunięciu kanału blokuje dopisywanie do pierwszej udanej rejestracji (supla-core,
    # add_channels: channel_addition_blocked) - nowe kanały czekają.
    lock.hold_new = True
    save_lock(output, lock)
    return previous


def restore_lock_text(output: str | Path, previous: str | None) -> None:
    path = lock_path_for(output)
    if previous is None:
        path.unlink(missing_ok=True)
    else:
        _write_if_changed(path, previous)


def _forget(lock: ChannelLock) -> None:
    """Numery przyjęte przez poprzedni serwer albo tożsamość wracają do „jeszcze nieprzyjętych”."""
    lock.new |= lock.registered & set(lock.channels)
    lock.registered = set()
    lock.registered_for = None
    lock.hold_new = False
    lock.awaiting_cloud.clear()


def mark_registered(output: str | Path, numbers: Iterable[int], identity: str | None = None) -> tuple[bool, bool]:
    """Udana rejestracja z kanałami `numbers`: numery przyjęte, koniec wstrzymania nowych kanałów.
    `identity` - skrót serwera i GUID z pliku stanu; inny niż zapisany przy `registered` = inny serwer
    albo tożsamość, więc dotychczasowe `registered` przestaje obowiązywać.
    Zwraca (zmieniono blokadę, trzeba przebudować plik supla-device - były wstrzymane kanały)."""
    lock = load_lock(output)
    if lock is None:
        return False, False
    sent = set(numbers) & set(lock.channels)
    regenerate = bool(lock.held)
    before = lock.to_json()
    identity = _identity(identity)
    if identity is not None:
        if lock.registered_for is not None and lock.registered_for != identity:
            _forget(lock)
        lock.registered_for = identity
    lock.registered |= sent
    lock.new -= sent
    lock.hold_new = False
    # Udana rejestracja = serwer ma dokładnie wysłane kanały, więc wycofane z panelu są już usunięte w Cloud.
    lock.awaiting_cloud.clear()
    if lock.to_json() == before:
        return False, regenerate
    save_lock(output, lock)
    return True, regenerate


def forget_registration(output: str | Path) -> bool:
    """Zmiana serwera SUPLA (albo tożsamości): `registered` wraca do `new`. True, gdy zmieniono."""
    lock = load_lock(output)
    if lock is None:
        return False
    before = lock.to_json()
    _forget(lock)
    if lock.to_json() == before:
        return False
    save_lock(output, lock)
    return True


def set_hold_new(output: str | Path) -> bool:
    """Wstrzymanie nowych kanałów (serwer odrzuca ich dopisanie po usunięciu kanału). True, gdy zmieniono."""
    lock = load_lock(output)
    if lock is None or lock.hold_new:
        return False
    lock.hold_new = True
    save_lock(output, lock)
    return True
def _write_if_changed(path: Path, text: str) -> None:
    """Zapis atomowy; niezmieniony plik zostaje nietknięty (supla-device restartuje się po zmianie)."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)

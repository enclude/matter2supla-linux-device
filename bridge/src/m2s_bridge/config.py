# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Wczytywanie i walidacja pliku mapowania urządzeń (devices.yaml)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .meter import MEASUREMENTS
from .sensor import SENSOR_TYPES, slot_of
from .virtual import MAX_VIRTUAL, VIRTUAL_TYPES

# Midea ma własną tożsamość w LAN, bez numeru węzła kontrolera i adresu Zigbee.
MIDEA_TYPES = ("midea_ac", "midea_temp")
MIDEA_EXPIRE_SEC = 45
DTSU_TYPE = "dtsu_meter"

# Typy urządzeń obsługiwane przez łącznik (`cover` - roleta Matter, patrz cover.py; `cover_relays` -
# roleta na dwóch przekaźnikach, patrz relay_cover.py; `virtual_*` - kanały wirtualne, patrz virtual.py).
DEVICE_TYPES = (
    "onoff", "light_cct", "light_rgb", "light_dimmer", "meter", "light_group", "light_rgb_group", "light_dimmer_group", "cover", "cover_relays", *SENSOR_TYPES,
    *VIRTUAL_TYPES, *MIDEA_TYPES, DTSU_TYPE,
)
# Roleta na dwóch przekaźnikach: `endpoint` to przekaźnik "góra", `endpoint_down` - "dół" (ten sam węzeł).
RELAY_COVER_TYPE = "cover_relays"

# Grupa świateł: jeden kanał SUPLA sterujący kilkoma światłami naraz. Nie ma własnego węzła
# (node_id i endpoint są zerowe), a jej skład (`members`) wolno zmieniać bez wpływu na kanał.
GROUP_TYPE = "light_group"
RGB_GROUP_TYPE = "light_rgb_group"
DIMMER_GROUP_TYPE = "light_dimmer_group"
GROUP_TYPES = (GROUP_TYPE, RGB_GROUP_TYPE, DIMMER_GROUP_TYPE)
# Pierwszy typ określa zakres poleceń grupy i odpowiadający mu kanał pojedynczego światła.
# Pozostałe obsługują te same polecenia, a dodatkowe funkcje zachowują przy sterowaniu indywidualnym.
GROUP_LIGHT_TYPES = {
    GROUP_TYPE: ("light_cct", "light_rgb"),
    RGB_GROUP_TYPE: ("light_rgb",),
    DIMMER_GROUP_TYPE: ("light_dimmer", "light_cct", "light_rgb"),
}
GROUP_MEMBER_TYPE = {group: kinds[0] for group, kinds in GROUP_LIGHT_TYPES.items()}
# Kanały z własnym czasem przejścia komend jasności i barwy (pole `transition`, dziesiąte części sekundy).
TRANSITION_TYPES = ("light_cct", "light_rgb", "light_dimmer", *GROUP_TYPES)
MAX_TRANSITION = 600  # 60 s

# Urządzenie sterowane tylko z panelu i przez MQTT, bez kanału SUPLA (nie trafia do pliku).
NO_CHANNEL = -1

MAX_SUPLA_CHANNEL = 127  # zakres `channel_number` w supla-device
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# Matter i Zigbee korzystają ze wspólnej przestrzeni numerów węzłów. Midea ma osobne midea_id.
MATTER, ZIGBEE, MIDEA, DTSU = "matter", "zigbee", "midea", "dtsu"
TRANSPORTS = (MATTER, ZIGBEE, MIDEA, DTSU)
# Wewnątrz łącznika urządzenie Zigbee ma klucz węzła 2**64 + adres IEEE: identyfikatory węzłów Matter są
# 64-bitowe, więc klucze obu transportów się nie pokrywają, a cała logika kanałów, grup, zamiany i nazw
# działa na jednym rodzaju klucza. W devices.yaml klucz się nie pojawia - tam jest `ieee`.
ZIGBEE_KEY_BASE = 1 << 64
_IEEE_RE = re.compile(r"^(?:0x)?([0-9a-f]{16})$")


def parse_ieee(value: Any) -> str:
    """Adres IEEE w postaci `00:12:4b:00:01:02:03:04` z tej postaci, `0x00124b...` albo 16 znaków hex."""
    text = str(value).strip().lower().replace(":", "").replace("-", "")
    match = _IEEE_RE.fullmatch(text)
    if match is None or int(match.group(1), 16) in (0, (1 << 64) - 1):
        raise ConfigError(f"nieprawidłowy adres IEEE: {value!r}")
    hexed = match.group(1)
    return ":".join(hexed[i:i + 2] for i in range(0, 16, 2))


def zigbee_key(ieee: str) -> int:
    """Klucz węzła dla urządzenia Zigbee (patrz ZIGBEE_KEY_BASE)."""
    return ZIGBEE_KEY_BASE + int(parse_ieee(ieee).replace(":", ""), 16)


def is_zigbee(node_id: int | None) -> bool:
    return isinstance(node_id, int) and node_id >= ZIGBEE_KEY_BASE


def ieee_of(node_id: int) -> str:
    """Adres IEEE urządzenia Zigbee z klucza węzła."""
    if not is_zigbee(node_id):
        raise ValueError(f"{node_id} nie jest kluczem urządzenia Zigbee")
    hexed = f"{node_id - ZIGBEE_KEY_BASE:016x}"
    return ":".join(hexed[i:i + 2] for i in range(0, 16, 2))


def node_token(node_id: int) -> str:
    """Krótki, stały fragment nazwy technicznej: numer węzła Matter albo `zb` + koniec adresu IEEE."""
    return f"zb{ieee_of(node_id).replace(':', '')[-6:]}" if is_zigbee(node_id) else str(node_id)


def node_text(node_id: int) -> str:
    """Opis węzła w komunikatach: „węzeł 5” albo „urządzenie Zigbee 00:12:...”."""
    return f"urządzenie Zigbee {ieee_of(node_id)}" if is_zigbee(node_id) else f"węzeł {node_id}"
_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$")


class ConfigError(ValueError):
    """Błąd w pliku konfiguracyjnym."""


@dataclass(frozen=True)
class MatterConfig:
    url: str = "ws://127.0.0.1:5580/ws"


@dataclass(frozen=True)
class MqttConfig:
    host: str = "127.0.0.1"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    topic_prefix: str = "m2s"


@dataclass(frozen=True)
class WebConfig:
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8099


@dataclass(frozen=True)
class Device:
    name: str
    node_id: int
    endpoint: int
    type: str
    supla_channel: int
    caption: str | None = None
    # Tylko typ `meter`: pomiary podawane przez urządzenie (patrz meter.py). Ustalane przy
    # dodaniu kanału; każdy z nich musi być w komunikacie stanu, inaczej SUPLA odrzuca odczyt.
    measurements: tuple[str, ...] = ()
    # Tylko grupy świateł: światła należące do grupy jako pary (węzeł, endpoint).
    members: tuple[tuple[int, int], ...] = ()
    # Tylko typ `cover_relays`: endpoint przekaźnika "dół" (przekaźnik "góra" to `endpoint`).
    endpoint_down: int | None = None
    # Kanał bez źródła: trwały kanał SUPLA zostaje (offline), ale nic za nim nie stoi - wolne miejsce po
    # usuniętym kanale wirtualnym albo kanał odłączonego urządzenia. Wpis nie ma węzła (node_id = 0).
    detached: bool = False
    # Tylko kanał odłączonego urządzenia (`detached`): węzeł i endpoint, które go obsługiwały. Służą do
    # ponownego podłączenia, do rozpoznania tego samego urządzenia po ponownym parowaniu (odcisk certyfikatu,
    # patrz identity.py) i do łączenia licznika z jego gniazdkiem przy zamianie. Nie są celem komend.
    former_node_id: int | None = None
    former_endpoint: int | None = None
    # Tylko światła i grupy (TRANSITION_TYPES): czas przejścia komend jasności i barwy wysyłanych przez łącznik,
    # w dziesiątych częściach sekundy (jak `transitionTime` w Matter i ZCL); None = domyślny (light.TRANSITION).
    transition: int | None = None
    # Lokalny identyfikator wspólny dla obu kanałów. Dane dostępowe są tylko w midea.json.
    midea_id: str | None = None

    @property
    def has_node(self) -> bool:
        """Czy za wpisem stoi węzeł Matter albo urządzenie Zigbee (nie: grupa, kanał wirtualny, kanał bez źródła)."""
        return (not self.detached and self.type not in GROUP_TYPES and self.type not in VIRTUAL_TYPES
                and self.type not in MIDEA_TYPES and self.type != DTSU_TYPE)

    @property
    def transport(self) -> str:
        """Transport urządzenia, także po odłączeniu źródła kanału."""
        if self.type in MIDEA_TYPES:
            return MIDEA
        if self.type == DTSU_TYPE:
            return DTSU
        return ZIGBEE if is_zigbee(self.node_id) or is_zigbee(self.former_node_id) else MATTER

    @property
    def ieee(self) -> str | None:
        return ieee_of(self.node_id) if is_zigbee(self.node_id) else None


@dataclass(frozen=True)
class Config:
    matter: MatterConfig = field(default_factory=MatterConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    # Co ile sekund łącznik ponawia publikację wszystkich stanów. supla-device
    # uznaje stan za nieważny po `state_expiration_sec` bez nowej wiadomości,
    # więc martwy łącznik kończy się kanałem offline, a nie zamrożonym stanem.
    heartbeat_sec: int = 30
    state_expiration_sec: int = 120
    # Nowe węzły Matter z obsługiwanym typem są same dopisywane jako kolejne kanały SUPLA.
    auto_add: bool = True
    # Światła z regulacją bieli jako kanały SUPLA typu ściemniacz CCT (rozszerzenie MatterLight
    # w supla-device, protokół SUPLA 28). Po wyłączeniu światłem steruje się tylko z panelu.
    lights_as_channels: bool = True
    # Raz na dobę pytanie do API GitHuba o najnowsze wydanie - tylko informacja w panelu,
    # nic nie jest pobierane ani aktualizowane samoczynnie.
    update_check: bool = True
    web: WebConfig = field(default_factory=WebConfig)
    devices: tuple[Device, ...] = ()
    # Endpointy (węzeł, endpoint) celowo zostawione bez kanału SUPLA - `auto_add` je pomija.
    # Wpis powstaje przy parowaniu z wyborem "bez kanału" albo po usunięciu światła z grupy.
    no_channel: tuple[tuple[int, int], ...] = ()
    # Lokalne nazwy endpointów bez kanału SUPLA (np. świateł należących tylko do grupy) jako
    # (węzeł, endpoint, nazwa). Gdy endpoint dostaje kanał, nazwa przechodzi do `caption` kanału.
    names: tuple[tuple[int, int, str], ...] = ()


def _require_int(value: Any, what: str, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{what}: oczekiwano liczby całkowitej, jest {value!r}")
    if value < minimum or (maximum is not None and value > maximum):
        zakres = f"{minimum}..{maximum}" if maximum is not None else f">= {minimum}"
        raise ConfigError(f"{what}: wartość {value} poza zakresem {zakres}")
    return value


def _measurements(item: dict[str, Any], dev_type: str, where: str) -> tuple[str, ...]:
    value = item.get("measurements")
    if dev_type in SENSOR_TYPES:
        if value is None:
            return ()
        if not isinstance(value, list) or any(m != "battery" for m in value):
            raise ConfigError(f"{where}.measurements: dla czujnika dozwolona tylko lista [battery]")
        return tuple(dict.fromkeys(value))
    if dev_type != "meter":
        if value:
            raise ConfigError(f"{where}.measurements: pole dotyczy tylko typów `meter` i czujników")
        return ()
    if not isinstance(value, list) or not value or any(m not in MEASUREMENTS for m in value):
        raise ConfigError(
            f"{where}.measurements: wymagana niepusta lista spośród: {', '.join(MEASUREMENTS)}"
        )
    return tuple(m for m in MEASUREMENTS if m in value)


def _node_of(item: dict[str, Any], where: str) -> int:
    """Klucz węzła z mapy: `node_id` (Matter) albo `ieee` (Zigbee)."""
    if "ieee" in item:
        if "node_id" in item:
            raise ConfigError(f"{where}: podaj node_id (Matter) albo ieee (Zigbee), nie oba")
        try:
            return zigbee_key(item["ieee"])
        except ConfigError as err:
            raise ConfigError(f"{where}.ieee: {err}") from None
    return _require_int(item["node_id"], f"{where}.node_id", 1, ZIGBEE_KEY_BASE - 1)


def _node_to_raw(node_id: int) -> dict[str, Any]:
    return {"ieee": ieee_of(node_id)} if is_zigbee(node_id) else {"node_id": node_id}


def _targets(value: Any, where: str) -> tuple[tuple[int, int], ...]:
    """Lista par (węzeł, endpoint) zapisana jako `[{node_id: N, endpoint: E}, ...]` (Zigbee: `ieee` zamiast `node_id`)."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"{where}: oczekiwano listy")
    result: list[tuple[int, int]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not ({"node_id", "ieee"} & set(item)) or "endpoint" not in item:
            raise ConfigError(f"{where}[{index}]: oczekiwano mapy z polami node_id (albo ieee) i endpoint")
        target = (
            _node_of(item, f"{where}[{index}]"),
            _require_int(item["endpoint"], f"{where}[{index}].endpoint", 0, 65535),
        )
        if target in result:
            raise ConfigError(f"{where}: powtórzony {node_text(target[0])} endpoint {target[1]}")
        result.append(target)
    return tuple(result)


def _names(value: Any) -> tuple[tuple[int, int, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError("names: oczekiwano listy")
    result: dict[tuple[int, int], str] = {}
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not ({"node_id", "ieee"} & set(item)) or not {"endpoint", "caption"} <= set(item):
            raise ConfigError(f"names[{index}]: oczekiwano mapy z polami node_id (albo ieee), endpoint i caption")
        target = (
            _node_of(item, f"names[{index}]"),
            _require_int(item["endpoint"], f"names[{index}].endpoint", 0, 65535),
        )
        result[target] = str(item["caption"])
    return tuple((node_id, endpoint, caption) for (node_id, endpoint), caption in result.items())


def _targets_to_raw(targets: tuple[tuple[int, int], ...]) -> list[dict[str, Any]]:
    return [{**_node_to_raw(node_id), "endpoint": endpoint} for node_id, endpoint in targets]


def _section(raw: dict[str, Any], key: str) -> dict[str, Any]:
    value = raw.get(key) or {}
    if not isinstance(value, dict):
        raise ConfigError(f"sekcja `{key}` musi być mapą")
    return value


def parse_config(raw: Any) -> Config:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("plik konfiguracyjny musi być mapą YAML")

    matter_raw = _section(raw, "matter")
    matter = MatterConfig(url=str(matter_raw.get("url", MatterConfig.url)))
    if not matter.url.startswith(("ws://", "wss://")):
        raise ConfigError("matter.url musi zaczynać się od ws:// lub wss://")

    mqtt_raw = _section(raw, "mqtt")
    mqtt = MqttConfig(
        host=str(mqtt_raw.get("host", MqttConfig.host)),
        port=_require_int(mqtt_raw.get("port", MqttConfig.port), "mqtt.port", 1, 65535),
        username=mqtt_raw.get("username"),
        password=mqtt_raw.get("password"),
        topic_prefix=str(mqtt_raw.get("topic_prefix", MqttConfig.topic_prefix)),
    )
    if not _PREFIX_RE.match(mqtt.topic_prefix):
        raise ConfigError("mqtt.topic_prefix: dozwolone litery, cyfry, `_`, `-` i `/` między członami")

    heartbeat = _require_int(raw.get("heartbeat_sec", 30), "heartbeat_sec", 1)
    expiration = _require_int(raw.get("state_expiration_sec", 120), "state_expiration_sec", 0)
    if expiration and expiration < 2 * heartbeat:
        raise ConfigError(
            "state_expiration_sec musi być co najmniej 2x heartbeat_sec (albo 0 = bez wygasania)"
        )

    auto_add = raw.get("auto_add", True)
    if not isinstance(auto_add, bool):
        raise ConfigError("auto_add musi być wartością true/false")
    lights_as_channels = raw.get("lights_as_channels", True)
    if not isinstance(lights_as_channels, bool):
        raise ConfigError("lights_as_channels musi być wartością true/false")
    update_check = raw.get("update_check", True)
    if not isinstance(update_check, bool):
        raise ConfigError("update_check musi być wartością true/false")
    web_raw = _section(raw, "web")
    web_enabled = web_raw.get("enabled", True)
    if not isinstance(web_enabled, bool):
        raise ConfigError("web.enabled musi być wartością true/false")
    web = WebConfig(
        enabled=web_enabled,
        host=str(web_raw.get("host", WebConfig.host)),
        port=_require_int(web_raw.get("port", WebConfig.port), "web.port", 1, 65535),
    )

    devices_raw = raw.get("devices") or []
    if not isinstance(devices_raw, list):
        raise ConfigError("`devices` musi być listą")

    devices: list[Device] = []
    for index, item in enumerate(devices_raw):
        where = f"devices[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{where}: oczekiwano mapy")
        is_group = item.get("type") in GROUP_TYPES
        transport = item.get("transport", MATTER)
        if transport not in TRANSPORTS:
            raise ConfigError(f"{where}.transport: dozwolone {', '.join(TRANSPORTS)}")
        zigbee = transport == ZIGBEE
        if zigbee and (is_group or item.get("type") in VIRTUAL_TYPES):
            raise ConfigError(f"{where}.transport: grupa i kanał wirtualny nie mają transportu")
        if zigbee and item.get("node_id") is not None:
            raise ConfigError(f"{where}: urządzenie Zigbee ma adres `ieee` zamiast node_id")
        if not zigbee and (item.get("ieee") is not None or item.get("former_ieee") is not None):
            raise ConfigError(f"{where}: pole ieee dotyczy urządzeń Zigbee (transport: zigbee)")
        if zigbee:
            # Dalej obie drogi korzystają z jednego klucza węzła (patrz ZIGBEE_KEY_BASE).
            item = dict(item)
            if item.get("ieee") is not None:
                item["node_id"] = _node_of({"ieee": item.pop("ieee")}, where)
            if item.get("former_ieee") is not None:
                item["former_node_id"] = _node_of({"ieee": item.pop("former_ieee")}, f"{where}.former")
        detached = item.get("detached", False)
        if not isinstance(detached, bool):
            raise ConfigError(f"{where}.detached musi być wartością true/false")
        is_midea = item.get("type") in MIDEA_TYPES
        if (transport == MIDEA) != is_midea or is_midea != ("midea_id" in item):
            raise ConfigError(f"{where}: kanał Midea wymaga transportu midea i pola midea_id")
        if is_midea and (detached or any(k in item for k in ("key", "token", "password", "account"))):
            raise ConfigError(f"{where}: klimatyzator dodaj lub usuń w zakładce Midea")
        is_dtsu = item.get("type") == DTSU_TYPE
        if (transport == DTSU) != is_dtsu:
            raise ConfigError(f"{where}: licznik DTSU wymaga typu {DTSU_TYPE} i transportu dtsu")
        if is_dtsu and (detached or any(k in item for k in ("ip", "path", "order", "url"))):
            raise ConfigError(f"{where}: źródło licznika DTSU ustaw w zakładce System")
        nodeless = is_group or detached or is_midea or is_dtsu or item.get("type") in VIRTUAL_TYPES
        # Grupa bez `supla_channel` jeszcze nie ma kanału: dostaje go z pierwszym światłem.
        required = ("name", "type") if is_group else (
            ("name", "type", "supla_channel") if nodeless else ("name", "node_id", "endpoint", "type", "supla_channel")
        )
        missing = [("ieee" if zigbee and k == "node_id" else k) for k in required if k not in item]
        if missing:
            raise ConfigError(f"{where}: brak pól: {', '.join(missing)}")
        name = str(item["name"])
        if not _NAME_RE.match(name):
            raise ConfigError(f"{where}.name: dozwolone litery, cyfry, `_` i `-`")
        dev_type = str(item["type"])
        if dev_type not in DEVICE_TYPES:
            raise ConfigError(
                f"{where}.type: nieznany typ {dev_type!r} (obsługiwane: {', '.join(DEVICE_TYPES)})"
            )
        caption = item.get("caption")
        # `cloud_id` (odnośnik do kanału w SUPLA Cloud ze starszych wersji panelu) jest pomijany;
        # pliki z tym kluczem nadal się wczytują, a przy zapisie klucz znika.
        if detached and is_group:
            raise ConfigError(f"{where}.detached: grupy nie odłącza się - grupa bez świateł i tak jest niedostępna")
        if nodeless and not is_group:
            extra = [k for k in ("node_id", "endpoint", "endpoint_down") if item.get(k) is not None]
            if extra:
                what = {MIDEA: "kanał Midea", DTSU: "licznik DTSU"}.get(
                    transport, "kanał wirtualny" if dev_type in VIRTUAL_TYPES else "kanał bez źródła (detached)"
                )
                raise ConfigError(f"{where}: {what} nie ma węzła - usuń pola: {', '.join(extra)}")
        if not is_group and item.get("members"):
            raise ConfigError(f"{where}.members: pole dotyczy tylko grup świateł")
        endpoint_down = None
        if dev_type == RELAY_COVER_TYPE and not detached:
            if "endpoint_down" not in item:
                raise ConfigError(f"{where}: roleta na dwóch przekaźnikach wymaga pola endpoint_down")
            endpoint_down = _require_int(item["endpoint_down"], f"{where}.endpoint_down", 0, 65535)
            if endpoint_down == item["endpoint"]:
                raise ConfigError(f"{where}.endpoint_down: przekaźnik dół musi być innym endpointem niż góra")
        elif item.get("endpoint_down") is not None:
            raise ConfigError(f"{where}.endpoint_down: pole dotyczy tylko typu `{RELAY_COVER_TYPE}`")
        former_node_id = former_endpoint = None
        if item.get("former_node_id") is not None or item.get("former_endpoint") is not None:
            if not detached or dev_type in VIRTUAL_TYPES:
                raise ConfigError(f"{where}: former_node_id i former_endpoint dotyczą tylko odłączonego urządzenia (detached)")
            former_node_id = (
                item["former_node_id"] if zigbee and is_zigbee(item.get("former_node_id"))
                else _require_int(item.get("former_node_id"), f"{where}.former_node_id", 1, ZIGBEE_KEY_BASE - 1)
            )
            former_endpoint = _require_int(item.get("former_endpoint", 0), f"{where}.former_endpoint", 0, 65535)
        transition = None
        if item.get("transition") is not None:
            if dev_type not in TRANSITION_TYPES:
                raise ConfigError(f"{where}.transition: pole dotyczy tylko świateł i grup świateł")
            transition = _require_int(item["transition"], f"{where}.transition", 0, MAX_TRANSITION)
        devices.append(
            Device(
                name=name,
                node_id=0 if nodeless else (
                    item["node_id"] if zigbee else _require_int(item["node_id"], f"{where}.node_id", 1, ZIGBEE_KEY_BASE - 1)
                ),
                endpoint=0 if nodeless else _require_int(item["endpoint"], f"{where}.endpoint", 0, 65535),
                type=dev_type,
                supla_channel=NO_CHANNEL
                if is_group and "supla_channel" not in item
                else _require_int(item["supla_channel"], f"{where}.supla_channel", 0, MAX_SUPLA_CHANNEL),
                caption=None if caption is None else str(caption),
                measurements=_measurements(item, dev_type, where),
                members=_targets(item.get("members"), f"{where}.members") if is_group else (),
                endpoint_down=endpoint_down,
                detached=detached,
                former_node_id=former_node_id,
                former_endpoint=former_endpoint,
                transition=transition,
                midea_id=item.get("midea_id"),
            )
        )

    _check_unique(devices)
    return Config(
        matter=matter,
        mqtt=mqtt,
        heartbeat_sec=heartbeat,
        state_expiration_sec=expiration,
        auto_add=auto_add,
        lights_as_channels=lights_as_channels,
        update_check=update_check,
        web=web,
        devices=tuple(devices),
        no_channel=_targets(raw.get("no_channel"), "no_channel"),
        names=_names(raw.get("names")),
    )


def check_devices(devices: list[Device] | tuple[Device, ...]) -> None:
    """Sprawdza unikalność nazw, kanałów i celów oraz limit kanałów wirtualnych; ConfigError przy konflikcie."""
    _check_unique(list(devices))


def config_to_raw(config: Config) -> dict[str, Any]:
    """Odwrotność parse_config - do zapisu pliku po automatycznym dopisaniu urządzenia."""
    mqtt: dict[str, Any] = {
        "host": config.mqtt.host,
        "port": config.mqtt.port,
        "topic_prefix": config.mqtt.topic_prefix,
    }
    if config.mqtt.username:
        mqtt["username"] = config.mqtt.username
    if config.mqtt.password:
        mqtt["password"] = config.mqtt.password
    devices = []
    for dev in config.devices:
        if dev.supla_channel == NO_CHANNEL and dev.type not in GROUP_TYPES:
            continue
        item: dict[str, Any] = {"name": dev.name}
        if dev.caption:
            item["caption"] = dev.caption
        if dev.type in GROUP_TYPES:
            item["type"] = dev.type
            if dev.supla_channel != NO_CHANNEL:
                item["supla_channel"] = dev.supla_channel
            item["members"] = _targets_to_raw(dev.members)
        elif not dev.has_node:
            if dev.transport in (ZIGBEE, DTSU):
                item["transport"] = dev.transport
            elif dev.transport == MIDEA:
                item.update(transport=MIDEA, midea_id=dev.midea_id)
            item.update(type=dev.type, supla_channel=dev.supla_channel)
            if dev.detached:
                item["detached"] = True
                if dev.former_node_id is not None:
                    if is_zigbee(dev.former_node_id):
                        item["former_ieee"] = ieee_of(dev.former_node_id)
                    else:
                        item["former_node_id"] = dev.former_node_id
                    item["former_endpoint"] = dev.former_endpoint or 0
        else:
            if dev.transport == ZIGBEE:
                item.update(transport=ZIGBEE, ieee=dev.ieee, endpoint=dev.endpoint)
            else:
                item.update(node_id=dev.node_id, endpoint=dev.endpoint)
            if dev.endpoint_down is not None:
                item["endpoint_down"] = dev.endpoint_down
            item.update(type=dev.type, supla_channel=dev.supla_channel)
        if dev.measurements:
            item["measurements"] = list(dev.measurements)
        if dev.transition is not None:
            item["transition"] = dev.transition
        devices.append(item)
    raw: dict[str, Any] = {
        "matter": {"url": config.matter.url},
        "mqtt": mqtt,
        "heartbeat_sec": config.heartbeat_sec,
        "state_expiration_sec": config.state_expiration_sec,
        "auto_add": config.auto_add,
        "lights_as_channels": config.lights_as_channels,
        "update_check": config.update_check,
        "web": {"enabled": config.web.enabled, "host": config.web.host, "port": config.web.port},
        "devices": devices,
    }
    if config.no_channel:
        raw["no_channel"] = _targets_to_raw(config.no_channel)
    if config.names:
        raw["names"] = [
            {**_node_to_raw(node_id), "endpoint": endpoint, "caption": caption}
            for node_id, endpoint, caption in config.names
        ]
    return raw


_FILE_HEADER = (
    "# Mapowanie urządzeń na kanały SUPLA. Plik jest też zapisywany przez łącznik\n"
    "# (automatyczne dopisywanie urządzeń, panel WWW) - komentarze dodane ręcznie nie przetrwają.\n"
    "# UWAGA: supla_channel jest trwały. Wolno tylko dopisywać urządzenia z kolejnym numerem; kanał\n"
    "# usuwa się w SUPLA Cloud albo w panelu (\"Usuń z SUPLA\"), nie tutaj.\n"
)


def save_config(config: Config, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _FILE_HEADER + yaml.safe_dump(config_to_raw(config), sort_keys=False, allow_unicode=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _check_unique(devices: list[Device]) -> None:
    if sum(d.type == DTSU_TYPE for d in devices) > 1:
        raise ConfigError("licznik DTSU może mieć tylko jeden kanał")
    active_virtual = sum(1 for d in devices if d.type in VIRTUAL_TYPES and not d.detached)
    if active_virtual > MAX_VIRTUAL:
        raise ConfigError(f"za dużo kanałów wirtualnych: {active_virtual} (najwyżej {MAX_VIRTUAL})")
    seen_names: set[str] = set()
    seen_channels: dict[int, str] = {}
    seen_targets: dict[tuple[int, int, str], str] = {}
    seen_midea: set[tuple[str, str]] = set()
    for dev in devices:
        if dev.name in seen_names:
            raise ConfigError(f"powtórzona nazwa urządzenia: {dev.name}")
        seen_names.add(dev.name)
        if dev.supla_channel != NO_CHANNEL and dev.supla_channel in seen_channels:
            raise ConfigError(
                f"supla_channel {dev.supla_channel} użyty dwukrotnie "
                f"({seen_channels[dev.supla_channel]} i {dev.name})"
            )
        seen_channels[dev.supla_channel] = dev.name
        if dev.type in MIDEA_TYPES:
            if not isinstance(dev.midea_id, str) or not re.fullmatch(r"[a-f0-9]{12}", dev.midea_id):
                raise ConfigError(f"{dev.name}: niepoprawne midea_id")
            if (dev.midea_id, dev.type) in seen_midea:
                raise ConfigError(f"{dev.name}: powtórzony kanał klimatyzatora")
            seen_midea.add((dev.midea_id, dev.type))
        if not dev.has_node:
            continue  # grupa, kanał wirtualny i kanał bez źródła nie mają węzła; światła grupy mogą mieć osobne kanały
        # Licznik i czujniki mogą dzielić endpoint z innymi urządzeniami - to osobne kanały z własnymi tematami.
        # Roleta na dwóch przekaźnikach zajmuje oba endpointy (żaden nie może być osobnym przekaźnikiem).
        endpoints = [dev.endpoint] if dev.endpoint_down is None else [dev.endpoint, dev.endpoint_down]
        for endpoint in endpoints:
            target = (dev.node_id, endpoint, slot_of(dev.type))
            if target in seen_targets:
                raise ConfigError(
                    f"{node_text(dev.node_id)} endpoint {endpoint} zmapowany dwukrotnie "
                    f"({seen_targets[target]} i {dev.name})"
                )
            seen_targets[target] = dev.name


def load_config(path: str | Path) -> Config:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ConfigError(f"nie można odczytać {path}: {err}") from err
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ConfigError(f"błąd składni YAML w {path}: {err}") from err
    return parse_config(raw)

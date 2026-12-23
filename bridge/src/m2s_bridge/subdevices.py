# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Grupowanie kanałów SUPLA należących do urządzeń Matter, Zigbee i Midea."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from .config import DTSU, DTSU_TYPE, GROUP_TYPES, VIRTUAL_TYPES, Config, Device

if TYPE_CHECKING:
    from .supla_config import ChannelLock

MAX_ID = 255
NAME_BYTES = 200
SOFTWARE_VERSION_BYTES = 20

FUNCTION_NAMES = {
    "onoff": "Przełącznik",
    "light_cct": "Światło",
    "light_rgb": "Światło RGB",
    "light_dimmer": "Ściemniacz",
    "meter": "Licznik energii",
    DTSU_TYPE: "Licznik trójfazowy",
    "midea_ac": "Termostat",
    "midea_temp": "Temperatura w pokoju",
    "leak": "Zalanie",
    "climate": "Temperatura i wilgotność",
    "co2": "CO₂",
    "pm25": "PM2.5",
    "thermo": "Temperatura",
    "motion": "Ruch",
    "contact": "Otwarcie",
    "cover": "Roleta",
    "cover_relays": "Roleta",
}

METER_SUFFIX = " - licznik"
SENSOR_CAPTION_SUFFIX = {"leak": "", "climate": " - temperatura i wilgotność", "co2": " - CO2", "pm25": " - PM2.5",
                         "thermo": " - temperatura", "motion": " - ruch", "contact": " - otwarcie"}


def _text(value: Any, limit: int = NAME_BYTES) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def _physical_node(dev: Device) -> int | str | None:
    if dev.type == DTSU_TYPE:
        return DTSU
    if dev.midea_id:
        return dev.midea_id
    if dev.type in GROUP_TYPES or dev.type in VIRTUAL_TYPES:
        return None
    return dev.former_node_id if dev.detached else dev.node_id


def _header(base: str, vendor: str, product: str) -> str:
    if vendor and (product.casefold() == vendor.casefold() or product.casefold().startswith(vendor.casefold() + " ")):
        model = product
    else:
        model = " ".join(p for p in (vendor, product) if p)
    if base and base.casefold() not in (product.casefold(), model.casefold()):
        if not model:
            return _text(base)
        model = _text(model, NAME_BYTES // 2)
        base = _text(base, NAME_BYTES - len(model.encode("utf-8")) - 3)
        return f"{base} ({model})"
    return _text(model or base) or "Urządzenie"


def update(
    config: Config,
    devices: list[Device],
    lock: ChannelLock,
    existing_numbers: set[int],
    nodes: Mapping[int, dict[str, Any]],
    can_identify: Callable[[Device], bool] | None,
) -> None:
    """Zachowuje przypisanie podurządzenia przy zamianie węzła i dopisuje tylko nieużywane kanały."""
    active_nodes = {dev.node_id for dev in devices if dev.has_node and dev.supla_channel in existing_numbers}
    identifiers: dict[int | str, int] = {}
    legacy_nodes: set[int | str] = set()
    for dev in devices:
        node = _physical_node(dev)
        if node is None or dev.supla_channel not in existing_numbers:
            continue
        # Po zamianie ten sam węzeł może figurować także w odłączonych kanałach innego podurządzenia.
        if dev.detached and node in active_nodes:
            continue
        identifier = lock.channels[dev.supla_channel].get("subdevice_id")
        if identifier is None:
            legacy_nodes.add(node)
        else:
            identifiers[node] = identifier
    next_id = max(lock.subdevices, default=0) + 1
    members: dict[int, list[Device]] = {}
    for dev in devices:
        number = dev.supla_channel
        entry = lock.channels[number]
        node = _physical_node(dev)
        if dev.type in GROUP_TYPES or dev.type in VIRTUAL_TYPES:
            continue
        identifier = entry.get("subdevice_id")
        if (identifier is None and node is not None and not dev.detached
                and number not in existing_numbers and node not in legacy_nodes):
            identifier = identifiers.get(node)
            if identifier is None:
                # Starszy generator może zachować numery kanałów bez metadanych podurządzeń.
                identifier = max(next_id, number + 1)
                if identifier > MAX_ID:
                    raise ValueError(f"wyczerpano identyfikatory podurządzeń SUPLA (1-{MAX_ID})")
                identifiers[node] = identifier
                next_id = identifier + 1
            entry["subdevice_id"] = identifier
        if identifier is not None:
            members.setdefault(identifier, []).append(dev)
            # Przy starcie kontroler zwraca też węzły offline z atrybutami z pamięci.
            # can_identify wymaga dostępności, więc taki wynik nie zmienia rejestracji.
            source = nodes.get(node, {})
            if dev.detached:
                entry.pop("identify", None)
            elif can_identify is not None and source.get("available", True) and source.get("attributes"):
                if can_identify(dev):
                    entry["identify"] = True
                else:
                    entry.pop("identify", None)

    names = {node: name for node, endpoint, name in config.names if endpoint == 0}
    for identifier, grouped in members.items():
        # Licznik z odłączonym źródłem może mieć niższy numer od pozostałych kanałów.
        primary = next((dev for dev in grouped if dev.has_node or dev.type == "midea_ac"), grouped[0])
        node = _physical_node(primary)
        saved = lock.subdevices.setdefault(identifier, {})
        if primary.type == DTSU_TYPE:
            saved.update(name=_text(primary.caption) or "Licznik DTSU", product="DTSU666CT")
            continue
        if primary.midea_id:
            base = _text(primary.caption)
            if primary.type == "midea_temp":
                base = base.removesuffix(" - temperatura")
            saved.update(name=_header(base, "Midea", ""), vendor="Midea")
            continue
        attrs = nodes.get(node, {}).get("attributes") or {}
        vendor = _text(attrs.get("0/40/1"))
        product = _text(attrs.get("0/40/3"))
        if (vendor and saved.get("vendor") not in (None, vendor)
                or product and saved.get("product") not in (None, product)):
            saved.pop("software_version", None)
            saved.pop("label", None)
        version = _text(attrs.get("0/40/10"), SOFTWARE_VERSION_BYTES)
        for key, value in (("vendor", vendor), ("product", product), ("label", _text(attrs.get("0/40/5"))),
                           ("software_version", version)):
            if value:
                saved[key] = value
        suffix = METER_SUFFIX if primary.type == "meter" else SENSOR_CAPTION_SUFFIX.get(primary.type, "")
        caption = _text(primary.caption)
        if suffix:
            caption = caption.removesuffix(suffix)
        # Jeden kanał (licznik się nie liczy): nazwa z panelu to nazwa kanału, także gdy z importu została inna
        # nazwa urządzenia. Przy kilku kanałach nagłówkiem jest nazwa urządzenia.
        own = _text(names.get(node))
        single = sum(dev.type != "meter" for dev in grouped) <= 1
        base = (caption or own if single else own or caption) or saved.get("label", "")
        saved["name"] = _header(base, saved.get("vendor", ""), saved.get("product", ""))


def render(devices: Iterable[Device], lock: ChannelLock) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """Tylko kanały, które trafią do YAML w tej rejestracji, i ich krótkie podpisy początkowe."""
    entries: dict[int, dict[str, Any]] = {}
    captions: dict[int, str] = {}
    counts: dict[tuple[int, str], int] = {}
    for dev in devices:
        number = dev.supla_channel
        channel = lock.channels[number]
        identifier = channel.get("subdevice_id")
        if identifier is None:
            continue
        saved = lock.subdevices[identifier]
        group = entries.setdefault(identifier, {"id": identifier, "name": saved["name"], "channels": []})
        group["channels"].append(number)
        if saved.get("software_version"):
            group["software_version"] = saved["software_version"]
        if channel.get("identify") and "identify_channel" not in group:
            group.update(identify=True, identify_channel=number)
        function = FUNCTION_NAMES[dev.type]
        key = (identifier, function)
        counts[key] = count = counts.get(key, 0) + 1
        # Nagłówek podurządzenia i podpis kanału są w Cloud niezależne.
        caption = _text(dev.caption)
        captions[number] = caption or (f"{function} {count}" if count > 1 else function)
    return [entries[key] for key in sorted(entries)], captions

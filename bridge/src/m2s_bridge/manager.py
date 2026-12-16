# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Stan całego łącznika: lista urządzeń, automatyczne kanały, parowanie, dane dla panelu WWW."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import logging
import re
from pathlib import Path
from typing import Any

import aiomqtt

from . import cover, light, logs, meter, relay_cover, sensor, virtual, wifi
from .config import (
    GROUP_MEMBER_TYPE,
    GROUP_TYPE,
    GROUP_TYPES,
    RGB_GROUP_TYPE,
    MAX_SUPLA_CHANNEL,
    NO_CHANNEL,
    Config,
    ConfigError,
    Device,
    check_devices,
    save_config,
)
from .core import LIGHT_TYPES, RGB_KINDS, RGB_TYPE, BridgeCore
from .diagnostics import build_diagnostics
from .matter_client import MatterConnectionError, MatterError
from .supla_config import ChannelConflictError, write_supla_config
from .topics import set_topic
from .version import UpdateChecker

log = logging.getLogger(__name__)

COMMISSION_TIMEOUT_SEC = 300
# Co zrobić z urządzeniem po sparowaniu: osobny kanał (domyślnie), bez kanału, `group:<nazwa>`
# albo roleta na dwóch przekaźnikach (dwa przekaźniki urządzenia jako jeden kanał rolety).
TARGET_CHANNEL = "channel"
TARGET_NONE = "none"
TARGET_COVER_RELAYS = relay_cover.RELAY_COVER_TYPE
TARGET_GROUP_PREFIX = "group:"
NEW_NODE_WAIT_SEC = 15
MAX_CAPTION_LEN = 100  # nazwa lokalna: ten sam limit przy zmianie nazwy i w polu „Nazwa” przy parowaniu
MAX_GROUP_MEMBERS = 32
# Pojedyncze światła, które mogą mieć własny kanał SUPLA (do grupy trafiają tylko `light_cct`).
SINGLE_LIGHTS = ("light_cct", RGB_TYPE)
LEVEL_CONTROL_CLUSTER = 8

ACCOUNT_FILE_NAME = "account.json"
_HOSTNAME = re.compile(r"(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")
_MAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}")
_ONOFF_PATH = re.compile(r"^(\d+)/6/0$")
_SLUG = re.compile(r"[^a-z0-9]+")


METER_SUFFIX = " — licznik"
SENSOR_CAPTION_SUFFIX = {"leak": "", "climate": " — temperatura i wilgotność", "co2": " — CO2", "pm25": " — PM2.5",
                         "thermo": " — temperatura", "motion": " — ruch", "contact": " — otwarcie"}


def link_meter_captions(devices: list[Device]) -> list[Device]:
    """Nazwa licznika wynika z nazwy gniazdka na tym samym węźle (nie ustawia się jej osobno)."""
    plugs = {d.node_id: d for d in devices if d.type == "onoff" and d.has_node}
    linked = []
    for dev in devices:
        plug = plugs.get(dev.node_id) if dev.type == "meter" and dev.has_node else None
        if plug is not None:
            dev = dataclasses.replace(dev, caption=(plug.caption or plug.name) + METER_SUFFIX)
        linked.append(dev)
    return linked


class ManagerError(Exception):
    """Błąd operacji zleconej z panelu — treść trafia do użytkownika."""


def onoff_endpoints(attributes: dict[str, Any]) -> list[int]:
    # Endpoint czujnika z klastrem OnOff (np. dioda ALPSTUGA) nie jest gniazdkiem ani światłem,
    # tak samo endpoint rolety (WindowCovering): kanał SUPLA jest trwały, więc nie może powstać
    # jako przekaźnik, skoro to roleta.
    covers = set(cover.endpoints(attributes))
    return sorted(
        int(m.group(1))
        for path in attributes
        if (m := _ONOFF_PATH.match(path))
        and int(m.group(1)) not in covers
        and not sensor.is_sensor_endpoint(attributes, int(m.group(1)))
    )


def is_dimmable(attributes: dict[str, Any], endpoint: int) -> bool:
    prefix = f"{endpoint}/{LEVEL_CONTROL_CLUSTER}/"
    return any(path.startswith(prefix) for path in attributes)


def endpoint_type(attributes: dict[str, Any], endpoint: int) -> str | None:
    """Typ urządzenia, jakim łącznik umie sterować tym endpointem, albo None."""
    if not is_dimmable(attributes, endpoint):
        return "onoff"
    if light.level_path(endpoint) in attributes and light.mireds_path(endpoint) in attributes:
        return RGB_TYPE if light.is_color_capable(attributes, endpoint) else "light_cct"
    return None


class Manager:
    def __init__(
        self,
        config: Config,
        config_path: Path | None = None,
        supla_output: Path | None = None,
        supla_server: str = "",
        supla_mail: str = "",
    ):
        self.config = config
        self.config_path = config_path
        self.supla_output = supla_output
        # Dane konta SUPLA: z panelu WWW (plik obok konfiguracji SUPLA, poza repozytorium),
        # a gdy go nie ma — ze zmiennych środowiskowych.
        self._supla_server = supla_server
        self._supla_mail = supla_mail
        self._account_path = supla_output.parent / ACCOUNT_FILE_NAME if supla_output else None
        self._load_account()
        # Sieć Wi-Fi dla urządzeń Matter over Wi-Fi (plik obok devices.yaml, hasło tylko w nim).
        self._wifi_path = config_path.parent / wifi.WIFI_FILE_NAME if config_path else None
        self._wifi: wifi.WifiCredentials | None = None
        self._wifi_synced = False  # czy kontroler dostał bieżące dane w tym uruchomieniu łącznika
        self._wifi_mtime: tuple[int, int, int] | None = None
        self.wifi_error: str | None = None
        self._load_wifi()
        # Stan kanałów wirtualnych: plik obok devices.yaml (w kopii zapasowej razem z config/).
        store_path = config_path.parent / virtual.STATE_FILE_NAME if config_path else None
        self.core = BridgeCore(config, self.publish, virtual.VirtualStore(store_path))
        self.mqtt: aiomqtt.Client | None = None
        self.matter_client: Any = None
        self.server_info: dict[str, Any] = {}
        self.supla_error: str | None = None
        # Wersja łącznika i najnowsze wydanie (zapytania wysyła zadanie uruchamiane w runner.py).
        self.updates = UpdateChecker()
        self.commission_state: dict[str, Any] = {"running": False, "message": None, "error": None}
        self._commission_task: asyncio.Task[None] | None = None
        self._change_lock = asyncio.Lock()
        self._extras: tuple[Device, ...] = ()  # urządzenia bez kanału SUPLA, sterowane z panelu
        # Parowanie z wyborem "do grupy" / "bez kanału": węzły znane przed jego rozpoczęciem.
        # Dopóki trwa, `auto_add` nie rusza węzłów spoza tej listy - o nich decyduje wynik parowania.
        self._known_before_commission: set[int] | None = None

    # --- MQTT ---------------------------------------------------------------

    async def publish(self, topic: str, payload: str, retain: bool) -> None:
        mqtt = self.mqtt
        if mqtt is None:
            raise aiomqtt.MqttError("brak połączenia z brokerem MQTT")
        await mqtt.publish(topic, payload, qos=1, retain=retain)

    # --- urządzenia ---------------------------------------------------------

    def _mapped(self) -> set[tuple[int, int, str]]:
        # trzeci człon: miejsce na endpoincie (licznik i czujniki mogą dzielić endpoint z innymi urządzeniami);
        # roleta na dwóch przekaźnikach zajmuje oba swoje endpointy
        mapped: set[tuple[int, int, str]] = set()
        for d in self.config.devices:
            if not d.has_node:
                continue
            mapped.add((d.node_id, d.endpoint, sensor.slot_of(d.type)))
            if d.endpoint_down is not None:
                mapped.add((d.node_id, d.endpoint_down, ""))
        return mapped

    def groups(self) -> list[Device]:
        return [d for d in self.config.devices if d.type in GROUP_TYPES]

    def _groups_of(self, target: tuple[int, int]) -> list[Device]:
        return [g for g in self.groups() if target in g.members]

    async def refresh_runtime(self, known_topics: set[str] | None = None) -> None:
        """Uzgadnia listę urządzeń łącznika: kanały SUPLA plus światła bez kanału.

        Światło bez kanału też ma swoje tematy MQTT i jest sterowalne z panelu.
        """
        taken = {d.name for d in self.config.devices}
        extras: list[Device] = []
        for candidate in self.candidates():
            if candidate["supported"] or candidate.get("type") not in SINGLE_LIGHTS:
                continue
            name = self._new_name(candidate["product"], candidate["node_id"], candidate["endpoint"], taken)
            taken.add(name)
            extras.append(
                Device(
                    name=name,
                    node_id=candidate["node_id"],
                    endpoint=candidate["endpoint"],
                    type=candidate["type"],
                    supla_channel=NO_CHANNEL,
                    caption=self._local_name(candidate["node_id"], candidate["endpoint"])
                    or str(candidate["product"] or "")
                    or None,
                )
            )
        if tuple(extras) == self._extras and self.core.devices == self.config.devices + self._extras:
            return
        # `known_topics`: tematy subskrybowane przed przebudową listy - żeby nie subskrybować ich drugi raz.
        old_topics = set(self.core.set_topics) if known_topics is None else known_topics
        self._extras = tuple(extras)
        self.core.set_devices(self.config.devices + self._extras)
        mqtt = self.mqtt
        if mqtt is not None:
            for topic in self.core.set_topics:
                if topic not in old_topics:
                    await mqtt.subscribe(topic, qos=1)
            await self.core.publish_new()

    def candidates(self) -> list[dict[str, Any]]:
        """Endpointy węzłów Matter, które nie są jeszcze kanałami SUPLA."""
        mapped = self._mapped()
        result: list[dict[str, Any]] = []
        for node_id, node in sorted(self.core.nodes.items()):
            attrs = node["attributes"]
            base = {
                "node_id": node_id,
                "caption": self._local_name(node_id, 0),
                "available": node["available"],
                "vendor": attrs.get("0/40/1"),
                "product": attrs.get("0/40/3"),
            }
            endpoints = onoff_endpoints(attrs)
            meters = meter.endpoints(attrs)
            sensors = sensor.slots(attrs)
            covers = cover.endpoints(attrs)
            if not endpoints and not meters and not sensors and not covers:
                if not any(n == node_id for n, _, _ in mapped):
                    result.append(
                        {**base, "endpoint": None, "supported": False, "reason": "typ urządzenia jeszcze nieobsługiwany"}
                    )
                continue
            for endpoint in endpoints:
                if (node_id, endpoint, "") in mapped:
                    continue
                kind = endpoint_type(attrs, endpoint)
                entry = {**base, "endpoint": endpoint, "type": kind, "caption": self._local_name(node_id, endpoint)}
                can_be_channel = kind == "onoff" or (kind in SINGLE_LIGHTS and self.config.lights_as_channels)
                in_groups = self._groups_of((node_id, endpoint)) if kind in SINGLE_LIGHTS else []
                # `manual`: kanał nie powstanie sam, ale da się go dodać przyciskiem w panelu.
                if in_groups:
                    names = ", ".join(f"„{g.caption or g.name}”" for g in in_groups)
                    result.append(
                        {**entry, "supported": False, "manual": can_be_channel, "in_group": True, "reason": f"w grupie {names}, bez osobnego kanału"}
                    )
                elif can_be_channel and (node_id, endpoint) in self.config.no_channel:
                    result.append(
                        {**entry, "supported": False, "manual": True, "reason": "bez kanału SUPLA (wybór w panelu)"}
                    )
                elif kind == "onoff":
                    result.append({**entry, "supported": True, "reason": None})
                elif kind in SINGLE_LIGHTS and self.config.lights_as_channels:
                    result.append({**entry, "supported": True, "reason": None})
                elif kind in SINGLE_LIGHTS:
                    result.append(
                        {**entry, "supported": False, "reason": "światło sterowane tylko z panelu (lights_as_channels: false)"}
                    )
                else:
                    result.append({**entry, "supported": False, "reason": "ten rodzaj światła nie jest jeszcze obsługiwany"})
            # Dwa wolne przekaźniki można połączyć w roletę - tylko na wyraźny wybór (kanał jest trwały,
            # a domyślnie każdy przekaźnik dostaje własny kanał).
            relays = [e for e in endpoints if (node_id, e, "") not in mapped and endpoint_type(attrs, e) == "onoff"]
            pair = relay_cover.pick_endpoints(relays)
            if pair is not None:
                result.append(
                    {
                        **base,
                        "endpoint": pair[0],
                        "endpoint_down": pair[1],
                        "type": relay_cover.RELAY_COVER_TYPE,
                        "supported": False,
                        "manual": True,
                        "reason": f"dwa przekaźniki jako roleta (góra: endpoint {pair[0]}, dół: endpoint {pair[1]}) - "
                        "tylko na wyraźny wybór, zamiast dwóch osobnych kanałów",
                    }
                )
            for endpoint in covers:
                if (node_id, endpoint, "") in mapped:
                    continue
                entry = {
                    **base,
                    "endpoint": endpoint,
                    "type": cover.COVER_TYPE,
                    "caption": self._local_name(node_id, endpoint),
                }
                if not cover.has_lift(attrs, endpoint):
                    result.append({**entry, "supported": False, "reason": "roleta tylko z nachylaniem lameli - jeszcze nieobsługiwana"})
                elif (node_id, endpoint) in self.config.no_channel:
                    result.append({**entry, "supported": False, "manual": True, "reason": "roleta bez kanału SUPLA (wybór w panelu)"})
                else:
                    result.append({**entry, "supported": True, "reason": None})
            # Licznik energii to osobny kanał (zwykle osobny endpoint, bez klastra OnOff).
            for endpoint in meters:
                if (node_id, endpoint, "meter") in mapped:
                    continue
                entry = {**base, "endpoint": endpoint, "type": "meter"}
                if (node_id, endpoint) in self.config.no_channel:
                    result.append(
                        {**entry, "supported": False, "manual": True, "reason": "licznik bez kanału SUPLA (wybór w panelu)"}
                    )
                else:
                    result.append({**entry, "supported": True, "reason": None})
            for kind, endpoint in sensors:
                if (node_id, endpoint, kind) in mapped:
                    continue
                entry = {**base, "endpoint": endpoint, "type": kind, "caption": self._local_name(node_id, endpoint)}
                if (node_id, endpoint) in self.config.no_channel:
                    result.append(
                        {**entry, "supported": False, "manual": True, "reason": "czujnik bez kanału SUPLA (wybór w panelu)"}
                    )
                else:
                    result.append({**entry, "supported": True, "reason": None})
        return result

    def _new_name(self, product: Any, node_id: int, endpoint: int, taken: set[str], kind: str = "") -> str:
        slug = _SLUG.sub("_", str(product or "").lower()).strip("_") or "matter"
        if kind in ("meter", relay_cover.RELAY_COVER_TYPE) or kind in sensor.SENSOR_TYPES:
            name = f"{slug}_{node_id}_{kind}"
        else:
            name = f"{slug}_{node_id}" if endpoint == 1 else f"{slug}_{node_id}_e{endpoint}"
        candidate, counter = name, 2
        while candidate in taken:
            candidate = f"{name}_{counter}"
            counter += 1
        return candidate

    def _device_for(self, candidate: dict[str, Any], devices: list[Device]) -> Device:
        channel = max((d.supla_channel for d in devices), default=-1) + 1
        kind = candidate.get("type") or "onoff"
        if channel > MAX_SUPLA_CHANNEL:
            raise ManagerError("wyczerpano numery kanałów SUPLA (0–127)")
        node = self.core.nodes.get(candidate["node_id"], {"attributes": {}})
        label = node["attributes"].get("0/40/5")
        local = self._local_name(candidate["node_id"], candidate["endpoint"]) if kind != "meter" else None
        # nazwa całego węzła (pole „Nazwa” przy parowaniu, nazwa urządzenia jeszcze nieobsługiwanego)
        local = local or self._local_name(candidate["node_id"], 0)
        caption = str(local or label or candidate["product"] or "")
        if kind in sensor.SENSOR_TYPES and len({k for k, _ in sensor.slots(node["attributes"])}) > 1:
            caption = f"{caption}{SENSOR_CAPTION_SUFFIX[kind]}"  # kilka czujników jednego urządzenia: odróżniamy je nazwą
        measurements: tuple[str, ...] = ()
        if kind == "meter":
            caption = f"{caption} — licznik" if caption else "Licznik energii"
            measurements = meter.detect(node["attributes"], candidate["endpoint"])
        elif kind in sensor.SENSOR_TYPES:
            measurements = sensor.detect(node["attributes"], kind, candidate["endpoint"])
        return Device(
            name=self._new_name(
                candidate["product"], candidate["node_id"], candidate["endpoint"], {d.name for d in devices}, kind
            ),
            node_id=candidate["node_id"],
            endpoint=candidate["endpoint"],
            type=kind,
            supla_channel=channel,
            caption=caption or None,
            measurements=measurements,
            endpoint_down=candidate.get("endpoint_down") if kind == relay_cover.RELAY_COVER_TYPE else None,
        )

    def _local_name(self, node_id: int, endpoint: int | None) -> str | None:
        for named_node, named_endpoint, caption in self.config.names:
            if (named_node, named_endpoint) == (node_id, endpoint or 0):
                return caption
        return None

    async def _apply(
        self,
        devices: list[Device],
        no_channel: list[tuple[int, int]] | None = None,
        names: list[tuple[int, int, str]] | None = None,
        regenerate: bool = True,
    ) -> None:
        devices = link_meter_captions(devices)
        check_devices(devices)
        old_topics = set(self.core.set_topics)
        new_config = dataclasses.replace(self.config, devices=tuple(devices))
        # Nazwa lokalna dotyczy tylko endpointu bez kanału: po dodaniu kanału żyje w jego `caption`.
        own = {(d.node_id, d.endpoint) for d in devices if d.has_node and d.type != "meter"}
        own |= {(d.node_id, d.endpoint_down) for d in devices if d.endpoint_down is not None}
        kept = [n for n in (self.config.names if names is None else names) if (n[0], n[1]) not in own]
        new_config = dataclasses.replace(new_config, names=tuple(kept))
        if no_channel is not None:
            new_config = dataclasses.replace(new_config, no_channel=tuple(dict.fromkeys(no_channel)))
        if self.config_path is not None:
            save_config(new_config, self.config_path)  # najpierw plik: nieudany zapis niczego nie zmienia
        self.config = new_config
        old_topics = set(self.core.set_topics)
        self._extras = ()
        self.core.set_devices(self.config.devices)
        mqtt = self.mqtt
        if mqtt is not None:
            for topic in self.core.set_topics:
                if topic not in old_topics:
                    await mqtt.subscribe(topic, qos=1)
            await self.core.publish_all()
        await self.refresh_runtime(old_topics)
        if regenerate:
            self.regenerate_supla()

    async def auto_add(self) -> list[Device]:
        """Dopisuje jako kanały wszystkie obsługiwane, niezmapowane endpointy."""
        added: list[Device] = []
        if self.config.auto_add:
            try:
                added = await self._auto_add()
            except (ManagerError, ConfigError, OSError) as err:
                # Nie zatrzymujemy łącznika — istniejące kanały mają działać dalej.
                self.supla_error = f"Nie udało się dopisać nowego urządzenia: {err}"
                log.error(self.supla_error)
        await self.refresh_runtime()
        return added

    async def _auto_add(self) -> list[Device]:
        async with self._change_lock:
            devices = list(self.config.devices)
            added: list[Device] = []
            for candidate in self.candidates():
                held = self._known_before_commission
                if held is not None and candidate["node_id"] not in held:
                    continue  # o tym węźle zdecyduje wynik trwającego parowania
                if candidate["supported"]:
                    dev = self._device_for(candidate, devices)
                    devices.append(dev)
                    added.append(dev)
            if added:
                await self._apply(devices)
                for dev in added:
                    log.info(
                        "dodano kanał SUPLA %d: %s (węzeł %d, endpoint %d)",
                        dev.supla_channel, dev.name, dev.node_id, dev.endpoint,
                    )
            return added

    async def add_device(
        self, node_id: int, endpoint: int, kind: str | None = None, endpoint_down: int | None = None
    ) -> Device:
        async with self._change_lock:
            for candidate in self.candidates():
                if (
                    candidate["node_id"] == node_id
                    and candidate["endpoint"] == endpoint
                    and (kind is None or candidate.get("type") == kind)
                    # roleta na dwóch przekaźnikach powstaje tylko na wyraźne żądanie, nigdy jako domyślny wybór
                    and (candidate.get("type") != relay_cover.RELAY_COVER_TYPE or kind == relay_cover.RELAY_COVER_TYPE)
                    and (endpoint_down is None or candidate.get("endpoint_down") == endpoint_down)
                ):
                    break
            else:
                raise ManagerError("nie ma takiego wolnego endpointu z obsługiwanym klastrem")
            if not candidate["supported"] and not candidate.get("manual"):
                raise ManagerError(f"tego urządzenia nie można jeszcze dodać: {candidate['reason']}")
            devices = list(self.config.devices)
            dev = self._device_for(candidate, devices)
            kept = [t for t in self.config.no_channel if t not in ((node_id, endpoint), (node_id, dev.endpoint_down))]
            await self._apply(devices + [dev], kept)
            return dev

    # --- grupy świateł ------------------------------------------------------

    def lights(self) -> list[dict[str, Any]]:
        """Światła, które mogą należeć do grupy (także te już w grupach); `kind` to rodzaj grupy, do której pasują."""
        own = {(d.node_id, d.endpoint): d for d in self.config.devices if d.type in SINGLE_LIGHTS}
        kind_of = {member: group for group, member in GROUP_MEMBER_TYPE.items()}
        found: dict[tuple[int, int], dict[str, Any]] = {}
        for node_id, node in sorted(self.core.nodes.items()):
            attrs = node["attributes"]
            for endpoint in onoff_endpoints(attrs):
                member_type = endpoint_type(attrs, endpoint)
                if member_type not in kind_of:
                    continue
                dev = own.get((node_id, endpoint))
                label = (dev.caption or dev.name) if dev else str(
                    self._local_name(node_id, endpoint) or attrs.get("0/40/5") or attrs.get("0/40/3") or "Światło"
                )
                found[(node_id, endpoint)] = {
                    "kind": kind_of[member_type],
                    "label": label,
                    "available": bool(node["available"]),
                    "supla_channel": dev.supla_channel if dev else None,
                }
        for group in self.groups():
            for target in group.members:
                found.setdefault(
                    target,
                    {"kind": group.type, "label": "nieznane urządzenie", "available": False, "supla_channel": None},
                )
        return [
            {"node_id": str(node_id), "endpoint": endpoint, **info}
            for (node_id, endpoint), info in sorted(found.items())
        ]

    def _check_members(
        self, members: list[tuple[int, int]], current: tuple[tuple[int, int], ...] = (), kind: str = GROUP_TYPE
    ) -> list[tuple[int, int]]:
        members = list(dict.fromkeys(members))
        if len(members) > MAX_GROUP_MEMBERS:
            raise ManagerError(f"grupa może mieć najwyżej {MAX_GROUP_MEMBERS} świateł")
        for node_id, endpoint in members:
            if (node_id, endpoint) in current:
                continue  # światło już w grupie zostaje, nawet gdy chwilowo nie odpowiada
            node = self.core.nodes.get(node_id)
            if node is None or endpoint_type(node["attributes"], endpoint) != GROUP_MEMBER_TYPE[kind]:
                raise ManagerError(
                    f"węzeł {node_id} endpoint {endpoint} nie jest światłem z regulacją jasności i bieli (bez koloru)"
                )
        return members

    def _find_group(self, name: str) -> Device:
        for group in self.groups():
            if group.name == name:
                return group
        raise ManagerError(f"nie ma grupy {name}")

    def _no_channel_after(self, devices: list[Device], released: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Lista "bez kanału" po zmianie składu grup.

        Światło wyjęte z grupy nie dostaje kanału samo (kanał jest nieusuwalny) - trafia na listę
        i czeka na decyzję w panelu. Światło należące do jakiejś grupy na liście być nie musi.
        """
        grouped = {t for d in devices if d.type in GROUP_TYPES for t in d.members}
        own = {(d.node_id, d.endpoint) for d in devices if d.type in SINGLE_LIGHTS}
        result = [t for t in self.config.no_channel if t not in grouped]
        result += [t for t in released if t not in grouped and t not in own]
        return result

    def _next_channel(self, devices: list[Device]) -> int:
        channel = max((d.supla_channel for d in devices), default=-1) + 1
        if channel > MAX_SUPLA_CHANNEL:
            raise ManagerError("wyczerpano numery kanałów SUPLA (0–127)")
        return channel

    async def create_group(self, caption: str, members: list[tuple[int, int]], kind: str = GROUP_TYPE) -> Device:
        """Tworzy grupę świateł. Trwały kanał SUPLA powstaje dopiero z pierwszym światłem."""
        caption = caption.strip()[:100]
        if not caption:
            raise ManagerError("podaj nazwę grupy")
        async with self._change_lock:
            devices = list(self.config.devices)
            if kind not in GROUP_TYPES:
                raise ManagerError("nieznany rodzaj grupy")
            checked = tuple(self._check_members(members, (), kind))
            channel = self._next_channel(devices) if checked else NO_CHANNEL
            taken = {d.name for d in devices} | {d.name for d in self._extras}
            counter = 1
            while (name := f"grupa_{counter}") in taken:
                counter += 1
            group = Device(
                name=name,
                node_id=0,
                endpoint=0,
                type=kind,
                supla_channel=channel,
                caption=caption,
                members=checked,
            )
            devices.append(group)
            await self._apply(devices, self._no_channel_after(devices, []))
            log.info("utworzono grupę świateł %s (%d świateł, kanał SUPLA: %s)", name, len(checked), channel if checked else "jeszcze nie")
            return group

    async def set_group_members(self, name: str, members: list[tuple[int, int]]) -> Device:
        async with self._change_lock:
            return await self._set_group_members(name, members)

    async def _set_group_members(self, name: str, members: list[tuple[int, int]]) -> Device:
        group = self._find_group(name)
        checked = tuple(self._check_members(members, group.members, group.type))
        updated = dataclasses.replace(group, members=checked)
        if group.supla_channel == NO_CHANNEL and checked:
            # Pierwsze światło: dopiero teraz grupa zajmuje (nieusuwalny) kanał SUPLA.
            updated = dataclasses.replace(updated, supla_channel=self._next_channel(list(self.config.devices)))
            log.info("dodano kanał SUPLA %d: grupa świateł %s", updated.supla_channel, name)
        devices = [updated if d is group else d for d in self.config.devices]
        released = [t for t in group.members if t not in checked]
        await self._apply(devices, self._no_channel_after(devices, released))
        log.info("grupa %s: %d świateł", name, len(checked))
        return updated

    def _find(self, name: str) -> Device:
        for dev in self.core.devices:
            if dev.name == name:
                return dev
        raise ManagerError(f"nie ma urządzenia {name}")

    # --- kanały wirtualne ---------------------------------------------------

    def virtual_count(self) -> int:
        """Czynne kanały wirtualne (wolne kanały po usuniętych się nie liczą)."""
        return sum(1 for d in self.config.devices if d.type in virtual.VIRTUAL_TYPES and not d.detached)

    async def create_virtual(self, kind: str, caption: str = "") -> tuple[Device, bool]:
        """Tworzy kanał wirtualny; zwraca (kanał, czy przejęto wolny kanał).

        Najpierw przejmuje wolny kanał po usuniętym kanale wirtualnym tego samego rodzaju (najniższy numer):
        typ kanału SUPLA się nie zmienia, więc konfiguracja supla-device zostaje bez zmian. Dopiero gdy
        takiego nie ma, dopisuje nowy, trwały kanał na końcu.
        """
        if kind not in virtual.VIRTUAL_TYPES:
            raise ManagerError("nieznany rodzaj kanału wirtualnego")
        caption = caption.strip()[:MAX_CAPTION_LEN]
        async with self._change_lock:
            if self.virtual_count() >= virtual.MAX_VIRTUAL:
                raise ManagerError(f"osiągnięto limit {virtual.MAX_VIRTUAL} kanałów wirtualnych - usuń nieużywany")
            devices = list(self.config.devices)
            same_kind = [d for d in devices if d.type == kind]
            free = sorted((d for d in same_kind if d.detached), key=lambda d: d.supla_channel)
            caption = caption or f"{virtual.DEFAULT_CAPTION[kind]} {len(same_kind) + 1 - len(free)}"
            if free:
                slot = free[0]
                dev = dataclasses.replace(slot, detached=False, caption=caption)
                self.core.forget_virtual(slot)  # nowy kanał zaczyna jako wyłączony
                await self._apply([dev if d is slot else d for d in devices], regenerate=False)
                log.info("kanał wirtualny %s (%s) przejął wolny kanał SUPLA %d", dev.name, kind, dev.supla_channel)
                return dev, True
            taken = {d.name for d in devices} | {d.name for d in self._extras}
            counter = 1
            while (name := f"wirtualny_{counter}") in taken:
                counter += 1
            dev = Device(
                name=name, node_id=0, endpoint=0, type=kind, supla_channel=self._next_channel(devices), caption=caption
            )
            self.core.forget_virtual(dev)  # pozostałość po ręcznej edycji pliku stanu
            await self._apply(devices + [dev])
            log.info("dodano kanał SUPLA %d: kanał wirtualny %s (%s)", dev.supla_channel, name, kind)
            return dev, False

    async def remove_virtual(self, name: str) -> Device:
        """Usuwa kanał wirtualny. Kanał SUPLA zostaje jako wolny (`detached`, offline) dla następnego kanału tego rodzaju."""
        async with self._change_lock:
            target = self._find(name)
            if target.type not in virtual.VIRTUAL_TYPES:
                raise ManagerError("to nie jest kanał wirtualny")
            if target.detached:
                raise ManagerError("ten kanał wirtualny jest już usunięty")
            freed = dataclasses.replace(target, detached=True, caption=None)
            # Konfiguracja supla-device się nie zmienia (ten sam kanał i tematy); kanał przechodzi w offline.
            await self._apply([freed if d is target else d for d in self.config.devices], regenerate=False)
            self.core.forget_virtual(freed)
            log.info("usunięto kanał wirtualny %s - kanał SUPLA %d zostaje wolny (offline)", name, freed.supla_channel)
            return freed

    async def set_light(
        self, name: str, brightness: int | None, temperature: int | None, color: str | None = None
    ) -> None:
        dev = self._find(name)
        if dev.type not in LIGHT_TYPES:
            raise ManagerError("to urządzenie nie jest światłem")
        if color is not None and dev.type not in RGB_KINDS:
            raise ManagerError("to światło nie ma regulacji koloru")
        if temperature is not None and dev.type == virtual.VIRTUAL_DIMMER:
            raise ManagerError("ściemniacz nie ma regulacji bieli")
        if dev.detached:
            raise ManagerError("to wolny kanał bez źródła - nie przyjmuje poleceń")
        if dev.type in RGB_KINDS:
            rgb = None
            if color is not None:
                if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    raise ManagerError("kolor ma mieć postać #rrggbb")
                rgb = (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))
            done = await self.core.set_light_rgb(dev, brightness, temperature, rgb)
        else:
            done = await self.core.set_light(dev, brightness, temperature)
        if not done:
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne lub błąd Matter")

    async def set_cover(self, name: str, command: str | None = None, position: int | None = None) -> None:
        """Roleta z panelu: `command` open / close / stop albo `position` 0 (otwarta) - 100 (zamknięta)."""
        dev = self._find(name)
        if dev.type == relay_cover.RELAY_COVER_TYPE:
            await self._set_relay_cover(dev, command, position)
            return
        if dev.type != cover.COVER_TYPE:
            raise ManagerError("to urządzenie nie jest roletą")
        target: str | int
        if command is not None:
            if command not in (cover.OPEN, cover.CLOSE, cover.STOP):
                raise ManagerError("dozwolone komendy rolety: open, close, stop")
            target = command
        elif position is not None:
            if not 0 <= position <= 100:
                raise ManagerError("pozycja rolety: 0 (otwarta) - 100 (zamknięta)")
            current = self.core.cover_state(dev)
            if 0 < position < 100 and current is not None and not current["can_position"]:
                raise ManagerError("ta roleta nie obsługuje ustawiania pozycji - tylko otwórz, zamknij i stop")
            target = position
        else:
            raise ManagerError("podaj komendę albo pozycję rolety")
        if not await self.core.set_cover(dev, target):
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne lub błąd Matter")

    async def _set_relay_cover(self, dev: Device, command: str | None, position: int | None) -> None:
        """Roleta na dwóch przekaźnikach: polecenie trafia do silnika czasowego w supla-device."""
        target: str | int
        if command is not None:
            if command not in (cover.OPEN, cover.CLOSE, cover.STOP):
                raise ManagerError("dozwolone komendy rolety: open, close, stop")
            target = command
        elif position is not None:
            if not 0 <= position <= 100:
                raise ManagerError("pozycja rolety: 0 (otwarta) - 100 (zamknięta)")
            target = position
        else:
            raise ManagerError("podaj komendę albo pozycję rolety")
        if self.core.relay_states(dev) is None:
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne")
        current = self.core.relay_cover_state(dev)
        if current is None:
            raise ManagerError(
                "supla-device nie raportuje stanu tej rolety - pozycję liczy i przekaźnikami steruje supla-device, "
                "sprawdź konto SUPLA i kontener supla"
            )
        if isinstance(target, int) and 0 < target < 100 and not current["can_position"]:
            raise ManagerError("ustaw czasy otwierania i zamykania w SUPLA Cloud - do tego czasu tylko otwórz, zamknij i stop")
        if not await self.core.set_relay_cover(dev, target):
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne albo supla-device nie odpowiada")

    async def identify(self, name: str) -> None:
        dev = self._find(name)
        if not self.core.can_identify(dev):
            raise ManagerError("to urządzenie nie obsługuje identyfikacji albo jest niedostępne")
        if not await self.core.identify(dev):
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne lub błąd Matter")

    async def set_startup(self, name: str, mode: str) -> None:
        dev = self._find(name)
        if mode not in ("previous", "on", "off"):
            raise ManagerError("dozwolone: previous, on, off")
        if not self.core.can_set_startup(dev):
            raise ManagerError("to urządzenie nie obsługuje tego ustawienia albo jest niedostępne")
        if not await self.core.set_startup(dev, mode):
            raise ManagerError("nie udało się zapisać ustawienia - urządzenie niedostępne lub błąd Matter")

    async def set_caption(self, name: str, caption: str) -> None:
        async with self._change_lock:
            target = self._find(name)
            if target.detached:
                raise ManagerError("to wolny kanał bez źródła - nazwę dostanie kanał, który go przejmie")
            if target.supla_channel == NO_CHANNEL and target.type not in GROUP_TYPES:
                await self._set_name(target.node_id, target.endpoint, caption)
                return
            if target.type == "meter" and any(
                d.type == "onoff" and d.node_id == target.node_id for d in self.config.devices
            ):
                raise ManagerError("nazwa licznika wynika z nazwy gniazdka — zmień nazwę gniazdka")
            caption = caption.strip()[:MAX_CAPTION_LEN]
            devices = [
                dataclasses.replace(d, caption=caption or None) if d is target else d
                for d in self.config.devices
            ]
            # Nazwa jest lokalna: nie przebudowujemy konfiguracji SUPLA (to restartowałoby
            # supla-device). Do SUPLA trafi jako nazwa początkowa przy najbliższym generowaniu
            # pliku - nowy kanał, zmiana konta lub serwera, start łącznika.
            await self._apply(devices, regenerate=False)

    async def set_cloud_id(self, name: str, cloud_id: int | None, fill_others: bool = False) -> None:
        """Zapisuje identyfikator kanału w SUPLA Cloud (do odnośnika w panelu).

        `fill_others`: pozostałym kanałom bez identyfikatora nadaje kolejne numery względem
        podanego. Kanały jednego urządzenia zwykle dostają w Cloud kolejne identyfikatory, ale to
        tylko przypuszczenie - każdy można potem poprawić osobno.
        """
        if cloud_id is not None and not 1 <= cloud_id <= 2**31:
            raise ManagerError("identyfikator kanału to liczba z adresu w SUPLA Cloud (…/channels/LICZBA)")
        async with self._change_lock:
            target = self._find(name)
            if target.supla_channel == NO_CHANNEL:
                raise ManagerError("to urządzenie nie ma kanału SUPLA")
            devices = []
            for dev in self.config.devices:
                if dev is target:
                    dev = dataclasses.replace(dev, cloud_id=cloud_id)
                elif fill_others and cloud_id and dev.cloud_id is None and dev.supla_channel != NO_CHANNEL:
                    guess = cloud_id + dev.supla_channel - target.supla_channel
                    if guess >= 1:
                        dev = dataclasses.replace(dev, cloud_id=guess)
                devices.append(dev)
            await self._apply(devices, regenerate=False)

    async def set_name(self, node_id: int, endpoint: int, caption: str) -> None:
        """Lokalna nazwa endpointu bez kanału SUPLA (światło z grupy, urządzenie nieobsługiwane)."""
        async with self._change_lock:
            await self._set_name(node_id, endpoint, caption)

    async def _set_name(self, node_id: int, endpoint: int, caption: str) -> None:
        if node_id not in self.core.nodes:
            raise ManagerError(f"matter-server nie zna węzła {node_id}")
        caption = caption.strip()[:MAX_CAPTION_LEN]
        names = [n for n in self.config.names if (n[0], n[1]) != (node_id, endpoint)]
        if caption:
            names.append((node_id, endpoint, caption))
        await self._apply(list(self.config.devices), names=names, regenerate=False)

    async def device_command(self, name: str, command: str) -> None:
        mapped = {"on": "On", "off": "Off", "toggle": "Toggle"}.get(command)
        if mapped is None:
            raise ManagerError("nieznana komenda")
        if self._find(name).type == "meter" or self._find(name).type in sensor.SENSOR_TYPES:
            raise ManagerError("ten rodzaj urządzenia nie przyjmuje komend")
        if self._find(name).type in (cover.COVER_TYPE, relay_cover.RELAY_COVER_TYPE):
            raise ManagerError("roletą steruje się komendami otwórz, zamknij, stop i pozycją")
        if self._find(name).detached:
            raise ManagerError("to wolny kanał bez źródła - nie przyjmuje poleceń")
        if not await self.core.send_command(self._find(name), mapped):
            raise ManagerError("komenda nie została wykonana — urządzenie niedostępne lub błąd Matter")

    # --- SUPLA --------------------------------------------------------------

    def _load_account(self) -> None:
        if self._account_path is None or not self._account_path.exists():
            return
        try:
            data = json.loads(self._account_path.read_text(encoding="utf-8"))
            self._supla_server = str(data["server"])
            self._supla_mail = str(data["mail"])
        except (OSError, ValueError, KeyError, TypeError) as err:
            log.error("nie można odczytać %s: %s", self._account_path, err)

    async def set_supla_account(self, server: str, mail: str) -> None:
        server = server.strip().lower()
        mail = mail.strip()
        if not _HOSTNAME.fullmatch(server):
            raise ManagerError("adres serwera SUPLA ma postać np. svr12.supla.org (bez https:// i portu)")
        if not _MAIL.fullmatch(mail):
            raise ManagerError("podaj adres e-mail konta SUPLA")
        async with self._change_lock:
            if self._account_path is not None:
                try:
                    self._account_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self._account_path.with_name(self._account_path.name + ".tmp")
                    tmp.write_text(json.dumps({"server": server, "mail": mail}) + "\n", encoding="utf-8")
                    os.chmod(tmp, 0o600)
                    tmp.replace(self._account_path)
                except OSError as err:
                    raise ManagerError(f"nie można zapisać danych konta: {err}") from err
            if (server, mail) != (self._supla_server, self._supla_mail) and any(
                d.cloud_id is not None for d in self.config.devices
            ):
                # Inne konto lub serwer: kanały dostaną tam nowe identyfikatory.
                await self._apply(
                    [dataclasses.replace(d, cloud_id=None) for d in self.config.devices], regenerate=False
                )
            self._supla_server, self._supla_mail = server, mail
            self.supla_error = None
            self.regenerate_supla()

    def regenerate_supla(self) -> None:
        if self.supla_output is None or not any(d.supla_channel != NO_CHANNEL for d in self.config.devices):
            return
        if not self._supla_server or not self._supla_mail:
            self.supla_error = "Nie podano konta SUPLA — wpisz serwer i e-mail w sekcji „Konto SUPLA”. Kanały powstaną po zapisaniu."
            log.warning(self.supla_error)
            return
        try:
            write_supla_config(self.config, self.supla_output, self._supla_server, self._supla_mail)
            self.supla_error = None
        except (ChannelConflictError, ConfigError, ValueError, OSError) as err:
            self.supla_error = str(err)
            log.error("konfiguracja SUPLA: %s", err)

    # --- sieć Wi-Fi dla urządzeń Matter over Wi-Fi ---------------------------

    def _wifi_file_mtime(self) -> tuple[int, int, int] | None:
        """Znacznik wersji pliku (czas, i-węzeł, rozmiar): zapis atomowy zawsze zmienia i-węzeł."""
        try:
            st = self._wifi_path.stat() if self._wifi_path is not None else None
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_ino, st.st_size) if st is not None else None

    def _load_wifi(self) -> None:
        self._wifi_mtime = self._wifi_file_mtime()
        try:
            self._wifi = wifi.load(self._wifi_path)
        except wifi.WifiError as err:
            self._wifi = None
            self.wifi_error = str(err)
            log.error("sieć Wi-Fi: %s", err)
            return
        if self._wifi is not None:
            logs.add_secret(self._wifi.secret)

    def _refresh_wifi(self) -> None:
        """Plik mógł zmienić polecenie `m2s-bridge set-wifi-credentials` - wtedy wczytujemy go ponownie."""
        if self._wifi_file_mtime() != self._wifi_mtime:
            self._wifi_synced = False
            self.wifi_error = None
            self._load_wifi()

    def wifi_view(self) -> dict[str, Any]:
        """Stan dla panelu - bez hasła."""
        self._refresh_wifi()
        info = self.server_info
        return {
            "ssid": self._wifi.ssid if self._wifi else "",
            "password_set": self._wifi is not None,
            "controller_set": bool(info.get("wifi_credentials_set")),
            "controller_ssid": info.get("wifi_ssid") or "",
            "synced": self._wifi_synced,
            "error": self.wifi_error,
        }

    async def sync_wifi(self, client: Any) -> None:
        """Po połączeniu z kontrolerem: przekazuje zapisaną sieć, jeśli kontroler jej nie ma albo ma inną.

        Kontroler sam trzyma dane w `data/matter`, ale łącznik przekazuje je raz na swoje uruchomienie
        (hasło mogło się zmienić przy tej samej nazwie sieci) i zawsze, gdy kontroler zgłasza inną sieć.
        Błąd kontrolera nie zatrzymuje łącznika - widać go w panelu.
        """
        self._refresh_wifi()
        creds = self._wifi
        if creds is None:
            return
        info = client.server_info if isinstance(getattr(client, "server_info", None), dict) else self.server_info
        matches = bool(info.get("wifi_credentials_set")) and info.get("wifi_ssid") == creds.ssid
        if self._wifi_synced and matches:
            return
        try:
            await client.command("set_wifi_credentials", ssid=creds.ssid, credentials=creds.secret)
        except MatterError as err:
            self.wifi_error = f"kontroler odrzucił dane sieci Wi-Fi: {err.details or err.error_code}"
            log.warning("sieć Wi-Fi: %s", self.wifi_error)
            return
        self._wifi_synced, self.wifi_error = True, None
        log.info("sieć Wi-Fi „%s” przekazana kontrolerowi Matter", creds.ssid)

    async def set_wifi(self, ssid: str, password: str) -> bool:
        """Zapisuje sieć Wi-Fi; zwraca True, gdy kontroler już ją dostał (False: dostanie po połączeniu).

        Puste hasło przy niezmienionej nazwie sieci zostawia zapisane hasło (panel go nie zna).
        """
        current = self._wifi
        if not password and current is not None and ssid.strip() == current.ssid:
            password = current.secret
        try:
            creds = wifi.validate(ssid, password)
        except wifi.WifiError as err:
            raise ManagerError(str(err)) from None
        async with self._change_lock:
            client = self.matter_client
            sent = False
            if client is not None:
                # najpierw kontroler: odrzucone dane nie trafiają do pliku
                try:
                    await client.command("set_wifi_credentials", ssid=creds.ssid, credentials=creds.secret)
                    sent = True
                except MatterError as err:
                    raise ManagerError(f"kontroler odrzucił dane sieci Wi-Fi: {err.details or err.error_code}") from None
                except MatterConnectionError:
                    sent = False
            if self._wifi_path is not None:
                try:
                    wifi.save(self._wifi_path, creds)
                except OSError as err:
                    raise ManagerError(f"nie można zapisać danych sieci Wi-Fi: {err.strerror or err}") from None
            logs.add_secret(creds.secret)
            self._wifi, self._wifi_synced, self.wifi_error = creds, sent, None
            self._wifi_mtime = self._wifi_file_mtime()
        log.info(
            "sieć Wi-Fi „%s” zapisana%s", creds.ssid, "" if sent else " - kontroler dostanie ją po połączeniu"
        )
        return sent

    async def clear_wifi(self) -> None:
        """Usuwa sieć Wi-Fi z łącznika i z kontrolera (wymaga połączenia z kontrolerem)."""
        async with self._change_lock:
            try:
                await self._client().command("remove_wifi_credentials")
            except (MatterError, MatterConnectionError) as err:
                raise ManagerError(f"nie udało się usunąć danych sieci Wi-Fi z kontrolera: {err}") from None
            try:
                wifi.remove(self._wifi_path)
            except OSError as err:
                raise ManagerError(f"nie można usunąć pliku z danymi sieci Wi-Fi: {err.strerror or err}") from None
            self._wifi, self._wifi_synced, self.wifi_error = None, False, None
            self._wifi_mtime = None
        log.info("sieć Wi-Fi usunięta z łącznika i kontrolera")

    # --- parowanie ----------------------------------------------------------

    def _client(self) -> Any:
        if self.matter_client is None:
            raise ManagerError("brak połączenia z matter-server")
        return self.matter_client

    async def set_thread_dataset(self, dataset: str) -> None:
        dataset = dataset.strip()
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2})+", dataset):
            raise ManagerError("dataset musi być ciągiem szesnastkowym (ot-ctl dataset active -x)")
        try:
            await self._client().command("set_thread_dataset", dataset=dataset)
        except (MatterError, MatterConnectionError) as err:
            raise ManagerError(str(err)) from err

    def start_commission(self, code: str, network_only: bool, target: str = TARGET_CHANNEL, name: str = "") -> None:
        """Paruje urządzenie w tle; `name` (opcjonalna) to nazwa lokalna nowych kanałów i endpointów."""
        code = code.strip()
        name = name.strip()[:MAX_CAPTION_LEN]
        if not code:
            raise ManagerError("podaj kod parowania")
        if self.commission_state["running"]:
            raise ManagerError("parowanie już trwa")
        target = target or TARGET_CHANNEL
        if target.startswith(TARGET_GROUP_PREFIX):
            self._find_group(target[len(TARGET_GROUP_PREFIX):])
        elif target not in (TARGET_CHANNEL, TARGET_NONE, TARGET_COVER_RELAYS):
            raise ManagerError("nieznany wybór przeznaczenia urządzenia")
        client = self._client()
        if target != TARGET_CHANNEL or name:
            # kanały nowego węzła powstają dopiero po zapisaniu wyboru i nazwy
            self._known_before_commission = set(self.core.nodes)
        log.info(
            "parowanie: start (%s, po sparowaniu: %s%s)",
            "urządzenie już w sieci" if network_only else "przez Bluetooth",
            target,
            ", z nazwą" if name else "",
        )
        self.commission_state = {"running": True, "message": "Parowanie trwa (do kilku minut)…", "error": None}
        self._commission_task = asyncio.create_task(self._commission(client, code, network_only, target, name))

    async def _commission(
        self, client: Any, code: str, network_only: bool, target: str = TARGET_CHANNEL, name: str = ""
    ) -> None:
        args: dict[str, Any] = {"code": code}
        if network_only:
            args["network_only"] = True
        try:
            node = await client.command("commission_with_code", timeout=COMMISSION_TIMEOUT_SEC, **args)
            node_id = node.get("node_id") if isinstance(node, dict) else None
            message = f"Sparowano węzeł {node_id}." if node_id is not None else "Sparowano."
            if name and node_id is not None:
                message += " " + await self._name_new_node(node_id, node, name)
            if target != TARGET_CHANNEL and node_id is not None:
                message += " " + await self._assign_new_node(node_id, node, target)
            self.commission_state = {"running": False, "message": message, "error": None}
            log.info("sparowano węzeł %s", node_id)
        except (MatterError, MatterConnectionError) as err:
            self.commission_state = {"running": False, "message": None, "error": str(err)}
            log.warning("parowanie nie powiodło się: %s", err)
        except (ManagerError, ConfigError, OSError) as err:
            self.commission_state = {
                "running": False,
                "message": None,
                "error": f"urządzenie sparowane, ale nie udało się go przypisać: {err}",
            }
            log.error("przypisanie po parowaniu nie powiodło się: %s", err)
        finally:
            if self._known_before_commission is not None:
                self._known_before_commission = None
                await self.auto_add()  # reszta endpointów nowego węzła idzie zwykłą drogą

    async def _new_node_attributes(self, node_id: int, node: Any) -> dict[str, Any]:
        """Atrybuty świeżo sparowanego węzła: z odpowiedzi na parowanie albo ze zdarzenia node_added."""
        attributes = node.get("attributes") if isinstance(node, dict) else None
        if not isinstance(attributes, dict) or not attributes:
            # Odpowiedź bez atrybutów: czekamy, aż węzeł dotrze zdarzeniem node_added.
            async with asyncio.timeout(NEW_NODE_WAIT_SEC):
                while not self.core.nodes.get(node_id, {}).get("attributes"):
                    await asyncio.sleep(0.2)
            attributes = self.core.nodes[node_id]["attributes"]
        if node_id not in self.core.nodes:
            self.core.nodes[node_id] = {"available": True, "attributes": dict(attributes)}
        return attributes

    def _pairing_names(self, node_id: int, attributes: dict[str, Any], name: str) -> list[tuple[int, int, str]]:
        """Nazwy lokalne z pola „Nazwa” przy parowaniu.

        Węzeł (endpoint 0) dostaje samą nazwę - z niej biorą nazwę kanały bez własnej nazwy endpointu
        (licznik bez gniazdka, czujnik). Przekaźniki, światła i rolety dostają nazwę na swoim endpoincie;
        przy kilku takich endpointach kolejne mają numer („Nazwa 2”). Czujniki tego samego endpointu
        rozróżnia dopisek rodzaju (`SENSOR_CAPTION_SUFFIX`), licznik gniazdka - „ — licznik”
        (`link_meter_captions`). Endpoint, który dostanie kanał, przenosi nazwę do `caption` kanału.
        """
        names = [(node_id, 0, name)]
        controls = sorted((set(onoff_endpoints(attributes)) | set(cover.endpoints(attributes))) - {0})
        for index, endpoint in enumerate(controls):
            names.append((node_id, endpoint, name if index == 0 else f"{name} {index + 1}"[:MAX_CAPTION_LEN]))
        for endpoint in sorted({e for _, e in sensor.slots(attributes)} - set(controls) - {0}):
            names.append((node_id, endpoint, name))
        return names

    async def _name_new_node(self, node_id: int, node: Any, name: str) -> str:
        """Zapisuje nazwę z formularza parowania dla świeżo sparowanego węzła (przed utworzeniem jego kanałów)."""
        try:
            attributes = await self._new_node_attributes(node_id, node)
        except TimeoutError:
            attributes = {}  # sama nazwa węzła; kanały i tak wezmą ją jako zapasową
        async with self._change_lock:
            fresh = self._pairing_names(node_id, attributes, name)
            targets = {(n, e) for n, e, _ in fresh}
            names = [n for n in self.config.names if (n[0], n[1]) not in targets] + fresh
            await self._apply(list(self.config.devices), names=names, regenerate=False)
        return f"Nazwa: „{name}”."

    async def _assign_new_node(self, node_id: int, node: Any, target: str) -> str:
        """Stosuje wybór z formularza parowania do świeżo sparowanego węzła; zwraca opis dla panelu."""
        attributes = await self._new_node_attributes(node_id, node)
        endpoints = onoff_endpoints(attributes)
        async with self._change_lock:
            held = [
                (node_id, e)
                for e in dict.fromkeys(
                    endpoints
                    + cover.endpoints(attributes)
                    + meter.endpoints(attributes)
                    + [e for _, e in sensor.slots(attributes)]
                )
            ]
            if target == TARGET_NONE:
                await self._apply(list(self.config.devices), list(self.config.no_channel) + held)
                return "Urządzenie zostaje bez kanału SUPLA; kanał można dodać z listy urządzeń."
            if target == TARGET_COVER_RELAYS:
                return await self._add_cover_relays(node_id, attributes, endpoints, held)
            group = self._find_group(target[len(TARGET_GROUP_PREFIX):])
            lights = [(node_id, e) for e in endpoints if endpoint_type(attributes, e) == GROUP_MEMBER_TYPE[group.type]]
            if not lights:
                return "To urządzenie nie trafiło do grupy (grupa przyjmuje tylko światła tego samego rodzaju, co jej dotychczasowe)."
            await self._set_group_members(group.name, list(group.members) + lights)
            return f"Światło dodane do grupy „{group.caption or group.name}”."

    async def _add_cover_relays(
        self, node_id: int, attributes: dict[str, Any], endpoints: list[int], held: list[tuple[int, int]]
    ) -> str:
        """Parowanie z wyborem "roleta na dwóch przekaźnikach": dwa najniższe przekaźniki = jeden kanał rolety.

        Pozostałe endpointy węzła (np. kolejne przekaźniki, licznik) idą potem zwykłą drogą (`auto_add`).
        Urządzenie bez dwóch przekaźników zostaje bez kanału - roleta nie powstaje.
        """
        mapped = self._mapped()
        relays = [e for e in endpoints if endpoint_type(attributes, e) == "onoff" and (node_id, e, "") not in mapped]
        pair = relay_cover.pick_endpoints(relays)
        if pair is None:
            await self._apply(list(self.config.devices), list(self.config.no_channel) + held)
            raise ManagerError(
                "urządzenie nie ma dwóch przekaźników, więc roleta nie powstała; zostaje bez kanału SUPLA "
                "(kanały można dodać z listy urządzeń)"
            )
        node = self.core.nodes.get(node_id, {"attributes": attributes})
        candidate = {
            "node_id": node_id,
            "endpoint": pair[0],
            "endpoint_down": pair[1],
            "type": relay_cover.RELAY_COVER_TYPE,
            "product": node["attributes"].get("0/40/3"),
        }
        devices = list(self.config.devices)
        dev = self._device_for(candidate, devices)
        kept = [t for t in self.config.no_channel if t not in ((node_id, pair[0]), (node_id, pair[1]))]
        await self._apply(devices + [dev], kept)
        log.info(
            "dodano kanał SUPLA %d: %s (roleta na dwóch przekaźnikach, węzeł %d, góra %d, dół %d)",
            dev.supla_channel, dev.name, node_id, pair[0], pair[1],
        )
        return (
            f"Roleta na dwóch przekaźnikach: kanał SUPLA {dev.supla_channel} (góra: endpoint {pair[0]}, "
            f"dół: endpoint {pair[1]}). Ustaw czasy otwierania i zamykania w SUPLA Cloud."
        )

    # --- diagnostyka --------------------------------------------------------

    def diagnostics(self, node_id: int, full: bool = False) -> dict[str, Any]:
        node = self.core.nodes.get(node_id)
        if node is None:
            raise ManagerError(f"matter-server nie zna węzła {node_id}")
        return build_diagnostics(node_id, node, full)

    # --- dane dla panelu ----------------------------------------------------

    def _device_view(self, dev: Device) -> dict[str, Any]:
        view = self._plain_view(dev)
        if dev.type in GROUP_TYPES:
            # Światła grupy z własnym widokiem (stan, suwaki, nazwa do komend) - panel pokazuje je pod grupą.
            by_target = {
                (d.node_id, d.endpoint): d for d in self.core.devices if d.type == GROUP_MEMBER_TYPE[dev.type]
            }
            members = []
            for node_id, endpoint in dev.members:
                member = by_target.get((node_id, endpoint))
                members.append(
                    {
                        "node_id": str(node_id),
                        "endpoint": endpoint,
                        "device": self._plain_view(member) if member else None,
                    }
                )
            view["members"] = members
            seen = [t for n, _ in dev.members if (t := self.core.last_seen(n)) is not None]
            view["last_seen"] = max(seen) if seen else None
        return view

    def _plain_view(self, dev: Device) -> dict[str, Any]:
        state = self.core.state_of(dev)
        attrs = self.core.nodes.get(dev.node_id, {}).get("attributes", {})
        view: dict[str, Any] = {
            "name": dev.name,
            "caption": dev.caption or "",
            # identyfikatory węzłów jako tekst: mogą przekraczać zakres liczb JavaScript
            "node_id": str(dev.node_id),
            "endpoint": dev.endpoint,
            "type": dev.type,
            "supla_channel": dev.supla_channel,
            "state": {1: "on", 0: "off"}.get(state, "unavailable"),
            # nazwa licznika wynika z nazwy gniazdka i nie jest edytowalna
            "can_identify": self.core.can_identify(dev),
            "can_command": self.core.accepts_commands(dev),
            "startup": self.core.startup_of(dev),
            "cloud_id": dev.cloud_id,
            "vendor": attrs.get("0/40/1"),
            "product": attrs.get("0/40/3"),
            "firmware": attrs.get("0/40/10"),
            "last_seen": self.core.last_seen(dev.node_id),
            "groups": [g.caption or g.name for g in self._groups_of((dev.node_id, dev.endpoint))]
            if dev.type in SINGLE_LIGHTS and dev.has_node
            else [],
            "caption_linked": dev.type == "meter"
            and dev.has_node
            and any(d.type == "onoff" and d.has_node and d.node_id == dev.node_id for d in self.config.devices),
            "virtual": dev.type in virtual.VIRTUAL_TYPES,
            "detached": dev.detached,
        }
        if dev.detached:
            # Kanał bez źródła: stały stan „wolny” (supla-device pokazuje go jako offline).
            view.update(state="free", can_command=False, last_seen=None)
            return view
        if dev.type in LIGHT_TYPES:
            current = self.core.light_state(dev)
            view["brightness"] = current["brightness"] if current else None
            view["temperature"] = current["temperature"] if current else None
            if dev.type in RGB_KINDS:
                view["mode"] = "color" if current and current["mode"] == light.MODE_COLOR else "white"
                view["color"] = "#%02x%02x%02x" % current["rgb"] if current else None  # type: ignore[str-format]
        if dev.type in GROUP_TYPES:
            view["members_available"] = sum(
                1 for member in self.core.members_of(dev) if self.core.light_state(member) is not None
            )
        if dev.type in sensor.SENSOR_TYPES:
            values = self.core.sensor_state(dev)
            view["state"] = "measuring" if values else "unavailable"
            view["sensor"] = values
        if dev.type == cover.COVER_TYPE:
            # pozycja 0 (otwarta) - 100 (zamknięta) albo -1, kierunek 0 stoi / 1 otwiera / 2 zamyka
            current = self.core.cover_state(dev)
            view["state"] = "ready" if current else "unavailable"
            view["cover"] = current
        if dev.type == relay_cover.RELAY_COVER_TYPE:
            # pozycja z raportu supla-device (silnik czasowy) albo None, gdy go brak; stan przekaźników z urządzenia
            relays = self.core.relay_states(dev)
            view["state"] = "ready" if relays else "unavailable"
            view["cover"] = self.core.relay_cover_state(dev)
            view["relays"] = {"up": relays[0], "down": relays[1]} if relays else None
            view["endpoint_down"] = dev.endpoint_down
        if dev.type == "meter":
            # jednostki jak w stanie MQTT: V, A, W, kWh, Hz
            values = self.core.meter_state(dev)
            view["state"] = "measuring" if values else "unavailable"
            view["meter"] = values
        return view

    def snapshot(self) -> dict[str, Any]:
        info = self.server_info
        # grupy bez kanału (jeszcze puste) na końcu listy
        devices = [
            self._device_view(d)
            for d in sorted(self.config.devices, key=lambda d: (d.supla_channel == NO_CHANNEL, d.supla_channel))
        ]
        extras = {(d.node_id, d.endpoint): self._device_view(d) for d in self._extras}
        candidates = []
        for c in self.candidates():
            item = {**c, "node_id": str(c["node_id"])}
            item["control"] = extras.get((c["node_id"], c["endpoint"]))
            candidates.append(item)
        return {
            "mqtt_connected": self.mqtt is not None,
            "matter_connected": self.core.matter is not None,
            "server": {
                "version": info.get("sdk_version"),
                "thread_dataset_set": bool(info.get("thread_credentials_set")),
                "bluetooth": bool(info.get("bluetooth_enabled")),
            },
            "wifi": self.wifi_view(),
            "auto_add": self.config.auto_add,
            "version": self.updates.info(),
            "supla": {"server": self._supla_server, "mail": self._supla_mail},
            "supla_error": self.supla_error
            or (None if self._supla_server and self._supla_mail else "Nie podano konta SUPLA — wpisz serwer i e-mail w sekcji „Konto SUPLA”."),
            "devices": devices,
            "virtual": {
                "count": self.virtual_count(),
                "limit": virtual.MAX_VIRTUAL,
                "error": self.core.virtual_error,
            },
            "lights": self.lights(),
            "candidates": candidates,
            "commission": self.commission_state,
        }

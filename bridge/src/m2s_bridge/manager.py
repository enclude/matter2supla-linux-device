# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Stan całego łącznika: lista urządzeń, automatyczne kanały, parowanie, dane dla panelu WWW."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiomqtt

from . import actions, cover, device_updates, energy, identity, light, logs, meter, notify, pairing_codes, pairing_dates, radios, relay_cover, remotes, rules, sensor, supla_identity, supla_status, thread_map, virtual, wifi
from . import device_settings as ds
from . import dtsu, midea, z2s
from . import replace as replacing
from .config import (
    GROUP_LIGHT_TYPES,
    GROUP_MEMBER_TYPE,
    MAX_TRANSITION,
    TRANSITION_TYPES,
    GROUP_TYPE,
    GROUP_TYPES,
    NO_CHANNEL,
    Config,
    ConfigError,
    Device,
    check_devices,
    ieee_of,
    is_zigbee,
    node_text,
    node_token,
    save_config,
    zigbee_key,
)
from .core import DIMMER_TYPE, LIGHT_TYPES, RGB_KINDS, RGB_TYPE, BridgeCore
from .diagnostics import build_diagnostics
from .matter_client import MatterConnectionError, MatterError
from .replace import ReplaceError, Slot
from .supla_config import (
    SUPLA_TYPES,
    ChannelConflictError,
    check_lock_file,
    forget_registration,
    load_lock,
    mark_registered,
    next_channel_number,
    restore_lock_text,
    retire_channels,
    set_hold_new,
    write_supla_config,
)
from .subdevices import METER_SUFFIX, SENSOR_CAPTION_SUFFIX
from .topics import set_topic
from .version import UpdateChecker
from .zigbee_model import BACKUP_NAME, LEVEL_LIMIT_RANGE, ZigbeeError, ZigbeeSettings, check_backup, z2m_names
from .zigbee_switch import SwitchError

log = logging.getLogger(__name__)

COMMISSION_TIMEOUT_SEC = 300
CLOUD_PERMIT_TIMEOUT_SEC = 4.0
ZIGBEE_JOIN_GRACE_SEC = 180  # po zamknięciu sieci urządzenie może jeszcze kończyć rozpoznanie (interview)
# Co zrobić z urządzeniem po sparowaniu: osobny kanał (domyślnie), bez kanału, `group:<nazwa>`
# albo roleta na dwóch przekaźnikach (dwa przekaźniki urządzenia jako jeden kanał rolety).
TARGET_CHANNEL = "channel"
TARGET_NONE = "none"
TARGET_COVER_RELAYS = relay_cover.RELAY_COVER_TYPE
TARGET_GROUP_PREFIX = "group:"
# Parowanie w trybie zamiany: nowe urządzenie przejmuje kanały wskazanego kanału (`replace:<nazwa kanału>`).
TARGET_REPLACE_PREFIX = "replace:"
NEW_NODE_WAIT_SEC = 15
MAX_CAPTION_LEN = 100  # nazwa lokalna: ten sam limit przy zmianie nazwy i w polu „Nazwa” przy parowaniu
MAX_GROUP_MEMBERS = 32
# Pojedyncze światła, które mogą mieć własny kanał SUPLA (do grup trafiają tylko rodzaje z GROUP_MEMBER_TYPE).
SINGLE_LIGHTS = ("light_cct", RGB_TYPE, DIMMER_TYPE)
# Typy urządzenia (Descriptor.DeviceTypeList) światła z samą jasnością: Dimmable Light. Tylko wtedy endpoint
# z LevelControl bez ColorControl dostaje kanał ściemniacza - kanał jest trwały, a LevelControl mają też
# np. niektóre gniazdka i wentylatory.
DIMMABLE_LIGHT_TYPES = (0x0101,)
LEVEL_CONTROL_CLUSTER = 8
# Rozpoznanie urządzenia sparowanego ponownie (odcisk certyfikatu DAC, identity.py).
IDENTITY_ATTEMPTS = 3  # urządzenie tuż po sparowaniu dołącza do sieci i bywa chwilę nieosiągalne
IDENTITY_TIMEOUT_SEC = 10
IDENTITY_RETRY_SEC = 3
FINGERPRINT_SCAN_SEC = 30  # co tyle zadanie w tle szuka węzłów bez odcisku
FINGERPRINT_RETRY_SEC = 600  # po nieudanym odczycie węzeł czeka tyle na następną próbę
REMOVE_NODE_TIMEOUT_SEC = 60
# Kanał pojedynczego światła zamieniany w grupę: ten sam typ kanału SUPLA.
LIGHT_TO_GROUP = {member: group for group, member in GROUP_MEMBER_TYPE.items()}

# Opis klastrów Matter w szczegółach urządzenia (Descriptor.ServerList); reszta jako numer.
MATTER_CLUSTER_NAMES = {
    3: "Identify", 4: "Groups", 5: "Scenes", 6: "OnOff", 8: "LevelControl", 29: "Descriptor", 30: "Binding",
    40: "BasicInformation", 42: "OtaSoftwareUpdateRequestor", 47: "PowerSource", 48: "GeneralCommissioning",
    49: "NetworkCommissioning", 51: "GeneralDiagnostics", 53: "ThreadNetworkDiagnostics", 59: "Switch",
    60: "AdministratorCommissioning", 62: "OperationalCredentials", 63: "GroupKeyManagement", 69: "BooleanState",
    144: "ElectricalPowerMeasurement", 145: "ElectricalEnergyMeasurement", 258: "WindowCovering",
    768: "ColorControl", 1026: "TemperatureMeasurement", 1029: "RelativeHumidityMeasurement",
    1030: "OccupancySensing", 1037: "CarbonDioxideConcentrationMeasurement", 1066: "Pm25ConcentrationMeasurement",
}

ACCOUNT_FILE_NAME = "account.json"
_HOSTNAME = re.compile(r"(?=.{4,64}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")
_MAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}")
_ONOFF_PATH = re.compile(r"^(\d+)/6/0$")
_SLUG = re.compile(r"[^a-z0-9]+")
_MATTER_DATA = Path("/matter-data")   # kopia katalogu kontrolera montowana tylko do odczytu
_MATTER_NODE_FILE = re.compile(r"[0-9a-f]{16}\.json", re.IGNORECASE)
_MATTER_NODE_FILE_LIMIT = 16 * 1024 * 1024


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


# Starsze wersje dopisywały rodzaj kanału po długim łączniku (np. „Pralka \u2014 licznik”); takie nazwy
# zostały w devices.yaml. Rozpoznajemy je, żeby zamienić dopisek na zwykły „-” zamiast dokładać drugi.
_OLD_DASH = " \u2014 "


def modernize_caption(caption: str | None) -> str | None:
    """Nazwa z dawnym dopiskiem (licznik, rodzaj czujnika) z dopiskiem w obecnej postaci; inne bez zmian."""
    if not caption:
        return caption
    for suffix in (METER_SUFFIX, *SENSOR_CAPTION_SUFFIX.values()):
        old = suffix.replace(" - ", _OLD_DASH, 1) if suffix else ""
        if old and caption.endswith(old):
            return caption[: -len(old)] + suffix
    return caption


def modernize_captions(devices: list[Device]) -> list[Device]:
    """Dawne dopiski w nazwach kanałów (patrz `modernize_caption`), a nazwy liczników od nazw gniazdek."""
    fixed = [
        dataclasses.replace(d, caption=modernize_caption(d.caption)) if modernize_caption(d.caption) != d.caption else d
        for d in devices
    ]
    return link_meter_captions(fixed)


class ManagerError(Exception):
    """Błąd operacji zleconej z panelu - treść trafia do użytkownika."""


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
    if light.level_path(endpoint) in attributes and _is_dimmable_light(attributes, endpoint):
        return DIMMER_TYPE
    return None


def _is_dimmable_light(attributes: dict[str, Any], endpoint: int) -> bool:
    """Endpoint opisany jako Dimmable Light i bez żadnego atrybutu ColorControl."""
    listed = attributes.get(f"{endpoint}/29/0")
    types = {item.get("0") for item in listed if isinstance(item, dict)} if isinstance(listed, list) else set()
    has_color = any(path.startswith(f"{endpoint}/{light.COLOR_CLUSTER}/") for path in attributes)
    return bool(types & set(DIMMABLE_LIGHT_TYPES)) and not has_color


def node_slots(attributes: dict[str, Any]) -> list[Slot]:
    """Funkcje węzła, które mogą obsłużyć kanał SUPLA (do zamiany urządzenia pod kanałem)."""
    slots = [Slot(kind, e) for e in onoff_endpoints(attributes) if (kind := endpoint_type(attributes, e))]
    slots += [Slot(cover.COVER_TYPE, e) for e in cover.endpoints(attributes) if cover.has_lift(attributes, e)]
    slots += [Slot("meter", e) for e in meter.endpoints(attributes)]
    slots += [Slot(kind, e) for kind, e in sensor.slots(attributes)]
    return slots


def node_endpoints(attributes: dict[str, Any]) -> list[int]:
    """Endpointy węzła, dla których `auto_add` mógłby utworzyć kanał (do listy „bez kanału”)."""
    return list(
        dict.fromkeys(
            onoff_endpoints(attributes)
            + cover.endpoints(attributes)
            + meter.endpoints(attributes)
            + [e for _, e in sensor.slots(attributes)]
        )
    )


@dataclass(frozen=True)
class ReplacePlan:
    """Wynik dopasowania nowego węzła do kanałów starego - jeszcze niezapisany."""

    devices: list[Device]
    no_channel: list[tuple[int, int]]
    message: str


class Manager:
    def __init__(
        self,
        config: Config,
        config_path: Path | None = None,
        supla_output: Path | None = None,
        supla_server: str = "",
        supla_mail: str = "",
        data_dir: Path | None = None,
    ):
        self.config = config
        self.config_path = config_path
        self._modernize_captions()
        self.supla_output = supla_output
        # Dane konta SUPLA: z panelu WWW (plik obok konfiguracji SUPLA, poza repozytorium),
        # a gdy go nie ma - ze zmiennych środowiskowych.
        self._supla_server = supla_server
        self._supla_mail = supla_mail
        self._account_path = supla_output.parent / ACCOUNT_FILE_NAME if supla_output else None
        self._load_account()
        # Stan rejestracji i raport konfliktu kanałów od supla-device (rozszerzenie m2s_device).
        self.supla_watch = supla_status.SuplaStatusWatcher(supla_output.parent if supla_output else None)
        self.supla_message: str | None = None  # ostatnie samoczynne wycofanie kanału (usunięcie w SUPLA Cloud)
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
        self._pending_subscriptions: set[str] = set()
        self.midea = midea.MideaService(config_path.parent / midea.FILE_NAME if config_path else None,
                                       self._midea_changed, self._save_midea_name)
        self.core.midea = self.midea
        self.dtsu = dtsu.DtsuService(config_path.parent / dtsu.FILE_NAME if config_path else None,
                                     self._dtsu_changed)
        self.core.dtsu = self.dtsu
        self._last_dtsu_sample: dtsu.Reading | None = None
        self.matter_client: Any = None
        self.server_info: dict[str, Any] = {}
        self._matter_had_nodes = False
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
        # Odciski egzemplarzy urządzeń (identity.py): rozpoznanie urządzenia sparowanego ponownie.
        self.fingerprints = identity.FingerprintStore(config_path.parent / identity.FILE_NAME if config_path else None)
        # Kiedy sparowano urządzenia Zigbee (pairing_dates.py); dla Matter datę podaje kontroler.
        self.paired_dates = pairing_dates.PairingDates(
            config_path.parent / pairing_dates.FILE_NAME if config_path else None
        )
        self._identity_checked: set[int] = set()  # nowe węzły już sprawdzone (z odciskiem albo bez)
        self._identity_pending: set[int] = set()  # trwa odczyt odcisku - `auto_add` czeka z kanałami
        self._fingerprint_retry: dict[int, float] = {}  # węzeł -> najbliższa próba odczytu (time.monotonic)
        # Zapisane kody parowania urządzeń Matter (pairing_codes.py) - na przyszłe parowanie, np. z nową bramką.
        self.pairing_codes = pairing_codes.PairingCodeStore(
            config_path.parent / pairing_codes.FILE_NAME if config_path else None
        )
        self._tasks: set[asyncio.Task[Any]] = set()
        self.identity_message: str | None = None  # ostatnie przejęcie kanałów poza parowaniem z panelu
        # Historia liczników energii (energy.py): baza w katalogu danych łącznika, bez niego tylko w pamięci.
        self.energy = energy.EnergyStore(data_dir / energy.DB_NAME if data_dir else None)
        self.thread_map = thread_map.ThreadMapService()  # mapa sieci Thread (thread_map.py)
        # Pudełka radiowe w sieci (radios.py): token w config/radios.json; nasłuch mDNS startuje runner.py.
        mdns = None if os.environ.get("M2S_RADIOS_MDNS", "1") == "0" else radios.MdnsDiscovery
        self.radios = radios.RadioService(
            radios.RadioStore(config_path.parent / radios.FILE_NAME if config_path else None), discovery_factory=mdns
        )
        self.radios.set_controller_dataset = self.set_thread_dataset
        self.radios.thread_node_count = self.thread_node_count
        self.thread_map.box_provider = self.radios.border_router_diagnostics
        # Akcje lokalne (actions.py): piloty (remotes.py) - przypisania w config/remotes.json.
        self.action_log = actions.ActionLog()
        self.runner = actions.ActionRunner(self.core)
        self.remotes = remotes.RemoteService(
            self.runner, remotes.RemoteStore(config_path.parent / remotes.FILE_NAME if config_path else None), self.action_log
        )
        self.remotes.nodes = lambda: self.core.nodes
        self.remotes.local_name = self._remote_local_name
        # Reguły lokalne (rules.py): config/rules.json; zmiana stanu w łączniku od razu je sprawdza.
        self.rules = rules.RuleEngine(
            self.runner, rules.RuleStore(config_path.parent / rules.FILE_NAME if config_path else None), self.action_log
        )
        self.core.change_listeners.append(self.rules.evaluate)
        # Powiadomienia Pushover (notify.py): klucze w config/pushover.json (0600), ustawienia w config/notify.json.
        self.notify = notify.NotifyService(config_path.parent if config_path else None, self.core)
        self.notify.node_label = self._node_title
        self.notify.channel_label = self._channel_title
        self.notify.remote_label = self._gesture_title
        self.notify.nodes_in_use = self._watched_nodes
        self.notify.supla_error = lambda: self.identity_error() or self.supla_error
        self.notify.version_info = self.updates.info
        self.rules.change_listeners.append(self.notify.on_sensor)
        self.remotes.gesture_listeners.append(self.notify.on_gesture)
        self.radios.listeners.append(self.notify.on_radio)
        # Aktualizacje firmware urządzeń Matter (device_updates.py): dostawca OTA wbudowany w kontroler,
        # zlecenie tylko z panelu, stan w config/device-updates.json. Urządzenia Zigbee na razie bez aktualizacji.
        self.device_updates = device_updates.DeviceUpdateService(
            device_updates.MatterBackend(lambda: self.matter_client),
            lambda: self.core.nodes,
            lambda: self.core.matter is not None,
            config_path.parent / device_updates.FILE_NAME if config_path else None,
        )
        self.device_updates.label = self._node_title
        self.device_updates.eligible = lambda node_id: not is_zigbee(node_id)
        self.device_updates.listeners.append(self.notify.on_device_update)
        # Sieć Zigbee (zigbee.py) - None, gdy łącznik działa bez niej; ustawiana w cli.py.
        self.zigbee: Any = None
        self.z2s = z2s.Importer()
        # Aktualizacje firmware urządzeń Zigbee (zigbee_updates.py) - tworzone w attach_zigbee.
        self.zigbee_updates: Any = None
        self.data_dir = data_dir
        # Otwarta sieć Zigbee z wyborem „po sparowaniu”: urządzenia spoza `known` czekają na ten wybór.
        self.zigbee_join_lock = asyncio.Lock()
        self.zigbee_join: dict[str, Any] | None = None

    def attach_zigbee(self, service: Any) -> None:
        """Podłącza sieć Zigbee: gotowe urządzenie (nowe albo po ponownym dołączeniu) -> wybór z panelu i kanały."""
        self.zigbee = service
        service.on_ready = self._zigbee_ready
        service.on_connected = self._zigbee_connected
        service.on_remote_event = lambda key, data, model: self.remotes.zigbee_event(
            key, data, model, model=model
        )
        self._attach_zigbee_updates(service)

    async def _zigbee_connected(self) -> None:
        if not await self.auto_add():
            self.regenerate_supla()

    def _attach_zigbee_updates(self, service: Any) -> None:
        """Aktualizacje firmware Zigbee: ustawienia i stan w config/zigbee-updates.json, pliki w data/bridge/zigbee-ota."""
        from . import zigbee_updates

        backend = None
        try:
            from .zigbee_ota import ZigpyOtaBackend
        except ImportError:   # obraz bez biblioteki zigpy (dodatek `zigbee` w pyproject.toml)
            log.info("aktualizacje Zigbee: brak biblioteki zigpy")
        else:
            ota_dir = self.data_dir / zigbee_updates.OTA_DIR_NAME if self.data_dir else None
            backend = ZigpyOtaBackend(service, ota_dir)
        updates = zigbee_updates.ZigbeeUpdateService(
            backend,
            lambda: bool(getattr(service, "running", False)),
            self.config_path.parent / zigbee_updates.FILE_NAME if self.config_path else None,
        )
        updates.label = self._node_title
        updates.battery = lambda node_id: remotes.battery_of((self.core.nodes.get(node_id) or {}).get("attributes") or {})
        updates.periodic = lambda: self.config.update_check
        updates.listeners.append(self.notify.on_device_update)
        self.zigbee_updates = updates

    def _modernize_captions(self) -> None:
        """Nazwy z dawnym długim łącznikiem w dopisku: poprawione w pamięci i od razu zapisane w devices.yaml."""
        devices = modernize_captions(list(self.config.devices))
        if [d.caption for d in devices] == [d.caption for d in self.config.devices]:
            return
        self.config = dataclasses.replace(self.config, devices=tuple(devices))
        if self.config_path is not None and self.config_path.exists():
            try:
                save_config(self.config, self.config_path)
                log.info("nazwy kanałów: dawny dopisek z długim łącznikiem zamieniony na „-”")
            except OSError as err:
                log.warning("nazwy kanałów: nie można zapisać %s: %s", self.config_path, err)

    # --- MQTT ---------------------------------------------------------------

    async def publish(self, topic: str, payload: str, retain: bool) -> None:
        mqtt = self.mqtt
        if mqtt is None:
            raise aiomqtt.MqttError("brak połączenia z brokerem MQTT")
        await mqtt.publish(topic, payload, qos=1, retain=retain)

    async def _dtsu_changed(self) -> None:
        if self.mqtt is not None:
            try:
                await self.core.publish_dtsu()
            except aiomqtt.MqttError:
                log.debug("DTSU: broker niedostępny, czekam na kolejny pomiar")

    def _dtsu_channel(self) -> int | None:
        return next((d.supla_channel for d in self.config.devices if d.type == dtsu.METER_TYPE), None)

    async def add_dtsu_channel(self) -> None:
        """Jedna jawna decyzja po uruchomieniu odczytów, niezależnie od auto_add."""
        async with self._change_lock:
            if self._dtsu_channel() is not None:
                return
            if self.dtsu.reading() is None:
                raise ManagerError("Zapisz ustawienia licznika DTSU i poczekaj na świeży pomiar.")
            devices = list(self.config.devices)
            number = self._next_channel(devices)
            name = dtsu.SOURCE_ID
            while any(d.name == name for d in devices):
                name += f"_{number}"
            devices.append(Device(name=name, node_id=0, endpoint=0, type=dtsu.METER_TYPE,
                                  supla_channel=number, caption="Licznik DTSU"))
            await self._apply(devices)

    async def _midea_changed(self, id_: str) -> None:
        if self.mqtt is not None:
            try:
                await self.core.publish_midea(id_)
            except aiomqtt.MqttError:
                # Po wznowieniu MQTT przyjdzie nowy odczyt. Nie przerywamy obsługi w LAN.
                log.debug("Midea: broker niedostępny podczas publikacji stanu")

    @staticmethod
    def _midea_caption(name: str, kind: str) -> str:
        return name if kind == midea.AC_TYPE else name + " - temperatura"

    async def _save_midea_name(self, id_: str, name: str, save_access: Callable[[], None]) -> None:
        """Sprawdź blokadę przed zmianą nazwy. Nie rozdzielaj zapisów oczekiwaniem na sieć."""
        async with self._change_lock:
            devices = tuple(
                dataclasses.replace(d, caption=self._midea_caption(name, d.type))
                if d.midea_id == id_ else d for d in self.config.devices
            )
            if devices == self.config.devices:
                save_access()
                return
            check_devices(devices)
            updated = dataclasses.replace(self.config, devices=devices)
            self._save_checked_config(updated)
            try:
                save_access()
            except Exception:
                if self.config_path is not None:
                    save_config(self.config, self.config_path)
                raise
            self.config = updated
            self.core.set_devices(devices + self._extras)

    async def add_midea_channels(self, id_: str, *, thermostat: bool, thermometer: bool) -> None:
        """Tylko na żądanie. Sprawdza oba numery przed zapisem któregokolwiek kanału."""
        if type(thermostat) is not bool or type(thermometer) is not bool or not (thermostat or thermometer):
            raise ManagerError("Wybierz kanały Midea do dodania.")
        async with self._change_lock:
            item = self.midea.get(id_)
            state = self.midea.reading(id_)
            if state is None:
                raise ManagerError("Najpierw odśwież odczyt klimatyzatora.")
            devices = list(self.config.devices)
            present = {d.type for d in devices if d.midea_id == id_}
            if not thermostat and midea.AC_TYPE not in present:
                raise ManagerError("Brakuje termostatu. Odśwież listę i potwierdź wybrane kanały.")
            for kind, requested in ((midea.AC_TYPE, thermostat), (midea.TEMP_TYPE, thermometer)):
                if not requested or kind in present:
                    continue
                if kind == midea.TEMP_TYPE and state.indoor is None:
                    raise ManagerError("Klimatyzator nie podaje teraz temperatury w pokoju.")
                number = self._next_channel(devices)
                name = f"{kind}_{id_}"
                while any(d.name == name for d in devices):
                    name += f"_{number}"
                devices.append(Device(name=name, node_id=0, endpoint=0, type=kind, supla_channel=number,
                                      caption=self._midea_caption(item.name, kind), midea_id=id_))
            if len(devices) != len(self.config.devices):
                await self._apply(devices)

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

    async def subscribe_commands(self, *, new_session: bool = False) -> None:
        """Ponów przerwane subskrypcje bez powtarzania zapisu kanałów."""
        mqtt = self.mqtt
        if mqtt is None:
            return
        if new_session:
            self._pending_subscriptions = set(self.core.set_topics)
        if not self._pending_subscriptions:
            return
        for topic in self.core.set_topics:
            if topic in self._pending_subscriptions:
                await mqtt.subscribe(topic, qos=1)
                if self.mqtt is mqtt:
                    self._pending_subscriptions.discard(topic)

    async def refresh_runtime(self, *, config_changed: bool = False) -> None:
        """Dodaje sterowanie lokalne bez zapisu kanałów i bez zmiany numeracji SUPLA."""
        if self.core.matter is not None:
            self._matter_had_nodes = bool(self._matter_nodes())
        taken = {d.name for d in self.config.devices}
        extras: list[Device] = []
        for candidate in self.candidates():
            kind = candidate.get("type")
            # Dwa przekaźniki nie są roletą bez jawnego wyboru i konfiguracji.
            if kind == cover.COVER_TYPE:
                if not (candidate["supported"] or candidate.get("manual")):
                    continue
            elif kind != "onoff" and kind not in SINGLE_LIGHTS:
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
                    caption=candidate["caption"] or str(candidate["product"] or "") or None,
                )
            )
        if not config_changed and tuple(extras) == self._extras and self.core.devices == self.config.devices + self._extras:
            return
        old_topics = set(self.core.set_topics)
        self._extras = tuple(extras)
        self.core.set_devices(self.config.devices + self._extras)
        if self.mqtt is not None:
            topics = set(self.core.set_topics)
            self._pending_subscriptions.intersection_update(topics)
            self._pending_subscriptions.update(topics - old_topics)
            await self.subscribe_commands()
            if config_changed:
                await self.core.publish_all()
            else:
                await self.core.publish_new()

    def candidates(self) -> list[dict[str, Any]]:
        """Endpointy węzłów Matter i Zigbee, które nie są jeszcze kanałami SUPLA."""
        mapped = self._mapped()
        plugs = {d.node_id: d for d in self.config.devices if d.has_node and d.type == "onoff"}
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
            multiple_endpoints = len(set(endpoints + meters + covers + [e for _, e in sensors])) > 1
            if not endpoints and not meters and not sensors and not covers:
                if any(n == node_id for n, _, _ in mapped):
                    continue
                if remotes.switch_endpoints(attrs) or (is_zigbee(node_id) and self.remotes.find(node_id)):
                    reason = (
                        "pilot - przypisz przyciski w sekcji Piloty"
                        if self.remotes.find(node_id)
                        else "pilot pominięty (przywrócisz go w sekcji Piloty)"
                    )
                    result.append({**base, "endpoint": None, "supported": False, "remote": True, "reason": reason})
                    continue
                # Po imporcie ESP kontroler zna nazwę z BasicInformation, ale może jeszcze
                # nie mieć żadnych atrybutów poza głównym endpointem (0).
                if not is_zigbee(node_id) and all(path.startswith("0/") for path in attrs):
                    reason = (
                        "Online - bramka czeka na opis funkcji"
                        if node["available"] else "Offline - bramka nie odczytała jeszcze funkcji"
                    )
                    result.append({**base, "endpoint": None, "supported": False, "awaiting_details": True, "reason": reason})
                    continue
                result.append(
                    {**base, "endpoint": None, "supported": False, "reason": "typ urządzenia jeszcze nieobsługiwany"}
                )
                continue
            for endpoint in endpoints:
                if (node_id, endpoint, "") in mapped:
                    continue
                kind = endpoint_type(attrs, endpoint)
                entry = {
                    **base, "endpoint": endpoint, "type": kind,
                    "caption": self._endpoint_caption(node_id, endpoint, multiple_endpoints),
                }
                # IKEA GRILLPLATS ma jeden przekaźnik i osobny licznik na EP 2.
                if (kind == "onoff" and endpoint == 1 and not is_zigbee(node_id)
                        and attrs.get("0/40/2") == 4476 and attrs.get("0/40/4") == 4096
                        and 2 in meters and (node_id, 2, "meter") not in mapped
                        and (node_id, 2) not in self.config.no_channel):
                    entry["with_meter"] = True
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
                    "caption": self._endpoint_caption(node_id, endpoint, multiple_endpoints),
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
                if plug := plugs.get(node_id):
                    entry["caption"] = (plug.caption or plug.name) + METER_SUFFIX
                elif is_zigbee(node_id):
                    entry["caption"] = self._endpoint_caption(node_id, endpoint, multiple_endpoints)
                if (node_id, endpoint) in self.config.no_channel:
                    result.append(
                        {**entry, "supported": False, "manual": True, "reason": "licznik bez kanału SUPLA (wybór w panelu)"}
                    )
                else:
                    result.append({**entry, "supported": True, "reason": None})
            for kind, endpoint in sensors:
                if (node_id, endpoint, kind) in mapped:
                    continue
                entry = {
                    **base, "endpoint": endpoint, "type": kind,
                    "caption": self._endpoint_caption(node_id, endpoint, multiple_endpoints),
                }
                if (node_id, endpoint) in self.config.no_channel:
                    result.append(
                        {**entry, "supported": False, "manual": True, "reason": "czujnik bez kanału SUPLA (wybór w panelu)"}
                    )
                else:
                    result.append({**entry, "supported": True, "reason": None})
        return result

    def _new_name(self, product: Any, node_id: int, endpoint: int, taken: set[str], kind: str = "") -> str:
        slug = _SLUG.sub("_", str(product or "").lower()).strip("_") or ("zigbee" if is_zigbee(node_id) else "matter")
        token = node_token(node_id)  # Zigbee: końcówka adresu IEEE zamiast (bardzo dużego) klucza
        if kind in ("meter", relay_cover.RELAY_COVER_TYPE) or kind in sensor.SENSOR_TYPES:
            name = f"{slug}_{token}_{kind}"
        else:
            name = f"{slug}_{token}" if endpoint == 1 else f"{slug}_{token}_e{endpoint}"
        candidate, counter = name, 2
        while candidate in taken:
            candidate = f"{name}_{counter}"
            counter += 1
        return candidate

    def _device_for(self, candidate: dict[str, Any], devices: list[Device]) -> Device:
        channel = self._next_channel(devices)
        kind = candidate.get("type") or "onoff"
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
            caption = f"{caption} - licznik" if caption else "Licznik energii"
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

    def _remote_local_name(self, node_id: int) -> str | None:
        """Nazwa całego urządzenia (endpoint 0), a dla Zigbee także nadana jego endpointowi - jak w zakładce Zigbee."""
        name = self._local_name(node_id, 0)
        if name is None and is_zigbee(node_id):
            name = next((caption for node, _, caption in self.config.names if node == node_id), None)
        return name

    def _endpoint_caption(self, node_id: int, endpoint: int, multiple_endpoints: bool) -> str | None:
        caption = self._local_name(node_id, endpoint)
        if caption or not is_zigbee(node_id):
            return caption
        # Import z Zigbee2MQTT zapisuje nazwę całego urządzenia przy endpoincie 0.
        inherited = self._local_name(node_id, 0)
        if inherited and multiple_endpoints:
            return f"{inherited} - ep {endpoint}"
        return inherited

    async def _apply(
        self,
        devices: list[Device],
        no_channel: list[tuple[int, int]] | None = None,
        names: list[tuple[int, int, str]] | None = None,
        regenerate: bool = True,
    ) -> None:
        devices = link_meter_captions(devices)
        check_devices(devices)
        new_config = dataclasses.replace(self.config, devices=tuple(devices))
        # Nazwa lokalna dotyczy tylko endpointu bez kanału: po dodaniu kanału żyje w jego `caption`.
        own = {(d.node_id, d.endpoint) for d in devices if d.has_node and d.type != "meter"}
        own |= {(d.node_id, d.endpoint_down) for d in devices if d.endpoint_down is not None}
        kept = [n for n in (self.config.names if names is None else names) if (n[0], n[1]) not in own]
        new_config = dataclasses.replace(new_config, names=tuple(kept))
        if no_channel is not None:
            new_config = dataclasses.replace(new_config, no_channel=tuple(dict.fromkeys(no_channel)))
        self._save_checked_config(new_config)
        self.config = new_config
        # Konfiguracja SUPLA i blokada kanałów muszą powstać także przy zerwaniu MQTT.
        if regenerate:
            self.regenerate_supla()
        try:
            await self.refresh_runtime(config_changed=True)
        except aiomqtt.MqttError:
            log.warning("MQTT: przerwana synchronizacja zapisanych kanałów, ponowię przy odświeżaniu")

    def _save_checked_config(self, new_config: Config) -> None:
        # Zmiana odrzucona przez blokadę SUPLA nie może trafić do devices.yaml.
        if self.supla_output is not None:
            try:
                check_lock_file(new_config, self.supla_output)
            except ChannelConflictError as err:
                raise ManagerError(f"zmiana odrzucona: {err}") from err
        if self.config_path is not None:
            save_config(new_config, self.config_path)

    async def auto_add(self) -> list[Device]:
        """Dopisuje jako kanały wszystkie obsługiwane, niezmapowane endpointy."""
        added: list[Device] = []
        self.remotes.sync(self.core.nodes)  # węzeł z klastrem Switch to pilot (bez kanału SUPLA)
        if self.config.auto_add:
            try:
                added = await self._auto_add()
            except (ManagerError, ConfigError, OSError) as err:
                # Nie zatrzymujemy łącznika - istniejące kanały mają działać dalej.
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
                node_id = candidate["node_id"]
                if held is not None and node_id not in held and not is_zigbee(node_id):
                    continue  # o tym węźle zdecyduje wynik trwającego parowania
                if self._zigbee_held(node_id):
                    continue  # nowe urządzenie Zigbee: najpierw wybór „po sparowaniu” z panelu
                if node_id in self._identity_pending:
                    continue  # trwa sprawdzanie, czy to urządzenie sparowane wcześniej
                if candidate["supported"] and self._needs_identity(node_id):
                    # Nowy węzeł, a są kanały, które mógłby przejąć: najpierw odcisk certyfikatu, potem kanały.
                    self._identity_pending.add(node_id)
                    self._spawn(self._identify_then_add(node_id))
                    continue
                if candidate["supported"]:
                    dev = self._device_for(candidate, devices)
                    devices.append(dev)
                    added.append(dev)
            if added:
                await self._apply(devices)
                for dev in added:
                    log.info(
                        "dodano kanał SUPLA %d: %s (%s, endpoint %d)",
                        dev.supla_channel, dev.name, node_text(dev.node_id), dev.endpoint,
                    )
            return added

    async def add_device(
        self, node_id: int, endpoint: int, kind: str | None = None, endpoint_down: int | None = None,
        *, with_meter: bool | None = None,
    ) -> Device:
        async with self._change_lock:
            candidates = self.candidates()
            for candidate in candidates:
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
            paired = candidate.get("with_meter", False)
            if with_meter is not None and with_meter is not paired:
                raise ManagerError("Zmieniła się dostępność licznika. Odśwież panel i potwierdź ponownie.")
            dev = self._device_for(candidate, devices)
            devices.append(dev)
            if paired:
                companion = next(c for c in candidates if c["node_id"] == node_id
                                 and c.get("type") == "meter" and c["endpoint"] == 2 and c["supported"])
                devices.append(self._device_for(companion, devices))
            kept = [t for t in self.config.no_channel if t not in ((node_id, endpoint), (node_id, dev.endpoint_down))]
            await self._apply(devices, kept)
            return dev

    # --- grupy świateł ------------------------------------------------------

    def lights(self) -> list[dict[str, Any]]:
        """Światła z pełnym rodzajem sterowania w `kind` oraz listą zgodnych grup w `compatible_groups`."""
        own = {(d.node_id, d.endpoint): d for d in self.config.devices if d.type in SINGLE_LIGHTS}
        found: dict[tuple[int, int], dict[str, Any]] = {}
        for node_id, node in sorted(self.core.nodes.items()):
            attrs = node["attributes"]
            multiple_endpoints = is_zigbee(node_id) and len(node_endpoints(attrs)) > 1
            for endpoint in onoff_endpoints(attrs):
                member_type = endpoint_type(attrs, endpoint)
                if member_type not in LIGHT_TO_GROUP:
                    continue
                dev = own.get((node_id, endpoint))
                label = (dev.caption or dev.name) if dev else str(
                    self._endpoint_caption(node_id, endpoint, multiple_endpoints)
                    or attrs.get("0/40/5")
                    or attrs.get("0/40/3")
                    or "Światło"
                )
                found[(node_id, endpoint)] = {
                    "kind": LIGHT_TO_GROUP[member_type],
                    "compatible_groups": [g for g in GROUP_TYPES if member_type in GROUP_LIGHT_TYPES[g]],
                    "label": label,
                    "product": attrs.get("0/40/3"),
                    "available": bool(node["available"]),
                    "supla_channel": dev.supla_channel if dev else None,
                }
        for group in self.groups():
            for target in group.members:
                found.setdefault(
                    target,
                    {"kind": group.type, "compatible_groups": [], "label": "nieznane urządzenie", "available": False, "supla_channel": None},
                )
        return [
            {"node_id": str(node_id), "endpoint": endpoint, **info}
            for (node_id, endpoint), info in sorted(found.items())
        ]

    def _other_group(self, node_id: int, current: Device | None = None) -> Device | None:
        # Przynależność dotyczy całego urządzenia, także gdy ma kilka niezależnych wyjść.
        return next((g for g in self.groups() if g is not current and any(n == node_id for n, _ in g.members)), None)

    def _check_members(
        self, members: list[tuple[int, int]], kind: str, current: Device | None = None
    ) -> list[tuple[int, int]]:
        members = list(dict.fromkeys(members))
        if len(members) > MAX_GROUP_MEMBERS:
            raise ManagerError(f"grupa może mieć najwyżej {MAX_GROUP_MEMBERS} świateł")
        for node_id, endpoint in members:
            if current is not None and (node_id, endpoint) in current.members:
                continue  # światło już w grupie zostaje, nawet gdy chwilowo nie odpowiada
            other = self._other_group(node_id, current)
            if other is not None:
                raise ManagerError(f"Urządzenie należy już do grupy „{other.caption or other.name}”. Najpierw usuń je z tej grupy.")
            node = self.core.nodes.get(node_id)
            if node is None or endpoint_type(node["attributes"], endpoint) not in GROUP_LIGHT_TYPES[kind]:
                raise ManagerError(
                    f"węzeł {node_id} endpoint {endpoint} nie pasuje do rodzaju świateł w tej grupie"
                )
        return members

    def _find_group(self, name: str) -> Device:
        for group in self.groups():
            if group.name == name:
                return group
        raise ManagerError(f"nie ma grupy {name}")

    def _no_channel_after(self, devices: list[Device], released: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Lista "bez kanału" po zmianie składu grup.

        Światło wyjęte z grupy nie dostaje kanału samo (nowy kanał to nowy numer w SUPLA) - trafia na listę
        i czeka na decyzję w panelu. Światło należące do jakiejś grupy na liście być nie musi.
        """
        grouped = {t for d in devices if d.type in GROUP_TYPES for t in d.members}
        own = {(d.node_id, d.endpoint) for d in devices if d.type in SINGLE_LIGHTS}
        result = [t for t in self.config.no_channel if t not in grouped]
        result += [t for t in released if t not in grouped and t not in own]
        return result

    def _next_channel(self, devices: list[Device]) -> int:
        """Najwyższy użyty numer + 1, także po numerach usuniętych z SUPLA (te nie wracają)."""
        try:
            return next_channel_number(self.config, self.supla_output, devices)
        except ChannelConflictError as err:
            raise ManagerError(str(err)) from None

    async def create_group(self, caption: str, members: list[tuple[int, int]], kind: str = GROUP_TYPE) -> Device:
        """Tworzy grupę świateł. Trwały kanał SUPLA powstaje dopiero z pierwszym światłem."""
        caption = caption.strip()[:100]
        if not caption:
            raise ManagerError("podaj nazwę grupy")
        async with self._change_lock:
            devices = list(self.config.devices)
            if kind not in GROUP_TYPES:
                raise ManagerError("nieznany rodzaj grupy")
            checked = tuple(self._check_members(members, kind))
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

    async def add_group_member(self, name: str, node_id: int, endpoint: int, channel: int) -> Device:
        """Dopisuje światło do aktualnego składu bez nadpisywania równoległych zmian."""
        async with self._change_lock:
            group = self._find_group(name)
            if group.supla_channel != channel:
                raise ManagerError("Kanał grupy zmienił się. Odśwież panel.")
            return await self._set_group_members(name, [*group.members, (node_id, endpoint)])

    async def _set_group_members(self, name: str, members: list[tuple[int, int]]) -> Device:
        group = self._find_group(name)
        checked = tuple(self._check_members(members, group.type, group))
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
            # Jak w ESP: reguły i przypisania pilotów z usuniętym kanałem znikają (numer przejmie następny kanał wirtualny).
            self.rules.forget_channel(freed.supla_channel)
            self.remotes.forget_channel(freed.supla_channel)
            self.notify.forget_channel(freed.supla_channel)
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
            raise ManagerError("komenda nie została wykonana - urządzenie niedostępne lub błąd sieci Matter / Zigbee")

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
            raise ManagerError("komenda nie została wykonana - urządzenie niedostępne lub błąd sieci Matter / Zigbee")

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
            raise ManagerError("komenda nie została wykonana - urządzenie niedostępne")
        current = self.core.relay_cover_state(dev)
        if current is None:
            raise ManagerError(
                "supla-device nie raportuje stanu tej rolety - pozycję liczy i przekaźnikami steruje supla-device, "
                "sprawdź konto SUPLA i kontener supla"
            )
        if isinstance(target, int) and 0 < target < 100 and not current["can_position"]:
            raise ManagerError("ustaw czasy otwierania i zamykania w SUPLA Cloud - do tego czasu tylko otwórz, zamknij i stop")
        if not await self.core.set_relay_cover(dev, target):
            raise ManagerError("komenda nie została wykonana - urządzenie niedostępne albo supla-device nie odpowiada")

    async def identify(self, name: str) -> None:
        dev = self._find(name)
        if not self.core.can_identify(dev):
            raise ManagerError("to urządzenie nie obsługuje identyfikacji albo jest niedostępne")
        if not await self.core.identify(dev):
            raise ManagerError("komenda nie została wykonana - urządzenie niedostępne lub błąd sieci Matter / Zigbee")

    async def set_startup(self, name: str, mode: str) -> dict[str, Any]:
        """Zachowanie po powrocie zasilania (StartUpOnOff) - skrót do `apply_setting`."""
        if mode not in ds.ONOFF_VALUES:
            raise ManagerError("dozwolone: previous, on, off, toggle")
        return await self.apply_setting(name, ds.STARTUP_ONOFF, mode)

    def _target_label(self, dev: Device) -> str:
        """Nazwa urządzenia w wyniku zapisu ustawienia: nazwa kanału, nazwa lokalna albo węzeł i endpoint."""
        if dev.supla_channel != NO_CHANNEL:
            return dev.caption or dev.name
        for other in self.core.devices:
            if other.has_node and (other.node_id, other.endpoint) == (dev.node_id, dev.endpoint) and other.caption:
                return other.caption
        return self._local_name(dev.node_id, dev.endpoint) or f"{node_text(dev.node_id)}, endpoint {dev.endpoint}"

    async def apply_setting(self, name: str, key: str, value: Any) -> dict[str, Any]:
        """Zapis ustawienia w urządzeniu (device_settings.py) z potwierdzeniem odczytem; grupa - w każdym świetle.

        Pojedyncze urządzenie: ManagerError, gdy się nie udało. Grupa: ManagerError dopiero, gdy nie udało
        się w żadnym świetle; częściowy wynik wraca z listą świateł, w których zapis nie przeszedł."""
        dev = self._find(name)
        setting = ds.BY_KEY.get(key)
        if setting is None:
            raise ManagerError("nieznane ustawienie")
        if dev.detached or key not in self.core.settings_of(dev):
            raise ManagerError(f"{setting.label}: to urządzenie nie ma tego ustawienia albo jest niedostępne")
        try:
            results = await self.core.apply_setting(dev, key, value, self._target_label)
        except ValueError as err:
            raise ManagerError(f"{setting.label}: {err}") from None
        done = [r for r in results if r["status"] != "skipped"]
        good = [r for r in done if r["status"] == "ok"]
        if dev.type not in GROUP_TYPES:
            if not good:
                raise ManagerError(f"{setting.label}: {done[0]['message'] if done else 'urządzenie nie ma tego ustawienia'}")
            return {"ok": True, "message": f"{setting.label}: {good[0]['message']}", "results": results}
        failed = "; ".join(f"{r['target']}: {r['message']}" for r in done if r["status"] != "ok")
        if not good:
            raise ManagerError(f"{setting.label}: nie zapisano w żadnym świetle grupy - {failed or 'brak świateł z tym ustawieniem'}")
        message = f"{setting.label}: zapisano w {len(good)} z {len(done)} świateł grupy"
        return {"ok": len(good) == len(done), "message": message + (f". Nie udało się: {failed}" if failed else "."), "results": results}

    async def read_settings(self, name: str) -> dict[str, Any]:
        """Odczyt ustawień wprost z urządzenia (albo ze świateł grupy) - np. po zmianie przyciskiem albo w innej aplikacji."""
        dev = self._find(name)
        if dev.detached or not ds.for_kind(dev.type) or not (dev.has_node or dev.type in GROUP_TYPES):
            raise ManagerError("to urządzenie nie ma ustawień do odczytu")
        try:
            results = await self.core.read_settings(dev, self._target_label)
        except ValueError as err:
            raise ManagerError(str(err)) from None
        good = [r for r in results if r["status"] == "ok"]
        if not good:
            raise ManagerError("odczyt nie powiódł się - " + "; ".join(f"{r['target']}: {r['message']}" for r in results))
        lines = [f"{r['target']}: {r['message']}" for r in results]
        return {"ok": len(good) == len(results), "message": "Odczytano z urządzenia. " + " | ".join(lines), "results": results}

    async def set_transition(self, name: str, seconds: Any) -> None:
        """Czas przejścia komend jasności i barwy wysyłanych przez łącznik (pole `transition` w devices.yaml).

        `None` = domyślny (0,3 s). Ustawienie łącznika, nie urządzenia - dotyczy kanału światła albo grupy."""
        async with self._change_lock:
            target = self._find(name)
            if target.type not in TRANSITION_TYPES or not any(d is target for d in self.config.devices):
                raise ManagerError("czas przejścia ustawia się dla kanału światła albo grupy świateł")
            if seconds is None:
                tenths = None
            elif isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 <= seconds <= MAX_TRANSITION / 10:
                raise ManagerError(f"czas przejścia: 0-{MAX_TRANSITION // 10} s")
            else:
                tenths = round(seconds * 10)
            devices = [dataclasses.replace(d, transition=tenths) if d is target else d for d in self.config.devices]
            await self._apply(devices, regenerate=False)
            log.info("%s: czas przejścia %s", name, "domyślny" if tenths is None else f"{tenths / 10:g} s")

    async def set_max_brightness(self, node_id: int, endpoint: int, percent: Any) -> dict[str, Any]:
        """Maksymalna jasność światła Zigbee (100% z SUPLA = `percent` w lampie); `None` = 100, bez ograniczenia.

        Ustawienie urządzenia, nie kanału: działa tak samo w kanale, w grupie i bez kanału."""
        if not is_zigbee(node_id):
            raise ManagerError("maksymalną jasność ustawia się tylko dla świateł Zigbee")
        if percent is None:
            percent = 100
        low, high = LEVEL_LIMIT_RANGE
        if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not low <= percent <= high \
                or percent != int(percent):
            raise ManagerError(f"maksymalna jasność: liczba całkowita {low}-{high} %")
        service = self._zigbee_service()
        attributes = (self.core.nodes.get(node_id) or {}).get("attributes") or {}
        if light.level_path(endpoint) not in attributes:
            raise ManagerError("to urządzenie nie ma regulacji jasności")
        try:
            problem = await service.set_max_brightness(node_id, endpoint, int(percent))
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        message = f"Maksymalna jasność: {int(percent)}%" + (" (bez ograniczenia)." if percent == high else ".")
        if problem:
            message += (f" Zapisano, ale światło nadal może świecić jaśniej: {problem}."
                        " Ograniczenie zadziała przy następnym ustawieniu jasności.")
        return {"ok": problem is None, "message": message, "percent": int(percent)}

    async def set_caption(self, name: str, caption: str) -> None:
        async with self._change_lock:
            target = self._find(name)
            if target.midea_id:
                raise ManagerError("Zmień nazwę klimatyzatora w zakładce Midea.")
            if target.detached and target.type in virtual.VIRTUAL_TYPES:
                raise ManagerError("to wolny kanał bez źródła - nazwę dostanie kanał, który go przejmie")
            if target.supla_channel == NO_CHANNEL and target.type not in GROUP_TYPES:
                await self._set_name(target.node_id, target.endpoint, caption)
                return
            if target.type == "meter" and any(
                d.type == "onoff" and d.node_id == target.node_id for d in self.config.devices
            ):
                raise ManagerError("nazwa licznika wynika z nazwy gniazdka - zmień nazwę gniazdka")
            caption = caption.strip()[:MAX_CAPTION_LEN]
            if target.type in GROUP_TYPES and not caption:
                raise ManagerError("podaj nazwę grupy")
            devices = [
                dataclasses.replace(d, caption=caption or None) if d is target else d
                for d in self.config.devices
            ]
            # Nazwa jest lokalna: nie przebudowujemy konfiguracji SUPLA (to restartowałoby
            # supla-device). Do SUPLA trafi jako nazwa początkowa przy najbliższym generowaniu
            # pliku - nowy kanał, zmiana konta lub serwera, start łącznika.
            await self._apply(devices, regenerate=False)

    async def set_name(self, node_id: int, endpoint: int, caption: str) -> None:
        """Lokalna nazwa endpointu bez kanału SUPLA (światło z grupy, urządzenie nieobsługiwane)."""
        async with self._change_lock:
            await self._set_name(node_id, endpoint, caption)

    async def _set_name(self, node_id: int, endpoint: int, caption: str) -> None:
        if node_id not in self.core.nodes:
            raise ManagerError(f"nie ma takiego urządzenia: {node_text(node_id)}")
        caption = caption.strip()[:MAX_CAPTION_LEN]
        names = [n for n in self.config.names if (n[0], n[1]) != (node_id, endpoint)]
        if caption:
            names.append((node_id, endpoint, caption))
        await self._apply(list(self.config.devices), names=names, regenerate=False)

    async def device_command(self, name: str, command: str) -> None:
        mapped = {"on": "On", "off": "Off", "toggle": "Toggle"}.get(command)
        if mapped is None:
            raise ManagerError("nieznana komenda")
        dev = self._find(name)
        if not self.core.accepts_commands(dev):
            raise ManagerError("ten rodzaj urządzenia nie przyjmuje komend")
        if dev.type in (cover.COVER_TYPE, relay_cover.RELAY_COVER_TYPE):
            raise ManagerError("roletą steruje się komendami otwórz, zamknij, stop i pozycją")
        if dev.detached:
            raise ManagerError("to wolny kanał bez źródła - nie przyjmuje poleceń")
        try:
            sent = await self.core.send_command(dev, mapped, panel=True)
        except SwitchError as err:
            raise ManagerError(str(err)) from None
        if not sent:
            network = "Zigbee" if is_zigbee(dev.node_id) else "Matter / Zigbee"
            raise ManagerError(f"komenda nie została wykonana - urządzenie niedostępne lub błąd sieci {network}")

    # --- zamiana, odłączanie i ponowne parowanie ----------------------------

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _in_use(self, node_id: int) -> bool:
        """Czy węzeł obsługuje jakiś kanał SUPLA albo należy do grupy."""
        return any(d.has_node and d.node_id == node_id for d in self.config.devices) or any(
            n == node_id for g in self.groups() for n, _ in g.members
        )

    def _has_slots(self, node_id: int) -> bool:
        """Czy węzeł ma miejsca do przejęcia: kanały, miejsca w grupach albo odłączone kanały, które obsługiwał."""
        return self._in_use(node_id) or any(
            d.detached and d.former_node_id == node_id for d in self.config.devices
        )

    def _takeover_possible(self, node_id: int) -> bool:
        """Czy znamy odcisk innego węzła z miejscami do przejęcia - tylko wtedy warto czekać na odcisk nowego."""
        return any(n != node_id and self._has_slots(n) for n in self.fingerprints.nodes())

    def _needs_identity(self, node_id: int) -> bool:
        if is_zigbee(node_id):
            return False  # adres IEEE nie zmienia się po ponownym parowaniu - to samo urządzenie ma ten sam klucz
        return node_id not in self._identity_checked and not self._in_use(node_id) and self._takeover_possible(node_id)

    def _find_channel(self, name: str) -> Device:
        for dev in self.config.devices:
            if dev.name == name:
                return dev
        raise ManagerError(f"nie ma kanału {name}")

    @staticmethod
    def _old_of(dev: Device) -> tuple[int | None, Device | None]:
        """Stary węzeł kanału urządzenia Matter i - dla kanału odłączonego bez zapisanego węzła - sam kanał."""
        if (dev.supla_channel == NO_CHANNEL or dev.type in GROUP_TYPES
                or dev.type in virtual.VIRTUAL_TYPES or dev.midea_id or dev.type == dtsu.METER_TYPE):
            raise ManagerError("zamienić można tylko urządzenie Matter lub Zigbee za kanałem SUPLA")
        if dev.has_node:
            return dev.node_id, None
        return (dev.former_node_id, None) if dev.former_node_id is not None else (None, dev)

    def _node_label(self, node_id: int) -> str:
        attrs = self.core.nodes.get(node_id, {}).get("attributes", {})
        return str(self._local_name(node_id, 0) or attrs.get("0/40/5") or attrs.get("0/40/3") or node_text(node_id))

    def _plan_replace(self, old_node: int | None, new_node: int, only: Device | None = None) -> ReplacePlan:
        """Dopasowuje węzeł `new_node` do kanałów i miejsc w grupach węzła `old_node` - bez zapisu.

        `old_node == new_node`: ponowne podłączenie odłączonego urządzenia. `only`: kanał odłączony bez
        zapisanego węzła (np. po ręcznej edycji pliku). Numery i typy kanałów się nie zmieniają.
        """
        devices = list(self.config.devices)
        if only is not None:
            own = [only]
        else:
            own = [
                d for d in devices
                if (d.has_node and d.node_id == old_node)
                or (d.detached and d.type not in virtual.VIRTUAL_TYPES and d.former_node_id == old_node)
            ]
        memberships = [(g, m) for g in self.groups() for m in g.members if old_node is not None and m[0] == old_node]
        if not own and not memberships:
            raise ManagerError(f"węzeł {old_node} nie ma kanałów ani miejsc w grupach")
        if new_node == old_node and not any(d.detached for d in own):
            raise ManagerError("to urządzenie już obsługuje te kanały")
        node = self.core.nodes.get(new_node)
        if node is None:
            raise ManagerError(f"matter-server nie zna węzła {new_node}")
        if new_node != old_node and self._in_use(new_node):
            raise ManagerError(
                f"węzeł {new_node} ma już kanał SUPLA albo jest w grupie - wybierz urządzenie bez kanału (albo najpierw je odłącz)"
            )
        attrs = node["attributes"]

        def target_of(dev: Device) -> Slot:
            if dev.detached:
                return Slot(dev.type, dev.former_endpoint or 0)
            return Slot(dev.type, dev.endpoint, dev.endpoint_down)

        try:
            result = replacing.match([target_of(d) for d in own], node_slots(attrs))
            group_slots = replacing.match_group_lights(result, [(m[1], g.type) for g, m in memberships])
        except ReplaceError as err:
            raise ManagerError(f"{err}. Nic nie zmieniono.") from None
        own_ids = {id(d) for d in own}
        new_devices: list[Device] = []
        moved = detached_meters = 0
        for dev in devices:
            if id(dev) in own_ids:
                target = target_of(dev)
                slot = result.mapping.get(target)
                if slot is None:
                    # Licznik, którego nowe urządzenie nie ma: kanał zostaje odłączony (offline) i trzyma się
                    # nowego węzła, żeby przy następnej zamianie poszedł razem z resztą jego kanałów.
                    dev = dataclasses.replace(
                        dev, node_id=0, endpoint=0, endpoint_down=None, detached=True,
                        former_node_id=new_node, former_endpoint=target.endpoint,
                    )
                    detached_meters += 1
                else:
                    measurements = dev.measurements
                    if dev.type == "meter":
                        measurements = meter.detect(attrs, slot.endpoint) or dev.measurements
                    elif dev.type in sensor.SENSOR_TYPES:
                        measurements = sensor.detect(attrs, dev.type, slot.endpoint)
                    dev = dataclasses.replace(
                        dev,
                        node_id=new_node,
                        endpoint=slot.endpoint,
                        endpoint_down=slot.endpoint_down if dev.type == relay_cover.RELAY_COVER_TYPE else None,
                        detached=False,
                        former_node_id=None,
                        former_endpoint=None,
                        measurements=measurements,
                    )
                    moved += 1
            elif dev.type in GROUP_TYPES and old_node is not None and any(n == old_node for n, _ in dev.members):
                members = [
                    (new_node, group_slots[e].endpoint) if n == old_node else (n, e)
                    for n, e in dev.members
                ]
                dev = dataclasses.replace(dev, members=tuple(dict.fromkeys(members)))
                moved += sum(1 for n, _ in dev.members if n == new_node)
            new_devices.append(dev)
        used = {(new_node, s.endpoint) for s in result.mapping.values()}
        used |= {(new_node, s.endpoint_down) for s in result.mapping.values() if s.endpoint_down is not None}
        used.update((new_node, slot.endpoint) for slot in group_slots.values())
        unused = [s for s in result.unused if s not in group_slots.values()]
        no_channel = [t for t in self.config.no_channel if t not in used]
        # Pozostałe funkcje nowego urządzenia: bez kanału (można je dodać z listy), jak w wersji ESP.
        no_channel += [(new_node, s.endpoint) for s in unused if (new_node, s.endpoint) not in used]
        if old_node is not None and old_node != new_node and old_node in self.core.nodes:
            # Stare urządzenie zostaje w kontrolerze jako zapasowe, bez kanału.
            no_channel += [(old_node, e) for e in node_endpoints(self.core.nodes[old_node]["attributes"])]
        if old_node == new_node:
            message = f"Węzeł {new_node} podłączony ponownie (kanały i miejsca w grupach: {moved})."
        else:
            message = f"Węzeł {new_node} przejął kanały {'węzła ' + str(old_node) if old_node else 'odłączonego urządzenia'} (kanały i miejsca w grupach: {moved})."
        if detached_meters:
            message += " Nowe urządzenie nie mierzy energii, więc kanał licznika zostaje odłączony (offline)."
        if unused:
            message += " Pozostałe funkcje nowego urządzenia są bez kanału - można je dodać z listy urządzeń."
        return ReplacePlan(devices=new_devices, no_channel=no_channel, message=message)

    def replace_options(self, dev: Device) -> list[dict[str, Any]]:
        """Węzły, które mogą zastąpić urządzenie za kanałem - z oceną zgodności (dla panelu)."""
        try:
            old, only = self._old_of(dev)
        except ManagerError:
            return []
        options = []
        for node_id, node in sorted(self.core.nodes.items()):
            if node_id == old and not dev.detached:
                continue
            if node_id != old and self._in_use(node_id):
                continue
            try:
                self._plan_replace(old, node_id, only)
                ok, reason = True, None
            except ManagerError as err:
                ok, reason = False, str(err).removesuffix(" Nic nie zmieniono.")
            options.append(
                {
                    "node_id": str(node_id),
                    "label": self._node_label(node_id),
                    "available": bool(node["available"]),
                    "same": node_id == old,
                    "ok": ok,
                    "reason": reason,
                }
            )
        return options

    async def replace_device(self, name: str, new_node: int) -> str:
        """Nowy węzeł przejmuje kanały (i miejsca w grupach) urządzenia za kanałem `name`; zwraca opis."""
        async with self._change_lock:
            old, only = self._old_of(self._find_channel(name))
            plan = self._plan_replace(old, new_node, only)
            await self._apply(plan.devices, plan.no_channel)
        log.info("zamiana: %s", plan.message)
        return plan.message

    async def _replace_after_pairing(self, node_id: int, node: Any, name: str) -> str:
        """Parowanie w trybie zamiany. Niezgodne urządzenie zostaje sparowane bez kanału."""
        attributes = await self._new_node_attributes(node_id, node)
        async with self._change_lock:
            old, only = self._old_of(self._find_channel(name))
            try:
                plan = self._plan_replace(old, node_id, only)
            except ManagerError as err:
                held = [(node_id, e) for e in node_endpoints(attributes)]
                await self._apply(list(self.config.devices), list(self.config.no_channel) + held, regenerate=False)
                raise ManagerError(f"{err} Nowe urządzenie zostaje bez kanału (węzeł {node_id}).") from None
            await self._apply(plan.devices, plan.no_channel)
        log.info("zamiana przy parowaniu: %s", plan.message)
        return plan.message

    async def detach(self, name: str, remove: bool = False) -> str:
        """Odłącza urządzenie za kanałem: wszystkie jego kanały zostają (offline), a światła wychodzą z grup.

        Węzeł zostaje w kontrolerze jako urządzenie bez kanału (jak w wersji ESP, która nie rozparowuje
        urządzeń), chyba że `remove` - wtedy kontroler usuwa go także ze swojej sieci (Matter RemoveFabric).
        """
        async with self._change_lock:
            dev = self._find_channel(name)
            if not dev.has_node or dev.supla_channel == NO_CHANNEL:
                raise ManagerError("odłączyć można tylko urządzenie Matter lub Zigbee za kanałem SUPLA")
            node_id = dev.node_id
            devices, channels, released = [], 0, []
            for d in self.config.devices:
                if d.has_node and d.node_id == node_id:
                    d = dataclasses.replace(
                        d, node_id=0, endpoint=0, endpoint_down=None, detached=True,
                        former_node_id=node_id, former_endpoint=d.endpoint,
                    )
                    channels += 1
                elif d.type in GROUP_TYPES and any(n == node_id for n, _ in d.members):
                    released += [m for m in d.members if m[0] == node_id]
                    d = dataclasses.replace(d, members=tuple(m for m in d.members if m[0] != node_id))
                devices.append(d)
            attrs = self.core.nodes.get(node_id, {}).get("attributes", {})
            # Bez tego `auto_add` od razu założyłby odłączonemu urządzeniu nowe kanały.
            held = [(node_id, e) for e in node_endpoints(attrs)] + released
            await self._apply(devices, list(self.config.no_channel) + held)
            message = (
                f"Urządzenie Zigbee {ieee_of(node_id)} odłączone" if is_zigbee(node_id) else f"Węzeł {node_id} odłączony"
            ) + f": kanały ({channels}) zostają w SUPLA jako offline"
            message += f", światło wyszło z grup ({len(released)})." if released else "."
            log.info(message)
            if remove:
                try:
                    await self._remove_node(node_id)
                    message += " Urządzenie usunięte z sieci Zigbee." if is_zigbee(node_id) else " Urządzenie usunięte z kontrolera Matter."
                except ManagerError as err:
                    message += f" Nie udało się usunąć urządzenia z kontrolera: {err}"
        return message

    async def remove_node(self, node_id: int) -> None:
        """Usuwa urządzenie bez kanału z kontrolera Matter (RemoveFabric, a gdy nie odpowiada - tylko lokalnie)."""
        async with self._change_lock:
            await self._remove_node(node_id)

    async def _remove_node(self, node_id: int) -> None:
        if self._in_use(node_id):
            raise ManagerError("to urządzenie obsługuje kanał SUPLA albo jest w grupie - najpierw je odłącz")
        if is_zigbee(node_id):
            await self._remove_zigbee(node_id)
            return
        if node_id not in self.core.nodes:
            raise ManagerError(f"matter-server nie zna węzła {node_id}")
        try:
            await self._client().command("remove_node", node_id=node_id, timeout=REMOVE_NODE_TIMEOUT_SEC)
        except (MatterError, MatterConnectionError) as err:
            raise ManagerError(f"kontroler nie usunął węzła {node_id}: {err}") from None
        self.pairing_codes.node_gone(node_id, self._code_title(node_id))  # kod zostaje - na przyszłe parowanie
        self.core.nodes.pop(node_id, None)  # zdarzenie node_removed przyjdzie osobno
        no_channel = [t for t in self.config.no_channel if t[0] != node_id]
        names = [n for n in self.config.names if n[0] != node_id]
        await self._apply(list(self.config.devices), no_channel, names, regenerate=False)
        if not self._has_slots(node_id):
            self.fingerprints.forget(node_id)  # odcisk zostaje, gdy węzeł obsługiwał odłączone kanały
        self.remotes.forget_node(node_id)
        log.info("węzeł %d usunięty z kontrolera Matter", node_id)

    async def _remove_zigbee(self, node_id: int) -> None:
        """Urządzenie Zigbee dostaje polecenie opuszczenia sieci i znika z bazy (zigbee.py)."""
        if self.zigbee is None:
            raise ManagerError("sieć Zigbee jest wyłączona")
        try:
            await self.zigbee.remove(node_id)
        except ZigbeeError as err:
            raise ManagerError(f"nie usunięto: {err}") from None
        no_channel = [t for t in self.config.no_channel if t[0] != node_id]
        names = [n for n in self.config.names if n[0] != node_id]
        await self._apply(list(self.config.devices), no_channel, names, regenerate=False)
        self.remotes.forget_node(node_id)
        self.paired_dates.forget(node_id)
        log.info("%s usunięte z sieci Zigbee", node_text(node_id))

    async def convert_to_group(self, name: str) -> Device:
        """Kanał pojedynczego światła staje się grupą z tym światłem: ten sam numer i typ kanału SUPLA."""
        async with self._change_lock:
            dev = self._find_channel(name)
            group_type = LIGHT_TO_GROUP.get(dev.type)
            if group_type is None or not dev.has_node or dev.supla_channel == NO_CHANNEL:
                raise ManagerError("w grupę można zamienić tylko kanał pojedynczego światła Matter lub Zigbee")
            if self._other_group(dev.node_id):
                raise ManagerError("Urządzenie należy już do grupy. Najpierw usuń je z tej grupy.")
            if SUPLA_TYPES[group_type] != SUPLA_TYPES[dev.type]:
                raise ManagerError("grupa ma inny typ kanału SUPLA niż to światło")  # pilnuje trwałości kanału
            group = Device(
                name=dev.name,
                node_id=0,
                endpoint=0,
                type=group_type,
                supla_channel=dev.supla_channel,
                caption=dev.caption,
                members=((dev.node_id, dev.endpoint),),
            )
            devices = [group if d is dev else d for d in self.config.devices]
            await self._apply(devices, self._no_channel_after(devices, []))
            log.info("kanał SUPLA %d (%s) zamieniony w grupę świateł", group.supla_channel, name)
            return group

    async def _takeover(self, new_node: int) -> str | None:
        """Pod blokadą zmian: nowy węzeł to urządzenie sparowane wcześniej - przejmuje jego kanały.

        Zwraca komunikat albo None, gdy nie ma czego przejmować. Niezgodne dopasowanie zostawia nowy
        węzeł bez kanału (nic innego się nie zmienia).
        """
        if self._in_use(new_node):
            return None
        for old in self.fingerprints.same_device(new_node):
            if not self._has_slots(old):
                continue
            try:
                plan = self._plan_replace(old, new_node)
            except ManagerError as err:
                attrs = self.core.nodes.get(new_node, {}).get("attributes", {})
                held = [(new_node, e) for e in node_endpoints(attrs)]
                await self._apply(list(self.config.devices), list(self.config.no_channel) + held, regenerate=False)
                message = (
                    f"To urządzenie było już sparowane jako węzeł {old}, ale nie przejęło jego kanałów: {err} "
                    f"Zostaje bez kanału jako węzeł {new_node} - można je przypisać w panelu („Zamień urządzenie”)."
                )
                log.warning(message)
                return message
            await self._apply(plan.devices, plan.no_channel)
            self.fingerprints.forget(old)
            if old in self.core.nodes:
                # Stary węzeł już nie wróci: reset fabryczny skasował jego wpis, a ten sam egzemplarz nie może być
                # w tej samej sieci Matter dwa razy. Kontroler usuwa go lokalnie (bez kontaktu z urządzeniem).
                self._spawn(self._drop_old_node(old))
            message = (
                f"To urządzenie było już sparowane jako węzeł {old}: przejęło swoje dotychczasowe kanały, nazwy "
                "i miejsca w grupach (nowe kanały nie powstały)."
            )
            log.info("węzeł %d: %s", new_node, message)
            return message
        return None

    async def _drop_old_node(self, node_id: int) -> None:
        try:
            await self.remove_node(node_id)
        except ManagerError as err:
            log.warning("węzeł %d (zastąpiony): %s", node_id, err)

    async def _identify(self, node_id: int, attempts: int = IDENTITY_ATTEMPTS) -> str | None:
        """Odczytuje odcisk nowego węzła (kilka prób) i ewentualnie przejmuje kanały; zwraca komunikat przejęcia.

        Bez odcisku (urządzenie nie odpowiada, kontroler nie zna polecenia) łącznik działa jak dotąd.
        """
        self._identity_pending.add(node_id)
        try:
            fingerprint = self.fingerprints.get(node_id)
            for attempt in range(attempts):
                client = self.matter_client
                if fingerprint is not None or client is None:
                    break
                try:
                    async with asyncio.timeout(IDENTITY_TIMEOUT_SEC):
                        fingerprint = await identity.fetch_fingerprint(client, node_id)
                except TimeoutError:
                    fingerprint = None
                if fingerprint is None and attempt + 1 < attempts:
                    await asyncio.sleep(IDENTITY_RETRY_SEC)
            if fingerprint is None:
                log.warning("węzeł %d: bez odcisku certyfikatu - nie sprawdzono, czy był już sparowany", node_id)
                return None
            self._remember_fingerprint(node_id, fingerprint)
            async with self._change_lock:
                return await self._takeover(node_id)
        finally:
            self._identity_pending.discard(node_id)
            self._identity_checked.add(node_id)

    def _remember_fingerprint(self, node_id: int, fingerprint: str) -> None:
        self.fingerprints.set(node_id, fingerprint)
        self.pairing_codes.attach_fingerprint(node_id, fingerprint)  # zapisany kod idzie za egzemplarzem

    async def _identify_then_add(self, node_id: int) -> None:
        """Nowy węzeł spoza parowania z panelu: rozpoznanie, potem zwykłe dopisanie kanałów."""
        try:
            taken = await self._identify(node_id)
            if taken:
                self.identity_message = taken
        except (ManagerError, ConfigError, OSError) as err:
            log.error("węzeł %d: przejęcie kanałów nie powiodło się: %s", node_id, err)
        await self.auto_add()

    async def collect_fingerprints(self) -> None:
        """Zadanie w tle: odciski urządzeń sparowanych wcześniej, żeby rozpoznać je po ponownym parowaniu."""
        while True:
            await asyncio.sleep(FINGERPRINT_SCAN_SEC)
            try:
                await self.collect_fingerprints_once()
            except Exception:  # noqa: BLE001 - zadanie w tle nie może zatrzymać łącznika
                log.exception("odczyt odcisków urządzeń")

    async def collect_fingerprints_once(self) -> None:
        for node_id, node in list(self.core.nodes.items()):
            client = self.matter_client
            if client is None:
                return
            if is_zigbee(node_id):
                continue  # odcisk certyfikatu to pojęcie Matter
            now = time.monotonic()
            if (
                not node["available"]
                or self.fingerprints.has(node_id)
                or node_id in self._identity_pending
                or self._fingerprint_retry.get(node_id, 0.0) > now
            ):
                continue
            try:
                async with asyncio.timeout(IDENTITY_TIMEOUT_SEC):
                    fingerprint = await identity.fetch_fingerprint(client, node_id)
            except TimeoutError:
                fingerprint = None
            if fingerprint is None:
                self._fingerprint_retry[node_id] = now + FINGERPRINT_RETRY_SEC
                continue
            self._remember_fingerprint(node_id, fingerprint)
            log.info("węzeł %d: zapisano odcisk certyfikatu urządzenia", node_id)
            if not self._in_use(node_id) and self._takeover_possible(node_id):
                async with self._change_lock:
                    taken = await self._takeover(node_id)
                if taken:
                    self.identity_message = taken
                    await self.auto_add()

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
        if server and not _HOSTNAME.fullmatch(server):
            raise ManagerError("adres serwera SUPLA ma postać np. svr12.supla.org (bez https:// i portu)")
        if (not _MAIL.fullmatch(mail) or len(mail.encode("utf-8")) > 254
                or any(ord(c) < 32 or ord(c) == 127 for c in mail)):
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
            if self.supla_output is not None and (server, mail) != (self._supla_server, self._supla_mail):
                # Inne konto mogło dotąd nie przyjąć żadnego kanału: brak kanału w jego raporcie nie znaczy,
                # że ktoś go usunął (bez tego łącznik mógłby wycofać kanały, których nikt nie usunął).
                try:
                    forget_registration(self.supla_output)
                except ChannelConflictError as err:
                    log.error("supla: %s", err)
            self._supla_server, self._supla_mail = server, mail
            self.supla_error = None
            self.regenerate_supla()

    def regenerate_supla(self) -> None:
        if self.supla_output is None or not any(d.supla_channel != NO_CHANNEL for d in self.config.devices):
            return
        if not self._supla_mail:
            self.supla_error = "Nie podano konta SUPLA - wpisz e-mail w sekcji „Konto SUPLA”. Kanały powstaną po zapisaniu."
            log.warning(self.supla_error)
            return
        try:
            write_supla_config(
                self.config, self.supla_output, self._supla_server, self._supla_mail,
                nodes=self.core.nodes, can_identify=self.core.can_identify,
            )
            self.supla_error = None
        except (ChannelConflictError, ConfigError, ValueError, OSError) as err:
            self.supla_error = str(err)
            log.error("konfiguracja SUPLA: %s", err)

    # --- usuwanie kanałów SUPLA (supla_status.py, rozszerzenie supla-device m2s_device) ----

    def _without_channels(self, numbers: set[int]) -> tuple[list[Device], list[tuple[int, int]]]:
        """Urządzenia i lista „bez kanału” po usunięciu kanałów `numbers` z SUPLA.

        Urządzenie Matter/Zigbee zostaje sparowane, a jego endpoint trafia na listę „bez kanału”
        (inaczej `auto_add` od razu założyłby mu nowy kanał). Gniazdko i jego licznik to osobne kanały:
        usunięcie jednego nie rusza drugiego. Grupa świateł znika, a jej światła trafiają na listę
        „bez kanału”. Kanał wirtualny i wolny kanał po odłączonym urządzeniu po prostu znikają.
        """
        devices: list[Device] = []
        held: list[tuple[int, int]] = []
        released: list[tuple[int, int]] = []
        for dev in self.config.devices:
            if dev.supla_channel not in numbers:
                devices.append(dev)
                continue
            if dev.type in GROUP_TYPES:
                released += list(dev.members)
            elif dev.type in virtual.VIRTUAL_TYPES:
                self.core.forget_virtual(dev)
            elif dev.has_node and not dev.detached:
                held.append((dev.node_id, dev.endpoint))
                if dev.endpoint_down is not None:
                    held.append((dev.node_id, dev.endpoint_down))
        no_channel = self._no_channel_after(devices, released) + [t for t in held if t not in self.config.no_channel]
        return devices, list(dict.fromkeys(no_channel))

    async def _retire(self, numbers: set[int], reason: str) -> list[Device]:
        """Wycofuje numery w blokadzie i zapisuje konfigurację bez tych kanałów (pod `_change_lock`)."""
        if self.supla_output is None:
            raise ManagerError("łącznik działa bez konfiguracji SUPLA")
        removed = [d for d in self.config.devices if d.supla_channel in numbers]
        devices, no_channel = self._without_channels(numbers)
        try:
            previous = retire_channels(self.supla_output, numbers, reason)
        except ChannelConflictError as err:
            raise ManagerError(str(err)) from None
        try:
            await self._apply(devices, no_channel)
        except BaseException:
            restore_lock_text(self.supla_output, previous)
            raise
        # Po wycofaniu ostatniego kanału entrypoint czeka na nową konfigurację.
        # Zachowujemy blokadę numerów i tożsamość bramki.
        if not any(d.supla_channel != NO_CHANNEL for d in devices):
            self.supla_output.unlink(missing_ok=True)
        for number in numbers:
            self.rules.forget_channel(number)
            self.remotes.forget_channel(number)
            self.notify.forget_channel(number)
        return removed

    def _subdevice_groups(self) -> dict[int, tuple[int, list[int]]]:
        lock = load_lock(self.supla_output) if self.supla_output else None
        groups: dict[int, list[int]] = {}
        if lock:
            for number, entry in sorted(lock.channels.items()):
                if identifier := entry.get("subdevice_id"):
                    groups.setdefault(identifier, []).append(number)
        return {n: (identifier, members) for identifier, members in groups.items() for n in members}

    async def remove_channel(self, name: str, subdevice_channels: list[int] | None = None) -> str:
        """Panel: usuwa kanał z SUPLA. Bramka przestaje wysyłać ten numer; do czasu usunięcia kanału
        w SUPLA Cloud serwer odrzuca rejestrację (w Cloud „Konflikt” przy tym kanale i przycisk „Usuń”)."""
        async with self._change_lock:
            dev = self._find_channel(name)
            if dev.supla_channel == NO_CHANNEL:
                raise ManagerError("to urządzenie nie ma kanału SUPLA")
            number = dev.supla_channel
            try:
                members = self._subdevice_groups().get(number, (None, []))[1]
                if len(members) > 1 or subdevice_channels is not None:
                    if (not isinstance(subdevice_channels, list)
                            or any(type(n) is not int for n in subdevice_channels)
                            or members != subdevice_channels):
                        raise ManagerError("Potwierdź wszystkie kanały podurządzenia SUPLA. Odśwież panel.")
                numbers = set(members or [number])
                # Cloud po usunięciu może wstrzymać nowe numery aż do udanej
                # rejestracji z już znanymi kanałami. Pustej listy nie da się zgłosić.
                lock = load_lock(self.supla_output) if self.supla_output else None
                if not lock or not (lock.registered & set(lock.channels) - numbers - lock.held):
                    raise ManagerError("Najpierw zarejestruj w SUPLA inny kanał poza usuwanymi. "
                                       "Po usunięciu ostatniego serwer może zablokować dodawanie kanałów.")
                await self._retire(numbers, "panel")
            except ChannelConflictError as err:
                raise ManagerError(str(err)) from None
        if len(numbers) > 1:
            return (f"Wycofano kanały {', '.join(map(str, members))}. Usuń podurządzenie w SUPLA Cloud "
                    "na liście kanałów z oznaczeniem „Konflikt”. Do tego czasu bramka jest w SUPLA offline.")
        label = dev.caption or dev.name
        message = (
            f"Kanał {number} („{label}”) usunięty z bramki. Teraz usuń go w SUPLA Cloud: urządzenie, kanał "
            f"{number} (oznaczony „Konflikt”), „Usuń”. Do tego czasu bramka jest w SUPLA offline."
        )
        log.warning("panel: %s", message)
        return message

    async def check_supla_status(self) -> None:
        """Odczyt plików od supla-device (co kilka sekund z runner.py): oznaczenie przyjętych kanałów
        po udanej rejestracji, wycofanie kanałów usuniętych w SUPLA Cloud."""
        output = self.supla_output
        if output is None:
            return
        status, report = self.supla_watch.poll()
        try:
            written = output.stat().st_mtime
        except OSError:
            written = 0.0
        if status is not None and status.registered and status.time >= int(written):
            try:
                changed, regenerate = mark_registered(output, status.numbers, status.identity)
            except ChannelConflictError as err:
                log.error("supla: %s", err)
                changed = regenerate = False
            if changed:
                log.info("supla: rejestracja udana, kanały przyjęte przez serwer: %s", sorted(status.numbers))
            if regenerate:
                log.info("supla: serwer znowu przyjmuje nowe kanały - dopisuję wstrzymane")
                async with self._change_lock:
                    self.regenerate_supla()
        if report is None:
            return
        try:
            lock = load_lock(output)
        except ChannelConflictError as err:
            log.error("supla: raport konfliktu bez decyzji: %s", err)
            return
        decision = supla_status.evaluate_report(report, lock, max(written, self.supla_watch.started_at))
        if decision.kind in ("stale", "other_config"):
            return
        self.supla_watch.decision = decision
        for message in decision.messages:
            log.warning("supla: %s", message)
        if decision.retire:
            async with self._change_lock:
                try:
                    removed = await self._retire(set(decision.retire), "cloud")
                except (ManagerError, ConfigError, OSError) as err:
                    self.supla_error = f"Nie udało się wycofać kanałów usuniętych w SUPLA Cloud: {err}"
                    log.error(self.supla_error)
                    return
            names = ", ".join(f"{d.supla_channel} („{d.caption or d.name}”)" for d in removed)
            self.supla_message = f"W SUPLA Cloud usunięto kanał {names} - urządzenie zostaje sparowane, bez kanału."
            log.warning("supla: %s", self.supla_message)
        elif decision.hold:
            try:
                held = set_hold_new(output)
            except ChannelConflictError as err:
                log.error("supla: %s", err)
                return
            if held:
                async with self._change_lock:
                    self.regenerate_supla()

    def supla_channels_view(self) -> dict[str, Any]:
        """Stan rejestracji, konflikt i numery usunięte z SUPLA - dla zakładek Kanały i System."""
        try:
            lock = load_lock(self.supla_output) if self.supla_output else None
        except ChannelConflictError:
            lock = None
        view = self.supla_watch.view(lock)
        view["message"] = self.supla_message
        return view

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

    def thread_node_count(self) -> int:
        """Sparowane urządzenia Matter w sieci Thread - zostałyby bez łączności przy zmianie sieci."""
        return sum(
            1 for node_id, node in self.core.nodes.items()
            if not is_zigbee(node_id) and thread_map.is_thread(node.get("attributes") or {})
        )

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
        elif target.startswith(TARGET_REPLACE_PREFIX):
            self._old_of(self._find_channel(target[len(TARGET_REPLACE_PREFIX):]))
        elif target not in (TARGET_CHANNEL, TARGET_NONE, TARGET_COVER_RELAYS):
            raise ManagerError("nieznany wybór przeznaczenia urządzenia")
        client = self._client()
        # Kanały nowego węzła powstają dopiero po rozpoznaniu urządzenia (może przejąć swoje dawne kanały)
        # oraz po zapisaniu wyboru i nazwy.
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
            if node_id is not None:
                message += self._save_pairing_code(node_id, node, code, name)
            taken = None
            if node_id is not None and target.startswith(TARGET_REPLACE_PREFIX):
                # Zamiana wybrana przy parowaniu ma pierwszeństwo przed rozpoznaniem po certyfikacie.
                taken = await self._replace_after_pairing(node_id, node, target[len(TARGET_REPLACE_PREFIX):])
            elif node_id is not None and self._takeover_possible(node_id):
                await self._new_node_attributes(node_id, node)
                taken = await self._identify(node_id)
            if taken:
                # To samo urządzenie (albo zamiana): wybór kanału, grupy i nazwy z formularza jest pomijany.
                message += " " + taken
            else:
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

    def _save_pairing_code(self, node_id: int, node: Any, code: str, name: str) -> str:
        """Po udanym parowaniu: kod przy urządzeniu (gdy przełącznik w panelu jest włączony); dopisek do komunikatu."""
        if not self.pairing_codes.enabled or not isinstance(node_id, int) or is_zigbee(node_id):
            return ""
        try:
            pairing_codes.normalize(code)
        except pairing_codes.PairingCodesError as err:
            # Kontroler przyjął kod w postaci, której łącznik nie rozpoznaje - nic do zapisania, parowanie udane.
            log.info("węzeł %d: kod parowania w nieobsługiwanej postaci, nie zapisano: %s", node_id, err)
            return ""
        try:
            entry = self.pairing_codes.save(code, self._code_device(node_id, node, name))
        except pairing_codes.PairingCodesError as err:
            # Treść kodu nigdy nie trafia do dziennika ani do komunikatu.
            log.warning("węzeł %d: kod parowania nie został zapisany: %s", node_id, err)
            return f" Kodu parowania nie zapisano: {err}."
        log.info("węzeł %d: zapisano kod parowania (wpis %s)", node_id, entry.id)
        return " Kod parowania zapisany w bramce."

    def _code_device(self, node_id: int, node: Any, name: str = "") -> pairing_codes.DeviceInfo:
        attrs = node.get("attributes") if isinstance(node, dict) else None
        if not isinstance(attrs, dict) or not attrs:
            attrs = self.core.nodes.get(node_id, {}).get("attributes") or {}
        return pairing_codes.DeviceInfo(
            node_id=node_id,
            fingerprint=self.fingerprints.get(node_id),
            vendor_id=attrs.get("0/40/2"),
            product_id=attrs.get("0/40/4"),
            vendor=attrs.get("0/40/1"),
            product=attrs.get("0/40/3"),
            name=name or self._local_name(node_id, None),
        )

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
        rozróżnia dopisek rodzaju (`SENSOR_CAPTION_SUFFIX`), licznik gniazdka - „ - licznik”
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
            lights = [(node_id, e) for e in endpoints if endpoint_type(attributes, e) in GROUP_LIGHT_TYPES[group.type]]
            if not lights:
                return "To urządzenie nie trafiło do grupy, bo nie obsługuje wymaganych funkcji światła."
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

    # --- Zigbee ------------------------------------------------------------

    def _zigbee_service(self) -> Any:
        if self.zigbee is None or not self.zigbee.enabled:
            raise ManagerError("sieć Zigbee jest wyłączona (M2S_ZIGBEE_RADIO w .env)")
        return self.zigbee

    def _zigbee_running(self) -> bool:
        return bool(getattr(self.zigbee, "running", False))

    def _zigbee_join_active(self) -> dict[str, Any] | None:
        join = self.zigbee_join
        if join is None or time.monotonic() > join["until"] + ZIGBEE_JOIN_GRACE_SEC:
            return None
        return join

    def _zigbee_held(self, node_id: int) -> bool:
        """Nowe urządzenie Zigbee z okna parowania: kanały powstaną dopiero po zastosowaniu wyboru z panelu."""
        join = self._zigbee_join_active()
        return join is not None and is_zigbee(node_id) and node_id not in join["known"] and node_id not in join["done"]

    async def start_zigbee_join(self, seconds: int = 300, target: str = TARGET_CHANNEL, name: str = "") -> None:
        """Otwiera sieć Zigbee na `seconds`; nowe urządzenia dostają nazwę i przeznaczenie z formularza."""
        async with self.zigbee_join_lock:
            await self._set_zigbee_join(seconds, target, name)

    async def _set_zigbee_join(self, seconds: int, target: str, name: str) -> None:
        service = self._zigbee_service()
        target = target or TARGET_CHANNEL
        name = name.strip()[:MAX_CAPTION_LEN]
        if target.startswith(TARGET_GROUP_PREFIX):
            self._find_group(target[len(TARGET_GROUP_PREFIX):])
        elif target.startswith(TARGET_REPLACE_PREFIX):
            self._old_of(self._find_channel(target[len(TARGET_REPLACE_PREFIX):]))
        elif target not in (TARGET_CHANNEL, TARGET_NONE, TARGET_COVER_RELAYS):
            raise ManagerError("nieznany wybór przeznaczenia urządzenia")
        try:
            await service.permit(seconds)
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        if seconds <= 0:
            self.zigbee_join = None
            return
        self.zigbee_join = {
            "target": target,
            "name": name,
            "until": time.monotonic() + seconds,
            "known": {n for n in self.core.nodes if is_zigbee(n)},
            "pending": set(),  # dołączyło, czeka na zastosowanie wyboru
            "done": set(),
            "messages": [],
        }
        log.info("Zigbee: parowanie przez %d s (po sparowaniu: %s%s)", seconds, target, ", z nazwą" if name else "")

    async def cloud_zigbee_join(self, request_id: str, reply: Callable[[str], Awaitable[None]]) -> None:
        """Jedno żądanie SUPLA. Nie przejmuj okna z wyborem nazwy, grupy lub zamiany w panelu."""
        if not self._zigbee_running():
            await reply("unavailable")
            return
        if self.zigbee_join_lock.locked() or self.zigbee.permit_open:
            await reply("busy")
            return
        try:
            async with self.zigbee_join_lock:
                try:
                    async with asyncio.timeout(CLOUD_PERMIT_TIMEOUT_SEC):
                        await self._set_zigbee_join(300, TARGET_CHANNEL, "")
                except TimeoutError:
                    # Radio mogło już odebrać polecenie przed utratą odpowiedzi.
                    log.warning("Zigbee: brak potwierdzenia parowania z SUPLA, zamykam sieć")
                    with contextlib.suppress(ManagerError, TimeoutError):
                        async with asyncio.timeout(CLOUD_PERMIT_TIMEOUT_SEC):
                            await self._set_zigbee_join(0, TARGET_CHANNEL, "")
                    raise
                join = self.zigbee_join
                assert join is not None
                join["cloud_id"] = request_id
                join["cloud_received"] = asyncio.Event()
                ready = join["cloud_ready"] = asyncio.Event()
        except (ManagerError, TimeoutError):
            await reply("unavailable")
            return
        await reply("started")
        while not ready.is_set():
            if not self._zigbee_running():
                await reply("unavailable")
                return
            if self.zigbee_join is not join or not self.zigbee.permit_open:
                await reply("timeout")
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(ready.wait(), 1)
        await reply("success")

    def cloud_zigbee_received(self, request_id: str) -> None:
        join = self.zigbee_join
        if join and join.get("cloud_id") == request_id and join["cloud_ready"].is_set():
            join["cloud_received"].set()

    async def _zigbee_ready(self, node_id: int, joined_now: bool) -> None:
        """Urządzenie Zigbee rozpoznane (zigbee.py): wybór z okna parowania, potem zwykłe dopisanie kanałów."""
        join = self._zigbee_join_active()
        try:
            if join is not None and node_id not in join["known"] and node_id not in join["done"]:
                join["pending"].add(node_id)
                self.paired_dates.set_now(node_id)
                try:
                    if joined_now and "cloud_ready" in join:
                        # Zapis nowych kanałów powoduje restart supla-device. Daj mu czas na wynik SRPC.
                        join["cloud_ready"].set()
                        with contextlib.suppress(TimeoutError):
                            await asyncio.wait_for(join["cloud_received"].wait(), 1)
                        join["cloud_received"].set()
                    message = await self._apply_zigbee_choice(node_id, join)
                except (ManagerError, ConfigError, OSError, TimeoutError) as err:
                    message = f"urządzenie sparowane, ale nie udało się go przypisać: {err}"
                    log.error("Zigbee: %s", message)
                finally:
                    join["pending"].discard(node_id)
                    join["done"].add(node_id)
                join["messages"].append({"ieee": ieee_of(node_id), "message": message})
        finally:
            await self.auto_add()

    async def _apply_zigbee_choice(self, node_id: int, join: dict[str, Any]) -> str:
        target, name = join["target"], join["name"]
        message = f"Dołączyło {node_text(node_id)}."
        if target.startswith(TARGET_REPLACE_PREFIX):
            return message + " " + await self._replace_after_pairing(node_id, None, target[len(TARGET_REPLACE_PREFIX):])
        if name:
            index = len(join["done"]) + 1
            message += " " + await self._name_new_node(node_id, None, name if index == 1 else f"{name} {index}")
        if target != TARGET_CHANNEL:
            message += " " + await self._assign_new_node(node_id, None, target)
        return message

    def zigbee_view(self) -> dict[str, Any]:
        if self.zigbee is None:
            return {"enabled": False, "state": "disabled"}
        view = self.zigbee.status()
        view["z2s"] = self.z2s.view(self)
        join = self._zigbee_join_active()
        view["join"] = None if join is None else {
            "target": join["target"],
            "name": join["name"],
            "messages": join["messages"][-10:],
        }
        return view

    def zigbee_devices_view(self) -> dict[str, Any]:
        """Lista wszystkich urządzeń sieci Zigbee dla panelu - także bez kanału SUPLA (z powodem) i nierozpoznanych."""
        service = self.zigbee
        if service is None or not service.enabled:
            return {"enabled": False, "running": False, "devices": []}
        if not service.running:
            return {"enabled": True, "running": False, "state": service.state, "devices": []}
        candidates: dict[int, list[dict[str, Any]]] = {}
        for c in self.candidates():
            if is_zigbee(c["node_id"]):
                candidates.setdefault(c["node_id"], []).append(c)
        channels: dict[int, list[dict[str, Any]]] = {}
        groups: dict[int, list[dict[str, Any]]] = {}
        for dev in sorted(self.config.devices, key=lambda d: d.supla_channel):
            if dev.type in GROUP_TYPES:
                for node_id, endpoint in dev.members:
                    groups.setdefault(node_id, []).append({
                        "name": dev.name, "caption": dev.caption or dev.name, "endpoint": endpoint,
                        "supla_channel": dev.supla_channel,
                    })
            elif dev.has_node and not dev.detached and dev.supla_channel != NO_CHANNEL and is_zigbee(dev.node_id):
                channels.setdefault(dev.node_id, []).append({
                    "name": dev.name, "caption": dev.caption or dev.name, "type": dev.type, "endpoint": dev.endpoint,
                    "supla_channel": dev.supla_channel,
                })
        identify = {}
        for dev in list(self.config.devices) + list(self._extras):
            if dev.has_node and is_zigbee(dev.node_id) and dev.node_id not in identify and self.core.can_identify(dev):
                identify[dev.node_id] = dev.name
        auto = self.config.auto_add
        rows = []
        for item in service.devices_overview():
            key = zigbee_key(item["ieee"])
            own = channels.get(key, [])
            remote = self.remotes.find(key)
            name = (
                next((c["caption"] for c in own if c["type"] != "meter"), None) if own
                else self._local_name(key, 0) or (remote.name if remote is not None and remote.name else None)
                or next((n[2] for n in self.config.names if n[0] == key), None)
            )
            pending = []  # endpointy bez kanału: powód i czy da się dodać kanał przyciskiem
            for c in candidates.get(key, []):
                if c.get("in_group") or c.get("type") == relay_cover.RELAY_COVER_TYPE:
                    continue  # grupa jest osobno; roleta z dwóch przekaźników - tylko z zakładki Kanały
                reason = c.get("reason") or (
                    "obsługiwane, kanał jeszcze niedodany" + (" (powstanie sam)" if auto else " - dodaj kanał"))
                pending.append({
                    "endpoint": c.get("endpoint"), "type": c.get("type"), "reason": reason,
                    "can_add": bool(c.get("endpoint") is not None and (c.get("supported") or c.get("manual"))),
                    "remote": bool(c.get("remote")),
                })
            # Dlaczego urządzenie nie ma kanału (None - ma kanał albo jest w grupie; pozostałe endpointy w `pending`).
            if own or groups.get(key):
                why = None
            elif not item["initialized"]:
                why = "rozpoznanie niedokończone - kanał powstanie po pełnym rozpoznaniu urządzenia"
            elif self._zigbee_held(key):
                why = "czeka na wybór z okna parowania"
            elif key not in self.core.nodes:
                why = "jeszcze nieprzekazane do łącznika"
            elif pending:
                why = "; ".join(dict.fromkeys(p["reason"] for p in pending))
            else:
                why = "bez kanału SUPLA"
            rows.append({
                **item,
                "node_id": str(key),
                "name": name,
                "paired_at": self.paired_dates.get(key),
                "channels": own,
                "groups": groups.get(key, []),
                "pending": pending,
                "no_channel_reason": why,
                "remote": remote is not None,
                "identify": identify.get(key),
                "can_rename": not own and key in self.core.nodes,
                "can_remove": not self._in_use(key),
                "can_reconfigure": True,
            })
        rows.sort(key=lambda r: ((r["name"] or r["model"] or "").lower(), r["ieee"]))
        return {"enabled": True, "running": True, "state": service.state, "auto_add": auto, "devices": rows}

    async def zigbee_setup_new(self, channel: int) -> None:
        try:
            await self._zigbee_service().setup_new(channel)
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None

    async def zigbee_takeover(
        self, backup: Any, names_text: str | None = None, *, devices: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Przejmij sieć Zigbee2MQTT z opcjonalnymi nazwami i wskazówkami o urządzeniach."""
        service = self._zigbee_service()
        try:
            check_backup(backup)
            names = await asyncio.to_thread(z2m_names, names_text) if names_text else {}
            summary = await service.setup_takeover(backup, devices=devices)
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None
        summary["names"] = await self.import_zigbee_names(names) if names else 0
        return summary

    async def import_zigbee_names(self, names: dict[str, str]) -> int:
        """Nazwy urządzeń z Zigbee2MQTT jako nazwy lokalne (endpoint 0) - nie nadpisują nadanych w panelu."""
        async with self._change_lock:
            current = list(self.config.names)
            named = {(n, e) for n, e, _ in current}
            fresh = [
                (key, 0, name[:MAX_CAPTION_LEN])
                for ieee, name in names.items()
                if (key := zigbee_key(ieee), 0) not in named
            ]
            if fresh:
                await self._apply(list(self.config.devices), names=current + fresh, regenerate=False)
        log.info("Zigbee: nazwy z Zigbee2MQTT: %d", len(fresh))
        return len(fresh)

    async def zigbee_energy_scan(self) -> dict[str, Any]:
        try:
            return await self._zigbee_service().energy_scan()
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None

    async def zigbee_change_channel(self, channel: int) -> None:
        try:
            await self._zigbee_service().change_channel(channel)
        except ZigbeeError as err:
            raise ManagerError(str(err)) from None

    async def zigbee_reconfigure(self, node_id: int) -> str:
        """Ponowne rozpoznanie urządzenia Zigbee: powiązania, raportowanie i odczyt atrybutów od nowa."""
        if not is_zigbee(node_id):
            raise ManagerError("ponowne rozpoznanie dotyczy urządzeń Zigbee")
        try:
            details = await self._zigbee_service().reconfigure(node_id)
        except ZigbeeError as err:
            raise ManagerError(f"ponowne rozpoznanie nie powiodło się: {err}") from None
        await self.auto_add()
        text = f"{node_text(node_id)}: ponowne rozpoznanie zakończone."
        if details:
            text += "\nPilot:\n- " + "\n- ".join(details)
        return text

    async def zigbee_map_view(self, refresh: bool = False) -> dict[str, Any]:
        """Mapa sieci Zigbee (ten sam model co mapa Thread); `refresh` = skan tablic koordynatora i routerów."""
        service = self._zigbee_service()
        if refresh:
            try:
                await service.scan_topology()
            except ZigbeeError as err:
                raise ManagerError(str(err)) from None
        labels = {ieee_of(n): {**v, "node_id": str(n)} for n, v in self.node_labels().items() if is_zigbee(n)}
        return service.map_data(labels)

    # --- diagnostyka --------------------------------------------------------

    def diagnostics(self, node_id: int, full: bool = False) -> dict[str, Any]:
        if is_zigbee(node_id):
            if self.zigbee is None:
                raise ManagerError("sieć Zigbee jest wyłączona")
            try:
                return self.zigbee.diagnostics(node_id)
            except ZigbeeError as err:
                raise ManagerError(str(err)) from None
        node = self.core.nodes.get(node_id)
        if node is None:
            raise ManagerError(f"matter-server nie zna węzła {node_id}")
        return build_diagnostics(node_id, node, full)

    # --- historia energii --------------------------------------------------

    def meter_devices(self) -> list[Device]:
        """Kanały liczników energii (także odłączone - ich historia zostaje pod kanałem)."""
        return [d for d in self.config.devices if d.type in ("meter", dtsu.METER_TYPE)
                and d.supla_channel != NO_CHANNEL]

    def record_energy(self, now: float | None = None) -> None:
        """Bieżące pomiary wszystkich liczników do historii (wołane co energy.SAMPLE_SEC)."""
        for dev in self.meter_devices():
            if dev.type == dtsu.METER_TYPE:
                reading = self.dtsu.reading()
                if reading is not None and reading is not self._last_dtsu_sample:
                    source = f"{dtsu.SOURCE_ID}:{self.dtsu.source_revision}"
                    self.energy.sample_dtsu(dev.supla_channel, source, reading, self.dtsu.last_seen)
                    self._last_dtsu_sample = reading
                continue
            if dev.detached or not dev.has_node:
                continue
            self.energy.sample(dev.supla_channel, f"{dev.node_id}/{dev.endpoint}", self.core.meter_state(dev), now)

    def energy_meters(self) -> dict[str, Any]:
        """Lista liczników dla zakładki „Energia”: bieżące pomiary i sumy."""
        meters = []
        for dev in self.meter_devices():
            bidirectional = dev.type == dtsu.METER_TYPE
            totals = self.energy.summary(dev.supla_channel, bidirectional=bidirectional)
            if bidirectional:
                sample = self.dtsu.reading()
                # Historia może jeszcze zawierać stan poprzedniego źródła.
                totals.update(counter_kwh=sample.import_kwh if sample else None,
                              counter_export_kwh=sample.export_kwh if sample else None)
                values = None if sample is None else {
                    "power": sample.power, "frequency": sample.frequency,
                    "energy": sample.import_kwh, "export_energy": sample.export_kwh,
                }
            else:
                values = None if dev.detached else self.core.meter_state(dev)
            meters.append({
                "channel": dev.supla_channel,
                "name": dev.name,
                "caption": dev.caption or dev.name,
                "detached": dev.detached,
                "available": values is not None,
                "values": values,
                **totals,
            })
        return {
            "meters": meters,
            "persistent": self.energy.persistent,
            "storage_error": self.energy.error,
            "raw_keep_days": energy.RAW_KEEP_DAYS,
            "hourly_keep_days": energy.HOURLY_KEEP_DAYS,
        }

    def energy_view(self, channel: int, view: str, anchor: str | None) -> dict[str, Any]:
        dev = next((d for d in self.meter_devices() if d.supla_channel == channel), None)
        if dev is None:
            raise ManagerError(f"kanał {channel} nie jest licznikiem energii")
        data = self.energy.view(channel, view, anchor or None, bidirectional=dev.type == dtsu.METER_TYPE)
        data["caption"] = dev.caption or dev.name
        return data

    # --- mapa sieci Thread ---------------------------------------------------

    def node_labels(self) -> dict[int, dict[str, str]]:
        """Podpisy węzłów na mapie: kanały SUPLA, grupy i nazwy z panelu (bez danych sieci)."""
        channels: dict[int, list[str]] = {}
        groups: dict[int, list[str]] = {}
        for dev in sorted(self.config.devices, key=lambda d: d.supla_channel):
            if dev.type in GROUP_TYPES:
                for position, (node_id, _) in enumerate(dev.members, 1):
                    groups.setdefault(node_id, []).append(f"{dev.caption or dev.name}, światło {position}")
            elif dev.has_node and not dev.detached and dev.supla_channel != NO_CHANNEL:
                channels.setdefault(dev.node_id, []).append(f"kanał {dev.supla_channel}: {dev.caption or dev.name}")
        labels: dict[int, dict[str, str]] = {}
        for node_id, node in self.core.nodes.items():
            attrs = node.get("attributes") or {}
            product = str(attrs.get("0/40/3") or "")
            own = channels.get(node_id, [])
            # Licznik ma nazwę „<gniazdko> - licznik”, więc na mapie wystarcza pierwszy kanał urządzenia.
            label = (
                own[0].split(": ", 1)[1] if own
                else f"grupa {groups[node_id][0]}" if node_id in groups
                else self._local_name(node_id, None) or self._local_name(node_id, 1) or product or node_text(node_id)
            )
            detail = " · ".join(
                [p for p in (str(attrs.get("0/40/1") or ""), product) if p]
                + own + [f"grupa {g}" for g in groups.get(node_id, [])]
            )
            labels[node_id] = {"label": label, "detail": detail}
        return labels

    async def thread_map_view(self, refresh: bool = False) -> dict[str, Any]:
        """Mapa sieci Thread dla panelu; `refresh` = najpierw odczyt tablic sąsiadów z urządzeń."""
        client = self.matter_client
        if refresh:
            if client is None or self.core.matter is None:
                raise ManagerError("brak połączenia z kontrolerem Matter")
            await self.thread_map.refresh(client, self.core.nodes)
        border_router = await self.thread_map.border_router()
        data = thread_map.build(self.core.nodes, self.node_labels(), border_router)
        data["refresh"] = self.thread_map.last_refresh
        data["matter_connected"] = self.core.matter is not None
        data["border_router"] = {
            "configured": bool(self.thread_map.otbr_url) or self.radios.store.thread_radio is not None,
            "source": (border_router or {}).get("source", "otbr" if border_router else None),
            "found": border_router is not None,
            "error": self.thread_map.border_router_error,
        }
        return data

    # --- dane dla panelu ----------------------------------------------------

    def _device_view(self, dev: Device) -> dict[str, Any]:
        view = self._plain_view(dev)
        if dev.type in GROUP_TYPES:
            # Światła grupy z własnym widokiem (stan, suwaki, nazwa do komend) - panel pokazuje je pod grupą.
            by_target = {
                (d.node_id, d.endpoint): d for d in self.core.devices if d.type in SINGLE_LIGHTS
            }
            members = []
            for node_id, endpoint in dev.members:
                member = by_target.get((node_id, endpoint))
                members.append(
                    {
                        "node_id": str(node_id),
                        "transport": "zigbee" if is_zigbee(node_id) else "matter",
                        "endpoint": endpoint,
                        "device": self._plain_view(member) if member else None,
                    }
                )
            view["members"] = members
            seen = [t for n, _ in dev.members if (t := self.core.last_seen(n)) is not None]
            view["last_seen"] = max(seen) if seen else None
        return view

    def _plain_view(self, dev: Device) -> dict[str, Any]:
        if dev.type == dtsu.METER_TYPE:
            meter_view = self.dtsu.view()
            return {
                "name": dev.name, "caption": dev.caption or "", "transport": dev.transport,
                "type": dev.type, "node_id": dtsu.SOURCE_ID, "endpoint": 0, "ieee": None,
                "vendor": "DTSU666CT", "supla_channel": dev.supla_channel,
                "state": "sensor" if meter_view["online"] else "unavailable",
                "last_seen": meter_view["last_seen"], "detached": False, "virtual": False,
                "can_identify": False, "can_command": False, "can_detach": False, "can_group": False,
                "settings": {}, "groups": [], "energy": self.energy.summary(dev.supla_channel, bidirectional=True),
            }
        if dev.midea_id:
            return self._midea_view(dev, dev.midea_id)
        state = self.core.state_of(dev)
        attrs = self.core.nodes.get(dev.node_id, {}).get("attributes", {})
        view: dict[str, Any] = {
            "name": dev.name,
            "caption": dev.caption or "",
            # identyfikatory węzłów jako tekst: mogą przekraczać zakres liczb JavaScript
            "node_id": str(dev.node_id),
            "transport": dev.transport if dev.has_node or dev.detached else None,
            "ieee": dev.ieee,
            "endpoint": dev.endpoint,
            "type": dev.type,
            "supla_channel": dev.supla_channel,
            "state": {1: "on", 0: "off"}.get(state, "unavailable"),
            # nazwa licznika wynika z nazwy gniazdka i nie jest edytowalna
            "can_identify": self.core.can_identify(dev),
            "can_command": self.core.accepts_commands(dev),
            "startup": self.core.startup_of(dev),
            # ustawienia w samym urządzeniu (device_settings.py); dla grupy - wspólne albo "mixed"
            "settings": {} if dev.detached else self.core.settings_of(dev),
            "can_read_settings": not dev.detached and bool(ds.for_kind(dev.type)) and (dev.has_node or dev.type in GROUP_TYPES),
            "vendor": attrs.get("0/40/1"),
            "product": attrs.get("0/40/3"),
            "firmware": attrs.get("0/40/10"),
            "last_seen": self.core.last_seen(dev.node_id),
            "paired_at": self._paired_at(dev.node_id) if dev.has_node else None,
            "groups": [g.caption or g.name for g in self._groups_of((dev.node_id, dev.endpoint))]
            if dev.type in SINGLE_LIGHTS and dev.has_node
            else [],
            "caption_linked": dev.type == "meter"
            and dev.has_node
            and any(d.type == "onoff" and d.has_node and d.node_id == dev.node_id for d in self.config.devices),
            "virtual": dev.type in virtual.VIRTUAL_TYPES,
            "detached": dev.detached,
            "former_node_id": None if dev.former_node_id is None else str(dev.former_node_id),
        }
        matter_channel = (
            dev.supla_channel != NO_CHANNEL and dev.type not in GROUP_TYPES and dev.type not in virtual.VIRTUAL_TYPES
        )
        if matter_channel:
            # Zamiana i odłączanie (panel liczy z tego przyciski); odcisk = czy rozpoznamy urządzenie po ponownym parowaniu.
            view["replace_options"] = self.replace_options(dev)
            view["can_detach"] = dev.has_node
            view["can_group"] = dev.has_node and dev.type in LIGHT_TO_GROUP and self._other_group(dev.node_id) is None
            view["fingerprint"] = dev.has_node and self.fingerprints.has(dev.node_id)
        if dev.type in TRANSITION_TYPES and any(d is dev for d in self.config.devices):
            # ustawienie łącznika (devices.yaml), nie urządzenia: czas przejścia komend jasności i barwy
            view["transition"] = self.core.transition_of(dev) / 10
            view["transition_custom"] = dev.transition is not None
        if dev.type in SINGLE_LIGHTS and is_zigbee(dev.node_id) and light.level_path(dev.endpoint) in attrs:
            # ustawienie urządzenia w sieci Zigbee łącznika (nie kanału): 100% z SUPLA = tyle procent w lampie
            limit = getattr(self.zigbee, "max_brightness", None)
            if limit is not None:
                view["max_brightness"] = limit(dev.node_id, dev.endpoint)
                view["can_set_max_brightness"] = self._zigbee_running()
        if dev.has_node:
            view["device_info"] = self._device_info(dev, attrs)
            info = view["device_info"]
            if info.get("last_seen"):
                view["last_seen"] = info["last_seen"]
            view["can_reconfigure"] = is_zigbee(dev.node_id) and self._zigbee_running()
        if dev.detached:
            # Kanał bez źródła: stały stan „wolny” (supla-device pokazuje go jako offline).
            view.update(state="free", can_command=False, last_seen=None, product=None, vendor=None, firmware=None)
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
            view["energy"] = self.energy.summary(dev.supla_channel)  # dziś i w tym miesiącu, z historii
        return view

    def _paired_at(self, node_id: int) -> str | None:
        if is_zigbee(node_id):
            return self.paired_dates.get(node_id)
        return (self.core.nodes.get(node_id) or {}).get("date_commissioned")

    def _device_info(self, dev: Device, attrs: dict[str, Any]) -> dict[str, Any]:
        """Szczegóły urządzenia dla panelu: Zigbee - z sieci łącznika (adres sieciowy, LQI, RSSI, zasilanie,
        klastry), Matter - klastry endpointów z deskryptora węzła."""
        if is_zigbee(dev.node_id):
            describe = getattr(self.zigbee, "device_info", None)
            return (describe(dev.node_id) if describe is not None else None) or {}
        endpoints = []
        for key, value in sorted(attrs.items()):
            parts = key.split("/")
            if parts[1:] != ["29", "1"] or not isinstance(value, list) or parts[0] == "0":
                continue
            endpoints.append({
                "endpoint": int(parts[0]),
                "in": [f"0x{c:04x} {MATTER_CLUSTER_NAMES[c]}" if c in MATTER_CLUSTER_NAMES else f"0x{c:04x}"
                       for c in value if isinstance(c, int)],
            })
        endpoints.sort(key=lambda e: e["endpoint"])
        return {"endpoints": endpoints}

    # --- akcje lokalne: piloty ------------------------------------------------

    def actions_view(self) -> dict[str, Any]:
        """Zakładka „Akcje”: kanały do wyboru, piloty i ostatnie zdarzenia."""
        return {
            "channels": actions.channel_catalog(self.core.devices, self.core),
            "action_labels": actions.ACTION_LABELS,
            "value_actions": {k: list(v) for k, v in actions.VALUE_RANGES.items()},
            "remotes": self.remotes.view(self.core.nodes),
            "rules": self.rules.view(),
            "notify": self.notify.view(),
            "log": self.action_log.view(),
        }

    def _channel_title(self, channel: int) -> str:
        dev = self.runner.target(channel)
        return (dev.caption or dev.name) if dev is not None else f"Kanał {channel}"

    def _node_title(self, node_id: int) -> str:
        """Nazwa urządzenia w powiadomieniu: nazwa kanału (bez dopisku licznika), pilota albo nazwa lokalna."""
        for dev in self.config.devices:
            if dev.has_node and dev.node_id == node_id and dev.type != "meter":
                return dev.caption or dev.name
        remote = self.remotes.find(node_id)
        if remote is not None and (title := self.remotes.title(remote)):
            return title
        for group in self.groups():
            if any(n == node_id for n, _ in group.members):
                return f"{self._local_name(node_id, None) or node_text(node_id)} (grupa {group.caption or group.name})"
        return self._local_name(node_id, None) or node_text(node_id)

    def _gesture_title(self, node_id: int, gesture: str) -> str:
        remote = self.remotes.find(node_id)
        if remote is None:
            return f"{node_text(node_id)}: {gesture}"
        return f"{self.remotes.title(remote) or node_text(node_id)}: {dict(remote.gestures()).get(gesture, gesture)}"

    def _watched_nodes(self) -> set[int]:
        """Węzły sprawdzane przez powiadomienia o dostępności i baterii: za kanałami, w grupach i piloty."""
        used = {d.node_id for d in self.config.devices if d.has_node}
        for group in self.groups():
            used.update(n for n, _ in group.members)
        used.update(r.node_id for r in self.remotes.remotes)
        return used

    def notify_call(self, method: str, *args: Any) -> Any:
        """Zmiana powiadomień z panelu; błędy danych jako ManagerError."""
        try:
            if method == "save_rule":
                channels = {d.supla_channel: d for d in self.core.devices if d.supla_channel >= 0}
                return self.notify.save_rule(args[0], channels, self.remotes)
            return getattr(self.notify, method)(*args)
        except ValueError as err:
            raise ManagerError(str(err)) from None

    def rule_call(self, method: str, *args: Any) -> Any:
        """Zmiana reguły z panelu; błędy danych jako ManagerError (komunikat dla użytkownika)."""
        try:
            return getattr(self.rules, method)(*args)
        except ValueError as err:
            raise ManagerError(str(err)) from None

    def automation_tick(self) -> None:
        """Co ok. 0,1 s (runner.py): powtarzanie akcji pilota, reguły (zmiany stanów, progi, ponowienia)."""
        self.remotes.tick()
        self.rules.tick()
        self.notify.tick()

    def remote_call(self, method: str, node_id: int, *args: Any) -> None:
        """Zmiana pilota z panelu; błędy danych jako ManagerError (komunikat dla użytkownika)."""
        try:
            getattr(self.remotes, method)(node_id, *args)
        except ValueError as err:
            raise ManagerError(str(err)) from None
        if method == "restore":
            self.remotes.sync(self.core.nodes)

    # --- aktualizacje urządzeń ------------------------------------------------

    def device_updates_view(self) -> dict[str, Any]:
        """Matter i Zigbee w jednej liście (wiersze Zigbee z `kind: zigbee`); ustawienia, zlecenie i stan
        Zigbee osobno w `zigbee` (dwie sieci radiowe - po jednej aktualizacji w każdej)."""
        view = self.device_updates.view(enabled=self.config.update_check)
        for row in view["devices"]:
            row.setdefault("kind", "matter")
        if self.zigbee_updates is None:
            view["zigbee"] = None
            return view
        zview = self.zigbee_updates.view()
        view["devices"] = view["devices"] + zview.pop("devices")
        view["available_count"] = sum(1 for d in view["devices"] if d.get("offer"))
        history = [{**r, "kind": "matter"} for r in view["history"]] + [{**r, "kind": "zigbee"} for r in zview.pop("history")]
        view["history"] = sorted(history, key=lambda r: r.get("finished") or 0, reverse=True)[:device_updates.HISTORY_LEN]
        view["zigbee"] = zview
        return view

    def _zigbee_updates(self) -> Any:
        if self.zigbee_updates is None:
            raise ManagerError("sieć Zigbee jest wyłączona")
        return self.zigbee_updates

    async def device_update_check(self, node_id: int | None) -> None:
        """Sprawdzenie jednego urządzenia (czeka na wynik) albo wszystkich (w tle, panel odświeża listę)."""
        from .zigbee_updates import ZigbeeUpdateError

        try:
            if node_id is not None:
                if is_zigbee(node_id):
                    await self._zigbee_updates().check(node_id)
                else:
                    await self.device_updates.check(node_id)
                return
            started = False
            if self.core.matter is not None and not self.device_updates.check_all_running:
                self._spawn(self._device_update_check_all())
                started = True
            zu = self.zigbee_updates
            if zu is not None and zu.backend is not None and getattr(self.zigbee, "running", False) and not zu.check_all_running:
                self._spawn(self._zigbee_update_check_all())
                started = True
            if not started:
                if self.device_updates.check_all_running or (zu is not None and zu.check_all_running):
                    raise ManagerError("sprawdzanie już trwa")
                raise ManagerError("brak połączenia z kontrolerem Matter" + (" i sieć Zigbee nie działa" if zu is not None else ""))
        except (device_updates.DeviceUpdateError, ZigbeeUpdateError) as err:
            raise ManagerError(str(err)) from None

    async def _device_update_check_all(self) -> None:
        try:
            await self.device_updates.check_all()
        except device_updates.DeviceUpdateError:
            pass

    async def _zigbee_update_check_all(self) -> None:
        from .zigbee_updates import ZigbeeUpdateError

        try:
            await self._zigbee_updates().check_all(ask=True)
        except (ZigbeeUpdateError, ManagerError):
            pass

    async def device_update_start(self, node_id: int, local: bool = False) -> None:
        from .zigbee_updates import ZigbeeUpdateError

        try:
            if is_zigbee(node_id):
                await self._zigbee_updates().start(node_id, local=local)
            elif local:
                raise ManagerError("plik lokalny jest tylko dla urządzeń Zigbee")
            else:
                await self.device_updates.start(node_id)
        except (device_updates.DeviceUpdateError, ZigbeeUpdateError) as err:
            raise ManagerError(str(err)) from None

    def device_update_cancel(self) -> None:
        from .zigbee_updates import ZigbeeUpdateError

        try:
            self._zigbee_updates().cancel()
        except ZigbeeUpdateError as err:
            raise ManagerError(str(err)) from None

    def zigbee_update_settings(self, raw: Any) -> None:
        try:
            self._zigbee_updates().set_settings(raw)
        except ValueError as err:
            raise ManagerError(str(err)) from None

    def zigbee_update_upload(self, node_id: int, data: bytes, file_name: str | None) -> dict[str, Any]:
        from .zigbee_updates import ZigbeeUpdateError

        if not is_zigbee(node_id):
            raise ManagerError("plik lokalny jest tylko dla urządzeń Zigbee")
        try:
            return self._zigbee_updates().upload(node_id, data, file_name).as_dict()
        except ZigbeeUpdateError as err:
            raise ManagerError(str(err)) from None

    def zigbee_update_remove_file(self, node_id: int) -> None:
        from .zigbee_updates import ZigbeeUpdateError

        if not is_zigbee(node_id):
            raise ManagerError("plik lokalny jest tylko dla urządzeń Zigbee")
        try:
            self._zigbee_updates().remove_local(node_id)
        except ZigbeeUpdateError as err:
            raise ManagerError(str(err)) from None

    def device_update_forget(self) -> None:
        try:
            self.device_updates.forget()
        except device_updates.DeviceUpdateError as err:
            raise ManagerError(str(err)) from None

    def _midea_view(self, dev: Device, id_: str) -> dict[str, Any]:
        reading = self.midea.reading(id_)
        live = self.midea.live.get(id_)
        thermometer = dev.type == midea.TEMP_TYPE
        state = "unavailable"
        if reading is not None:
            if not thermometer:
                state = "off" if reading.mode == "OFF" else "on"
            elif reading.indoor is not None:
                state = "available"
        return {
            "name": dev.name, "caption": dev.caption or "", "transport": dev.transport,
            "type": dev.type, "node_id": f"midea_{id_}", "midea_id": id_, "endpoint": 0, "ieee": None,
            "vendor": "Midea", "supla_channel": dev.supla_channel, "state": state,
            "mode": reading.mode if reading else None, "target": reading.target if reading else None,
            "indoor": reading.indoor if reading else None, "outdoor": reading.outdoor if reading else None,
            "temperature": reading.indoor if reading and thermometer else None,
            "last_seen": live.seen if live else None,
            "caption_linked": thermometer and any(d.midea_id == id_ and d.type == midea.AC_TYPE
                                                   for d in self.config.devices),
            "detached": False, "virtual": False, "can_identify": False, "can_command": False,
            "can_detach": False, "can_group": False, "settings": {}, "groups": [],
        }

    def snapshot(self) -> dict[str, Any]:
        info = self.server_info
        # grupy bez kanału (jeszcze puste) na końcu listy
        devices = [
            self._device_view(d)
            for d in sorted(self.config.devices, key=lambda d: (d.supla_channel == NO_CHANNEL, d.supla_channel))
        ]
        try:
            groups = self._subdevice_groups()
        except ChannelConflictError:
            groups = {}  # panel pokaże błąd blokady, zapis nadal będzie zabroniony
        for view in devices:
            view["subdevice_id"], view["subdevice_channels"] = groups.get(view["supla_channel"], (None, []))
        extras = {(d.node_id, d.endpoint, d.type): self._device_view(d) for d in self._extras}
        candidates = []
        for c in self.candidates():
            item = {
                **c,
                "node_id": str(c["node_id"]),
                "transport": "zigbee" if is_zigbee(c["node_id"]) else "matter",
                "ieee": ieee_of(c["node_id"]) if is_zigbee(c["node_id"]) else None,
                "can_remove": not self._in_use(c["node_id"]),
                "can_reconfigure": is_zigbee(c["node_id"]) and self._zigbee_running(),
            }
            item["control"] = extras.get((c["node_id"], c["endpoint"], c.get("type")))
            candidates.append(item)
        return {
            "mqtt_connected": self.mqtt is not None,
            "matter_connected": self.core.matter is not None,
            "server": {
                "version": info.get("sdk_version"),
                "thread_dataset_set": bool(info.get("thread_credentials_set")),
                "bluetooth": bool(info.get("bluetooth_enabled")),
                # tryb pośrednika (BLE_PROXY): radiem Bluetooth jest telefon z panelem (ble_phone.py)
                "ble_proxy": bool(info.get("ble_proxy_enabled")),
            },
            "wifi": self.wifi_view(),
            "midea": self.midea.view(self.config.devices),
            "dtsu": {**self.dtsu.view(), "channel": self._dtsu_channel()},
            "auto_add": self.config.auto_add,
            "version": self.updates.info(),
            "supla": {"server": self._supla_server, "mail": self._supla_mail},
            "supla_error": self.identity_error() or self.supla_error
            or (None if self._supla_mail else "Nie podano konta SUPLA - wpisz e-mail w sekcji „Konto SUPLA”."),
            "devices": devices,
            "virtual": {
                "count": self.virtual_count(),
                "limit": virtual.MAX_VIRTUAL,
                "error": self.core.virtual_error,
            },
            "lights": self.lights(),
            "candidates": candidates,
            "commission": self.commission_state,
            "pairing_codes": self.pairing_codes_view(),  # bez samych kodów - te tylko przez reveal_pairing_code
            "identity_message": self.identity_message,
            "zigbee": self.zigbee_view(),
            "radios": self.radios.view(),
            "device_updates": self._device_updates_summary(),
            "supla_identity": self.identity_view(),
            "supla_channels": self.supla_channels_view(),
        }

    async def has_import_network(self, zigbee: dict[str, Any], radios: dict[str, Any]) -> bool:
        """Czy jest już sieć, do której bramka nie powinna proponować importu z ESP."""
        if radios.get("esp_network") or zigbee.get("network") or self.core.nodes:
            return True
        zigbee_dir = (getattr(self.zigbee, "data_dir", None)
                      or os.environ.get("M2S_ZIGBEE_DATA", "").strip() or ZigbeeSettings.data_dir)
        backup = Path(zigbee_dir) / BACKUP_NAME
        if not backup.is_symlink() and backup.is_file():
            return True
        if self.core.matter is not None:
            return False
        # Podczas rozruchu kontrolera odczyt stanu nie może wstrzymać obsługi urządzeń.
        return self._matter_had_nodes or await asyncio.to_thread(self._offline_matter_nodes)

    def _offline_matter_nodes(self) -> bool:
        config = self.config
        if any(d.has_node and not is_zigbee(d.node_id) for d in config.devices):
            return True
        if any(not is_zigbee(node) for d in config.devices for node, _ in d.members):
            return True
        if any(not is_zigbee(entry[0]) for entry in (*config.no_channel, *config.names)):
            return True
        # Sam plik tożsamości kontrolera ani pusty plik fabric nie oznaczają sparowanych węzłów.
        for path in _MATTER_DATA.glob("*.json"):
            if not _MATTER_NODE_FILE.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                continue
            try:
                with path.open("rb") as handle:
                    data = handle.read(_MATTER_NODE_FILE_LIMIT + 1)
                if len(data) <= _MATTER_NODE_FILE_LIMIT:
                    obj = json.loads(data)
                    if isinstance(obj, dict) and isinstance(obj.get("nodes"), dict) and obj["nodes"]:
                        return True
            except (OSError, ValueError, RecursionError):
                continue
        return False

    # --- zapisane kody parowania (pairing_codes.py) --------------------------

    def _matter_nodes(self) -> set[int]:
        return {n for n in self.core.nodes if not is_zigbee(n)}

    def _code_title(self, node_id: int) -> str | None:
        """Nazwa urządzenia z panelu (kanał, nazwa lokalna) albo None - wtedy nazwa zapisana przy kodzie."""
        title = self._node_title(node_id)
        return None if title == node_text(node_id) else title

    def _code_titles(self) -> dict[int, str]:
        return {n: t for n in self._matter_nodes() if (t := self._code_title(n))}

    def pairing_codes_view(self) -> dict[str, Any]:
        return self.pairing_codes.view(self._matter_nodes(), self._code_titles())

    def set_pairing_codes_enabled(self, enabled: bool) -> None:
        try:
            self.pairing_codes.set_enabled(enabled)
        except pairing_codes.PairingCodesError as err:
            raise ManagerError(str(err)) from None
        log.info("panel: zapisywanie kodów parowania %s", "włączone" if enabled else "wyłączone")

    def add_pairing_code(self, node_id: int, code: str) -> pairing_codes.Entry:
        """Kod dopisany ręcznie dla sparowanego urządzenia Matter (np. sparowanego przed tą funkcją)."""
        if is_zigbee(node_id) or node_id not in self.core.nodes:
            raise ManagerError("kod można dopisać tylko sparowanemu urządzeniu Matter")
        device = self._code_device(node_id, None)
        try:
            payload, _ = pairing_codes.normalize(code)
            vendor_id, product_id = pairing_codes.code_ids(payload)
            # Kod QR podaje producenta i model - musi pasować do urządzenia (pomyłka przy wielu naklejkach).
            if (vendor_id and device.vendor_id and vendor_id != device.vendor_id) or (
                product_id and device.product_id and product_id != device.product_id
            ):
                raise ManagerError("ten kod QR należy do innego modelu urządzenia (producent lub model się nie zgadza)")
            entry = self.pairing_codes.save(code, device, source="manual")
        except pairing_codes.PairingCodesError as err:
            raise ManagerError(str(err)) from None
        log.info("węzeł %d: dopisano kod parowania w panelu (wpis %s)", node_id, entry.id)
        return entry

    def reveal_pairing_code(self, entry_id: str) -> dict[str, Any]:
        try:
            return self.pairing_codes.reveal(self.pairing_codes.get(entry_id))
        except pairing_codes.PairingCodesError as err:
            raise ManagerError(str(err)) from None

    def pairing_code_qr(self, entry_id: str) -> str:
        """Treść kodu QR wpisu (do obrazu); błąd, gdy zapisano tylko kod numeryczny."""
        try:
            entry = self.pairing_codes.get(entry_id)
        except pairing_codes.PairingCodesError as err:
            raise ManagerError(str(err)) from None
        if entry.payload is None:
            raise ManagerError("zapisano tylko kod numeryczny - kodu QR nie da się z niego odtworzyć")
        return entry.payload

    def remove_pairing_code(self, entry_id: str) -> None:
        try:
            entry = self.pairing_codes.remove(entry_id)
        except pairing_codes.PairingCodesError as err:
            raise ManagerError(str(err)) from None
        log.info("panel: usunięto zapisany kod parowania (wpis %s)", entry.id)

    def export_pairing_codes(self) -> dict[str, Any]:
        return self.pairing_codes.export(self._matter_nodes(), self._code_titles())

    # --- tożsamość SUPLA (supla_identity.py, supla-device/entrypoint.sh) -----

    def _supla_dir(self) -> Path | None:
        return self.supla_output.parent if self.supla_output else None

    def identity_view(self) -> dict[str, Any]:
        return supla_identity.view(self._supla_dir())

    def identity_error(self) -> str | None:
        return supla_identity.blocked_message(self.identity_view())

    def request_new_identity(self) -> str:
        try:
            old = supla_identity.request_new_identity(self._supla_dir())
        except supla_identity.IdentityError as err:
            raise ManagerError(str(err)) from None
        log.warning("panel: zgoda na NOWĄ tożsamość SUPLA (porzucana: %s) - w SUPLA Cloud powstanie nowe urządzenie", old)
        if self.supla_output is not None:
            try:
                forget_registration(self.supla_output)   # nowe urządzenie w SUPLA nie ma jeszcze żadnego kanału
            except ChannelConflictError as err:
                log.error("supla: %s", err)
        return old

    def _device_updates_summary(self) -> dict[str, Any]:
        """Znaczek na zakładce „Ustawienia”: liczba dostępnych wersji i bieżąca aktualizacja."""
        job = self.device_updates.job
        summary = {
            "available_count": sum(1 for c in self.device_updates.checks.values() if c.offer is not None),
            "job": {"label": job.label, "phase": job.phase, "progress": job.progress} if job else None,
        }
        if self.zigbee_updates is not None:
            zigbee = self.zigbee_updates.summary()
            summary["available_count"] += zigbee["available_count"]
            summary["job"] = summary["job"] or zigbee["job"]
        return summary

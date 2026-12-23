# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Logika łącznika, niezależna od transportu (testowalna bez sieci).

Gniazdko (`onoff`):
  stan    `{"state": 1|0|-1}`            (-1 = niedostępne; supla-device przełącza kanał w offline)
  komenda `ON` / `OFF` / `TOGGLE`
Światło z regulacją bieli (`light_cct`), format dla rozszerzenia MatterLight w supla-device:
  stan    `S B T`  - S: 1/0/-1, B: jasność 1-100, T: biel 0 (ciepła) - 100 (zimna)
  komenda `B T`    - B: 0 = zgaś, 1-100 = jasność; T: 0-100 albo -1 = bez zmiany
Światło kolorowe (`light_rgb`, żarówka z barwą i bielą), format dla rozszerzenia MatterRgbLight:
  stan    `S M B T R G B` - S: 1/0/-1, M: 1 = biała, 2 = kolorowa, B: jasność 1-100,
          T: biel 0-100, R G B: kolor 0-255 (ostatni ustawiony, także gdy świeci biel)
  komenda `M B T R G B`   - M: 0 = zgaś, 1 = biel (B, T), 2 = kolor (B, R, G, B); pola
          nieużywane w danym trybie są pomijane
Grupa świateł (`light_group`, `light_rgb_group`, `light_dimmer_group`): tematy `<prefix>/group/<nazwa>/state|set`, format jak dla światła
  danego rodzaju (`light_cct` albo `light_rgb`).
  Stan zbiorczy: włączona, gdy świeci którekolwiek światło; jasność i biel z pierwszego
  świecącego (a gdy wszystkie zgaszone - z pierwszego dostępnego); niedostępna dopiero wtedy,
  gdy nie odpowiada żadne. Komenda trafia do wszystkich dostępnych świateł grupy naraz.
Czujniki (`leak` i kolejne, patrz sensor.py), dla kanałów ...Parsed w supla-device:
  stan    JSON z wartościami czujnika (np. `{"state": 1, "battery": 87}`); pusty komunikat =
          niedostępny. Komend nie ma.
Licznik energii (`meter`), dla kanału ElectricityMeterParsed w supla-device:
  stan    `{"voltage": V, "current": A, "power": W, "energy": kWh, "frequency": Hz}` - tylko
          pomiary zapisane dla urządzenia; pusty komunikat = niedostępne (kasuje też stan
          zachowany w brokerze, więc supla-device nie dostanie starych wartości)
  komend nie ma - łącznik nie subskrybuje dla licznika żadnego tematu
Roleta (`cover`, klaster WindowCovering), format dla rozszerzenia MatterCover (szczegóły w cover.py):
  stan    `S P D C` - S: 1/-1, P: pozycja 0 (otwarta) - 100 (zamknięta) albo -1, D: 0 stoi,
          1 otwiera się, 2 zamyka się; C: 1 = kalibracja w toku
  komenda `OPEN` / `CLOSE` / `STOP` / `0`-`100` (pozycja; 0 = OPEN, 100 = CLOSE)
Roleta na dwóch przekaźnikach (`cover_relays`), dla rozszerzenia MatterRelayCover (szczegóły
w relay_cover.py; pozycję liczy silnik czasowy w supla-device):
  stan    `S U D` - S: 1/-1, U i D: przekaźnik góra / dół 1/0/-1 (nieznany)
  komenda `UP ON` / `UP OFF` / `DOWN ON` / `DOWN OFF`; łącznik nie włączy przekaźnika, dopóki
          drugi nie jest zgłoszony jako wyłączony, a oba włączone naraz wyłącza
  dodatkowo `cmd` (polecenia z panelu do supla-device) i `position` (pozycja z supla-device)
Kanały wirtualne (`virtual_*`, patrz virtual.py): tematy `<prefix>/virtual/<nazwa>/state|set`, stan trzyma
  łącznik. Przełącznik jak gniazdko, żarówki jak `light_cct` / `light_rgb`; ściemniacz (rozszerzenie MatterDimmer):
  stan    `S B` - S: 1/0/-1, B: jasność 1-100
  komenda `B`   - 0 = wyłącz, 1-100 = jasność
  Kanał wirtualny jest dostępny zawsze, gdy działa łącznik (nie zależy od kontrolera Matter).
Światło z samą jasnością (`light_dimmer`, typ urządzenia Dimmable Light) ma format ściemniacza: stan `S B`, komenda `B`.
Kanał bez źródła (`detached`, wolny kanał wirtualny albo odłączone urządzenie) jest zawsze niedostępny.
Stany są publikowane z flagą retain.

Źródła węzłów: kontroler Matter (`matter_connected`, `handle_event`) i sieć Zigbee łącznika
(`zigbee_connected`, `zigbee_node`, patrz zigbee.py). Urządzenie Zigbee trafia tu jako węzeł o kluczu
z adresu IEEE (config.ZIGBEE_KEY_BASE) z atrybutami w tej samej postaci co węzeł Matter
(`endpoint/klaster/atrybut`, zigbee_model.py), a komendy idą do źródła, do którego należy węzeł
(`CommandSender`: `device_command`, `write_attribute`). Stan, tematy i komendy są więc wspólne.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Awaitable, Callable, Protocol

from . import cover, dtsu, light, meter, midea, relay_cover, sensor, virtual
from . import device_settings as ds
from .config import DIMMER_GROUP_TYPE, GROUP_MEMBER_TYPE, GROUP_TYPES, NO_CHANNEL, RGB_GROUP_TYPE, Config, Device, is_zigbee, node_text
from .matter_client import MatterConnectionError, MatterError
from .zigbee_model import UnsupportedAttribute as ZigbeeUnsupported
from .zigbee_model import ZigbeeError
from .zigbee_switch import SwitchError
from .topics import command_topic, position_topic, set_topic, state_topic

log = logging.getLogger(__name__)

ONOFF_CLUSTER = 0x0006
ONOFF_ATTRIBUTE = 0x0000
STATE_INVALID = -1
STARTUP_ATTRIBUTE = 0x4003  # OnOff.StartUpOnOff: null = ostatni stan
STARTUP_VALUES: dict[str, int | None] = ds.ONOFF_VALUES
STARTUP_NAMES = ds.ONOFF_NAMES
SETTING_TIMEOUT_SEC = 15.0  # zapis albo odczyt ustawienia urządzenia; dłużej panel nie czeka
SETTING_TIMEOUT_TEXT = "brak odpowiedzi w ciągu 15 s - urządzenie wyłączone, poza zasięgiem albo uśpione"
# Statusy Interaction Model Matter w odpowiedzi na zapis (spec. Matter, rozdz. 8.10; ZCL ma te same kody).
MATTER_STATUS = {
    0x01: "FAILURE", 0x7E: "UNSUPPORTED_ACCESS - brak uprawnień", 0x7F: "UNSUPPORTED_ENDPOINT",
    0x86: "UNSUPPORTED_ATTRIBUTE - urządzenie nie ma tego atrybutu", 0x87: "CONSTRAINT_ERROR - wartość poza zakresem",
    0x88: "UNSUPPORTED_WRITE - atrybut tylko do odczytu", 0x8D: "INVALID_DATA_TYPE", 0x94: "TIMEOUT",
    0x9C: "BUSY - urządzenie zajęte", 0xC3: "UNSUPPORTED_CLUSTER",
}
IDENTIFY_CLUSTER = 0x0003
IDENTIFY_SEC = 15  # tyle urządzenie daje o sobie znać (żarówka pulsuje, gniazdko miga diodą)
DIMMER_TYPE = "light_dimmer"
LIGHT_TYPES = ("light_cct", "light_rgb", DIMMER_TYPE, *GROUP_TYPES, *virtual.VIRTUAL_LIGHT_TYPES)
RGB_TYPE = "light_rgb"
RGB_KINDS = (RGB_TYPE, RGB_GROUP_TYPE, virtual.VIRTUAL_RGB)  # światło kolorowe, grupa takich świateł, żarówka wirtualna RGB

_COMMANDS = {
    "ON": "On",
    "1": "On",
    "TRUE": "On",
    "OFF": "Off",
    "0": "Off",
    "FALSE": "Off",
    "TOGGLE": "Toggle",
}

Publish = Callable[[str, str, bool], Awaitable[None]]


class CommandSender(Protocol):
    """Źródło węzłów przyjmujące komendy: klient matter-server albo sieć Zigbee łącznika."""

    async def device_command(
        self,
        node_id: int,
        endpoint_id: int,
        cluster_id: int,
        command_name: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

    async def write_attribute(self, node_id: int, attribute_path: str, value: Any) -> Any: ...


# Błędy komend, po których łącznik przypomina faktyczny stan zamiast przerywać obsługę.
COMMAND_ERRORS = (MatterError, MatterConnectionError, ZigbeeError)


def write_refusal(answer: Any) -> str | None:
    """Odmowa w odpowiedzi kontrolera Matter na `write_attribute` (lista `{"Path", "Status"}`); None - zapisane.

    Sieć Zigbee sama zgłasza odmowę wyjątkiem, więc jej odpowiedź (lista rekordów zigpy) jest tu pomijana."""
    if not isinstance(answer, list):
        return None
    for entry in answer:
        if not isinstance(entry, dict):
            continue
        status = entry.get("Status", entry.get("status"))
        if isinstance(status, int) and not isinstance(status, bool) and status != 0:
            return f"status {status}: {MATTER_STATUS.get(status, 'nieznany kod')}"
    return None


def onoff_path(endpoint: int) -> str:
    return f"{endpoint}/{ONOFF_CLUSTER}/{ONOFF_ATTRIBUTE}"


class BridgeCore:
    def __init__(self, config: Config, publish: Publish, virtual_store: virtual.VirtualStore | None = None):
        self._config = config
        self._publish = publish
        # Stan kanałów wirtualnych (bez pliku: tylko w pamięci).
        self._virtual = virtual_store if virtual_store is not None else virtual.VirtualStore()
        # Na czas publikacji przy zatrzymaniu łącznika: także kanały wirtualne są wtedy niedostępne.
        self._offline = False
        self._prefix = config.mqtt.topic_prefix
        self.midea: midea.MideaService | None = None
        self.dtsu: dtsu.DtsuService | None = None
        self._matter: CommandSender | None = None
        self._zigbee: CommandSender | None = None
        self._zigbee_drop: asyncio.Task[None] | None = None  # odłożone „offline” po utracie radia (zigbee_disconnected)
        # Węzły obu źródeł w jednym słowniku: klucze Matter i Zigbee się nie pokrywają (config.ZIGBEE_KEY_BASE).
        self._nodes: dict[int, dict[str, Any]] = {}
        self._published: dict[str, str] = {}
        # Kiedy węzeł ostatnio dał znak życia (czas systemowy); przetrwa ponowne połączenie z kontrolerem.
        self._last_seen: dict[int, float] = {}
        self._lock = asyncio.Lock()
        # Roleta na dwóch przekaźnikach: ostatni raport pozycji z supla-device (z czasem odbioru),
        # kolejka komend przekaźników i rolety, przy których oba przekaźniki były włączone.
        self._relay_positions: dict[str, tuple[dict[str, Any], float]] = {}
        self._relay_locks: dict[str, asyncio.Lock] = {}
        self._both_on: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        # Odbiorcy zmian stanu (reguły lokalne, rules.py): wywoływani po każdej zmianie węzła albo kanału wirtualnego.
        self.change_listeners: list[Callable[[], None]] = []
        self.set_devices(config.devices)

    def set_devices(self, devices: tuple[Device, ...] | list[Device]) -> None:
        self._devices = tuple(devices)
        # Licznik i czujniki nie przyjmują komend, więc nie mają tematu `set`.
        self._by_set_topic = {
            set_topic(self._prefix, d): d for d in self._devices
            if self.accepts_commands(d) or d.type == midea.AC_TYPE
        }
        self._by_position_topic = {
            position_topic(self._prefix, d): d for d in self._devices if d.type == relay_cover.RELAY_COVER_TYPE
        }
        self._by_node: dict[int, list[Device]] = {}
        for dev in self._devices:
            if dev.type in GROUP_TYPES:
                # Stan grupy zależy od każdego z jej świateł.
                for node_id in dict.fromkeys(node_id for node_id, _ in dev.members):
                    self._by_node.setdefault(node_id, []).append(dev)
            elif dev.has_node:
                self._by_node.setdefault(dev.node_id, []).append(dev)
        self._sync_native_groups()

    def _sync_native_groups(self) -> None:
        """Członkowie Zigbee grup świateł trafiają też do natywnych grup Zigbee (zigbee.py)."""
        set_groups = getattr(self._zigbee, "set_groups", None)
        if set_groups is not None:
            set_groups({d.name: list(d.members) for d in self._devices if d.type in GROUP_TYPES})

    @staticmethod
    def members_of(group: Device) -> list[Device]:
        """Widok świateł ograniczony do wspólnych funkcji grupy. Indywidualne sterowanie korzysta z pełnego typu."""
        return [
            Device(
                name=f"{group.name}:{node_id}/{endpoint}",
                node_id=node_id,
                endpoint=endpoint,
                type=GROUP_MEMBER_TYPE[group.type],
                supla_channel=NO_CHANNEL,
                transition=group.transition,
            )
            for node_id, endpoint in group.members
        ]

    @property
    def devices(self) -> tuple[Device, ...]:
        return self._devices

    @property
    def nodes(self) -> dict[int, dict[str, Any]]:
        return self._nodes

    @property
    def matter(self) -> CommandSender | None:
        return self._matter

    @property
    def zigbee(self) -> CommandSender | None:
        return self._zigbee

    def sender_of(self, node_id: int) -> CommandSender | None:
        """Źródło, które obsługuje węzeł (None, gdy z nim nie ma połączenia)."""
        return self._zigbee if is_zigbee(node_id) else self._matter

    def _drop_nodes(self, zigbee: bool) -> None:
        for node_id in [n for n in self._nodes if is_zigbee(n) == zigbee]:
            del self._nodes[node_id]

    @property
    def set_topics(self) -> list[str]:
        """Tematy subskrybowane przez łącznik: komendy (`set`) i raporty pozycji rolet na przekaźnikach."""
        return list(self._by_set_topic) + list(self._by_position_topic)

    # --- stan ---------------------------------------------------------------

    def _attributes(self, dev: Device) -> dict[str, Any] | None:
        if self.sender_of(dev.node_id) is None:
            return None
        node = self._nodes.get(dev.node_id)
        if node is None or not node["available"]:
            return None
        return node["attributes"]

    # --- kanały wirtualne (API także dla przyszłych reguł lokalnych) ----------

    def virtual_state(self, dev: Device) -> virtual.VirtualState | None:
        """Stan kanału wirtualnego albo None: to nie kanał wirtualny, kanał jest wolny (`detached`) albo łącznik się zatrzymuje."""
        if dev.type not in virtual.VIRTUAL_TYPES or dev.detached or self._offline:
            return None
        return self._virtual.get(dev.name)

    async def set_virtual(
        self,
        dev: Device,
        *,
        on: bool | None = None,
        brightness: int | None = None,
        temperature: int | None = None,
        rgb: tuple[int, int, int] | None = None,
    ) -> bool:
        """Zmienia stan kanału wirtualnego (zapis w pliku) i publikuje go; False dla kanału wolnego albo niewirtualnego.

        Znaczenie pól jak w `virtual.apply`; pola, których rodzaj kanału nie ma, są pomijane.
        """
        current = self.virtual_state(dev)
        if current is None:
            log.warning("%s: polecenie odrzucone - to nie jest czynny kanał wirtualny", dev.name)
            return False
        new = virtual.apply(dev.type, current, on=on, brightness=brightness, temperature=temperature, rgb=rgb)
        if new != current:
            self._virtual.set(dev.name, dev.type, new)
            self._changed()
        # Zawsze odsyłamy stan: supla-device czeka na potwierdzenie polecenia.
        await self._publish_devices([dev], force=True)
        return True

    def forget_virtual(self, dev: Device) -> None:
        """Kanał wirtualny usunięty albo przejęty przez nowy: następny zaczyna od stanu początkowego (wyłączony)."""
        self._virtual.forget(dev.name)

    @property
    def virtual_error(self) -> str | None:
        return self._virtual.error

    def state_of(self, dev: Device) -> int:
        if dev.type in virtual.VIRTUAL_TYPES:
            current = self.virtual_state(dev)
            return STATE_INVALID if current is None else int(current.on)
        if dev.detached:
            return STATE_INVALID
        if dev.type in GROUP_TYPES:
            current = self.light_state(dev)
            return STATE_INVALID if current is None else current["state"]
        attributes = self._attributes(dev)
        if attributes is None:
            return STATE_INVALID
        if dev.type in (cover.COVER_TYPE, relay_cover.RELAY_COVER_TYPE):
            return 1  # roleta: dostępna, gdy dostępny jest jej węzeł
        value = attributes.get(onoff_path(dev.endpoint))
        if isinstance(value, bool):
            return int(value)
        return STATE_INVALID

    def light_state(self, dev: Device) -> dict[str, int] | None:
        """Stan światła w skali SUPLA albo None, gdy niedostępne lub niepełne dane."""
        if dev.type in virtual.VIRTUAL_TYPES:
            current = self.virtual_state(dev)
            if current is None:
                return None
            result: dict[str, Any] = {
                "state": int(current.on),
                "brightness": current.brightness,
                "temperature": current.temperature if dev.type != virtual.VIRTUAL_DIMMER else None,
            }
            if dev.type == virtual.VIRTUAL_RGB:
                result["mode"] = current.mode
                result["rgb"] = current.rgb
            return result
        if dev.type in GROUP_TYPES:
            states = [s for member in self.members_of(dev) if (s := self.light_state(member)) is not None]
            if not states:
                return None
            lit = [s for s in states if s["state"] == 1]
            reference = (lit or states)[0]
            result = {
                "state": 1 if lit else 0,
                "brightness": reference["brightness"],
                "temperature": reference["temperature"],
            }
            if dev.type == RGB_GROUP_TYPE:
                result["mode"] = reference["mode"]
                result["rgb"] = reference["rgb"]
            return result
        attributes = self._attributes(dev)
        state = self.state_of(dev)
        if attributes is None or state == STATE_INVALID:
            return None
        level = attributes.get(light.level_path(dev.endpoint))
        mireds = attributes.get(light.mireds_path(dev.endpoint))
        if not isinstance(level, int) or isinstance(level, bool):
            return None
        low, high = light.mireds_range(attributes, dev.endpoint)
        temperature = light.mireds_to_temperature(mireds, low, high) if isinstance(mireds, int) else 50
        if dev.type == DIMMER_TYPE:
            temperature = None  # sama jasność, bez bieli
        result = {"state": state, "brightness": light.level_to_percent(level), "temperature": temperature}
        if dev.type == RGB_TYPE:
            mode, rgb = self._color_of(attributes, dev.endpoint)
            result["mode"] = mode
            result["rgb"] = rgb  # type: ignore[assignment]
        return result

    @staticmethod
    def _color_of(attributes: dict[str, Any], endpoint: int) -> tuple[int, tuple[int, int, int]]:
        """Tryb (1 = biel, 2 = kolor) i kolor RGB światła kolorowego."""
        matter_mode = attributes.get(light.color_mode_path(endpoint))
        mode = light.MODE_WHITE if matter_mode == light.COLOR_MODE_CT else light.MODE_COLOR
        hue = attributes.get(light.hue_path(endpoint))
        saturation = attributes.get(light.saturation_path(endpoint))
        x, y = attributes.get(f"{endpoint}/{light.COLOR_CLUSTER}/3"), attributes.get(f"{endpoint}/{light.COLOR_CLUSTER}/4")
        if matter_mode == light.COLOR_MODE_XY and isinstance(x, int) and isinstance(y, int):
            return mode, light.xy_to_rgb(x, y)
        if isinstance(hue, int) and isinstance(saturation, int):
            return mode, light.hs_to_rgb(hue, saturation)
        return mode, light.DEFAULT_RGB

    def meter_state(self, dev: Device) -> dict[str, float] | None:
        """Pomiary licznika w jednostkach SUPLA albo None, gdy niedostępny lub niepełne dane."""
        attributes = self._attributes(dev)
        if attributes is None:
            return None
        return meter.values(attributes, dev.endpoint, dev.measurements)

    def sensor_state(self, dev: Device) -> dict[str, float | int] | None:
        """Wartości czujnika (jednostki SUPLA) albo None, gdy niedostępny lub niepełne dane."""
        attributes = self._attributes(dev)
        if attributes is None:
            return None
        return sensor.values(attributes, dev.type, dev.endpoint, dev.measurements)

    def cover_state(self, dev: Device) -> dict[str, Any] | None:
        """Stan rolety (pozycja, kierunek, kalibracja, czy jedzie do pozycji) albo None, gdy niedostępna."""
        attributes = self._attributes(dev)
        if attributes is None:
            return None
        return cover.state(attributes, dev.endpoint)

    def relay_states(self, dev: Device) -> tuple[bool | None, bool | None] | None:
        """Roleta na dwóch przekaźnikach: stan przekaźnika góra i dół (None = nieznany) albo None, gdy niedostępna."""
        attributes = self._attributes(dev)
        if attributes is None or dev.endpoint_down is None:
            return None
        values = (attributes.get(onoff_path(dev.endpoint)), attributes.get(onoff_path(dev.endpoint_down)))
        return tuple(v if isinstance(v, bool) else None for v in values)  # type: ignore[return-value]

    def relay_cover_state(self, dev: Device) -> dict[str, Any] | None:
        """Pozycja z ostatniego raportu supla-device albo None, gdy raportu brak, jest stary lub urządzenie niedostępne."""
        report = self._relay_positions.get(dev.name)
        if report is None or self._attributes(dev) is None:
            return None
        values, received = report
        if time.monotonic() - received > relay_cover.POSITION_FRESH_SEC:
            return None
        return dict(values)

    def state_payload(self, dev: Device) -> str:
        if dev.type == dtsu.METER_TYPE:
            if self.dtsu is not None and not self._offline:
                sample = self.dtsu.reading()
                if sample is not None:
                    return sample.payload(energy_on_l3=self.dtsu.energy_on_l3)
            return '{"online":false}'
        if dev.midea_id:
            if self._offline or self.midea is None:
                return "-1"
            return self.midea.payload(dev.midea_id, dev.type)
        if dev.type in virtual.VIRTUAL_TYPES:
            return virtual.payload(dev.type, self.virtual_state(dev))
        if dev.type == cover.COVER_TYPE:
            return cover.payload(self.cover_state(dev))
        if dev.type == relay_cover.RELAY_COVER_TYPE:
            return relay_cover.payload(self.relay_states(dev))
        if dev.type in sensor.SENSOR_TYPES:
            current = self.sensor_state(dev)
            return "" if current is None else json.dumps(current)
        if dev.type == "meter":
            current = self.meter_state(dev)
            return "" if current is None else json.dumps(current)
        if dev.type in LIGHT_TYPES:
            current = self.light_state(dev)
            if dev.type in RGB_KINDS:
                if current is None:
                    return "-1 1 0 0 255 255 255"
                red, green, blue = current["rgb"]  # type: ignore[misc]
                return (
                    f"{current['state']} {current['mode']} {current['brightness']} "
                    f"{current['temperature']} {red} {green} {blue}"
                )
            if dev.type in (DIMMER_TYPE, DIMMER_GROUP_TYPE):
                return "-1 0" if current is None else f"{current['state']} {current['brightness']}"
            if current is None:
                return "-1 0 0"
            return f"{current['state']} {current['brightness']} {current['temperature']}"
        return json.dumps({"state": self.state_of(dev)})

    async def publish_midea(self, id_: str) -> None:
        """Tylko nowy odczyt z klimatyzatora może odnowić ważność stanu w supla-device."""
        devices = [d for d in self._devices if d.midea_id == id_]
        await self._publish_devices(devices, force=True, fresh_lan=True)

    async def publish_dtsu(self) -> None:
        devices = [d for d in self._devices if d.type == dtsu.METER_TYPE]
        await self._publish_devices(devices, force=True, fresh_lan=True)

    async def _publish_devices(
        self, devices: list[Device] | tuple[Device, ...], force: bool, *, fresh_lan: bool = False,
    ) -> None:
        async with self._lock:
            for dev in devices:
                local_meter = dev.type == dtsu.METER_TYPE
                lan = dev.midea_id is not None or local_meter
                if lan and not (fresh_lan or self._offline):
                    continue  # start, heartbeat ani zmiana węzła nie zastępują odczytu LAN
                topic = state_topic(self._prefix, dev)
                payload = self.state_payload(dev)
                if not force and self._published.get(topic) == payload:
                    continue
                await self._publish(topic, payload, not lan)
                if not local_meter and self._published.get(topic) != payload:
                    log.info("%s: %s", dev.name, payload or "(niedostępne)")
                self._published[topic] = payload

    async def publish_all(self) -> None:
        """Publikuje stan wszystkich urządzeń (także niezmieniony) - start i heartbeat."""
        await self._publish_devices(self._devices, force=True)

    async def publish_new(self) -> None:
        """Publikuje stany, których jeszcze nie wysłano (np. po dodaniu urządzenia)."""
        await self._publish_devices(self._devices, force=False)

    async def publish_offline(self) -> None:
        """Zatrzymanie łącznika: wszystkie kanały, także wirtualne, jako niedostępne (supla-device -> offline)."""
        self._offline = True
        try:
            await self._publish_devices(self._devices, force=True)
        finally:
            self._offline = False

    # --- Matter -> MQTT -----------------------------------------------------

    def _store_node(self, data: Any) -> int | None:
        if not isinstance(data, dict) or not isinstance(data.get("node_id"), int):
            return None
        node_id = data["node_id"]
        attributes = data.get("attributes")
        if data.get("available"):
            self._last_seen[node_id] = time.time()
        self._nodes[node_id] = {
            "available": bool(data.get("available")),
            "attributes": dict(attributes) if isinstance(attributes, dict) else {},
            "date_commissioned": data.get("date_commissioned")
            or (self._nodes.get(node_id) or {}).get("date_commissioned"),
        }
        return node_id

    async def matter_connected(self, matter: CommandSender, nodes: list[dict[str, Any]]) -> None:
        self._matter = matter
        self._drop_nodes(zigbee=False)
        for node in nodes or []:
            self._store_node(node)
        for dev in self._devices:
            if dev.type in GROUP_TYPES:
                for node_id, _ in dev.members:
                    if not is_zigbee(node_id) and node_id not in self._nodes:
                        log.warning("%s: węzeł %d z grupy nie istnieje w matter-server", dev.name, node_id)
                continue
            if not dev.has_node or is_zigbee(dev.node_id):
                continue  # kanał wirtualny, kanał bez źródła albo urządzenie Zigbee
            node = self._nodes.get(dev.node_id)
            if node is None:
                log.warning("%s: węzeł %d nie istnieje w matter-server", dev.name, dev.node_id)
            elif dev.type in sensor.SENSOR_TYPES:
                if (dev.type, dev.endpoint) not in sensor.slots(node["attributes"]):
                    log.warning(
                        "%s: węzeł %d nie ma czujnika typu %s na endpoincie %d",
                        dev.name,
                        dev.node_id,
                        dev.type,
                        dev.endpoint,
                    )
            elif dev.type == "meter":
                if dev.endpoint not in meter.endpoints(node["attributes"]):
                    log.warning(
                        "%s: węzeł %d nie ma pomiaru mocy ani energii na endpoincie %d",
                        dev.name,
                        dev.node_id,
                        dev.endpoint,
                    )
            elif dev.type == relay_cover.RELAY_COVER_TYPE:
                for endpoint in (dev.endpoint, dev.endpoint_down):
                    if onoff_path(endpoint) not in node["attributes"]:  # type: ignore[arg-type]
                        log.warning(
                            "%s: węzeł %d nie ma klastra OnOff na endpoincie %s",
                            dev.name,
                            dev.node_id,
                            endpoint,
                        )
            elif dev.type == cover.COVER_TYPE:
                if not cover.is_cover_endpoint(node["attributes"], dev.endpoint):
                    log.warning(
                        "%s: węzeł %d nie ma klastra WindowCovering na endpoincie %d",
                        dev.name,
                        dev.node_id,
                        dev.endpoint,
                    )
            elif onoff_path(dev.endpoint) not in node["attributes"]:
                log.warning(
                    "%s: węzeł %d nie ma klastra OnOff na endpoincie %d",
                    dev.name,
                    dev.node_id,
                    dev.endpoint,
                )
        await self.publish_all()

    async def matter_disconnected(self) -> None:
        self._matter = None
        self._drop_nodes(zigbee=False)
        await self.publish_all()

    # --- Zigbee -> MQTT -----------------------------------------------------

    async def zigbee_connected(self, source: CommandSender, nodes: dict[int, dict[str, Any]]) -> None:
        """Sieć Zigbee działa: węzły jak od kontrolera Matter (`available`, `attributes`), klucze z adresów IEEE."""
        self._zigbee = source
        self._cancel_zigbee_drop()
        self._drop_nodes(zigbee=True)
        for node_id, node in nodes.items():
            self._put_zigbee(node_id, node)
        self._sync_native_groups()
        for dev in self._devices:
            if dev.has_node and is_zigbee(dev.node_id) and dev.node_id not in self._nodes:
                log.warning("%s: %s nie jest w sieci Zigbee łącznika", dev.name, node_text(dev.node_id))
        await self.publish_all()

    def _put_zigbee(self, node_id: int, node: dict[str, Any]) -> None:
        if node.get("available"):
            self._last_seen[node_id] = float(node.get("last_seen") or time.time())
        self._nodes[node_id] = {
            "available": bool(node.get("available")),
            "attributes": dict(node.get("attributes") or {}),
        }

    async def zigbee_node(self, node_id: int, node: dict[str, Any] | None) -> None:
        """Nowy albo zmieniony stan urządzenia Zigbee (None: urządzenie opuściło sieć)."""
        if not is_zigbee(node_id):
            raise ValueError(f"{node_id} nie jest kluczem urządzenia Zigbee")
        if node is None:
            self._nodes.pop(node_id, None)
        else:
            self._put_zigbee(node_id, node)
        self._changed()
        if node_id in self._by_node:
            await self._publish_devices(self._by_node[node_id], force=False)

    async def zigbee_disconnected(self, grace: float = 0.0) -> None:
        """Radio Zigbee niedostępne: polecenia od razu odrzucane, a kanały przechodzą w offline po `grace` s
        (0 = od razu), o ile sieć nie wróci wcześniej (`zigbee_connected`). Zwłoka ma sens tylko wtedy, gdy sieć
        działa bez łącznika (pudełko z koordynatorem): krótkie ponowne połączenie nie jest wtedy awarią urządzeń."""
        self._zigbee = None
        self._cancel_zigbee_drop()
        if grace > 0:
            self._zigbee_drop = asyncio.get_running_loop().create_task(self._zigbee_offline_later(grace))
            return
        self._drop_nodes(zigbee=True)
        await self.publish_all()

    async def _zigbee_offline_later(self, grace: float) -> None:
        await asyncio.sleep(grace)
        self._zigbee_drop = None
        if self._zigbee is None:
            log.warning("Zigbee: radio nie wróciło w %.0f s - urządzenia Zigbee offline", grace)
            self._drop_nodes(zigbee=True)
            await self.publish_all()

    def _cancel_zigbee_drop(self) -> None:
        task, self._zigbee_drop = self._zigbee_drop, None
        if task is not None and not task.done():
            task.cancel()

    async def handle_event(self, event: str, data: Any) -> bool:
        """Zwraca True, gdy raport uzupełnił dotąd nieznaną ścieżkę atrybutu."""
        new_attribute = False
        node_id: int | None = None
        if event in ("node_added", "node_updated"):
            # Pierwszy raport węzła po restarcie serwera przychodzi tylko tędy,
            # nie jako attribute_updated.
            node_id = self._store_node(data)
        elif event == "node_removed":
            if isinstance(data, int):
                node_id = data
                self._nodes.pop(node_id, None)
        elif event == "attribute_updated":
            if isinstance(data, list) and len(data) == 3 and isinstance(data[0], int):
                node = self._nodes.get(data[0])
                if node is not None:
                    new_attribute = str(data[1]) not in node["attributes"]
                    node["attributes"][str(data[1])] = data[2]
                    node_id = data[0]
                    self._last_seen[node_id] = time.time()
        if node_id is not None:
            self._changed()
        if node_id is not None and node_id in self._by_node:
            await self._publish_devices(self._by_node[node_id], force=False)
            for dev in self._by_node[node_id]:
                if dev.type == relay_cover.RELAY_COVER_TYPE:
                    self._guard_relays(dev)
        return new_attribute

    def _changed(self) -> None:
        for listener in list(self.change_listeners):
            try:
                listener()
            except Exception:  # reguła nie może zatrzymać obsługi zdarzeń kontrolera
                log.exception("błąd odbiorcy zmiany stanu")

    def _guard_relays(self, dev: Device) -> None:
        """Oba przekaźniki rolety włączone (np. przyciski na urządzeniu): wyłączamy oba.

        Niezależnie od supla-device, więc działa też wtedy, gdy rozszerzenie nie pracuje.
        Komendy idą w osobnym zadaniu, żeby nie wstrzymywać obsługi zdarzeń kontrolera.
        """
        relays = self.relay_states(dev)
        if relays != (True, True):
            self._both_on.discard(dev.name)
            return
        if dev.name in self._both_on:
            return
        self._both_on.add(dev.name)
        log.warning("%s: oba przekaźniki rolety włączone - wyłączam oba", dev.name)
        for relay in (relay_cover.UP, relay_cover.DOWN):
            task = asyncio.create_task(self.set_relay(dev, relay, False))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # --- MQTT -> Matter -----------------------------------------------------

    async def _invoke(
        self, dev: Device, cluster: int, command: str, payload: dict[str, Any] | None = None, *, panel: bool = False
    ) -> bool:
        matter = self.sender_of(dev.node_id)
        if matter is None or self.state_of(dev) == STATE_INVALID:
            log.warning("%s: komenda %s odrzucona - urządzenie niedostępne", dev.name, command)
            return False
        try:
            switch = getattr(matter, "switch_from_panel", None) if panel and is_zigbee(dev.node_id) else None
            if switch and cluster == ONOFF_CLUSTER and command in ("On", "Off"):
                await switch(dev.node_id, dev.endpoint, command)
            elif payload is None:
                await matter.device_command(dev.node_id, dev.endpoint, cluster, command)
            else:
                await matter.device_command(dev.node_id, dev.endpoint, cluster, command, payload)
            log.info("%s: wysłano %s %s", dev.name, command, payload or "")
            return True
        except COMMAND_ERRORS as err:
            log.error("%s: komenda %s nie powiodła się: %s", dev.name, command, err)
            # Przypominamy faktyczny stan, żeby SUPLA nie pokazywała niewykonanej zmiany.
            await self._publish_devices([dev], force=True)
            if panel and isinstance(err, SwitchError):
                raise
            return False

    async def send_command(self, dev: Device, command: str, *, panel: bool = False) -> bool:
        """Wysyła On/Off/Toggle do urządzenia; False, gdy się nie udało."""
        if not self.accepts_commands(dev):
            return False
        if dev.type in virtual.VIRTUAL_TYPES:
            on = {"On": True, "Off": False}.get(command, self.state_of(dev) != 1)
            return await self.set_virtual(dev, on=on)
        if dev.type in GROUP_TYPES:
            if command == "Toggle":
                command = "Off" if self.state_of(dev) == 1 else "On"
            # Światło pamiętające poziom ponad swoją maksymalną jasność włączamy osobno (zigbee.py).
            over_limit = getattr(self._zigbee, "group_over_limit", None)
            apart = command == "On" and over_limit is not None and over_limit(dev.name)
            return await self._fan_out(
                dev,
                lambda member: self._invoke(member, ONOFF_CLUSTER, command),
                lambda _natives: None if apart else [(ONOFF_CLUSTER, command, None)],
            )
        return await self._invoke(dev, ONOFF_CLUSTER, command, panel=panel)

    # --- ustawienia w samym urządzeniu (device_settings.py) --------------------

    def _setting_value(self, dev: Device, setting: ds.Setting) -> dict[str, Any] | None:
        """Bieżąca wartość ustawienia urządzenia (pojedynczego) albo None, gdy niedostępne lub nieobsługiwane."""
        attributes = self._attributes(dev)
        if attributes is None or not ds.supported(setting, attributes, dev.endpoint):
            return None
        raw = attributes.get(setting.path(dev.endpoint))
        item: dict[str, Any] = {"value": ds.ui_value(setting, raw, attributes, dev.endpoint)}
        if setting.key == ds.STARTUP_TEMPERATURE:
            low, high = light.mireds_range(attributes, dev.endpoint)
            item["kelvin"] = ds.kelvin(raw)
            item["range_kelvin"] = [round(1_000_000 / high), round(1_000_000 / low)]  # ciepła - zimna
        return item

    def settings_of(self, dev: Device) -> dict[str, dict[str, Any]]:
        """Ustawienia urządzenia, które ono obsługuje, z bieżącą wartością (klucze z device_settings.py).

        Dla grupy: ustawienie, które ma choć jedno dostępne światło; wartość wspólna albo "mixed",
        `count` - ile świateł je ma."""
        result: dict[str, dict[str, Any]] = {}
        for setting in ds.for_kind(dev.type):
            if dev.type in GROUP_TYPES:
                items = [v for m in self.members_of(dev) if (v := self._setting_value(m, setting)) is not None]
                if not items:
                    continue
                values = {json.dumps(item["value"]) for item in items}
                merged = dict(items[0]) if len(values) == 1 else {"value": ds.MIXED}
                merged["count"] = len(items)
                result[setting.key] = merged
            elif (item := self._setting_value(dev, setting)) is not None:
                result[setting.key] = item
        return result

    async def apply_setting(
        self, dev: Device, key: str, value: Any, label: Callable[[Device], str] | None = None
    ) -> list[dict[str, Any]]:
        """Zapisuje ustawienie w urządzeniu i potwierdza je odczytem; dla grupy - w każdym jej świetle.

        Wynik: lista `{"target", "status": ok | failed | skipped, "message", "value"}` (po jednej pozycji
        na urządzenie). ValueError przy złej wartości albo ustawieniu spoza rodzaju kanału."""
        setting = ds.BY_KEY.get(key)
        if setting is None or dev.type not in setting.kinds:
            raise ValueError("to ustawienie nie dotyczy tego rodzaju urządzenia")
        ds.device_value(setting, value, {}, 0)  # zła wartość - błąd od razu, zanim cokolwiek wyślemy
        label = label or (lambda d: d.caption or d.name)
        targets = self.members_of(dev) if dev.type in GROUP_TYPES else [dev]
        results = await asyncio.gather(*(self._apply_one(t, setting, value, label(t)) for t in targets))
        for item in results:
            log.info("%s: %s = %r: %s (%s)", item["target"], setting.key, value, item["status"], item["message"])
        return list(results)

    async def _apply_one(self, dev: Device, setting: ds.Setting, value: Any, label: str) -> dict[str, Any]:
        result: dict[str, Any] = {"target": label, "status": "failed", "message": "", "value": None}
        sender, attributes = self.sender_of(dev.node_id), self._attributes(dev)
        if sender is None or attributes is None:
            result["message"] = "urządzenie niedostępne"
            return result
        if not ds.supported(setting, attributes, dev.endpoint):
            result.update(status="skipped", message="nie ma tego ustawienia")
            return result
        wanted = ds.device_value(setting, value, attributes, dev.endpoint)
        path = setting.path(dev.endpoint)
        try:
            async with asyncio.timeout(SETTING_TIMEOUT_SEC):
                answer = await sender.write_attribute(dev.node_id, path, wanted)
        except TimeoutError:
            result["message"] = SETTING_TIMEOUT_TEXT
            return result
        except COMMAND_ERRORS as err:
            result["message"] = f"zapis nie powiódł się: {err}"
            return result
        refused = write_refusal(answer)
        if refused is not None:
            result["message"] = f"urządzenie odrzuciło zapis ({refused})"
            return result
        attributes[path] = wanted
        read = getattr(sender, "read_attribute", None)
        note = "zapisano"
        if read is not None:
            try:
                async with asyncio.timeout(SETTING_TIMEOUT_SEC):
                    actual = await read(dev.node_id, path)
            except TimeoutError:
                note = "zapisano, ale odczyt potwierdzający nie przyszedł na czas"
            except COMMAND_ERRORS as err:
                note = f"zapisano, ale odczyt potwierdzający nie powiódł się: {err}"
            else:
                attributes[path] = actual
                if actual != wanted:
                    ui = ds.ui_value(setting, actual, attributes, dev.endpoint)
                    result.update(
                        value=ui,
                        message=f"urządzenie przyjęło zapis, ale zgłasza inną wartość: {ds.describe(setting, ui, actual)}",
                    )
                    return result
                note = "potwierdzone odczytem z urządzenia"
        ui = ds.ui_value(setting, attributes[path], attributes, dev.endpoint)
        result.update(status="ok", value=ui, message=f"{ds.describe(setting, ui, attributes[path])} - {note}")
        return result

    async def read_settings(
        self, dev: Device, label: Callable[[Device], str] | None = None
    ) -> list[dict[str, Any]]:
        """Odczytuje ustawienia wprost z urządzenia (dla grupy - z każdego światła).

        Zigbee: pyta o wszystkie ustawienia rodzaju kanału, także te jeszcze nieznane (urządzenie
        sparowane przed tą funkcją); nieobsługiwane znikają z listy. Matter: tylko obsługiwane (kontroler
        i tak trzyma ich bieżące wartości z subskrypcji)."""
        label = label or (lambda d: d.caption or d.name)
        settings = ds.for_kind(dev.type)
        if not settings:
            raise ValueError("ten rodzaj urządzenia nie ma ustawień")
        targets = self.members_of(dev) if dev.type in GROUP_TYPES else [dev]
        return list(await asyncio.gather(*(self._read_one(t, settings, label(t)) for t in targets)))

    async def _read_one(self, dev: Device, settings: list[ds.Setting], label: str) -> dict[str, Any]:
        result: dict[str, Any] = {"target": label, "status": "failed", "message": ""}
        sender, attributes = self.sender_of(dev.node_id), self._attributes(dev)
        read = getattr(sender, "read_attribute", None)
        if sender is None or attributes is None:
            result["message"] = "urządzenie niedostępne"
            return result
        if read is None:
            result["message"] = "źródło urządzenia nie pozwala na odczyt"
            return result
        found: list[str] = []
        for setting in settings:
            if not is_zigbee(dev.node_id) and not ds.supported(setting, attributes, dev.endpoint):
                continue
            path = setting.path(dev.endpoint)
            try:
                async with asyncio.timeout(SETTING_TIMEOUT_SEC):
                    attributes[path] = await read(dev.node_id, path)
            except ZigbeeUnsupported:
                attributes.pop(path, None)
                continue
            except TimeoutError:
                result["message"] = SETTING_TIMEOUT_TEXT
                return result
            except COMMAND_ERRORS as err:
                result["message"] = f"odczyt nie powiódł się: {err}"
                return result
            ui = ds.ui_value(setting, attributes[path], attributes, dev.endpoint)
            found.append(f"{setting.label.lower()}: {ds.describe(setting, ui, attributes[path])}")
        result.update(status="ok", message="; ".join(found) if found else "urządzenie nie ma żadnego z tych ustawień")
        return result

    def startup_of(self, dev: Device) -> str | None:
        """Zachowanie po powrocie zasilania: previous / on / off / toggle; None - brak danych albo nieobsługiwane.

        Dla grupy: wspólna wartość członków albo "mixed", gdy się różnią. Roleta i licznik go nie mają
        (przekaźnik silnika nie powinien się sam włączać po powrocie zasilania)."""
        item = self.settings_of(dev).get(ds.STARTUP_ONOFF)
        return None if item is None else item["value"]

    def can_set_startup(self, dev: Device) -> bool:
        return self.startup_of(dev) is not None

    async def set_startup(self, dev: Device, mode: str) -> bool:
        """Ustawia zachowanie po powrocie zasilania w samym urządzeniu (atrybut StartUpOnOff)."""
        if mode not in STARTUP_VALUES:
            raise ValueError(f"nieznany tryb: {mode}")
        if not self.can_set_startup(dev):
            log.warning("%s: zapis ustawienia odrzucony - urządzenie niedostępne", dev.name)
            return False
        results = await self.apply_setting(dev, ds.STARTUP_ONOFF, mode)
        done = [r for r in results if r["status"] != "skipped"]
        return bool(done) and all(r["status"] == "ok" for r in done)

    def last_seen(self, node_id: int) -> float | None:
        """Czas ostatniego znaku życia węzła (sekundy epoki) albo None, gdy nie było go od startu łącznika."""
        return self._last_seen.get(node_id)

    @staticmethod
    def accepts_commands(dev: Device) -> bool:
        """Ogólne komendy włącz/wyłącz. Termostat przyjmuje osobne polecenia HVAC."""
        return (dev.type not in ("meter", dtsu.METER_TYPE) and dev.type not in sensor.SENSOR_TYPES
                and dev.type not in midea.TYPES)

    def can_identify(self, dev: Device) -> bool:
        """Czy urządzenie (albo któreś światło grupy) ma klaster Identify; licznik i czujniki nie przyjmują komend."""
        if not self.accepts_commands(dev):
            return False
        if dev.type in GROUP_TYPES:
            return any(self.can_identify(member) for member in self.members_of(dev))
        attributes = self._attributes(dev) or {}
        prefix = f"{dev.endpoint}/{IDENTIFY_CLUSTER}/"
        return any(path.startswith(prefix) for path in attributes)

    async def identify(self, dev: Device, seconds: int = IDENTIFY_SEC) -> bool:
        """Każe urządzeniu dać o sobie znać; dla grupy - wszystkim jej światłom naraz."""
        if dev.type in GROUP_TYPES:
            return await self._fan_out(dev, lambda member: self.identify(member, seconds))
        return await self._invoke(dev, IDENTIFY_CLUSTER, "Identify", {"identifyTime": seconds})

    def _native_members(self, group: Device, members: list[Device]) -> list[Device]:
        """Światła grupy, które dostaną komendę jedną ramką natywnej grupy Zigbee (co najmniej dwa)."""
        native_of = getattr(self._zigbee, "native_members", None)
        if native_of is None:
            return []
        inside = set(native_of(group.name, [(m.node_id, m.endpoint) for m in members]))
        natives = [m for m in members if (m.node_id, m.endpoint) in inside]
        return natives if len(natives) >= 2 else []

    async def _fan_out(
        self,
        group: Device,
        action: Callable[[Device], Awaitable[bool]],
        frames: Callable[[list[Device]], list[tuple[int, str, dict[str, Any] | None]] | None] | None = None,
    ) -> bool:
        """Wykonuje komendę na wszystkich dostępnych światłach grupy; True, gdy udało się choć jedno.

        `frames` podaje komendy wspólne dla świateł z natywnej grupy Zigbee (None - każde światło osobno):
        te światła dostają je jedną ramką na całą grupę, pozostałe (Matter, spoza grupy) - pojedynczo."""
        members = [m for m in self.members_of(group) if self.state_of(m) != STATE_INVALID]
        if not members:
            log.warning("%s: komenda odrzucona - żadne światło grupy nie jest dostępne", group.name)
            return False
        natives = self._native_members(group, members) if frames is not None else []
        commands = frames(natives) if natives and frames is not None else None
        calls: list[Awaitable[bool]] = []
        if commands:
            calls.append(self._group_frames(group, natives, commands))
            members = [m for m in members if m not in natives]
        calls.extend(action(member) for member in members)
        results = await asyncio.gather(*calls)
        if not all(results):
            # Przypominamy faktyczny stan grupy, żeby SUPLA nie pokazywała niewykonanej zmiany.
            await self._publish_devices([group], force=True)
        return any(results)

    async def _group_frames(
        self, group: Device, natives: list[Device], commands: list[tuple[int, str, dict[str, Any] | None]]
    ) -> bool:
        source = self._zigbee
        targets = [(m.node_id, m.endpoint) for m in natives]
        try:
            for cluster, command, payload in commands:
                await source.group_command(group.name, targets, cluster, command, payload)  # type: ignore[union-attr]
                log.info("%s: wysłano %s %s do grupy Zigbee (%d świateł)", group.name, command, payload or "", len(targets))
        except COMMAND_ERRORS as err:
            log.error("%s: komenda dla grupy Zigbee nie powiodła się: %s", group.name, err)
            return False
        return True

    def _tradfri(self, node_id: int) -> bool:
        if not is_zigbee(node_id):
            return False
        attrs = self._nodes.get(node_id, {}).get("attributes") or {}
        vendor = str(attrs.get("0/40/1")).strip().upper()
        model = str(attrs.get("0/40/3")).upper().replace("Å", "A").replace(" ", "")
        return vendor in ("IKEA", "IKEA OF SWEDEN") and model.startswith("TRADFRIBULB")

    def _same_white(self, dev: Device, temperature: int) -> bool:
        """Pomiń ramkę tylko przy znanej bieli. CWS może pamiętać biel, choć świeci kolorem."""
        attrs = self._attributes(dev) or {}
        report = getattr(self._zigbee, "reported_white", None)
        if report is None or attrs.get(light.color_mode_path(dev.endpoint)) != light.COLOR_MODE_CT:
            return False
        mireds = report(dev.node_id, dev.endpoint)
        low, high = light.mireds_range(attrs, dev.endpoint)
        return (
            mireds is not None and low <= mireds <= high
            and mireds == attrs.get(light.mireds_path(dev.endpoint))
            and light.mireds_to_temperature(mireds, low, high) == temperature
        )

    def _color_transition(self, dev: Device, current: dict[str, int], brightness: int | None) -> int:
        """TRÅDFRI nie kończy rozjaśniania, gdy nakładają się dwa przejścia."""
        if (brightness is not None and brightness > 0
                and (current["state"] != 1 or brightness != current["brightness"])
                and self._tradfri(dev.node_id)):
            return 0
        return self.transition_of(dev)

    def _light_frames(
        self, group: Device, natives: list[Device], brightness: int | None, temperature: int | None,
        rgb: tuple[int, int, int] | None = None,
    ) -> list[tuple[int, str, dict[str, Any] | None]] | None:
        """Komendy dla natywnej grupy Zigbee; None, gdy światła potrzebują różnych wartości
        (zakres bieli, maksymalna jasność)."""
        frames: list[tuple[int, str, dict[str, Any] | None]] = []
        options = {"optionsMask": light.EXECUTE_IF_OFF, "optionsOverride": light.EXECUTE_IF_OFF}
        transition = color_transition = self.transition_of(group)
        if brightness is not None:
            brightness = max(0, min(100, brightness))
        if brightness:
            max_level = getattr(self._zigbee, "group_max_level", None)
            if max_level is not None and max_level(group.name) is None:
                return None
        if brightness and (rgb is not None or temperature is not None):
            # SUPLA zwykle przesyła pełną parę. Multicast dociera też do lamp chwilowo offline.
            recipients = self._native_members(group, self.members_of(group))
            if any(self._tradfri(m.node_id) for m in recipients):
                if (rgb is None and temperature is not None and len(natives) == len(recipients)
                        and all(self._same_white(m, temperature) for m in natives)):
                    temperature = None
                # Jeśli potrzebne są obie ramki, pierwsza ma skończyć się od razu.
                color_transition = 0
        if rgb is not None and brightness != 0:
            hue, saturation = light.rgb_to_hs(*rgb)
            frames.append((
                light.COLOR_CLUSTER, "MoveToHueAndSaturation",
                {"hue": hue, "saturation": saturation, "transitionTime": color_transition, **options},
            ))
        elif temperature is not None and 0 <= temperature <= 100 and brightness != 0:
            ranges = {light.mireds_range(self._attributes(m) or {}, m.endpoint) for m in natives}
            if len(ranges) != 1:
                return None
            low, high = ranges.pop()
            frames.append((
                light.COLOR_CLUSTER, "MoveToColorTemperature",
                {
                    "colorTemperatureMireds": light.temperature_to_mireds(temperature, low, high),
                    "transitionTime": color_transition, **options,
                },
            ))
        if brightness == 0:
            frames.append((ONOFF_CLUSTER, "Off", None))
        elif brightness is not None:
            frames.append((
                light.LEVEL_CLUSTER, "MoveToLevelWithOnOff",
                {
                    "level": light.percent_to_level(brightness), "transitionTime": transition,
                    "optionsMask": 0, "optionsOverride": 0,
                },
            ))
        return frames or None

    async def set_cover(self, dev: Device, command: str | int) -> bool:
        """Roleta: "open" / "close" / "stop" albo pozycja 1-99 (0 = otwarta, 100 = zamknięta)."""
        if command == cover.OPEN or command == 0:
            return await self._invoke(dev, cover.COVER_CLUSTER, cover.CMD_OPEN)
        if command == cover.CLOSE or command == 100:
            return await self._invoke(dev, cover.COVER_CLUSTER, cover.CMD_CLOSE)
        if command == cover.STOP:
            return await self._invoke(dev, cover.COVER_CLUSTER, cover.CMD_STOP)
        if isinstance(command, bool) or not isinstance(command, int) or not 0 < command < 100:
            log.warning("%s: nieznana komenda rolety %r", dev.name, command)
            return False
        attributes = self._attributes(dev)
        if attributes is not None and not cover.can_position(attributes, dev.endpoint):
            # Bez funkcji PA_LF urządzenie nie zna pozycji i nie ma komendy GoToLiftPercentage.
            log.warning("%s: roleta nie obsługuje ustawiania pozycji pośredniej (%d%%)", dev.name, command)
            await self._publish_devices([dev], force=True)
            return False
        return await self._invoke(
            dev, cover.COVER_CLUSTER, cover.CMD_GO_TO, {"liftPercent100thsValue": command * 100}
        )

    async def set_relay(self, dev: Device, relay: str, on: bool) -> bool:
        """Roleta na dwóch przekaźnikach: włącza albo wyłącza przekaźnik "up" lub "down".

        Blokada po stronie łącznika: przekaźnik włączamy tylko wtedy, gdy drugi jest zgłoszony
        przez urządzenie jako wyłączony (nieznany stan też blokuje). Komendy jednej rolety idą po kolei.
        """
        if dev.endpoint_down is None or relay not in (relay_cover.UP, relay_cover.DOWN):
            return False
        endpoint, other = (
            (dev.endpoint, dev.endpoint_down) if relay == relay_cover.UP else (dev.endpoint_down, dev.endpoint)
        )
        command = "On" if on else "Off"
        lock = self._relay_locks.setdefault(dev.name, asyncio.Lock())
        async with lock:
            matter, attributes = self.sender_of(dev.node_id), self._attributes(dev)
            if matter is None or attributes is None:
                log.warning("%s: komenda %s %s odrzucona - urządzenie niedostępne", dev.name, relay, command)
                return False
            if on and attributes.get(onoff_path(other)) is not False:
                log.warning(
                    "%s: blokada - przekaźnik %s nie włączony, bo drugi (endpoint %d) nie jest wyłączony",
                    dev.name,
                    relay,
                    other,
                )
                await self._publish_devices([dev], force=True)
                return False
            try:
                await matter.device_command(dev.node_id, endpoint, ONOFF_CLUSTER, command)
            except COMMAND_ERRORS as err:
                log.error("%s: komenda %s %s nie powiodła się: %s", dev.name, relay, command, err)
                await self._publish_devices([dev], force=True)
                return False
            log.info("%s: przekaźnik %s (endpoint %d): %s", dev.name, relay, endpoint, command)
            return True

    async def set_relay_cover(self, dev: Device, command: str | int) -> bool:
        """Polecenie z panelu dla rolety na dwóch przekaźnikach - do silnika czasowego w supla-device.

        False, gdy urządzenie jest niedostępne albo supla-device nie raportuje pozycji (polecenie by przepadło).
        """
        text = relay_cover.command_payload(command)
        if text is None:
            log.warning("%s: nieznana komenda rolety %r", dev.name, command)
            return False
        if self.relay_cover_state(dev) is None:
            log.warning("%s: komenda %s odrzucona - urządzenie niedostępne albo supla-device nie odpowiada", dev.name, text)
            return False
        await self._publish(command_topic(self._prefix, dev), text, False)
        log.info("%s: polecenie dla supla-device: %s", dev.name, text)
        return True

    @staticmethod
    def transition_of(dev: Device) -> int:
        """Czas przejścia komend jasności i barwy w dziesiątych częściach sekundy (ustawienie kanału albo domyślny)."""
        return light.TRANSITION if dev.transition is None else dev.transition

    async def set_light(self, dev: Device, brightness: int | None, temperature: int | None) -> bool:
        """Ustawia jasność (0 = zgaś, 1-100) i/lub biel (0-100). Pomija to, co już jest ustawione."""
        if dev.type in virtual.VIRTUAL_TYPES:
            if temperature is not None and not 0 <= temperature <= 100:
                temperature = None
            return await self.set_virtual(dev, brightness=brightness, temperature=temperature)
        if dev.type in GROUP_TYPES:
            # Każde światło porównuje polecenie z własnym stanem, więc grupa się wyrównuje.
            return await self._fan_out(
                dev,
                lambda member: self.set_light(member, brightness, temperature),
                lambda natives: self._light_frames(
                    dev, natives, brightness, None if dev.type == DIMMER_GROUP_TYPE else temperature
                ),
            )
        current = self.light_state(dev)
        if current is None:
            log.warning("%s: komenda światła odrzucona - urządzenie niedostępne", dev.name)
            return False
        ok = True
        if (temperature is not None and not 0 <= temperature <= 100) or dev.type == DIMMER_TYPE:
            temperature = None
        if brightness is not None:
            brightness = max(0, min(100, brightness))
        attrs = self._attributes(dev) or {}
        # CWS w grupie WS może nadal świecić kolorem mimo zapamiętanej docelowej temperatury.
        color_lamp = light.is_color_capable(attrs, dev.endpoint)
        if color_lamp and brightness == 0:
            temperature = None
        if temperature is not None and (
            temperature != current["temperature"]
            or (color_lamp and attrs.get(light.color_mode_path(dev.endpoint)) != light.COLOR_MODE_CT)
        ):
            low, high = light.mireds_range(attrs, dev.endpoint)
            ok &= await self._invoke(
                dev,
                light.COLOR_CLUSTER,
                "MoveToColorTemperature",
                {
                    "colorTemperatureMireds": light.temperature_to_mireds(temperature, low, high),
                    "transitionTime": self._color_transition(dev, current, brightness),
                    "optionsMask": light.EXECUTE_IF_OFF,
                    "optionsOverride": light.EXECUTE_IF_OFF,
                },
            )
        if brightness is not None:
            if brightness == 0:
                if current["state"] == 1:
                    ok &= await self._invoke(dev, ONOFF_CLUSTER, "Off")
            elif current["state"] != 1 or brightness != current["brightness"]:
                ok &= await self._invoke(
                    dev,
                    light.LEVEL_CLUSTER,
                    "MoveToLevelWithOnOff",
                    {
                        "level": light.percent_to_level(brightness),
                        "transitionTime": self.transition_of(dev),
                        "optionsMask": 0,
                        "optionsOverride": 0,
                    },
                )
        return ok

    async def set_light_rgb(
        self,
        dev: Device,
        brightness: int | None,
        temperature: int | None,
        rgb: tuple[int, int, int] | None,
    ) -> bool:
        """Światło kolorowe: `rgb` ustawia kolor, `temperature` biel (kolor ma pierwszeństwo).

        Bez żadnego z nich zmienia się tylko jasność w bieżącym trybie. Pomija to, co już jest ustawione.
        """
        if dev.type in virtual.VIRTUAL_TYPES:
            if rgb is not None and brightness == 0:
                rgb = None  # jak dla prawdziwej żarówki: polecenie „zgaś” nie zmienia koloru
            return await self.set_virtual(dev, brightness=brightness, temperature=temperature, rgb=rgb)
        if dev.type == RGB_GROUP_TYPE:
            # Każde światło porównuje polecenie z własnym stanem, więc grupa się wyrównuje.
            return await self._fan_out(
                dev,
                lambda member: self.set_light_rgb(member, brightness, temperature, rgb),
                lambda natives: self._light_frames(dev, natives, brightness, temperature, rgb),
            )
        current = self.light_state(dev)
        attributes = self._attributes(dev)
        if current is None or attributes is None:
            log.warning("%s: komenda światła odrzucona - urządzenie niedostępne", dev.name)
            return False
        if brightness is not None:
            brightness = max(0, min(100, brightness))
        ok = True
        options = {"optionsMask": light.EXECUTE_IF_OFF, "optionsOverride": light.EXECUTE_IF_OFF}
        if rgb is not None and brightness != 0:
            hue, saturation = light.rgb_to_hs(*rgb)
            now_hue, now_saturation = light.rgb_to_hs(*current["rgb"])  # type: ignore[misc]
            if current["mode"] != light.MODE_COLOR or (hue, saturation) != (now_hue, now_saturation):
                ok &= await self._invoke(
                    dev,
                    light.COLOR_CLUSTER,
                    "MoveToHueAndSaturation",
                    {"hue": hue, "saturation": saturation,
                     "transitionTime": self._color_transition(dev, current, brightness), **options},
                )
        elif temperature is not None and brightness != 0:
            temperature = max(0, min(100, temperature))
            if current["mode"] != light.MODE_WHITE or temperature != current["temperature"]:
                low, high = light.mireds_range(attributes, dev.endpoint)
                ok &= await self._invoke(
                    dev,
                    light.COLOR_CLUSTER,
                    "MoveToColorTemperature",
                    {
                        "colorTemperatureMireds": light.temperature_to_mireds(temperature, low, high),
                        "transitionTime": self._color_transition(dev, current, brightness),
                        **options,
                    },
                )
        if brightness is not None:
            if brightness == 0:
                if current["state"] == 1:
                    ok &= await self._invoke(dev, ONOFF_CLUSTER, "Off")
            elif current["state"] != 1 or brightness != current["brightness"]:
                ok &= await self._invoke(
                    dev,
                    light.LEVEL_CLUSTER,
                    "MoveToLevelWithOnOff",
                    {
                        "level": light.percent_to_level(brightness),
                        "transitionTime": self.transition_of(dev),
                        "optionsMask": 0,
                        "optionsOverride": 0,
                    },
                )
        return ok

    async def handle_mqtt(self, topic: str, payload: bytes | str | None, retain: bool = False) -> None:
        if isinstance(payload, (bytes, bytearray)):
            text = payload.decode("utf-8", errors="replace")
        else:
            text = "" if payload is None else str(payload)
        reporter = self._by_position_topic.get(topic)
        if reporter is not None:
            values = None if retain else relay_cover.parse_position(text)
            if values is None:
                log.warning("%s: pominięto raport pozycji %r", reporter.name, text[:40])
            else:
                self._relay_positions[reporter.name] = (values, time.monotonic())
            return
        dev = self._by_set_topic.get(topic)
        if dev is None:
            return
        if retain:
            # Zachowana komenda to polecenie sprzed restartu - nie wykonujemy go ponownie.
            log.warning("%s: pominięto komendę z flagą retain", dev.name)
            return
        if dev.type == midea.AC_TYPE:
            if self.midea is not None and dev.midea_id:
                try:
                    await self.midea.exchange(dev.midea_id, midea.parse_command(text))
                except midea.MideaError as err:
                    log.warning("%s: %s", dev.name, err)
            return
        if dev.type == relay_cover.RELAY_COVER_TYPE:
            parsed = relay_cover.parse_relay_command(text)
            if parsed is None:
                log.warning("%s: nieznana komenda przekaźników rolety %r", dev.name, text[:40])
                return
            await self.set_relay(dev, *parsed)
            return
        if dev.type == cover.COVER_TYPE:
            command = cover.parse_command(text)
            if command is None:
                log.warning("%s: nieznana komenda rolety %r", dev.name, text[:40])
                return
            await self.set_cover(dev, command)
            return
        if dev.type in RGB_KINDS:
            try:
                values = [int(part) for part in text.split()]
            except ValueError:
                values = []
            if len(values) != 6 or values[0] not in (0, light.MODE_WHITE, light.MODE_COLOR):
                log.warning("%s: nieznana komenda światła %r", dev.name, text[:40])
                return
            mode, brightness, temperature = values[0], values[1], values[2]
            color = tuple(max(0, min(255, v)) for v in values[3:6])
            if mode == 0:
                await self.set_light_rgb(dev, 0, None, None)
            elif mode == light.MODE_WHITE:
                await self.set_light_rgb(dev, brightness, temperature if temperature >= 0 else None, None)
            else:
                await self.set_light_rgb(dev, brightness, None, color)  # type: ignore[arg-type]
            return
        if dev.type in LIGHT_TYPES:
            try:
                values = [int(part) for part in text.split()]
            except ValueError:
                values = []
            if not 1 <= len(values) <= 2:
                log.warning("%s: nieznana komenda światła %r", dev.name, text[:40])
                return
            temperature = values[1] if len(values) == 2 and values[1] >= 0 else None
            await self.set_light(dev, values[0], temperature)
            return
        command = _COMMANDS.get(text.strip().strip('"').upper())
        if command is None:
            log.warning("%s: nieznana komenda %r", dev.name, text[:40])
            return
        await self.send_command(dev, command)

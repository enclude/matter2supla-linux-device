# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Atrapy dla testów Zigbee: zrzuty urządzeń i fałszywa brama `zha` (bez radia i bez biblioteki).

Wszystkie urządzenia tutaj są syntetyczne - złożone ręcznie według specyfikacji ZCL (numery klastrów
i atrybutów), nie zrzucone z prawdziwego sprzętu. Adresy IEEE są zmyślone.
"""

from __future__ import annotations

import asyncio
from typing import Any

PLUG_IEEE = "00:11:22:33:44:55:66:01"
BULB_IEEE = "00:11:22:33:44:55:66:02"
BULB2_IEEE = "00:11:22:33:44:55:66:03"
CONTACT_IEEE = "00:11:22:33:44:55:66:04"
MOTION_IEEE = "00:11:22:33:44:55:66:06"
COORDINATOR_IEEE = "00:11:22:33:44:55:66:00"


def plug_snapshot(on: bool = True, available: bool = True) -> dict[str, Any]:
    """Gniazdko z pomiarem: OnOff, Metering i ElectricalMeasurement na jednym endpoincie."""
    return {
        "ieee": PLUG_IEEE, "nwk": 0x1A2B, "manufacturer": "Synthetic", "model": "Plug Z1", "firmware": "1.2.3",
        "quirk": None, "power_source": "Mains", "logical_type": "Router", "available": available,
        "initialized": True, "last_seen": 1_700_000_000.0, "lqi": 200, "rssi": -55,
        "endpoints": {
            "1": {
                "profile": 260, "device_type": 0x0051,
                "in": {
                    "0": {"4": "Synthetic", "5": "Plug Z1"},
                    "3": {},
                    "6": {"0": int(on), "16387": 255},
                    "1794": {"0": 12345, "768": 0, "769": 1, "770": 1000},
                    "2820": {"1285": 2301, "1288": 125, "1291": 287, "768": 50,
                             "1536": 1, "1537": 10, "1538": 1, "1539": 1000, "1540": 1, "1541": 10,
                             "1024": 1, "1025": 1},
                },
                "out": [25],
            },
            "242": {"profile": 41440, "device_type": 0x0061, "in": {}, "out": [33]},
        },
    }


def bulb_snapshot(ieee: str = BULB_IEEE, on: bool = True, level: int = 127, mireds: int = 300) -> dict[str, Any]:
    """Żarówka z regulacją bieli (ZLL Color Temperature Light)."""
    return {
        "ieee": ieee, "nwk": 0x2B3C, "manufacturer": "Synthetic", "model": "Bulb WS", "firmware": None,
        "quirk": None, "power_source": "Mains", "logical_type": "Router", "available": True,
        "initialized": True, "last_seen": 1_700_000_000.0, "lqi": 180, "rssi": -60,
        "endpoints": {
            "1": {
                "profile": 0xC05E, "device_type": 0x0220,
                "in": {
                    "3": {"0": 0},
                    "4": {},
                    "6": {"0": int(on)},
                    "8": {"0": level},
                    "768": {"7": mireds, "8": 2, "16394": 16, "16395": 250, "16396": 454},
                },
                "out": [],
            },
        },
    }


def dimmer_snapshot() -> dict[str, Any]:
    """Żarówka z samą jasnością (HA Dimmable Light)."""
    return {
        "ieee": "00:11:22:33:44:55:66:05", "nwk": 0x3C4D, "manufacturer": "Synthetic", "model": "Bulb W",
        "power_source": "Mains", "logical_type": "Router", "available": True, "initialized": True,
        "endpoints": {"11": {"profile": 260, "device_type": 0x0101, "in": {"6": {"0": 1}, "8": {"0": 254}}, "out": []}},
    }


def contact_snapshot(opened: bool = False, battery: int = 180) -> dict[str, Any]:
    """Czujnik otwarcia na baterii (IAS Zone, typ strefy Contact Switch)."""
    return {
        "ieee": CONTACT_IEEE, "nwk": 0x4D5E, "manufacturer": "Synthetic", "model": "Door Z", "power_source": "Battery",
        "logical_type": "EndDevice", "available": True, "initialized": True, "last_seen": 1_700_000_000.0,
        "endpoints": {
            "1": {
                "profile": 260, "device_type": 0x0402,
                "in": {"1": {"33": battery, "32": 30}, "1280": {"1": 0x0015, "2": int(opened)}},
                "out": [],
            },
        },
    }


def sleepy_motion_snapshot() -> dict[str, Any]:
    """Czujnik ruchu eWeLink MS01, który zasnął w trakcie rozpoznania: IAS Zone tylko z adresem centrali."""
    return {
        "ieee": MOTION_IEEE, "nwk": 0x5E6F, "manufacturer": "eWeLink", "model": "MS01", "power_source": "Battery",
        "logical_type": "EndDevice", "available": True, "initialized": True, "last_seen": 1_700_000_000.0,
        "endpoints": {
            "1": {
                "profile": 260, "device_type": 0x0402,
                "in": {"0": {"4": "eWeLink", "5": "MS01"}, "1": {}, "3": {}, "1280": {"16": COORDINATOR_IEEE}},
                "out": [3],
            },
        },
    }


# --- fałszywe obiekty biblioteki (tylko to, czego używa zigbee.py) ------------------------------------


class Status:
    def __init__(self, name: str) -> None:
        self.name = name


class Response:
    def __init__(self, status: str = "SUCCESS") -> None:
        self.status = Status(status)


class Record:
    """Rekord odpowiedzi Write Attributes (WriteAttributesStatusRecord w zigpy)."""

    def __init__(self, status: str, attrid: int | None = None) -> None:
        self.status = Status(status)
        self.attrid = attrid


class AttrDef:
    is_manufacturer_specific = False


class FakeCluster:
    def __init__(self, cluster_id: int, cache: dict[int, Any] | None = None, owner: "FakeDevice | None" = None) -> None:
        self.cluster_id = cluster_id
        self.cache = dict(cache or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: Exception | None = None
        self.status = "SUCCESS"
        self.owner = owner
        self.listeners: dict[str, list[Any]] = {}
        # Odczyt i zapis atrybutów (ustawienia urządzenia): wartości w samym urządzeniu (jeszcze nieodczytane),
        # atrybuty, których urządzenie nie ma, statusy odmowy zapisu i błąd odczytu (np. brak odpowiedzi).
        self.device: dict[int, Any] = {}
        self.unsupported: set[int] = set()
        self.write_status: dict[int, str] = {}
        self.read_fail: Exception | None = None
        self.reads: list[list[int]] = []

    @property
    def attributes(self) -> dict[int, AttrDef]:
        return {attr: AttrDef() for attr in self.cache}

    def get(self, attr: int, default: Any = None) -> Any:
        return self.cache.get(attr, default)

    def update_attribute(self, attr: int, value: Any) -> None:
        self.cache[attr] = value
        for callback in self.listeners.get("attribute_updated", []):
            callback(None)

    def on_event(self, name: str, callback: Any) -> Any:
        self.listeners.setdefault(name, []).append(callback)
        return lambda: self.listeners[name].remove(callback)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name in ("cluster_id", "cache", "calls", "fail", "status", "owner", "listeners"):
            raise AttributeError(name)

        async def command(**kwargs: Any) -> Response:
            self.calls.append((name, kwargs))
            if self.fail is not None:
                raise self.fail
            return Response(self.status)

        return command

    async def write_attributes(self, values: dict[int, Any]) -> list[Any]:
        self.calls.append(("write_attributes", values))
        if self.fail is not None:
            raise self.fail
        refused = [Record(self.write_status[a], a) for a in values if a in self.write_status]
        refused += [Record("UNSUPPORTED_ATTRIBUTE", a) for a in values if a in self.unsupported]
        if refused:
            return [refused]
        self.cache.update(values)
        self.device.update(values)
        return [[Record("SUCCESS")]]

    async def read_attributes(self, attributes: list[int], allow_cache: bool = False, **kwargs: Any) -> tuple[dict, dict]:
        """Jak zigpy: (odczytane, nieudane); odczytana wartość trafia do pamięci, nieobsługiwany atrybut z niej znika."""
        self.reads.append(list(attributes))
        if self.read_fail is not None:
            raise self.read_fail
        success, failure = {}, {}
        for attr in attributes:
            if attr in self.unsupported or (attr not in self.device and attr not in self.cache):
                failure[attr] = Status("UNSUPPORTED_ATTRIBUTE")
                self.cache.pop(attr, None)
            else:
                success[attr] = self.device.get(attr, self.cache.get(attr))
                self.cache[attr] = success[attr]
        return success, failure


class FakeEndpoint:
    def __init__(self, ep_id: int, data: dict[str, Any], owner: "FakeDevice") -> None:
        self.endpoint_id = ep_id
        self.profile_id = data.get("profile")
        self.device_type = data.get("device_type")
        self.in_clusters = {
            int(cid): FakeCluster(int(cid), {int(a): v for a, v in attrs.items()}, owner)
            for cid, attrs in (data.get("in") or {}).items()
        }
        self.out_clusters = {int(cid): None for cid in data.get("out") or []}
        self.groups: set[int] = set()
        self.group_fail = False

    async def add_to_group(self, group_id: int, name: str | None = None) -> None:
        if self.group_fail:
            raise TimeoutError("brak odpowiedzi")
        self.groups.add(group_id)
        app = self._app
        app.groups[group_id].members[(self._ieee, self.endpoint_id)] = self

    async def remove_from_group(self, group_id: int) -> None:
        self.groups.discard(group_id)
        app = self._app
        if group_id in app.groups:
            app.groups[group_id].members.pop((self._ieee, self.endpoint_id), None)


class FakeZigpyDevice:
    def __init__(self, snapshot: dict[str, Any], owner: "FakeDevice") -> None:
        self.endpoints = {int(k): FakeEndpoint(int(k), v, owner) for k, v in snapshot["endpoints"].items()}
        self.node_desc = type("NodeDesc", (), {"logical_type": Status(snapshot.get("logical_type") or "Router")})()


class FakeDevice:
    """Urządzenie zha: dostępność, opis i urządzenie zigpy z endpointami."""

    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.ieee = snapshot["ieee"]
        self.nwk = snapshot.get("nwk")
        self.manufacturer = snapshot.get("manufacturer")
        self.model = snapshot.get("model")
        self.firmware_version = snapshot.get("firmware")
        self.quirk_class = snapshot.get("quirk")
        self.is_mains_powered = snapshot.get("power_source") == "Mains"
        self.available = snapshot.get("available", True)
        self.status = Status("INITIALIZED" if snapshot.get("initialized", True) else "CREATED")
        self.last_seen = snapshot.get("last_seen")
        self.lqi = snapshot.get("lqi")
        self.rssi = snapshot.get("rssi")
        self.is_coordinator = False
        self.device = FakeZigpyDevice(snapshot, self)

    def on_event(self, name: str, callback: Any) -> Any:
        """Zdarzenia urządzenia zha (tu: `zha_event` z komendami pilota)."""
        listeners = self.__dict__.setdefault("_listeners", {})
        listeners.setdefault(name, []).append(callback)
        return lambda: listeners[name].remove(callback)

    def emit_zha_event(self, data: dict[str, Any]) -> None:
        """Jak `Device.emit_zha_event` w zha: obiekt zdarzenia z polem `data`."""
        event = type("ZHAEvent", (), {"event": "zha_event", "data": data})()
        for callback in list(self.__dict__.get("_listeners", {}).get("zha_event", [])):
            callback(event)

    def cluster(self, endpoint: int, cluster_id: int) -> FakeCluster:
        return self.device.endpoints[endpoint].in_clusters[cluster_id]

    def clusters(self) -> list[FakeCluster]:
        return [c for ep in self.device.endpoints.values() for c in ep.in_clusters.values()]

    def unplug(self, error: Exception | None = None) -> None:
        """Wyjęte z prądu: komendy, odczyty i zapisy kończą się błędem (domyślnie brak odpowiedzi)."""
        for cluster in self.clusters():
            cluster.fail = cluster.read_fail = error or TimeoutError()

    def plug_in(self) -> None:
        for cluster in self.clusters():
            cluster.fail = cluster.read_fail = None

    def get_diagnostics_json(self) -> dict[str, Any]:
        return {"ieee": self.ieee, "quirk_applied": False}


class FakeGroupCluster:
    def __init__(self, group: "FakeGroup", cluster_id: int) -> None:
        self.group, self.cluster_id = group, cluster_id

    def __getattr__(self, name: str) -> Any:
        async def command(**kwargs: Any) -> None:
            self.group.calls.append((self.cluster_id, name, kwargs))
        return command


class FakeGroup:
    def __init__(self, group_id: int, name: str) -> None:
        self.group_id, self.name = group_id, name
        self.members: dict[tuple[str, int], Any] = {}
        self.calls: list[tuple[int, str, dict[str, Any]]] = []

    @property
    def endpoint(self) -> dict[int, FakeGroupCluster]:
        return _GroupEndpoint(self)


class _GroupEndpoint:
    def __init__(self, group: FakeGroup) -> None:
        self.group = group

    def __getitem__(self, cluster_id: int) -> FakeGroupCluster:
        return FakeGroupCluster(self.group, cluster_id)


class FakeGroups(dict):
    def add_group(self, group_id: int, name: str | None = None) -> FakeGroup:
        group = FakeGroup(group_id, name or "")
        self[group_id] = group
        return group


class FakeTopology:
    def __init__(self) -> None:
        self.neighbors: dict[str, list[Any]] = {}
        self.routes: dict[str, list[Any]] = {}
        self.scans = 0

    async def scan(self) -> None:
        self.scans += 1


class FakeApp:
    def __init__(self, channel: int = 15) -> None:
        network = type("Net", (), {"channel": channel, "pan_id": 0x1A62, "extended_pan_id": "dd:dd:dd:dd:dd:dd:dd:dd"})()
        node = type("Node", (), {"ieee": COORDINATOR_IEEE})()
        self.state = type("State", (), {"network_info": network, "node_info": node})()
        self.groups = FakeGroups()
        self.permits: list[int] = []
        self.moved_to: list[int] = []
        self.topology = FakeTopology()
        self.scans = 0
        self.backups = self
        self.radio_listeners: list[Any] = []
        self.joins: list[tuple[Any, ...]] = []
        self.radio_alive = True  # pytanie samego radia (strażnik zigpy, skan energii) się udaje
        self.watchdog_feeds = 0

    async def _watchdog_feed(self) -> None:
        self.watchdog_feeds += 1
        if not self.radio_alive:
            raise RuntimeError("radio nie odpowiada")

    # Słuchacze zigpy (ListenableMixin) i dołączanie urządzeń - jak w ControllerApplication.
    def add_listener(self, listener: Any) -> int:
        self.radio_listeners.append(listener)
        return len(self.radio_listeners)

    def remove_listener(self, listener: Any) -> None:
        self.radio_listeners.remove(listener)

    def frame(self, ieee: str, profile: int = 260, cluster: int = 6) -> None:
        """Ramka od urządzenia: zigpy woła `handle_message` słuchaczy, zanim przekaże ją urządzeniu."""
        sender = type("Sender", (), {"ieee": ieee})()
        for listener in list(self.radio_listeners):
            listener.handle_message(sender, profile, cluster, 1, 1, b"")

    def handle_join(self, nwk: int, ieee: Any, parent_nwk: Any, *, handle_rejoin: bool = True) -> None:
        self.joins.append((nwk, str(ieee), handle_rejoin))

    async def permit(self, time_s: int = 60) -> None:
        self.permits.append(time_s)

    async def energy_scan(self, channels: Any, duration_exp: int, count: int) -> dict[int, int]:
        if not self.radio_alive:
            raise RuntimeError("radio nie odpowiada")
        return {c: (40 if c == 20 else 120) for c in range(11, 27)}

    async def move_network_to_channel(self, channel: int) -> None:
        self.moved_to.append(channel)
        self.state.network_info.channel = channel

    async def create_backup(self, load_devices: bool = True) -> Any:
        return type("Backup", (), {"as_open_coordinator_json": lambda _self: {"metadata": {"format": "zigpy/open-coordinator-backup"}}})()


class FakeGateway:
    """Brama zha: urządzenia, zdarzenia (on_all_events), usuwanie, zatrzymanie."""

    def __init__(self, snapshots: list[dict[str, Any]], channel: int = 15) -> None:
        self.application_controller = FakeApp(channel)
        self.devices = {}
        for snapshot in snapshots:
            self.add(snapshot)
        self.listeners: list[Any] = []
        self.removed: list[str] = []
        self.reinterviewed: list[str] = []
        self.stopped = False

    def add(self, snapshot: dict[str, Any]) -> FakeDevice:
        device = FakeDevice(snapshot)
        for endpoint in device.device.endpoints.values():
            endpoint._app = self.application_controller
            endpoint._ieee = device.ieee
        self.devices[device.ieee] = device
        return device

    def on_all_events(self, callback: Any) -> Any:
        self.listeners.append(callback)
        return lambda: self.listeners.remove(callback)

    def emit(self, event: Any) -> None:
        for callback in list(self.listeners):
            callback(event)

    async def async_remove_device(self, ieee: Any) -> None:
        self.removed.append(str(ieee))
        self.devices.pop(str(ieee), None)

    async def async_reinterview_device(self, ieee: Any) -> None:
        self.reinterviewed.append(str(ieee))

    async def shutdown(self) -> None:
        self.stopped = True


class Event:
    def __init__(self, event: str, **fields: Any) -> None:
        self.event = event
        for key, value in fields.items():
            setattr(self, key, value)


class Info:
    def __init__(self, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self, key, value)


def factory_for(gateway: FakeGateway, calls: list[Any] | None = None, fail: list[Exception] | None = None) -> Any:
    """Fabryka bramy dla ZigbeeService: zwraca atrapę (albo kolejne wyjątki z listy `fail`)."""

    async def create(settings: Any, data_dir: Any, channel: Any) -> FakeGateway:
        if calls is not None:
            calls.append(channel)
        if fail:
            raise fail.pop(0)
        await asyncio.sleep(0)
        return gateway

    return create

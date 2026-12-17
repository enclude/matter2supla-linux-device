# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ustawienia w samym urządzeniu (device_settings.py, core.py): po powrocie zasilania, jasność i barwa po
powrocie zasilania, jasność po włączeniu, czas włączania; zapis z potwierdzeniem odczytem, grupy, błędy.

Węzły Matter: prawdziwe zrzuty KAJPLATS E27 WS i GRILLPLATS (fixtures) albo węzły zbudowane ręcznie."""

import asyncio
import copy
import json
from pathlib import Path

import pytest

from m2s_bridge import core as core_module
from m2s_bridge import device_settings as ds
from m2s_bridge.config import parse_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.matter_client import MatterError
from m2s_bridge.manager import Manager, ManagerError

from conftest import make_node
from test_manager import FakeClient, FakeMqtt

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_node(name: str, node_id: int) -> dict:
    node = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["data"]["node"]
    return {"node_id": node_id, "available": True, "attributes": copy.deepcopy(node["attributes"])}


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload))


class Sender:
    """Kontroler Matter: zapis i odczyt atrybutów jak w matterjs-server (status w odpowiedzi na zapis)."""

    def __init__(self, nodes):
        self.nodes = {n["node_id"]: n for n in nodes}
        self.writes, self.reads, self.commands = [], [], []
        self.status = {}  # (węzeł, ścieżka) -> status zapisu
        self.stored = {}  # (węzeł, ścieżka) -> wartość, którą urządzenie naprawdę zapisze (np. zaokrąglona)
        self.slow_read = set()
        self.slow_write = set()
        self.read_error = {}

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None):
        self.commands.append((node_id, endpoint_id, cluster_id, command_name, payload))

    async def write_attribute(self, node_id, path, value):
        self.writes.append((node_id, path, value))
        if node_id in self.slow_write:
            await asyncio.sleep(1)
        status = self.status.get((node_id, path), 0)
        if status == 0:
            self.nodes[node_id]["device"] = {**self.nodes[node_id].get("device", {}), path: self.stored.get((node_id, path), value)}
        ep, cl, at = (int(p) for p in path.split("/"))
        return [{"Path": {"EndpointId": ep, "ClusterId": cl, "AttributeId": at}, "Status": status}]

    async def read_attribute(self, node_id, path):
        self.reads.append((node_id, path))
        if node_id in self.slow_read:
            await asyncio.sleep(1)
        if (node_id, path) in self.read_error:
            raise self.read_error[(node_id, path)]
        device = self.nodes[node_id].get("device", {})
        return device[path] if path in device else self.nodes[node_id]["attributes"].get(path)


def bulb_core(*nodes, devices=None):
    raw = {"devices": devices or [{"name": "lampa", "node_id": 3, "endpoint": 1, "type": "light_cct", "supla_channel": 0}]}
    return BridgeCore(parse_config(raw), Recorder())


# --- device_settings: przeliczenia ------------------------------------------------------------------


def test_support_from_attribute_list_or_presence():
    setting = ds.BY_KEY[ds.STARTUP_LEVEL]
    listed = {"1/8/65531": [0, 16384], "1/8/16384": None}
    assert ds.supported(setting, listed, 1)
    assert not ds.supported(setting, {"1/8/65531": [0, 17], "1/8/16384": None}, 1)  # lista ma pierwszeństwo
    assert ds.supported(setting, {"1/8/16384": None}, 1)  # Zigbee: bez listy, null = „poprzednia”
    assert not ds.supported(setting, {"1/8/0": 100}, 1)


@pytest.mark.parametrize(
    "key,raw,ui",
    [
        (ds.STARTUP_ONOFF, None, "previous"), (ds.STARTUP_ONOFF, 0, "off"), (ds.STARTUP_ONOFF, 2, "toggle"),
        (ds.STARTUP_LEVEL, None, "previous"), (ds.STARTUP_LEVEL, 0, "minimum"), (ds.STARTUP_LEVEL, 254, 100),
        (ds.STARTUP_LEVEL, 255, "previous"), (ds.ON_LEVEL, None, "previous"), (ds.ON_LEVEL, 127, 50),
        (ds.STARTUP_TEMPERATURE, None, "previous"), (ds.STARTUP_TEMPERATURE, 0xFFFF, "previous"),
        (ds.STARTUP_TEMPERATURE, 250, 100), (ds.STARTUP_TEMPERATURE, 454, 0),
        (ds.ONOFF_TRANSITION, 0, 0.0), (ds.ONOFF_TRANSITION, 15, 1.5),
    ],
)
def test_ui_values(key, raw, ui):
    attributes = {"1/768/16395": 250, "1/768/16396": 454}
    assert ds.ui_value(ds.BY_KEY[key], raw, attributes, 1) == ui


@pytest.mark.parametrize(
    "key,ui,raw",
    [
        (ds.STARTUP_ONOFF, "previous", None), (ds.STARTUP_ONOFF, "toggle", 2), (ds.STARTUP_LEVEL, "minimum", 0),
        (ds.STARTUP_LEVEL, "previous", None), (ds.STARTUP_LEVEL, 100, 254), (ds.ON_LEVEL, 50, 127),
        (ds.STARTUP_TEMPERATURE, 0, 454), (ds.STARTUP_TEMPERATURE, 100, 250), (ds.STARTUP_TEMPERATURE, "previous", None),
        (ds.ONOFF_TRANSITION, 1.5, 15), (ds.ONOFF_TRANSITION, 0, 0),
    ],
)
def test_device_values(key, ui, raw):
    attributes = {"1/768/16395": 250, "1/768/16396": 454}
    assert ds.device_value(ds.BY_KEY[key], ui, attributes, 1) == raw


@pytest.mark.parametrize(
    "key,ui",
    [(ds.STARTUP_ONOFF, "bzdura"), (ds.STARTUP_LEVEL, 0), (ds.STARTUP_LEVEL, 101), (ds.ON_LEVEL, "minimum"),
     (ds.STARTUP_TEMPERATURE, -1), (ds.ONOFF_TRANSITION, "previous"), (ds.ONOFF_TRANSITION, 61), (ds.STARTUP_LEVEL, True)],
)
def test_invalid_values(key, ui):
    with pytest.raises(ValueError):
        ds.device_value(ds.BY_KEY[key], ui, {}, 1)


def test_settings_per_channel_kind():
    assert [s.key for s in ds.for_kind("onoff")] == [ds.STARTUP_ONOFF]
    assert ds.STARTUP_TEMPERATURE not in [s.key for s in ds.for_kind("light_dimmer")]
    assert len(ds.for_kind("light_group")) == 5
    assert ds.for_kind("cover") == [] and ds.for_kind("meter") == [] and ds.for_kind("virtual_cct") == []


# --- core: odczyt z prawdziwych zrzutów ---------------------------------------------------------------


async def test_kajplats_settings_from_real_dump():
    node = fixture_node("ikea-kajplats-e27-ws.json", 3)
    core = bulb_core()
    await core.matter_connected(Sender([node]), [node])
    settings = core.settings_of(core.devices[0])
    assert settings[ds.STARTUP_ONOFF]["value"] == "on"
    assert settings[ds.STARTUP_LEVEL]["value"] == "previous"
    assert settings[ds.ON_LEVEL]["value"] == "previous"
    assert settings[ds.ONOFF_TRANSITION]["value"] == 0.0
    temperature = settings[ds.STARTUP_TEMPERATURE]
    assert temperature["value"] == "previous" and temperature["kelvin"] is None
    assert temperature["range_kelvin"][0] < temperature["range_kelvin"][1]
    assert core.startup_of(core.devices[0]) == "on"


async def test_grillplats_has_only_power_on_behaviour():
    node = fixture_node("ikea-grillplats-plug.json", 2)
    core = bulb_core(devices=[{"name": "gniazdko", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0}])
    await core.matter_connected(Sender([node]), [node])
    assert core.settings_of(core.devices[0]) == {ds.STARTUP_ONOFF: {"value": "previous"}}


async def test_attribute_list_hides_attribute_present_in_dump():
    node = fixture_node("ikea-kajplats-e27-ws.json", 3)
    node["attributes"]["1/8/65531"] = [0, 15, 16, 17]  # bez StartUpCurrentLevel
    core = bulb_core()
    await core.matter_connected(Sender([node]), [node])
    assert ds.STARTUP_LEVEL not in core.settings_of(core.devices[0])


# --- core: zapis z potwierdzeniem -----------------------------------------------------------------------


async def connected_bulb():
    node = fixture_node("ikea-kajplats-e27-ws.json", 3)
    sender = Sender([node])
    core = bulb_core()
    await core.matter_connected(sender, [node])
    return core, sender, core.devices[0]


async def test_write_confirmed_by_read_back():
    core, sender, dev = await connected_bulb()
    [result] = await core.apply_setting(dev, ds.STARTUP_LEVEL, 40)
    assert sender.writes == [(3, "1/8/16384", 102)] and sender.reads == [(3, "1/8/16384")]
    assert result["status"] == "ok" and result["value"] == 40 and "potwierdzone" in result["message"]
    assert core.settings_of(dev)[ds.STARTUP_LEVEL]["value"] == 40
    [result] = await core.apply_setting(dev, ds.STARTUP_LEVEL, "previous")
    assert sender.writes[-1] == (3, "1/8/16384", None) and result["value"] == "previous"


async def test_startup_toggle_and_color_temperature():
    core, sender, dev = await connected_bulb()
    assert await core.set_startup(dev, "toggle")
    assert sender.writes[-1] == (3, "1/6/16387", 2) and core.startup_of(dev) == "toggle"
    [result] = await core.apply_setting(dev, ds.STARTUP_TEMPERATURE, 100)
    low = core._attributes(dev)["1/768/16395"]
    assert sender.writes[-1] == (3, "1/768/16400", low) and result["status"] == "ok"
    assert core.settings_of(dev)[ds.STARTUP_TEMPERATURE]["kelvin"] == round(1_000_000 / low)


async def test_device_refuses_write():
    core, sender, dev = await connected_bulb()
    sender.status[(3, "1/8/16")] = 0x87
    [result] = await core.apply_setting(dev, ds.ONOFF_TRANSITION, 2.5)
    assert result["status"] == "failed" and "CONSTRAINT_ERROR" in result["message"]
    assert sender.reads == []  # bez odczytu, wartość w łączniku bez zmian
    assert core.settings_of(dev)[ds.ONOFF_TRANSITION]["value"] == 0.0


async def test_read_back_shows_different_value():
    core, sender, dev = await connected_bulb()
    sender.stored[(3, "1/8/17")] = 100
    [result] = await core.apply_setting(dev, ds.ON_LEVEL, 80)
    assert result["status"] == "failed" and "inną wartość" in result["message"] and result["value"] == 39
    assert core.settings_of(dev)[ds.ON_LEVEL]["value"] == 39  # panel pokazuje to, co zgłasza urządzenie


async def test_timeouts_do_not_hang(monkeypatch):
    monkeypatch.setattr(core_module, "SETTING_TIMEOUT_SEC", 0.05)
    core, sender, dev = await connected_bulb()
    sender.slow_read.add(3)
    [result] = await core.apply_setting(dev, ds.STARTUP_ONOFF, "off")
    assert result["status"] == "ok" and "nie przyszedł na czas" in result["message"]
    sender.slow_write.add(3)
    [result] = await core.apply_setting(dev, ds.STARTUP_ONOFF, "on")
    assert result["status"] == "failed" and "brak odpowiedzi" in result["message"]


async def test_controller_error_and_unavailable_device():
    core, sender, dev = await connected_bulb()
    sender.read_error[(3, "1/6/16387")] = MatterError(5, "Node not reachable")
    [result] = await core.apply_setting(dev, ds.STARTUP_ONOFF, "off")
    assert result["status"] == "ok" and "odczyt potwierdzający nie powiódł się" in result["message"]
    await core.handle_event("node_updated", {**sender.nodes[3], "available": False})
    [result] = await core.apply_setting(dev, ds.STARTUP_ONOFF, "on")
    assert result == {"target": "lampa", "status": "failed", "message": "urządzenie niedostępne", "value": None}
    assert core.settings_of(dev) == {}


async def test_setting_outside_channel_kind_is_rejected():
    node = fixture_node("ikea-grillplats-plug.json", 2)
    core = bulb_core(devices=[{"name": "gniazdko", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0}])
    await core.matter_connected(Sender([node]), [node])
    with pytest.raises(ValueError):
        await core.apply_setting(core.devices[0], ds.STARTUP_LEVEL, 50)
    with pytest.raises(ValueError):
        await core.apply_setting(core.devices[0], ds.STARTUP_ONOFF, "sometimes")


# --- grupy ---------------------------------------------------------------------------------------------


async def group_core():
    lamp_a = fixture_node("ikea-kajplats-e27-ws.json", 8)
    lamp_b = fixture_node("ikea-kajplats-gu10-ws.json", 9)
    lamp_c = fixture_node("ikea-kajplats-e27-ws.json", 10)
    lamp_c["attributes"]["1/8/65531"] = [0, 15, 16, 17]  # bez StartUpCurrentLevel
    sender = Sender([lamp_a, lamp_b, lamp_c])
    core = bulb_core(devices=[{
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"node_id": 8, "endpoint": 1}, {"node_id": 9, "endpoint": 1}, {"node_id": 10, "endpoint": 1}],
    }])
    await core.matter_connected(sender, [lamp_a, lamp_b, lamp_c])
    return core, sender, core.devices[0]


async def test_group_fan_out_with_per_member_result():
    core, sender, group = await group_core()
    assert core.settings_of(group)[ds.STARTUP_LEVEL]["count"] == 2
    sender.status[(9, "1/8/16384")] = 0x88
    results = await core.apply_setting(group, ds.STARTUP_LEVEL, "minimum")
    by_node = {r["target"].split(":")[1].split("/")[0]: r for r in results}
    assert by_node["8"]["status"] == "ok" and by_node["9"]["status"] == "failed"
    assert "UNSUPPORTED_WRITE" in by_node["9"]["message"] and by_node["10"]["status"] == "skipped"
    assert {w[0] for w in sender.writes} == {8, 9}
    assert core.settings_of(group)[ds.STARTUP_LEVEL]["value"] == "mixed"


async def test_group_common_value():
    core, sender, group = await group_core()
    await core.apply_setting(group, ds.STARTUP_ONOFF, "off")
    assert core.settings_of(group)[ds.STARTUP_ONOFF] == {"value": "off", "count": 3}
    assert core.startup_of(group) == "off"


async def test_read_settings_matter_reads_only_supported():
    core, sender, dev = await connected_bulb()
    sender.nodes[3]["device"] = {"1/8/16384": 77}  # zmienione poza łącznikiem
    [result] = await core.read_settings(dev)
    assert result["status"] == "ok" and "30%" in result["message"]
    assert len(sender.reads) == 5
    assert core.settings_of(dev)[ds.STARTUP_LEVEL]["value"] == 30


# --- manager i panel ----------------------------------------------------------------------------------


class SettingsClient(FakeClient, Sender):
    def __init__(self, nodes):
        FakeClient.__init__(self)
        Sender.__init__(self, nodes)


async def settings_manager(tmp_path):
    lamp_a, lamp_b = fixture_node("ikea-kajplats-e27-ws.json", 8), fixture_node("ikea-kajplats-gu10-ws.json", 9)
    manager = Manager(parse_config({"auto_add": False}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    client = SettingsClient([lamp_a, lamp_b])
    manager.matter_client = client
    await manager.core.matter_connected(client, [lamp_a, lamp_b])
    group = await manager.create_group("Salon", [(8, 1), (9, 1)])
    return manager, client, group


async def test_manager_group_messages(tmp_path):
    manager, client, group = await settings_manager(tmp_path)
    result = await manager.apply_setting(group.name, ds.STARTUP_ONOFF, "previous")
    assert result["ok"] and "2 z 2" in result["message"]
    client.status[(9, "1/6/16387")] = 0x87
    result = await manager.apply_setting(group.name, ds.STARTUP_ONOFF, "on")
    assert not result["ok"] and "1 z 2" in result["message"] and "CONSTRAINT_ERROR" in result["message"]
    client.status[(8, "1/6/16387")] = 0x87
    with pytest.raises(ManagerError, match="w żadnym świetle"):
        await manager.apply_setting(group.name, ds.STARTUP_ONOFF, "off")
    with pytest.raises(ManagerError, match="jasność"):
        await manager.apply_setting(group.name, ds.STARTUP_LEVEL, 500)
    view = manager.snapshot()["devices"][0]
    assert view["settings"][ds.STARTUP_ONOFF]["count"] == 2 and view["transition"] == 0.3


async def test_manager_transition_saved_and_used(tmp_path):
    manager, client, group = await settings_manager(tmp_path)
    await manager.set_transition(group.name, 1.5)
    assert manager.config.devices[0].transition == 15
    assert "transition: 15" in (tmp_path / "devices.yaml").read_text(encoding="utf-8")
    await manager.set_light(group.name, 60, None)
    sent = [args for name, args in client.calls if name == "device_command" and args[3] == "MoveToLevelWithOnOff"]
    assert len(sent) == 2 and {args[4]["transitionTime"] for args in sent} == {15}
    await manager.set_transition(group.name, None)
    assert manager.config.devices[0].transition is None
    with pytest.raises(ManagerError):
        await manager.set_transition(group.name, 61)
    lamp = manager.snapshot()["devices"][0]["members"][0]["device"]
    assert "transition" not in lamp  # światło bez własnego kanału: czas przejścia grupy

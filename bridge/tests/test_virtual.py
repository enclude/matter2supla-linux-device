# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Kanały wirtualne: stan w łączniku, trwałość, kanał wolny po usunięciu i jego ponowne użycie."""

import json

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import virtual
from m2s_bridge.config import ConfigError, Device, load_config, parse_config, save_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.supla_config import (
    LOCK_FILE_NAME,
    build_supla_config,
    check_lock,
    lock_entries,
)
from m2s_bridge.topics import set_topic, state_topic
from m2s_bridge.web import create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt

ALL_KINDS = [
    {"name": "wirtualny_1", "caption": "Tryb nocny", "type": "virtual_switch", "supla_channel": 0},
    {"name": "wirtualny_2", "type": "virtual_dimmer", "supla_channel": 1},
    {"name": "wirtualny_3", "type": "virtual_cct", "supla_channel": 2},
    {"name": "wirtualny_4", "type": "virtual_rgb", "supla_channel": 3},
]


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload, retain))

    def last(self, topic):
        return [p for t, p, _ in self.published if t == topic][-1]


def make_core(store=None, devices=ALL_KINDS):
    recorder = Recorder()
    core = BridgeCore(parse_config({"devices": devices}), recorder, store)
    return core, recorder


def dev(core, name):
    return next(d for d in core.devices if d.name == name)


# --- konfiguracja -----------------------------------------------------------------


def test_virtual_kinds_round_trip(tmp_path):
    raw = {"devices": ALL_KINDS + [{"name": "wirtualny_5", "type": "virtual_switch", "supla_channel": 4, "detached": True}]}
    config = parse_config(raw)
    assert [d.type for d in config.devices] == [*virtual.VIRTUAL_TYPES, "virtual_switch"]
    assert all(d.node_id == 0 and d.endpoint == 0 and not d.has_node for d in config.devices)
    assert config.devices[4].detached and not config.devices[0].detached
    path = tmp_path / "devices.yaml"
    save_config(config, path)
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))["devices"]
    assert saved[0] == {"name": "wirtualny_1", "caption": "Tryb nocny", "type": "virtual_switch", "supla_channel": 0}
    assert saved[4] == {"name": "wirtualny_5", "type": "virtual_switch", "supla_channel": 4, "detached": True}
    assert load_config(path) == config


@pytest.mark.parametrize(
    "item, message",
    [
        ({"name": "v", "type": "virtual_switch", "supla_channel": 0, "node_id": 1}, "nie ma węzła"),
        ({"name": "v", "type": "virtual_cct", "supla_channel": 0, "endpoint": 1}, "nie ma węzła"),
        ({"name": "v", "type": "virtual_switch"}, "brak pól: supla_channel"),
        ({"name": "v", "type": "virtual_switch", "supla_channel": 0, "detached": "tak"}, "true/false"),
        ({"name": "v", "type": "virtual_rgb", "supla_channel": 0, "members": [{"node_id": 1, "endpoint": 1}]}, "members"),
        ({"name": "v", "type": "virtual_dimmer", "supla_channel": 0, "measurements": ["battery"]}, "measurements"),
        ({"name": "g", "type": "light_group", "supla_channel": 0, "detached": True}, "grupy nie odłącza"),
        ({"name": "p", "type": "onoff", "supla_channel": 0, "node_id": 1, "endpoint": 1, "detached": True}, "bez źródła"),
    ],
)
def test_virtual_and_detached_validation(item, message):
    with pytest.raises(ConfigError, match=message):
        parse_config({"devices": [item]})


def test_virtual_limit_counts_only_active_channels():
    active = [{"name": f"v{i}", "type": "virtual_switch", "supla_channel": i} for i in range(virtual.MAX_VIRTUAL)]
    free = [{"name": "wolny", "type": "virtual_switch", "supla_channel": 16, "detached": True}]
    assert len(parse_config({"devices": active + free}).devices) == 17
    extra = [{"name": "nadmiar", "type": "virtual_cct", "supla_channel": 16}]
    with pytest.raises(ConfigError, match="najwyżej 16"):
        parse_config({"devices": active + extra})


def test_detached_marker_is_generic_for_real_devices(tmp_path):
    """Ten sam znacznik opisze kanał odłączonego urządzenia (pkt 1.4): bez węzła, ten sam typ kanału."""
    config = parse_config(
        {
            "devices": [
                {"name": "plug", "type": "onoff", "supla_channel": 0, "detached": True, "caption": "Stare gniazdko"},
                {"name": "plug_meter", "type": "meter", "supla_channel": 1, "detached": True, "measurements": ["power"]},
                {"name": "roleta", "type": "cover_relays", "supla_channel": 2, "detached": True},
                {"name": "nowe", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 3},
            ]
        }
    )
    plug, meter_dev, cover_dev, new = config.devices
    assert plug.detached and plug.node_id == 0 and not plug.has_node and new.has_node
    assert cover_dev.endpoint_down is None
    assert state_topic("m2s", plug) == "m2s/detached/plug/state"
    save_config(config, tmp_path / "d.yaml")
    assert load_config(tmp_path / "d.yaml") == config
    document = build_supla_config(config, "svr.example.org", "a@example.org")
    assert [c["type"] for c in document["channels"]] == ["CustomRelay", "MatterMeter", "MatterRelayCover", "CustomRelay"]


def test_topics():
    core, _ = make_core()
    assert state_topic("m2s", dev(core, "wirtualny_1")) == "m2s/virtual/wirtualny_1/state"
    assert set_topic("m2s", dev(core, "wirtualny_4")) == "m2s/virtual/wirtualny_4/set"
    assert set(core.set_topics) == {f"m2s/virtual/wirtualny_{i}/set" for i in range(1, 5)}


# --- konfiguracja supla-device ---------------------------------------------------------


def test_supla_channels_match_esp_kinds():
    config = parse_config({"devices": ALL_KINDS, "state_expiration_sec": 120})
    document = build_supla_config(config, "svr.example.org", "a@example.org")
    channels = document["channels"]
    assert [c["type"] for c in channels] == ["CustomRelay", "MatterDimmer", "MatterLight", "MatterRgbLight"]
    switch = channels[0]
    assert switch["source"] == {"type": "MQTT", "state_topic": "m2s/virtual/wirtualny_1/state", "expiration_time_sec": 120}
    assert switch["output"]["control_topic"] == "m2s/virtual/wirtualny_1/set"
    assert switch["offline_on_invalid_state"] is True and switch["initial_caption"] == "Tryb nocny"
    assert channels[1]["state_topic"] == "m2s/virtual/wirtualny_2/state"
    assert channels[1]["set_topic"] == "m2s/virtual/wirtualny_2/set"
    assert channels[1]["expiration_time_sec"] == 120
    assert document["supla"]["proto"] == 28
    assert lock_entries(config) == {
        "0": {"type": "CustomRelay", "name": "wirtualny_1"},
        "1": {"type": "MatterDimmer", "name": "wirtualny_2"},
        "2": {"type": "MatterLight", "name": "wirtualny_3"},
        "3": {"type": "MatterRgbLight", "name": "wirtualny_4"},
    }


def test_freed_slot_keeps_lock_and_kind_change_is_refused():
    config = parse_config({"devices": ALL_KINDS})
    locked = lock_entries(config)
    freed = parse_config({"devices": [dict(ALL_KINDS[0], detached=True), *ALL_KINDS[1:]]})
    check_lock(freed, locked)  # wolny kanał to ten sam kanał SUPLA
    swapped = parse_config({"devices": [dict(ALL_KINDS[1], supla_channel=0), dict(ALL_KINDS[0], supla_channel=1), *ALL_KINDS[2:]]})
    with pytest.raises(ValueError, match="zmienił typ"):
        check_lock(swapped, locked)


# --- rdzeń: stan, polecenia, trwałość -----------------------------------------------------


async def test_online_without_matter_controller():
    core, recorder = make_core()
    await core.publish_all()  # kontroler Matter nie jest połączony
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": 0}'
    assert recorder.last("m2s/virtual/wirtualny_2/state") == "0 100"
    assert recorder.last("m2s/virtual/wirtualny_3/state") == "0 100 50"
    assert recorder.last("m2s/virtual/wirtualny_4/state") == "0 1 100 50 255 255 255"
    assert all(retain for _, _, retain in recorder.published)
    await core.matter_connected(FakeClient(), [make_node()])
    await core.matter_disconnected()
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": 0}'


async def test_switch_commands_from_supla_are_echoed():
    core, recorder = make_core()
    topic = "m2s/virtual/wirtualny_1"
    await core.handle_mqtt(f"{topic}/set", b"ON")
    assert recorder.last(f"{topic}/state") == '{"state": 1}'
    await core.handle_mqtt(f"{topic}/set", b"TOGGLE")
    assert recorder.last(f"{topic}/state") == '{"state": 0}'
    count = len(recorder.published)
    await core.handle_mqtt(f"{topic}/set", b"OFF")  # bez zmiany - i tak potwierdzamy stan
    assert len(recorder.published) == count + 1 and recorder.last(f"{topic}/state") == '{"state": 0}'
    await core.handle_mqtt(f"{topic}/set", b"ON", retain=True)  # polecenie sprzed restartu
    assert recorder.last(f"{topic}/state") == '{"state": 0}'
    await core.handle_mqtt(f"{topic}/set", b"bzdura")
    assert recorder.last(f"{topic}/state") == '{"state": 0}'


async def test_light_commands_in_supla_formats():
    core, recorder = make_core()
    dimmer, cct, rgb = "m2s/virtual/wirtualny_2", "m2s/virtual/wirtualny_3", "m2s/virtual/wirtualny_4"
    await core.handle_mqtt(f"{dimmer}/set", "40")
    assert recorder.last(f"{dimmer}/state") == "1 40"
    await core.handle_mqtt(f"{dimmer}/set", "0")
    assert recorder.last(f"{dimmer}/state") == "0 40"  # zgaszony pamięta jasność
    await core.send_command(dev(core, "wirtualny_2"), "On")
    assert recorder.last(f"{dimmer}/state") == "1 40"

    await core.handle_mqtt(f"{cct}/set", "30 80")
    assert recorder.last(f"{cct}/state") == "1 30 80"
    await core.handle_mqtt(f"{cct}/set", "55 -1")
    assert recorder.last(f"{cct}/state") == "1 55 80"
    await core.handle_mqtt(f"{cct}/set", "0 80")
    assert recorder.last(f"{cct}/state") == "0 55 80"

    await core.handle_mqtt(f"{rgb}/set", "2 50 10 255 0 0")
    assert recorder.last(f"{rgb}/state") == "1 2 50 50 255 0 0"
    await core.handle_mqtt(f"{rgb}/set", "1 70 20 255 0 0")
    assert recorder.last(f"{rgb}/state") == "1 1 70 20 255 0 0"
    await core.handle_mqtt(f"{rgb}/set", "0 0 0 0 0 0")
    assert recorder.last(f"{rgb}/state") == "0 1 70 20 255 0 0"
    await core.handle_mqtt(f"{rgb}/set", "2 50 10 255 0", retain=False)  # za mało pól
    assert recorder.last(f"{rgb}/state") == "0 1 70 20 255 0 0"


async def test_panel_style_light_calls():
    core, recorder = make_core()
    rgb = dev(core, "wirtualny_4")
    assert await core.set_light_rgb(rgb, None, None, (0, 0, 255))  # zgaszona: kolor zapamiętany, nadal zgaszona
    assert recorder.last("m2s/virtual/wirtualny_4/state") == "0 2 100 50 0 0 255"
    assert await core.set_light_rgb(rgb, 30, None, None)
    assert core.light_state(rgb) == {"state": 1, "brightness": 30, "temperature": 50, "mode": 2, "rgb": (0, 0, 255)}
    cct = dev(core, "wirtualny_3")
    assert await core.set_light(cct, None, 10)
    assert core.light_state(cct)["temperature"] == 10 and core.light_state(cct)["state"] == 0
    assert core.light_state(dev(core, "wirtualny_2"))["temperature"] is None
    assert core.accepts_commands(cct) and not core.can_identify(cct) and core.startup_of(cct) is None


async def test_state_survives_restart(tmp_path):
    path = tmp_path / virtual.STATE_FILE_NAME
    core, _ = make_core(virtual.VirtualStore(path))
    await core.handle_mqtt("m2s/virtual/wirtualny_1/set", "ON")
    await core.handle_mqtt("m2s/virtual/wirtualny_4/set", "2 42 0 10 20 30")
    saved = json.loads(path.read_text(encoding="utf-8"))["channels"]
    assert saved["wirtualny_1"] == {"on": True}
    assert saved["wirtualny_4"] == {"on": True, "brightness": 42, "temperature": 50, "mode": "color", "rgb": [10, 20, 30]}
    assert not (tmp_path / (virtual.STATE_FILE_NAME + ".tmp")).exists()

    restarted, recorder = make_core(virtual.VirtualStore(path))  # nowy proces łącznika
    await restarted.publish_all()
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": 1}'
    assert recorder.last("m2s/virtual/wirtualny_4/state") == "1 2 42 50 10 20 30"


def test_broken_state_file_starts_with_defaults(tmp_path):
    path = tmp_path / virtual.STATE_FILE_NAME
    path.write_text("{to nie jest json", encoding="utf-8")
    store = virtual.VirtualStore(path)
    assert store.error and store.get("wirtualny_1") == virtual.VirtualState()
    path.write_text(json.dumps({"channels": {"x": {"on": True, "brightness": 900, "rgb": [1, "2", 3], "mode": "?"}}}), encoding="utf-8")
    assert virtual.VirtualStore(path).get("x") == virtual.VirtualState(on=True, brightness=100)


def test_unwritable_state_file_keeps_state_in_memory(tmp_path):
    blocker = tmp_path / "plik"
    blocker.write_text("", encoding="utf-8")
    store = virtual.VirtualStore(blocker / virtual.STATE_FILE_NAME)  # katalog jest plikiem
    store.set("v", virtual.VIRTUAL_SWITCH, virtual.VirtualState(on=True))
    assert store.get("v").on and "nie można zapisać" in store.error


async def test_detached_slot_is_offline_and_refuses_commands():
    devices = [dict(ALL_KINDS[0], detached=True), dict(ALL_KINDS[2], detached=True)]
    core, recorder = make_core(devices=devices)
    await core.publish_all()
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": -1}'
    assert recorder.last("m2s/virtual/wirtualny_3/state") == "-1 0 0"
    count = len(recorder.published)
    await core.handle_mqtt("m2s/virtual/wirtualny_1/set", "ON")
    assert not await core.set_virtual(dev(core, "wirtualny_3"), brightness=50)
    assert len(recorder.published) == count


async def test_shutdown_publishes_virtual_channels_offline():
    core, recorder = make_core()
    await core.handle_mqtt("m2s/virtual/wirtualny_1/set", "ON")
    await core.publish_offline()
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": -1}'
    assert recorder.last("m2s/virtual/wirtualny_4/state") == "-1 1 0 0 255 255 255"
    await core.publish_all()  # po ponownym połączeniu z brokerem stan wraca
    assert recorder.last("m2s/virtual/wirtualny_1/state") == '{"state": 1}'


# --- menedżer: tworzenie, usuwanie, ponowne użycie kanału ----------------------------------


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml"


async def make_manager(paths, devices=()):
    manager = Manager(parse_config({"devices": list(devices)}), paths[0], paths[1], "svr.example.org", "user@example.org")
    manager.mqtt = FakeMqtt()
    return manager


def supla_channels(paths):
    return yaml.safe_load(paths[1].read_text(encoding="utf-8"))["channels"]


async def test_create_appends_channel_without_matter(paths):
    plug = {"name": "gniazdko", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0}
    manager = await make_manager(paths, [plug])
    dev, reused = await manager.create_virtual("virtual_switch", "  Tryb wakacyjny ")
    assert not reused and dev.name == "wirtualny_1" and dev.supla_channel == 1 and dev.caption == "Tryb wakacyjny"
    dimmer, _ = await manager.create_virtual("virtual_dimmer")
    assert dimmer.caption == "Ściemniacz wirtualny 1" and dimmer.supla_channel == 2
    assert [c["type"] for c in supla_channels(paths)] == ["CustomRelay", "CustomRelay", "MatterDimmer"]
    lock = json.loads((paths[1].parent / LOCK_FILE_NAME).read_text(encoding="utf-8"))["channels"]
    assert lock["1"] == {"type": "CustomRelay", "name": "wirtualny_1"}
    assert "m2s/virtual/wirtualny_1/set" in manager.mqtt.subscribed
    assert ("m2s/virtual/wirtualny_1/state", '{"state": 0}') in manager.mqtt.published
    assert load_config(paths[0]).devices[1] == dev
    assert manager.core.matter is None  # wszystko bez kontrolera Matter


async def test_remove_frees_slot_and_same_kind_reuses_it(paths):
    manager = await make_manager(paths)
    first, _ = await manager.create_virtual("virtual_cct", "Lampa")
    other, _ = await manager.create_virtual("virtual_switch", "Przełącznik")
    await manager.core.handle_mqtt("m2s/virtual/wirtualny_1/set", "35 90")
    supla_before = paths[1].read_text(encoding="utf-8")

    freed = await manager.remove_virtual("wirtualny_1")
    assert freed.detached and freed.supla_channel == first.supla_channel and freed.caption is None
    assert [m for t, m in manager.mqtt.published if t == "m2s/virtual/wirtualny_1/state"][-2:] == ["1 35 90", "-1 0 0"]
    assert paths[1].read_text(encoding="utf-8") == supla_before  # supla-device bez restartu
    assert load_config(paths[0]).devices[0].detached
    assert manager.virtual_count() == 1
    with pytest.raises(ManagerError, match="już usunięty"):
        await manager.remove_virtual("wirtualny_1")
    with pytest.raises(ManagerError, match="wolny kanał"):
        await manager.set_caption("wirtualny_1", "x")
    with pytest.raises(ManagerError, match="wolny kanał"):
        await manager.device_command("wirtualny_1", "on")

    switch, reused = await manager.create_virtual("virtual_switch")  # inny rodzaj: nowy kanał na końcu
    assert not reused and switch.supla_channel == 2
    again, reused = await manager.create_virtual("virtual_cct", "Nowa lampa")
    assert reused and again.name == "wirtualny_1" and again.supla_channel == first.supla_channel
    assert manager.core.light_state(again) == {"state": 0, "brightness": 100, "temperature": 50}  # stan początkowy
    assert [m for t, m in manager.mqtt.published if t == "m2s/virtual/wirtualny_1/state"][-1] == "0 100 50"
    assert [c["type"] for c in supla_channels(paths)] == ["MatterLight", "CustomRelay", "CustomRelay"]
    assert other.supla_channel == 1


async def test_reuse_takes_lowest_free_slot(paths):
    devices = [
        {"name": "wirtualny_1", "type": "virtual_switch", "supla_channel": 0},
        {"name": "wirtualny_2", "type": "virtual_switch", "supla_channel": 1, "detached": True},
        {"name": "wirtualny_3", "type": "virtual_switch", "supla_channel": 2, "detached": True},
    ]
    manager = await make_manager(paths, devices)
    dev, reused = await manager.create_virtual("virtual_switch")
    assert reused and dev.supla_channel == 1 and dev.caption == "Przełącznik wirtualny 2"


async def test_limit_and_bad_kind(paths):
    devices = [{"name": f"v{i}", "type": "virtual_switch", "supla_channel": i} for i in range(virtual.MAX_VIRTUAL)]
    manager = await make_manager(paths, devices)
    with pytest.raises(ManagerError, match="limit 16"):
        await manager.create_virtual("virtual_rgb")
    await manager.remove_virtual("v3")
    dev, reused = await manager.create_virtual("virtual_switch")
    assert reused and dev.supla_channel == 3
    with pytest.raises(ManagerError, match="nieznany rodzaj"):
        await manager.create_virtual("onoff")
    with pytest.raises(ManagerError, match="nie ma urządzenia"):
        await manager.remove_virtual("brak")
    plug = {"name": "gniazdko", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0}
    other = await make_manager(paths, [plug])
    with pytest.raises(ManagerError, match="to nie jest kanał wirtualny"):
        await other.remove_virtual("gniazdko")


async def test_rename_controls_and_restart(paths):
    manager = await make_manager(paths)
    await manager.create_virtual("virtual_dimmer", "Nastrój")
    await manager.create_virtual("virtual_rgb", "Pasek")
    await manager.set_caption("wirtualny_1", "Nastrój wieczorny")
    assert manager.config.devices[0].caption == "Nastrój wieczorny"
    await manager.set_light("wirtualny_1", 25, None)
    await manager.device_command("wirtualny_2", "on")
    await manager.set_light("wirtualny_2", None, None, "#00ff00")
    with pytest.raises(ManagerError, match="nie ma regulacji bieli"):
        await manager.set_light("wirtualny_1", None, 40)
    with pytest.raises(ManagerError, match="koloru"):
        await manager.set_light("wirtualny_1", None, None, "#ffffff")
    view = {d["name"]: d for d in manager.snapshot()["devices"]}
    assert view["wirtualny_1"]["virtual"] and view["wirtualny_1"]["state"] == "on" and view["wirtualny_1"]["brightness"] == 25
    assert view["wirtualny_2"]["mode"] == "color" and view["wirtualny_2"]["color"] == "#00ff00"
    assert manager.snapshot()["virtual"] == {"count": 2, "limit": 16, "error": None}

    restarted = Manager(load_config(paths[0]), paths[0], paths[1], "svr.example.org", "user@example.org")
    restarted.mqtt = FakeMqtt()
    await restarted.core.publish_all()
    assert ("m2s/virtual/wirtualny_1/state", "1 25") in restarted.mqtt.published
    assert ("m2s/virtual/wirtualny_2/state", "1 2 100 50 0 255 0") in restarted.mqtt.published
    assert restarted.config.devices[0].caption == "Nastrój wieczorny"


async def test_virtual_channels_do_not_disturb_auto_add(paths):
    manager = await make_manager(paths)
    await manager.create_virtual("virtual_switch")
    await manager.remove_virtual("wirtualny_1")
    client = FakeClient()
    manager.matter_client = client
    await manager.core.matter_connected(client, [make_node(node_id=1)])
    added = await manager.auto_add()
    assert [(d.node_id, d.supla_channel) for d in added] == [(1, 1)]
    view = {d["name"]: d for d in manager.snapshot()["devices"]}
    assert view["wirtualny_1"]["state"] == "free" and view["wirtualny_1"]["detached"]
    assert view["wirtualny_1"]["can_command"] is False


# --- panel WWW ----------------------------------------------------------------------


async def test_web_routes(paths):
    manager = await make_manager(paths)
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        r = await client.post("/api/virtual", json={"kind": "virtual_switch", "caption": "Goście"})
        assert r.status == 200 and await r.json() == {"ok": True, "name": "wirtualny_1", "supla_channel": 0, "reused": False}
        r = await client.post("/api/virtual", json={"kind": "lampa"})
        assert r.status == 400 and "nieznany rodzaj" in (await r.json())["error"]
        r = await client.post("/api/virtual", json={"kind": 5})
        assert r.status == 400
        assert (await client.post("/api/devices/wirtualny_1/command", json={"command": "on"})).status == 200
        assert manager.core.state_of(manager.config.devices[0]) == 1
        assert (await client.post("/api/devices/wirtualny_1/caption", json={"caption": "Goście w domu"})).status == 200
        r = await client.post("/api/virtual", json={"kind": "virtual_cct"})
        assert (await r.json())["supla_channel"] == 1
        r = await client.post("/api/devices/wirtualny_2/light", json={"brightness": 60, "temperature": 0})
        assert r.status == 200
        state = await (await client.get("/api/state")).json()
        rows = {d["name"]: d for d in state["devices"]}
        assert rows["wirtualny_1"]["caption"] == "Goście w domu" and rows["wirtualny_1"]["state"] == "on"
        assert rows["wirtualny_2"]["brightness"] == 60 and rows["wirtualny_2"]["temperature"] == 0
        assert state["virtual"]["count"] == 2
        r = await client.post("/api/virtual/wirtualny_1/remove", json={})
        assert r.status == 200 and (await r.json())["supla_channel"] == 0
        r = await client.post("/api/virtual/wirtualny_1/remove", json={})
        assert r.status == 400 and "już usunięty" in (await r.json())["error"]
        r = await client.post("/api/virtual", json={"kind": "virtual_switch"})
        assert await r.json() == {"ok": True, "name": "wirtualny_1", "supla_channel": 0, "reused": True}
    finally:
        await client.close()


def test_device_dataclass_has_no_node_for_virtual():
    switch = Device(name="v", node_id=0, endpoint=0, type="virtual_switch", supla_channel=0)
    assert not switch.has_node
    assert Device(name="p", node_id=1, endpoint=1, type="onoff", supla_channel=0).has_node

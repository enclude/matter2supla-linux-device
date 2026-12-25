# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zigbee bez biblioteki zha: zapis w devices.yaml, tematy, przekład atrybutów i komend, kopia sieci, mapa.

Urządzenia w testach są syntetyczne (zigbee_fakes.py)."""

import asyncio

import pytest
import yaml

from m2s_bridge import light, meter, sensor
from m2s_bridge import zigbee_model as zm
from m2s_bridge.config import (
    ZIGBEE_KEY_BASE,
    ConfigError,
    Device,
    config_to_raw,
    ieee_of,
    is_zigbee,
    node_text,
    node_token,
    parse_config,
    parse_ieee,
    zigbee_key,
)
from m2s_bridge.core import BridgeCore
from m2s_bridge.manager import endpoint_type, onoff_endpoints
from m2s_bridge.supla_config import build_supla_config
from m2s_bridge.topics import set_topic, state_topic
from m2s_bridge.zigbee_model import ZigbeeError

from zigbee_fakes import (
    BULB_IEEE,
    CONTACT_IEEE,
    PLUG_IEEE,
    bulb_snapshot,
    contact_snapshot,
    dimmer_snapshot,
    plug_snapshot,
    sleepy_motion_snapshot,
)

PLUG_KEY = zigbee_key(PLUG_IEEE)
ZB_DEVICE = {"name": "plug_zb", "transport": "zigbee", "ieee": PLUG_IEEE, "endpoint": 1, "type": "onoff", "supla_channel": 0}
MATTER_DEVICE = {"name": "plug", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 1}


# --- adresy i devices.yaml ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["00:11:22:33:44:55:66:01", "0x0011223344556601", "0011223344556601", "00-11-22-33-44-55-66-01"])
def test_parse_ieee_forms(raw):
    assert parse_ieee(raw) == PLUG_IEEE


@pytest.mark.parametrize("raw", ["", "00:11", "ff:ff:ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00:00:00", 5, None, "zz11223344556601"])
def test_parse_ieee_rejects(raw):
    with pytest.raises(ValueError):
        parse_ieee(raw)


def test_zigbee_key_namespace():
    assert PLUG_KEY >= ZIGBEE_KEY_BASE
    assert is_zigbee(PLUG_KEY) and not is_zigbee(1) and not is_zigbee(None)
    assert ieee_of(PLUG_KEY) == PLUG_IEEE
    assert node_token(PLUG_KEY) == "zb556601" and node_token(7) == "7"
    assert "Zigbee" in node_text(PLUG_KEY) and node_text(3) == "węzeł 3"


def test_old_file_without_transport_is_matter():
    config = parse_config({"devices": [MATTER_DEVICE]})
    dev = config.devices[0]
    assert dev.transport == "matter" and dev.ieee is None and dev.node_id == 1
    assert "transport" not in config_to_raw(config)["devices"][0]


def test_zigbee_device_round_trip():
    config = parse_config({"devices": [ZB_DEVICE, MATTER_DEVICE]})
    dev = config.devices[0]
    assert dev.transport == "zigbee" and dev.ieee == PLUG_IEEE and dev.node_id == PLUG_KEY
    raw = config_to_raw(config)
    assert raw["devices"][0] == {k: v for k, v in ZB_DEVICE.items()} | raw["devices"][0] and "node_id" not in raw["devices"][0]
    assert raw["devices"][0]["ieee"] == PLUG_IEEE and raw["devices"][0]["transport"] == "zigbee"
    assert parse_config(yaml.safe_load(yaml.safe_dump(raw))) == config


def test_detached_zigbee_keeps_former_ieee():
    raw = {"devices": [{"name": "old", "transport": "zigbee", "detached": True, "former_ieee": PLUG_IEEE,
                        "former_endpoint": 1, "type": "onoff", "supla_channel": 0}]}
    config = parse_config(raw)
    dev = config.devices[0]
    assert dev.detached and dev.former_node_id == PLUG_KEY and dev.transport == "zigbee"
    again = config_to_raw(config)["devices"][0]
    assert again["former_ieee"] == PLUG_IEEE and "former_node_id" not in again
    assert parse_config(config_to_raw(config)) == config


def test_group_members_and_names_with_ieee():
    raw = {
        "devices": [{
            "name": "grupa", "type": "light_group", "supla_channel": 0,
            "members": [{"ieee": BULB_IEEE, "endpoint": 1}, {"node_id": 4, "endpoint": 1}],
        }],
        "no_channel": [{"ieee": BULB_IEEE, "endpoint": 1}],
        "names": [{"ieee": BULB_IEEE, "endpoint": 1, "caption": "Kinkiet"}],
    }
    config = parse_config(raw)
    assert config.devices[0].members == ((zigbee_key(BULB_IEEE), 1), (4, 1))
    assert config.no_channel == ((zigbee_key(BULB_IEEE), 1),)
    assert config.names == ((zigbee_key(BULB_IEEE), 1, "Kinkiet"),)
    back = config_to_raw(config)
    assert back["devices"][0]["members"][0] == {"ieee": BULB_IEEE, "endpoint": 1}
    assert back["devices"][0]["members"][1] == {"node_id": 4, "endpoint": 1}
    assert parse_config(back) == config


@pytest.mark.parametrize(
    "change",
    [
        {"node_id": 3},  # Zigbee: adres IEEE, nie numer węzła
        {"ieee": "zle"},
        {"transport": "bluetooth"},
    ],
)
def test_invalid_zigbee_device(change):
    with pytest.raises(ConfigError):
        parse_config({"devices": [{**ZB_DEVICE, **change}]})


def test_matter_device_cannot_have_ieee():
    with pytest.raises(ConfigError):
        parse_config({"devices": [{**MATTER_DEVICE, "ieee": PLUG_IEEE}]})


def test_zigbee_missing_ieee_is_reported():
    device = dict(ZB_DEVICE)
    del device["ieee"]
    with pytest.raises(ConfigError, match="ieee"):
        parse_config({"devices": [device]})


def test_duplicate_zigbee_endpoint():
    with pytest.raises(ConfigError, match="Zigbee"):
        parse_config({"devices": [ZB_DEVICE, {**ZB_DEVICE, "name": "drugi", "supla_channel": 5}]})


def test_topics_for_zigbee():
    dev = parse_config({"devices": [ZB_DEVICE]}).devices[0]
    assert state_topic("m2s", dev) == "m2s/zigbee/0011223344556601/1/onoff/state"
    assert set_topic("m2s", dev) == "m2s/zigbee/0011223344556601/1/onoff/set"


def test_supla_config_same_channel_types():
    config = parse_config({"devices": [ZB_DEVICE, {**MATTER_DEVICE, "type": "light_dimmer", "supla_channel": 1}]})
    channels = build_supla_config(config, "svr.example.org", "user@example.org")["channels"]
    assert channels[0]["type"] == "CustomRelay"
    assert channels[0]["source"]["state_topic"] == "m2s/zigbee/0011223344556601/1/onoff/state"
    assert channels[1]["type"] == "MatterDimmer"


# --- przekład atrybutów ------------------------------------------------------------------------------


def test_plug_translation():
    attributes = zm.matter_attributes(plug_snapshot())
    assert attributes["1/6/0"] is True
    assert attributes["1/6/16387"] is None  # ZCL 0xFF (poprzedni stan) = Matter null
    assert attributes["1/145/1"] == {"0": 12_345_000_000 // 1000}  # 12,345 kWh w mWh
    assert attributes["1/144/11"] == 230_100  # 230,1 V w mV
    assert attributes["1/144/12"] == 125  # 0,125 A w mA
    assert attributes["1/144/8"] == 28_700  # 28,7 W w mW
    assert attributes["1/144/14"] == 50_000  # 50 Hz w mHz
    assert attributes["0/40/1"] == "Synthetic" and attributes["0/40/3"] == "Plug Z1"
    assert "242/29/1" not in attributes  # Green Power pominięty
    assert endpoint_type(attributes, 1) == "onoff"
    assert 1 in meter.endpoints(attributes)
    assert set(meter.detect(attributes, 1)) >= {"voltage", "current", "power", "energy", "frequency"}


def test_plug_power_without_electrical_measurement():
    snapshot = plug_snapshot()
    snapshot["endpoints"]["1"]["in"].pop("2820")
    snapshot["endpoints"]["1"]["in"]["1794"]["1024"] = 15  # 0,015 kW
    attributes = zm.matter_attributes(snapshot)
    assert attributes["1/144/8"] == 15_000_000 // 1000


def test_gas_meter_is_not_energy():
    snapshot = plug_snapshot()
    snapshot["endpoints"]["1"]["in"]["1794"]["768"] = 1  # m3
    snapshot["endpoints"]["1"]["in"].pop("2820")
    attributes = zm.matter_attributes(snapshot)
    assert "1/145/1" not in attributes and 145 not in attributes["1/29/1"]


def test_cct_bulb_translation():
    attributes = zm.matter_attributes(bulb_snapshot(level=200, mireds=250))
    assert attributes["1/8/0"] == 200 and attributes["1/768/7"] == 250
    assert endpoint_type(attributes, 1) == "light_cct"
    assert attributes["1/29/0"] == [{"0": 0x010C, "1": 1}]
    assert light.mireds_range(attributes, 1) == (250, 454)


def test_dimmable_bulb_is_dimmer():
    attributes = zm.matter_attributes(dimmer_snapshot())
    assert endpoint_type(attributes, 11) == "light_dimmer"


def test_gledopto_phase_dimmer_ignores_spurious_color_control():
    snapshot = bulb_snapshot(level=200, mireds=250)
    snapshot.update(manufacturer="GLEDOPTO", model="GL-SD-001P")
    snapshot["endpoints"]["11"] = snapshot["endpoints"].pop("1")
    attributes = zm.matter_attributes(snapshot)
    assert endpoint_type(attributes, 11) == "light_dimmer"
    assert attributes["11/8/0"] == 200 and zm.COLOR not in attributes["11/29/1"]
    assert not any(path.startswith("11/768/") for path in attributes)
    # Surowy zrzut diagnostyczny pozostaje kompletny, inne modele nadal obsługują biel.
    snapshot["model"] = "Other"
    assert endpoint_type(zm.matter_attributes(snapshot), 11) == "light_cct"


def test_contact_sensor_translation():
    closed = zm.matter_attributes(contact_snapshot(opened=False, battery=180))
    opened = zm.matter_attributes(contact_snapshot(opened=True))
    assert closed["1/69/0"] is True and opened["1/69/0"] is False  # Matter: true = zamknięte
    assert closed["1/47/12"] == 180
    assert ("contact", 1) in sensor.slots(closed)


def test_water_sensor_translation():
    snapshot = contact_snapshot(opened=True)
    snapshot["endpoints"]["1"]["in"]["1280"]["1"] = 0x002A
    attributes = zm.matter_attributes(snapshot)
    assert attributes["1/69/0"] is True  # alarm = zalanie
    assert ("leak", 1) in sensor.slots(attributes)


def test_motion_from_ias_and_temperature():
    snapshot = contact_snapshot(opened=True)
    snapshot["endpoints"]["1"]["in"]["1280"]["1"] = 0x000D
    snapshot["endpoints"]["1"]["in"]["1026"] = {"0": 2150}
    attributes = zm.matter_attributes(snapshot)
    assert attributes["1/1030/0"] == 1
    assert attributes["1/1026/0"] == 2150
    slots = sensor.slots(attributes)
    assert ("motion", 1) in slots


@pytest.mark.parametrize(("occupancy", "bitmap"), [(False, 0), (True, 1), (2, 2), (3, 3)])
def test_occupancy_sensing_translation(occupancy, bitmap):
    snapshot = {"endpoints": {"1": {"in": {zm.OCCUPANCY: {"0": occupancy}}}}}
    attributes = zm.matter_attributes(snapshot)
    assert type(attributes["1/1030/0"]) is int
    assert attributes["1/1030/0"] == bitmap
    assert sensor.slots(attributes) == [("motion", 1)]
    assert sensor.values(attributes, "motion", 1, ()) == {"state": bitmap & 1}


def test_node_of_and_unknown_device_has_no_type():
    snapshot = {"ieee": PLUG_IEEE, "available": False, "endpoints": {"1": {"profile": 260, "device_type": 0x0006, "in": {"0": {}}, "out": [6]}}}
    node = zm.node_of(snapshot)
    assert node["available"] is False
    assert onoff_endpoints(node["attributes"]) == []


# --- komendy -----------------------------------------------------------------------------------------


def test_onoff_commands():
    assert zm.zcl_command(6, "On", None) == zm.ZclCommand(6, "on", {}, {(6, 0): True})
    assert zm.zcl_command(6, "Toggle", None, {"on": True}).expected == {(6, 0): False}


def test_level_and_color_commands():
    command = zm.zcl_command(8, "MoveToLevelWithOnOff", {"level": 127, "transitionTime": 5, "optionsMask": 0})
    assert command.name == "move_to_level_with_on_off" and command.args == {"level": 127, "transition_time": 5}
    command = zm.zcl_command(768, "MoveToColorTemperature", {"colorTemperatureMireds": 300, "optionsMask": 1, "optionsOverride": 1})
    assert command.args == {"color_temp_mireds": 300, "transition_time": 0, "options_mask": 1, "options_override": 1}
    command = zm.zcl_command(768, "MoveToHueAndSaturation", {"hue": 10, "saturation": 200})
    assert command.name == "move_to_hue_and_saturation" and command.expected[(768, 8)] == 0


def test_cover_and_identify_commands():
    assert zm.zcl_command(258, "GoToLiftPercentage", {"liftPercent100thsValue": 4500}).args == {"percentage_lift_value": 45}
    assert zm.zcl_command(3, "Identify", {"identifyTime": 15}).args == {"identify_time": 15}


def test_unknown_command_and_write():
    with pytest.raises(ZigbeeError):
        zm.zcl_command(6, "OffWithEffect", None)
    assert zm.zcl_write("1/6/16387", None) == (1, 6, 16387, 0xFF)
    assert zm.zcl_write("1/6/16387", 1) == (1, 6, 16387, 1)
    with pytest.raises(ZigbeeError):
        zm.zcl_write("1/8/0", 3)


@pytest.mark.parametrize(
    "path,value,raw",
    [("1/8/16384", None, 0xFF), ("1/8/16384", 0, 0), ("1/8/17", None, 0xFF), ("1/8/17", 254, 254),
     ("1/768/16400", None, 0xFFFF), ("1/768/16400", 370, 370), ("1/8/16", 25, 25)],
)
def test_setting_writes(path, value, raw):
    assert zm.zcl_write(path, value)[3] == raw


@pytest.mark.parametrize("path,value", [("1/8/16", None), ("1/6/16387", 3), ("1/8/17", 0), ("1/768/16400", 0), ("1/8/16384", "x"), ("a/b", 1)])
def test_setting_writes_rejected(path, value):
    with pytest.raises(ZigbeeError):
        zm.zcl_write(path, value)


def test_previous_values_translate_to_null():
    assert zm.zcl_to_matter(6, 0x4003, 0xFF) is None and zm.zcl_to_matter(6, 0x4003, 1) == 1
    assert zm.zcl_to_matter(0x300, 0x4010, 0xFFFF) is None and zm.zcl_to_matter(0x300, 0x4010, 250) == 250
    assert zm.zcl_to_matter(8, 0x0010, 0xFF) == 0xFF  # czas przejścia nie ma wartości „poprzedni”
    assert zm.zcl_to_matter(8, 0, 0xFF) == 0xFF


# --- ustawienia ----------------------------------------------------------------------------------------


def test_settings_from_env():
    assert not zm.settings_from_env({}).enabled
    settings = zm.settings_from_env({"M2S_ZIGBEE_RADIO": "ziggurat", "M2S_ZIGBEE_CHANNEL": "20"})
    assert settings.enabled and settings.path == "ws://127.0.0.1:9999" and settings.baudrate == 460800
    assert settings.channel == 20
    settings = zm.settings_from_env({"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_PATH": "/dev/ttyACM0"})
    assert settings.path == "/dev/ttyACM0" and settings.baudrate == 115200
    assert (settings.ping_sec, settings.ping_failures, settings.mains_unavailable_sec) == (180, 4, 600)
    settings = zm.settings_from_env({"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_PING": "0", "M2S_ZIGBEE_PING_FAILURES": "3"})
    assert settings.ping_sec == 0 and settings.ping_failures == 3
    assert zm.settings_from_env({"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_PING": "120"}).ping_sec == 120


@pytest.mark.parametrize("env", [
    {"M2S_ZIGBEE_RADIO": "deconz"},
    {"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_CHANNEL": "27"},
    {"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_PING": "10"},
    {"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_PING_FAILURES": "0"},
])
def test_settings_from_env_rejects(env):
    with pytest.raises(ZigbeeError):
        zm.settings_from_env(env)


# --- kopia sieci i nazwy z Zigbee2MQTT ---------------------------------------------------------------

BACKUP = {
    "metadata": {"format": "zigpy/open-coordinator-backup", "version": 1, "source": "zigbee-herdsman@0.0.0", "internal": {}},
    "stack_specific": {"zstack": {"tclk_seed": "00" * 16}},
    "coordinator_ieee": "0011223344556600",
    "pan_id": "1a62",
    "extended_pan_id": "dddddddddddddddd",
    "nwk_update_id": 0,
    "security_level": 5,
    "channel": 15,
    "channel_mask": [15],
    "network_key": {"key": "0" * 32, "sequence_number": 0, "frame_counter": 1234},
    "devices": [{"nwk_address": "1a2b", "ieee_address": "0011223344556601", "is_child": False}],
}


def test_check_backup_summary_without_key():
    summary = zm.check_backup(BACKUP)
    assert summary["channel"] == 15 and summary["devices"] == 1 and summary["frame_counter"] == 1234
    assert "0" * 32 not in str(summary)


@pytest.mark.parametrize(
    "change",
    [
        {"metadata": {"format": "inny", "version": 1}},
        {"metadata": {"format": "zigpy/open-coordinator-backup", "version": 2}},
        {"channel": 27},
        {"pan_id": "xyz1"},
        {"network_key": {"key": "00"}},
    ],
)
def test_check_backup_rejects(change):
    with pytest.raises(ZigbeeError):
        zm.check_backup({**BACKUP, **change})


def test_z2m_names_from_configuration_and_devices_file():
    configuration = """
mqtt:
  password: tajne
advanced:
  network_key: [1, 2, 3]
devices:
  '0x0011223344556601':
    friendly_name: Gniazdko salon
  0x0011223344556602:
    friendly_name: Lampa
  '0x12':
    friendly_name: zly adres
"""
    assert zm.z2m_names(configuration) == {
        PLUG_IEEE: "Gniazdko salon",
        BULB_IEEE: "Lampa",
    }
    assert zm.z2m_names("'0x0011223344556604':\n  friendly_name: Drzwi\n") == {CONTACT_IEEE: "Drzwi"}
    with pytest.raises(ZigbeeError):
        zm.z2m_names("[")


# --- mapa sieci ---------------------------------------------------------------------------------------


def test_map_from_neighbor_tables():
    coordinator = "00:11:22:33:44:55:66:00"
    neighbors = {
        coordinator: [
            {"ieee": PLUG_IEEE, "nwk": 0x1A2B, "device_type": "Router", "relationship": "Sibling", "lqi": 200},
            {"ieee": "aa:bb:cc:dd:ee:ff:00:11", "nwk": 0x7777, "device_type": "Router", "relationship": "Sibling", "lqi": 90},
        ],
        PLUG_IEEE: [
            {"ieee": coordinator, "nwk": 0, "device_type": "Coordinator", "relationship": "Sibling", "lqi": 180},
            {"ieee": CONTACT_IEEE, "nwk": 0x4D5E, "device_type": "EndDevice", "relationship": "Child", "lqi": 60},
        ],
    }
    data = zm.build_map([plug_snapshot(), contact_snapshot()], coordinator, neighbors, {}, {PLUG_IEEE: {"label": "Gniazdko"}}, now=1.0)
    assert data["network"] == "zigbee" and data["center"] == "br"
    nodes = {n["id"]: n for n in data["nodes"]}
    plug, door = "z0011223344556601", "z0011223344556604"
    assert nodes[plug]["label"] == "Gniazdko" and nodes[plug]["kind"] == "router"
    assert nodes[door]["kind"] == "sleepy" and nodes[door]["parent"] == plug
    assert nodes["xaabbccddeeff0011"]["external"]
    link = next(l for l in data["links"] if {l["a"], l["b"]} == {"br", plug})
    assert {link["quality_ab"], link["quality_ba"]} == {3}
    child = next(l for l in data["links"] if {l["a"], l["b"]} == {plug, door})
    assert child["child"]


def test_map_without_scan_has_note():
    data = zm.build_map([plug_snapshot()], "00:11:22:33:44:55:66:00", {}, {}, {}, now=1.0)
    assert data["links"] == [] and data["notes"]


# --- core: źródło Zigbee obok Matter -----------------------------------------------------------------


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload))

    def last(self, topic):
        return [p for t, p in self.published if t == topic][-1]


class Sender:
    def __init__(self):
        self.sent = []

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None):
        self.sent.append((node_id, endpoint_id, cluster_id, command_name, payload))

    async def write_attribute(self, node_id, path, value):
        self.sent.append((node_id, path, value))


async def test_core_publishes_zigbee_node_and_routes_commands():
    config = parse_config({"devices": [ZB_DEVICE, MATTER_DEVICE]})
    recorder = Recorder()
    core = BridgeCore(config, recorder)
    zigbee, matter = Sender(), Sender()
    await core.zigbee_connected(zigbee, {PLUG_KEY: zm.node_of(plug_snapshot(on=True))})
    topic = "m2s/zigbee/0011223344556601/1/onoff/state"
    assert '"state": 1' in recorder.last(topic)
    assert '"state": -1' in recorder.last("m2s/1/1/onoff/state")  # Matter jeszcze nie połączony
    await core.matter_connected(matter, [])
    assert PLUG_KEY in core.nodes  # połączenie z Matter nie kasuje węzłów Zigbee
    await core.handle_mqtt("m2s/zigbee/0011223344556601/1/onoff/set", b"OFF")
    assert zigbee.sent == [(PLUG_KEY, 1, 6, "Off", None)] and matter.sent == []
    await core.zigbee_node(PLUG_KEY, zm.node_of(plug_snapshot(on=False, available=False)))
    assert '"state": -1' in recorder.last(topic)
    await core.zigbee_disconnected()
    assert PLUG_KEY not in core.nodes


async def test_core_zigbee_offline_grace():
    """Pudełko z koordynatorem: krótka utrata radia nie zmienia kanałów, dłuższa - offline po zwłoce."""
    dev = {"name": "plug", "transport": "zigbee", "ieee": "00:11:22:33:44:55:66:01", "endpoint": 1,
           "type": "onoff", "supla_channel": 0}
    recorder = Recorder()
    core = BridgeCore(parse_config({"devices": [dev]}), recorder)
    topic = "m2s/zigbee/0011223344556601/1/onoff/state"
    node = {PLUG_KEY: zm.node_of(plug_snapshot(on=True))}
    await core.zigbee_connected(Sender(), node)
    await core.zigbee_disconnected(grace=0.2)
    assert '"state": 1' in recorder.last(topic) and PLUG_KEY in core.nodes
    assert core.sender_of(PLUG_KEY) is None  # polecenia w zwłoce nie idą do radia
    await core.zigbee_connected(Sender(), node)  # wróciło w zwłoce
    await asyncio.sleep(0.3)
    assert '"state": 1' in recorder.last(topic) and PLUG_KEY in core.nodes
    await core.zigbee_disconnected(grace=0.1)
    await asyncio.sleep(0.25)
    assert '"state": -1' in recorder.last(topic) and PLUG_KEY not in core.nodes


def test_offline_grace_setting():
    assert zm.settings_from_env({"M2S_ZIGBEE_RADIO": "m2s-ncp"}).offline_grace_sec == 90
    assert zm.settings_from_env({"M2S_ZIGBEE_RADIO": "ziggurat"}).offline_grace_sec == 0
    assert zm.settings_from_env({"M2S_ZIGBEE_RADIO": "znp", "M2S_ZIGBEE_OFFLINE_GRACE": "30"}).offline_grace_sec == 30


async def test_core_dimmer_state_and_commands():
    dev = {"name": "lamp", "transport": "zigbee", "ieee": "00:11:22:33:44:55:66:05", "endpoint": 11,
           "type": "light_dimmer", "supla_channel": 0}
    config = parse_config({"devices": [dev]})
    recorder = Recorder()
    core = BridgeCore(config, recorder)
    sender = Sender()
    key = zigbee_key("00:11:22:33:44:55:66:05")
    await core.zigbee_connected(sender, {key: zm.node_of(dimmer_snapshot())})
    assert recorder.last("m2s/zigbee/0011223344556605/11/light_dimmer/state") == "1 100"
    assert await core.set_light(core.devices[0], 50, 30)
    assert [s[3] for s in sender.sent] == ["MoveToLevelWithOnOff"]  # biel pominięta


def test_ewelink_ms01_is_motion_sensor_without_zone_type():
    """MS01, który zasnął przed podaniem ZoneType: kanał ruchu przed pierwszym stanem strefy."""
    snapshot = sleepy_motion_snapshot()
    zone = snapshot["endpoints"]["1"]["in"]["1280"]
    attributes = zm.matter_attributes(snapshot)
    assert sensor.slots(attributes) == [("motion", 1)]
    assert sensor.values(attributes, "motion", 1, ()) is None
    for status, state in ((0x0001, 1), (0x0000, 0), (0x0008, 0)):  # bit 3 = słaba bateria, nie ruch
        zone["2"] = status
        attributes = zm.matter_attributes(snapshot)
        assert sensor.slots(attributes) == [("motion", 1)]
        assert sensor.values(attributes, "motion", 1, ()) == {"state": state}
    zone["1"] = zm.ZONE_CONTACT  # typ podany przez urządzenie ma pierwszeństwo
    assert sensor.slots(zm.matter_attributes(snapshot)) == [("contact", 1)]


def test_unknown_ias_model_without_zone_type_has_no_channel():
    snapshot = sleepy_motion_snapshot()
    snapshot["model"] = "XX01"
    snapshot["endpoints"]["1"]["in"]["1280"]["2"] = 1
    assert sensor.slots(zm.matter_attributes(snapshot)) == []


def test_ms01_requires_ias_endpoint_and_respects_zone_type():
    snapshot = sleepy_motion_snapshot()
    inputs = snapshot["endpoints"]["1"]["in"]
    inputs["1280"]["1"] = zm.ZONE_CONTACT
    assert sensor.slots(zm.matter_attributes(snapshot)) == []
    del inputs["1280"]
    assert sensor.slots(zm.matter_attributes(snapshot)) == []

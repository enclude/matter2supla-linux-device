# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zgodność z prawdziwymi bibliotekami zha i zigpy (bez radia): konfiguracja bramy, nazwy i pola komend,
numery atrybutów ZCL użyte w przekładzie, odczyt pamięci klastra i zdarzenia zmian.

Test pomijany, gdy biblioteki nie są zainstalowane (dodatek `zigbee` w pyproject.toml). Urządzenie
budowane tu jest syntetyczne."""

from unittest import mock

import pytest

zha = pytest.importorskip("zha")
zigpy = pytest.importorskip("zigpy")

import zigpy.device  # noqa: E402
import zigpy.types as t  # noqa: E402
import zigpy.zcl.clusters.closures as closures  # noqa: E402
import zigpy.zcl.clusters.general as general  # noqa: E402
import zigpy.zcl.clusters.homeautomation as homeautomation  # noqa: E402
import zigpy.zcl.clusters.lighting as lighting  # noqa: E402
import zigpy.zcl.clusters.measurement as measurement  # noqa: E402
import zigpy.zcl.clusters.security as security  # noqa: E402
import zigpy.zcl.clusters.smartenergy as smartenergy  # noqa: E402

from m2s_bridge import sensor  # noqa: E402
from m2s_bridge import zigbee as zb  # noqa: E402
from m2s_bridge import zigbee_model as zm  # noqa: E402

CLUSTERS = {
    zm.ONOFF: general.OnOff,
    zm.LEVEL: general.LevelControl,
    zm.COLOR: lighting.Color,
    zm.IDENTIFY: general.Identify,
    zm.WINDOW_COVERING: closures.WindowCovering,
}

COMMANDS = [
    (zm.ONOFF, "On", None),
    (zm.ONOFF, "Off", None),
    (zm.ONOFF, "Toggle", None),
    (zm.LEVEL, "MoveToLevelWithOnOff", {"level": 100, "transitionTime": 4, "optionsMask": 0, "optionsOverride": 0}),
    (zm.LEVEL, "MoveToLevel", {"level": 100}),
    (zm.COLOR, "MoveToColorTemperature", {"colorTemperatureMireds": 300, "transitionTime": 4, "optionsMask": 1, "optionsOverride": 1}),
    (zm.COLOR, "MoveToHueAndSaturation", {"hue": 10, "saturation": 100, "transitionTime": 4, "optionsMask": 1, "optionsOverride": 1}),
    (zm.IDENTIFY, "Identify", {"identifyTime": 10}),
    (zm.WINDOW_COVERING, "UpOrOpen", None),
    (zm.WINDOW_COVERING, "DownOrClose", None),
    (zm.WINDOW_COVERING, "StopMotion", None),
    (zm.WINDOW_COVERING, "GoToLiftPercentage", {"liftPercent100thsValue": 5000}),
]


@pytest.mark.parametrize("cluster, name, payload", COMMANDS)
def test_command_names_and_fields_exist_in_zigpy(cluster, name, payload):
    command = zm.zcl_command(cluster, name, payload)
    definition = getattr(CLUSTERS[command.cluster].ServerCommandDefs, command.name)
    fields = {f.name: f for f in definition.schema.fields}
    assert set(command.args) <= set(fields)
    required = {n for n, f in fields.items() if not f.optional}
    assert required <= set(command.args)
    for attr in {a for _, a in command.expected}:
        assert attr in CLUSTERS[command.cluster].attributes


def test_attribute_ids_match_zcl_definitions():
    assert general.OnOff.AttributeDefs.on_off.id == 0
    assert general.OnOff.AttributeDefs.start_up_on_off.id == zm.STARTUP_ON_OFF
    assert general.LevelControl.AttributeDefs.current_level.id == 0
    assert general.PowerConfiguration.AttributeDefs.battery_percentage_remaining.id == 0x21
    assert lighting.Color.AttributeDefs.color_temperature.id == 7
    assert lighting.Color.AttributeDefs.color_mode.id == 8
    assert lighting.Color.AttributeDefs.color_temp_physical_min.id == 0x400B
    assert lighting.Color.AttributeDefs.color_temp_physical_max.id == 0x400C
    assert measurement.TemperatureMeasurement.AttributeDefs.measured_value.id == 0
    assert measurement.OccupancySensing.cluster_id == zm.OCCUPANCY
    assert security.IasZone.AttributeDefs.zone_type.id == zm.ZONE_TYPE
    assert security.IasZone.AttributeDefs.zone_status.id == zm.ZONE_STATUS
    assert security.IasZone.ZoneType.Contact_Switch == zm.ZONE_CONTACT
    assert security.IasZone.ZoneType.Water_Sensor == zm.ZONE_WATER
    assert security.IasZone.ZoneType.Motion_Sensor == zm.ZONE_MOTION
    metering = smartenergy.Metering.AttributeDefs
    assert (metering.current_summ_delivered.id, metering.unit_of_measure.id) == (0, 0x0300)
    assert (metering.multiplier.id, metering.divisor.id, metering.instantaneous_demand.id) == (0x0301, 0x0302, 0x0400)
    electrical = homeautomation.ElectricalMeasurement.AttributeDefs
    assert (electrical.rms_voltage.id, electrical.ac_voltage_multiplier.id, electrical.ac_voltage_divisor.id) == (0x0505, 0x0600, 0x0601)
    assert (electrical.rms_current.id, electrical.ac_current_multiplier.id, electrical.ac_current_divisor.id) == (0x0508, 0x0602, 0x0603)
    assert (electrical.active_power.id, electrical.ac_power_multiplier.id, electrical.ac_power_divisor.id) == (0x050B, 0x0604, 0x0605)
    assert (electrical.ac_frequency.id, electrical.ac_frequency_multiplier.id, electrical.ac_frequency_divisor.id) == (0x0300, 0x0400, 0x0401)


def test_gateway_configuration_object(tmp_path):
    from zha.application.const import RadioType

    for radio in zm.RADIO_TYPES:
        if radio != "m2s-ncp":   # własne radio: brama z zncp_radio.gateway_class(), nie z listy zha
            assert RadioType[radio]
        settings = zm.settings_from_env({"M2S_ZIGBEE_RADIO": radio})
        data = zb.build_zha_data(settings, tmp_path, 20)
        coordinator = data.config.coordinator_configuration
        assert coordinator.radio_type == radio and coordinator.path == settings.path
        assert data.config.device_options.consider_unavailable_mains == 600
        assert data.zigpy_config["database_path"] == str(tmp_path / "zigbee.db")
        assert data.zigpy_config["network"]["channel"] == 20
    # konfiguracja zigpy przechodzi walidację biblioteki
    from zigpy.config import CONFIG_SCHEMA

    CONFIG_SCHEMA({**zb._zigpy_config(settings, tmp_path, 15), "device": {"path": "/dev/null"}})


async def test_zigpy_descriptor_timeout_reaches_pairing_panel(tmp_path):
    import zigpy.util

    app = zigpy.util.ListenableMixin()
    app.register_callback_listener = mock.MagicMock()
    app.request_priority = mock.MagicMock()
    service = zb.ZigbeeService(zm.ZigbeeSettings(), mock.Mock(), tmp_path)
    service._listen_radio(app)
    device = zigpy.device.Device(app, t.EUI64.convert("00:11:22:33:44:55:66:07"), 0x1234)
    service._join_entry(str(device.ieee), "joining")
    with mock.patch.object(device, "get_node_descriptor", side_effect=TimeoutError) as get_descriptor:
        await device.initialize()
    get_descriptor.assert_awaited_once()
    assert service.status()["joining"][0]["status"] == "no_descriptor"


def synthetic_device():
    app = mock.MagicMock()
    device = zigpy.device.Device(app, t.EUI64.convert("00:11:22:33:44:55:66:07"), 0x1234)
    endpoint = device.add_endpoint(1)
    endpoint.profile_id = 260
    endpoint.device_type = 0x0101
    endpoint.add_input_cluster(general.OnOff.cluster_id)
    endpoint.add_input_cluster(general.LevelControl.cluster_id)
    return device


async def test_real_white_report_is_distinct_from_predicted_group_color(tmp_path):
    device = synthetic_device()
    color = device.endpoints[1].add_input_cluster(lighting.Color.cluster_id)
    service = zb.ZigbeeService(zm.ZigbeeSettings(), mock.Mock(), tmp_path)
    node = zb.zigbee_key(str(device.ieee))
    color.on_event("attribute_report", service._white_report)

    # Lokalny wpis po multicast nie potwierdza koloru. Raport ZCL o tej samej wartości już tak.
    color.update_attribute(7, 350)
    assert service.reported_white(node, 1) is None
    color.handle_message(*color.deserialize(bytes.fromhex("18 10 0a 07 00 21 5e 01")))
    assert service.reported_white(node, 1) == 350
    color.handle_message(*color.deserialize(bytes.fromhex("18 11 0a 08 00 30 00")))  # tryb HS
    assert service.reported_white(node, 1) is None


def test_cluster_cache_and_events_on_real_cluster():
    device = synthetic_device()
    onoff = device.endpoints[1].in_clusters[6]
    seen = []
    for name in ("attribute_updated", "attribute_cleared", "attribute_report", "attribute_written"):
        onoff.on_event(name, lambda *args: seen.append(args))
    onoff.update_attribute(0, t.Bool.true)
    onoff.update_attribute(general.OnOff.AttributeDefs.start_up_on_off.id, general.OnOff.StartUpOnOff.PreviousValue)
    device.endpoints[1].in_clusters[8].update_attribute(0, 200)
    assert seen
    cache = zb._cluster_cache(onoff)
    assert cache == {"0": 1, "16387": 255}
    fake = mock.Mock(spec=["device", "ieee", "nwk", "available", "status", "is_mains_powered"])
    fake.device, fake.ieee, fake.nwk, fake.available = device, device.ieee, device.nwk, True
    fake.status = mock.Mock()
    fake.status.name = "INITIALIZED"
    fake.is_mains_powered = True
    snapshot = zb.snapshot_of(fake)
    attributes = zm.matter_attributes(snapshot)
    assert attributes["1/6/0"] is True and attributes["1/8/0"] == 200 and attributes["1/6/16387"] is None
    from m2s_bridge.manager import endpoint_type

    assert endpoint_type(attributes, 1) == "light_dimmer"


@pytest.mark.asyncio
async def test_tuya_ts0601_presence_report():
    import zhaquirks
    from zha.quirks import DEVICE_REGISTRY

    zhaquirks.setup()
    app = mock.MagicMock()
    device = zigpy.device.Device(app, t.EUI64.convert("00:11:22:33:44:55:66:07"), 0x1234)
    device.manufacturer = "_TZE204_sxm7l9xa"
    device.model = "TS0601"
    endpoint = device.add_endpoint(1)
    endpoint.profile_id = 260
    endpoint.device_type = 0x0051
    endpoint.add_input_cluster(general.Basic.cluster_id)
    endpoint.add_input_cluster(general.Groups.cluster_id)
    endpoint.add_input_cluster(general.Scenes.cluster_id)
    endpoint.add_input_cluster(0xEF00)
    device = DEVICE_REGISTRY.resolve(device)
    occupancy = device.endpoints[1].in_clusters[zm.OCCUPANCY]
    listener = mock.Mock()
    occupancy.on_event("attribute_updated", listener)
    fake = mock.Mock(spec=["device", "ieee", "nwk", "available"])
    fake.device, fake.ieee, fake.nwk, fake.available = device, device.ieee, device.nwk, True
    attributes = zm.node_of(zb.snapshot_of(fake))["attributes"]
    assert zm.OCCUPANCY in attributes["1/29/1"]
    assert sensor.slots(attributes) == []

    for dp_value in (1, 0):
        listener.reset_mock()
        # ZCL 0x06 (raport Tuya), DP 105 (0x69), typ enum (0x04), jeden bajt danych.
        payload = bytes.fromhex("19 01 06 00 01 69 04 00 01") + bytes([dp_value])
        device.packet_received(t.ZigbeePacket(
            profile_id=260,
            cluster_id=0xEF00,
            src_ep=1,
            dst_ep=1,
            data=t.SerializableBytes(payload),
            dst=t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=0),
        ))
        listener.assert_called_once()
        snapshot = zb.snapshot_of(fake)
        assert snapshot["endpoints"]["1"]["in"][str(zm.OCCUPANCY)]["0"] is bool(dp_value)
        attributes = zm.node_of(snapshot)["attributes"]
        assert sensor.slots(attributes) == [("motion", 1)]
        assert sensor.values(attributes, "motion", 1, ()) == {"state": dp_value}


def test_group_endpoint_cluster_access():
    from zigpy.group import Groups

    app = mock.MagicMock()
    groups = Groups(app)
    group = groups.add_group(0x1234, "m2s:salon")
    cluster = group.endpoint[general.OnOff.cluster_id]
    assert hasattr(cluster, "off") and hasattr(cluster, "on")
    assert group.name.startswith(zb.GROUP_PREFIX)


def test_backup_round_trip_through_zigpy():
    import zigpy.backups

    from test_zigbee_model import BACKUP

    backup = zigpy.backups.NetworkBackup.from_open_coordinator_json(BACKUP)
    assert backup.network_info.channel == 15
    again = backup.as_open_coordinator_json()
    assert zm.check_backup(again)["pan_id"] == "1a62"


def test_channel_mask():
    mask = zb._channel_mask((11, 15, 26))
    assert isinstance(mask, t.Channels)
    assert mask == t.Channels.from_channel_list([11, 15, 26])


def test_availability_hooks_match_zigpy_and_zha():
    """To, na czym opiera się sprawdzanie dostępności w zigbee.py, i domyślne wartości opisane w dokumentacji."""
    import inspect

    import zigpy.application
    import zigpy.util
    import zigpy.zdo.types as zdo_types
    from zha.application import const as zha_const
    from zha.application.helpers import DeviceAvailabilityChecker, DeviceOptions
    from zha.zigbee import device as zha_device

    app_class = zigpy.application.ControllerApplication
    # słuchacz ramek: zigpy woła `handle_message(sender, profile, cluster, src_ep, dst_ep, data)` dla każdej ramki
    assert issubclass(app_class, zigpy.util.ListenableMixin)
    assert '"handle_message"' in inspect.getsource(app_class.packet_received)
    listener_params = list(inspect.signature(zb._RadioListener.handle_message).parameters)[1:]
    assert len(listener_params) == 6
    # ponowne dołączenie: radio i zigpy wołają `handle_join` (bez zdarzenia dla znanego urządzenia)
    join_params = inspect.signature(app_class.handle_join).parameters
    assert list(join_params)[1:4] == ["nwk", "ieee", "parent_nwk"] and "handle_rejoin" in join_params
    assert zdo_types.ZDOCmd.Device_annce == zb.ZDO_DEVICE_ANNCE
    # zha: 2 h / 6 h domyślnie, sprawdzanie co 30-45 s, dwa nieudane pytania o Basic
    assert zha_const.CONF_DEFAULT_CONSIDER_UNAVAILABLE_MAINS == 7200
    assert zha_const.CONF_DEFAULT_CONSIDER_UNAVAILABLE_BATTERY == 21600
    assert DeviceOptions().consider_unavailable_mains == 7200
    assert DeviceAvailabilityChecker._REFRESH_INTERVAL == (30, 45)
    assert zha_device._CHECKIN_GRACE_PERIODS == 2


def test_ping_read_on_real_cluster_signature():
    device = synthetic_device()
    basic = device.endpoints[1].add_input_cluster(general.Basic.cluster_id)
    assert general.Basic.AttributeDefs.zcl_version.id == 0
    params = inspect_params(basic.read_attributes)
    assert "allow_cache" in params
    fake = mock.Mock(spec=["device", "ieee", "is_mains_powered", "status"])
    fake.device = device
    cluster, attr = zb.ZigbeeService._ping_target(fake)
    assert cluster is basic and attr == 0


def inspect_params(func):
    import inspect

    return inspect.signature(func).parameters


def test_ms01_zone_status_on_real_cluster():
    """MS01 bez odczytanego ZoneType: stan strefy zapisany w prawdziwym klastrze daje czujnik ruchu."""
    device = zigpy.device.Device(mock.MagicMock(), t.EUI64.convert("00:11:22:33:44:55:66:06"), 0x1234)
    endpoint = device.add_endpoint(1)
    endpoint.profile_id, endpoint.device_type = 260, 0x0402
    zone = endpoint.add_input_cluster(security.IasZone.cluster_id)
    fake = mock.Mock(spec=["device", "ieee", "nwk", "available", "manufacturer", "model"])
    fake.device, fake.ieee, fake.nwk, fake.available = device, device.ieee, device.nwk, True
    fake.manufacturer, fake.model = "eWeLink", "MS01"
    assert zb.ZigbeeService._ias_missing(fake) == [zone]
    for status in (security.IasZone.ZoneStatus.Alarm_1, security.IasZone.ZoneStatus(0)):
        zone.update_attribute(zm.ZONE_STATUS, status)
        attributes = zm.node_of(zb.snapshot_of(fake))["attributes"]
        assert sensor.values(attributes, "motion", 1, ()) == {"state": int(status)}
    zone.update_attribute(zm.ZONE_TYPE, security.IasZone.ZoneType.Motion_Sensor)
    assert zb.ZigbeeService._ias_missing(fake) == []


def test_max_brightness_accepts_zigpy_integers(tmp_path):
    """Raport i odczyt dają uint8_t (podklasa int), a nie zwykłą liczbę."""
    service = zb.ZigbeeService(zm.ZigbeeSettings(), None, tmp_path)
    service._save_limits({("00:11:22:33:44:55:66:02", 1): 50})
    assert service._logical_level("00:11:22:33:44:55:66:02", 1, 0, t.uint8_t(127)) == 254
    assert service._logical_level("00:11:22:33:44:55:66:02", 1, 0, t.uint8_t(255)) == 255

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Usługa Zigbee (zigbee.py) na atrapie bramy zha: start, zdarzenia, komendy, grupy, kreator, ponawianie.

Urządzenia są syntetyczne (zigbee_fakes.py); biblioteka zha nie jest tu potrzebna."""

import asyncio
import json

import pytest

from m2s_bridge import zigbee as zb
from m2s_bridge.config import parse_config, zigbee_key
from m2s_bridge.core import BridgeCore
from m2s_bridge.zigbee_model import ZigbeeError, ZigbeeSettings

from test_zigbee_model import BACKUP
from zigbee_fakes import (
    BULB2_IEEE,
    BULB_IEEE,
    CONTACT_IEEE,
    PLUG_IEEE,
    Event,
    FakeGateway,
    Info,
    bulb_snapshot,
    contact_snapshot,
    factory_for,
    plug_snapshot,
)

PLUG_KEY = zigbee_key(PLUG_IEEE)
PLUG_STATE = "m2s/zigbee/0011223344556601/1/onoff/state"
PLUG_SET = "m2s/zigbee/0011223344556601/1/onoff/set"
SETTINGS = ZigbeeSettings(radio="znp", path="/dev/zigbee")


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload))

    def last(self, topic):
        values = [p for t, p in self.published if t == topic]
        return values[-1] if values else None


def make_core(*devices):
    raw = {"devices": list(devices) or [
        {"name": "plug_zb", "transport": "zigbee", "ieee": PLUG_IEEE, "endpoint": 1, "type": "onoff", "supla_channel": 0},
    ]}
    recorder = Recorder()
    return BridgeCore(parse_config(raw), recorder), recorder


async def started(service, timeout=2.0):
    task = asyncio.create_task(service.run())
    async with asyncio.timeout(timeout):
        while service.state != "running":
            await asyncio.sleep(0.01)
    return task


async def stop(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.fixture
def data_dir(tmp_path):
    (tmp_path / "setup.json").write_text(json.dumps({"mode": "new", "channel": 20}))
    return tmp_path


async def test_disabled_service_does_nothing(tmp_path):
    core, _ = make_core()
    service = zb.ZigbeeService(ZigbeeSettings(), core, tmp_path)
    assert service.state == "disabled"
    await service.run()  # wraca od razu
    assert core.zigbee is None


async def test_waits_for_wizard_then_forms_network_on_chosen_channel(tmp_path):
    core, _ = make_core()
    gateway = FakeGateway([plug_snapshot()])
    channels = []
    service = zb.ZigbeeService(SETTINGS, core, tmp_path, factory_for(gateway, channels))
    task = asyncio.create_task(service.run())
    await asyncio.sleep(0.05)
    assert service.state == "setup" and channels == []  # bez decyzji z kreatora radio nie startuje
    await service.setup_new(25)
    async with asyncio.timeout(2):
        while service.state != "running":
            await asyncio.sleep(0.01)
    assert channels == [25]
    with pytest.raises(ZigbeeError):
        await service.setup_new(15)  # kreator tylko raz
    await stop(task)
    assert gateway.stopped


async def test_start_log_shows_channel_and_pan(data_dir, caplog):
    # Na sprzęcie dziennik pokazywał „kanał None”: status() podaje sieć dopiero w stanie „running”.
    core, _ = make_core()
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(FakeGateway([], channel=20), []))
    with caplog.at_level("INFO", logger="m2s_bridge.zigbee"):
        task = await started(service)
    assert "sieć działa (radio znp, kanał 20, PAN 0x1a62, urządzeń 0)" in caplog.text
    await stop(task)


async def test_takeover_writes_backup_to_radio_then_removes_key_file(tmp_path):
    core, _ = make_core()
    gateway = FakeGateway([])
    restored, channels = [], []

    async def restorer(settings, data_dir, backup):
        restored.append(backup["pan_id"])

    service = zb.ZigbeeService(SETTINGS, core, tmp_path, factory_for(gateway, channels), restorer)
    with pytest.raises(ZigbeeError):
        await service.setup_takeover({"metadata": {}})
    assert not service.configured()
    task = asyncio.create_task(service.run())
    summary = await service.setup_takeover(BACKUP)
    assert summary["channel"] == 15 and "network_key" not in summary
    async with asyncio.timeout(2):
        while service.state != "running":
            await asyncio.sleep(0.01)
    assert restored == ["1a62"] and channels == [None]  # kanał przejętej sieci jest w radiu
    assert not (tmp_path / zb.TAKEOVER_NAME).exists()
    assert (tmp_path / "setup.json").stat().st_mode & 0o077 == 0
    await stop(task)


async def test_existing_database_counts_as_configured(tmp_path):
    (tmp_path / "zigbee.db").write_bytes(b"")
    core, _ = make_core()
    service = zb.ZigbeeService(SETTINGS, core, tmp_path, factory_for(FakeGateway([])))
    assert service.configured()
    task = await started(service)
    await stop(task)


async def test_radio_error_retries_in_background(data_dir, monkeypatch):
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway, fail=[OSError("brak /dev/zigbee")]))
    task = await started(service)
    assert service.restarts == 1 and service.error is None
    assert '"state": 1' in recorder.last(PLUG_STATE)
    await stop(task)


async def test_connection_lost_restarts_and_marks_offline(data_dir, monkeypatch):
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    gateway.emit(Event("connection_lost", exception=OSError("usb")))
    async with asyncio.timeout(2):
        while service.restarts == 0:
            await asyncio.sleep(0.005)
    assert any(t == PLUG_STATE and '"state": -1' in p for t, p in recorder.published)
    async with asyncio.timeout(2):
        while service.state != "running":
            await asyncio.sleep(0.01)
    await stop(task)


async def test_connection_closed_without_exception_is_logged_readably(data_dir, monkeypatch, caplog):
    # Na sprzęcie restart serwera Ziggurat dawał w dzienniku „utracono połączenie z radiem: None”.
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, _ = make_core()
    gateway = FakeGateway([])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    with caplog.at_level("WARNING", logger="m2s_bridge.zigbee"):
        gateway.emit(Event("connection_lost", exception=None))
    assert "utracono połączenie z radiem: połączenie zamknięte" in caplog.text
    async with asyncio.timeout(2):
        while service.restarts == 0 or service.state != "running":
            await asyncio.sleep(0.01)
    await stop(task)


async def test_reports_and_availability_reach_core(data_dir):
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot(on=False)])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    assert '"state": 0' in recorder.last(PLUG_STATE)
    device = gateway.devices[PLUG_IEEE]
    device.cluster(1, 6).update_attribute(0, 1)  # raport z urządzenia
    await asyncio.sleep(0.1)
    assert '"state": 1' in recorder.last(PLUG_STATE)
    device.available = False  # zha: brak odpowiedzi po czasie dostępności
    await service.reconcile()
    assert '"state": -1' in recorder.last(PLUG_STATE)
    await stop(task)


async def test_command_from_mqtt_goes_to_cluster(data_dir):
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot(on=False)])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    await core.handle_mqtt(PLUG_SET, b"ON")
    cluster = gateway.devices[PLUG_IEEE].cluster(1, 6)
    assert cluster.calls == [("on", {})]
    await asyncio.sleep(0.1)
    assert '"state": 1' in recorder.last(PLUG_STATE)  # przewidywany stan od razu
    await stop(task)


async def test_failed_command_is_listed_for_panel(data_dir):
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot(on=False)])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    gateway.devices[PLUG_IEEE].cluster(1, 6).fail = RuntimeError("MAC_CHANNEL_ACCESS_FAILURE")
    await core.handle_mqtt(PLUG_SET, b"ON")
    failures = service.status()["tx_failures"]
    assert failures and "zakłócony" in failures[0]["error"]
    gateway.devices[PLUG_IEEE].cluster(1, 6).fail = None
    gateway.devices[PLUG_IEEE].cluster(1, 6).status = "UNSUP_CLUSTER_COMMAND"
    with pytest.raises(ZigbeeError, match="odrzuciło"):
        await service.device_command(PLUG_KEY, 1, 6, "On")
    await stop(task)


async def test_startup_write(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([plug_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    assert core.startup_of(core.devices[0]) == "previous"
    assert await core.set_startup(core.devices[0], "off")
    assert gateway.devices[PLUG_IEEE].cluster(1, 6).calls == [("write_attributes", {0x4003: 0})]
    await stop(task)


async def test_join_without_node_descriptor_and_late_success(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    try:
        listener = gateway.application_controller.radio_listeners[0]
        device = Info(ieee=BULB_IEEE, node_desc=None)
        listener.device_init_failure(device)
        assert service.status()["joining"] == []
        gateway.emit(Event("device_joined", device_info=device))
        entry = service.joining[BULB_IEEE]
        entry["_t"] -= zb.JOIN_SLOW_SEC + 1
        assert service.status()["joining"][0]["status"] == "waiting"
        listener.device_init_failure(device)
        result = service.status()["joining"][0]
        assert result["status"] == "no_descriptor"
        assert set(result) == {"ieee", "model", "manufacturer", "at", "status", "slow", "power"}
        assert result["slow"] and result["power"] is None
        assert entry["status"] == "joining"  # informacja w panelu nie zmienia obsługi dołączenia
        gateway.emit(Event("device_joined", device_info=device))
        assert service.status()["joining"][0]["status"] == "joining"
        listener.device_init_failure(Info(ieee=BULB_IEEE, node_desc=object()))
        assert service.status()["joining"][0]["status"] == "incomplete"
        service.joining[BULB_IEEE]["_t"] -= zb.JOIN_HISTORY_SEC + 1
        await service.reconcile()
        assert service.status()["joining"] == []
        assert not service.permit_open
        gateway.add(bulb_snapshot())
        gateway.emit(Event("device_fully_initialized", device_info=Info(
            ieee=BULB_IEEE, model="Bulb WS", pairing_status=Info(name="INITIALIZED"))))
        listener.device_init_failure(device)
        assert service.status()["joining"][0]["status"] == "ready"
        assert service.devices_overview()[0]["join_status"] == "ready"
    finally:
        await stop(task)


async def test_repeated_joins_become_slow_and_power_comes_from_device(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)

    def joining():
        return service.status()["joining"][0]

    try:
        listener = gateway.application_controller.radio_listeners[0]
        device = Info(ieee=BULB_IEEE, node_desc=None)
        gateway.emit(Event("device_joined", device_info=device))
        assert not joining()["slow"] and joining()["power"] is None
        service.joining[BULB_IEEE]["_since"] -= zb.JOIN_SLOW_SEC + 1
        # Pętla skojarzeń: każde kolejne zgłoszenie odnawia wpis „dołącza…”.
        gateway.emit(Event("device_joined", device_info=device))
        assert joining()["status"] == "joining" and joining()["slow"]
        # Device_annce: [tsn][nwk][ieee][flagi]
        listener.handle_message(device, 0, zb.ZDO_DEVICE_ANNCE, 0, 0, bytes(11) + b"\x8e")
        assert joining()["power"] == "Mains"
        listener.device_capability(BULB_IEEE, 0x80)
        assert joining()["power"] == "Battery"
        listener.device_capability(BULB_IEEE, 0x88)
        assert joining()["power"] is None   # odbiornik stale włączony, ale bez flagi zasilania z sieci
        # Node Descriptor ma pierwszeństwo przed ogłoszeniem.
        gateway.application_controller.devices = {BULB_IEEE: Info(node_desc=Info(mac_capability_flags=0x8E))}
        assert joining()["power"] == "Mains"
        gateway.emit(Event("raw_device_initialized", device_info=Info(ieee=BULB_IEEE, model="X", manufacturer="Y")))
        assert joining()["status"] == "interview" and joining()["slow"]
        gateway.emit(Event("device_fully_initialized", device_info=Info(
            ieee=BULB_IEEE, model="X", pairing_status=Info(name="INITIALIZED"))))
        assert joining()["status"] == "ready" and not joining()["slow"]
        gateway.emit(Event("device_joined", device_info=device))
        assert not joining()["slow"]   # nowe parowanie liczy czas od początku
    finally:
        await stop(task)


async def test_join_flow_and_ready_callback(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    ready = []

    async def on_ready(key, joined_now):
        ready.append((key, joined_now))

    service.on_ready = on_ready
    task = await started(service)
    await service.permit(60)
    assert gateway.application_controller.permits == [60] and service.permit_open
    assert 55 <= service.status()["permit_left"] <= 60
    gateway.emit(Event("device_joined", device_info=Info(ieee=BULB_IEEE)))
    assert service.status()["joining"][0]["status"] == "joining"
    gateway.add(bulb_snapshot())
    gateway.emit(Event("device_fully_initialized", new_join=True,
                       device_info=Info(ieee=BULB_IEEE, model="Bulb WS", manufacturer="Synthetic", pairing_status=Info(name="INITIALIZED"))))
    await asyncio.sleep(0.05)
    assert ready == [(zigbee_key(BULB_IEEE), True)]
    assert service.status()["joining"][0]["status"] == "ready"
    assert zigbee_key(BULB_IEEE) in core.nodes
    await service.permit(0)
    assert not service.permit_open
    await stop(task)


async def test_remove_device(data_dir):
    core, recorder = make_core()
    gateway = FakeGateway([plug_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    await service.remove(PLUG_KEY)
    assert gateway.removed == [PLUG_IEEE] and PLUG_KEY not in core.nodes
    assert '"state": -1' in recorder.last(PLUG_STATE)
    with pytest.raises(ZigbeeError):
        await service.remove(PLUG_KEY)
    await stop(task)


async def test_device_removed_unsubscribes_listeners(data_dir):
    """L6: po `device_removed` słuchacze klastrów i `zha_event` urządzenia są wypisani, nie tylko zapomniani."""
    core, _ = make_core()
    gateway = FakeGateway([plug_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    device = gateway.devices[PLUG_IEEE]
    service._watch(device)
    cluster = device.cluster(1, 6)
    assert any(cluster.listeners.values()) and device.__dict__["_listeners"]["zha_event"]
    gateway.emit(Event("device_removed", device_info=Info(ieee=PLUG_IEEE)))
    await asyncio.sleep(0.05)
    assert not any(cluster.listeners.values()) and not device.__dict__["_listeners"]["zha_event"]
    assert PLUG_IEEE not in service._cluster_unsubs
    await stop(task)


async def test_status_without_network_key(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([plug_snapshot(), contact_snapshot()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    status = service.status()
    assert status["network"] == {"channel": 15, "pan_id": "0x1a62", "extended_pan_id": "dd:dd:dd:dd:dd:dd:dd:dd",
                                 "coordinator_ieee": "00:11:22:33:44:55:66:00"}
    assert status["devices"] == 2
    assert "key" not in json.dumps(status)
    await stop(task)


async def test_energy_scan_and_channel_change(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    energy = await service.energy_scan()
    assert energy["best"][0] == 20 and len(energy["channels"]) == 16
    await service.change_channel(20)
    assert gateway.application_controller.moved_to == [20]
    assert (data_dir / "coordinator_backup.json").exists()
    with pytest.raises(ZigbeeError):
        await service.change_channel(10)
    await stop(task)


async def test_operations_need_running_network(tmp_path):
    core, _ = make_core()
    service = zb.ZigbeeService(SETTINGS, core, tmp_path, factory_for(FakeGateway([])))
    with pytest.raises(ZigbeeError, match="nie działa"):
        await service.permit(60)
    with pytest.raises(ZigbeeError):
        await service.device_command(PLUG_KEY, 1, 6, "On")


async def test_diagnostics_and_map(data_dir):
    core, _ = make_core()
    gateway = FakeGateway([plug_snapshot(), contact_snapshot()])
    gateway.application_controller.topology.neighbors = {
        "00:11:22:33:44:55:66:00": [Info(ieee=PLUG_IEEE, nwk=0x1A2B, device_type=Info(name="Router"),
                                         relationship=Info(name="Sibling"), rx_on_when_idle=Info(name="On"), lqi=210, depth=1)],
    }
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    dump = service.diagnostics(PLUG_KEY)
    assert dump["transport"] == "zigbee" and dump["matter_attributes"]["1/6/0"] is True
    data = service.map_data({PLUG_IEEE: {"label": "Gniazdko"}})
    assert data["zigbee_running"] and len(data["links"]) == 1
    nodes = {n["id"]: n for n in data["nodes"]}
    assert nodes["br"]["channel"] == 15 and nodes["z0011223344556604"]["kind"] == "sleepy"
    await stop(task)


# --- grupy: natywna grupa Zigbee obok świateł Matter ------------------------------------------------


def group_core():
    raw = {"devices": [{
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"ieee": BULB_IEEE, "endpoint": 1}, {"ieee": BULB2_IEEE, "endpoint": 1}, {"node_id": 4, "endpoint": 1}],
    }]}
    recorder = Recorder()
    return BridgeCore(parse_config(raw), recorder), recorder


class MatterSender:
    def __init__(self):
        self.sent = []

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None):
        self.sent.append((node_id, cluster_id, command_name, payload))


def matter_bulb():
    from test_light import bulb_node

    data = bulb_node()
    data["node_id"] = 4
    return data


async def test_mixed_group_uses_native_group_for_zigbee_members(data_dir):
    core, recorder = group_core()
    gateway = FakeGateway([bulb_snapshot(BULB_IEEE), bulb_snapshot(BULB2_IEEE)])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    matter = MatterSender()
    await core.matter_connected(matter, [matter_bulb()])
    task = await started(service)
    await service.sync_groups()
    groups = list(gateway.application_controller.groups.values())
    assert len(groups) == 1 and groups[0].name == "m2s:salon" and len(groups[0].members) == 2
    group = core.devices[0]
    assert await core.send_command(group, "Off")
    assert groups[0].calls == [(6, "off", {})]  # jedna ramka dla obu świateł Zigbee
    assert matter.sent == [(4, 6, "Off", None)]  # światło Matter osobno
    for ieee in (BULB_IEEE, BULB2_IEEE):
        assert gateway.devices[ieee].cluster(1, 6).calls == []
    assert await core.set_light(group, 40, 50)
    names = [name for _, name, _ in groups[0].calls]
    assert names == ["off", "move_to_color_temp", "move_to_level_with_on_off"]
    await stop(task)


async def test_member_out_of_range_is_retried_and_gets_own_commands(data_dir):
    core, _ = group_core()
    gateway = FakeGateway([bulb_snapshot(BULB_IEEE), bulb_snapshot(BULB2_IEEE)])
    gateway.devices[BULB2_IEEE].device.endpoints[1].group_fail = True
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    await service.sync_groups()
    group = list(gateway.application_controller.groups.values())[0]
    assert len(group.members) == 1 and service.status()["tx_failures"]
    assert await core.send_command(core.devices[0], "On")
    # jedno światło w grupie natywnej to za mało na ramkę grupową - oba dostają komendę osobno
    assert group.calls == []
    assert gateway.devices[BULB_IEEE].cluster(1, 6).calls == [("on", {})]
    gateway.devices[BULB2_IEEE].device.endpoints[1].group_fail = False
    await service.sync_groups()
    assert len(group.members) == 2
    await stop(task)


async def test_group_removed_from_config_removes_native_group(data_dir):
    core, _ = group_core()
    gateway = FakeGateway([bulb_snapshot(BULB_IEEE), bulb_snapshot(BULB2_IEEE)])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    await service.sync_groups()
    assert gateway.application_controller.groups
    core.set_devices([])
    await service.sync_groups()
    assert not gateway.application_controller.groups
    assert gateway.devices[BULB_IEEE].device.endpoints[1].groups == set()
    await stop(task)


def test_best_channels_prefers_quiet_then_standard():
    assert zb._best_channels({11: 50, 15: 10, 20: 10, 25: 200, 26: 5})[:3] == [26, 15, 20]


def test_jsonable_handles_library_types():
    class Enum8(int):
        name = "X"

    assert zb._jsonable(Enum8(3)) == 3
    assert zb._jsonable(b"\x01\x02") == "0102"
    assert zb._jsonable([1, "a", None]) == [1, "a", None]
    assert zb._jsonable(object()).startswith("<object")


# --- ustawienia w urządzeniu (device_settings.py) przez sieć Zigbee -----------------------------------

BULB_KEY = zigbee_key(BULB_IEEE)
BULB_DEVICE = {"name": "lampa_zb", "transport": "zigbee", "ieee": BULB_IEEE, "endpoint": 1, "type": "light_cct", "supla_channel": 0}


def bulb_with_settings():
    """Żarówka z ustawieniami w pamięci zigpy w surowej postaci ZCL (0xFF / 0xFFFF = poprzedni)."""
    snapshot = bulb_snapshot()
    clusters = snapshot["endpoints"]["1"]["in"]
    clusters["6"].update({"16387": 255})
    clusters["8"].update({"16384": 255, "17": 255, "16": 5})
    clusters["768"].update({"16400": 0xFFFF})
    return snapshot


async def bulb_service(data_dir, snapshot=None, devices=(BULB_DEVICE,)):
    core, _ = make_core(*devices)
    gateway = FakeGateway([snapshot or bulb_with_settings()])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    return core, gateway, service, task


async def test_zcl_previous_values_become_null_and_show_in_settings(data_dir):
    from m2s_bridge import device_settings as ds

    core, gateway, service, task = await bulb_service(data_dir)
    attributes = core.nodes[BULB_KEY]["attributes"]
    assert attributes["1/6/16387"] is None and attributes["1/8/16384"] is None
    assert attributes["1/8/17"] is None and attributes["1/768/16400"] is None and attributes["1/8/16"] == 5
    settings = core.settings_of(core.devices[0])
    assert {k: v["value"] for k, v in settings.items()} == {
        ds.STARTUP_ONOFF: "previous", ds.STARTUP_LEVEL: "previous", ds.STARTUP_TEMPERATURE: "previous",
        ds.ON_LEVEL: "previous", ds.ONOFF_TRANSITION: 0.5,
    }
    await stop(task)


async def test_zigbee_write_with_read_back(data_dir):
    from m2s_bridge import device_settings as ds

    core, gateway, service, task = await bulb_service(data_dir)
    level = gateway.devices[BULB_IEEE].cluster(1, 8)
    color = gateway.devices[BULB_IEEE].cluster(1, 0x300)
    [result] = await core.apply_setting(core.devices[0], ds.STARTUP_LEVEL, 50)
    assert level.calls[-1] == ("write_attributes", {0x4000: 127}) and level.reads[-1] == [0x4000]
    assert result["status"] == "ok" and "potwierdzone" in result["message"]
    [result] = await core.apply_setting(core.devices[0], ds.STARTUP_TEMPERATURE, "previous")
    assert color.calls[-1] == ("write_attributes", {0x4010: 0xFFFF}) and result["status"] == "ok"
    [result] = await core.apply_setting(core.devices[0], ds.STARTUP_TEMPERATURE, 0)
    assert color.calls[-1] == ("write_attributes", {0x4010: 454}) and result["value"] == 0
    await asyncio.sleep(0.1)  # publikacja z pamięci zigpy po zapisie nie cofa wartości
    assert core.settings_of(core.devices[0])[ds.STARTUP_LEVEL]["value"] == 50
    await stop(task)


async def test_zigbee_write_refused_or_unsupported(data_dir):
    from m2s_bridge import device_settings as ds

    core, gateway, service, task = await bulb_service(data_dir)
    level = gateway.devices[BULB_IEEE].cluster(1, 8)
    level.write_status[0x0010] = "INVALID_VALUE"
    [result] = await core.apply_setting(core.devices[0], ds.ONOFF_TRANSITION, 1)
    assert result["status"] == "failed" and "INVALID_VALUE" in result["message"]
    assert service.status()["tx_failures"][0]["what"].endswith("zapis 1/8/16")
    level.unsupported.add(0x0011)
    [result] = await core.apply_setting(core.devices[0], ds.ON_LEVEL, 30)
    assert result["status"] == "failed" and "nie ma tego ustawienia" in result["message"]
    await stop(task)


async def test_zigbee_read_settings_discovers_and_drops(data_dir):
    from m2s_bridge import device_settings as ds

    core, gateway, service, task = await bulb_service(data_dir, bulb_snapshot())  # bez ustawień w pamięci
    assert ds.STARTUP_ONOFF not in core.settings_of(core.devices[0])
    gateway.devices[BULB_IEEE].cluster(1, 6).device[0x4003] = 1
    gateway.devices[BULB_IEEE].cluster(1, 8).device.update({0x0010: 10, 0x0011: 0xFF})
    [result] = await core.read_settings(core.devices[0])
    assert result["status"] == "ok" and "włączona" in result["message"]
    await asyncio.sleep(0.1)
    settings = core.settings_of(core.devices[0])
    assert settings[ds.STARTUP_ONOFF]["value"] == "on" and settings[ds.ONOFF_TRANSITION]["value"] == 1.0
    assert settings[ds.ON_LEVEL]["value"] == "previous"
    assert ds.STARTUP_LEVEL not in settings and ds.STARTUP_TEMPERATURE not in settings  # urządzenie ich nie ma
    await stop(task)


async def test_zigbee_read_without_answer_stops_quickly(data_dir):
    core, gateway, service, task = await bulb_service(data_dir)
    gateway.devices[BULB_IEEE].cluster(1, 6).read_fail = TimeoutError()
    [result] = await core.read_settings(core.devices[0])
    assert result["status"] == "failed" and "brak odpowiedzi" in result["message"]
    assert gateway.devices[BULB_IEEE].cluster(1, 8).reads == []  # po pierwszym braku odpowiedzi koniec pytań
    await stop(task)


async def test_zigbee_group_fan_out_reports_each_bulb(data_dir):
    from m2s_bridge import device_settings as ds

    second = bulb_with_settings()
    second["ieee"] = BULB2_IEEE
    core, _ = make_core({
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"ieee": BULB_IEEE, "endpoint": 1}, {"ieee": BULB2_IEEE, "endpoint": 1}],
    })
    gateway = FakeGateway([bulb_with_settings(), second])
    service = zb.ZigbeeService(SETTINGS, core, data_dir, factory_for(gateway))
    task = await started(service)
    gateway.devices[BULB2_IEEE].cluster(1, 6).fail = TimeoutError()
    results = await core.apply_setting(core.devices[0], ds.STARTUP_ONOFF, "on")
    assert sorted(r["status"] for r in results) == ["failed", "ok"]
    assert any("brak odpowiedzi" in r["message"] for r in results)
    assert core.settings_of(core.devices[0])[ds.STARTUP_ONOFF] == {"value": "mixed", "count": 2}
    await stop(task)


async def test_device_info_and_reconfigure(data_dir):
    core, gateway, service, task = await bulb_service(data_dir)
    info = service.device_info(BULB_KEY)
    assert info["nwk"] == "0x2b3c" and info["lqi"] == 180 and info["rssi"] == -60
    assert info["power_source"] == "Mains" and info["logical_type"] == "Router"
    assert info["endpoints"][0]["endpoint"] == 1 and "0x0006" in info["endpoints"][0]["in"]
    assert service.device_info(zigbee_key("00:11:22:33:44:55:66:99")) is None
    await service.reconfigure(BULB_KEY)
    assert gateway.reinterviewed == [BULB_IEEE] and service.status()["busy"] is None
    service._busy = "skan zakłóceń"
    with pytest.raises(ZigbeeError, match="trwa inna operacja"):
        await service.reconfigure(BULB_KEY)
    await stop(task)


def test_discovery_uses_only_valid_backup_addresses():
    backup = dict(BACKUP, devices=[{"ieee_address": address} for address in (
        "0" * 16, "F" * 16, BACKUP["coordinator_ieee"], None, "non-hex", "0011223344556601", "0011223344556601",
    )])
    assert zb._discovery_targets(backup, None) == ["0011223344556601"]
    assert zb._discovery_targets(backup, {"0011223344556602": "Router"}) == []


async def test_takeover_discovers_unknown_devices_once(tmp_path, monkeypatch):
    core, _ = make_core()
    gateway = FakeGateway([])
    requests = []
    order = [PLUG_IEEE, BULB_IEEE, BULB2_IEEE, CONTACT_IEEE]
    addresses = [addr.replace(":", "") for addr in order]
    backup = dict(BACKUP, devices=[{"ieee_address": addr} for addr in addresses])

    async def restore(*args):
        assert not requests

    async def ask(app, ieee):
        requests.append(ieee)
        assert not app.permits
        if ieee == BULB_IEEE:
            gateway.add(plug_snapshot())  # gniazdko zgłosiło się samo w trakcie wykrywania
            raise TimeoutError

    monkeypatch.setattr(zb, "_request_nwk", ask)
    monkeypatch.setattr(zb, "DISCOVERY_START_SEC", 0.01)
    monkeypatch.setattr(zb, "DISCOVERY_INTERVAL_SEC", 0.01)
    service = zb.ZigbeeService(SETTINGS, core, tmp_path, factory_for(gateway), restore)
    await service.setup_takeover(backup, devices={
        addresses[0]: "EndDevice", addresses[1]: "Router", addresses[3]: "EndDevice",
    })
    assert "discover" not in service.status()["setup"]
    task = await started(service)
    try:
        async with asyncio.timeout(2):
            while len(requests) < 2:
                await asyncio.sleep(0.01)
        assert requests == [BULB_IEEE, CONTACT_IEEE]
        assert "discover" not in service.setup_choice()
        assert not gateway.application_controller.permits
    finally:
        await stop(task)

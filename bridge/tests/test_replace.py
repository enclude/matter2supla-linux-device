# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zamiana urządzenia pod kanałem, odłączanie, światło -> grupa i rozpoznanie po odcisku certyfikatu (DAC)."""

import base64
import json
from pathlib import Path

import pytest
import yaml

from m2s_bridge import identity
from m2s_bridge import manager as manager_module
from m2s_bridge.config import ConfigError, load_config, parse_config, save_config
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.matter_client import MatterError
from m2s_bridge.replace import ReplaceError, Slot, match
from m2s_bridge.supla_config import LOCK_FILE_NAME, check_lock

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeMqtt
from test_relay_cover import relay_node

FIXTURES = Path(__file__).parent / "fixtures"
CERT_A = bytes(range(200))  # dwa różne „certyfikaty” DER (wystarczy długość >= 64 B)
CERT_B = bytes(reversed(range(200)))


def fixture_node(name: str, node_id: int) -> dict:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["data"]["node"]
    data["node_id"] = node_id
    data["available"] = True
    return data


def plug_with_meter(node_id: int) -> dict:
    return fixture_node("ikea-grillplats-plug.json", node_id)


def cct(node_id: int) -> dict:
    node = fixture_node("ikea-kajplats-e27-ws.json", node_id)
    node["attributes"].update({"1/6/0": True, "1/8/0": 200, "1/768/7": 300})
    return node


def rgb(node_id: int) -> dict:
    return fixture_node("ikea-kajplats-e27-cws.json", node_id)


class IdClient:
    """Atrapa kontrolera: odpowiada na CertificateChainRequest certyfikatem węzła, zapisuje polecenia."""

    def __init__(self, certs: dict[int, bytes] | None = None):
        self.certs = dict(certs or {})
        self.fail: set[int] = set()
        self.calls: list = []
        self.result = None

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None):
        self.calls.append(("device_command", node_id, cluster_id, command_name, payload))
        if cluster_id == identity.OPERATIONAL_CREDENTIALS_CLUSTER:
            if node_id in self.fail or node_id not in self.certs:
                raise MatterError(1, "UNSUPPORTED_COMMAND")
            return {"certificate": base64.b64encode(self.certs[node_id]).decode()}
        return None

    async def command(self, name, timeout=None, **args):
        self.calls.append((name, args))
        return self.result


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml"


@pytest.fixture(autouse=True)
def fast_identity(monkeypatch):
    monkeypatch.setattr(manager_module, "IDENTITY_RETRY_SEC", 0)


async def make(paths, *nodes, devices=None, certs=None, **raw) -> Manager:
    config = parse_config({"devices": devices or [], **raw})
    if devices:
        save_config(config, paths[0])
    manager = Manager(config, paths[0], paths[1], "svr.example.org", "user@example.org")
    manager.mqtt = FakeMqtt()
    client = IdClient(certs)
    manager.matter_client = client
    await manager.core.matter_connected(client, list(nodes))
    await manager.auto_add()
    return manager


def lock_ok(manager: Manager, paths) -> None:
    """Plik blokady kanałów zgadza się z bieżącą konfiguracją (trwałość kanałów SUPLA)."""
    lock = json.loads((paths[1].parent / LOCK_FILE_NAME).read_text(encoding="utf-8"))["channels"]
    check_lock(manager.config, lock)
    assert manager.supla_error is None, manager.supla_error


def by_channel(manager: Manager) -> dict[int, tuple]:
    return {d.supla_channel: (d.type, d.node_id, d.endpoint, d.detached, d.former_node_id) for d in manager.config.devices}


def supla_channels(paths) -> list[dict]:
    return yaml.safe_load(paths[1].read_text(encoding="utf-8"))["channels"]


# --- dopasowanie (czyste funkcje) ------------------------------------------------


def test_match_prefers_same_endpoint_then_any():
    result = match([Slot("onoff", 2)], [Slot("onoff", 1), Slot("onoff", 2)])
    assert result.mapping == {Slot("onoff", 2): Slot("onoff", 2)} and result.unused == (Slot("onoff", 1),)
    result = match([Slot("onoff", 5)], [Slot("onoff", 1)])
    assert result.mapping == {Slot("onoff", 5): Slot("onoff", 1)}


def test_match_rejects_other_kind_but_meter_is_optional():
    with pytest.raises(ReplaceError, match="światło z regulacją bieli"):
        match([Slot("light_cct", 1)], [Slot("onoff", 1)])
    with pytest.raises(ReplaceError):
        match([Slot("light_rgb", 1)], [Slot("light_cct", 1)])  # RGB za biel: inny typ kanału SUPLA
    result = match([Slot("onoff", 1), Slot("meter", 2)], [Slot("onoff", 1)])
    assert result.missing == (Slot("meter", 2),)


def test_match_relay_cover_needs_two_relays():
    target = Slot("cover_relays", 1, 2)
    assert match([target], [Slot("onoff", 3), Slot("onoff", 4)]).mapping == {target: Slot("cover_relays", 3, 4)}
    with pytest.raises(ReplaceError, match="dwóch"):
        match([target], [Slot("onoff", 1)])


# --- konfiguracja ----------------------------------------------------------------


def test_former_node_round_trip_and_validation(tmp_path):
    raw = {"devices": [{"name": "a", "type": "onoff", "supla_channel": 0, "detached": True, "former_node_id": 7, "former_endpoint": 1}]}
    config = parse_config(raw)
    assert (config.devices[0].former_node_id, config.devices[0].former_endpoint) == (7, 1)
    save_config(config, tmp_path / "d.yaml")
    assert load_config(tmp_path / "d.yaml") == config
    with pytest.raises(ConfigError, match="former_node_id"):
        parse_config({"devices": [{"name": "a", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0, "former_node_id": 7}]})
    with pytest.raises(ConfigError, match="former_node_id"):
        parse_config({"devices": [{"name": "w", "type": "virtual_switch", "supla_channel": 0, "detached": True, "former_node_id": 7}]})


# --- odłączanie --------------------------------------------------------------------


async def test_detach_keeps_channels_offline_and_blocks_auto_add(paths):
    manager = await make(paths, plug_with_meter(2))
    assert by_channel(manager) == {0: ("onoff", 2, 1, False, None), 1: ("meter", 2, 2, False, None)}
    message = await manager.detach("grillplats_plug_2")
    assert "odłączony" in message
    assert by_channel(manager) == {0: ("onoff", 0, 0, True, 2), 1: ("meter", 0, 0, True, 2)}
    # nazwy zostają przy kanałach, a automat nie zakłada odłączonemu urządzeniu nowych kanałów
    assert [d.caption for d in manager.config.devices] == ["GRILLPLATS Plug", "GRILLPLATS Plug - licznik"]
    assert await manager.auto_add() == [] and len(manager.config.devices) == 2
    assert {(2, 1), (2, 2)} <= set(manager.config.no_channel)
    lock_ok(manager, paths)
    assert [c["type"] for c in supla_channels(paths)] == ["CustomRelay", "MatterMeter"]
    view = manager.snapshot()["devices"]
    assert [v["state"] for v in view] == ["free", "free"] and view[0]["former_node_id"] == "2"
    with pytest.raises(ManagerError, match="wolny kanał"):
        await manager.device_command("grillplats_plug_2", "on")
    await manager.set_caption("grillplats_plug_2", "Lampa")  # nazwa należy do kanału, także odłączonego
    assert manager.config.devices[0].caption == "Lampa"
    assert load_config(paths[0]).devices == manager.config.devices


async def test_detach_takes_light_out_of_groups(paths):
    manager = await make(paths, cct(3), cct(4))
    await manager.create_group("Salon", [(3, 1), (4, 1)])
    message = await manager.detach("kajplats_e27_ws_globe_1521lm_3")
    assert "wyszło z grup (1)" in message
    group = manager.groups()[0]
    assert group.members == ((4, 1),)
    lock_ok(manager, paths)


async def test_detach_with_remove_from_controller(paths):
    manager = await make(paths, make_node(5, on=True), certs={5: CERT_A})
    manager.fingerprints.set(5, identity.fingerprint_of(CERT_A))
    message = await manager.detach("grillplats_5", remove=True)
    assert ("remove_node", {"node_id": 5}) in manager.matter_client.calls
    assert "usunięte z kontrolera" in message
    assert 5 not in manager.core.nodes and all(n != 5 for n, _ in manager.config.no_channel)
    # odcisk zostaje: kanał odłączony nadal może wrócić do tego samego urządzenia po ponownym parowaniu
    assert manager.fingerprints.has(5)
    lock_ok(manager, paths)


async def test_detach_rejects_groups_virtual_and_unknown(paths):
    manager = await make(paths, cct(3))
    group = await manager.create_group("Salon", [(3, 1)])
    virtual, _ = await manager.create_virtual("virtual_switch")
    for name in (group.name, virtual.name, "nie_ma"):
        with pytest.raises(ManagerError):
            await manager.detach(name)


async def test_remove_node_refuses_node_in_use(paths):
    manager = await make(paths, make_node(5))
    with pytest.raises(ManagerError, match="odłącz"):
        await manager.remove_node(5)
    manager.matter_client.calls.clear()
    await manager.detach("grillplats_5")
    await manager.remove_node(5)
    assert manager.matter_client.calls == [("remove_node", {"node_id": 5})]


# --- zamiana ---------------------------------------------------------------------


async def test_replace_live_plug_meter_follows_and_old_node_becomes_spare(paths):
    manager = await make(paths, plug_with_meter(2))
    await manager.core.handle_event("node_added", plug_with_meter(9))
    # nowy węzeł jako zapasowy (bez kanału), jak po parowaniu z wyborem „bez kanału”
    await manager._apply(list(manager.config.devices), [(9, 1), (9, 2)])
    options = {o["node_id"]: o for o in manager.snapshot()["devices"][0]["replace_options"]}
    assert options["9"]["ok"] is True
    message = await manager.replace_device("grillplats_plug_2", 9)
    assert "przejął kanały węzła 2" in message
    assert by_channel(manager) == {0: ("onoff", 9, 1, False, None), 1: ("meter", 9, 2, False, None)}
    assert manager.config.devices[1].caption == "GRILLPLATS Plug - licznik"
    # stare urządzenie jest zapasowe: bez kanału, ale nadal w kontrolerze
    assert {(2, 1), (2, 2)} <= set(manager.config.no_channel) and (9, 1) not in manager.config.no_channel
    assert await manager.auto_add() == []
    lock_ok(manager, paths)
    topics = [c.get("source", {}).get("state_topic") for c in supla_channels(paths)]
    assert topics == ["m2s/9/1/onoff/state", "m2s/9/2/meter/state"]


async def test_replace_with_meterless_plug_detaches_meter_then_meter_returns(paths):
    manager = await make(paths, plug_with_meter(2))
    await manager.core.handle_event("node_added", make_node(5, on=False))
    await manager._apply(list(manager.config.devices), [(5, 1)])
    message = await manager.replace_device("grillplats_plug_2", 5)
    assert "licznika zostaje odłączony" in message
    # licznik czeka odłączony przy nowym węźle - pójdzie razem z nim przy następnej zamianie
    assert by_channel(manager) == {0: ("onoff", 5, 1, False, None), 1: ("meter", 0, 0, True, 5)}
    lock_ok(manager, paths)
    await manager.core.handle_event("node_added", plug_with_meter(9))
    await manager._apply(list(manager.config.devices), list(manager.config.no_channel) + [(9, 1), (9, 2)])
    await manager.replace_device("grillplats_plug_2_meter", 9)  # z wiersza licznika: zamiana całego urządzenia
    assert by_channel(manager) == {0: ("onoff", 9, 1, False, None), 1: ("meter", 9, 2, False, None)}
    lock_ok(manager, paths)


async def test_incompatible_replace_is_rejected_without_changes(paths):
    manager = await make(paths, make_node(2, on=True))
    await manager.core.handle_event("node_added", cct(3))
    await manager._apply(list(manager.config.devices), [(3, 1)])
    before = manager.config
    with pytest.raises(ManagerError, match="przekaźnik / gniazdko.*Nic nie zmieniono"):
        await manager.replace_device("grillplats_2", 3)
    assert manager.config == before
    option = manager.snapshot()["devices"][0]["replace_options"][0]
    assert option["node_id"] == "3" and option["ok"] is False and "typu kanału" in option["reason"]
    # urządzenie z kanałem nie może zastąpić innego
    await manager.add_device(3, 1)
    with pytest.raises(ManagerError, match="ma już kanał"):
        await manager.replace_device("grillplats_2", 3)
    lock_ok(manager, paths)


async def test_reattach_detached_device_and_light_group_place(paths):
    manager = await make(paths, cct(3), cct(4))
    await manager.create_group("Salon", [(3, 1), (4, 1)])
    await manager.detach("kajplats_e27_ws_globe_1521lm_3")
    option = [o for o in manager.snapshot()["devices"][0]["replace_options"] if o["node_id"] == "3"][0]
    assert option["same"] and option["ok"]
    message = await manager.replace_device("kajplats_e27_ws_globe_1521lm_3", 3)
    assert "podłączony ponownie" in message
    assert by_channel(manager)[0] == ("light_cct", 3, 1, False, None)
    assert (3, 1) not in manager.config.no_channel
    lock_ok(manager, paths)


async def test_replace_moves_group_membership_and_own_channel(paths):
    manager = await make(paths, cct(3), cct(4))
    await manager.create_group("Salon", [(3, 1), (4, 1)])
    await manager.core.handle_event("node_added", cct(7))
    await manager._apply(list(manager.config.devices), list(manager.config.no_channel) + [(7, 1)])
    await manager.replace_device("kajplats_e27_ws_globe_1521lm_3", 7)
    assert by_channel(manager)[0][:3] == ("light_cct", 7, 1)
    assert manager.groups()[0].members == ((7, 1), (4, 1))
    lock_ok(manager, paths)


async def test_replace_white_light_in_dimmer_group(paths):
    manager = await make(paths, cct(3))
    await manager.create_group("Jasność", [(3, 1)], "light_dimmer_group")
    await manager.core.handle_event("node_added", cct(7))
    await manager._apply(list(manager.config.devices), list(manager.config.no_channel) + [(7, 1)])
    await manager.replace_device("kajplats_e27_ws_globe_1521lm_3", 7)
    assert by_channel(manager)[0][:3] == ("light_cct", 7, 1)
    assert manager.groups()[0].members == ((7, 1),)
    lock_ok(manager, paths)


def test_replace_light_without_own_channel_respects_all_previous_groups():
    from m2s_bridge.replace import match_group_lights

    rgb = Slot("light_rgb", 2)
    white = Slot("light_cct", 1)
    result = match([], [rgb, white])
    groups = [(2, "light_dimmer_group"), (1, "light_group"), (1, "light_rgb_group")]
    assert match_group_lights(result, groups) == {1: rgb, 2: white}
    with pytest.raises(ReplaceError):
        match_group_lights(match([], [white]), groups)


async def test_replace_relay_cover(paths):
    manager = await make(paths, relay_node(4), auto_add=False)
    await manager.add_device(4, 1, "cover_relays", 2)
    await manager.core.handle_event("node_added", relay_node(8, relays=3))
    await manager.replace_device(manager.config.devices[0].name, 8)
    dev = manager.config.devices[0]
    assert (dev.node_id, dev.endpoint, dev.endpoint_down) == (8, 1, 2)
    assert (8, 3) in manager.config.no_channel  # trzeci przekaźnik nowego urządzenia bez kanału
    lock_ok(manager, paths)


async def test_replace_sensor_only_with_same_sensor(paths):
    manager = await make(paths, fixture_node("ikea-timmerflotte-climate.json", 3))
    kinds = [d.type for d in manager.config.devices]
    await manager.core.handle_event("node_added", fixture_node("ikea-klippbok-leak.json", 8))
    await manager._apply(list(manager.config.devices), list(manager.config.no_channel) + [(8, 1)])
    with pytest.raises(ManagerError, match="czujnik"):
        await manager.replace_device(manager.config.devices[0].name, 8)
    await manager.core.handle_event("node_added", fixture_node("ikea-timmerflotte-climate.json", 9))
    await manager._apply(list(manager.config.devices), list(manager.config.no_channel) + [(9, 1)])
    await manager.replace_device(manager.config.devices[0].name, 9)
    assert [d.type for d in manager.config.devices] == kinds and {d.node_id for d in manager.config.devices} == {9}
    lock_ok(manager, paths)


async def test_replace_detached_channel_without_former_node(paths):
    devices = [{"name": "stare", "type": "onoff", "supla_channel": 0, "detached": True, "caption": "Lampa"}]
    manager = await make(paths, make_node(6), devices=devices, auto_add=False)
    await manager.replace_device("stare", 6)
    assert by_channel(manager)[0] == ("onoff", 6, 1, False, None)
    assert manager.config.devices[0].caption == "Lampa"


async def test_replace_rejects_group_and_virtual(paths):
    manager = await make(paths, cct(3))
    group = await manager.create_group("Salon", [(3, 1)])
    virtual, _ = await manager.create_virtual("virtual_switch")
    for name in (group.name, virtual.name):
        with pytest.raises(ManagerError, match="tylko urządzenie Matter"):
            await manager.replace_device(name, 3)


# --- światło -> grupa ----------------------------------------------------------------


async def test_light_channel_becomes_group_on_same_channel(paths):
    manager = await make(paths, cct(3), rgb(5))
    before = [c["type"] for c in supla_channels(paths)]
    with pytest.raises(ManagerError, match="osobną grupę"):
        await manager.convert_to_group("kajplats_e27_ws_globe_1521lm_3")
    # Konwersja na tym samym numerze pozostaje dostępna dla dawnych kanałów bez podurządzeń.
    path = paths[1].parent / LOCK_FILE_NAME
    lock = json.loads(path.read_text())
    lock.pop("subdevices")
    for entry in lock["channels"].values():
        entry.pop("subdevice_id")
        entry.pop("identify", None)
    path.write_text(json.dumps(lock))
    group = await manager.convert_to_group("kajplats_e27_ws_globe_1521lm_3")
    assert (group.type, group.supla_channel, group.members) == ("light_group", 0, ((3, 1),))
    rgb_group = await manager.convert_to_group(manager.config.devices[1].name)
    assert (rgb_group.type, rgb_group.supla_channel) == ("light_rgb_group", 1)
    assert [c["type"] for c in supla_channels(paths)] == before == ["MatterLight", "MatterRgbLight"]
    assert supla_channels(paths)[0]["state_topic"] == "m2s/group/kajplats_e27_ws_globe_1521lm_3/state"
    assert await manager.auto_add() == []  # światło jest w grupie - nie dostaje osobnego kanału
    lock_ok(manager, paths)
    with pytest.raises(ManagerError, match="pojedynczego światła"):
        await manager.convert_to_group(group.name)


async def test_plug_cannot_become_group(paths):
    manager = await make(paths, make_node(2))
    with pytest.raises(ManagerError, match="pojedynczego światła"):
        await manager.convert_to_group("grillplats_2")


# --- parowanie w trybie zamiany ------------------------------------------------------


async def pair(manager, node, target="channel", name=""):
    manager.matter_client.result = node
    manager.start_commission("MT:ABC", False, target, name)
    await manager.core.handle_event("node_added", node)
    await manager.auto_add()  # w trakcie parowania nowe kanały nie powstają
    await manager._commission_task
    return manager.commission_state


async def test_pairing_with_replace_target(paths):
    manager = await make(paths, make_node(2, on=True))
    await manager.detach("grillplats_2")
    state = await pair(manager, make_node(7), "replace:grillplats_2", name="ignorowana")
    assert state["error"] is None and "przejął kanały węzła 2" in state["message"]
    assert by_channel(manager) == {0: ("onoff", 7, 1, False, None)}
    lock_ok(manager, paths)


async def test_pairing_with_incompatible_replace_target_leaves_node_without_channel(paths):
    manager = await make(paths, make_node(2, on=True))
    state = await pair(manager, cct(7), "replace:grillplats_2")
    assert "nie udało się go przypisać" in state["error"] and "bez kanału" in state["error"]
    assert by_channel(manager) == {0: ("onoff", 2, 1, False, None)}
    assert (7, 1) in manager.config.no_channel
    lock_ok(manager, paths)


async def test_pairing_target_must_be_matter_channel(paths):
    manager = await make(paths, cct(3))
    virtual, _ = await manager.create_virtual("virtual_switch")
    with pytest.raises(ManagerError):
        manager.start_commission("MT:ABC", False, "replace:" + virtual.name)
    with pytest.raises(ManagerError):
        manager.start_commission("MT:ABC", False, "replace:nie_ma")


# --- rozpoznanie po odcisku certyfikatu ----------------------------------------------


def test_certificate_from_response():
    encoded = base64.b64encode(CERT_A).decode()
    assert identity.certificate_from_response({"certificate": encoded}) == CERT_A
    assert identity.certificate_from_response({"0": encoded}) == CERT_A  # zapis po numerach pól
    assert identity.certificate_from_response({"certificate": base64.b64encode(b"krotki").decode()}) is None
    assert identity.certificate_from_response({"certificate": "!!nie base64"}) is None
    assert identity.certificate_from_response(None) is None
    assert identity.fingerprint_of(CERT_A) == identity.fingerprint_of(bytes(CERT_A))
    assert len(identity.fingerprint_of(CERT_A)) == 16


async def test_fetch_uses_certificate_chain_request():
    client = IdClient({4: CERT_A})
    assert await identity.fetch_fingerprint(client, 4) == identity.fingerprint_of(CERT_A)
    assert client.calls == [("device_command", 4, 62, "certificateChainRequest", {"certificateType": 1})]
    assert await identity.fetch_fingerprint(client, 5) is None  # błąd kontrolera = brak odcisku


def test_store_persists_and_survives_corrupt_file(tmp_path):
    path = tmp_path / identity.FILE_NAME
    store = identity.FingerprintStore(path)
    store.set(2, identity.fingerprint_of(CERT_A))
    store.set(9, identity.fingerprint_of(CERT_A))
    store.set(5, identity.fingerprint_of(CERT_B))
    assert identity.FingerprintStore(path).same_device(9) == [2]
    assert CERT_A.hex() not in path.read_text()  # tylko odcisk, nigdy certyfikat
    path.write_text("{zepsuty")
    broken = identity.FingerprintStore(path)
    assert broken.nodes() == {} and broken.error


async def test_collector_reads_fingerprints_of_existing_devices(paths):
    manager = await make(paths, make_node(2), make_node(3), certs={2: CERT_A})
    await manager.collect_fingerprints_once()
    assert manager.fingerprints.get(2) == identity.fingerprint_of(CERT_A)
    assert not manager.fingerprints.has(3)  # błąd odczytu: następna próba później
    calls = len(manager.matter_client.calls)
    await manager.collect_fingerprints_once()
    assert len(manager.matter_client.calls) == calls  # ani 2 (znany), ani 3 (czeka na ponowienie)
    assert json.loads((paths[0].parent / identity.FILE_NAME).read_text())["nodes"] == {"2": identity.fingerprint_of(CERT_A)}
    assert manager.snapshot()["devices"][0]["fingerprint"] is True


async def test_repaired_device_takes_over_channels_names_and_groups(paths):
    manager = await make(paths, plug_with_meter(2), cct(3), cct(4), certs={2: CERT_A, 3: CERT_B})
    await manager.create_group("Salon", [(3, 1), (4, 1)])
    await manager.set_caption("grillplats_plug_2", "Lampa salon")
    await manager.collect_fingerprints_once()
    channels = len(manager.config.devices)
    # reset fabryczny i ponowne parowanie poza panelem: nowy numer węzła, ten sam certyfikat
    manager.core.nodes[2]["available"] = False
    manager.matter_client.certs[12] = CERT_A
    await manager.core.handle_event("node_added", plug_with_meter(12))
    assert await manager.auto_add() == []  # najpierw rozpoznanie
    await asyncio_settle(manager)
    assert len(manager.config.devices) == channels
    assert by_channel(manager)[0] == ("onoff", 12, 1, False, None)
    assert by_channel(manager)[1] == ("meter", 12, 2, False, None)
    assert manager.config.devices[0].caption == "Lampa salon"
    assert "było już sparowane jako węzeł 2" in manager.identity_message
    assert not manager.fingerprints.has(2) and manager.fingerprints.has(12)
    assert ("remove_node", {"node_id": 2}) in manager.matter_client.calls  # stary węzeł nie wróci
    lock_ok(manager, paths)
    # żarówka z grupy: to samo przez parowanie w panelu, wybór grupy i nazwy jest pomijany
    manager.matter_client.certs[13] = CERT_B
    state = await pair(manager, cct(13), "none", name="Inna nazwa")
    assert state["error"] is None and "było już sparowane jako węzeł 3" in state["message"]
    assert manager.groups()[0].members == ((13, 1), (4, 1))
    assert by_channel(manager)[2][:3] == ("light_cct", 13, 1)
    assert (13, 1) not in manager.config.no_channel
    lock_ok(manager, paths)


async def test_repaired_device_returns_to_detached_channels(paths):
    manager = await make(paths, make_node(2, on=True), certs={2: CERT_A})
    await manager.collect_fingerprints_once()
    await manager.detach("grillplats_2", remove=True)
    manager.matter_client.certs[8] = CERT_A
    await manager.core.handle_event("node_added", make_node(8))
    await manager.auto_add()
    await asyncio_settle(manager)
    assert by_channel(manager) == {0: ("onoff", 8, 1, False, None)}
    lock_ok(manager, paths)


async def test_unreadable_fingerprint_falls_back_to_new_channels(paths):
    manager = await make(paths, make_node(2, on=True), certs={2: CERT_A})
    await manager.collect_fingerprints_once()
    await manager.core.handle_event("node_added", make_node(8))  # certyfikatu nie da się odczytać
    await manager.auto_add()
    await asyncio_settle(manager)
    assert by_channel(manager) == {0: ("onoff", 2, 1, False, None), 1: ("onoff", 8, 1, False, None)}
    assert 8 in manager._identity_checked
    lock_ok(manager, paths)


async def test_other_device_is_not_taken_over(paths):
    manager = await make(paths, make_node(2, on=True), certs={2: CERT_A, 8: CERT_B})
    await manager.collect_fingerprints_once()
    await manager.core.handle_event("node_added", make_node(8))
    await manager.auto_add()
    await asyncio_settle(manager)
    assert by_channel(manager) == {0: ("onoff", 2, 1, False, None), 1: ("onoff", 8, 1, False, None)}


async def test_takeover_of_incompatible_device_leaves_it_without_channel(paths):
    # ten sam certyfikat, ale inny rodzaj funkcji (np. inny firmware) - bez zgadywania, bez nowych kanałów
    manager = await make(paths, make_node(2, on=True), certs={2: CERT_A})
    await manager.collect_fingerprints_once()
    manager.matter_client.certs[8] = CERT_A
    await manager.core.handle_event("node_added", cct(8))
    await manager.auto_add()
    await asyncio_settle(manager)
    assert by_channel(manager) == {0: ("onoff", 2, 1, False, None)}
    assert (8, 1) in manager.config.no_channel
    assert "nie przejęło jego kanałów" in manager.identity_message
    lock_ok(manager, paths)


async def test_web_endpoints(paths):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.web import create_app

    manager = await make(paths, cct(3), make_node(5))
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    response = await client.post("/api/devices/grillplats_5/replace", json={"node_id": 3})
    assert response.status == 400 and "ma już kanał" in (await response.json())["error"]
    response = await client.post("/api/devices/kajplats_e27_ws_globe_1521lm_3/to-group", json={})
    assert response.status == 400 and "osobną grupę" in (await response.json())["error"]
    response = await client.post("/api/devices/grillplats_5/detach", json={"remove": False})
    assert response.status == 200 and "odłączony" in (await response.json())["message"]
    response = await client.post("/api/devices/grillplats_5/replace", json={"node_id": 5})
    assert response.status == 200 and "ponownie" in (await response.json())["message"]
    assert (await client.post("/api/nodes/5/remove", json={})).status == 400  # w użyciu
    state = await (await client.get("/api/state")).json()
    assert state["devices"][1]["can_detach"] is True and state["devices"][0]["type"] == "light_cct"
    await client.close()
    lock_ok(manager, paths)


async def asyncio_settle(manager: Manager) -> None:
    """Czeka na zadania w tle łącznika (rozpoznanie nowego węzła, usunięcie starego)."""
    import asyncio

    for _ in range(50):
        if not manager._tasks:
            return
        await asyncio.gather(*list(manager._tasks), return_exceptions=True)

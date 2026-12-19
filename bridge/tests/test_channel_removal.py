# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Usuwanie kanałów SUPLA: z SUPLA Cloud (raport konfliktu od supla-device) i z panelu."""

import json
import os
import time

import pytest
import yaml

from m2s_bridge.config import load_config, parse_config
from m2s_bridge.manager import Manager, ManagerError
from m2s_bridge.supla_config import load_lock
from m2s_bridge.supla_status import REPORT_FILE_NAME, STATUS_FILE_NAME

LIGHT = {"0/29/0": [{"0": 268}], "1/6/0": True, "1/8/0": 100, "1/768/7": 300}


def devices():
    return [
        {"name": "plug", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0},
        {"name": "plug_meter", "node_id": 2, "endpoint": 2, "type": "meter", "supla_channel": 1,
         "measurements": ["voltage", "power"]},
        {"name": "grupa_1", "type": "light_group", "supla_channel": 2, "caption": "Salon",
         "members": [{"node_id": 3, "endpoint": 1}, {"node_id": 4, "endpoint": 1}]},
        {"name": "wirtualny_1", "type": "virtual_switch", "supla_channel": 3, "caption": "Tryb"},
        {"name": "odlaczony", "type": "onoff", "supla_channel": 4, "detached": True,
         "former_node_id": 9, "former_endpoint": 1},
        {"name": "roleta", "node_id": 5, "endpoint": 1, "endpoint_down": 2, "type": "cover_relays", "supla_channel": 5},
        {"name": "ruch", "node_id": 6, "endpoint": 1, "type": "motion", "supla_channel": 6},
    ]


class FakeMqtt:
    async def publish(self, *args, **kwargs):
        pass

    async def subscribe(self, *args, **kwargs):
        pass


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml"


@pytest.fixture
async def manager(paths):
    config = parse_config({"devices": devices()})
    m = Manager(config, paths[0], paths[1], "svr.example.org", "user@example.org")
    m.mqtt = FakeMqtt()
    m.regenerate_supla()
    assert m.supla_error is None
    m.supla_watch.started_at = 0
    return m


def channel_numbers(paths):
    return [c["channel_number"] for c in yaml.safe_load(paths[1].read_text(encoding="utf-8"))["channels"]]


def write_status(paths, numbers, registered=True, code=17, when=None):
    data = {
        "version": 1, "time": int(when or time.time()) + 1, "status": code, "registered": registered,
        "deletion_enabled": True, "flags": 0x3000, "channels": [{"number": n, "type": 1} for n in numbers],
    }
    path = paths[1].parent / STATUS_FILE_NAME
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def write_report(paths, server_numbers, local_numbers, when=None):
    size = max(server_numbers, default=-1) + 1
    data = {
        "version": 1, "time": int(when or time.time()) + 1, "report_size": size, "deletion_enabled": True,
        "report": [1 if n in server_numbers else 0 for n in range(size)],
        "local_channels": [{"number": n, "type": 1} for n in local_numbers],
    }
    path = paths[1].parent / REPORT_FILE_NAME
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


async def registered(manager, paths):
    sent = channel_numbers(paths)
    write_status(paths, sent)
    await manager.check_supla_status()
    assert set(sent) <= load_lock(paths[1]).registered


async def cloud_delete(manager, paths, number):
    local = channel_numbers(paths)
    write_report(paths, [n for n in local if n != number], local)
    await manager.check_supla_status()


async def test_generated_config_requests_channel_deletion_flags(manager, paths):
    document = yaml.safe_load(paths[1].read_text(encoding="utf-8"))
    assert document["m2s"]["channel_deletion"] is True


async def test_cloud_deleted_plug_keeps_meter_and_stays_paired(manager, paths):
    await registered(manager, paths)
    await cloud_delete(manager, paths, 0)
    assert channel_numbers(paths) == [1, 2, 3, 4, 5, 6]
    config = load_config(paths[0])
    assert [d.name for d in config.devices if d.supla_channel == 1] == ["plug_meter"]
    assert (2, 1) in config.no_channel  # gniazdko nie dostanie samo nowego kanału
    lock = load_lock(paths[1])
    assert lock.retired[0]["reason"] == "cloud" and lock.hold_new
    assert "usunięto kanał 0" in manager.supla_message
    # udana rejestracja bez kanału 0 kończy wstrzymanie
    await registered(manager, paths)
    assert not load_lock(paths[1]).hold_new


async def test_cloud_deleted_meter_alone(manager, paths):
    await registered(manager, paths)
    await cloud_delete(manager, paths, 1)
    config = load_config(paths[0])
    assert [d.name for d in config.devices if d.node_id == 2] == ["plug"]
    assert (2, 2) in config.no_channel and (2, 1) not in config.no_channel


async def test_cloud_deleted_group_releases_lights(manager, paths):
    await registered(manager, paths)
    await cloud_delete(manager, paths, 2)
    config = load_config(paths[0])
    assert "grupa_1" not in [d.name for d in config.devices]
    assert {(3, 1), (4, 1)} <= set(config.no_channel)


async def test_cloud_deleted_virtual_detached_and_relay_cover(manager, paths):
    await registered(manager, paths)
    await cloud_delete(manager, paths, 3)
    await registered(manager, paths)
    await cloud_delete(manager, paths, 4)
    await registered(manager, paths)
    await cloud_delete(manager, paths, 5)
    config = load_config(paths[0])
    assert [d.name for d in config.devices] == ["plug", "plug_meter", "grupa_1", "ruch"]
    assert {(5, 1), (5, 2)} <= set(config.no_channel)
    assert channel_numbers(paths) == [0, 1, 2, 6]
    assert sorted(load_lock(paths[1]).retired) == [3, 4, 5]


async def test_new_channel_after_deletion_gets_next_number(manager, paths):
    await registered(manager, paths)
    await cloud_delete(manager, paths, 6)
    assert manager._next_channel(list(manager.config.devices)) == 7  # 6 jest wycofany na zawsze
    virtual_dev, _ = await manager.create_virtual("virtual_switch", "Nowy")
    assert virtual_dev.supla_channel == 7
    # dopisany przed udaną rejestracją: czeka (serwer i tak by go odrzucił)
    assert 7 not in channel_numbers(paths)
    await registered(manager, paths)
    assert 7 in channel_numbers(paths)


async def test_report_for_never_registered_channel_changes_nothing(manager, paths):
    # brak udanej rejestracji = nic nie jest „przyjęte”, więc nic się nie wycofuje
    await cloud_delete(manager, paths, 0)
    assert channel_numbers(paths) == [0, 1, 2, 3, 4, 5, 6]
    assert load_lock(paths[1]).retired == {}


async def test_missing_on_device_and_wrong_type_only_guidance(manager, paths):
    await registered(manager, paths)
    local = channel_numbers(paths)
    write_report(paths, local + [9], local)
    await manager.check_supla_status()
    assert channel_numbers(paths) == local
    view = manager.supla_channels_view()
    assert view["conflict"]["missing_on_device"] == [9]
    assert any("nie zna" in m for m in view["conflict"]["messages"])


async def test_stale_report_is_ignored(manager, paths):
    await registered(manager, paths)
    local = channel_numbers(paths)
    write_report(paths, [n for n in local if n != 0], local, when=time.time() - 3600)
    await manager.check_supla_status()
    assert channel_numbers(paths) == local


async def test_panel_removal_waits_for_cloud(manager, paths):
    await registered(manager, paths)
    message = await manager.remove_channel("ruch")
    assert "SUPLA Cloud" in message and "Konflikt" in message
    assert channel_numbers(paths) == [0, 1, 2, 3, 4, 5]
    lock = load_lock(paths[1])
    assert lock.awaiting_cloud == {6} and lock.retired[6]["reason"] == "panel"
    # serwer odrzuca rejestrację - kanał 6 nadal w Cloud
    write_report(paths, [0, 1, 2, 3, 4, 5, 6], [0, 1, 2, 3, 4, 5])
    await manager.check_supla_status()
    view = manager.supla_channels_view()
    assert view["conflict"]["missing_on_device"] == [6]
    assert "usunięto w panelu" in view["conflict"]["messages"][0]
    assert view["retired"][0]["awaiting_cloud"]
    assert channel_numbers(paths) == [0, 1, 2, 3, 4, 5]  # nic samo się nie zmieniło
    # właściciel usunął kanał w Cloud - rejestracja przechodzi
    await registered(manager, paths)
    view = manager.supla_channels_view()
    assert view["conflict"] is None and view["awaiting_cloud"] == []


async def test_panel_removal_of_unknown_or_channelless_device(manager, paths):
    with pytest.raises(ManagerError):
        await manager.remove_channel("nie_ma")


async def test_failed_save_restores_lock(manager, paths, monkeypatch):
    await registered(manager, paths)
    before = (paths[1].parent / "channels.lock.json").read_text(encoding="utf-8")

    def broken(*args, **kwargs):
        raise OSError("dysk pełny")

    monkeypatch.setattr("m2s_bridge.manager.save_config", broken)
    with pytest.raises(OSError):
        await manager.remove_channel("ruch")
    assert (paths[1].parent / "channels.lock.json").read_text(encoding="utf-8") == before


# --- R4 L4: zmiana serwera albo tożsamości -----------------------------------------------------------


def _with_identity(paths, name, identity):
    path = paths[1].parent / name
    data = json.loads(path.read_text())
    data["identity"] = identity
    path.write_text(json.dumps(data))


async def test_registered_channels_tied_to_server_and_identity(manager, paths):
    sent = channel_numbers(paths)
    write_status(paths, sent)
    _with_identity(paths, STATUS_FILE_NAME, "0123456789abcdef")
    await manager.check_supla_status()
    lock = load_lock(paths[1])
    assert lock.registered_for == "0123456789abcdef" and set(sent) <= lock.registered
    # Raport od innego serwera / GUID: brak kanału 0 u niego nie znaczy, że ktoś go usunął.
    write_report(paths, [n for n in sent if n != 0], sent)
    _with_identity(paths, REPORT_FILE_NAME, "fedcba9876543210")
    await manager.check_supla_status()
    assert 0 in channel_numbers(paths) and not load_lock(paths[1]).retired
    # Rejestracja u innego serwera: dotychczasowe `registered` wraca do `new`.
    write_status(paths, [n for n in sent if n != 0])
    _with_identity(paths, STATUS_FILE_NAME, "fedcba9876543210")
    await manager.check_supla_status()
    lock = load_lock(paths[1])
    assert lock.registered_for == "fedcba9876543210" and 0 not in lock.registered and 0 in lock.new


async def test_changing_server_forgets_registered(manager, paths):
    await registered(manager, paths)
    await manager.set_supla_account("svr2.example.org", "user@example.org")
    lock = load_lock(paths[1])
    assert lock.registered == set() and set(channel_numbers(paths)) <= lock.new
    # Raport od nowego serwera bez kanału 0 - nic nie jest wycofane.
    await cloud_delete(manager, paths, 0)
    assert 0 in channel_numbers(paths) and not load_lock(paths[1]).retired


async def test_panel_requires_exact_subdevice_confirmation(manager, paths):
    await registered(manager, paths)
    views = manager.snapshot()["devices"]
    assert views[0]["subdevice_id"] == views[1]["subdevice_id"] == 1
    assert views[0]["subdevice_channels"] == views[1]["subdevice_channels"] == [0, 1]
    assert views[2]["subdevice_channels"] == []
    for invalid in (None, [0], [False, True], [0, 1, 2]):
        with pytest.raises(ManagerError, match="wszystkie kanały"):
            await manager.remove_channel("plug_meter", invalid)
        assert not load_lock(paths[1]).retired
    await manager.remove_channel("plug_meter", [0, 1])
    assert channel_numbers(paths) == [2, 3, 4, 5, 6]
    assert load_lock(paths[1]).awaiting_cloud == {0, 1}
    assert {(2, 1), (2, 2)} <= set(manager.config.no_channel)


async def test_cloud_removes_all_channels_in_group(manager, paths):
    await registered(manager, paths)
    write_report(paths, [2, 3, 4, 5, 6], channel_numbers(paths))
    await manager.check_supla_status()
    assert set(load_lock(paths[1]).retired) == {0, 1}
    assert channel_numbers(paths) == [2, 3, 4, 5, 6]


@pytest.mark.parametrize("flags", ["on", "off"])
async def test_last_registered_subdevice_cannot_be_removed(paths, monkeypatch, flags):
    from m2s_bridge.supla_config import mark_registered, set_hold_new

    monkeypatch.setenv("M2S_CHANNEL_DELETION", flags)
    config = parse_config({"devices": devices()[:3]})
    manager = Manager(config, paths[0], paths[1], "svr.example.org", "user@example.org")
    manager.regenerate_supla()
    mark_registered(paths[1], [0, 1])
    for hold in (False, True):
        if hold:
            set_hold_new(paths[1])
        with pytest.raises(ManagerError, match="ostatniego"):
            await manager.remove_channel("plug", [0, 1])
        assert paths[1].exists()
        assert not load_lock(paths[1]).retired

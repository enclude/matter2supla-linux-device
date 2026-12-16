# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Roleta na dwóch przekaźnikach Matter (typ `cover_relays`).

Nie ma zrzutu diagnostycznego prawdziwego podwójnego przekaźnika: atrybuty węzła są zbudowane
ręcznie (dwa endpointy z klastrem OnOff, klucze "endpoint/klaster/atrybut" jak w matterjs-server).
Silnik czasowy jest po stronie supla-device (rozszerzenie MatterRelayCover) - tu sprawdzana jest
tylko część łącznika: stan przekaźników, komendy, blokada, tematy i konfiguracja.
"""

import asyncio
import time

import pytest

from m2s_bridge import relay_cover
from m2s_bridge.config import ConfigError, config_to_raw, parse_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.matter_client import MatterError
from m2s_bridge.supla_config import build_supla_config, check_lock, lock_entries

from test_cover import Recorder, Sender

BASE = "m2s/7/1/cover_relays"
STATE, SET, CMD, POSITION = (f"{BASE}/{suffix}" for suffix in ("state", "set", "cmd", "position"))
ROLETA = {"name": "roleta", "node_id": 7, "endpoint": 1, "endpoint_down": 2, "type": "cover_relays", "supla_channel": 0}


def relay_node(node_id=7, available=True, up=False, down=False, relays=2):
    """Podwójny (albo potrójny) przekaźnik: endpointy 1..relays z samym OnOff."""
    attrs = {"0/40/1": "Example", "0/40/3": "Dual Relay", "1/3/0": 0}
    values = [up, down, False]
    for endpoint in range(1, relays + 1):
        attrs[f"{endpoint}/29/1"] = [3, 6, 29] if endpoint == 1 else [6, 29]
        if values[endpoint - 1] is not None:
            attrs[f"{endpoint}/6/0"] = values[endpoint - 1]
    return {"node_id": node_id, "available": available, "attributes": attrs}


async def make_core(node=None, sender=None):
    recorder = Recorder()
    config = parse_config({"devices": [ROLETA]})
    core = BridgeCore(config, recorder)
    core.recorder, core.sender = recorder, sender or Sender()
    await core.matter_connected(core.sender, [node or relay_node()])
    return core


def dev_of(core):
    return core.devices[0]


# --- relay_cover.py -----------------------------------------------------------------


def test_payloads_and_parsers():
    assert relay_cover.payload(None) == "-1 -1 -1"
    assert relay_cover.payload((True, False)) == "1 1 0"
    assert relay_cover.payload((None, True)) == "1 -1 1"
    assert [relay_cover.parse_relay_command(t) for t in ("UP ON", "up off", ' "DOWN ON" ', "DOWN  OFF")] == [
        ("up", True), ("up", False), ("down", True), ("down", False),
    ]
    for bad in ("", "UP", "ON", "OPEN", "UP ON NOW", "LEFT ON", "UP 1"):
        assert relay_cover.parse_relay_command(bad) is None
    assert relay_cover.parse_position("37 2 0 1") == {
        "position": 37, "direction": 2, "calibrating": False, "can_position": True,
    }
    assert relay_cover.parse_position("-1 0 1 0")["can_position"] is False
    for bad in ("", "37 2 0", "101 0 0 1", "37 3 0 1", "37 0 2 1", "a b c d", "37 0 0 1 5"):
        assert relay_cover.parse_position(bad) is None
    assert [relay_cover.command_payload(c) for c in ("open", "close", "stop", 0, 37, 100)] == [
        "OPEN", "CLOSE", "STOP", "0", "37", "100",
    ]
    for bad in ("up", 101, -1, True, None):
        assert relay_cover.command_payload(bad) is None


def test_pick_endpoints():
    assert relay_cover.pick_endpoints([2, 1]) == (1, 2)  # niższy = góra
    assert relay_cover.pick_endpoints([3, 1, 2]) == (1, 2)  # kolejne przekaźniki zostają osobno
    assert relay_cover.pick_endpoints([1]) is None and relay_cover.pick_endpoints([]) is None


# --- devices.yaml -------------------------------------------------------------------


def test_config_requires_down_endpoint_and_round_trips():
    config = parse_config({"devices": [ROLETA]})
    assert config.devices[0].endpoint_down == 2
    assert config_to_raw(config)["devices"] == [ROLETA]
    assert parse_config(config_to_raw(config)) == config
    with pytest.raises(ConfigError, match="endpoint_down"):
        parse_config({"devices": [{k: v for k, v in ROLETA.items() if k != "endpoint_down"}]})
    with pytest.raises(ConfigError, match="innym endpointem"):
        parse_config({"devices": [{**ROLETA, "endpoint_down": 1}]})
    with pytest.raises(ConfigError, match="tylko typu"):
        parse_config({"devices": [{**ROLETA, "type": "onoff"}]})
    # przekaźnik "dół" nie może być jednocześnie osobnym gniazdkiem
    plug = {"name": "przekaznik", "node_id": 7, "endpoint": 2, "type": "onoff", "supla_channel": 1}
    with pytest.raises(ConfigError, match="endpoint 2 zmapowany dwukrotnie"):
        parse_config({"devices": [ROLETA, plug]})


# --- konfiguracja SUPLA ---------------------------------------------------------------


def test_supla_channel_and_lock():
    config = parse_config({"devices": [{**ROLETA, "caption": "Sypialnia"}]})
    document = build_supla_config(config, "svr.example.org", "user@example.org")
    assert document["channels"][0] == {
        "type": "MatterRelayCover",
        "name": "roleta",
        "channel_number": 0,
        "initial_caption": "Sypialnia",
        "state_topic": STATE,
        "set_topic": SET,
        "command_topic": CMD,
        "position_topic": POSITION,
        "expiration_time_sec": 120,
    }
    assert "proto" not in document["supla"]
    assert lock_entries(config)["0"] == {"type": "MatterRelayCover", "name": "roleta"}
    # dwa gniazdka nie zamienią się w roletę (kanał 0 był przekaźnikiem)
    with pytest.raises(ValueError, match="zmienił typ z CustomRelay na MatterRelayCover"):
        check_lock(config, {"0": {"type": "CustomRelay", "name": "roleta"}})
    # roleta Matter i roleta na przekaźnikach to różne typy kanałów supla-device
    with pytest.raises(ValueError, match="zmienił typ"):
        check_lock(config, {"0": {"type": "MatterCover", "name": "roleta"}})


# --- BridgeCore: stan ---------------------------------------------------------------


async def test_state_follows_both_relays():
    core = await make_core()
    assert core.recorder.published[-1] == (STATE, "1 0 0", True)
    await core.handle_event("attribute_updated", [7, "1/6/0", True])
    assert core.recorder.published[-1] == (STATE, "1 1 0", True)
    await core.handle_event("attribute_updated", [7, "1/6/0", False])
    await core.handle_event("attribute_updated", [7, "2/6/0", True])
    assert core.recorder.published[-1] == (STATE, "1 0 1", True)
    assert core.relay_states(dev_of(core)) == (False, True)


async def test_unavailable_and_unknown_relay():
    core = await make_core(relay_node(available=False))
    assert core.recorder.published[-1] == (STATE, "-1 -1 -1", True)
    assert core.state_of(dev_of(core)) == -1 and core.relay_states(dev_of(core)) is None
    core = await make_core(relay_node(down=None))
    assert core.recorder.published[-1] == (STATE, "1 0 -1", True)
    await core.matter_disconnected()
    assert core.recorder.published[-1] == (STATE, "-1 -1 -1", True)


async def test_missing_onoff_is_reported(caplog):
    await make_core(relay_node(relays=1))
    assert "nie ma klastra OnOff na endpoincie 2" in caplog.text


async def test_no_startup_setting_and_identify_on_up_endpoint():
    core = await make_core(relay_node())
    core.nodes[7]["attributes"]["1/6/16387"] = None
    dev = dev_of(core)
    assert core.startup_of(dev) is None and not core.can_set_startup(dev)
    assert core.accepts_commands(dev) and core.can_identify(dev)
    assert await core.identify(dev)
    assert core.sender.sent[-1] == (7, 1, 3, "Identify", {"identifyTime": 15})


# --- BridgeCore: komendy przekaźników i blokada --------------------------------------


async def test_relay_commands_go_to_the_right_endpoint():
    core = await make_core()
    dev = dev_of(core)
    assert await core.set_relay(dev, "up", True)
    assert await core.set_relay(dev, "up", False)
    assert await core.set_relay(dev, "down", True)
    assert core.sender.sent == [(7, 1, 6, "On", None), (7, 1, 6, "Off", None), (7, 2, 6, "On", None)]


async def test_interlock_refuses_on_while_other_relay_is_on_or_unknown(caplog):
    core = await make_core(relay_node(up=True))
    dev = dev_of(core)
    published = len(core.recorder.published)
    assert not await core.set_relay(dev, "down", True)
    assert core.sender.sent == []
    assert "blokada" in caplog.text
    # odmowa przypomina faktyczny stan, żeby supla-device nie czekało na nieistniejącą zmianę
    assert core.recorder.published[published:] == [(STATE, "1 1 0", True)]
    # wyłączenie wolno zawsze - także przekaźnika, który właśnie jedzie
    assert await core.set_relay(dev, "up", False)
    assert await core.set_relay(dev, "down", False)
    assert core.sender.sent == [(7, 1, 6, "Off", None), (7, 2, 6, "Off", None)]
    # stan drugiego przekaźnika nieznany: też nie włączamy
    core = await make_core(relay_node(down=None))
    assert not await core.set_relay(dev_of(core), "up", True)
    assert core.sender.sent == []


async def test_relay_commands_rejected_when_unavailable_or_failing():
    core = await make_core(relay_node(available=False))
    assert not await core.set_relay(dev_of(core), "up", False)
    assert core.sender.sent == []
    core = await make_core(sender=Sender(error=MatterError(3, "Node is not ready")))
    published = len(core.recorder.published)
    assert not await core.set_relay(dev_of(core), "up", True)
    assert core.recorder.published[published:] == [(STATE, "1 0 0", True)]


async def test_both_relays_on_are_switched_off_once():
    core = await make_core()
    await core.handle_event("attribute_updated", [7, "1/6/0", True])
    await core.handle_event("attribute_updated", [7, "2/6/0", True])
    await core.handle_event("attribute_updated", [7, "0/40/5", "x"])  # kolejny raport: bez powtórki
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert sorted(core.sender.sent) == [(7, 1, 6, "Off", None), (7, 2, 6, "Off", None)]
    # po wyłączeniu i ponownym włączeniu obu - znowu
    await core.handle_event("attribute_updated", [7, "1/6/0", False])
    await core.handle_event("attribute_updated", [7, "1/6/0", True])
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(core.sender.sent) == 4


async def test_mqtt_relay_commands():
    core = await make_core()
    assert core.set_topics == [SET, POSITION]
    await core.handle_mqtt(SET, b"UP ON")
    await core.handle_mqtt(SET, "UP OFF")
    await core.handle_mqtt(SET, b"DOWN ON")
    await core.handle_mqtt(SET, b"DOWN OFF")
    assert [(s[1], s[3]) for s in core.sender.sent] == [(1, "On"), (1, "Off"), (2, "On"), (2, "Off")]


async def test_mqtt_retained_and_unknown_relay_commands_are_ignored(caplog):
    core = await make_core()
    await core.handle_mqtt(SET, b"UP ON", retain=True)
    await core.handle_mqtt(SET, b"OPEN")
    await core.handle_mqtt(SET, b"ON")
    assert core.sender.sent == []
    assert "retain" in caplog.text and "nieznana komenda przekaźników" in caplog.text


# --- raport pozycji i polecenia z panelu ----------------------------------------------


async def test_position_report_and_panel_command(monkeypatch):
    core = await make_core()
    dev = dev_of(core)
    assert core.relay_cover_state(dev) is None
    # bez raportu z supla-device polecenie by przepadło - odmowa
    assert not await core.set_relay_cover(dev, "close")
    await core.handle_mqtt(POSITION, b"40 2 0 1")
    assert core.relay_cover_state(dev) == {"position": 40, "direction": 2, "calibrating": False, "can_position": True}
    assert await core.set_relay_cover(dev, "close")
    assert await core.set_relay_cover(dev, 25)
    assert core.recorder.published[-2:] == [(CMD, "CLOSE", False), (CMD, "25", False)]
    assert not await core.set_relay_cover(dev, "up")
    # stary raport = supla-device nie działa
    later = time.monotonic() + relay_cover.POSITION_FRESH_SEC + 1
    monkeypatch.setattr("m2s_bridge.core.time.monotonic", lambda: later)
    assert core.relay_cover_state(dev) is None
    assert not await core.set_relay_cover(dev, "stop")


async def test_position_report_ignored_when_retained_or_invalid(caplog):
    core = await make_core()
    await core.handle_mqtt(POSITION, b"40 2 0 1", retain=True)
    await core.handle_mqtt(POSITION, b"bzdura")
    assert core.relay_cover_state(dev_of(core)) is None
    assert "pominięto raport pozycji" in caplog.text


async def test_position_hidden_when_device_unavailable():
    core = await make_core()
    await core.handle_mqtt(POSITION, b"10 0 0 1")
    await core.handle_event("node_updated", relay_node(available=False))
    assert core.relay_cover_state(dev_of(core)) is None

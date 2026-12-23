# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Piloty (remotes.py) i akcje lokalne (actions.py).

Zdarzenia są syntetyczne: złożone według formatu `node_event` z matterjs-server (Converters.ts,
`convertEventToWebSocket`; nazwy pól danych sprawdzone konwerterem z obrazu 1.6.1) i formatu
`zha_event` z biblioteki zha 2.5.2 - nie nagrane z prawdziwego pilota. Zegar jest wstrzykiwany.
"""

from __future__ import annotations

import json

import pytest

from m2s_bridge import actions, remotes
from m2s_bridge.config import Device, parse_config, zigbee_key
from m2s_bridge.core import BridgeCore
from m2s_bridge.remotes import (
    EV_INITIAL_PRESS,
    EV_LONG_PRESS,
    EV_LONG_RELEASE,
    EV_MULTI_COMPLETE,
    EV_MULTI_ONGOING,
    EV_SHORT_RELEASE,
    RemoteService,
    RemoteStore,
)

REMOTE = 7


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeRunner:
    """Zapisuje akcje zamiast je wykonywać; każdy kanał to światło z pełnym zestawem akcji."""

    def __init__(self, kinds: dict[int, str] | None = None) -> None:
        self.calls: list[tuple[int, str, int, int | None]] = []
        self.kinds = kinds or {}

    def target(self, channel: int) -> Device | None:
        if channel < 0:
            return None
        return Device(name=f"c{channel}", node_id=1, endpoint=1, type=self.kinds.get(channel, "light_cct"), supla_channel=channel)

    async def run(self, channel: int, action: str, amount: int = 10, value: int | None = None) -> bool:
        self.calls.append((channel, action, amount, value))
        return True


def remote_node(node_id: int = REMOTE, endpoints: int = 2, battery: int | None = 150) -> dict:
    attributes: dict = {"0/40/3": "BILRESA"}
    for ep in range(1, endpoints + 1):
        attributes[f"{ep}/29/1"] = [3, 29, 59]
        attributes[f"{ep}/59/0"] = 2
    if battery is not None:
        attributes["0/47/12"] = battery
    return {"available": True, "attributes": attributes}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def runner():
    return FakeRunner()


def service(tmp_path, runner, clock, endpoints=2) -> RemoteService:
    svc = RemoteService(runner, RemoteStore(tmp_path / "remotes.json"), clock=clock, wall=clock)
    svc.sync({REMOTE: remote_node(endpoints=endpoints)})
    return svc


class Events:
    """Kolejne zdarzenia Switch jednego węzła z rosnącym numerem i znacznikiem czasu urządzenia (ms)."""

    def __init__(self, svc: RemoteService, clock: Clock, node_id: int = REMOTE) -> None:
        self.svc, self.clock, self.node_id, self.number = svc, clock, node_id, 100

    def __call__(self, endpoint: int, event: int, count: int | None = None, number: int | None = None, stamp: int | None = None):
        self.number += 1
        fields: dict = {}
        if event == EV_MULTI_COMPLETE:
            fields = {"previousPosition": 1, "totalNumberOfPressesCounted": count}
        elif event == EV_MULTI_ONGOING:
            fields = {"newPosition": 1, "currentNumberOfPressesCounted": count}
        elif event in (EV_INITIAL_PRESS, EV_LONG_PRESS):
            fields = {"newPosition": 1}
        else:
            fields = {"previousPosition": 1}
        self.svc.matter_event(
            {
                "node_id": self.node_id,
                "endpoint_id": endpoint,
                "cluster_id": 59,
                "event_id": event,
                "event_number": self.number if number is None else number,
                "priority": 1,
                "timestamp": int(self.clock.now * 1000) if stamp is None else stamp,
                "timestamp_type": 0,
                "data": fields,
            }
        )


# --- rozpoznanie pilota ---------------------------------------------------------------------


def test_switch_endpoints_from_descriptor_and_attributes():
    attrs = {"1/29/1": [3, 59], "2/59/1": 0, "3/29/1": [6], "0/29/1": [40]}
    assert remotes.switch_endpoints(attrs) == [1, 2]
    assert remotes.layout_for(2) == remotes.DUAL
    assert remotes.layout_for(9) == remotes.WHEEL
    assert remotes.layout_for(4) == remotes.BUTTONS


async def test_sync_registers_remote_and_saves(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    assert [(r.node_id, r.layout, r.endpoints, r.name) for r in svc.remotes] == [(REMOTE, "dual", [1, 2], "BILRESA")]
    data = json.loads((tmp_path / "remotes.json").read_text(encoding="utf-8"))
    assert data["remotes"][0]["layout"] == "dual"
    # ponowne wczytanie z pliku
    again = RemoteService(runner, RemoteStore(tmp_path / "remotes.json"), clock=clock)
    assert again.find(REMOTE).endpoints == [1, 2]
    view = again.view({REMOTE: remote_node()})
    assert view["remotes"][0]["battery"] == 75
    assert [g["key"] for g in view["remotes"][0]["gestures"]][:4] == ["I:short", "I:double", "I:hold", "I:release"]


async def test_removed_remote_is_ignored_until_restored(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.remove(REMOTE)
    assert svc.sync({REMOTE: remote_node()}) == []
    assert svc.find(REMOTE) is None and svc.ignored == [REMOTE]
    svc.restore(REMOTE)
    assert [r.node_id for r in svc.sync({REMOTE: remote_node()})] == [REMOTE]


def test_esp_gesture_numbers():
    assert [remotes.esp_gesture_key("dual", i) for i in range(6)] == list(remotes.ESP_DUAL)
    assert remotes.esp_gesture_key("wheel", 0) == "1:right"
    assert remotes.esp_gesture_key("wheel", 7) == "2:press"
    assert remotes.esp_gesture_key("wheel", 14) == "3:hold"
    assert remotes.esp_gesture_key("dual", 6) is None


# --- przypisania ------------------------------------------------------------------------------


async def test_set_bindings_validates(tmp_path, clock):
    runner = FakeRunner({3: "onoff"})
    svc = service(tmp_path, runner, clock)
    with pytest.raises(ValueError, match="nie obsługuje"):
        svc.set_bindings(REMOTE, {"I:short": {"target": 3, "action": "brighter"}})
    with pytest.raises(ValueError, match="gestu"):
        svc.set_bindings(REMOTE, {"X:short": {"target": 3, "action": "on"}})
    with pytest.raises(ValueError, match="wartości"):
        svc.set_bindings(REMOTE, {"I:short": {"target": 4, "action": "level", "value": 0}})
    svc.set_bindings(REMOTE, {"I:short": {"target": 3, "action": "toggle"}, "O:short": None, "I:hold": {"target": 4, "action": "level", "value": 30}})
    assert {k: b.as_dict() for k, b in svc.find(REMOTE).bindings.items()} == {
        "I:short": {"target": 3, "action": "toggle"},
        "I:hold": {"target": 4, "action": "level", "value": 30},
    }


# --- gesty przycisku podwójnego -------------------------------------------------------------------


async def test_short_fires_on_press_without_double_or_hold(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "toggle"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS)
    await svc.idle()
    assert runner.calls == [(1, "toggle", 10, None)]
    ev(1, EV_SHORT_RELEASE)
    ev(1, EV_MULTI_COMPLETE, 1)
    await svc.idle()
    assert len(runner.calls) == 1  # puszczenie i koniec serii nie powtarzają akcji


async def test_short_waits_for_release_when_hold_bound(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"O:short": {"target": 1, "action": "off"}, "O:hold": {"target": 1, "action": "dimmer"}})
    ev = Events(svc, clock)
    ev(2, EV_INITIAL_PRESS)
    await svc.idle()
    assert runner.calls == []
    ev(2, EV_SHORT_RELEASE)
    await svc.idle()
    assert runner.calls == [(1, "off", 10, None)]


async def test_double_press(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "on"}, "I:double": {"target": 2, "action": "on"}})
    ev = Events(svc, clock)
    for _ in range(2):
        ev(1, EV_INITIAL_PRESS)
        ev(1, EV_SHORT_RELEASE)
    ev(1, EV_MULTI_COMPLETE, 2)
    await svc.idle()
    assert runner.calls == [(2, "on", 10, None)]
    ev(1, EV_INITIAL_PRESS)
    ev(1, EV_SHORT_RELEASE)
    ev(1, EV_MULTI_COMPLETE, 1)
    ev(1, EV_INITIAL_PRESS)
    ev(1, EV_MULTI_COMPLETE, 0)  # przepełnienie licznika: nic
    await svc.idle()
    assert runner.calls[1:] == [(1, "on", 10, None)]


async def test_hold_repeats_step_action_until_release(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:hold": {"target": 1, "action": "brighter"}, "I:release": {"target": 5, "action": "on"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS)
    clock.now += 0.5
    ev(1, EV_LONG_PRESS)
    for _ in range(5):
        clock.now += 0.2
        svc.tick()
    clock.now += 0.1
    ev(1, EV_LONG_RELEASE)
    clock.now += 1
    svc.tick()
    await svc.idle()
    assert runner.calls == [(1, "brighter", 10, None)] * 3 + [(5, "on", 10, None)]


async def test_hold_repeat_stops_after_limit(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:hold": {"target": 1, "action": "dimmer"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS)
    ev(1, EV_LONG_PRESS)
    for _ in range(200):  # 20 s bez LongRelease (zgubione zdarzenie)
        clock.now += 0.1
        svc.tick()
    await svc.idle()
    assert 20 <= len(runner.calls) <= 27  # 10 s co 0,4 s


async def test_one_shot_hold_action_is_not_repeated(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:hold": {"target": 1, "action": "full"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS)
    ev(1, EV_LONG_PRESS)
    for _ in range(10):
        clock.now += 0.2
        svc.tick()
    await svc.idle()
    assert runner.calls == [(1, "full", 10, None)]


# --- pokrętło -------------------------------------------------------------------------------------


async def test_wheel_rotation_counts_detents(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock, endpoints=9)
    assert svc.find(REMOTE).layout == "wheel"
    svc.set_bindings(REMOTE, {"1:right": {"target": 1, "action": "brighter"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS)                 # pierwszy ząbek od razu
    ev(1, EV_MULTI_ONGOING, 3)              # dwa kolejne
    ev(1, EV_SHORT_RELEASE)
    ev(1, EV_MULTI_COMPLETE, 5)             # i jeszcze dwa
    await svc.idle()
    assert [c[2] for c in runner.calls] == [4, 8, 8]


async def test_wheel_rotation_resolves_pending_press_as_short(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock, endpoints=9)
    svc.set_bindings(
        REMOTE,
        {"1:press": {"target": 1, "action": "toggle"}, "1:double": {"target": 2, "action": "on"}, "1:right": {"target": 1, "action": "brighter"}},
    )
    ev = Events(svc, clock)
    ev(3, EV_INITIAL_PRESS)   # wciśnięcie części 1 czeka na „podwójnie”
    ev(3, EV_SHORT_RELEASE)
    clock.now += 0.3
    ev(1, EV_INITIAL_PRESS)   # obrót: wciśnięcie rozstrzygnięte jako „krótko”, przed jasnością
    ev(3, EV_MULTI_COMPLETE, 1)  # koniec serii już niczego nie wykonuje
    await svc.idle()
    assert [c[:2] for c in runner.calls] == [(1, "toggle"), (1, "brighter")]


# --- zdarzenia zaległe i powtórzone -------------------------------------------------------------


async def test_repeated_event_number_is_ignored(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "toggle"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS, number=500)
    ev(1, EV_INITIAL_PRESS, number=500)
    ev(1, EV_INITIAL_PRESS, number=499)
    await svc.idle()
    assert len(runner.calls) == 1


async def test_buffered_events_after_reconnect_do_not_fire(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "toggle"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS, stamp=50_000)          # punkt odniesienia: urządzenie 50 s od startu
    # pilot naciśnięty, gdy kontroler był rozłączony (urządzenie: 60 s), zdarzenie dociera 5 minut później
    clock.now += 300
    ev(1, EV_INITIAL_PRESS, stamp=60_000)
    await svc.idle()
    assert len(runner.calls) == 1
    # następne naciśnięcie na żywo działa (odniesienie przesunięte)
    clock.now += 2
    ev(1, EV_INITIAL_PRESS, stamp=62_000)
    await svc.idle()
    assert len(runner.calls) == 2


async def test_device_restart_resets_reference(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "toggle"}})
    ev = Events(svc, clock)
    ev(1, EV_INITIAL_PRESS, stamp=900_000)
    clock.now += 600
    ev(1, EV_INITIAL_PRESS, stamp=1_000)  # licznik czasu urządzenia od zera: nowy punkt odniesienia
    await svc.idle()
    assert len(runner.calls) == 2


async def test_other_clusters_and_unknown_nodes_are_ignored(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "toggle"}})
    svc.matter_event({"node_id": REMOTE, "endpoint_id": 1, "cluster_id": 40, "event_id": 1, "event_number": 1, "data": {}})
    svc.matter_event({"node_id": 99, "endpoint_id": 1, "cluster_id": 59, "event_id": 1, "event_number": 1, "data": {}})
    svc.matter_event("x")
    await svc.idle()
    assert runner.calls == []


async def test_gesture_listener_and_last_gesture(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    seen = []
    svc.gesture_listeners.append(lambda node, key: seen.append((node, key)))
    ev = Events(svc, clock)
    ev(2, EV_INITIAL_PRESS)
    ev(2, EV_SHORT_RELEASE)
    ev(2, EV_MULTI_COMPLETE, 1)
    assert seen == [(REMOTE, "O:short")]
    assert svc.view({})["remotes"][0]["last"]["label"] == "O krótko"


async def test_copy_and_test(tmp_path, runner, clock):
    svc = service(tmp_path, runner, clock)
    svc.sync({8: remote_node(node_id=8)})
    svc.set_bindings(REMOTE, {"I:short": {"target": 1, "action": "on"}})
    svc.copy(8, REMOTE)
    assert svc.find(8).bindings["I:short"].action == "on"
    svc.test(8, "I:short")
    assert svc.view({})["remotes"][1]["last"] is None
    await svc.idle()
    assert runner.calls == [(1, "on", 10, None)]
    with pytest.raises(ValueError):
        svc.test(8, "O:short")


# --- Zigbee -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({"endpoint_id": 1, "cluster_id": 6, "command": "on", "args": []}, "1:on"),
        ({"endpoint_id": 1, "cluster_id": 6, "command": "off_with_effect", "args": [0, 0]}, "1:off"),
        ({"endpoint_id": 1, "cluster_id": 8, "command": "move_with_on_off", "args": [0, 83]}, "1:up_hold"),
        ({"endpoint_id": 1, "cluster_id": 8, "command": "move", "args": [1, 83]}, "1:down_hold"),
        ({"endpoint_id": 1, "cluster_id": 8, "command": "step", "args": [1, 43, 5]}, "1:down"),
        ({"endpoint_id": 1, "cluster_id": 8, "command": "stop_with_on_off", "args": []}, "1:stop"),
        ({"endpoint_id": 1, "cluster_id": 5, "command": "press", "args": [257, 13, 0]}, "1:right"),
        ({"endpoint_id": 1, "cluster_id": 5, "command": "hold", "args": [3328, 0]}, "1:left_hold"),
        ({"endpoint_id": 2, "cluster_id": 768, "command": "move_color_temp", "args": []}, "2:c300_move_color_temp"),
        ({"endpoint_id": 1, "cluster_id": 6, "command": "attribute_updated", "args": {}}, None),
        ({"device_event_type": "device_offline"}, None),
    ],
)
def test_zigbee_gesture_mapping(data, key):
    assert remotes.zigbee_gesture(data) == key


async def test_zigbee_remote_registers_on_first_press_and_holds(tmp_path, runner, clock):
    svc = RemoteService(runner, RemoteStore(tmp_path / "remotes.json"), clock=clock, wall=clock)
    key = zigbee_key("00:11:22:33:44:55:66:77")
    svc.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 6, "command": "toggle", "args": []}, "TRADFRI remote")
    remote = svc.find(key)
    assert remote.layout == "zigbee" and remote.name == "TRADFRI remote" and remote.seen == ["1:toggle"]
    svc.set_bindings(key, {"1:toggle": {"target": 1, "action": "toggle"}, "1:up_hold": {"target": 1, "action": "brighter"}})
    svc.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 6, "command": "toggle", "args": []})
    svc.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 8, "command": "move_with_on_off", "args": [0, 83]})
    for _ in range(3):
        clock.now += 0.45
        svc.tick()
    svc.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 8, "command": "stop_with_on_off", "args": []})
    clock.now += 0.45
    svc.tick()
    await svc.idle()
    assert [c[:2] for c in runner.calls] == [(1, "toggle")] + [(1, "brighter")] * 4
    assert [g["key"] for g in svc.view({})["remotes"][0]["gestures"]] == ["1:toggle", "1:up_hold", "1:stop"]
    # pominięty pilot Zigbee nie wraca sam
    svc.remove(key)
    svc.zigbee_event(key, {"endpoint_id": 1, "cluster_id": 6, "command": "on", "args": []})
    assert svc.find(key) is None


def test_zigbee_remote_listed_right_after_pairing(tmp_path, runner, clock):
    """Pilot E1743 jest w sekcji Piloty od razu po sparowaniu, z gestami - bez czekania na naciśnięcie."""
    from m2s_bridge.zigbee_model import matter_attributes

    svc = RemoteService(runner, RemoteStore(tmp_path / "remotes.json"), clock=clock, wall=clock)
    e1743 = matter_attributes({"model": "TRADFRI on/off switch", "manufacturer": "IKEA of Sweden", "endpoints": {
        "1": {"profile": 260, "device_type": 2080, "in": {"0": {}, "1": {"33": 174}, "3": {}, "4096": {}},
              "out": [3, 4, 6, 8, 25, 4096]}}})
    bulb = matter_attributes({"model": "ZBEK-5", "endpoints": {
        "1": {"profile": 260, "device_type": 0x010C, "in": {"6": {"0": 1}, "8": {"0": 254}}, "out": [25]}}})
    remote_key, bulb_key = zigbee_key("00:11:22:33:44:55:66:77"), zigbee_key("00:11:22:33:44:55:66:88")
    added = svc.sync({remote_key: {"available": True, "attributes": e1743},
                      bulb_key: {"available": True, "attributes": bulb}})
    assert [r.node_id for r in added] == [remote_key] and svc.find(bulb_key) is None
    view = svc.view({remote_key: {"available": True, "attributes": e1743}})["remotes"][0]
    assert view["name"] == "TRADFRI on/off switch" and view["battery"] == 87
    assert [g["key"] for g in view["gestures"]] == ["1:on", "1:off", "1:up_hold", "1:down_hold", "1:stop"]
    assert svc.sync({remote_key: {"available": True, "attributes": e1743}}) == []  # bez dubli
    svc.remove(remote_key)
    assert svc.sync({remote_key: {"available": True, "attributes": e1743}}) == []  # pominięty nie wraca


# --- wykonanie akcji (actions.py) na prawdziwym BridgeCore ------------------------------------------


class Sender:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None, **_):
        self.calls.append((node_id, cluster_id, command_name, payload))

    async def write_attribute(self, *args):
        return None


async def published(*_args):
    return None


def bulb_node(node_id=2, on=True, level=127, mireds=300):
    return {
        "node_id": node_id,
        "available": True,
        "attributes": {"1/6/0": on, "1/8/0": level, "1/768/7": mireds, "1/768/16395": 153, "1/768/16396": 454, "1/3/0": 0},
    }


@pytest.fixture
async def core():
    config = parse_config(
        {
            "devices": [
                {"name": "plug", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0},
                {"name": "bulb", "node_id": 2, "endpoint": 1, "type": "light_cct", "supla_channel": 1},
                {"name": "vs", "type": "virtual_switch", "supla_channel": 2},
            ]
        }
    )
    c = BridgeCore(config, published)
    sender = Sender()
    await c.matter_connected(sender, [{"node_id": 1, "available": True, "attributes": {"1/6/0": False}}, bulb_node()])
    c.sender = sender
    return c


async def test_runner_capabilities(core):
    runner = actions.ActionRunner(core)
    assert actions.allowed_actions(runner.target(0)) == ("on", "off", "toggle", "identify")
    assert not await runner.run(0, "brighter")
    assert not await runner.run(9, "on")  # nie ma takiego kanału
    assert await runner.run(0, "toggle")
    assert core.sender.calls == [(1, 6, "On", None)]


async def test_runner_brightness_steps_from_remembered_value(core):
    clock = Clock()
    runner = actions.ActionRunner(core, clock=clock)
    assert await runner.run(1, "brighter")  # 127/254 = 50% -> 60%
    assert await runner.run(1, "brighter")  # raport jeszcze nie dotarł: od zapamiętanych 60% -> 70%
    levels = [c[3]["level"] for c in core.sender.calls if c[2] == "MoveToLevelWithOnOff"]
    assert [round(v * 100 / 254) for v in levels] == [60, 70]
    clock.now += 5  # pamięć wygasła: znowu od stanu urządzenia (50%)
    await runner.run(1, "dimmer", 20)
    assert round(core.sender.calls[-1][3]["level"] * 100 / 254) == 30


async def test_runner_dimmer_does_not_turn_on_and_edge_sends_nothing(core):
    runner = actions.ActionRunner(core)
    core.nodes[2]["attributes"]["1/6/0"] = False
    assert await runner.run(1, "dimmer")
    assert core.sender.calls == []
    core.nodes[2]["attributes"].update({"1/6/0": True, "1/8/0": 254})
    runner.forget()
    assert await runner.run(1, "brighter")  # już 100%
    assert core.sender.calls == []


async def test_runner_white_and_virtual(core):
    runner = actions.ActionRunner(core)
    assert await runner.run(1, "white_next")
    assert core.sender.calls[-1][2] == "MoveToColorTemperature"
    assert await runner.run(2, "on")
    assert core.state_of(runner.target(2)) == 1
    assert await runner.run(2, "toggle")  # zapamiętany stan „włączony” -> wyłącz
    assert core.state_of(runner.target(2)) == 0
    assert not await runner.run(2, "identify")


async def test_runner_coalesces_commands_to_one_channel(core):
    import asyncio

    gate = asyncio.Event()
    calls = []

    async def slow(dev, brightness, temperature):
        calls.append(brightness)
        await gate.wait()
        return True

    core.set_light = slow
    runner = actions.ActionRunner(core)
    tasks = [asyncio.create_task(runner.run(1, "brighter")) for _ in range(4)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert results == [True] * 4
    assert calls == [60, 90]  # pierwsza komenda i od razu wartość końcowa; pośrednie przepadły


def test_check_action_messages():
    plug = Device(name="p", node_id=1, endpoint=1, type="onoff", supla_channel=0)
    with pytest.raises(ValueError, match="nie obsługuje"):
        actions.check_action(plug, "level", 10)
    with pytest.raises(ValueError, match="nie ma takiego kanału"):
        actions.check_action(None, "on")
    assert actions.check_action(plug, "on") is None
    detached = Device(name="d", node_id=0, endpoint=0, type="onoff", supla_channel=4, detached=True)
    assert actions.allowed_actions(detached) == ()


# --- spięcie z resztą łącznika -------------------------------------------------------------------


async def test_zigbee_service_forwards_remote_commands(tmp_path):
    from m2s_bridge import zigbee as zb
    from m2s_bridge.zigbee_model import ZigbeeSettings

    from zigbee_fakes import FakeDevice, contact_snapshot

    core = BridgeCore(parse_config({}), published)
    service = zb.ZigbeeService(ZigbeeSettings(radio="znp", path="/dev/zigbee"), core, tmp_path)
    received = []
    service.on_remote_event = lambda key, data, model: received.append((key, data["command"], model))
    device = FakeDevice({**contact_snapshot(), "ieee": "00:11:22:33:44:55:66:77", "model": "RODRET"})
    service._watch(device)
    device.emit_zha_event({"unique_id": "x", "endpoint_id": 1, "cluster_id": 6, "command": "on", "args": [], "params": {}})
    device.emit_zha_event({"device_event_type": "device_offline"})  # bez komendy: pomijane
    assert received == [(zigbee_key("00:11:22:33:44:55:66:77"), "on", "RODRET")]


async def test_manager_treats_switch_node_as_remote(tmp_path):
    from m2s_bridge.manager import Manager, ManagerError

    from test_manager import FakeClient, FakeMqtt

    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    client = FakeClient()
    manager.matter_client = client
    await manager.core.matter_connected(client, [{"node_id": REMOTE, **remote_node()}])
    added = await manager.auto_add()
    assert added == [] and manager.config.devices == ()  # pilot nie dostaje kanału SUPLA
    assert manager.remotes.find(REMOTE).layout == "dual"
    [candidate] = manager.candidates()
    assert candidate["remote"] and "Piloty" in candidate["reason"]
    view = manager.actions_view()
    assert view["remotes"]["remotes"][0]["node_id"] == str(REMOTE) and view["remotes"]["remotes"][0]["online"]
    with pytest.raises(ManagerError, match="nie ma takiego kanału"):
        manager.remote_call("set_bindings", REMOTE, {"I:short": {"target": 0, "action": "on"}})
    manager.remote_call("remove", REMOTE)
    assert "pominięty" in manager.candidates()[0]["reason"]
    manager.remote_call("restore", REMOTE)
    assert manager.remotes.find(REMOTE) is not None


async def test_zigbee_remote_shows_name_from_gateway(tmp_path):
    """Nazwa urządzenia z bramki (np. z Zigbee2MQTT) zastępuje w Akcjach model, ale nie nazwę nadaną pilotowi."""
    from m2s_bridge.manager import Manager

    from test_manager import FakeMqtt

    def node(model):
        return {"available": True, "attributes": {"0/40/3": model, "1/29/0": [], "1/29/1": [], "1/29/2": [6]}}

    addresses = [f"00:11:22:33:44:55:66:{i:02x}" for i in (1, 2, 3)]
    known, other, silent = map(zigbee_key, addresses)
    config = parse_config({"names": [
        {"ieee": addresses[0], "endpoint": 0, "caption": "Pilot kuchnia"},
        {"ieee": addresses[1], "endpoint": 1, "caption": "Pilot garaż"},
        {"ieee": addresses[2], "endpoint": 0, "caption": "Pilot strych"},
    ]})
    manager = Manager(config, tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    svc = manager.remotes

    def names():
        return {int(r["node_id"]): r["name"] for r in manager.actions_view()["remotes"]["remotes"]}

    manager.core.nodes.update({known: node("TRADFRI on/off switch"), other: node("Pilot X1")})
    svc.sync(manager.core.nodes)
    svc.zigbee_event(silent, {"endpoint_id": 1, "cluster_id": 6, "command": "on"})  # model jeszcze nieznany
    assert svc.find(known).name == "TRADFRI on/off switch"
    assert names() == {known: "Pilot kuchnia", other: "Pilot garaż", silent: "Pilot strych"}
    assert manager._node_title(known) == "Pilot kuchnia"
    assert manager._gesture_title(known, "1:on").startswith("Pilot kuchnia: ")

    # Zatwierdzenie podpowiedzianej nazwy nie odcina późniejszych zmian z zakładki Zigbee.
    manager.remote_call("rename", known, "Pilot kuchnia")
    await manager.set_name(known, 0, "Pilot jadalnia")
    assert names()[known] == "Pilot jadalnia"
    manager.remote_call("rename", known, "Mój pilot")
    assert names()[known] == "Mój pilot"
    manager.remote_call("rename", known, "")
    assert names()[known] == "Pilot jadalnia"

    manager.remote_call("remove", known)
    assert manager.actions_view()["remotes"]["ignored_names"] == {str(known): "Pilot jadalnia"}


async def test_web_actions_api(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    from conftest import make_node
    from test_manager import FakeClient, FakeMqtt

    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False), {"node_id": REMOTE, **remote_node()}])
    await manager.auto_add()
    client = TestClient(TestServer(create_app(manager, "tajne-haslo")))
    await client.start_server()
    try:
        r = await client.get("/api/actions")
        assert r.status == 401  # za logowaniem panelu
        auth = {"Authorization": "Basic " + __import__("base64").b64encode(b"x:tajne-haslo").decode()}
        data = await (await client.get("/api/actions", headers=auth)).json()
        assert data["channels"][0]["actions"] == ["on", "off", "toggle", "identify"]
        r = await client.post(f"/api/remotes/{REMOTE}/bindings", json={"bindings": {"I:short": {"target": 0, "action": "level", "value": 5}}}, headers=auth)
        assert r.status == 400 and "nie obsługuje" in (await r.json())["error"]
        r = await client.post(f"/api/remotes/{REMOTE}/bindings", json={"bindings": {"I:short": {"target": 0, "action": "toggle"}}}, headers=auth)
        assert r.status == 200
        r = await client.post(f"/api/remotes/{REMOTE}/test", json={"gesture": "I:short"}, headers=auth)
        assert r.status == 200
        await manager.remotes.idle()
        assert manager.matter_client.calls[-1] == ("device_command", (1, 1, 6, "On"))
        r = await client.post(f"/api/remotes/{REMOTE}/name", json={"name": "  Pilot   salon "}, headers=auth)
        assert r.status == 200 and manager.remotes.find(REMOTE).name == "Pilot salon"
        r = await client.post("/api/remotes/abc/remove", json={}, headers=auth)
        assert r.status == 400
        log = (await (await client.get("/api/actions", headers=auth)).json())["log"]
        assert "kanał 0: przełącz" in log[0]["text"]
    finally:
        await client.close()


async def test_runner_routes_node_event_to_remotes(tmp_path, matter_server):
    """Pełna droga przez prawdziwy klient WebSocket: zdarzenie `node_event` z atrapy serwera -> akcja."""
    import asyncio
    import contextlib

    from m2s_bridge import runner as runner_module
    from m2s_bridge.manager import Manager

    from conftest import make_node
    from test_manager import FakeMqtt

    matter_server.nodes = [make_node(on=False), {"node_id": REMOTE, **remote_node()}]
    manager = Manager(parse_config({"matter": {"url": matter_server.url}}), tmp_path / "devices.yaml", tmp_path / "supla" / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    task = asyncio.create_task(runner_module._matter_loop(manager))
    try:
        async with asyncio.timeout(3):
            while manager.remotes.find(REMOTE) is None or not manager.config.devices:
                await asyncio.sleep(0.02)
        manager.remote_call("set_bindings", REMOTE, {"I:short": {"target": 0, "action": "on"}})
        await matter_server.emit(
            "node_event",
            {"node_id": REMOTE, "endpoint_id": 1, "cluster_id": 59, "event_id": 1, "event_number": 5,
             "priority": 1, "timestamp": 1234, "timestamp_type": 0, "data": {"newPosition": 1}},
        )
        async with asyncio.timeout(3):
            while not any(c.get("command") == "device_command" for c in matter_server.commands):
                await asyncio.sleep(0.02)
        command = next(c for c in matter_server.commands if c.get("command") == "device_command")
        assert command["args"]["command_name"] == "On" and command["args"]["node_id"] == 1
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def test_e1743_partial_descriptor_and_early_event(tmp_path, runner, clock):
    svc = RemoteService(runner, RemoteStore(tmp_path / "remotes.json"), clock=clock, wall=clock)
    a, b = [zigbee_key(f"00:11:22:33:44:55:66:{i:02x}") for i in (1, 2)]
    svc.zigbee_event(a, {"endpoint_id": 1, "cluster_id": 6, "command": "on"}, "Salon")
    nodes = {a: {"attributes": {"0/40/3": "TRADFRI on/off switch"}},
             b: {"attributes": {"0/40/3": "E1743"}}}
    assert [r.node_id for r in svc.sync(nodes)] == [b]
    first, second = svc.view(nodes)["remotes"]
    assert first["name"] == "Salon" and first["last"]["key"] == "1:on"
    assert first["gestures"] == second["gestures"] and len(second["gestures"]) == 5
    assert second["model_label"] == "IKEA E1743" and second["last"] is None
    svc.remove(b)
    assert svc.sync(nodes) == [] and svc.find(b) is None

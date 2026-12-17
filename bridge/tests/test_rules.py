# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Reguły lokalne (rules.py) i okna godzinowe (window.py).

Stany urządzeń są syntetyczne (atrybuty Matter wpisane ręcznie), zegar i czas lokalny są wstrzykiwane.
Przypadki okien i progów odpowiadają zachowaniu bramki ESP (m2s_window.h, m2s_level.cpp).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from m2s_bridge import actions, rules, window
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.config import parse_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.rules import RuleEngine, RuleStore
from m2s_bridge.window import TimeWindow, WindowError


# --- okna godzinowe -----------------------------------------------------------------------------


def test_window_contains_like_esp():
    night = TimeWindow(22 * 60, 6 * 60, 0b0011111)  # pn-pt 22:00-6:00
    assert night.contains(4, 23 * 60)        # piątek 23:00
    assert night.contains(5, 5 * 60 + 59)    # sobota 5:59 - okno zaczęte w piątek
    assert not night.contains(5, 6 * 60)     # koniec już poza oknem
    assert not night.contains(0, 3 * 60)     # poniedziałek 3:00 - okno z niedzieli nie istnieje
    assert night.contains(1, 3 * 60)         # wtorek 3:00 - zaczęte w poniedziałek
    whole = TimeWindow(7 * 60, 7 * 60, 1 << 6)
    assert whole.length() == 1440 and whole.contains(6, 7 * 60) and whole.contains(0, 6 * 60 + 59)
    assert not whole.contains(6, 0) and not whole.contains(0, 7 * 60)  # okno należy do dnia, w którym się zaczyna
    day = TimeWindow(7 * 60 + 30, 8 * 60)
    assert day.contains(2, 7 * 60 + 30) and not day.contains(2, 8 * 60)
    assert not TimeWindow(0, 0, 0).contains(0, 0)


def test_window_text_and_parse():
    assert TimeWindow(22 * 60, 6 * 60, 0b0011111).text() == "22:00-6:00, pn-pt"
    assert TimeWindow(450, 480, 0b0010101).text() == "7:30-8:00, pn, śr, pt"
    assert TimeWindow(0, 0, 0b1100000).text() == "cała doba, sb, nd"
    assert TimeWindow(60, 120).text() == "1:00-2:00, codziennie"
    assert window.parse_time("24:00") == 0 and window.parse_time("7") == 420 and window.parse_time("07.30") == 450
    for bad in ("25:00", "7:60", "x", "24:01", 1440):
        with pytest.raises(WindowError):
            window.parse_time(bad)
    assert window.parse_window({"from": "22:00", "to": "6:00", "days": [0, 1, 2, 3, 4]}) == TimeWindow(1320, 360, 0x1F)
    assert window.parse_window(None) is None
    with pytest.raises(WindowError):
        window.parse_window({"from": "1:00", "to": "2:00", "days": []})


def test_window_uses_wall_clock_across_dst():
    warsaw = pytest.importorskip("zoneinfo").ZoneInfo("Europe/Warsaw")
    w = TimeWindow(2 * 60 + 30, 3 * 60)
    # 29.03.2026 - zmiana na czas letni: 2:00 -> 3:00, wskazanie 2:30 nie występuje; 1:59 i 3:00 poza oknem
    before = datetime(2026, 3, 29, 0, 59, tzinfo=timezone.utc).astimezone(warsaw)
    after = (before.astimezone(timezone.utc) + timedelta(minutes=1)).astimezone(warsaw)
    assert (before.hour, before.minute, after.hour) == (1, 59, 3)
    assert w.allows(before) is False and w.allows(after) is False
    # 25.10.2026 - powrót do czasu zimowego: 2:30 występuje dwa razy, za każdym razem w oknie
    first = datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc).astimezone(warsaw)
    second = datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).astimezone(warsaw)
    assert (first.hour, second.hour) == (2, 2) and w.allows(first) and w.allows(second)
    assert w.allows(datetime(1970, 1, 1, 2, 40)) is None  # zegar nieustawiony


# --- automat progu ------------------------------------------------------------------------------


def test_level_step_like_esp():
    st = rules.LevelState()
    step = lambda v, now=0.0, minutes=0: rules.level_step(st, v, "temperature", "above", 25.0, minutes, now)  # noqa: E731
    assert not step(26.0)                     # pierwsza wartość ponad progiem: punkt odniesienia, bez akcji
    assert st.state == rules.FIRED
    assert not step(24.8)                     # w histerezie (0,5 °C) - nadal „zadziałał”
    assert not step(24.4) and st.state == rules.NORMAL
    assert step(25.1)
    assert not step(25.5)
    st2 = rules.LevelState()
    step2 = lambda v, now: rules.level_step(st2, v, "power", "below", 5.0, 3, now)  # noqa: E731
    assert not step2(100.0, 0)
    assert not step2(2.0, 10)                 # odliczanie 3 min
    assert not step2(None, 60) and st2.state == rules.NORMAL  # brak danych przerywa odliczanie
    assert not step2(2.0, 70)
    assert not step2(2.0, 70 + 179)
    assert step2(2.0, 70 + 180)
    assert rules.hysteresis("power", 2000) == 100 and rules.hysteresis("power", 5) == 1
    assert rules.hysteresis("current", 0.2) == 0.05 and rules.hysteresis("voltage", 250) == 2.5


# --- silnik reguł na prawdziwym BridgeCore --------------------------------------------------------


class Sender:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None, **_):
        if self.fail:
            from m2s_bridge.matter_client import MatterError

            raise MatterError(3, "Node is not ready")
        self.calls.append((node_id, cluster_id, command_name))

    async def write_attribute(self, *args):
        return None


async def published(*_args):
    return None


class Clock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


DEVICES = [
    {"name": "ruch", "node_id": 3, "endpoint": 1, "type": "motion", "supla_channel": 0},
    {"name": "gniazdko", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 1},
    {"name": "lampa", "node_id": 2, "endpoint": 1, "type": "light_cct", "supla_channel": 2},
    {"name": "tryb_nocny", "type": "virtual_switch", "supla_channel": 3},
    {"name": "wakacje", "type": "virtual_switch", "supla_channel": 4},
    {"name": "termometr", "node_id": 4, "endpoint": 1, "type": "thermo", "supla_channel": 5},
    {"name": "licznik", "node_id": 1, "endpoint": 2, "type": "meter", "supla_channel": 6, "measurements": ["power"]},
    {"name": "okno", "node_id": 5, "endpoint": 1, "type": "contact", "supla_channel": 7},
]


def nodes(motion=0, plug=False, temperature=2100, power=0, contact=True):
    return [
        {"node_id": 1, "available": True, "attributes": {"1/6/0": plug, "2/144/8": power}},
        {"node_id": 2, "available": True, "attributes": {"1/6/0": False, "1/8/0": 127, "1/768/7": 300}},
        {"node_id": 3, "available": True, "attributes": {"1/1030/0": motion}},
        {"node_id": 4, "available": True, "attributes": {"1/1026/0": temperature}},
        {"node_id": 5, "available": True, "attributes": {"1/69/0": contact}},
    ]


class Env:
    def __init__(self, core, engine, sender, clock, moment) -> None:
        self.core, self.engine, self.sender, self.clock, self.moment = core, engine, sender, clock, moment

    async def attr(self, node_id: int, path: str, value) -> None:
        await self.core.handle_event("attribute_updated", [node_id, path, value])
        await self.engine.idle()

    async def tick(self, seconds: float = 0.0) -> None:
        self.clock.now += seconds
        self.engine.tick()
        await self.engine.idle()


@pytest.fixture
async def env(tmp_path):
    core = BridgeCore(parse_config({"devices": DEVICES}), published)
    sender = Sender()
    await core.matter_connected(sender, nodes())
    clock = Clock()
    moment = {"now": datetime(2026, 12, 16, 12, 0)}  # środa 12:00
    engine = RuleEngine(actions.ActionRunner(core, clock=clock), RuleStore(tmp_path / "rules.json"),
                        clock=clock, local_time=lambda: moment["now"], wall=clock)
    core.change_listeners.append(engine.evaluate)
    engine.evaluate()  # punkt odniesienia z bieżących stanów
    return Env(core, engine, sender, clock, moment)


async def test_motion_turns_on_plug_without_startup_storm(env):
    env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "on"})
    await env.tick()
    assert env.sender.calls == []  # bieżący stan po starcie nie wyzwala reguły
    await env.attr(3, "1/1030/0", 1)
    assert env.sender.calls == [(1, 6, "On")]
    await env.attr(3, "1/1030/0", 1)  # bez zmiany: nic
    await env.attr(3, "1/1030/0", 0)
    assert len(env.sender.calls) == 1
    assert "wykryto ruch -> kanał 1 (gniazdko): włącz" in env.engine.log.view()[0]["text"]


async def test_first_value_after_unavailability_is_compared_with_last_known(env):
    env.engine.save_rule({"source": 7, "event": "off", "target": 1, "action": "on"})
    env.core.nodes[5]["available"] = False
    await env.attr(5, "1/69/0", True)
    await env.tick()
    env.core.nodes[5]["available"] = True
    await env.attr(5, "1/69/0", False)  # okno otwarte w czasie niedostępności czujnika
    assert env.sender.calls == [(1, 6, "On")]


async def test_condition_and_window(env):
    env.engine.save_rule({"source": 0, "event": "on", "target": 2, "action": "level", "value": 20,
                          "condition": {"channel": 3, "state": 1}, "window": {"from": "22:00", "to": "6:00"}})
    await env.attr(3, "1/1030/0", 1)
    await env.attr(3, "1/1030/0", 0)
    assert env.sender.calls == []  # tryb nocny wyłączony
    await env.engine.runner.run(3, "on")
    await env.attr(3, "1/1030/0", 1)
    assert env.sender.calls == []  # 12:00 - poza oknem
    await env.attr(3, "1/1030/0", 0)
    env.moment["now"] = datetime(2026, 12, 16, 23, 15)
    await env.attr(3, "1/1030/0", 1)
    assert env.sender.calls == [(2, 8, "MoveToLevelWithOnOff")]


async def test_auto_off_waits_while_motion_continues(env):
    env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "on", "auto_off": 60})
    await env.attr(3, "1/1030/0", 1)
    await env.tick(61)
    assert env.sender.calls == [(1, 6, "On")]  # ruch nadal wykryty: czekamy dalej
    await env.attr(3, "1/1030/0", 0)
    await env.tick(30)
    await env.attr(3, "1/1030/0", 1)  # ponowne wyzwolenie przedłuża czas
    await env.attr(3, "1/1030/0", 0)
    await env.tick(50)
    assert [c[2] for c in env.sender.calls] == ["On", "On"]
    await env.tick(11)
    assert [c[2] for c in env.sender.calls] == ["On", "On", "Off"]
    assert "wyłączenie po 60 s" in env.engine.log.view()[0]["text"]


async def test_failed_action_is_retried_and_change_cancels(env):
    env.engine.save_rule({"source": 7, "event": "off", "target": 1, "action": "toggle"})
    env.sender.fail = True
    await env.attr(5, "1/69/0", False)
    await env.tick(5)
    await env.tick(5)
    assert env.sender.calls == []
    env.sender.fail = False
    await env.tick(5)
    assert env.sender.calls == [(1, 6, "On")]
    await env.tick(5)
    assert len(env.sender.calls) == 1  # po udanym wykonaniu bez ponowień
    env.sender.fail = True
    await env.attr(5, "1/69/0", True)
    await env.attr(5, "1/69/0", False)
    await env.attr(5, "1/69/0", True)   # stan źródła się zmienił: ponowienia anulowane
    env.sender.fail = False
    await env.tick(10)
    assert len(env.sender.calls) == 1


async def test_retry_gives_up_after_two_minutes(env):
    env.engine.save_rule({"source": 7, "event": "off", "target": 1, "action": "on"})
    env.sender.fail = True
    await env.attr(5, "1/69/0", False)
    for _ in range(30):
        await env.tick(5)
    env.sender.fail = False
    await env.tick(5)
    assert env.sender.calls == []
    assert any("porzucone" in e["text"] for e in env.engine.log.view())


async def test_virtual_switch_chain_and_loop_protection(env):
    env.engine.save_rule({"source": 3, "event": "on", "target": 4, "action": "on"})
    with pytest.raises(ValueError, match="pętlę"):
        env.engine.save_rule({"source": 4, "event": "on", "target": 3, "action": "off"})
    with pytest.raises(ValueError, match="własnym"):
        env.engine.save_rule({"source": 3, "event": "on", "target": 3, "action": "off"})
    with pytest.raises(ValueError, match="już jest"):
        env.engine.save_rule({"source": 3, "event": "on", "target": 4, "action": "on"})
    env.engine.save_rule({"source": 4, "event": "on", "target": 1, "action": "on"})  # łańcuch bez pętli wolno
    await env.engine.runner.run(3, "on")
    await env.engine.idle()
    await env.engine.idle()
    assert env.core.state_of(env.engine.runner.target(4)) == 1
    assert env.sender.calls == [(1, 6, "On")]


async def test_validation_messages(env):
    with pytest.raises(ValueError, match="nie ma stanu dwustanowego"):
        env.engine.save_rule({"source": 5, "event": "on", "target": 1, "action": "on"})
    with pytest.raises(ValueError, match="nie obsługuje"):
        env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "brighter"})
    with pytest.raises(ValueError, match="warunku"):
        env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "on", "condition": {"channel": 1, "state": 1}})
    with pytest.raises(ValueError, match="nie mierzy"):
        env.engine.save_level_rule({"source": 0, "measure": "temperature", "direction": "above", "level": 25, "target": 1, "action": "on"})
    with pytest.raises(ValueError, match="zakresem"):
        env.engine.save_level_rule({"source": 5, "measure": "humidity", "direction": "above", "level": 120, "target": 1, "action": "on"})
    with pytest.raises(ValueError, match="wyłącz"):
        env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "off", "auto_off": 10})


async def test_level_rule_with_duration_and_hysteresis(env):
    rule = env.engine.save_level_rule({"source": 5, "measure": "temperature", "direction": "above", "level": "22,5",
                                       "minutes": 2, "target": 1, "action": "on"})
    assert rule.level == 22.5
    await env.tick(1)                       # 21 °C: punkt odniesienia
    await env.attr(4, "1/1026/0", 2300)
    await env.tick(1)
    await env.tick(60)
    assert env.sender.calls == []
    await env.tick(60)
    assert env.sender.calls == [(1, 6, "On")]
    assert "(teraz 23,0 °C)" in env.engine.log.view()[0]["text"]
    await env.attr(4, "1/1026/0", 2210)   # w histerezie
    await env.tick(1)
    await env.attr(4, "1/1026/0", 2300)
    await env.tick(200)
    assert len(env.sender.calls) == 1
    await env.attr(4, "1/1026/0", 2190)   # za histerezą: uzbrojona ponownie
    await env.tick(1)
    await env.attr(4, "1/1026/0", 2300)
    await env.tick(1)
    await env.tick(121)
    assert len(env.sender.calls) == 2


async def test_meter_power_below(env):
    env.engine.save_level_rule({"source": 6, "measure": "power", "direction": "below", "level": 5, "target": 3, "action": "on"})
    await env.attr(1, "2/144/8", 1_500_000)   # 1500 W - pralka pracuje (pierwsza wartość)
    await env.tick(1)
    await env.attr(1, "2/144/8", 2_000)       # 2 W
    await env.tick(1)
    assert env.core.state_of(env.engine.runner.target(3)) == 1


async def test_flood_protection_pauses_rule(env):
    env.engine.save_rule({"source": 7, "event": "off", "target": 1, "action": "toggle"})
    for _ in range(25):
        await env.attr(5, "1/69/0", True)
        await env.attr(5, "1/69/0", False)
    fired = len(env.sender.calls)
    assert fired == 19  # 20. uruchomienie w ciągu minuty wstrzymuje regułę
    assert any("wstrzymana" in e["text"] for e in env.engine.log.view())


async def test_loop_from_file_is_disabled_at_load_with_reason(env, tmp_path):
    """L4: pętla w pliku (edycja ręczna, import, odtworzenie kopii) nie zatrzymuje startu - reguła zamykająca
    pętlę jest wyłączona z widocznym powodem, a włączenie jej z panelu jest odrzucane."""
    path = tmp_path / "loop.json"
    path.write_text(json.dumps({"version": 1, "rules": [
        {"id": "ra", "source": 3, "event": "on", "target": 4, "action": "on"},
        {"id": "rb", "source": 4, "event": "on", "target": 3, "action": "off"},
        {"id": "rc", "source": 1, "event": "on", "target": 1, "action": "off"},
        {"id": "rd", "source": 4, "event": "on", "target": 1, "action": "on"},
    ]}), encoding="utf-8")
    before = path.read_bytes()
    engine = RuleEngine(env.engine.runner, RuleStore(path), clock=env.clock)
    assert [(r.id, r.enabled) for r in engine.rules] == [("ra", True), ("rb", False), ("rc", False), ("rd", True)]
    view = {r["id"]: r for r in engine.view()["rules"]}
    assert "pętlę" in view["rb"]["blocked"] and "pętlę" in view["rc"]["blocked"] and view["ra"]["blocked"] is None
    assert path.read_bytes() == before                                  # start nie zapisuje pliku
    with pytest.raises(ValueError, match="pętlę"):
        engine.set_enabled("rb", True)
    assert not engine._find("rb").enabled
    engine.set_enabled("ra", False)
    engine.set_enabled("rb", True)                                       # bez „ra” pętli już nie ma
    assert engine._find("rb").enabled and engine.view()["rules"][1]["blocked"] is None


async def test_duplicate_ids_get_new_ids_so_loop_blocking_hits_the_right_rule(env, tmp_path):
    """Powtórzony identyfikator: blokada pętli wyłączała pierwszą regułę o tym id zamiast tej zamykającej pętlę."""
    path = tmp_path / "dup.json"
    path.write_text(json.dumps({"version": 1, "rules": [
        {"id": "rx", "source": 3, "event": "on", "target": 4, "action": "on"},
        {"id": "rx", "source": 4, "event": "on", "target": 3, "action": "off"},
    ]}), encoding="utf-8")
    engine = RuleEngine(env.engine.runner, RuleStore(path), clock=env.clock)
    first, second = engine.rules
    assert first.id == "rx" and second.id != "rx"
    assert first.enabled and not second.enabled and second.id in engine.blocked


async def test_store_roundtrip_enable_test_remove(env, tmp_path):
    rule = env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "on", "window": {"from": 60, "to": 120, "days": 3}})
    level = env.engine.save_level_rule({"source": 5, "measure": "temperature", "direction": "below", "level": 18, "target": 3, "action": "on"})
    data = json.loads((tmp_path / "rules.json").read_text(encoding="utf-8"))
    assert data["rules"][0]["window"] == {"from": 60, "to": 120, "days": 3}
    again = RuleEngine(env.engine.runner, RuleStore(tmp_path / "rules.json"))
    assert [r.id for r in again.rules] == [rule.id] and again.level_rules[0].level == 18
    env.engine.set_enabled(rule.id, False)
    await env.attr(3, "1/1030/0", 1)
    assert env.sender.calls == []
    env.engine.test(rule.id)  # próba: bez warunku i okna, także wyłączona reguła
    await env.engine.idle()
    assert env.sender.calls == [(1, 6, "On")]
    view = env.engine.view()
    assert view["rules"][0]["extra"] == ["1:00-2:00, pn, wt"] and not view["rules"][0]["enabled"]
    assert view["level_rules"][0]["text"].startswith("kanał 5 (termometr): temperatura poniżej 18,0 °C")
    env.engine.remove(level.id)
    assert env.engine.level_rules == []
    with pytest.raises(ValueError):
        env.engine.remove("brak")


async def test_forget_channel_removes_rules(env):
    env.engine.save_rule({"source": 3, "event": "on", "target": 1, "action": "on"})
    env.engine.save_rule({"source": 0, "event": "on", "target": 1, "action": "on", "condition": {"channel": 3, "state": 1}})
    env.engine.save_rule({"source": 0, "event": "off", "target": 1, "action": "off"})
    assert env.engine.forget_channel(3) == 2
    assert [r.event for r in env.engine.rules] == ["off"]


async def test_change_listener_reports_changes(env):
    changes = []
    env.engine.change_listeners.append(lambda ch, kind, value: changes.append((ch, kind, value)))
    await env.attr(5, "1/69/0", False)
    await env.engine.runner.run(4, "on")
    assert changes == [(7, "contact", 0), (4, "virtual_switch", 1)]


async def test_manager_and_web_rules_api(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    from test_manager import FakeClient, FakeMqtt

    manager = Manager(parse_config({"devices": DEVICES}), tmp_path / "devices.yaml", tmp_path / "supla" / "s.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, nodes())
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        r = await client.post("/api/rules", json={"source": 0, "event": "on", "target": 1, "action": "on"})
        rule_id = (await r.json())["id"]
        r = await client.post("/api/rules", json={"source": 0, "event": "on", "target": 1, "action": "on"})
        assert r.status == 400 and (await r.json())["error"] == "taka reguła już jest"
        r = await client.post("/api/level-rules", json={"source": 5, "measure": "temperature", "direction": "above",
                                                         "level": 30, "target": 1, "action": "off", "window": {"from": "25:00"}})
        assert r.status == 400 and "godzina" in (await r.json())["error"]
        assert (await client.post(f"/api/rules/{rule_id}/enable", json={"enabled": False})).status == 200
        assert (await client.post(f"/api/rules/{rule_id}/test", json={})).status == 200
        await manager.rules.idle()
        assert manager.matter_client.calls[-1] == ("device_command", (1, 1, 6, "On"))
        view = await (await client.get("/api/actions")).json()
        assert view["rules"]["rules"][0]["id"] == rule_id and view["rules"]["measures"]["power"]["unit"] == "W"
        assert (await client.post(f"/api/rules/{rule_id}/remove", json={})).status == 200
        # usunięty kanał wirtualny zabiera swoje reguły
        r = await client.post("/api/rules", json={"source": 3, "event": "on", "target": 1, "action": "on"})
        assert r.status == 200
        await manager.remove_virtual("tryb_nocny")
        assert manager.rules.rules == []
    finally:
        await client.close()

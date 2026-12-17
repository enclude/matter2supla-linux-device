# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Powiadomienia Pushover (notify.py) - bez sieci: atrapa serwera Pushover na 127.0.0.1.

Klucze są zmyślone (30 znaków), stany urządzeń syntetyczne, zegar i czas lokalny wstrzykiwane.
"""

from __future__ import annotations

import json
import logging
import os
import stat
from datetime import datetime

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from m2s_bridge import logs, notify
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.config import parse_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.notify import NotifyError, NotifyService

TOKEN = "a" * 26 + "T0K1"
USER = "u" * 26 + "U5E2"


class Clock:
    def __init__(self) -> None:
        self.now = 10_000.0

    def __call__(self) -> float:
        return self.now


class FakePushover:
    """Serwer udający api.pushover.net: zapisuje formularze, odpowiada ustalonym kodem."""

    def __init__(self) -> None:
        self.received: list[dict[str, str]] = []
        self.status = 200
        app = web.Application()
        app.router.add_post("/1/messages.json", self._handle)
        self.server = TestServer(app)

    async def _handle(self, request: web.Request) -> web.Response:
        self.received.append(dict(await request.post()))
        if self.status == 200:
            return web.json_response({"status": 1, "request": "x"})
        return web.json_response({"status": 0, "errors": ["application token is invalid"]}, status=self.status)

    @property
    def url(self) -> str:
        return str(self.server.make_url("/1/messages.json"))


@pytest.fixture
async def pushover():
    fake = FakePushover()
    await fake.server.start_server()
    yield fake
    await fake.server.close()


async def no_sleep(_seconds):
    return None


async def published(*_args):
    return None


DEVICES = [
    {"name": "zalanie", "caption": "Zalanie łazienka", "node_id": 3, "endpoint": 1, "type": "leak", "supla_channel": 0},
    {"name": "gniazdko", "caption": "Pralka", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 1},
    {"name": "licznik", "node_id": 1, "endpoint": 2, "type": "meter", "supla_channel": 2, "measurements": ["power"]},
]


@pytest.fixture
async def env(tmp_path, pushover):
    core = BridgeCore(parse_config({"devices": DEVICES}), published)
    await core.matter_connected(object(), [
        {"node_id": 1, "available": True, "attributes": {"1/6/0": False, "2/144/8": 0}},
        {"node_id": 3, "available": True, "attributes": {"1/69/0": False, "0/47/12": 160}},
    ])
    clock = Clock()
    moment = {"now": datetime(2026, 12, 16, 12, 0)}
    service = NotifyService(tmp_path, core, clock=clock, local_time=lambda: moment["now"], wall=clock,
                            url=pushover.url, sleep=no_sleep)
    service.channel_label = lambda ch: {0: "Zalanie łazienka", 1: "Pralka", 2: "Pralka - licznik"}.get(ch, f"Kanał {ch}")
    service.node_label = lambda n: {1: "Pralka", 3: "Zalanie łazienka"}.get(n, f"węzeł {n}")
    service.nodes_in_use = lambda: {1, 3}
    service.set_account(TOKEN, USER, "telefon")
    return service, core, clock, moment, pushover


def test_keys_validation_and_secret_file(tmp_path):
    service = NotifyService(tmp_path)
    with pytest.raises(NotifyError, match="30 znaków"):
        service.set_account("short", USER, None)
    with pytest.raises(NotifyError, match="urządzenia"):
        service.set_account(TOKEN, USER, "zła nazwa!")
    service.set_account(TOKEN, USER, "")
    path = tmp_path / "pushover.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8"))["token"] == TOKEN
    view = service.view()
    assert view["token_hint"] == "…T0K1" and view["user_hint"] == "…U5E2"
    assert TOKEN not in json.dumps(view) and USER not in json.dumps(view)
    assert TOKEN not in repr(service.account)
    assert logs.clean(f"x {TOKEN} y") == "x (ukryte) y"
    # puste pole = bez zmiany
    service.set_account("", "", "kuchnia")
    assert service.account.token == TOKEN and service.account.device == "kuchnia"
    again = NotifyService(tmp_path)
    assert again.account.user == USER
    again.clear_account()
    assert not path.exists() and not again.view()["configured"]


def test_unreadable_secret_file_does_not_leak(tmp_path, caplog):
    (tmp_path / "pushover.json").write_text("{" + TOKEN, encoding="utf-8")
    with caplog.at_level(logging.ERROR):
        service = NotifyService(tmp_path)
    assert not service.account.configured
    assert TOKEN not in caplog.text


async def test_test_message_and_form_fields(env):
    service, _, _, _, pushover = env
    service.test()
    await service.drain()
    [form] = pushover.received
    assert form == {"token": TOKEN, "user": USER, "device": "telefon", "title": "Matter2Supla", "priority": "0",
                    "message": "Wiadomość próbna z bramki Matter2Supla."}
    assert service.status["sent"] == 1


async def test_nothing_sent_without_account(tmp_path, pushover):
    service = NotifyService(tmp_path, url=pushover.url)
    with pytest.raises(NotifyError):
        service.test()
    service.on_radio("missing", {"name": "Pudełko"})
    await service.drain()
    assert pushover.received == []


async def test_leak_and_sensor_rule_with_gap(env):
    service, _, clock, _, pushover = env
    service.save_rule({"type": "sensor", "source": 1, "event": "on", "priority": 1, "text": "Pralka włączona"},
                      {1: next(d for d in env[1].devices if d.supla_channel == 1)}, remotes_stub())
    service.on_sensor(0, "leak", 1)
    service.on_sensor(1, "onoff", 1)
    clock.now += 30
    service.on_sensor(1, "onoff", 1)  # odstęp 60 s między powiadomieniami reguły
    clock.now += 31
    service.on_sensor(1, "onoff", 1)
    await service.drain()
    assert [(f["message"], f["priority"]) for f in pushover.received] == [
        ("Zalanie łazienka: wykryto wodę", "1"), ("Pralka włączona", "1"), ("Pralka włączona", "1")]


def remotes_stub():
    class Stub:
        def find(self, node_id):
            return None
    return Stub()


async def test_offline_grouped_after_minutes_and_back(env):
    service, core, clock, _, pushover = env
    service.update_settings({"offline_min": 10})
    service.tick()
    core.nodes[1]["available"] = False
    core.nodes[3]["available"] = False
    clock.now += 5
    service.tick()  # 5 min ciszy po starcie i 10 min niedostępności jeszcze nie minęło
    clock.now += 9 * 60
    service.tick()
    assert service._queue.empty()
    clock.now += 61
    service.tick()
    core.nodes[1]["available"] = True
    clock.now += 6
    service.tick()
    clock.now += 6
    service.tick()
    await service.drain()
    assert [f["message"] for f in pushover.received] == [
        "Urządzenia niedostępne od 10 min: Pralka, Zalanie łazienka", "Urządzenie znów dostępne: Pralka"]
    assert pushover.received[1]["priority"] == "-1"


async def test_battery_low_once_and_rearm(env):
    service, core, clock, _, pushover = env
    core.nodes[3]["attributes"]["0/47/12"] = 20  # 10%
    service.tick()
    clock.now += 6
    service.tick()
    core.nodes[3]["attributes"]["0/47/12"] = 44  # 22% - poniżej progu + 10
    clock.now += 6
    service.tick()
    core.nodes[3]["attributes"]["0/47/12"] = 50  # 25%: uzbrojone ponownie
    clock.now += 6
    service.tick()
    core.nodes[3]["attributes"]["0/47/12"] = 20
    clock.now += 6
    service.tick()
    await service.drain()
    assert [f["message"] for f in pushover.received] == ["Słaba bateria: Zalanie łazienka (10%)"] * 2


async def test_level_rule_text(env):
    service, core, clock, _, pushover = env
    channels = {d.supla_channel: d for d in core.devices}
    service.save_rule({"type": "level", "source": 2, "measure": "power", "direction": "below", "level": 5, "minutes": 0}, channels, remotes_stub())
    core.nodes[1]["attributes"]["2/144/8"] = 800_000
    service.tick()
    core.nodes[1]["attributes"]["2/144/8"] = 1_000
    clock.now += 6
    service.tick()
    await service.drain()
    assert pushover.received[0]["message"] == "Pralka - licznik: moc czynna 1,0 W (poniżej 5,0 W)"
    with pytest.raises(NotifyError, match="nie mierzy"):
        service.save_rule({"type": "level", "source": 1, "measure": "power", "direction": "below", "level": 5}, channels, remotes_stub())


async def test_update_once_per_version_in_daytime(env):
    service, _, clock, moment, pushover = env
    service.version_info = lambda: {"latest": "0.9.0", "update_available": True}
    moment["now"] = datetime(2026, 12, 16, 22, 0)
    service.tick()
    assert service._queue.empty()
    moment["now"] = datetime(2026, 12, 17, 9, 0)
    clock.now += 6
    service.tick()
    clock.now += 6
    service.tick()
    await service.drain()
    assert len(pushover.received) == 1 and "0.9.0" in pushover.received[0]["message"]
    assert json.loads((service._settings_path).read_text(encoding="utf-8"))["update_reported"] == "0.9.0"


async def test_radio_start_and_supla_events(env):
    service, _, clock, _, pushover = env
    service.update_settings({"events": {"start": True}})
    service.started("1.2.3")
    service.on_radio("missing", {"id": "aabbccddeeff", "name": "Pudełko salon"})
    service.on_radio("token_rejected", {"name": "Pudełko salon"})
    service.supla_error = lambda: "Konflikt kanałów"
    service.tick()
    clock.now += 60
    service.tick()
    clock.now += 61
    service.tick()
    clock.now += 10
    service.tick()  # ten sam błąd: bez powtórki
    await service.drain()
    assert [(f["message"], f["priority"]) for f in pushover.received] == [
        ("Łącznik Matter2Supla uruchomiony (wersja 1.2.3).", "-1"),
        ("Pudełko radiowe „Pudełko salon” zniknęło z sieci.", "0"),
        ("Pudełko radiowe „Pudełko salon” odrzuca token bramki - zostało przejęte przez kogoś innego.", "1"),
        ("SUPLA: Konflikt kanałów", "0"),
    ]


async def test_disabled_events_and_master_switch(env):
    service, _, _, _, pushover = env
    service.update_settings({"events": {"radio": False, "leak": False}})
    service.on_radio("missing", {"name": "x"})
    service.on_sensor(0, "leak", 1)
    service.update_settings({"enabled": False})
    service.started("1")
    await service.drain()
    assert pushover.received == []
    with pytest.raises(NotifyError):
        service.update_settings({"offline_min": 0})


async def test_quiet_hours_lower_normal_priority(env):
    service, _, _, moment, pushover = env
    service.update_settings({"quiet": {"from": "22:00", "to": "7:00"}})
    moment["now"] = datetime(2026, 12, 16, 23, 30)
    service.on_radio("missing", {"name": "A"})          # zwykły -> cichy
    service.on_radio("token_rejected", {"name": "A"})   # wysoki zostaje
    await service.drain()
    assert [f["priority"] for f in pushover.received] == ["-1", "1"]
    assert service.view()["quiet_text"] == "22:00-7:00, codziennie"


async def test_alarm_priority_adds_retry(env):
    service, core, _, _, pushover = env
    channels = {d.supla_channel: d for d in core.devices}
    rule = service.save_rule({"type": "sensor", "source": 0, "event": "on", "priority": 2}, channels, remotes_stub())
    service.test(rule.id)
    await service.drain()
    form = pushover.received[0]
    assert form["priority"] == "2" and form["retry"] == "60" and form["expire"] == "1800"
    assert form["message"] == "Zalanie łazienka: wykryto wodę (próba)"


async def test_4xx_blocks_until_test_succeeds(env):
    service, _, _, _, pushover = env
    pushover.status = 400
    service.on_radio("missing", {"name": "A"})
    await service.drain()
    assert service.status["blocked"] and "application token is invalid" in service.status["last_error"]
    assert len(pushover.received) == 1  # 4xx: bez ponowień
    pushover.status = 200
    service.on_radio("missing", {"name": "B"})
    await service.drain()
    assert len(pushover.received) == 1 and service.status["dropped"] == 1
    service.test()
    await service.drain()
    assert not service.status["blocked"] and len(pushover.received) == 2


async def test_5xx_retried_three_times(env):
    service, _, _, _, pushover = env
    pushover.status = 503
    service.on_radio("missing", {"name": "A"})
    await service.drain()
    assert len(pushover.received) == 3 and service.status["failed"] == 1 and not service.status["blocked"]


async def test_hour_limit_and_queue(env):
    service, _, clock, _, pushover = env
    for i in range(notify.QUEUE_LEN + 3):
        service.on_radio("missing", {"name": str(i)})
    assert service.status["dropped"] == 3  # kolejka 8 wiadomości
    await service.drain()
    service._sent_times.extend([clock.now] * notify.HOUR_LIMIT)
    service.on_radio("missing", {"name": "x"})
    service.on_radio("missing", {"name": "y"})
    clock.now += 3601
    service.on_radio("missing", {"name": "z"})
    await service.drain()
    assert [f["message"] for f in pushover.received[-2:]] == [
        "Pominięto powiadomień: 2 (limit 240 na godzinę).", "Pudełko radiowe „z” zniknęło z sieci."]


async def test_remote_gesture_rule_via_manager(tmp_path, pushover):
    from m2s_bridge.manager import Manager, ManagerError

    from test_manager import FakeClient, FakeMqtt
    from test_remotes import remote_node

    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "s.yaml", "s", "m")
    manager.notify._url = pushover.url
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, [{"node_id": 7, **remote_node()}])
    await manager.auto_add()
    manager.notify_call("set_account", TOKEN, USER, None)
    with pytest.raises(ManagerError, match="gestu"):
        manager.notify_call("save_rule", {"type": "remote", "node_id": 7, "gesture": "X:short"})
    manager.notify_call("save_rule", {"type": "remote", "node_id": 7, "gesture": "O:double", "text": "Dzwonek"})
    manager.remotes.switch_event(manager.remotes.find(7), 1, 6, 2)  # MultiPressComplete, 2 naciśnięcia
    await manager.notify.drain()
    assert pushover.received[0]["message"] == "Dzwonek"
    view = manager.actions_view()["notify"]
    assert view["rules"][0]["description"] == "BILRESA: O podwójnie"
    assert 7 in manager._watched_nodes()


async def test_web_notify_api_never_returns_keys(tmp_path):
    from aiohttp.test_utils import TestClient

    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "s.yaml", "s", "m")
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        r = await client.post("/api/notify/account", json={"token": "zly", "user": USER})
        assert r.status == 400 and "30 znaków" in (await r.json())["error"]
        r = await client.post("/api/notify/account", json={"token": TOKEN, "user": USER, "device": ""})
        assert r.status == 200
        text = await (await client.get("/api/actions")).text()
        assert TOKEN not in text and USER not in text
        assert json.loads(text)["notify"]["token_hint"] == "…T0K1"
        r = await client.post("/api/notify/settings", json={"battery_pct": 20, "quiet": {"from": "22:00", "to": "6:00", "days": 127}})
        assert r.status == 200 and manager.notify.settings.battery_pct == 20
        assert (await client.post("/api/notify/rules/brak/remove", json={})).status == 400
        assert (await client.post("/api/notify/account/clear", json={})).status == 200
        assert not (tmp_path / "pushover.json").exists()
    finally:
        await client.close()


async def test_device_update_events(env):
    from m2s_bridge.device_updates import Result

    service, _, _, _, pushover = env
    service.on_device_update("available", [("Lampa", "1.1.0"), ("Pilot", "1.8.7")])
    service.on_device_update("result", Result(3, "Lampa", True, "zaktualizowano do wersji 1.1.0", 0.0))
    service.on_device_update("result", Result(4, "Pilot", False, "urządzenie przerwało aktualizację", 0.0))
    await service.drain()
    assert [(f["message"], f["priority"]) for f in pushover.received] == [
        ("Dostępne aktualizacje urządzeń: Lampa (1.1.0), Pilot (1.8.7). Aktualizacja tylko z panelu, zakładka „Aktualizacje”.", "-1"),
        ("Aktualizacja urządzenia Lampa: zaktualizowano do wersji 1.1.0.", "-1"),
        ("Aktualizacja urządzenia Pilot: urządzenie przerwało aktualizację.", "0"),
    ]
    service.update_settings({"events": {"device_update": False}})
    service.on_device_update("available", [("Lampa", "1.2.0")])
    await service.drain()
    assert len(pushover.received) == 3


async def test_radio_certificate_events_notify(env):
    """Zdarzenia pudełka cert_changed i legacy też dają powiadomienie (wcześniej były pomijane)."""
    service, _, _, _, pushover = env
    service.on_radio("cert_changed", {"name": "Pudełko salon"})
    service.on_radio("legacy", {"name": "Pudełko salon"})
    await service.drain()
    texts = [f["message"] for f in pushover.received]
    assert any("inny certyfikat" in t for t in texts) and any("bez HTTPS" in t for t in texts)

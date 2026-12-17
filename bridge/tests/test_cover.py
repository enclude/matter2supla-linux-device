# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Rolety Matter (WindowCovering).

Nie ma zrzutu diagnostycznego prawdziwej rolety: atrybuty węzła są zbudowane ręcznie według
specyfikacji klastra WindowCovering (0x0102) i tego, jak matterjs-server podaje atrybuty
(klucze "endpoint/klaster/atrybut" dziesiętnie, bitmapy jako liczby, null jako None).
"""

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import cover
from m2s_bridge.config import Device, load_config, parse_config
from m2s_bridge.core import BridgeCore
from m2s_bridge.manager import Manager, ManagerError, onoff_endpoints
from m2s_bridge.matter_client import MatterError
from m2s_bridge.supla_config import build_supla_config, check_lock, lock_entries
from m2s_bridge.web import create_app

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_manager import FakeClient, FakeMqtt

COVER = Device(name="roleta", node_id=7, endpoint=1, type="cover", supla_channel=0)
STATE = "m2s/7/1/cover/state"
SET = "m2s/7/1/cover/set"
LIFT_PA_LF = 0x1 | 0x4  # FeatureMap: podnoszenie + znana pozycja


def cover_node(node_id=7, available=True, onoff=False, **attributes):
    """Roleta w stylu Sonoff MINI-RBS: endpoint 1 z WindowCovering (i opcjonalnie OnOff)."""
    attrs = {
        "0/40/1": "Example",
        "0/40/3": "Roller Shutter",
        "1/29/0": [{"0": 514, "1": 2}],  # typ urządzenia Window Covering
        "1/29/1": [3, 29, 258],
        "1/3/0": 0,  # Identify
        "1/258/7": 0x1,  # ConfigStatus: Operational
        "1/258/8": 40,
        "1/258/10": 0,
        "1/258/14": 4000,
        "1/258/23": 0,
        "1/258/65532": LIFT_PA_LF,
    }
    if onoff:
        attrs["1/29/1"] = [3, 6, 29, 258]
        attrs["1/6/0"] = False
    for key, value in attributes.items():
        attrs[key.replace("_", "/")] = value
    return {"node_id": node_id, "available": available, "attributes": attrs}


class Sender:
    def __init__(self, error=None):
        self.sent = []
        self.error = error

    async def device_command(self, node_id, endpoint_id, cluster_id, command_name, payload=None):
        self.sent.append((node_id, endpoint_id, cluster_id, command_name, payload))
        if self.error:
            raise self.error


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload, retain))


async def make_core(node=None, sender=None):
    recorder = Recorder()
    core = BridgeCore(parse_config({}), recorder)
    core.set_devices([COVER])
    core.recorder, core.sender = recorder, sender or Sender()
    await core.matter_connected(core.sender, [node or cover_node()])
    return core


# --- przeliczenia (cover.py) -----------------------------------------------------


def test_cover_endpoints_from_server_list_or_attributes():
    assert cover.endpoints(cover_node()["attributes"]) == [1]
    # sama lista klastrów wystarcza (atrybuty klastra jeszcze nie dotarły)
    assert cover.endpoints({"2/29/1": [6, 258]}) == [2]
    # sam atrybut klastra też
    assert cover.endpoints({"3/258/10": 0}) == [3]
    # gniazdko nie jest roletą, endpoint 0 się nie liczy
    assert cover.endpoints({"1/29/1": [6], "1/6/0": True, "0/29/1": [258]}) == []
    assert cover.is_cover_endpoint(cover_node()["attributes"], 1)


def test_position_prefers_percent100ths_and_rounds():
    attrs = cover_node()["attributes"]
    assert cover.position(attrs, 1) == 40
    assert cover.position({**attrs, "1/258/14": 3749}, 1) == 37
    assert cover.position({**attrs, "1/258/14": 3750}, 1) == 38
    assert cover.position({**attrs, "1/258/14": 0}, 1) == 0
    assert cover.position({**attrs, "1/258/14": 10000}, 1) == 100
    assert cover.position({**attrs, "1/258/14": 12000}, 1) == 100
    # null w dokładniejszym atrybucie = nieznana (nie sięgamy wtedy po procenty)
    assert cover.position({**attrs, "1/258/14": None}, 1) == -1
    # bez atrybutu 14 - procenty z atrybutu 8
    del attrs["1/258/14"]
    assert cover.position(attrs, 1) == 40
    assert cover.position({**attrs, "1/258/8": None}, 1) == -1
    del attrs["1/258/8"]
    assert cover.position(attrs, 1) == -1


def test_direction_from_operational_status():
    attrs = cover_node()["attributes"]
    assert cover.direction(attrs, 1) == cover.STOPPED
    # bity 2-3 (podnoszenie) mają pierwszeństwo przed bitami 0-1 (całość)
    assert cover.direction({**attrs, "1/258/10": 0b0101}, 1) == cover.OPENING
    assert cover.direction({**attrs, "1/258/10": 0b1010}, 1) == cover.CLOSING
    assert cover.direction({**attrs, "1/258/10": 0b0001}, 1) == cover.OPENING
    assert cover.direction({**attrs, "1/258/10": 0b0010}, 1) == cover.CLOSING
    assert cover.direction({**attrs, "1/258/10": 0b0011}, 1) == cover.STOPPED  # wartość zarezerwowana
    assert cover.direction({**attrs, "1/258/10": None}, 1) == cover.STOPPED


def test_calibrating_and_features():
    attrs = cover_node()["attributes"]
    assert not cover.calibrating(attrs, 1)
    assert cover.calibrating({**attrs, "1/258/23": 0x2}, 1)  # Mode: CalibrationMode
    assert cover.calibrating({**attrs, "1/258/7": 0x0}, 1)  # ConfigStatus bez Operational
    without = {k: v for k, v in attrs.items() if k not in ("1/258/7", "1/258/23")}
    assert not cover.calibrating(without, 1)
    assert cover.can_position(attrs, 1) and cover.has_lift(attrs, 1)
    assert not cover.can_position({**attrs, "1/258/65532": 0x1}, 1)
    assert not cover.has_lift({**attrs, "1/258/65532": 0x2}, 1)  # tylko nachylenie
    assert cover.can_position(without | {"1/258/65532": None}, 1)  # brak FeatureMap: zakładamy, że tak


def test_payload_and_commands():
    assert cover.payload(None) == "-1 -1 0 0"
    assert cover.payload({"position": 37, "direction": 2, "calibrating": False}) == "1 37 2 0"
    assert cover.payload({"position": -1, "direction": 0, "calibrating": True}) == "1 -1 0 1"
    assert [cover.parse_command(t) for t in ("OPEN", "close", ' "STOP" ', "0", "100", "37", "1", "99")] == [
        "open", "close", "stop", "open", "close", 37, 1, 99,
    ]
    for bad in ("", "UP", "101", "-1", "37.5", "ON"):
        assert cover.parse_command(bad) is None


# --- BridgeCore: stan -------------------------------------------------------------


async def test_state_payload_and_updates():
    core = await make_core()
    assert core.recorder.published[-1] == (STATE, "1 40 0 0", True)
    await core.handle_event("attribute_updated", [7, "1/258/10", 0b1010])
    await core.handle_event("attribute_updated", [7, "1/258/14", 5500])
    assert core.recorder.published[-1] == (STATE, "1 55 2 0", True)
    await core.handle_event("attribute_updated", [7, "1/258/23", 0x2])
    assert core.recorder.published[-1] == (STATE, "1 55 2 1", True)
    assert core.cover_state(COVER) == {"position": 55, "direction": 2, "calibrating": True, "can_position": True}


async def test_unavailable_cover():
    core = await make_core(cover_node(available=False))
    assert core.recorder.published[-1] == (STATE, "-1 -1 0 0", True)
    assert core.cover_state(COVER) is None
    assert core.state_of(COVER) == -1
    await core.matter_disconnected()
    assert core.recorder.published[-1] == (STATE, "-1 -1 0 0", True)


async def test_unknown_position_is_still_available():
    core = await make_core(cover_node(**{"1_258_14": None}))
    assert core.recorder.published[-1] == (STATE, "1 -1 0 0", True)


async def test_availability_does_not_need_onoff_and_ignores_startup():
    core = await make_core(cover_node(onoff=True, **{"1_6_16387": None}))
    assert core.state_of(COVER) == 1
    assert core.startup_of(COVER) is None and not core.can_set_startup(COVER)
    assert core.accepts_commands(COVER) and core.can_identify(COVER)
    assert await core.identify(COVER)
    assert core.sender.sent[-1] == (7, 1, 3, "Identify", {"identifyTime": 15})


async def test_missing_cover_cluster_is_reported(caplog):
    await make_core({"node_id": 7, "available": True, "attributes": {"1/6/0": True}})
    assert "nie ma klastra WindowCovering" in caplog.text


# --- BridgeCore: komendy ----------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("open", ("UpOrOpen", None)),
        ("close", ("DownOrClose", None)),
        ("stop", ("StopMotion", None)),
        (0, ("UpOrOpen", None)),
        (100, ("DownOrClose", None)),
        (37, ("GoToLiftPercentage", {"liftPercent100thsValue": 3700})),
    ],
)
async def test_commands(command, expected):
    core = await make_core()
    assert await core.set_cover(COVER, command)
    assert core.sender.sent == [(7, 1, 0x0102, *expected)]


async def test_intermediate_position_refused_without_pa_lf():
    core = await make_core(cover_node(**{"1_258_65532": 0x1, "1_258_14": None}))
    published = len(core.recorder.published)
    assert not await core.set_cover(COVER, 50)
    assert core.sender.sent == []
    # stan jest przypominany, żeby SUPLA nie pokazywała niewykonanej zmiany
    assert core.recorder.published[published:] == [(STATE, "1 -1 0 0", True)]
    assert await core.set_cover(COVER, "close")  # krańcowe położenia działają zawsze
    assert core.sender.sent[-1][3] == "DownOrClose"


async def test_commands_rejected_when_unavailable():
    core = await make_core(cover_node(available=False))
    assert not await core.set_cover(COVER, "open")
    assert not await core.set_cover(COVER, 50)
    assert core.sender.sent == []


async def test_failed_command_republishes_state():
    core = await make_core(sender=Sender(error=MatterError(3, "Node is not ready")))
    published = len(core.recorder.published)
    assert not await core.set_cover(COVER, "stop")
    assert core.recorder.published[published:] == [(STATE, "1 40 0 0", True)]


async def test_mqtt_set_topic():
    core = await make_core()
    assert core.set_topics == [SET]
    await core.handle_mqtt(SET, b"OPEN")
    await core.handle_mqtt(SET, b"42")
    await core.handle_mqtt(SET, "100")
    await core.handle_mqtt(SET, b"STOP")
    assert [s[3:] for s in core.sender.sent] == [
        ("UpOrOpen", None),
        ("GoToLiftPercentage", {"liftPercent100thsValue": 4200}),
        ("DownOrClose", None),
        ("StopMotion", None),
    ]


async def test_mqtt_retained_and_unknown_commands_are_ignored(caplog):
    core = await make_core()
    await core.handle_mqtt(SET, b"CLOSE", retain=True)
    await core.handle_mqtt(SET, b"ON")
    await core.handle_mqtt(SET, b"150")
    assert core.sender.sent == []
    assert "retain" in caplog.text and "nieznana komenda rolety" in caplog.text


# --- konfiguracja SUPLA -----------------------------------------------------------


def cover_config(**extra):
    return parse_config(
        {
            "devices": [
                {"name": "gniazdko", "node_id": 1, "endpoint": 1, "type": "onoff", "supla_channel": 0},
                {"name": "roleta", "node_id": 7, "endpoint": 1, "type": "cover", "supla_channel": 1, "caption": "Salon"},
            ],
            **extra,
        }
    )


def test_supla_channel_and_lock():
    config = cover_config()
    document = build_supla_config(config, "svr.example.org", "user@example.org")
    assert document["channels"][1] == {
        "type": "MatterCover",
        "name": "roleta",
        "channel_number": 1,
        "initial_caption": "Salon",
        "state_topic": STATE,
        "set_topic": SET,
        "expiration_time_sec": 120,
    }
    # roleta nie wymaga protokołu 28 (ściemniacz CCT) - zostaje domyślny
    assert "proto" not in document["supla"]
    assert lock_entries(config)["1"] == {"type": "MatterCover", "name": "roleta"}
    check_lock(config, lock_entries(config))
    # gniazdko nie może się zamienić w roletę (kanały SUPLA są trwałe)
    swapped = parse_config(
        {"devices": [{"name": "gniazdko", "node_id": 1, "endpoint": 1, "type": "cover", "supla_channel": 0}]}
    )
    with pytest.raises(ValueError, match="zmienił typ"):
        check_lock(swapped, {"0": {"type": "CustomRelay", "name": "gniazdko"}})


def test_supla_channel_without_expiration():
    document = build_supla_config(cover_config(state_expiration_sec=0), "svr.example.org", "user@example.org")
    assert document["channels"][1]["expiration_time_sec"] == 0  # MatterCover: 0 = stan nie wygasa


# --- Manager: rozpoznanie i automatyczny kanał --------------------------------------


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml"


async def make_manager(paths, *nodes, **config):
    manager = Manager(parse_config(config), paths[0], paths[1], "svr.example.org", "user@example.org")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient()
    await manager.core.matter_connected(manager.matter_client, list(nodes))
    return manager


async def test_cover_becomes_channel_automatically(paths):
    # roleta z klastrem OnOff na tym samym endpoincie nie jest gniazdkiem
    manager = await make_manager(paths, make_node(on=True), cover_node(onoff=True))
    added = await manager.auto_add()
    assert [(d.name, d.type, d.supla_channel, d.caption) for d in added] == [
        ("grillplats_1", "onoff", 0, "GRILLPLATS"),
        ("roller_shutter_7", "cover", 1, "Roller Shutter"),
    ]
    assert load_config(paths[0]).devices == manager.config.devices
    supla = yaml.safe_load(paths[1].read_text(encoding="utf-8"))
    assert supla["channels"][1]["type"] == "MatterCover" and supla["channels"][1]["set_topic"] == SET
    assert SET in manager.mqtt.subscribed
    assert (STATE, "1 40 0 0") in manager.mqtt.published
    assert manager.candidates() == [] and await manager.auto_add() == []


async def test_cover_endpoint_is_never_offered_as_plug(paths):
    attrs = cover_node(onoff=True)["attributes"]
    assert onoff_endpoints(attrs) == []
    # sama lista klastrów wystarcza, nawet zanim dotrą atrybuty WindowCovering
    early = {"1/29/1": [6, 29, 258], "1/6/0": False}
    assert onoff_endpoints(early) == [] and cover.endpoints(early) == [1]


async def test_tilt_only_cover_waits(paths):
    manager = await make_manager(paths, cover_node(**{"1_258_65532": 0x2}))
    assert await manager.auto_add() == []
    [candidate] = manager.candidates()
    assert candidate["type"] == "cover" and not candidate["supported"] and "nachylaniem" in candidate["reason"]
    with pytest.raises(ManagerError):
        await manager.add_device(7, 1)


async def test_cover_without_channel_and_manual_add(paths):
    manager = await make_manager(paths, cover_node(), no_channel=[{"node_id": 7, "endpoint": 1}])
    assert await manager.auto_add() == []
    [candidate] = manager.candidates()
    assert candidate["manual"] and candidate["type"] == "cover"
    dev = await manager.add_device(7, 1, "cover")
    assert (dev.type, dev.supla_channel) == ("cover", 0)
    assert manager.config.no_channel == ()


async def test_panel_view_and_commands(paths):
    manager = await make_manager(paths, cover_node())
    [dev] = await manager.auto_add()
    view = manager.snapshot()["devices"][0]
    assert view["type"] == "cover" and view["state"] == "ready" and view["can_identify"]
    assert view["cover"] == {"position": 40, "direction": 0, "calibrating": False, "can_position": True}
    assert view["startup"] is None
    await manager.set_cover(dev.name, "open")
    await manager.set_cover(dev.name, position=25)
    await manager.set_cover(dev.name, position=100)
    calls = [c[1] for c in manager.matter_client.calls if c[0] == "device_command"]
    assert calls == [
        (7, 1, 258, "UpOrOpen"),
        (7, 1, 258, "GoToLiftPercentage", {"liftPercent100thsValue": 2500}),
        (7, 1, 258, "DownOrClose"),
    ]
    for bad in ({"command": "up"}, {"position": 101}, {}):
        with pytest.raises(ManagerError):
            await manager.set_cover(dev.name, **bad)
    with pytest.raises(ManagerError, match="otwórz, zamknij"):
        await manager.device_command(dev.name, "on")


async def test_panel_refuses_position_without_pa_lf(paths):
    manager = await make_manager(paths, cover_node(**{"1_258_65532": 0x1}))
    [dev] = await manager.auto_add()
    assert manager.snapshot()["devices"][0]["cover"]["can_position"] is False
    with pytest.raises(ManagerError, match="pozycji"):
        await manager.set_cover(dev.name, position=50)
    await manager.set_cover(dev.name, position=0)  # krańcowe położenie - zwykłe otwarcie
    assert manager.matter_client.calls[-1][1] == (7, 1, 258, "UpOrOpen")


async def test_panel_view_unavailable(paths):
    manager = await make_manager(paths, cover_node())
    await manager.auto_add()
    await manager.core.handle_event("node_updated", cover_node(available=False))
    view = manager.snapshot()["devices"][0]
    assert view["state"] == "unavailable" and view["cover"] is None
    assert manager.mqtt.published[-1] == (STATE, "-1 -1 0 0")
    with pytest.raises(ManagerError, match="niedostępne"):
        await manager.set_cover(view["name"], "stop")


async def test_web_cover_endpoint(paths):
    manager = await make_manager(paths, cover_node())
    [dev] = await manager.auto_add()
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        state = await (await client.get("/api/state")).json()
        assert state["devices"][0]["cover"]["position"] == 40
        r = await client.post(f"/api/devices/{dev.name}/cover", json={"command": "stop"})
        assert r.status == 200 and manager.matter_client.calls[-1][1] == (7, 1, 258, "StopMotion")
        r = await client.post(f"/api/devices/{dev.name}/cover", json={"position": 60})
        assert r.status == 200
        assert manager.matter_client.calls[-1][1] == (7, 1, 258, "GoToLiftPercentage", {"liftPercent100thsValue": 6000})
        for bad in ({"command": 1}, {"position": "pół"}, {"position": True}, {"command": "up"}):
            r = await client.post(f"/api/devices/{dev.name}/cover", json=bad)
            assert r.status == 400
        r = await client.post("/api/devices/brak/cover", json={"command": "open"})
        assert r.status == 400
        # żądanie z obcej strony jest odrzucane jak w pozostałych trasach
        calls = len(manager.matter_client.calls)
        r = await client.post(
            f"/api/devices/{dev.name}/cover", json={"command": "open"}, headers={"Origin": "http://evil.example"}
        )
        assert r.status == 403 and len(manager.matter_client.calls) == calls
    finally:
        await client.close()

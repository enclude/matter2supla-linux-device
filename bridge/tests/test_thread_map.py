# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Mapa sieci Thread (thread_map.py).

Źródła danych w testach:
- prawdziwe zrzuty urządzeń IKEA z bridge/tests/fixtures: wartości atrybutów sieci (0/49, 0/51, 0/53)
  są w nich usunięte przy anonimizacji, więc sprawdzają tylko, że mapa z takich danych nie pada,
- sieć zbudowana ręcznie (wszystko poniżej `hand_built`): adresy, RLOC16, LQI i RSSI są zmyślone,
  w kształcie struktur NeighborTableStruct / RouteTableStruct ze specyfikacji Matter (klucze = numery pól).
"""

import base64
import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import thread_map
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.manager import Manager
from m2s_bridge.config import parse_config
from m2s_bridge.thread_map import ThreadMapService, build, ext_address, parse_neighbors, parse_otbr_node
from m2s_bridge.web import create_app

from test_manager import FakeMqtt

FIXTURES = Path(__file__).parent / "fixtures"

BR_EXT = "0A0B0C0D0E0F1011"
PLUG_EXT = "1111111111111111"
BULB_EXT = "2222222222222222"
SENSOR_EXT = "3333333333333333"
STALE_EXT = "4444444444444444"
FOREIGN_EXT = "DEADBEEF00000001"


def iface(ext: str) -> list[dict]:
    return [{"0": "ot0", "1": True, "4": base64.b64encode(bytes.fromhex(ext)).decode(), "7": 4}]


def nb(ext: str, rloc: int, lqi: int, rssi: int | None = -60, child: bool = False, rx_on: bool = True, ftd: bool = True,
       age: int = 5) -> dict:
    return {"0": int(ext, 16), "1": age, "2": rloc, "3": 0, "4": 0, "5": lqi, "6": rssi, "7": rssi, "8": 0, "9": 0,
            "10": rx_on, "11": ftd, "12": True, "13": child}


def route(ext: str, rloc: int, lqi_in: int, lqi_out: int) -> dict:
    return {"0": int(ext, 16), "1": rloc, "2": rloc >> 10, "3": 63, "4": 1, "5": lqi_in, "6": lqi_out, "7": 3,
            "8": True, "9": True}


def thread_node(node_id: int, ext: str, role: int, neighbors: list, routes: list | None = None,
                available: bool = True, product: str = "Urządzenie") -> dict:
    return {
        "node_id": node_id,
        "available": available,
        "attributes": {
            "0/40/1": "IKEA of Sweden", "0/40/3": product, "0/49/65532": 2,
            "0/51/0": iface(ext), "0/53/0": 16, "0/53/1": role, "0/53/7": neighbors, "0/53/8": routes or [],
            "0/53/13": 21,
        },
    }


def hand_built() -> dict[int, dict]:
    """Border router (lider, RLOC16 0x5400) spoza kontrolera, gniazdko i żarówka jako routery,
    czujnik na baterii pod gniazdkiem, obcy router widziany przez żarówkę i jedna żarówka niedostępna."""
    return {
        2: thread_node(2, PLUG_EXT, 5, [
            nb(BR_EXT, 0x5400, 3, -48),
            nb(BULB_EXT, 0x6000, 2, -71),
            nb(SENSOR_EXT, 0x1001, 3, -55, child=True, rx_on=False, ftd=False),
        ], [route(BR_EXT, 0x5400, 3, 3), route(BULB_EXT, 0x6000, 2, 3)], product="GRILLPLATS Plug"),
        8: thread_node(8, BULB_EXT, 5, [
            nb(PLUG_EXT, 0x1000, 3, -70),
            nb(BR_EXT, 0x5400, 1, -88),
            nb(FOREIGN_EXT, 0x8000, 2, -80),
            nb(STALE_EXT, 0x9000, 0, None),   # martwe łącze (LQI 0)
        ], [route(BR_EXT, 0x5400, 1, 2)], product="KAJPLATS GU10"),
        20: thread_node(20, SENSOR_EXT, 2, [nb(PLUG_EXT, 0x1000, 3, -52)], product="MYGGSPRAY"),
        11: thread_node(11, STALE_EXT, 5, [nb(PLUG_EXT, 0x1000, 3, -40)], available=False, product="KAJPLATS E27"),
    }


def by_id(data: dict) -> dict[str, dict]:
    return {n["id"]: n for n in data["nodes"]}


def link(data: dict, a: str, b: str) -> dict | None:
    first, second = sorted((a, b))
    return next((l for l in data["links"] if (l["a"], l["b"]) == (first, second)), None)


# --- prawdziwe zrzuty -----------------------------------------------------------------

def test_real_fixture_dumps_without_network_values_give_empty_map():
    nodes = {}
    for index, path in enumerate(sorted(FIXTURES.glob("*.json")), start=1):
        node = json.loads(path.read_text(encoding="utf-8"))["data"]["node"]
        node.update(node_id=index, available=True)
        nodes[index] = node
    data = build(nodes)
    assert data["nodes"] == [] and data["links"] == [] and data["center"] is None


def test_real_plug_dump_with_thread_values_added_gets_label():
    node = json.loads((FIXTURES / "ikea-grillplats-plug.json").read_text(encoding="utf-8"))["data"]["node"]
    node.update(node_id=2, available=True)
    node["attributes"].update(hand_built()[2]["attributes"] | {"0/40/3": node["attributes"]["0/40/3"]})
    data = build({2: node}, {2: {"label": "Gniazdko biurko", "detail": "kanał 0"}})
    plug = by_id(data)["n2"]
    assert plug["label"] == "Gniazdko biurko" and plug["kind"] == "router" and plug["address"] == PLUG_EXT


# --- sieć zbudowana ręcznie ---------------------------------------------------------------

def test_hand_built_map_without_border_router_rest():
    data = build(hand_built())
    nodes = by_id(data)
    leader = nodes[f"x{BR_EXT}"]
    assert data["center"] == leader["id"] and leader["leader"] and leader["kind"] == "router"
    assert leader["label"].startswith("Lider sieci") and leader["short_address"] == "0x5400"
    assert nodes["n2"]["kind"] == "router" and nodes["n8"]["kind"] == "router"
    sensor = nodes["n20"]
    assert sensor["kind"] == "sleepy" and sensor["parent"] == "n2" and sensor["short_address"] == "0x1001"
    assert nodes[f"x{FOREIGN_EXT}"]["label"] == "Router spoza kontrolera"
    # łącze gniazdko - żarówka: każdy kierunek z tablicy drugiej strony
    plug_bulb = link(data, "n2", "n8")
    assert plug_bulb["via"] == "neighbor"
    q = {plug_bulb["a"]: plug_bulb["quality_ab"], plug_bulb["b"]: plug_bulb["quality_ba"]}
    assert q == {"n2": 2, "n8": 3}  # gniazdko słyszy żarówkę na 2, żarówka gniazdko na 3
    assert link(data, "n2", "n20")["child"] is True
    # niedostępna żarówka jest na mapie, ale bez łączy z własnej (nieaktualnej) tablicy
    stale = nodes["n11"]
    assert stale["available"] is False
    assert link(data, "n11", "n2") is None  # LQI 0 w tablicy żarówki 8 i brak danych od 11
    assert any("Niedostępnych" in note for note in data["notes"])
    assert {n["id"] for n in data["nodes"]} >= {"n2", "n8", "n20", "n11"}


def test_hand_built_map_with_border_router_rest_in_centre():
    data = build(hand_built(), {2: {"label": "Gniazdko", "detail": ""}},
                 {"ext_address": BR_EXT, "rloc16": 0x5400, "role": "leader"})
    nodes = by_id(data)
    assert data["center"] == "br" and nodes["br"]["kind"] == "border_router" and nodes["br"]["leader"]
    assert f"x{BR_EXT}" not in nodes
    assert data["nodes"][0]["id"] == "br"
    br_plug = link(data, "br", "n2")
    assert br_plug is not None and max(br_plug["quality_ab"] or 0, br_plug["quality_ba"] or 0) == 3
    # tylko z tablicy tras żarówki: kierunek od border routera też jest znany (LQI out)
    br_bulb = link(data, "br", "n8")
    assert (br_bulb["a"], br_bulb["quality_ab"], br_bulb["quality_ba"]) == ("br", 2, 1)


def test_parent_from_rloc16_when_tables_are_missing():
    nodes = hand_built()
    nodes[20]["attributes"]["0/53/7"] = []               # czujnik nie podał tablicy
    nodes[2]["attributes"]["0/53/7"] = [n for n in nodes[2]["attributes"]["0/53/7"] if not n["13"]]
    nodes[20]["attributes"]["0/53/64"] = 0x1001          # nowsze urządzenie podaje własny RLOC16
    nodes[2]["attributes"]["0/53/64"] = 0x1000
    data = build(nodes)
    assert by_id(data)["n20"]["parent"] == "n2" and link(data, "n2", "n20")["via"] == "address"


@pytest.mark.parametrize("garbage", [
    None, 5, "x", [None, 1, "a", {}], [{"0": "!!!", "2": "x"}], [{"0": True, "2": None}], [{"0": [1, 2, 3]}],
])
def test_malformed_attributes_do_not_break_the_map(garbage):
    nodes = hand_built()
    nodes[2]["attributes"]["0/53/7"] = garbage
    nodes[8]["attributes"]["0/53/8"] = garbage
    nodes[8]["attributes"]["0/51/0"] = garbage
    nodes[20]["attributes"]["0/53/1"] = "router"
    data = build(nodes)
    assert by_id(data)["n2"]["kind"] in ("router", "unknown")
    json.dumps(data)


def test_ext_address_formats():
    assert ext_address(0x1122334455667788) == "1122334455667788"
    assert ext_address(base64.b64encode(bytes.fromhex("001122334455667788")).decode()) == "1122334455667788"
    assert ext_address([0x11] * 8) == "1111111111111111"
    assert ext_address("0x00000000000000ff") == "00000000000000FF"
    assert ext_address(0) is None and ext_address(True) is None and ext_address("AAAA") is None
    assert parse_neighbors([{"2": 0x400, "5": 9999, "6": 50}])[0] == {
        "ext": None, "rloc16": 0x400, "age": None, "lqi": None, "rssi": None, "rx_on": False, "ftd": False, "child": False}


def test_child_rssi_is_measured_by_the_child_not_by_the_border_router():
    """Sytuacja z pierwszego wdrożenia na sprzęt (wartości RSSI z niego, adresy zmyślone): czujnik na baterii
    jest dzieckiem border routera z REST OTBR (bez tablic). Mapa pokazała -22 dBm, a `ot-ctl neighbor table`
    na border routerze avg -69 / last -66 dla tego samego dziecka. To dwa kierunki: -22 to AverageRssi z tablicy
    sąsiadów czujnika (odbiór w czujniku od border routera), -69 to odbiór w border routerze od czujnika.
    Mapa musi więc przypisać -22 stronie czujnika, a stronie border routera nic (nie zna jego pomiaru)."""
    sensor = thread_node(20, SENSOR_EXT, 2, [
        # NeighborTableStruct od urządzenia uśpionego: tylko rodzic; LQI 0-3 (mLinkQualityIn), RSSI int8
        {"0": int(BR_EXT, 16), "1": 12, "2": 0x5400, "3": 913, "4": 77, "5": 3, "6": -22, "7": -20, "8": 0, "9": 0,
         "10": True, "11": True, "12": True, "13": False},
    ], product="MYGGSPRAY")
    sensor["attributes"]["0/53/64"] = 0x5401
    # GET /node z REST ot-br-posix (format z kluczami wielkimi literami, część pól pominięta)
    otbr = parse_otbr_node({
        "BaId": "00112233445566778899AABBCCDDEEFF", "State": "leader", "NumOfRouter": 1,
        "RlocAddress": "fd00:db8:0:0:0:ff:fe00:5400", "ExtAddress": BR_EXT.lower(), "NetworkName": "OpenThread-xxxx",
        "Rloc16": 21504, "LeaderData": {"PartitionId": 1, "Weighting": 64, "DataVersion": 1,
                                        "StableDataVersion": 1, "LeaderRouterId": 21},
        "ExtPanId": "DEAD00BEEF00CAFE",
    })
    data = build({20: sensor}, border_router=otbr)
    child = link(data, "br", "n20")
    assert child["child"] is True and child["via"] == "neighbor"
    assert (child["a"], child["rssi_ab"], child["rssi_ba"]) == ("br", None, -22)
    assert (child["quality_ab"], child["quality_ba"]) == (None, 3)
    assert by_id(data)["n20"]["parent"] == "br"


def test_border_router_child_table_wins_over_stale_sleepy_neighbor_table():
    """Sytuacja z przeniesienia sieci z dongla na pudełko radiowe (2026-12-17): czujniki uśpione dołączyły
    do pudełka, ale ich tablica sąsiadów w pamięci kontrolera wciąż wskazywała dawny border router (OTBR),
    a mapa rysowała go jako „Router spoza kontrolera” z dziećmi. Adresy zmyślone."""
    old_br = "1A6B189405CDF841"
    sensor = thread_node(20, SENSOR_EXT, 2, [
        {"0": int(old_br, 16), "1": 57, "2": 0x5400, "5": 3, "6": -13, "7": -13, "10": True, "11": True,
         "13": False},
    ], product="MYGGSPRAY")
    box = thread_map.parse_box_diagnostics({
        "self": {"ext_addr": BR_EXT, "rloc16": 0xCC00, "role": "leader", "leader_router_id": 51, "channel": 16},
        "neighbors": [{"ext_addr": SENSOR_EXT, "rloc16": 0xCC01, "is_child": True, "rx_on_when_idle": False,
                       "avg_rssi": -58, "link_quality_in": 3, "age_s": 0}],
        "children": [{"ext_addr": SENSOR_EXT, "rloc16": 0xCC01, "avg_rssi": -58, "link_quality_in": 3}],
    }, "Matter2Supla Radio fb6d04")
    data = build({20: sensor}, border_router=box)
    assert by_id(data)["n20"]["parent"] == "br"
    assert link(data, "br", "n20")["child"] is True
    assert f"x{old_br}" not in by_id(data) and link(data, "n20", f"x{old_br}") is None
    # bez border routera (albo gdy go nie zgłasza jako dziecka) tablica czujnika nadal się liczy
    data = build({20: sensor})
    assert by_id(data)["n20"]["parent"] == f"x{old_br}"


def test_rssi_falls_back_to_last_when_average_is_missing_or_invalid():
    assert parse_neighbors([nb(BR_EXT, 0x5400, 3, None) | {"7": -66}])[0]["rssi"] == -66   # null w Matter
    assert parse_neighbors([nb(BR_EXT, 0x5400, 3, None) | {"6": 127, "7": -66}])[0]["rssi"] == -66  # brak pomiaru OT
    assert parse_neighbors([nb(BR_EXT, 0x5400, 3, None) | {"6": -69, "7": -66}])[0]["rssi"] == -69
    assert parse_neighbors([nb(BR_EXT, 0x5400, 3, None) | {"6": 127, "7": 127}])[0]["rssi"] is None
    box = thread_map.parse_box_diagnostics({
        "self": {"ext_addr": BR_EXT, "rloc16": 0x5400, "role": "leader"},
        "children": [{"ext_addr": SENSOR_EXT, "rloc16": 0x5401, "avg_rssi": 127, "last_rssi": -66,
                      "link_quality_in": 2}],
    })
    assert box["neighbors"][0]["rssi"] == -66


def test_unavailable_node_keeps_no_current_role():
    """Węzeł niedostępny z zapamiętaną rolą lidera nie jest pokazywany jako lider; liderem zostaje ten,
    na którego wskazują dostępne urządzenia (identyfikator routera-lidera 0/53/13)."""
    nodes = hand_built()
    nodes[11]["attributes"]["0/53/1"] = 6          # dawniej lider, teraz nie odpowiada
    nodes[11]["attributes"]["0/53/64"] = 0x2C00
    data = build(nodes)
    stale = by_id(data)["n11"]
    assert stale["available"] is False and stale["role"] is None and stale["last_role"] == "leader"
    assert stale["leader"] is False and stale["kind"] == "router" and stale["parent"] is None
    assert by_id(data)[f"x{BR_EXT}"]["leader"] is True   # 0/53/13 = 21 -> RLOC16 0x5400
    assert data["center"] == f"x{BR_EXT}"
    # niedostępne urządzenie końcowe nie dostaje rodzica z (nieaktualnego) RLOC16
    nodes[20].update(available=False)
    nodes[20]["attributes"]["0/53/64"] = 0x1001
    nodes[2]["attributes"]["0/53/64"] = 0x1000
    nodes[2]["attributes"]["0/53/7"] = [n for n in nodes[2]["attributes"]["0/53/7"] if not n["13"]]
    data = build(nodes)
    assert by_id(data)["n20"]["parent"] is None and link(data, "n2", "n20") is None
    assert by_id(data)["n20"]["last_role"] == "sleepy_end_device" and by_id(data)["n20"]["kind"] == "sleepy"


def test_parse_otbr_node_new_and_old_formats():
    assert parse_otbr_node({"extAddress": "0A0B0C0D0E0F1011", "rloc16": "0x5400", "state": "leader"}) == {
        "ext_address": BR_EXT, "rloc16": 0x5400, "role": "leader"}
    assert parse_otbr_node({"ExtAddress": "0a0b0c0d0e0f1011", "Rloc16": 21504, "State": 3}) == {
        "ext_address": BR_EXT, "rloc16": 0x5400, "role": "router"}
    assert parse_otbr_node({"state": "leader"}) is None and parse_otbr_node([]) is None


# --- odświeżanie ----------------------------------------------------------------------------

class ReadClient:
    def __init__(self, tables: dict[int, dict], fail: set[int] = frozenset()):
        self.tables, self.fail, self.calls = tables, fail, []

    async def command(self, name, timeout=None, **args):
        self.calls.append((name, args["node_id"], tuple(args["attribute_path"])))
        if args["node_id"] in self.fail:
            raise TimeoutError("brak odpowiedzi")
        return self.tables[args["node_id"]]


async def test_refresh_reads_mains_devices_only_and_merges_tables():
    nodes = hand_built()
    fresh = [nb(BR_EXT, 0x5400, 3, -45)]
    client = ReadClient({2: {"0/53/7": fresh, "0/53/1": 6}, 8: {}}, fail={8})
    service = ThreadMapService(otbr_url="")
    result = await service.refresh(client, nodes)
    assert {call[1] for call in client.calls} == {2, 8}          # bez czujnika na baterii i niedostępnej żarówki
    assert "0/53/64" not in client.calls[0][2]                     # tylko atrybuty, które urządzenie ma
    assert result["read"] == 1 and result["failed"] == 1 and result["skipped_sleepy"] == 1
    assert nodes[2]["attributes"]["0/53/7"] == fresh and nodes[2]["attributes"]["0/53/1"] == 6
    assert by_id(build(nodes))["n2"]["leader"] is True
    again = await service.refresh(client, nodes)                   # zaraz potem: wynik poprzedniego odczytu
    assert again is result and len(client.calls) == 2


async def test_thread_map_api(tmp_path, monkeypatch):
    monkeypatch.setenv("M2S_OTBR_REST", "")
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        data = await (await client.get("/api/thread-map")).json()
        assert data["nodes"] == [] and data["matter_connected"] is False and data["border_router"]["configured"] is False
        r = await client.post("/api/thread-map/refresh", json={})
        assert r.status == 400  # bez kontrolera
        reader = ReadClient({2: {}, 8: {}})
        manager.matter_client = reader
        await manager.core.matter_connected(reader, list(hand_built().values()))
        data = await (await client.get("/api/thread-map")).json()
        assert by_id(data)["n2"]["label"] == "GRILLPLATS Plug" and data["center"] == f"x{BR_EXT}"
        r = await client.post("/api/thread-map/refresh", json={})
        assert r.status == 200 and (await r.json())["refresh"]["read"] == 2
    finally:
        await client.close()

    secured = TestClient(TestServer(create_app(manager, "tajne")))
    await secured.start_server()
    try:
        assert (await secured.get("/api/thread-map")).status == 401
    finally:
        await secured.close()


def test_default_otbr_url_from_environment(monkeypatch):
    monkeypatch.delenv("M2S_OTBR_REST", raising=False)
    assert ThreadMapService().otbr_url == thread_map.DEFAULT_OTBR_URL
    monkeypatch.setenv("M2S_OTBR_REST", "")
    assert ThreadMapService().otbr_url is None

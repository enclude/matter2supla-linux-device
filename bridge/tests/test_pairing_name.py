# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pole „Nazwa” w formularzu parowania: nazwa lokalna nowych kanałów (i nazwa początkowa w SUPLA)."""

import json
from pathlib import Path

import yaml

from m2s_bridge.config import load_config
from m2s_bridge.manager import MAX_CAPTION_LEN

from conftest import PANEL_AUTH, PANEL_PASSWORD, make_node
from test_groups import make_manager, node, paths  # noqa: F401  (fixture)
from test_relay_cover import relay_node

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_node(name, node_id):
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["data"]["node"]
    data["node_id"] = node_id
    return data


async def pair(manager, new, target="channel", name="", event=True):
    """Parowanie z atrapą kontrolera; węzeł dociera też zdarzeniem w trakcie (jak w prawdziwym serwerze)."""
    manager.matter_client.result = new
    manager.start_commission("MT:ABC", False, target, name)
    if event:
        await manager.core.handle_event("node_added", new)
        await manager.auto_add()  # w trakcie parowania z nazwą kanały jeszcze nie powstają
    await manager._commission_task
    assert manager.commission_state["error"] is None, manager.commission_state
    return manager.commission_state["message"]


def captions(manager):
    return [(d.type, d.endpoint, d.caption) for d in manager.config.devices]


async def test_plug_with_meter_gets_name_and_linked_meter(paths):
    manager = await make_manager(paths)
    message = await pair(manager, fixture_node("ikea-grillplats-plug.json", 5), name="  Lampa salon  ")
    assert "Lampa salon" in message
    assert captions(manager) == [("onoff", 1, "Lampa salon"), ("meter", 2, "Lampa salon - licznik")]
    supla = yaml.safe_load(paths[1].read_text(encoding="utf-8"))
    assert [c["initial_caption"] for c in supla["channels"]] == ["Lampa salon", "Lampa salon - licznik"]
    assert supla["m2s"]["subdevices"][0]["name"] == "Lampa salon (IKEA of Sweden GRILLPLATS Plug)"
    # nazwa endpointu przeszła do kanału, w `names` zostaje tylko nazwa węzła
    assert load_config(paths[0]).names == ((5, 0, "Lampa salon"),)


async def test_without_name_default_caption_and_no_hold(paths):
    manager = await make_manager(paths)
    await pair(manager, fixture_node("ikea-grillplats-plug.json", 5))
    assert captions(manager)[0][2] != "Lampa salon" and manager.config.names == ()


async def test_name_before_channels_even_when_node_arrives_first(paths):
    # zdarzenie node_added przychodzi przed końcem parowania: kanał nie może powstać bez nazwy
    manager = await make_manager(paths)
    new = make_node(6, on=False)
    manager.matter_client.result = new
    manager.start_commission("MT:ABC", False, "channel", "Biurko")
    await manager.core.handle_event("node_added", new)
    assert await manager.auto_add() == []
    await manager._commission_task
    assert captions(manager) == [("onoff", 1, "Biurko")]


async def test_name_waits_for_node_added_when_reply_has_no_attributes(paths):
    manager = await make_manager(paths)
    manager.matter_client.result = {"node_id": 6}
    manager.start_commission("MT:ABC", False, "channel", "Biurko")
    await manager.core.handle_event("node_added", make_node(6, on=False))
    await manager._commission_task
    assert captions(manager) == [("onoff", 1, "Biurko")]


async def test_multi_sensor_gets_kind_suffixes(paths):
    manager = await make_manager(paths)
    await pair(manager, fixture_node("ikea-alpstuga-air.json", 17), name="Sypialnia")
    by_type = {t: c for t, _, c in captions(manager)}
    assert by_type["co2"] == "Sypialnia - CO2" and by_type["pm25"] == "Sypialnia - PM2.5"
    assert all(c.startswith("Sypialnia") for c in by_type.values())


async def test_single_sensor_gets_plain_name(paths):
    manager = await make_manager(paths)
    await pair(manager, fixture_node("ikea-klippbok-leak.json", 15), name="Pralka")
    assert captions(manager) == [("leak", 1, "Pralka")]


async def test_second_relay_gets_number(paths):
    manager = await make_manager(paths)
    await pair(manager, relay_node(7), name="Garaż")
    assert captions(manager) == [("onoff", 1, "Garaż"), ("onoff", 2, "Garaż 2")]


async def test_cover_relays_target_gets_name(paths):
    manager = await make_manager(paths)
    await pair(manager, relay_node(7, relays=3), target="cover_relays", name="Roleta salon")
    assert captions(manager) == [("cover_relays", 1, "Roleta salon"), ("onoff", 3, "Roleta salon 3")]


async def test_light_into_group_keeps_name_locally(paths):
    manager = await make_manager(paths)
    group = await manager.create_group("Salon", [])
    await pair(manager, node(3), target=f"group:{group.name}", name="Lewa nad stołem")
    assert manager._find_group(group.name).members == ((3, 1),)
    assert manager._find_group(group.name).caption == "Salon"  # grupa zachowuje swoją nazwę
    assert (3, 1, "Lewa nad stołem") in load_config(paths[0]).names
    assert manager.snapshot()["lights"][0]["label"] == "Lewa nad stołem"
    member = manager.snapshot()["devices"][0]["members"][0]["device"]
    assert member["caption"] == "Lewa nad stołem"


async def test_without_channel_keeps_name_and_later_channel_uses_it(paths):
    manager = await make_manager(paths)
    await pair(manager, make_node(8, on=False), target="none", name="Na zapas")
    assert manager.config.devices == () and (8, 1, "Na zapas") in manager.config.names
    candidate = next(c for c in manager.snapshot()["candidates"] if c["node_id"] == "8")
    assert candidate["caption"] == "Na zapas"
    dev = await manager.add_device(8, 1)
    assert dev.caption == "Na zapas"


async def test_name_length_limit_and_blank(paths):
    manager = await make_manager(paths)
    await pair(manager, make_node(9, on=False), name="x" * 150)
    assert manager.config.devices[0].caption == "x" * MAX_CAPTION_LEN
    await pair(manager, make_node(10, on=False), name="   ")
    assert manager.config.devices[1].caption == "GRILLPLATS"


async def test_failed_commission_leaves_no_name(paths):
    from m2s_bridge.matter_client import MatterError

    manager = await make_manager(paths)
    manager.matter_client.error = MatterError(1, "passcode-mismatch")
    manager.start_commission("MT:ABC", False, "channel", "Biurko")
    await manager._commission_task
    assert "passcode-mismatch" in manager.commission_state["error"]
    assert manager.config.names == () and manager._known_before_commission is None


async def test_web_passes_name_and_rejects_non_text(paths):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.web import create_app

    manager = await make_manager(paths)
    manager.matter_client.result = make_node(6, on=False)
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        r = await client.post("/api/commission", json={"code": "MT:ABC", "name": 123})
        assert r.status == 400 and not manager.commission_state["running"]
        r = await client.post("/api/commission", json={"code": "MT:ABC", "name": "Biurko"})
        assert r.status == 200
        await manager._commission_task
        assert captions(manager) == [("onoff", 1, "Biurko")]
    finally:
        await client.close()


async def test_renamed_single_channel_renames_subdevice_header(paths):
    # Nazwa węzła została z parowania (albo importu), a kanał dostał potem inną: nagłówek idzie za kanałem.
    manager = await make_manager(paths)
    await pair(manager, fixture_node("ikea-grillplats-plug.json", 5), name="Kanał 2")
    await manager.set_caption(manager.config.devices[0].name, "Kanał 3")
    manager.regenerate_supla()  # zmiana nazwy sama nie restartuje supla-device; trafia tam przy następnym generowaniu
    supla = yaml.safe_load(paths[1].read_text(encoding="utf-8"))
    assert supla["m2s"]["subdevices"][0]["name"] == "Kanał 3 (IKEA of Sweden GRILLPLATS Plug)"
    assert (5, 0, "Kanał 2") in manager.config.names

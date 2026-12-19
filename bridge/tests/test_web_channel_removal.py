# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Panel: usunięcie kanału z SUPLA (z potwierdzeniem) i stan kanałów SUPLA w /api/state."""

from conftest import make_node
from m2s_bridge.supla_config import mark_registered
from test_web import make


async def test_remove_supla_channel_requires_confirmation(tmp_path):
    manager, client = await make(tmp_path)
    try:
        r = await client.post("/api/devices/grillplats_1/remove-supla", json={})
        assert r.status == 400 and "potwierdzenia" in (await r.json())["error"]
        assert manager.config.devices[0].supla_channel == 0
        r = await client.post("/api/devices/grillplats_1/remove-supla", json={"confirm": True})
        body = await r.json()
        assert r.status == 400 and "ostatniego" in body["error"]
        await manager.core.matter_connected(manager.matter_client, [make_node(on=False), make_node(node_id=2, on=True)])
        await manager.auto_add()
        mark_registered(manager.supla_output, [0, 1])
        r = await client.post("/api/devices/grillplats_1/remove-supla", json={"confirm": True})
        assert r.status == 200 and "Konflikt" in (await r.json())["message"]
        assert all(d.supla_channel != 0 for d in manager.config.devices)
        state = await (await client.get("/api/state")).json()
        retired = state["supla_channels"]["retired"]
        assert retired[0]["number"] == 0 and retired[0]["awaiting_cloud"] and retired[0]["reason"] == "panel"
        # urządzenie zostaje sparowane, bez kanału (nie wraca samo jako nowy kanał)
        await manager.auto_add()
        assert all(d.supla_channel != 0 for d in manager.config.devices)
        assert not [d for d in manager.config.devices if d.node_id == 1]
    finally:
        await client.close()


async def test_remove_supla_channel_needs_password(tmp_path):
    manager, client = await make(tmp_path, password=None)
    try:
        r = await client.post("/api/devices/grillplats_1/remove-supla", json={"confirm": True})
        assert r.status in (401, 403)
        assert manager.config.devices[0].supla_channel == 0
    finally:
        await client.close()

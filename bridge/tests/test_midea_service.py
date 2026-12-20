# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Usługa Midea z atrapami LAN i konta. Żadna próba nie odpytuje sieci."""

import asyncio
import json
import stat
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from m2s_bridge import midea, midea_lan as lan

V3 = lan.Endpoint("10.0.0.12", 200, 3, lan.AC)
V2 = lan.Endpoint("10.0.0.13", 300, 2, lan.CC)
STATE = lan.Reading("OFF", 23.5, 21.5, None, lan.MODES, 17, 30)
KEYS = lan.Keys("12" * 64, "ab" * 32)


class FakeAC:
    def __init__(self, unit):
        self.unit = unit
        self.closed = False
        self.state = STATE
        self.commands = []

    async def open(self, keys):
        if self.unit.version == 3 and keys != KEYS:
            raise TimeoutError("Szczegóły protokołu, których nie wolno pokazać")
        if self.unit.version == 2:
            assert keys is None
        return await self.read()

    async def read(self):
        return self.state

    async def send(self, command):
        try:
            command.check(self.state)
        except lan.MideaError as err:
            raise lan.CommandRejected(str(err), self.state) from None
        self.commands.append(command)
        self.state = replace(self.state, mode=command.mode or self.state.mode,
                             target=command.target or self.state.target,
                             fan_speed=command.fan_speed or self.state.fan_speed)
        return self.state

    def close(self):
        self.closed = True


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "discover", AsyncMock(return_value=[V3, V2]))
    monkeypatch.setattr(lan, "Connection", FakeAC)
    monkeypatch.setattr(lan, "owner_keys", AsyncMock(return_value=[KEYS]))
    return midea.MideaService(tmp_path / midea.FILE_NAME, AsyncMock())


async def pair(service):
    await service.settings(True)
    await service.discover()
    await service.pair(V3.id, "Salon", "manual", token=KEYS.token, key=KEYS.key)


async def test_default_disabled_no_network_or_writes(service):
    assert not service.enabled and not service.path.exists()
    for attempt in (service.discover(), service.pair(V3.id, "Salon", "smarthome"),
                    service.exchange(V2.id), service.forget(V3.id)):
        with pytest.raises(lan.MideaError, match="Włącz"):
            await attempt
    assert not service.path.exists()
    lan.discover.assert_not_awaited()
    lan.owner_keys.assert_not_awaited()
    with pytest.raises(lan.MideaError):
        await service.settings("true")


async def test_pair_only_recent_discovery_and_correct_auth(service):
    await service.settings(True)
    with pytest.raises(lan.MideaError, match="Wyszukaj"):
        await service.pair(V3.id, "Salon", "smarthome")
    result = await service.discover()
    assert result[0] == {"ip": V3.ip, "id": V3.id, "version": 3, "paired": False}
    for dev, method in ((V3, "local"), (V2, "smarthome"), (V3, "unknown")):
        with pytest.raises(lan.MideaError):
            await service.pair(dev.id, "Salon", method)
    service._scan_time -= midea.SCAN_TTL_SEC
    with pytest.raises(lan.MideaError, match="Wyszukaj"):
        await service.pair(V3.id, "Salon", "smarthome")
    lan.owner_keys.assert_not_awaited()


async def test_cloud_once_only_verified_pair_saved_and_no_account_in_views(service):
    await service.settings(True)
    await service.discover()
    lan.owner_keys.return_value = [lan.Keys("ef" * 64, "ff" * 32), KEYS]
    await service.pair(V3.id, "Salon", "smarthome", account="owner@example.invalid", password="do-usunięcia")
    lan.owner_keys.assert_awaited_once()
    await service.pair(V2.id, "Piętro", "local")
    assert len(service.saved) == 2
    assert service.saved[V3.id].keys == KEYS and service.saved[V2.id].keys is None
    assert stat.S_IMODE(service.path.stat().st_mode) == 0o600
    public = json.dumps(service.view([]))
    assert KEYS.token not in public and KEYS.key not in public
    data = service.path.read_text()
    assert "owner@example.invalid" not in data and "do-usunięcia" not in data
    assert "ef" * 64 not in data
    assert KEYS.token in data and KEYS.key in data
    assert service.payload(V3.id, midea.AC_TYPE) == "1 OFF 2350"
    assert service.payload(V3.id, midea.TEMP_TYPE) == "1 2150"
    restored = midea.MideaService(service.path, AsyncMock())
    assert restored.enabled and restored.saved == service.saved
    assert restored.reading(V3.id) is None
    await restored.exchange(V3.id)
    assert restored.reading(V3.id) == STATE
    assert not restored.live[V3.id].connection.commands
    lan.owner_keys.assert_awaited_once()


async def test_failed_auth_does_not_replace_binding_or_reveal_error(service):
    await pair(service)
    data = service.path.read_bytes()
    with pytest.raises(lan.MideaError, match="potwierdzić połączenia") as e:
        await service.pair(V3.id, "Błędna nazwa", "manual", token="cc" * 64, key="cd" * 32)
    assert "Szczegóły" not in str(e.value)
    assert service.path.read_bytes() == data and service.saved[V3.id].keys == KEYS
    await service.exchange(V3.id)
    assert service.reading(V3.id) == STATE


async def test_bad_store_blocks_overwrite(tmp_path):
    path = tmp_path / "midea.json"
    path.write_text('{"enabled":true, "devices":[{"invalid":"sekret"}]}')
    service = midea.MideaService(path, AsyncMock())
    assert not service.enabled and "sekret" not in service.error
    with pytest.raises(lan.MideaError):
        await service.settings(True)
    assert "sekret" in path.read_text()


async def test_automatic_search_uses_saved_ips_until_forgotten(service):
    await pair(service)
    restored = midea.MideaService(service.path, AsyncMock())
    lan.discover.return_value = []
    assert await restored.discover() == []
    lan.discover.assert_awaited_with(known_ips=(V3.ip,))
    await restored.discover(V2.ip)
    lan.discover.assert_awaited_with(V2.ip)
    await restored.forget(V3.id)
    await restored.discover()
    lan.discover.assert_awaited_with(None)
    lan.owner_keys.assert_not_awaited()


async def test_disable_and_forget_close_offline_and_do_not_erase_other_units(service):
    await pair(service)
    await service.pair(V2.id, "Poddasze", "local")
    await service.rename(V3.id, "Sypialnia")
    ac = service.live[V3.id].connection
    await service.settings(False)
    assert ac.closed and service.payload(V3.id, midea.AC_TYPE) == "-1"
    with pytest.raises(lan.MideaError):
        await service.exchange(V3.id, lan.Command("ON", None))
    assert not ac.commands
    restored = midea.MideaService(service.path, AsyncMock())
    assert not restored.enabled and restored.saved[V3.id].name == "Sypialnia"
    await restored.settings(True)
    await restored.exchange(V3.id)
    await restored.forget(V3.id)
    assert list(restored.saved) == [V2.id]
    assert restored.reading(V3.id) is None and KEYS.token not in restored.path.read_text()
    restored.changed.assert_awaited_with(V3.id)


async def test_mode_changed_by_remote_does_not_mark_unit_offline(service):
    await pair(service)
    ac = service.live[V3.id].connection
    # Pilot włączył chłodzenie po ostatnim odczycie OFF.
    ac.state = replace(STATE, mode="COOL")
    await service.exchange(V3.id, lan.Command(None, 22))
    assert service.reading(V3.id).target == 22
    # Po wyłączeniu pilotem zapis jest odrzucony, odczyt nadal aktualny.
    ac.send = AsyncMock(side_effect=lan.CommandRejected("Tryb zmieniony", STATE))
    with pytest.raises(lan.MideaError, match="Tryb zmieniony"):
        await service.exchange(V3.id, lan.Command(None, 23))
    assert not ac.closed and service.reading(V3.id) == STATE
    service.changed.assert_awaited_with(V3.id)


async def test_stale_failure_unconfirmed_and_recovery(service):
    await pair(service)
    live = service.live[V3.id]
    ac = live.connection
    await service.exchange(V3.id, lan.Command("HEAT", 21))
    assert service.payload(V3.id, midea.AC_TYPE) == "1 HEAT 2100"
    ac.state = replace(ac.state, indoor=None)
    await service.exchange(V3.id)
    assert service.payload(V3.id, midea.TEMP_TYPE) == "-1"
    live.updated -= midea.EXPIRE_SEC
    assert service.payload(V3.id, midea.AC_TYPE) == "-1"
    with pytest.raises(lan.MideaError, match="niedostępny"):
        await service.exchange(V3.id, lan.Command("COOL", 22))
    assert len(ac.commands) == 1
    await service.exchange(V3.id)
    ac.send = AsyncMock(return_value=ac.state)
    with pytest.raises(lan.MideaError, match="nie potwierdził"):
        await service.exchange(V3.id, lan.Command("COOL", None))
    assert service.reading(V3.id).mode == "HEAT"
    ac.read = AsyncMock(side_effect=RuntimeError(KEYS.key))
    with pytest.raises(lan.MideaError, match="Brak odpowiedzi"):
        await service.exchange(V3.id)
    assert ac.closed and KEYS.key not in repr(service.view([]))
    await service.exchange(V3.id)
    assert service.reading(V3.id) == STATE


async def test_background_read_and_shutdown(service):
    await pair(service)
    restored = midea.MideaService(service.path, AsyncMock())
    task = asyncio.create_task(restored.run())
    try:
        async with asyncio.timeout(2):
            while not restored.reading(V3.id):
                await asyncio.sleep(0.01)
        ac = restored.live[V3.id].connection
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert ac.closed and not ac.commands


@pytest.mark.parametrize("text,mode,target", [("AUTO 2250", "AUTO", 22.5), ("HEAT", "HEAT", None),
                                               ("OFF", "OFF", None), ("TEMP 1600", None, 16)])
def test_mqtt_command(text, mode, target):
    assert midea.parse_command(text) == lan.Command(mode, target)


@pytest.mark.parametrize("text", ["", "HEAT 2100 ", "DRY 2100", "TEMP", "HEAT 0000", "HEAT 2340",
                                  "FAN 2300", "COOL 3050", "HEAT 25.0", "ON OFF"])
def test_mqtt_rejects_unknown_command(text):
    with pytest.raises(lan.MideaError):
        midea.parse_command(text)

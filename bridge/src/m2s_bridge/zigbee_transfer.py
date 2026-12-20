# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zmiana łącza tego samego koordynatora M2S-ZNCP. Nigdy nie tworzy ani nie odtwarza sieci."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from . import box_link, radios, zigbee_model as zm, zigbee_z2s, zncp
from .zigbee_model import ZigbeeError

GUARD = "transport-guard.json"
READY = "transport-ready.json"


def load_guard(directory: Path) -> dict[str, Any] | None:
    try:
        raw = (directory / GUARD).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        guard = json.loads(raw)
        zm.check_backup(guard["network"])
        if not guard["box"] or not guard["pin"]:
            raise ValueError
    except (ValueError, KeyError, TypeError, ZigbeeError):
        raise ZigbeeError("nieprawidłowy zapis sieci przed zmianą łącza") from None
    return guard


def _check_identity(app: Any, guard: dict[str, Any], wifi: bool) -> None:
    expected = (guard["box"], guard["pin"]) if wifi else None
    if app.client.box_identity != expected:
        raise ZigbeeError("inne pudełko lub inne łącze niż wybrane przy zmianie połączenia")


async def _snapshot(app: Any, guard: dict[str, Any], wifi: bool) -> dict[str, Any]:
    # Otwarcie niektórych mostków USB wywołuje rozruch ESP. NET_NONE przez
    # chwilę po HELLO nie jest zgodą na FORM, nawet gdy istnieje kopia.
    async with asyncio.timeout(30):
        while True:
            _check_identity(app, guard, wifi)
            info = await app.client.net_info()
            if info.state == zncp.NET_UP:
                break
            await asyncio.sleep(0.5)
        if info.nwk != 0 or info.permit_left:
            raise ZigbeeError("wymagany działający koordynator z zamkniętym parowaniem")
        # Bez dodawania kopii do bazy zigpy przed potwierdzeniem tożsamości radia.
        await app.load_network_info(load_devices=True)
        _check_identity(app, guard, wifi)
        data = app.backups.from_network_state().as_open_coordinator_json()
        zm.check_backup(data)
        return data


def check_network(old: dict[str, Any], new: dict[str, Any]) -> None:
    fields = ("coordinator_ieee", "pan_id", "extended_pan_id", "channel", "nwk_update_id")
    before, after = old["network_key"], new["network_key"]
    if (any(old[field] != new[field] for field in fields)
            or before["key"] != after["key"] or before["sequence_number"] != after["sequence_number"]
            or after["frame_counter"] < before["frame_counter"]):
        raise ZigbeeError("zmieniła się sieć, koordynator lub cofnął się licznik ramek Zigbee")
    # Lista bieżących sąsiadów po restarcie może być krótsza. Porównujemy
    # tylko wpisy z kluczami udostępniane przez daną wersję firmware.
    keys = {item["ieee_address"]: item["link_key"] for item in new["devices"] if "link_key" in item}
    for item in old["devices"]:
        if "link_key" not in item:
            continue
        was = item["link_key"]
        now = keys.get(item["ieee_address"])
        if (not now or now["key"] != was["key"]
                or any(now[c] < was[c] for c in ("tx_counter", "rx_counter"))):
            raise ZigbeeError("brak klucza urządzenia lub cofnięty licznik łącza Zigbee")


async def verify(app: Any, guard: dict[str, Any], wifi: bool) -> None:
    check_network(guard["network"], await _snapshot(app, guard, wifi))


async def prepare(config_path: str) -> None:
    """Wyłącznie po zatrzymaniu usługi bridge, na dotychczasowym łączu."""
    from .zigbee import TAKEOVER_NAME, diagnostic_controller

    settings = zm.settings_from_env()
    directory = Path(settings.data_dir)
    if settings.radio != "m2s-ncp" or not (directory / zm.DB_NAME).is_file():
        raise ZigbeeError("zmiana łącza wymaga bazy urządzeń i koordynatora M2S-ZNCP")
    state = zigbee_z2s.load_state(directory)
    if ((state and state["phase"] != "imported")
            or any((directory / name).exists() for name in (TAKEOVER_NAME, GUARD, READY))):
        raise ZigbeeError("najpierw zakończ poprzednią zmianę radia lub import Zigbee")
    target = box_link.load_target(Path(config_path).parent / radios.FILE_NAME, box_link.KIND_ZNCP)
    guard: dict[str, Any] = {"box": target.box_id, "pin": target.pin}
    async with diagnostic_controller(settings, directory) as app:
        guard["network"] = await _snapshot(app, guard, settings.path.startswith("box://"))
    previous = directory / zm.BACKUP_NAME
    if previous.exists():
        old = json.loads(previous.read_text(encoding="utf-8"))
        zm.check_backup(old)
        check_network(old, guard["network"])
    zigbee_z2s.write_json(directory / GUARD, guard)

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zmiana łącza tego samego koordynatora M2S-ZNCP. Nigdy nie tworzy ani nie odtwarza sieci."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import box_link, radios, zigbee_model as zm, zigbee_z2s, zncp
from .zigbee_model import ZigbeeError

GUARD = "transport-guard.json"
READY = "transport-ready.json"


def load_guard(directory: Path) -> dict[str, Any] | None:
    try:
        guard = json.loads((directory / GUARD).read_text(encoding="utf-8"))
        _check_checkpoint_network(guard["network"])
        if not isinstance(guard["box"], str) or not guard["box"] or not box_link.FP_RE.fullmatch(guard["pin"]):
            raise ValueError
        if "provisional" in guard and (
            guard["provisional"] is not True or not radios.ID_RE.fullmatch(guard["box"])
            or not box_link.FP_RE.fullmatch(guard["token_sha256"])
        ):
            raise ValueError
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, ZigbeeError):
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
        _check_checkpoint_network(data)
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


def _check_checkpoint_network(data: dict[str, Any]) -> None:
    zm.check_backup(data)

    def uint(value: Any, bits: int) -> bool:
        return type(value) is int and 0 <= value < 1 << bits

    key = data["network_key"]
    if not (uint(data.get("nwk_update_id"), 8) and uint(key.get("sequence_number"), 8)
            and uint(key.get("frame_counter"), 32)):
        raise ZigbeeError("brak poprawnych liczników sieci w kopii Zigbee")
    if not isinstance(data.get("devices"), list):
        raise ZigbeeError("brak listy urządzeń w kopii Zigbee")
    for device in data["devices"]:
        ieee = device.get("ieee_address") if isinstance(device, dict) else None
        if not isinstance(ieee, str) or not re.fullmatch(r"[a-fA-F0-9]{16}", ieee):
            raise ZigbeeError("niepoprawny adres urządzenia w kopii Zigbee")
        if "link_key" in device:
            link = device["link_key"]
            if not (isinstance(link, dict) and isinstance(link.get("key"), str)
                    and re.fullmatch(r"[a-fA-F0-9]{32}", link["key"])
                    and uint(link.get("tx_counter"), 32) and uint(link.get("rx_counter"), 32)):
                raise ZigbeeError("niepoprawne dane łącza urządzenia w kopii Zigbee")


def _read_backup(directory: Path, *, required: bool) -> dict[str, Any] | None:
    try:
        backup = json.loads((directory / zm.BACKUP_NAME).read_text(encoding="utf-8"))
        _check_checkpoint_network(backup)
    except FileNotFoundError:
        if required:
            raise ZigbeeError("brak zapisanej kopii sieci Zigbee") from None
        return None
    except (OSError, ValueError, ZigbeeError):
        raise ZigbeeError("nie można potwierdzić zapisanej kopii sieci Zigbee") from None
    return backup


def _target_signature(target: box_link.Target) -> tuple[str, str, str]:
    if not radios.ID_RE.fullmatch(target.box_id):
        raise ZigbeeError("niepoprawny identyfikator przypisanego pudełka Zigbee")
    return target.box_id, target.pin, hashlib.sha256(target.token.encode("ascii")).hexdigest()


async def prepare(config_path: str, *, arm: bool = False) -> None:
    """Wyłącznie po zatrzymaniu łącznika. Najpierw zabezpiecz sieć z dysku, potem potwierdź ją na źródłowym łączu."""
    from .zigbee import TAKEOVER_NAME, diagnostic_controller

    settings = zm.settings_from_env()
    directory = Path(settings.data_dir)
    if settings.radio != "m2s-ncp" or not (directory / zm.DB_NAME).is_file():
        raise ZigbeeError("zmiana łącza wymaga bazy urządzeń i koordynatora M2S-ZNCP")
    state = zigbee_z2s.load_state(directory)
    provisional = load_guard(directory)
    if ((state is not None and state["phase"] != "imported")
            or any((directory / name).exists() for name in (TAKEOVER_NAME, READY))
            or (provisional is not None and (arm or provisional.get("provisional") is not True))):
        raise ZigbeeError("najpierw zakończ poprzednią zmianę radia lub import Zigbee")
    radios_path = Path(config_path).parent / radios.FILE_NAME
    target = box_link.load_target(radios_path, box_link.KIND_ZNCP)
    wifi = settings.path.startswith("box://")
    guard: dict[str, Any] = {"box": target.box_id, "pin": target.pin}
    if arm or provisional is not None:
        signature = _target_signature(target)
        if wifi:
            active_path = Path(settings.path.removeprefix("box://") or "/config/radios.json")
            if active_path != radios_path:
                active_target = box_link.load_target(active_path, box_link.KIND_ZNCP)
                if _target_signature(active_target) != signature:
                    raise ZigbeeError("niespójne przypisanie aktywnego pudełka Zigbee")
        if arm:
            guard.update(network=_read_backup(directory, required=True), provisional=True, token_sha256=signature[2])
            zigbee_z2s.write_json(directory / GUARD, guard)
            return
        if signature != (provisional["box"], provisional["pin"], provisional["token_sha256"]):
            raise ZigbeeError("zmieniło się przypisanie pudełka Zigbee")
    previous = provisional["network"] if provisional else _read_backup(directory, required=False)
    async with diagnostic_controller(settings, directory) as app:
        guard["network"] = await _snapshot(app, guard, wifi)
    if previous is not None:
        check_network(previous, guard["network"])
    zigbee_z2s.write_json(directory / GUARD, guard)

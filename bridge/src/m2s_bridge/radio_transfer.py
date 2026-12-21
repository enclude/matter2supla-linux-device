# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Operacje skryptu hosta wykonywane jako użytkownik łącznika. Dane sieci tylko na potokach."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import sys
import time
from typing import Any

from . import radios, thread_map
from .matter_client import MatterClient

ACTIONS = ("zigbee-id", "thread-id", "thread-read", "thread-source", "thread-usb", "thread-wifi", "thread-route",
           "matter-before", "matter-after")


class TransferError(Exception):
    """Komunikat bez odpowiedzi serwerów, danych od urządzeń i treści datasetu."""


def selected(service: radios.RadioService, kind: str) -> radios.StoredRadio:
    store = service.store
    box_id = store.thread_radio if kind == radios.KIND_THREAD else store.zigbee_radio
    box = store.radios.get(box_id) if box_id else None
    if (box is None or box.kind != kind or not box.confirmed or not box.token
            or not re.fullmatch(r"[a-f0-9]{12}", box.id) or not re.fullmatch(r"[a-f0-9]{64}", box.cert_sha256)):
        raise TransferError("brak przejętego pudełka tej roli z przypiętym certyfikatem")
    return box


async def active_dataset(service: radios.RadioService, expected: tuple[str, str] | None = None) -> str:
    box = selected(service, radios.KIND_THREAD)
    if expected is not None and (box.id, box.cert_sha256) != expected:
        raise TransferError("w trakcie przygotowania zmieniło się wybrane radio Thread lub jego certyfikat")
    service.check_dataset_target(box.id)
    client = service.client(box.id)
    status = await client.status()
    if (status.get("id") != box.id or status.get("kind") != box.kind
            or (status.get("thread") or {}).get("role") not in {"child", "router", "leader"}):
        raise TransferError("pudełko Thread nie potwierdziło aktywnej sieci")
    dataset = await client.dataset()
    if not dataset or not radios.parse_dataset(dataset).complete:
        raise TransferError("niepełny dataset aktywnej sieci Thread")
    return dataset


def detach_thread(service: radios.RadioService, expected_id: str, expected_pin: str, dataset: str) -> None:
    # Wyłącznie po zastąpieniu thread-br przez ot_rcp na tej samej płytce.
    # Po skasowaniu flash poprzedni token nie działa. Zostawiamy przypięcie
    # i kopię sieci. Do innej płytki nie wysyłamy unclaim ani resetu.
    box = selected(service, radios.KIND_THREAD)
    if (box.id, box.cert_sha256) != (expected_id, expected_pin) or not radios.parse_dataset(dataset).complete:
        raise TransferError("nie zgadza się pudełko lub brakuje pełnych danych Thread")
    store = service.store
    if store.zigbee_radio == box.id:
        raise TransferError("to samo pudełko jest przypisane także do Zigbee")
    store.previous_pins[box.id] = box.cert_sha256
    store.thread_dataset = dataset
    store.remove(box.id)


async def attach_thread(service: radios.RadioService, box_id: str, pin: str, ip: str, dataset: str,
                        port: int = radios.DEFAULT_PORT) -> None:
    # Po flashowaniu konsola USB jest źródłem ID, IP i pełnego odcisku.
    # Nie wybieramy urządzenia po nazwie ani kolejności ogłoszeń mDNS.
    address = ipaddress.IPv4Address(ip)
    if (not re.fullmatch(r"[a-f0-9]{12}", box_id) or not re.fullmatch(r"[a-f0-9]{64}", pin)
            or address.is_multicast or address.is_unspecified or not radios.parse_dataset(dataset).complete):
        raise TransferError("nieprawidłowe dane z konsoli Thread lub kopii")
    if service.store.thread_radio is not None or box_id in service.store.radios:
        raise TransferError("najpierw sprawdź wcześniejsze powiązanie pudełka w zakładce Radia")
    status = await radios.BoxClient(ip, port, pin=pin).status()
    if (status.get("id") != box_id or status.get("kind") != radios.KIND_THREAD or status.get("claimed") is not False
            or status.get("api") != radios.API_VERSION or status.get("thread", {}).get("has_dataset") is not False):
        raise TransferError("pudełko po wgraniu nie potwierdziło pustej roli Thread")
    service.boxes[box_id] = radios.BoxAdvert(
        instance=f"Matter2Supla Radio {box_id[-6:]}", id=box_id, kind=radios.KIND_THREAD,
        fw=status["fw"], chip=status["chip"], api=status["api"], port=port, claimed=False, role="disabled",
        network_name=None, ext_panid=None, channel=None, addresses=[ip], hostname=status.get("hostname", ""),
        seen_at=time.time(), https=True,
    )
    await service.adopt(box_id, cert_sha256=pin, console_fingerprint=pin)
    plan = await service.prepare_thread(box_id, "move", dataset=dataset)
    await service.start_switch(plan)
    if not service.job or not service.job.get("done") or service.store.thread_radio != box_id:
        raise TransferError("pudełko nie potwierdziło dołączenia do sieci Thread")


async def matter_proof(client: MatterClient, before: dict[str, Any] | None = None) -> dict[str, Any]:
    """Porównaj parowania i potwierdź drogę do wcześniej odpowiadającego urządzenia bez jego przełączania."""
    nodes = await client.command("get_nodes") or []
    ids = sorted(int(n["node_id"]) for n in nodes)
    if before is not None and (ids != before["nodes"] or not client.server_info.get("thread_credentials_set")):
        raise TransferError("kontroler nie potwierdził dotychczasowych parowań lub danych Thread")
    targets = []
    for node in nodes:
        attrs = node.get("attributes") or {}
        if node.get("available") and thread_map.is_thread(attrs) and attrs.get(thread_map.ROLE_ATTRIBUTE) in (4, 5, 6):
            targets.append(node["node_id"])
    if before is not None:
        targets = [i for i in before["responding"] if i in targets]
    responding = []
    for node_id in targets[:3]:
        try:
            async with asyncio.timeout(6):
                role = await client.read_attribute(node_id, thread_map.ROLE_ATTRIBUTE)
            if role in (4, 5, 6):
                responding.append(node_id)
                if before is not None:
                    break
        except Exception:  # pojedyncza niedostępna lampa nie przesądza o całej sieci
            continue
    if before and before["responding"] and not responding:
        raise TransferError("jeszcze nie ma odpowiedzi z poprzednio dostępnego routera Matter po Thread")
    return {"nodes": ids, "responding": responding}


async def run(action: str, service: radios.RadioService, url: str) -> None:
    def line() -> str:
        value = sys.stdin.readline(1024)
        if not value.endswith("\n"):
            raise TransferError("niepełne dane wejściowe zmiany radia")
        return value.rstrip("\r\n")

    if action in ("thread-id", "zigbee-id"):
        box = selected(service, radios.KIND_THREAD if action == "thread-id" else radios.KIND_ZIGBEE_NCP)
        print(f"id={box.id}\nfingerprint={box.cert_sha256}")
    elif action in ("thread-read", "thread-source"):
        if sys.stdout.isatty():
            raise TransferError("dane sieci Thread wymagają potoku")
        expected = (line(), line()) if action == "thread-source" else None
        print(await active_dataset(service, expected))
    elif action == "thread-usb":
        detach_thread(service, line(), line(), line())
    elif action == "thread-wifi":
        async def set_dataset(dataset: str) -> None:
            async with MatterClient(url) as client:
                await client.command("set_thread_dataset", dataset=dataset)
        service.set_controller_dataset = set_dataset
        await attach_thread(service, line(), line(), line(), line())
    elif action == "thread-route":
        box = selected(service, radios.KIND_THREAD)
        await service.refresh_status(box.id)
        if (service.route_check() or {}).get("level") != "ok":
            raise TransferError("brak potwierdzonej trasy przez pudełko Thread")
    elif action in ("matter-before", "matter-after"):
        before = json.loads(sys.stdin.read(65536)) if action == "matter-after" else None
        async with MatterClient(url) as client:
            proof = await matter_proof(client, before)
        if before is None:
            print(json.dumps(proof))
        elif proof["responding"]:
            print("Potwierdzono parowania i odczyt na żywo z urządzenia Matter przez Thread.")
        else:
            print("Parowania zgodne. Brak dostępnego routera Matter do próby odczytu przed zmianą.")
    else:
        raise TransferError("nieznana operacja zmiany radia")

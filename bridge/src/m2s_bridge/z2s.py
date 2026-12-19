# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przeniesienie jednej sieci Z2S na wybrany koordynator Wi-Fi. Obraz pozostaje w pamięci."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
from typing import Any

from .radios import BoxUnreachable, RadioError
from .zigbee_model import ZigbeeError

SIZE = 16384
POLL_SECONDS = 3
RETURN_SECONDS = 150


def decode_backup(data: dict[str, Any]) -> tuple[bytes, bytes]:
    raw = data.get("image")
    if not isinstance(raw, str) or len(raw) != 4 * ((SIZE + 2) // 3):
        raise ZigbeeError("Wybierz kopię zb_storage o rozmiarze 16 KiB.")
    try:
        image = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ZigbeeError("Nie można odczytać kopii zb_storage.") from None
    if len(image) != SIZE or len(set(image)) < 3 or image.startswith(b"\xe9"):
        raise ZigbeeError("Pusty lub nieprawidłowy obraz zb_storage.")
    ieee = data.get("ieee")
    if not isinstance(ieee, str) or not re.fullmatch("[0-9a-fA-F]{16}", ieee) or int(ieee, 16) in (0, 2**64 - 1):
        raise ZigbeeError("Podaj adres IEEE starego koordynatora (16 cyfr szesnastkowych).")
    return bytes.fromhex(ieee)[::-1], image


def _network_id(box: str, radio: Any, zb: dict[str, Any], configured: bool) -> str:
    # Zmiana sieci, przypięcia lub zakończenie innej próby unieważnia otwarte potwierdzenie.
    fields = (box, radio.cert_sha256, configured, zb.get("network"), zb.get("channel"),
              zb.get("panid"), zb.get("ext_panid"), zb.get("z2s_id"))
    return hashlib.sha256(repr(fields).encode()).hexdigest()[:24]


class Importer:
    def __init__(self) -> None:
        self.busy = False
        self.message = ""

    def view(self, manager: Any) -> dict[str, Any]:
        service, radios = manager.zigbee, manager.radios
        box = radios.store.zigbee_radio
        radio = radios.store.radios.get(box)
        supported = bool(service and service.enabled and getattr(service, "settings", None)
                         and service.settings.radio == "m2s-ncp" and service.settings.path.startswith("box://"))
        state = service.z2s_status() if supported else {}
        busy = self.busy or bool(state.get("busy"))
        status = radios.status.get(box) or {}
        zb = status.get("zigbee") or {}
        configured = bool(supported and service.configured())
        replace = configured or zb.get("network") == "up"
        reason = ""
        if not supported:
            reason = "Import wymaga koordynatora zigbee-ncp przez Wi-Fi."
        elif not radio or radio.kind != "zigbee-ncp" or not radio.confirmed or not radio.cert_sha256:
            reason = "Wybierz przejęte pudełko zigbee-ncp jako radio Zigbee."
        elif busy or box in radios.busy:
            reason = "Trwa operacja na radiu."
        elif box in radios.status_error or not status or box in radios.problems:
            reason = "Sprawdź połączenie z koordynatorem."
        elif zb.get("z2s") not in ("ready", "ok", "failed"):
            reason = "Zaktualizuj firmware koordynatora do wersji z obsługą importu Z2S."
        elif zb.get("network") not in ("none", "up") or (status.get("ota") or {}).get("pending_verify"):
            reason = "Poczekaj na zakończenie startu koordynatora."
        elif zb.get("permit_s") or getattr(manager.zigbee_updates, "job", None) or manager._zigbee_join_active():
            reason = "Poczekaj na zakończenie parowania lub aktualizacji Zigbee."
        available = bool(not reason and state.get("available") and state.get("radio_id") == box)
        if not reason and state.get("pending"):
            reason = "Przerwano poprzednią operację. Przywróć kopię na tym samym radiu."
        return dict(supported=supported, ready=not reason, reason=reason, replace=replace, busy=busy,
                    available=available, radio_id=box or "", message=self.message,
                    network_id=_network_id(box, radio, zb, configured) if radio else "")

    async def run(self, manager: Any, data: dict[str, Any], *, rollback: bool) -> str:
        service, radios = manager.zigbee, manager.radios
        view = self.view(manager)
        box = view["radio_id"]
        if not view["available" if rollback else "ready"]:
            raise ZigbeeError(view["reason"] or "Brak kopii dla tego koordynatora.")
        if data.get("radio_id") != box or data.get("network_id") != view["network_id"]:
            raise ZigbeeError("Zmieniono radio lub sieć. Odśwież panel.")
        if rollback:
            if data.get("confirm") != "PRZYWRÓĆ":
                raise ZigbeeError("Potwierdź przywrócenie kopii Zigbee.")
        else:
            if data.get("stopped") is not True:
                raise ZigbeeError("Wyłącz poprzedni koordynator Z2S.")
            if data.get("replace") is not view["replace"] or (view["replace"] and data.get("confirm") != "ZASTĄP"):
                raise ZigbeeError("Potwierdź zastąpienie istniejącej sieci Zigbee.")
            ieee, image = decode_backup(data)

        self.busy = True
        radios.busy[box] = "przywracanie sieci Zigbee" if rollback else "import Z2S"
        self.message = ""
        try:
            status = await radios.refresh_status(box)
            if not status or await radios.check_token(box) is not True:
                raise ZigbeeError("Koordynator nie potwierdził połączenia.")
            live = status.get("zigbee") or {}
            if (radios.store.zigbee_radio != box or live.get("permit_s") or
                    live.get("z2s") not in ("ready", "ok", "failed") or
                    _network_id(box, radios.store.radios[box], live, service.configured()) != view["network_id"]):
                raise ZigbeeError("Stan koordynatora się zmienił. Odśwież panel.")
            if rollback:
                await service.rollback_z2s()
                self.message = "Przywrócono kopię Zigbee. Sprawdź dostępność urządzeń."
            else:
                async def upload() -> None:
                    await upload_and_wait(radios, box, ieee, image, view["replace"])

                await service.import_z2s(replace=view["replace"], upload=upload, radio_id=box)
                self.message = "Wczytano sieć Z2S. Wybudź urządzenia bateryjne i sprawdź raporty."
            await radios.refresh_status(box)
            return self.message
        except (RadioError, ZigbeeError) as err:
            self.message = str(err)
            raise
        finally:
            radios.busy.pop(box, None)
            self.busy = False


async def upload_and_wait(radios: Any, box: str, ieee: bytes, image: bytes, replace: bool) -> None:
    if radios.store.zigbee_radio != box:
        raise ZigbeeError("Zmieniono koordynator. Przerwano import.")
    op = (secrets.randbelow(2**32 - 1) + 1).to_bytes(4, "big")
    payload = op + bytes([replace]) + ieee + image
    try:
        result = await radios.client(box).request("POST", "/api/zigbee/import-z2s", auth=True,
                                                 data=payload, timeout=45, retries=0)
        if result.get("ok") is not True:
            raise ZigbeeError("Pudełko nie przyjęło kopii Z2S.")
    except BoxUnreachable:
        # Restart może wyprzedzić odpowiedź HTTP. Nie ponawiaj zapisu.
        pass
    deadline = asyncio.get_running_loop().time() + RETURN_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(POLL_SECONDS)
        status = await radios.refresh_status(box)
        zb = (status or {}).get("zigbee") or {}
        if zb.get("z2s_id") != op.hex():
            continue
        if zb.get("z2s") == "failed":
            raise ZigbeeError("Koordynator nie odtworzył sieci Z2S. Sprawdź kopię i przywróć poprzednią sieć.")
        if zb.get("z2s") == "ok" and zb.get("network") == "up" and await radios.check_token(box) is True:
            return
    raise ZigbeeError("Nie potwierdzono importu po restarcie. Sprawdź zasilanie i stan koordynatora.")

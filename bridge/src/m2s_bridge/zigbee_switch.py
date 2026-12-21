# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Potwierdzanie pojedynczego Włącz/Wyłącz z panelu na koordynatorze M2S-ZNCP."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from .zigbee_model import ZigbeeError

log = logging.getLogger(__name__)

# Wyszukanie trasy na ESP potrafi skończyć się dopiero po 10-12 s.
SEND_SEC = 14.0
RETRY_DELAY_SEC = 0.5
READ_SEC = 6.0
NO_ROUTE = 0xD0
NO_ACK = 0xA7


class SwitchError(ZigbeeError):
    """Opis przeznaczony dla panelu. Surowe błędy transportu zostają w dzienniku."""


async def execute(
    cluster: Any, on: bool, current: Callable[[], bool], label: str, lookup: Callable[[], Awaitable[None]]
) -> Any:
    """Odpowiedź ZCL lub stan z urządzenia. Żadnych ponowień w tle po powrocie do panelu."""
    reported: bool | None = None
    code = None

    def report(event: Any) -> None:
        nonlocal reported
        if getattr(event, "attribute_id", None) == 0 and event.value in (0, 1):
            reported = bool(event.value)

    def check_current() -> None:
        if not current():
            raise SwitchError("Sterowanie przerwane. Sprawdź bieżący stan urządzenia.")

    unsubscribe = cluster.on_event("attribute_report", report)
    try:
        # Potwierdzenie APS pomaga radiu dostarczyć ramkę. Samego ACK nie
        # uznajemy za zmianę stanu. Czekamy też na odpowiedź aplikacji (ZCL).
        for attempt in range(2):
            check_current()
            try:
                async with asyncio.timeout(SEND_SEC):
                    result = await (cluster.on if on else cluster.off)(ask_for_ack=True, retries=0)
            except Exception as err:  # noqa: BLE001 - timeout, błąd transportu lub stosu Zigbee
                status = getattr(err, "status", None)
                code = status if isinstance(status, int) else None
                log.warning("Zigbee: %s - próba %d, %s: %s", label, attempt + 1, type(err).__name__, err)
                check_current()
                # Tylko jawny brak trasy kończy wysyłkę bez dostarczenia.
                # Po timeout lub utracie ACK pierwsza ramka może wciąż dotrzeć.
                if code == NO_ROUTE and attempt == 0 and reported is None:
                    await lookup()
                    await asyncio.sleep(RETRY_DELAY_SEC)
                    if reported is None:
                        continue
                break
            else:
                check_current()
                if result is None:
                    code = None
                    break
                return result

        check_current()
        actual = reported
        if actual is None:
            try:
                async with asyncio.timeout(READ_SEC):
                    values, _ = await cluster.read_attributes([0], allow_cache=False, retries=0)
                if values.get(0) in (0, 1):
                    actual = bool(values[0])
                else:
                    actual = reported
            except Exception as err:  # noqa: BLE001 - również odczyt może się nie udać
                log.info("Zigbee: %s - odczyt OnOff, %s: %s", label, type(err).__name__, err)
                actual = reported
            check_current()
        if actual is on:
            log.info("Zigbee: %s - stan potwierdzony przez %s", label, "raport" if reported is not None else "odczyt")
            return None
        if actual is not None:
            state = "włączone" if actual else "wyłączone"
            raise SwitchError(f"Zigbee: urządzenie nadal zgłasza, że jest {state}.")
        reason = {NO_ROUTE: "brak trasy do urządzenia (0xD0)", NO_ACK: "brak potwierdzenia odbioru (0xA7)"}
        message = reason.get(code, "urządzenie nie odpowiedziało")
        raise SwitchError(f"Zigbee: {message}. Nie udało się potwierdzić stanu. Sprawdź połączenie na mapie.")
    finally:
        unsubscribe()

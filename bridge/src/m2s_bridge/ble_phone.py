# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Parowanie Matter przez Bluetooth telefonu: przeglądarka (Web Bluetooth) jest radiem kontrolera.

Kontroler (`matterjs-server` z `BLE_PROXY=true`) wystawia na pętli zwrotnej WebSocket `/ble` bez
uwierzytelniania (protokół: docs/dla-rozwijajacych/ble-przez-telefon.md). Strona panelu na telefonie łączy się
z łącznikiem (`/api/ble-phone/ws`, sesja panelu, ten sam adres HTTPS), a łącznik przekazuje ramki do `/ble`
bez zmian. WebSocket kontrolera nigdy nie jest wystawiany do sieci.

Przeglądarka nie widzi danych ogłoszenia Bluetooth (bez flagi eksperymentalnej w Chrome), więc ogłoszenie
dla kontrolera (dane usługi 0xFFF6) składa się z kodu parowania: `pairing_advert`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

MAX_FRAME = 64 * 1024          # ramki BTP mają najwyżej 247 B; JSON z listą charakterystyk - kilka KB
MAX_SESSION_SEC = 15 * 60      # parowanie z wykrywaniem trwa zwykle 1-4 min
HEARTBEAT_SEC = 15.0           # martwy telefon (zgaszony ekran, zmiana aplikacji) rozłącza też kontroler
PHONE_OPCODES = {0x02, 0x03}   # telefon -> kontroler: NOTIFICATION, READ_RESPONSE
COMMAND_LOG = {"start_scan", "stop_scan", "connect", "disconnect", "discover_services", "discover_characteristics",
               "read_characteristic", "write_and_subscribe", "unsubscribe_characteristic", "request_mtu"}

_B38 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-."

# Verhoeff (cyfra kontrolna ręcznego kodu parowania Matter)
_VD = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VP = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


class PairingCodeError(ValueError):
    pass


def _verhoeff_ok(digits: str) -> bool:
    check = 0
    for i, ch in enumerate(reversed(digits)):
        check = _VD[check][_VP[i % 8][int(ch)]]
    return check == 0


def _base38_decode(text: str) -> bytes:
    out = bytearray()
    for start in range(0, len(text), 5):
        chunk = text[start:start + 5]
        value = 0
        for ch in reversed(chunk):
            index = _B38.find(ch)
            if index < 0:
                raise PairingCodeError(f"niedozwolony znak w kodzie QR: {ch!r}")
            value = value * 38 + index
        size = {5: 3, 4: 2, 2: 1}.get(len(chunk))
        if size is None:
            raise PairingCodeError("błędna długość kodu QR")
        if value >= 1 << (8 * size):
            raise PairingCodeError("kod QR uszkodzony")
        out += value.to_bytes(size, "little")
    return bytes(out)


@dataclass(frozen=True)
class PairingInfo:
    discriminator: int          # 12 bitów (z QR) albo 4 bity przesunięte w górę (kod ręczny)
    short: bool                 # True = kod ręczny: znane tylko 4 górne bity wyróżnika
    vendor_id: int | None
    product_id: int | None

    def service_data(self) -> bytes:
        """8 bajtów danych usługi 0xFFF6 (Matter, ogłoszenie BLE): kod operacji 0, wyróżnik (bity wersji = 0),
        VID, PID, bajt dodatkowych danych = 0 (kontroler nie czyta wtedy C3)."""
        return struct.pack("<BHHHB", 0, self.discriminator & 0x0FFF, self.vendor_id or 0, self.product_id or 0, 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_data": base64.b64encode(self.service_data()).decode(),
            "discriminator": self.discriminator,
            "short": self.short,
            "vendor_id": self.vendor_id,
            "product_id": self.product_id,
        }


def parse_pairing_code(code: str) -> PairingInfo:
    """Kod QR (`MT:...`) albo ręczny kod parowania (11 lub 21 cyfr, z myślnikami lub spacjami)."""
    code = code.strip()
    if code.upper().startswith("MT:"):
        raw = _base38_decode(code[3:].split("*")[0].upper())
        if len(raw) < 11:
            raise PairingCodeError("kod QR za krótki")
        bits = int.from_bytes(raw[:11], "little")
        version = bits & 0x7
        vendor = (bits >> 3) & 0xFFFF
        product = (bits >> 19) & 0xFFFF
        discriminator = (bits >> 45) & 0xFFF
        passcode = (bits >> 57) & 0x7FFFFFF
        if version != 0 or not 0 < passcode < 99999999:
            raise PairingCodeError("nieobsługiwany albo uszkodzony kod QR")
        return PairingInfo(discriminator, False, vendor or None, product or None)
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) != len(code.replace("-", "").replace(" ", "")) or len(digits) not in (11, 21):
        raise PairingCodeError("kod parowania: MT:… z kodu QR albo 11 lub 21 cyfr")
    if not _verhoeff_ok(digits):
        raise PairingCodeError("błędna cyfra kontrolna kodu parowania - sprawdź, czy kod jest przepisany dokładnie")
    first = int(digits[0])
    if first > 7:
        raise PairingCodeError("nieobsługiwany kod parowania")
    chunk2 = int(digits[1:6])
    short = ((first & 0x3) << 2) | (chunk2 >> 14)
    vendor = product = None
    if first & 0x4:
        if len(digits) != 21:
            raise PairingCodeError("kod parowania zapowiada producenta, ale ma 11 cyfr")
        vendor, product = int(digits[10:15]), int(digits[15:20])
    return PairingInfo(short << 8, True, vendor, product)


def ble_url(matter_url: str) -> str:
    """ws://127.0.0.1:5580/ws -> ws://127.0.0.1:5580/ble (ten sam serwer HTTP kontrolera)."""
    base = matter_url.rstrip("/")
    if base.endswith("/ws"):
        base = base[:-3]
    return base + "/ble"


class BlePhoneRelay:
    """Jedna sesja telefonu naraz: przekazywanie ramek telefon <-> `/ble` kontrolera."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._lock = asyncio.Lock()
        self.started: float | None = None
        self.peer: str | None = None
        self.last_command: str | None = None
        self.lost = False                      # Bluetooth zerwany nie na polecenie kontrolera
        self._released = False                 # kontroler sam zlecił rozłączenie
        self._connect_id: Any = None           # id ostatniego polecenia `connect`

    def forget(self) -> None:
        """Nowe parowanie bez telefonu: wynik poprzedniej sesji już go nie dotyczy."""
        if not self.active:
            self.lost = False

    def _from_phone(self, message: dict[str, Any]) -> None:
        if message.get("event") == "disconnected":
            self.lost = self.lost or not self._released
        elif self._connect_id is not None and message.get("id") == self._connect_id and message.get("success") is True:
            self.lost = self._released = False

    def _from_controller(self, message: dict[str, Any]) -> None:
        if message.get("command") == "connect":
            self._connect_id = message.get("id")
        elif message.get("command") == "disconnect":
            self._released = True

    @property
    def active(self) -> bool:
        return self._lock.locked()

    def view(self) -> dict[str, Any]:
        return {"active": self.active, "since": int(self.started) if self.started else None,
                "last_command": self.last_command, "lost": self.lost}

    async def run(self, phone: Any, peer: str | None) -> str:
        """`phone` to aiohttp WebSocketResponse (po prepare). Zwraca powód zakończenia (do dziennika)."""
        import websockets
        from aiohttp import WSMsgType

        if self._lock.locked():
            await phone.send_json({"type": "m2s_error", "message": "trwa już parowanie przez inny telefon"})
            return "zajęte"
        async with self._lock:
            self.started, self.peer, self.last_command = time.time(), peer, None
            self.lost, self._released, self._connect_id = False, False, None
            try:
                upstream = await websockets.connect(self.url, max_size=MAX_FRAME, open_timeout=10,
                                                    ping_interval=None)
            except (OSError, asyncio.TimeoutError, websockets.exceptions.WebSocketException) as err:
                await phone.send_json({"type": "m2s_error", "message": "kontroler nie przyjmuje pośrednika Bluetooth "
                                       f"(BLE_PROXY): {err}"})
                return f"brak połączenia z kontrolerem: {err}"
            log.info("bluetooth telefonu: sesja z %s rozpoczęta", peer)
            reason = "koniec"

            async def phone_to_controller() -> str:
                async for msg in phone:
                    if msg.type == WSMsgType.TEXT:
                        if len(msg.data) > MAX_FRAME:
                            return "za duża ramka z telefonu"
                        try:
                            message = json.loads(msg.data)
                        except ValueError:
                            return "błędny JSON z telefonu"
                        if not isinstance(message, dict):
                            return "błędny JSON z telefonu"
                        self._from_phone(message)
                        await upstream.send(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        data = msg.data
                        if len(data) < 3 or len(data) > MAX_FRAME or data[0] not in PHONE_OPCODES:
                            return "błędna ramka binarna z telefonu"
                        await upstream.send(data)
                    elif msg.type == WSMsgType.ERROR:
                        return "błąd połączenia z telefonem"
                return "telefon się rozłączył"

            async def controller_to_phone() -> str:
                async for data in upstream:
                    if isinstance(data, str):
                        try:
                            message = json.loads(data)
                            command = message.get("command")
                        except (ValueError, AttributeError):
                            message, command = {}, None
                        self._from_controller(message)
                        if command in COMMAND_LOG:
                            self.last_command = command
                            log.info("bluetooth telefonu: kontroler zleca %s", command)
                        await phone.send_str(data)
                    else:
                        await phone.send_bytes(data)
                return "kontroler zamknął połączenie"

            tasks = [asyncio.create_task(phone_to_controller()), asyncio.create_task(controller_to_phone())]
            try:
                done, _ = await asyncio.wait(tasks, timeout=MAX_SESSION_SEC, return_when=asyncio.FIRST_COMPLETED)
                if done:
                    task = done.pop()
                    try:
                        reason = task.result()
                    except Exception as err:   # zerwane połączenie po którejkolwiek stronie
                        reason = f"przerwane: {type(err).__name__}"
                else:
                    reason = "przekroczony czas sesji"
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await upstream.close()
                if not phone.closed:
                    await phone.close()
                log.info("bluetooth telefonu: sesja zakończona (%s)", reason)
                self.started = None
                # Koniec sesji to też koniec Bluetootha. Panel pokazuje to tylko w trakcie parowania.
                self.lost = self.lost or not self._released
            return reason

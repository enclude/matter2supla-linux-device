# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Klimatyzatory Midea AC i CC. Wykrywanie i sterowanie w sieci lokalnej.

Do chmury idzie wyłącznie żądanie właściciela podczas dodawania urządzenia V3.
Konto nie trafia do Discover (trzyma dane logowania w zmiennych klasowych).
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import math
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from msmart.const import DISCOVERY_MSG
from msmart.device import AirConditioner, CommercialAirConditioner
from msmart.device.AC.command import StateResponse
from msmart.device.CC.command import QueryResponse
from msmart.discover import Discover, _DiscoverProtocol
from msmart.lan import LAN

# Nawet przy zwykłym INFO msmart.lan wypisuje klucz sesji. Zatrzymujemy wpisy
# bibliotek przed dziennikiem procesu, również przy włączonym DEBUG i na /dev.
for _namespace in ("msmart", "midealocal"):
    _logger = logging.getLogger(_namespace)
    _logger.setLevel(logging.CRITICAL + 1)
    _logger.addHandler(logging.NullHandler())
    _logger.propagate = False

CLOUD_AVAILABLE = sys.version_info >= (3, 12)
PROVIDERS = {"smarthome": "SmartHome", "nethome": "NetHome Plus"}
LOCAL_NETS = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
AC, CC = 0xAC, 0xCC
PORT = 6444
MODES = ("AUTO", "COOL", "HEAT", "DRY", "FAN")
SETPOINT_MODES = ("AUTO", "COOL", "HEAT")
FAN_MODES = (*SETPOINT_MODES, "FAN")
_FAN_SPEEDS = ("AUTO", "SILENT", "LOW", "MEDIUM", "HIGH", "MAX", "L1", "L2", "L3", "L4", "L5", "L6", "L7")
_AC_PERCENTAGES = {speed.name: speed.value for speed in AirConditioner.FanSpeed if 1 <= speed.value <= 100}


class MideaError(Exception):
    """Komunikat bez danych konta, sekretów LAN i odpowiedzi serwerów."""


def local_ip(value: Any) -> str:
    try:
        if isinstance(value, str) and any(ipaddress.IPv4Address(value) in net for net in LOCAL_NETS):
            return value
    except ValueError:
        pass
    raise MideaError("Podaj prywatny adres IPv4 klimatyzatora w sieci lokalnej.")


@dataclass(frozen=True)
class Endpoint:
    ip: str
    device_id: int = field(repr=False)
    version: int
    kind: int

    def __post_init__(self) -> None:
        local_ip(self.ip)
        if (type(self.device_id) is not int or not 0 < self.device_id < 2**48
                or type(self.version) is not int or self.version not in (2, 3)
                or type(self.kind) is not int or self.kind not in (AC, CC)):
            raise MideaError("Nieobsługiwany typ lub wersja modułu Midea.")

    @property
    def id(self) -> str:
        # Stały identyfikator w panelu, YAML i MQTT. Bez IP, numeru seryjnego i identyfikatora producenta.
        return hashlib.blake2s(f"midea:{self.kind}:{self.device_id}".encode(), digest_size=6).hexdigest()


@dataclass(frozen=True)
class Keys:
    token: str = field(repr=False)
    key: str = field(repr=False)

    def __post_init__(self) -> None:
        if (not isinstance(self.token, str) or not re.fullmatch(r"(?:[a-fA-F0-9]{64}){1,2}", self.token)
                or not isinstance(self.key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", self.key)):
            raise MideaError("Token wymaga 64 lub 128 znaków szesnastkowych, a klucz 64.")


class _Discovery(_DiscoverProtocol):
    """Zapytanie UDP z msmart-ng. Pomija V1, dla którego SDK otwiera dodatkowe połączenia TCP."""

    def __init__(self, ip: str | None):
        super().__init__(**({} if ip is None else {"target": ip}))
        self.ip = ip
        self.responses: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue(maxsize=256)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if (self.ip is None or addr[0] == self.ip) and not self.responses.full():
            self.responses.put_nowait((addr[0], data))

    async def collect(self) -> list[Endpoint]:
        devices: dict[str, Endpoint] = {}
        try:
            async with asyncio.timeout(3):
                while True:
                    ip, data = await self.responses.get()
                    try:
                        local_ip(ip)
                        version = Discover._get_device_version(data)
                        if version not in (2, 3):
                            continue
                        info = await Discover._get_device_info(ip, version, data)
                        if info["port"] != PORT:
                            continue
                        unit = Endpoint(ip, info["device_id"], version, info["device_type"])
                    except Exception:
                        continue  # pojedyncza błędna odpowiedź nie gubi pozostałych urządzeń
                    devices[unit.id] = unit
                    if self.ip is not None:
                        break
        except TimeoutError:
            pass
        return list(devices.values())


async def discover(ip: str | None = None, *, known_ips: tuple[str, ...] = ()) -> list[Endpoint]:
    """Wykrywanie bez logowania. Przy podanym IP kończy się po odpowiedzi tego modułu."""
    protocol = _Discovery(local_ip(ip) if ip is not None else None)
    targets = dict.fromkeys(local_ip(addr) for addr in known_ips) if ip is None else ()
    try:
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: protocol, local_addr=("0.0.0.0", 0))
        try:
            # Część modułów odpowiada tylko po IP. W tym samym oknie 3 s sprawdź
            # zapisane adresy. Wyniki wciąż pochodzą wyłącznie z odpowiedzi UDP.
            for addr in targets:
                for port in (6445, 20086):
                    try:
                        transport.sendto(DISCOVERY_MSG, (addr, port))
                    except OSError:
                        continue
            return await protocol.collect()
        finally:
            transport.close()
    except Exception:
        raise MideaError("Wyszukiwanie nie powiodło się. Sprawdź sieć i spróbuj ponownie.") from None


async def _check_cloud_host(request: aiohttp.ClientRequest, handler: Any) -> aiohttp.ClientResponse:
    # Konto SmartHome może mieć regionalny serwer wybrany przez usługę Midea.
    url = request.url
    if (url.scheme != "https" or url.port != 443 or url.user is not None
            or not (url.host or "").endswith((".appsmb.com", ".smartmidea.net", ".midea.com"))):
        raise MideaError("Nieznany serwer konta Midea. Wpisz token i klucz ręcznie.")
    return await handler(request)


async def owner_keys(unit: Endpoint, provider: str, account: str, password: str) -> list[Keys]:
    """Pary LAN tylko dla wybranego klimatyzatora z listy urządzeń zalogowanego właściciela."""
    if not CLOUD_AVAILABLE:
        raise MideaError("Logowanie do chmury wymaga Pythona 3.12. Możesz podać token i klucz ręcznie.")
    if (unit.version != 3 or provider not in PROVIDERS
            or not isinstance(account, str) or not 1 <= len(account.strip()) <= 254
            or not isinstance(password, str) or not 1 <= len(password) <= 256):
        raise MideaError("Wybierz aplikację i wpisz dane własnego konta Midea.")
    try:
        from midealocal.cloud import get_midea_cloud

        async with asyncio.timeout(30), aiohttp.ClientSession(
            trust_env=False, middlewares=(_check_cloud_host,), cookie_jar=aiohttp.DummyCookieJar(),
        ) as session:
            cloud = get_midea_cloud(PROVIDERS[provider], session, account.strip(), password)
            if not await cloud.login():
                raise MideaError("Logowanie do Midea nie powiodło się. Sprawdź aplikację i dane konta.")
            info = await cloud.get_device_info(unit.device_id)
            if not info or info.get("type") != unit.kind:
                raise MideaError("Na tym koncie nie znaleziono wybranego klimatyzatora. Sprawdź aplikację i konto.")
            pairs = await cloud.get_cloud_keys(unit.device_id)
            keys = [Keys(pair["token"], pair["key"]) for pair in pairs.values()]
            if keys:
                return list(dict.fromkeys(keys))
    except MideaError:
        raise
    except Exception:
        # Biblioteki potrafią wstawiać do treści wyjątku całe odpowiedzi usługi.
        pass
    raise MideaError("Nie udało się pobrać danych z konta Midea. Sprawdź logowanie lub wpisz token i klucz ręcznie.")


@dataclass(frozen=True)
class Reading:
    mode: str
    target: float
    indoor: float | None
    outdoor: float | None
    modes: tuple[str, ...]
    minimum: float
    maximum: float
    fan_speed: str | int | None = None
    fan_speeds: tuple[str, ...] = ()
    fan_custom: bool = False


class CommandRejected(MideaError):
    """Odczyt się udał, lecz żądanie nie pasuje do bieżącego trybu lub możliwości urządzenia."""

    def __init__(self, message: str, reading: Reading):
        super().__init__(message)
        self.reading = reading


@dataclass(frozen=True)
class Command:
    mode: str | None
    target: float | None
    fan_speed: str | int | None = None

    def __post_init__(self) -> None:
        if self.mode not in (*MODES, "ON", "OFF", None) or (
                self.mode is None and self.target is None and self.fan_speed is None):
            raise MideaError("Wybierz tryb, temperaturę lub prędkość wentylatora.")
        if self.target is not None:
            if self.mode not in (*SETPOINT_MODES, None):
                raise MideaError("W tym trybie nie można ustawić temperatury.")
            if (type(self.target) not in (int, float) or not 16 <= self.target <= 30
                    or self.target * 2 != int(self.target * 2)):
                raise MideaError("Podaj temperaturę od 16 do 30°C co 0,5°C.")
        if self.fan_speed is not None:
            if self.mode not in (*FAN_MODES, None):
                raise MideaError("W tym trybie nie można ustawić prędkości wentylatora.")
            if not ((type(self.fan_speed) is str and self.fan_speed in _FAN_SPEEDS)
                    or (type(self.fan_speed) is int and 1 <= self.fan_speed <= 100)):
                raise MideaError("Wybierz prędkość wentylatora albo podaj całkowity procent od 1 do 100.")

    def check(self, current: Reading) -> None:
        if self.mode in MODES and self.mode not in current.modes:
            raise MideaError("Ten klimatyzator nie obsługuje wybranego trybu.")
        if self.target is not None:
            if (self.mode or current.mode) not in SETPOINT_MODES:
                raise MideaError("Najpierw wybierz grzanie, chłodzenie lub tryb automatyczny.")
            if not current.minimum <= self.target <= current.maximum:
                raise MideaError(f"Ustaw temperaturę od {current.minimum:g} do {current.maximum:g}°C.")
        if self.fan_speed is not None:
            if (self.mode or current.mode) not in FAN_MODES:
                raise MideaError("Najpierw wybierz grzanie, chłodzenie, nawiew albo tryb automatyczny.")
            if isinstance(self.fan_speed, str):
                if self.fan_speed not in current.fan_speeds:
                    raise MideaError("Ten klimatyzator nie obsługuje wybranej prędkości wentylatora.")
            elif not current.fan_custom:
                raise MideaError("Ten klimatyzator nie obsługuje procentowej prędkości wentylatora.")

    def confirmed(self, reading: Reading) -> bool:
        if self.mode == "ON":
            return reading.mode != "OFF"
        if ((self.mode is not None and self.mode != reading.mode)
                or (self.target is not None and self.target != reading.target)):
            return False
        if self.fan_speed is None:
            return True
        if reading.mode not in FAN_MODES or (type(self.fan_speed) is int and not reading.fan_custom):
            return False
        if self.fan_speed == reading.fan_speed:
            return True
        if not reading.fan_custom:
            return False
        requested = _AC_PERCENTAGES.get(self.fan_speed) if isinstance(self.fan_speed, str) else self.fan_speed
        reported = _AC_PERCENTAGES.get(reading.fan_speed) if isinstance(reading.fan_speed, str) else reading.fan_speed
        return requested is not None and requested == reported


class _ConfirmedState:
    # online w msmart oznacza dowolną odpowiedź, np. na zapytanie o wilgotność.
    # Nie wolno potwierdzić polecenia wartością wpisaną lokalnie przed apply().
    fresh = False
    reported_fan_speed: int | None = None
    fan_capabilities_known = False

    def _update_state(self, response: Any) -> None:
        super()._update_state(response)
        if isinstance(response, (StateResponse, QueryResponse)):
            # SDK zamienia nieznaną wartość na domyślne AUTO. Potwierdzamy to, co zwróciło urządzenie.
            self.reported_fan_speed = response.fan_speed
            self.fresh = True

    def _update_capabilities(self, response: Any) -> None:
        super()._update_capabilities(response)
        self.fan_capabilities_known = True


class _AC(_ConfirmedState, AirConditioner):
    pass


class _CC(_ConfirmedState, CommercialAirConditioner):
    def _update_capabilities(self, response: QueryResponse) -> None:
        # CC bez dogrzewania nie zwraca trybów tej funkcji. SDK wymaga listy.
        if response.supported_aux_modes is None:
            response.supported_aux_modes = [self.AuxHeatMode.OFF.value]
        super()._update_capabilities(response)


def _read_fan(ac: _AC | _CC) -> tuple[str | int | None, tuple[str, ...], bool]:
    supported = {speed.name for speed in ac.supported_fan_speeds} if ac.fan_capabilities_known else set()
    custom = isinstance(ac, _AC) and ac.fan_capabilities_known and ac.supports_custom_fan_speed
    raw = ac.reported_fan_speed
    name = next((speed.name for speed in ac.FanSpeed if speed.value == raw), None)
    selected = raw if custom and name not in supported and type(raw) is int and 1 <= raw <= 100 else name
    return selected, tuple(speed for speed in _FAN_SPEEDS if speed in supported), custom


def _mode_name(mode: Any) -> str:
    return {"FAN_ONLY": "FAN", "SMART_DRY": "DRY"}.get(mode.name, mode.name)


def _degrees(value: Any, minimum: float = -60, maximum: float = 80) -> float | None:
    return float(value) if type(value) in (float, int) and minimum <= value <= maximum else None


class _VerifiedLan(LAN):
    """Kontroluje połączenia i ponowienia w msmart-ng 2026.11.1."""

    def __init__(self, unit: Endpoint):
        super().__init__(unit.ip, PORT, unit.device_id)
        self.unit = unit
        self.single_attempt = False

    async def _connect(self) -> None:
        # SDK wywołuje _connect również wewnątrz send(), np. po zamknięciu TCP przez moduł.
        if self.unit not in await discover(self.unit.ip):
            raise MideaError("Moduł nie odpowiada pod zapisanym adresem. Wyszukaj go ponownie.")
        await super()._connect()

    async def send(self, data: bytes, retries: int = LAN.RETRIES) -> list[bytes]:
        try:
            return await super().send(data, retries=1 if self.single_attempt else retries)
        except TimeoutError:
            # SDK zamienia przerwanie podczas odczytu na TimeoutError.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError from None
            raise

    def close(self) -> None:
        self._disconnect()


class Connection:
    """Jedna sesja LAN na urządzenie. Wywołania szereguje usługa Midea."""

    def __init__(self, unit: Endpoint):
        cls = _AC if unit.kind == AC else _CC
        self.ac = cls(ip=unit.ip, port=PORT, device_id=unit.device_id, version=unit.version)
        self._lan = _VerifiedLan(unit)
        self.ac._lan = self._lan

    async def open(self, keys: Keys | None) -> Reading:
        if self.ac.version == 3:
            if keys is None:
                raise MideaError("Moduł V3 wymaga tokenu i klucza.")
            await self.ac.authenticate(keys.token, keys.key)
        await self.ac.get_capabilities()
        return await self.read()

    def close(self) -> None:
        self._lan.close()

    async def read(self) -> Reading:
        ac = self.ac
        ac.fresh = False
        await ac.refresh()
        if not ac.fresh or not ac.online or not ac.supported:
            raise MideaError("Brak bieżącego odczytu z klimatyzatora.")
        # Pilot może wybrać szerszy zakres niż wspólny dla komend z panelu i SUPLA.
        target = _degrees(ac.target_temperature, 8, 35)
        mode = _mode_name(ac.operational_mode) if ac.power_state else "OFF"
        if target is None or mode not in ("OFF", *MODES):
            raise MideaError("Klimatyzator zwrócił nieznany tryb lub temperaturę.")
        supported = {_mode_name(m) for m in ac.supported_operation_modes}
        minimum = max(16, math.ceil(ac.min_target_temperature * 2) / 2)
        maximum = min(30, math.floor(ac.max_target_temperature * 2) / 2)
        if minimum > maximum:
            raise MideaError("Klimatyzator zgłosił nieobsługiwany zakres nastaw.")
        return Reading(mode, target, _degrees(ac.indoor_temperature, -50), _degrees(ac.outdoor_temperature),
                       tuple(m for m in MODES if m in supported), minimum, maximum, *_read_fan(ac))

    async def send(self, command: Command) -> Reading:
        ac = self.ac
        # AC wysyła pełny stan. Zmiany z pilota pobieramy przed zapisem.
        current = await self.read()
        try:
            command.check(current)
        except MideaError as err:
            raise CommandRejected(str(err), current) from None
        if command.confirmed(current):
            return current
        if command.mode in MODES:
            ac.operational_mode = next(m for m in ac.supported_operation_modes if _mode_name(m) == command.mode)
        if command.mode is not None:
            ac.power_state = command.mode != "OFF"
        if command.target is not None:
            ac.target_temperature = command.target
        if command.fan_speed is not None:
            ac.fan_speed = ac.FanSpeed[command.fan_speed] if isinstance(command.fan_speed, str) else command.fan_speed
        self._lan.single_attempt = True
        try:
            await ac.apply()
        finally:
            self._lan.single_attempt = False
        return await self.read()

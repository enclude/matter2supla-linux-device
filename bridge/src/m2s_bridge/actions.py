# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Akcje lokalne na kanałach bramki: wspólne dla pilotów (remotes.py) i reguł (rules.py).

Akcja zmienia stan kanału bezpośrednio komendą do urządzenia (Matter, Zigbee) albo stanem kanału
wirtualnego - bez SUPLA Cloud, więc działa także bez Internetu. Cel akcji to numer kanału SUPLA
(numery są trwałe, patrz manager.py); grupa świateł i kanał wirtualny też mają numer kanału.

Zachowanie jak w bramce ESP (m2s_supla.cpp, `channel_run_action`):
- „jaśniej” włącza zgaszone światło, „ciemniej” nie gasi (najmniej 1%) i nie zapala zgaszonego,
- kolejne kroki (przytrzymanie, obrót pokrętła) liczone są od ostatnio wybranej wartości (3 s),
  bo raport z urządzenia mógł jeszcze nie dotrzeć,
- na skraju zakresu nie idzie żadna komenda.
Polecenia do jednego kanału nie piętrzą się: gdy poprzednie jeszcze trwa, czeka tylko najnowsze
(seria zdarzeń pilota daje jedną komendę z wartością końcową, jak scalanie w ESP).
"""

from __future__ import annotations

import asyncio
import collections
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from . import cover, relay_cover, virtual
from .config import Device

log = logging.getLogger(__name__)

# Nazwy akcji są zapisywane w plikach konfiguracji - nie zmieniać.
ON, OFF, TOGGLE = "on", "off", "toggle"
BRIGHTER, DIMMER, FULL = "brighter", "dimmer", "full"
WARMER, COLDER, WHITE_NEXT = "warmer", "colder", "white_next"
IDENTIFY = "identify"
LEVEL, WHITE = "level", "white"                       # tylko Linux: jasność / biel ustawiona wprost
OPEN, CLOSE, STOP, POSITION = "open", "close", "stop", "position"  # tylko Linux: rolety

# Kody akcji z bramki ESP (enum zapisany w NVS, m2s_remote.h) - do importu kopii `.m2s`.
ESP_ACTIONS = {1: ON, 2: OFF, 3: TOGGLE, 4: BRIGHTER, 5: DIMMER, 6: FULL, 7: WARMER, 8: COLDER, 9: WHITE_NEXT, 10: IDENTIFY}

ACTION_LABELS = {
    ON: "włącz",
    OFF: "wyłącz",
    TOGGLE: "przełącz",
    BRIGHTER: "jaśniej",
    DIMMER: "ciemniej",
    FULL: "jasność 100%",
    WARMER: "biel cieplej",
    COLDER: "biel zimniej",
    WHITE_NEXT: "biel: następna",
    IDENTIFY: "lokalizuj",
    LEVEL: "jasność",
    WHITE: "biel",
    OPEN: "otwórz",
    CLOSE: "zamknij",
    STOP: "zatrzymaj",
    POSITION: "pozycja",
}
ACTIONS = tuple(ACTION_LABELS)
STEP_ACTIONS = frozenset({BRIGHTER, DIMMER, WARMER, COLDER})  # powtarzane przy przytrzymaniu
VALUE_RANGES = {LEVEL: (1, 100), WHITE: (0, 100), POSITION: (0, 100)}  # akcje z wartością

BUTTON_STEP = 10  # krok przycisku i reguły w procentach (ESP: kButtonStep, kStep)
WHEEL_STEP = 4    # krok jednego ząbka pokrętła (ESP: kWheelStep)
MEMORY_SEC = 3.0  # tyle pamiętamy ostatnio wybraną jasność / biel / stan (ESP: 3000 ms)

LIGHT_ALL = (ON, OFF, TOGGLE, BRIGHTER, DIMMER, FULL, WARMER, COLDER, WHITE_NEXT, IDENTIFY, LEVEL, WHITE)
DIMMER_ACTIONS = (ON, OFF, TOGGLE, BRIGHTER, DIMMER, FULL, IDENTIFY, LEVEL)
_ALLOWED: dict[str, tuple[str, ...]] = {
    "light_cct": LIGHT_ALL,
    "light_rgb": LIGHT_ALL,
    "light_group": LIGHT_ALL,
    "light_rgb_group": LIGHT_ALL,
    "light_dimmer": DIMMER_ACTIONS,
    "light_dimmer_group": DIMMER_ACTIONS,
    virtual.VIRTUAL_SWITCH: (ON, OFF, TOGGLE),
    virtual.VIRTUAL_DIMMER: (ON, OFF, TOGGLE, BRIGHTER, DIMMER, FULL, LEVEL),
    virtual.VIRTUAL_CCT: (ON, OFF, TOGGLE, BRIGHTER, DIMMER, FULL, WARMER, COLDER, WHITE_NEXT, LEVEL, WHITE),
    virtual.VIRTUAL_RGB: (ON, OFF, TOGGLE, BRIGHTER, DIMMER, FULL, WARMER, COLDER, WHITE_NEXT, LEVEL, WHITE),
    "onoff": (ON, OFF, TOGGLE, IDENTIFY),
    cover.COVER_TYPE: (OPEN, CLOSE, STOP, POSITION, IDENTIFY),
    relay_cover.RELAY_COVER_TYPE: (OPEN, CLOSE, STOP, POSITION),
}

# Kanały, których stan dwustanowy może wyzwalać regułę albo być jej warunkiem.
BINARY_SENSORS = ("leak", "motion", "contact")
# Pomiary dla reguł progowych: nazwa -> (opis, jednostka, rodzaje kanałów, klucz w stanie kanału).
MEASURES: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "temperature": ("temperatura", "°C", ("climate", "thermo"), "temperature"),
    "humidity": ("wilgotność", "%", ("climate",), "humidity"),
    "co2": ("CO2", "ppm", ("co2",), "value"),
    "pm25": ("pył PM2.5", "µg/m³", ("pm25",), "value"),
    "power": ("moc czynna", "W", ("meter",), "power"),
    "voltage": ("napięcie", "V", ("meter",), "voltage"),
    "current": ("natężenie", "A", ("meter",), "current"),
}


def allowed_actions(dev: Device | None) -> tuple[str, ...]:
    """Akcje, które kanał przyjmuje (pusta krotka: kanał nie przyjmuje akcji, np. czujnik albo odłączony)."""
    if dev is None or dev.detached or dev.supla_channel < 0:
        return ()
    return _ALLOWED.get(dev.type, ())


def is_binary_source(dev: Device | None) -> bool:
    """Czy kanał ma stan dwustanowy dla reguł: czujnik zalania / ruchu / otwarcia, kanał wirtualny, przekaźnik, światło."""
    if dev is None or dev.detached or dev.supla_channel < 0:
        return False
    if dev.type in BINARY_SENSORS or dev.type in virtual.VIRTUAL_TYPES:
        return True
    return dev.type in _ALLOWED and dev.type not in (cover.COVER_TYPE, relay_cover.RELAY_COVER_TYPE)


def measures_of(dev: Device | None) -> list[str]:
    """Pomiary kanału dostępne dla reguł progowych."""
    if dev is None or dev.detached or dev.supla_channel < 0:
        return []
    return [name for name, (_, _, kinds, _) in MEASURES.items() if dev.type in kinds]


def binary_value(core: Any, dev: Device) -> int:
    """1 / 0 albo -1, gdy brak danych (urządzenie niedostępne, brak pierwszego raportu)."""
    if dev.type in BINARY_SENSORS:
        values = core.sensor_state(dev)
        state = values.get("state") if values else None
        return -1 if state is None else (1 if state else 0)
    if not is_binary_source(dev):
        return -1
    value = core.state_of(dev)
    return value if value in (0, 1) else -1


def measure_value(core: Any, dev: Device, measure: str) -> float | None:
    """Bieżąca wartość pomiaru w jednostkach SUPLA albo None, gdy brak danych."""
    spec = MEASURES.get(measure)
    if spec is None or dev.type not in spec[2]:
        return None
    values = core.meter_state(dev) if dev.type == "meter" else core.sensor_state(dev)
    value = values.get(spec[3]) if values else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def action_text(action: str, value: int | None = None) -> str:
    label = ACTION_LABELS.get(action, action)
    if action in VALUE_RANGES and value is not None:
        return f"{label} {value}%"
    return label


def check_action(dev: Device | None, action: str, value: Any = None) -> int | None:
    """Sprawdza akcję dla kanału; zwraca wartość (dla akcji z wartością) albo zgłasza ValueError z opisem dla panelu."""
    if dev is None:
        raise ValueError("nie ma takiego kanału")
    if action not in ACTIONS:
        raise ValueError(f"nieznana akcja: {action}")
    if action not in allowed_actions(dev):
        raise ValueError(f"kanał {dev.supla_channel} nie obsługuje akcji „{ACTION_LABELS[action]}”")
    if action not in VALUE_RANGES:
        return None
    low, high = VALUE_RANGES[action]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"akcja „{ACTION_LABELS[action]}” wymaga wartości {low}-{high}")
    return value


@dataclass
class LogEntry:
    time: float
    kind: str  # "pilot", "reguła", "powiadomienie"
    text: str
    ok: bool = True


class ActionLog:
    """Ostatnie zdarzenia dla panelu (tylko w pamięci)."""

    def __init__(self, size: int = 100, wall: Callable[[], float] = time.time) -> None:
        self._entries: collections.deque[LogEntry] = collections.deque(maxlen=size)
        self._wall = wall

    def add(self, kind: str, text: str, ok: bool = True) -> None:
        self._entries.append(LogEntry(self._wall(), kind, text, ok))
        (log.info if ok else log.warning)("%s: %s", kind, text)

    def view(self, limit: int = 50) -> list[dict[str, Any]]:
        return [vars(e).copy() for e in reversed(list(self._entries)[-limit:])]


@dataclass
class _Slot:
    pending: Callable[[], Awaitable[bool]] | None = None
    waiters: list[asyncio.Future[bool]] = field(default_factory=list)


class ActionRunner:
    """Wykonuje akcje na kanałach: wylicza wartość docelową i wysyła komendę (bez piętrzenia)."""

    def __init__(self, core: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self.core = core
        self._clock = clock
        self._slots: dict[tuple[str, str], _Slot] = {}
        # Ostatnio wybrane wartości (nazwa urządzenia -> (wartość, czas)) - kroki liczone od nich.
        self._on: dict[str, tuple[bool, float]] = {}
        self._level: dict[str, tuple[int, float]] = {}
        self._white: dict[str, tuple[int, float]] = {}

    def target(self, channel: int) -> Device | None:
        """Urządzenie za kanałem SUPLA (także grupa i kanał wirtualny); None dla nieznanego numeru."""
        if channel < 0:
            return None
        for dev in self.core.devices:
            if dev.supla_channel == channel:
                return dev
        return None

    def forget(self) -> None:
        self._on.clear()
        self._level.clear()
        self._white.clear()

    def _recent(self, memory: dict[str, tuple[Any, float]], name: str) -> Any:
        item = memory.get(name)
        if item is None or self._clock() - item[1] >= MEMORY_SEC:
            return None
        return item[0]

    def _is_on(self, dev: Device) -> bool:
        remembered = self._recent(self._on, dev.name)
        return bool(remembered) if remembered is not None else self.core.state_of(dev) == 1

    async def run(self, channel: int, action: str, amount: int = BUTTON_STEP, value: int | None = None) -> bool:
        """Wykonuje akcję na kanale; False, gdy kanał jej nie obsługuje albo komenda się nie udała.

        True także wtedy, gdy nic nie trzeba wysyłać (np. „jaśniej” przy 100%)."""
        dev = self.target(channel)
        if action not in allowed_actions(dev):
            return False
        assert dev is not None
        if action in VALUE_RANGES:
            try:
                value = check_action(dev, action, value)
            except ValueError:
                return False
        core = self.core
        now = self._clock()
        if action == IDENTIFY:
            return await self._submit(dev, "identify", lambda: core.identify(dev))
        if action in (OPEN, CLOSE, STOP, POSITION):
            command: str | int = value if action == POSITION else action  # type: ignore[assignment]
            if dev.type == relay_cover.RELAY_COVER_TYPE:
                return await self._submit(dev, "cover", lambda: core.set_relay_cover(dev, command))
            return await self._submit(dev, "cover", lambda: core.set_cover(dev, command))
        if action in (ON, OFF, TOGGLE):
            on = action == ON if action != TOGGLE else not self._is_on(dev)
            self._on[dev.name] = (on, now)
            if not on:
                self._level.pop(dev.name, None)
            return await self._submit(dev, "onoff", lambda: core.send_command(dev, "On" if on else "Off"))
        if action in (BRIGHTER, DIMMER, FULL, LEVEL):
            return await self._brightness(dev, action, amount, value, now)
        return await self._white_action(dev, action, amount, value, now)

    async def _brightness(self, dev: Device, action: str, amount: int, value: int | None, now: float) -> bool:
        state = self.core.light_state(dev)
        remembered = self._recent(self._level, dev.name)
        lit = self._is_on(dev)
        base = remembered if remembered is not None else (state["brightness"] if state and lit else 0)
        if action == FULL:
            target = 100
        elif action == LEVEL:
            target = int(value or 0)
        else:
            delta = amount if action == BRIGHTER else -amount
            if delta < 0 and base <= 0:
                return True  # „ciemniej” nie zapala zgaszonego światła
            target = base + delta
        target = max(1, min(100, target))
        self._level[dev.name] = (target, now)
        if target == base and lit:
            return True  # skraj zakresu: bez komendy
        self._on[dev.name] = (True, now)
        return await self._submit(dev, "level", lambda: self.core.set_light(dev, target, None))

    async def _white_action(self, dev: Device, action: str, amount: int, value: int | None, now: float) -> bool:
        state = self.core.light_state(dev)
        remembered = self._recent(self._white, dev.name)
        current = state.get("temperature") if state else None
        base = remembered if remembered is not None else (current if isinstance(current, int) else 50)
        if action == WHITE:
            target = int(value if value is not None else base)
        elif action == WHITE_NEXT:
            target = 50 if base < 25 else (100 if base < 75 else 0)
        else:
            target = base + (-amount if action == WARMER else amount)  # 0 = ciepła, 100 = zimna (skala SUPLA)
        target = max(0, min(100, target))
        self._white[dev.name] = (target, now)
        if target == base:
            return True  # skraj zakresu bieli: bez komendy
        return await self._submit(dev, "white", lambda: self.core.set_light(dev, None, target))

    async def _submit(self, dev: Device, family: str, send: Callable[[], Awaitable[bool]]) -> bool:
        """Wysyła komendę; gdy poprzednia do tego kanału (tej samej rodziny) jeszcze trwa - czeka tylko najnowsza."""
        key = (dev.name, family)
        slot = self._slots.get(key)
        if slot is not None:
            # Poprzednia czekająca komenda jest już nieaktualna: dostaje wynik tej, która ją zastąpiła.
            slot.pending = send
            waiter: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            slot.waiters.append(waiter)
            return await waiter
        slot = self._slots[key] = _Slot()
        try:
            ok = await self._call(send)
            while slot.pending is not None:
                send, slot.pending = slot.pending, None
                waiters, slot.waiters = slot.waiters, []
                result = await self._call(send)
                for waiter in waiters:
                    if not waiter.done():
                        waiter.set_result(result)
            return ok
        finally:
            for waiter in slot.waiters:
                if not waiter.done():
                    waiter.set_result(False)
            del self._slots[key]

    @staticmethod
    async def _call(send: Callable[[], Awaitable[bool]]) -> bool:
        try:
            return bool(await send())
        except asyncio.CancelledError:
            raise
        except Exception as err:  # brak brokera, rozłączony kontroler - akcja niewykonana, łącznik działa dalej
            log.warning("akcja lokalna: %s", err)
            return False


def channel_catalog(devices: tuple[Device, ...] | list[Device], core: Any) -> list[dict[str, Any]]:
    """Kanały dla panelu (wybór celu, źródła i warunku): numer, nazwa, rodzaj i możliwości."""
    result = []
    for dev in sorted(devices, key=lambda d: d.supla_channel):
        if dev.supla_channel < 0 or dev.detached:
            continue
        item: dict[str, Any] = {
            "channel": dev.supla_channel,
            "name": dev.name,
            "caption": dev.caption or dev.name,
            "type": dev.type,
            "actions": list(allowed_actions(dev)),
            "binary": is_binary_source(dev),
            "measures": measures_of(dev),
        }
        if item["binary"]:
            item["value"] = binary_value(core, dev)
            item["events"] = list(event_names(dev.type))
        result.append(item)
    return result


def event_names(dev_type: str) -> tuple[str, str]:
    """Opisy zdarzeń dwustanowych (wartość 1, wartość 0) dla rodzaju kanału, jak w ESP."""
    return {
        "leak": ("wykryto wodę", "woda ustąpiła"),
        "motion": ("wykryto ruch", "ruch ustał"),
        "contact": ("zamknięto", "otwarto"),
    }.get(dev_type, ("włączono", "wyłączono"))


__all__ = [
    "ACTIONS",
    "ACTION_LABELS",
    "ActionLog",
    "ActionRunner",
    "BUTTON_STEP",
    "ESP_ACTIONS",
    "MEASURES",
    "STEP_ACTIONS",
    "WHEEL_STEP",
    "allowed_actions",
    "binary_value",
    "channel_catalog",
    "check_action",
    "event_names",
    "is_binary_source",
    "measure_value",
    "measures_of",
]

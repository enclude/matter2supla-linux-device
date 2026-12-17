# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Reguły lokalne: zdarzenie czujnika albo przekroczenie progu pomiaru -> akcja na kanale (actions.py).

Przeniesione z bramki ESP (m2s_rules.cpp, m2s_level.cpp):
- reguła czujnika: zmiana stanu kanału dwustanowego (zalanie, ruch, otwarcie, kanał wirtualny; w Linuksie
  także przekaźnik i światło) na 1 („on”) albo 0 („off”) -> akcja,
- reguła progowa: pomiar (temperatura, wilgotność, CO2, PM2.5, moc, napięcie, prąd) powyżej / poniżej
  progu, opcjonalnie przez N minut (0-240), z histerezą powrotu jak w ESP,
- warunek „tylko gdy” (inny kanał dwustanowy w stanie 1 albo 0) i okno godzinowe (window.py), oba
  sprawdzane w chwili zdarzenia: poza nimi akcja przepada, nie jest odkładana,
- pierwsza wartość po starcie (i po włączeniu reguły) jest tylko punktem odniesienia - bez burzy akcji
  po restarcie łącznika; kanał bez danych (niedostępny) nie zmienia punktu odniesienia,
- nieudana akcja jest ponawiana co 5 s przez 2 min; zmiana stanu źródła (albo powrót pomiaru za
  histerezę) anuluje czekające ponowienia,
- próba z panelu wykonuje akcję z pominięciem warunku i okna.
Dodane w Linuksie: automatyczne wyłączenie po N s (ponawiane, dopóki źródło trwa w stanie wyzwalającym,
np. ruch nadal wykryty), ochrona przed pętlami (reguły nie mogą tworzyć cyklu: kanał A -> B -> A) i limit
uruchomień reguły (zawieszenie na 10 min po 20 uruchomieniach w minutę).
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import actions, window
from .remotes import write_json

log = logging.getLogger(__name__)

FILE_NAME = "rules.json"
MAX_SENSOR_RULES = 64  # ESP: 32
MAX_LEVEL_RULES = 32   # ESP: 16
MAX_MINUTES = 240
MAX_AUTO_OFF_SEC = 24 * 3600
RETRY_EVERY_SEC = 5.0
RETRY_FOR_SEC = 120.0
LEVEL_POLL_SEC = 1.0
FLOOD_WINDOW_SEC = 60.0
FLOOD_LIMIT = 20
FLOOD_PAUSE_SEC = 600.0

ON, OFF = "on", "off"
ABOVE, BELOW = "above", "below"
# Zakresy progów i histereza (w jednostkach pomiaru) - jak level_valid / level_hysteresis w ESP.
LEVEL_RANGES = {
    "temperature": (-100.0, 1000.0),
    "humidity": (0.0, 100.0),
    "co2": (0.0, 100000.0),
    "pm25": (0.0, 10000.0),
    "power": (-100000.0, 100000.0),
    "voltage": (0.0, 1000.0),
    "current": (0.0, 1000.0),
}
# Kody pomiarów w bramce ESP (m2s_level.h) - do importu kopii `.m2s`.
ESP_MEASURES = {1: "temperature", 2: "humidity", 3: "co2", 4: "pm25", 0x11: "power", 0x12: "voltage", 0x13: "current"}


# Opis stanu kanału w warunku „tylko gdy”: (wartość 1, wartość 0).
STATE_NAMES = {"leak": ("woda", "sucho"), "motion": ("ruch", "brak ruchu"), "contact": ("zamknięte", "otwarte")}


def hysteresis(measure: str, level: float) -> float:
    magnitude = abs(level)
    if measure == "temperature":
        return 0.5
    if measure == "humidity":
        return 2.0
    if measure == "co2":
        return 50.0
    # Licznik: „poniżej 5 W” (koniec prania) i „powyżej 2000 W” (przeciążenie) - histereza rośnie z progiem.
    if measure == "power":
        return max(magnitude / 20, 1.0)
    if measure == "voltage":
        return max(magnitude / 100, 1.0)
    if measure == "current":
        return max(magnitude / 20, 0.05)
    return 2.0


def format_measure(value: float, measure: str) -> str:
    unit = actions.MEASURES[measure][1]
    digits = 0 if measure in ("co2", "humidity") else (2 if measure == "current" else 1)
    return f"{value:.{digits}f}".replace(".", ",") + f" {unit}"


# --- stan reguły progowej (port level_step z ESP) ---------------------------------------------------

UNKNOWN, NORMAL, TIMING, FIRED = -1, 0, 1, 2


@dataclass
class LevelState:
    state: int = UNKNOWN
    since: float = 0.0


def level_step(st: LevelState, value: float | None, measure: str, direction: str, level: float, minutes: int, now: float) -> bool:
    """Krok automatu progu; True = właśnie zadziałał (raz na przekroczenie, ponownie po powrocie za histerezę)."""
    if value is None:
        if st.state == TIMING:
            st.state = NORMAL
        return False
    above = direction == ABOVE
    beyond = value > level if above else value < level
    if st.state == NORMAL:
        if not beyond:
            return False
        if minutes == 0:
            st.state = FIRED
            return True
        st.state, st.since = TIMING, now
        return False
    if st.state == TIMING:
        if not beyond:
            st.state = NORMAL
            return False
        if now - st.since < minutes * 60:
            return False
        st.state = FIRED
        return True
    if st.state == FIRED:
        h = hysteresis(measure, level)
        if (value < level - h) if above else (value > level + h):
            st.state = NORMAL
        return False
    # pierwsza wartość: punkt odniesienia (przekroczony już przy starcie = bez akcji)
    st.state = FIRED if beyond else NORMAL
    return False


def describe_level(measure: str, direction: str, level: float, minutes: int) -> str:
    text = f"{actions.MEASURES[measure][0]} {'powyżej' if direction == ABOVE else 'poniżej'} {format_measure(level, measure)}"
    return text + (f" przez {minutes} min" if minutes else "")


# --- reguły ----------------------------------------------------------------------------------


@dataclass
class Condition:
    channel: int
    state: int  # 1 albo 0

    def as_dict(self) -> dict[str, int]:
        return {"channel": self.channel, "state": self.state}


@dataclass
class SensorRule:
    id: str
    source: int
    event: str  # "on" (wartość 1) / "off" (wartość 0)
    target: int
    action: str
    value: int | None = None
    enabled: bool = True
    condition: Condition | None = None
    window: window.TimeWindow | None = None
    auto_off: int = 0  # tylko Linux: wyłączenie celu po tylu sekundach

    def key(self) -> tuple[Any, ...]:
        return (self.source, self.event, self.target, self.action, self.value, self.condition, self.window, self.auto_off)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "enabled": self.enabled, "source": self.source, "event": self.event,
                                "target": self.target, "action": self.action}
        if self.value is not None:
            data["value"] = self.value
        if self.condition is not None:
            data["condition"] = self.condition.as_dict()
        if self.window is not None:
            data["window"] = self.window.as_dict()
        if self.auto_off:
            data["auto_off"] = self.auto_off
        return data


@dataclass
class LevelRule:
    id: str
    source: int
    measure: str
    direction: str  # "above" / "below"
    level: float
    target: int
    action: str
    minutes: int = 0
    value: int | None = None
    enabled: bool = True
    condition: Condition | None = None
    window: window.TimeWindow | None = None

    def key(self) -> tuple[Any, ...]:
        return (self.source, self.measure, self.direction, self.level, self.minutes, self.target, self.action, self.value,
                self.condition, self.window)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "enabled": self.enabled, "source": self.source, "measure": self.measure,
                                "direction": self.direction, "level": self.level, "minutes": self.minutes,
                                "target": self.target, "action": self.action}
        if self.value is not None:
            data["value"] = self.value
        if self.condition is not None:
            data["condition"] = self.condition.as_dict()
        if self.window is not None:
            data["window"] = self.window.as_dict()
        return data


def _int(data: dict[str, Any], key: str, low: int, high: int, default: int | None = None, label: str = "") -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{label or key}: liczba {low}-{high}")
    return value


def _condition(data: Any) -> Condition | None:
    if not data:
        return None
    if not isinstance(data, dict):
        raise ValueError("błędny warunek")
    return Condition(_int(data, "channel", 0, 10_000, label="kanał warunku"), _int(data, "state", 0, 1, label="stan warunku"))


def parse_sensor_rule(data: dict[str, Any]) -> SensorRule:
    event = data.get("event")
    if event not in (ON, OFF):
        raise ValueError("zdarzenie: „on” albo „off”")
    value = data.get("value")
    return SensorRule(
        id=str(data.get("id") or new_id()),
        source=_int(data, "source", 0, 10_000, label="kanał źródła"),
        event=event,
        target=_int(data, "target", 0, 10_000, label="kanał celu"),
        action=str(data.get("action") or ""),
        value=None if value is None else int(value),
        enabled=bool(data.get("enabled", True)),
        condition=_condition(data.get("condition")),
        window=window.parse_window(data.get("window")),
        auto_off=_int(data, "auto_off", 0, MAX_AUTO_OFF_SEC, default=0, label="wyłączenie po (s)"),
    )


def parse_level_rule(data: dict[str, Any]) -> LevelRule:
    measure = data.get("measure")
    if measure not in LEVEL_RANGES:
        raise ValueError("nieznany pomiar")
    direction = data.get("direction")
    if direction not in (ABOVE, BELOW):
        raise ValueError("kierunek: „above” albo „below”")
    raw = data.get("level")
    if isinstance(raw, str):
        raw = raw.replace(",", ".").strip()
    try:
        level = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ValueError("próg musi być liczbą") from None
    low, high = LEVEL_RANGES[measure]
    if not low <= level <= high:
        raise ValueError(f"próg poza zakresem {low:g}-{high:g}")
    value = data.get("value")
    return LevelRule(
        id=str(data.get("id") or new_id()),
        source=_int(data, "source", 0, 10_000, label="kanał pomiaru"),
        measure=measure,
        direction=direction,
        level=round(level, 2),
        minutes=_int(data, "minutes", 0, MAX_MINUTES, default=0, label="czas trwania (min)"),
        target=_int(data, "target", 0, 10_000, label="kanał celu"),
        action=str(data.get("action") or ""),
        value=None if value is None else int(value),
        enabled=bool(data.get("enabled", True)),
        condition=_condition(data.get("condition")),
        window=window.parse_window(data.get("window")),
    )


LOOP_TEXT = "reguły tworzyłyby pętlę (kanał steruje sam sobą przez inne reguły)"
LOOP_DISABLED = "wyłączona: tworzyła pętlę z innymi regułami (kanał sterowałby sam sobą)"


def _reaches(edges: dict[int, set[int]], start: int, goal: int) -> bool:
    seen, todo = set(), [start]
    while todo:
        channel = todo.pop()
        if channel == goal:
            return True
        if channel not in seen:
            seen.add(channel)
            todo.extend(edges.get(channel, ()))
    return False


def closes_loop(rule: SensorRule, others: list[SensorRule]) -> bool:
    """Czy reguła (źródło -> cel) zamyka cykl z regułami `others`."""
    edges: dict[int, set[int]] = {}
    for other in others:
        edges.setdefault(other.source, set()).add(other.target)
    return rule.source == rule.target or _reaches(edges, rule.target, rule.source)


def loop_rules(sensor_rules: list[SensorRule]) -> list[str]:
    """Identyfikatory włączonych reguł czujników, które zamykają cykl z wcześniejszymi włączonymi (w kolejności
    z pliku). Dla reguł spoza panelu: plik zmieniony ręcznie, import kopii ESP, odtworzenie kopii."""
    accepted: list[SensorRule] = []
    looping: list[str] = []
    for rule in sensor_rules:
        if not rule.enabled:
            continue
        if closes_loop(rule, accepted):
            looping.append(rule.id)
        else:
            accepted.append(rule)
    return looping


def new_id() -> str:
    return "r" + secrets.token_hex(4)


class RuleStore:
    """Plik `config/rules.json`: reguły czujników i reguły progowe."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.error: str | None = None

    def load(self) -> tuple[list[SensorRule], list[LevelRule]]:
        if self.path is None or not self.path.exists():
            return [], []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rules = [parse_sensor_rule(r) for r in raw.get("rules", [])][:MAX_SENSOR_RULES]
            level_rules = [parse_level_rule(r) for r in raw.get("level_rules", [])][:MAX_LEVEL_RULES]
            # Powtórzony identyfikator (plik zmieniany ręcznie, import): nowy, żeby blokada pętli, włączanie
            # i usuwanie trafiały w tę regułę, o którą chodzi.
            seen: set[str] = set()
            for rule in [*rules, *level_rules]:
                if rule.id in seen:
                    old, rule.id = rule.id, new_id()
                    log.warning("reguły: powtórzony identyfikator %s - reguła dostaje %s", old, rule.id)
                seen.add(rule.id)
            return rules, level_rules
        except (OSError, ValueError, TypeError, AttributeError) as err:
            self.error = f"nie można odczytać {self.path.name}: {err}"
            log.error("reguły: %s", self.error)
            return [], []

    def save(self, rules: list[SensorRule], level_rules: list[LevelRule]) -> None:
        if self.path is None:
            return
        write_json(self.path, {"version": 1, "rules": [r.as_dict() for r in rules],
                               "level_rules": [r.as_dict() for r in level_rules]})
        self.error = None


@dataclass
class _Pending:
    target: int
    action: str
    value: int | None
    start: float
    next: float
    source: int


@dataclass
class _Runtime:
    pending: _Pending | None = None
    fired: collections.deque[float] = field(default_factory=lambda: collections.deque(maxlen=FLOOD_LIMIT))
    paused_until: float = 0.0
    last_fired: float | None = None  # czas ścienny ostatniego wykonania (panel)
    auto_off_at: float | None = None
    level: LevelState = field(default_factory=LevelState)


class RuleEngine:
    """Wykonuje reguły: zmiany stanów (wołane po każdej zmianie i co 0,1 s) oraz progi (co 1 s)."""

    def __init__(
        self,
        runner: actions.ActionRunner,
        store: RuleStore,
        action_log: actions.ActionLog | None = None,
        clock: Callable[[], float] = time.monotonic,
        local_time: Callable[[], datetime] = window.local_now,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.runner = runner
        self.store = store
        self.log = action_log or actions.ActionLog()
        self._clock = clock
        self._local_time = local_time
        self._wall = wall
        self.rules, self.level_rules = store.load()
        # Reguły wyłączone przy wczytaniu, bo tworzyły pętlę: id -> powód (panel). Bez zapisu pliku przy starcie.
        self.blocked: dict[str, str] = {}
        for rule_id in loop_rules(self.rules):
            rule = self._find(rule_id)
            rule.enabled = False
            self.blocked[rule_id] = LOOP_DISABLED
            log.warning("reguła %s (kanał %d -> %d) %s", rule_id, rule.source, rule.target, LOOP_DISABLED)
        self._prev: dict[int, int] = {}  # kanał -> ostatnia znana wartość dwustanowa (punkt odniesienia)
        self._rt: dict[str, _Runtime] = {}
        self._last_level_poll = -1e9
        self._tasks: set[asyncio.Task[Any]] = set()
        # Odbiorcy zmian stanów kanałów dwustanowych (notify.py): (kanał, rodzaj kanału, nowa wartość).
        self.change_listeners: list[Callable[[int, str, int], None]] = []

    # --- edycja ------------------------------------------------------------

    def _devices(self) -> dict[int, Any]:
        return {d.supla_channel: d for d in self.runner.core.devices if d.supla_channel >= 0}

    def _check_common(self, rule: SensorRule | LevelRule, source_ok: bool, source_text: str) -> None:
        devices = self._devices()
        if not source_ok:
            raise ValueError(source_text)
        actions.check_action(devices.get(rule.target), rule.action, rule.value)
        if rule.condition is not None:
            if not actions.is_binary_source(devices.get(rule.condition.channel)):
                raise ValueError(f"kanał {rule.condition.channel} nie ma stanu włączony / wyłączony - nie może być warunkiem")
            if rule.condition.channel in (rule.source, rule.target):
                raise ValueError("kanał warunku musi być inny niż źródło i cel reguły")

    def _check_sensor(self, rule: SensorRule, others: list[SensorRule]) -> SensorRule:
        devices = self._devices()
        rule.value = actions.check_action(devices.get(rule.target), rule.action, rule.value) if rule.action else rule.value
        self._check_common(rule, actions.is_binary_source(devices.get(rule.source)),
                           f"kanał {rule.source} nie ma stanu dwustanowego - nie może wyzwalać reguły")
        if rule.source == rule.target:
            raise ValueError("reguła nie może sterować własnym źródłem")
        if rule.auto_off and actions.OFF not in actions.allowed_actions(devices.get(rule.target)):
            raise ValueError("cel nie ma akcji „wyłącz” - automatyczne wyłączenie niemożliwe")
        if rule.auto_off and rule.action == actions.OFF:
            raise ValueError("automatyczne wyłączenie po akcji „wyłącz” nie ma sensu")
        if any(o.key() == rule.key() for o in others):
            raise ValueError("taka reguła już jest")
        # Ochrona przed pętlą: akcja reguły zmienia cel, a cel bywa źródłem innej reguły - bez cyklu A -> B -> A.
        if closes_loop(rule, others):
            raise ValueError(LOOP_TEXT)
        return rule

    def _check_level(self, rule: LevelRule, others: list[LevelRule]) -> LevelRule:
        devices = self._devices()
        rule.value = actions.check_action(devices.get(rule.target), rule.action, rule.value) if rule.action else rule.value
        self._check_common(rule, rule.measure in actions.measures_of(devices.get(rule.source)),
                           f"kanał {rule.source} nie mierzy: {actions.MEASURES[rule.measure][0]}")
        if any(o.key() == rule.key() for o in others):
            raise ValueError("taka reguła już jest")
        return rule

    def save_rule(self, data: dict[str, Any]) -> SensorRule:
        """Nowa albo zmieniona reguła czujnika (po `id`); ValueError z opisem dla panelu."""
        rule = parse_sensor_rule(data)
        others = [r for r in self.rules if r.id != rule.id]
        if len(others) >= MAX_SENSOR_RULES:
            raise ValueError(f"najwyżej {MAX_SENSOR_RULES} reguł czujników")
        self._check_sensor(rule, others)
        self.rules = self._replace(self.rules, rule)
        self._rt.pop(rule.id, None)
        self.blocked.pop(rule.id, None)
        self._save()
        return rule

    def save_level_rule(self, data: dict[str, Any]) -> LevelRule:
        rule = parse_level_rule(data)
        others = [r for r in self.level_rules if r.id != rule.id]
        if len(others) >= MAX_LEVEL_RULES:
            raise ValueError(f"najwyżej {MAX_LEVEL_RULES} reguł progowych")
        self._check_level(rule, others)
        self.level_rules = self._replace(self.level_rules, rule)
        self._rt.pop(rule.id, None)  # zmieniony próg: od nowa od punktu odniesienia
        self._save()
        return rule

    @staticmethod
    def _replace(items: list[Any], rule: Any) -> list[Any]:
        if any(r.id == rule.id for r in items):
            return [rule if r.id == rule.id else r for r in items]
        return [*items, rule]

    def remove(self, rule_id: str) -> None:
        before = len(self.rules) + len(self.level_rules)
        self.rules = [r for r in self.rules if r.id != rule_id]
        self.level_rules = [r for r in self.level_rules if r.id != rule_id]
        if len(self.rules) + len(self.level_rules) == before:
            raise ValueError("nie ma takiej reguły")
        self._rt.pop(rule_id, None)
        self.blocked.pop(rule_id, None)
        self._save()

    def set_enabled(self, rule_id: str, enabled: bool) -> None:
        rule = self._find(rule_id)
        if enabled and isinstance(rule, SensorRule) and closes_loop(
                rule, [r for r in self.rules if r.enabled and r.id != rule_id]):
            raise ValueError(LOOP_TEXT)
        rule.enabled = bool(enabled)
        if enabled:
            self.blocked.pop(rule_id, None)
        self._rt.pop(rule_id, None)  # włączona ponownie: zaczyna od punktu odniesienia
        self._save()

    def forget_channel(self, channel: int) -> int:
        """Kanał usunięty (wirtualny) albo odłączony: reguły z nim (źródło, cel, warunek) znikają, jak w ESP."""
        def uses(r: SensorRule | LevelRule) -> bool:
            return channel in (r.source, r.target) or (r.condition is not None and r.condition.channel == channel)

        removed = [r.id for r in [*self.rules, *self.level_rules] if uses(r)]
        if removed:
            self.rules = [r for r in self.rules if not uses(r)]
            self.level_rules = [r for r in self.level_rules if not uses(r)]
            for rule_id in removed:
                self._rt.pop(rule_id, None)
            self._save()
            self.log.add("reguła", f"usunięto reguły z kanałem {channel}: {len(removed)}")
        self._prev.pop(channel, None)
        return len(removed)

    def _find(self, rule_id: str) -> SensorRule | LevelRule:
        for rule in [*self.rules, *self.level_rules]:
            if rule.id == rule_id:
                return rule
        raise ValueError("nie ma takiej reguły")

    def _save(self) -> None:
        self.store.save(self.rules, self.level_rules)

    def _runtime(self, rule_id: str) -> _Runtime:
        return self._rt.setdefault(rule_id, _Runtime())

    # --- wykonanie ---------------------------------------------------------

    def _binary(self, channel: int) -> int:
        dev = self.runner.target(channel)
        return actions.binary_value(self.runner.core, dev) if dev is not None else -1

    def _allowed_now(self, rule: SensorRule | LevelRule, what: str) -> bool:
        """Warunek i okno godzinowe w chwili zdarzenia; niespełnione = akcja przepada (wpis w dzienniku)."""
        if rule.condition is not None and self._binary(rule.condition.channel) != rule.condition.state:
            log.info("%s %s: warunek niespełniony (kanał %d)", what, rule.id, rule.condition.channel)
            return False
        if rule.window is not None:
            allowed = rule.window.allows(self._local_time())
            if not allowed:
                log.info("%s %s: %s", what, rule.id, "poza oknem godzinowym" if allowed is False else "zegar hosta nieustawiony")
                return False
        return True

    def _flooding(self, rule: SensorRule | LevelRule, rt: _Runtime, now: float) -> bool:
        if now < rt.paused_until:
            return True
        rt.fired.append(now)
        if len(rt.fired) == FLOOD_LIMIT and now - rt.fired[0] < FLOOD_WINDOW_SEC:
            rt.paused_until = now + FLOOD_PAUSE_SEC
            rt.fired.clear()
            self.log.add("reguła", f"{self.describe(rule)}: {FLOOD_LIMIT} uruchomień w minutę - reguła wstrzymana na 10 min", False)
            return True
        return False

    def evaluate(self) -> None:
        """Zmiany stanów kanałów dwustanowych -> reguły czujników (wołane po każdej zmianie stanu w łączniku)."""
        now = self._clock()
        sources = {r.source for r in self.rules}
        devices = self._devices()
        for channel, dev in devices.items():
            if not actions.is_binary_source(dev):
                self._prev.pop(channel, None)
                continue
            value = actions.binary_value(self.runner.core, dev)
            previous = self._prev.get(channel)
            if value < 0 or value == previous:
                continue  # brak danych nie zmienia punktu odniesienia
            self._prev[channel] = value
            if previous is None:
                continue  # pierwsza wartość po starcie: punkt odniesienia
            for listener in list(self.change_listeners):
                try:
                    listener(channel, dev.type, value)
                except Exception:
                    log.exception("reguły: błąd odbiorcy zmiany stanu")
            if channel not in sources:
                continue
            event = ON if value else OFF
            for rule in self.rules:
                if rule.source != channel:
                    continue
                rt = self._runtime(rule.id)
                rt.pending = None  # stan źródła się zmienił: czekające ponowienia są nieaktualne
                if not rule.enabled or rule.event != event:
                    continue
                if not self._allowed_now(rule, "reguła") or self._flooding(rule, rt, now):
                    continue
                self._start(rule, rule.target, rule.action, rule.value, now, rt)
                if rule.auto_off:
                    rt.auto_off_at = now + rule.auto_off  # ponowne wyzwolenie przedłuża czas

    def _start(self, rule: SensorRule | LevelRule, target: int, action: str, value: int | None, now: float,
               rt: _Runtime, retry: bool = False, test: bool = False, note: str = "") -> None:
        self._spawn(self._run(rule, target, action, value, now, rt, retry, test, note))

    async def _run(self, rule: SensorRule | LevelRule, target: int, action: str, value: int | None, started: float,
                   rt: _Runtime, retry: bool, test: bool, note: str) -> None:
        ok = await self.runner.run(target, action, actions.BUTTON_STEP, value)
        text = f"{self.describe(rule)}{note}" + (" (ponowienie)" if retry else "") + (" (próba)" if test else "")
        if ok:
            rt.last_fired = self._wall()
            if not test and rt.pending is not None and rt.pending.target == target and rt.pending.action == action:
                rt.pending = None
            self.log.add("reguła", text)
            return
        if test:
            self.log.add("reguła", text + " - niewykonane", False)
            return
        now = self._clock()
        if not retry:
            rt.pending = _Pending(target, action, value, started, now + RETRY_EVERY_SEC, rule.source)
            self.log.add("reguła", text + " - niewykonane, ponawiam do 2 min", False)
        elif rt.pending is not None:
            rt.pending.next = now + RETRY_EVERY_SEC

    def tick(self) -> None:
        """Co ok. 0,1 s: zmiany stanów, ponowienia, automatyczne wyłączenie; progi co 1 s."""
        self.evaluate()
        now = self._clock()
        for rule in [*self.rules, *self.level_rules]:
            rt = self._rt.get(rule.id)
            if rt is None:
                continue
            pending = rt.pending
            if pending is not None and now >= pending.next:
                if now - pending.start > RETRY_FOR_SEC:
                    rt.pending = None
                    self.log.add("reguła", f"{self.describe(rule)}: porzucone (urządzenie niedostępne przez 2 min)", False)
                else:
                    pending.next = now + RETRY_EVERY_SEC
                    self._start(rule, pending.target, pending.action, pending.value, pending.start, rt, retry=True)
            if isinstance(rule, SensorRule) and rt.auto_off_at is not None and now >= rt.auto_off_at:
                if self._binary(rule.source) == (1 if rule.event == ON else 0):
                    rt.auto_off_at = now + rule.auto_off  # źródło nadal w stanie wyzwalającym (np. ruch): czekamy dalej
                else:
                    rt.auto_off_at = None
                    if rule.enabled:
                        self._start(rule, rule.target, actions.OFF, None, now, rt, note=f" - wyłączenie po {rule.auto_off} s")
        if now - self._last_level_poll >= LEVEL_POLL_SEC:
            self._last_level_poll = now
            self._levels(now)

    def _levels(self, now: float) -> None:
        for rule in self.level_rules:
            rt = self._runtime(rule.id)
            dev = self.runner.target(rule.source)
            if not rule.enabled or dev is None or rule.measure not in actions.measures_of(dev):
                rt.level = LevelState()  # po powrocie zaczyna od punktu odniesienia
                rt.pending = None
                continue
            value = actions.measure_value(self.runner.core, dev, rule.measure)
            before = rt.level.state
            fire = level_step(rt.level, value, rule.measure, rule.direction, rule.level, rule.minutes, now)
            if before == FIRED and rt.level.state != FIRED:
                rt.pending = None  # wartość wróciła za histerezę: czekająca akcja jest nieaktualna
            if not fire:
                continue
            rt.pending = None
            if not self._allowed_now(rule, "reguła progowa") or self._flooding(rule, rt, now):
                continue
            assert value is not None
            self._start(rule, rule.target, rule.action, rule.value, now, rt, note=f" (teraz {format_measure(value, rule.measure)})")

    def test(self, rule_id: str) -> None:
        """Próba z panelu: akcja reguły bez sprawdzania warunku i okna."""
        rule = self._find(rule_id)
        self._start(rule, rule.target, rule.action, rule.value, self._clock(), self._runtime(rule.id), test=True)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # --- opis i panel ------------------------------------------------------

    def _label(self, channel: int) -> str:
        dev = self.runner.target(channel)
        return f"kanał {channel}" + (f" ({dev.caption or dev.name})" if dev is not None else " (niedostępny)")

    def describe(self, rule: SensorRule | LevelRule) -> str:
        if isinstance(rule, SensorRule):
            dev = self.runner.target(rule.source)
            names = actions.event_names(dev.type if dev is not None else "")
            cause = f"{self._label(rule.source)}: {names[0] if rule.event == ON else names[1]}"
        else:
            cause = f"{self._label(rule.source)}: {describe_level(rule.measure, rule.direction, rule.level, rule.minutes)}"
        effect = f"{self._label(rule.target)}: {actions.action_text(rule.action, rule.value)}"
        return f"{cause} -> {effect}"

    def _extra(self, rule: SensorRule | LevelRule) -> list[str]:
        parts = []
        if isinstance(rule, SensorRule) and rule.auto_off:
            parts.append(f"wyłączenie po {rule.auto_off} s")
        if rule.condition is not None:
            dev = self.runner.target(rule.condition.channel)
            state = STATE_NAMES.get(dev.type if dev is not None else "", ("włączony", "wyłączony"))
            parts.append(f"tylko gdy {self._label(rule.condition.channel)}: {state[0] if rule.condition.state else state[1]}")
        if rule.window is not None:
            parts.append(rule.window.text())
        return parts

    def view(self) -> dict[str, Any]:
        def item(rule: SensorRule | LevelRule) -> dict[str, Any]:
            rt = self._rt.get(rule.id)
            usable = self.runner.target(rule.source) is not None and self.runner.target(rule.target) is not None
            return {
                **rule.as_dict(),
                "text": self.describe(rule),
                "extra": self._extra(rule),
                "usable": usable,
                "last_fired": rt.last_fired if rt else None,
                "paused": bool(rt and rt.paused_until > self._clock()),
                "waiting": bool(rt and isinstance(rule, LevelRule) and rt.level.state == TIMING),
                "blocked": self.blocked.get(rule.id),
            }

        return {
            "rules": [item(r) for r in self.rules],
            "level_rules": [item(r) for r in self.level_rules],
            "limits": {"rules": MAX_SENSOR_RULES, "level_rules": MAX_LEVEL_RULES},
            "measures": {k: {"label": v[0], "unit": v[1], "range": list(LEVEL_RANGES[k])} for k, v in actions.MEASURES.items()},
            "error": self.store.error,
        }

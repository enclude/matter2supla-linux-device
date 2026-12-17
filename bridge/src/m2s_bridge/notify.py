# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Powiadomienia Pushover: zdarzenia bramki i reguły powiadomień.

Przeniesione z bramki ESP (m2s_notify.cpp):
- konto: klucz aplikacji (token) i klucz użytkownika (po 30 znaków A-Z, a-z, 0-9), opcjonalnie nazwa
  urządzenia; klucze w osobnym pliku `config/pushover.json` (prawa 0600), nigdy w odpowiedziach panelu
  ani w dziennikach (panel widzi 4 ostatnie znaki); wysyłane tylko do api.pushover.net,
- zdarzenia: urządzenie niedostępne dłużej niż N min (zbiorczo, bez zgłoszeń przez 5 min po starcie)
  i jego powrót, słaba bateria (ponownie dopiero po wzroście o 10 punktów ponad próg), nowa wersja
  (raz na wersję, tylko 9:00-21:00),
- reguły powiadomień: zdarzenie czujnika, gest pilota, próg pomiaru (automat progu z rules.py),
  z priorytetem -1..2 i własnym tekstem; odstęp między powiadomieniami jednej reguły 60 s,
- limit 240 wiadomości na godzinę (potem jedna wiadomość z liczbą pominiętych), kolejka 8 wiadomości,
  3 próby wysłania (po 5 s i 30 s); odpowiedź 4xx blokuje wysyłkę do zmiany kluczy albo udanej próby.
Dodane w Linuksie: uruchomienie łącznika, zalanie wykryte przez dowolny czujnik zalania, pudełko radiowe
zniknęło / wróciło / odrzuca token, błąd konfiguracji SUPLA trwający 2 min, godziny ciszy (okno z window.py:
w tych godzinach wiadomości o zwykłym priorytecie idą jako ciche, priorytet -1).
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp

from . import actions, logs, remotes, rules, window
from .config import node_text
from .remotes import write_json

log = logging.getLogger(__name__)

API_URL = "https://api.pushover.net/1/messages.json"
TITLE = "Matter2Supla"
SECRET_FILE = "pushover.json"
SETTINGS_FILE = "notify.json"
KEY_RE = re.compile(r"[A-Za-z0-9]{30}")
DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{1,25}")
MAX_RULES = 48            # ESP: 24
MAX_TEXT = 160            # ESP: 68 bajtów
QUEUE_LEN = 8
RULE_GAP_SEC = 60.0
HOUR_LIMIT = 240
TICK_SEC = 5.0
QUIET_AFTER_START_SEC = 300.0
BATTERY_REARM = 10
UPDATE_HOURS = (9, 21)
SUPLA_ERROR_SEC = 120.0
RETRY_DELAYS = (5.0, 30.0)
HTTP_TIMEOUT_SEC = 10.0
EVENTS = {
    "offline": "urządzenie niedostępne i jego powrót",
    "battery": "słaba bateria",
    "update": "nowa wersja bramki",
    "start": "uruchomienie łącznika",
    "leak": "zalanie (każdy czujnik zalania)",
    "radio": "pudełko radiowe zniknęło, wróciło albo odrzuca token",
    "supla": "błąd konfiguracji SUPLA",
    "device_update": "aktualizacje urządzeń: nowa wersja firmware i wynik aktualizacji",
}
DEFAULT_EVENTS = {"offline": True, "battery": True, "update": True, "start": False, "leak": True, "radio": True, "supla": True,
                  "device_update": True}
PRIORITIES = {-1: "cichy", 0: "zwykły", 1: "wysoki", 2: "alarmowy (powtarzany do potwierdzenia)"}


class NotifyError(ValueError):
    pass


def hint(key: str) -> str | None:
    return f"…{key[-4:]}" if key else None


# --- konto (plik z sekretami) --------------------------------------------------------------------


@dataclass
class Account:
    token: str = field(default="", repr=False)
    user: str = field(default="", repr=False)
    device: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.token and self.user)


def load_account(path: Path | None) -> Account:
    if path is None or not path.exists():
        return Account()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        account = Account(str(raw.get("token") or ""), str(raw.get("user") or ""), str(raw.get("device") or ""))
    except (OSError, ValueError, AttributeError) as err:
        # Bez treści pliku w komunikacie - są w nim klucze.
        log.error("powiadomienia: nie można odczytać %s (%s)", path.name, type(err).__name__)
        return Account()
    for key in (account.token, account.user):
        logs.add_secret(key)
    return account


def save_account(path: Path, account: Account) -> None:
    write_json(path, {"token": account.token, "user": account.user, "device": account.device}, mode=0o600)


# --- reguły powiadomień ----------------------------------------------------------------------------


@dataclass
class NotifyRule:
    id: str
    type: str  # "sensor" / "remote" / "level"
    priority: int = 0
    text: str = ""
    enabled: bool = True
    source: int = -1          # sensor, level: kanał
    event: str = ""           # sensor: "on" / "off"
    node_id: int = 0          # remote: węzeł pilota
    gesture: str = ""         # remote: klucz gestu
    measure: str = ""         # level
    direction: str = ""       # level: "above" / "below"
    level: float = 0.0
    minutes: int = 0

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "type": self.type, "enabled": self.enabled, "priority": self.priority}
        if self.text:
            data["text"] = self.text
        if self.type == "sensor":
            data.update(source=self.source, event=self.event)
        elif self.type == "remote":
            data.update(node_id=self.node_id, gesture=self.gesture)
        else:
            data.update(source=self.source, measure=self.measure, direction=self.direction, level=self.level, minutes=self.minutes)
        return data


def parse_rule(data: dict[str, Any]) -> NotifyRule:
    kind = data.get("type")
    priority = data.get("priority", 0)
    if isinstance(priority, bool) or not isinstance(priority, int) or priority not in PRIORITIES:
        raise NotifyError("priorytet: -1, 0, 1 albo 2")
    text = " ".join(str(data.get("text") or "").split())
    if len(text) > MAX_TEXT:
        raise NotifyError(f"tekst najwyżej {MAX_TEXT} znaków")
    rule = NotifyRule(id=str(data.get("id") or "n" + secrets.token_hex(4)), type=str(kind), priority=priority, text=text,
                      enabled=bool(data.get("enabled", True)))
    if kind == "sensor":
        if data.get("event") not in ("on", "off"):
            raise NotifyError("zdarzenie: „on” albo „off”")
        rule.source, rule.event = int(data["source"]), str(data["event"])
    elif kind == "remote":
        rule.node_id, rule.gesture = int(data["node_id"]), str(data.get("gesture") or "")
        if not rule.gesture:
            raise NotifyError("wybierz gest pilota")
    elif kind == "level":
        level = rules.parse_level_rule({**data, "target": 0, "action": "on"})  # te same zakresy co reguła progowa
        rule.source, rule.measure, rule.direction = level.source, level.measure, level.direction
        rule.level, rule.minutes = level.level, level.minutes
    else:
        raise NotifyError("rodzaj reguły: sensor, remote albo level")
    return rule


@dataclass
class Settings:
    enabled: bool = True
    events: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_EVENTS))
    offline_min: int = 30
    battery_pct: int = 15
    quiet: window.TimeWindow | None = None
    rules: list[NotifyRule] = field(default_factory=list)
    update_reported: str = ""  # wersja już zgłoszona (pamiętana także przy wyłączonych powiadomieniach, jak w ESP)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "enabled": self.enabled,
            "events": dict(self.events),
            "offline_min": self.offline_min,
            "battery_pct": self.battery_pct,
            "quiet": self.quiet.as_dict() if self.quiet else None,
            "rules": [r.as_dict() for r in self.rules],
            "update_reported": self.update_reported,
        }


def parse_settings(raw: dict[str, Any]) -> Settings:
    settings = Settings()
    apply_settings(settings, raw)
    settings.rules = [parse_rule(r) for r in raw.get("rules", [])][:MAX_RULES]
    settings.update_reported = str(raw.get("update_reported") or "")
    return settings


def apply_settings(settings: Settings, raw: dict[str, Any]) -> None:
    if "enabled" in raw:
        settings.enabled = bool(raw["enabled"])
    if "events" in raw:
        if not isinstance(raw["events"], dict):
            raise NotifyError("błędna lista zdarzeń")
        settings.events = {k: bool(raw["events"].get(k, settings.events.get(k, DEFAULT_EVENTS[k]))) for k in EVENTS}
    for key, low, high, label in (("offline_min", 1, 240, "niedostępne dłużej niż (min)"), ("battery_pct", 1, 90, "próg baterii (%)")):
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise NotifyError(f"{label}: liczba {low}-{high}")
            setattr(settings, key, value)
    if "quiet" in raw:
        settings.quiet = window.parse_window(raw["quiet"])


# --- usługa ------------------------------------------------------------------------------------------


@dataclass
class _Message:
    text: str
    priority: int
    test: bool = False


@dataclass
class _NodeState:
    online: bool
    since: float
    offline_reported: bool = False
    battery_reported: bool = False


class NotifyService:
    def __init__(
        self,
        config_dir: Path | None,
        core: Any = None,
        clock: Callable[[], float] = time.monotonic,
        local_time: Callable[[], datetime] = window.local_now,
        wall: Callable[[], float] = time.time,
        url: str = API_URL,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.core = core
        self._secret_path = config_dir / SECRET_FILE if config_dir else None
        self._settings_path = config_dir / SETTINGS_FILE if config_dir else None
        self._clock, self._local_time, self._wall = clock, local_time, wall
        self._url = url
        self._sleep = sleep
        self.account = load_account(self._secret_path)
        self.error: str | None = None
        self.settings = self._load_settings()
        self._queue: asyncio.Queue[_Message] = asyncio.Queue(maxsize=QUEUE_LEN)
        self._started = clock()
        self._last_tick = -1e9
        self._sent_times: collections.deque[float] = collections.deque(maxlen=HOUR_LIMIT)
        self._skipped = 0
        self._rule_last: dict[str, float] = {}
        self._levels: dict[str, rules.LevelState] = {}
        self._nodes: dict[int, _NodeState] = {}
        self._supla_since: tuple[str, float] | None = None
        self._supla_reported: str | None = None
        self.status: dict[str, Any] = {"sent": 0, "failed": 0, "dropped": 0, "last_http": None, "last_error": None,
                                       "last_time": None, "blocked": False, "sending": False}
        # Dostawcy danych z managera (ustawiane w manager.py): nazwy węzłów i kanałów, błąd SUPLA, wersje.
        self.node_label: Callable[[int], str] = node_text
        self.channel_label: Callable[[int], str] = lambda ch: f"Kanał {ch}"
        self.remote_label: Callable[[int, str], str] = lambda node, key: f"{node_text(node)}, {key}"
        self.nodes_in_use: Callable[[], set[int]] = lambda: set()
        self.supla_error: Callable[[], str | None] = lambda: None
        self.version_info: Callable[[], dict[str, Any]] = lambda: {}

    # --- pliki --------------------------------------------------------------

    def _load_settings(self) -> Settings:
        path = self._settings_path
        if path is None or not path.exists():
            return Settings()
        try:
            return parse_settings(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            self.error = f"nie można odczytać {path.name}: {err}"
            log.error("powiadomienia: %s", self.error)
            return Settings()

    def _save_settings(self) -> None:
        if self._settings_path is not None:
            write_json(self._settings_path, self.settings.as_dict())
        self.error = None

    # --- panel --------------------------------------------------------------

    def set_account(self, token: str, user: str, device: str | None) -> None:
        """Puste pole klucza = bez zmiany (panel nie zna zapisanych kluczy)."""
        token, user = token.strip(), user.strip()
        new = Account(token or self.account.token, user or self.account.user,
                      self.account.device if device is None else device.strip())
        for key, label in ((new.token, "klucz aplikacji"), (new.user, "klucz użytkownika")):
            if not KEY_RE.fullmatch(key):
                raise NotifyError(f"{label}: dokładnie 30 znaków A-Z, a-z, 0-9")
        if new.device and not DEVICE_RE.fullmatch(new.device):
            raise NotifyError("nazwa urządzenia: najwyżej 25 znaków A-Z, a-z, 0-9, _ i -")
        if self._secret_path is None:
            raise NotifyError("brak katalogu konfiguracji")
        save_account(self._secret_path, new)
        for key in (new.token, new.user):
            logs.add_secret(key)
        if (new.token, new.user) != (self.account.token, self.account.user):
            self.status["blocked"] = False  # nowe klucze: blokada po odpowiedzi 4xx zdjęta
        self.account = new

    def clear_account(self) -> None:
        if self._secret_path is not None:
            self._secret_path.unlink(missing_ok=True)
        self.account = Account()
        self.status["blocked"] = False

    def update_settings(self, raw: dict[str, Any]) -> None:
        apply_settings(self.settings, raw)
        self._save_settings()

    def save_rule(self, data: dict[str, Any], channels: dict[int, Any], remote_service: remotes.RemoteService) -> NotifyRule:
        rule = parse_rule(data)
        others = [r for r in self.settings.rules if r.id != rule.id]
        if len(others) >= MAX_RULES:
            raise NotifyError(f"najwyżej {MAX_RULES} reguł powiadomień")
        if rule.type == "sensor" and not actions.is_binary_source(channels.get(rule.source)):
            raise NotifyError(f"kanał {rule.source} nie ma stanu dwustanowego")
        if rule.type == "level" and rule.measure not in actions.measures_of(channels.get(rule.source)):
            raise NotifyError(f"kanał {rule.source} nie mierzy: {actions.MEASURES[rule.measure][0]}")
        if rule.type == "remote":
            remote = remote_service.find(rule.node_id)
            if remote is None:
                raise NotifyError("nie ma takiego pilota")
            if rule.gesture not in dict(remote.gestures()):
                raise NotifyError("pilot nie ma takiego gestu")
        if any(o.as_dict() | {"id": ""} == rule.as_dict() | {"id": ""} for o in others):
            raise NotifyError("taka reguła już jest")
        if any(r.id == rule.id for r in self.settings.rules):
            self.settings.rules = [rule if r.id == rule.id else r for r in self.settings.rules]
        else:
            self.settings.rules.append(rule)
        self._levels.pop(rule.id, None)
        self._save_settings()
        return rule

    def _find_rule(self, rule_id: str) -> NotifyRule:
        for rule in self.settings.rules:
            if rule.id == rule_id:
                return rule
        raise NotifyError("nie ma takiej reguły")

    def remove_rule(self, rule_id: str) -> None:
        self._find_rule(rule_id)
        self.settings.rules = [r for r in self.settings.rules if r.id != rule_id]
        self._levels.pop(rule_id, None)
        self._save_settings()

    def enable_rule(self, rule_id: str, enabled: bool) -> None:
        self._find_rule(rule_id).enabled = bool(enabled)
        self._levels.pop(rule_id, None)
        self._save_settings()

    def forget_channel(self, channel: int) -> None:
        kept = [r for r in self.settings.rules if r.type == "remote" or r.source != channel]
        if len(kept) != len(self.settings.rules):
            self.settings.rules = kept
            self._save_settings()

    def test(self, rule_id: str | None = None) -> None:
        """Wiadomość próbna (przechodzi także przy blokadzie po 4xx - udana zdejmuje blokadę)."""
        if not self.account.configured:
            raise NotifyError("najpierw wpisz klucze Pushover")
        if rule_id is None:
            message = _Message("Wiadomość próbna z bramki Matter2Supla.", 0, test=True)
        else:
            rule = self._find_rule(rule_id)
            message = _Message(f"{(rule.text or self.describe(rule))[:150]} (próba)", rule.priority, test=True)
        if not self._put(message):
            raise NotifyError("kolejka powiadomień jest pełna - spróbuj za chwilę")

    def describe(self, rule: NotifyRule) -> str:
        if rule.type == "sensor":
            dev = next((d for d in self.core.devices if d.supla_channel == rule.source), None)
            names = actions.event_names(dev.type if dev else "")
            return f"{self.channel_label(rule.source)}: {names[0] if rule.event == 'on' else names[1]}"
        if rule.type == "remote":
            return self.remote_label(rule.node_id, rule.gesture)
        return f"{self.channel_label(rule.source)}: {rules.describe_level(rule.measure, rule.direction, rule.level, rule.minutes)}"

    def view(self) -> dict[str, Any]:
        s = self.settings
        return {
            "configured": self.account.configured,
            "token_hint": hint(self.account.token),
            "user_hint": hint(self.account.user),
            "device": self.account.device,
            "enabled": s.enabled,
            "events": dict(s.events),
            "event_labels": EVENTS,
            "offline_min": s.offline_min,
            "battery_pct": s.battery_pct,
            "quiet": s.quiet.as_dict() if s.quiet else None,
            "quiet_text": s.quiet.text() if s.quiet else None,
            "priorities": {str(k): v for k, v in PRIORITIES.items()},
            "rules": [{**r.as_dict(), "description": self.describe(r)} for r in s.rules],
            "limit": MAX_RULES,
            "status": dict(self.status),
            "error": self.error,
        }

    # --- zdarzenia ----------------------------------------------------------

    def _active(self) -> bool:
        return self.settings.enabled and self.account.configured

    def _emit(self, text: str, priority: int) -> bool:
        """Wiadomość do wysłania: włącznik, konto, limit godzinowy (jak `emit` w ESP)."""
        if not self._active():
            return False
        now = self._clock()
        if len(self._sent_times) >= HOUR_LIMIT and now - self._sent_times[0] < 3600:
            self._skipped += 1
            self.status["dropped"] += 1
            if self._skipped == 1:
                log.warning("powiadomienia: limit %d na godzinę - kolejne są pomijane", HOUR_LIMIT)
            return False
        self._sent_times.append(now)
        if self._skipped:
            skipped, self._skipped = self._skipped, 0
            self._put(_Message(f"Pominięto powiadomień: {skipped} (limit {HOUR_LIMIT} na godzinę).", 0))
        return self._put(_Message(text, priority))

    def _put(self, message: _Message) -> bool:
        try:
            self._queue.put_nowait(message)
            log.info("powiadomienie do wysłania (priorytet %d%s): %s", message.priority, ", próba" if message.test else "", message.text)
            return True
        except asyncio.QueueFull:
            self.status["dropped"] += 1
            log.warning("kolejka powiadomień pełna: wiadomość pominięta")
            return False

    def _rule_gap_ok(self, rule_id: str) -> bool:
        now = self._clock()
        last = self._rule_last.get(rule_id)
        if last is not None and now - last < RULE_GAP_SEC:
            return False
        self._rule_last[rule_id] = now
        return True

    def on_sensor(self, channel: int, dev_type: str, value: int) -> None:
        """Zmiana stanu kanału dwustanowego (rules.py, `change_listeners`)."""
        if not self._active():
            return
        event = "on" if value else "off"
        if dev_type == "leak" and self.settings.events.get("leak"):
            self._emit(f"{self.channel_label(channel)}: {'wykryto wodę' if value else 'woda ustąpiła'}", 1 if value else -1)
        for rule in self.settings.rules:
            if rule.type == "sensor" and rule.enabled and rule.source == channel and rule.event == event and self._rule_gap_ok(rule.id):
                self._emit(rule.text or self.describe(rule), rule.priority)

    def on_gesture(self, node_id: int, gesture: str) -> None:
        """Gest pilota (remotes.py, `gesture_listeners`)."""
        if not self._active():
            return
        for rule in self.settings.rules:
            if rule.type == "remote" and rule.enabled and rule.node_id == node_id and rule.gesture == gesture and self._rule_gap_ok(rule.id):
                self._emit(rule.text or self.describe(rule), rule.priority)

    def on_radio(self, event: str, info: dict[str, Any]) -> None:
        """Zdarzenie pudełka radiowego (radios.py, `listeners`)."""
        if not self._active() or not self.settings.events.get("radio"):
            return
        name = info.get("name") or info.get("id")
        texts = {
            "missing": (f"Pudełko radiowe „{name}” zniknęło z sieci.", 0),
            "back": (f"Pudełko radiowe „{name}” znów odpowiada.", -1),
            "token_rejected": (f"Pudełko radiowe „{name}” odrzuca token bramki - zostało przejęte przez kogoś innego.", 1),
            "reset": (f"Pudełko radiowe „{name}” nie ma właściciela (zresetowane) - przejmij je ponownie w panelu.", 0),
            # inny certyfikat niż przy przejęciu: reset fabryczny albo podszywające się urządzenie
            "cert_changed": (f"Pudełko radiowe „{name}” przedstawia inny certyfikat niż przy przejęciu (reset albo inne "
                             "urządzenie pod tym adresem) - łącznik z nim nie rozmawia; sprawdź i przejmij ponownie.", 1),
            "legacy": (f"Pudełko radiowe „{name}” ma firmware bez HTTPS - zaktualizuj je i przejmij ponownie.", 0),
            "no_https": (f"Pudełko radiowe „{name}” jest w sieci, ale nie odpowiada przez HTTPS - sprawdź status w jego "
                         "konsoli szeregowej (np. błąd certyfikatu TLS).", 0),
        }
        if event in texts:
            self._emit(*texts[event])

    def on_device_update(self, event: str, data: Any) -> None:
        """Aktualizacje urządzeń (device_updates.py, `listeners`): nowe wersje z codziennego sprawdzenia i wynik."""
        if not self._active() or not self.settings.events.get("device_update"):
            return
        if event == "available" and data:
            items = ", ".join(f"{label} ({version})" for label, version in data)
            word = "Dostępna aktualizacja urządzenia" if len(data) == 1 else "Dostępne aktualizacje urządzeń"
            self._emit(f"{word}: {items}. Aktualizacja tylko z panelu, zakładka „Aktualizacje”.", -1)
        elif event == "result":
            self._emit(f"Aktualizacja urządzenia {data.label}: {data.message}.", -1 if data.ok else 0)

    def started(self, version: str) -> None:
        if self._active() and self.settings.events.get("start"):
            self._emit(f"Łącznik Matter2Supla uruchomiony (wersja {version}).", -1)

    def tick(self) -> None:
        """Co ok. 5 s: progi, dostępność i baterie urządzeń, nowa wersja, błąd SUPLA."""
        now = self._clock()
        if now - self._last_tick < TICK_SEC:
            return
        self._last_tick = now
        self._tick_levels(now)
        self._tick_nodes(now)
        self._tick_update()
        self._tick_supla(now)

    def _tick_levels(self, now: float) -> None:
        for rule in self.settings.rules:
            if rule.type != "level" or not rule.enabled:
                continue
            dev = next((d for d in self.core.devices if d.supla_channel == rule.source), None)
            st = self._levels.setdefault(rule.id, rules.LevelState())
            value = actions.measure_value(self.core, dev, rule.measure) if dev is not None else None
            if not rules.level_step(st, value, rule.measure, rule.direction, rule.level, rule.minutes, now):
                continue
            if not self._rule_gap_ok(rule.id) or value is None:
                continue
            measured = rules.format_measure(value, rule.measure)
            if rule.text:
                text = f"{rule.text} ({measured})"
            else:
                limit = rules.format_measure(rule.level, rule.measure)
                during = f" przez {rule.minutes} min" if rule.minutes else ""
                text = (f"{self.channel_label(rule.source)}: {actions.MEASURES[rule.measure][0]} {measured} "
                        f"({'powyżej' if rule.direction == 'above' else 'poniżej'} {limit}{during})")
            self._emit(text, rule.priority)

    def _tick_nodes(self, now: float) -> None:
        used = self.nodes_in_use()
        nodes = self.core.nodes
        gone, back, low = [], [], []
        for node_id in used:
            node = nodes.get(node_id)
            online = bool(node and node.get("available"))
            st = self._nodes.get(node_id)
            if st is None:
                st = self._nodes[node_id] = _NodeState(online, now)
            elif st.online != online:
                st.online, st.since = online, now
            if self.settings.events.get("offline"):
                if (not online and not st.offline_reported and now - self._started >= QUIET_AFTER_START_SEC
                        and now - st.since >= self.settings.offline_min * 60):
                    st.offline_reported = True
                    gone.append(self.node_label(node_id))
                elif online and st.offline_reported:
                    st.offline_reported = False
                    back.append(self.node_label(node_id))
            else:
                st.offline_reported = False
            battery = remotes.battery_of((node or {}).get("attributes") or {}) if node else None
            if self.settings.events.get("battery") and battery is not None:
                if not st.battery_reported and battery <= self.settings.battery_pct:
                    st.battery_reported = True
                    low.append(f"{self.node_label(node_id)} ({battery}%)")
                elif st.battery_reported and battery >= self.settings.battery_pct + BATTERY_REARM:
                    st.battery_reported = False
        for node_id in [n for n in self._nodes if n not in used]:
            del self._nodes[node_id]  # urządzenie odłączone albo usunięte: stan od nowa
        if gone:
            word = "Urządzenie niedostępne" if len(gone) == 1 else "Urządzenia niedostępne"
            self._emit(f"{word} od {self.settings.offline_min} min: {', '.join(sorted(gone))}", 0)
        if back:
            word = "Urządzenie znów dostępne" if len(back) == 1 else "Urządzenia znów dostępne"
            self._emit(f"{word}: {', '.join(sorted(back))}", -1)
        if low:
            self._emit(f"Słaba bateria: {', '.join(sorted(low))}", 0)

    def _tick_update(self) -> None:
        info = self.version_info()
        latest = info.get("latest")
        if not info.get("update_available") or not latest or latest == self.settings.update_reported:
            return
        moment = self._local_time()
        if moment.year < window.MIN_CLOCK_YEAR or not UPDATE_HOURS[0] <= moment.hour < UPDATE_HOURS[1]:
            return
        if self._active() and self.settings.events.get("update"):
            self._emit(f"Dostępna nowa wersja Matter2Supla: {latest}. Aktualizacja ręcznie na hoście: sudo ./host/update.sh", -1)
        self.settings.update_reported = str(latest)  # zapamiętane także przy wyłączonych powiadomieniach
        try:
            self._save_settings()
        except OSError as err:
            log.warning("powiadomienia: zapis %s nie powiódł się: %s", SETTINGS_FILE, err)

    def _tick_supla(self, now: float) -> None:
        error = self.supla_error()
        if not error:
            self._supla_since, self._supla_reported = None, None
            return
        if self._supla_since is None or self._supla_since[0] != error:
            self._supla_since = (error, now)
            return
        if error != self._supla_reported and now - self._supla_since[1] >= SUPLA_ERROR_SEC:
            self._supla_reported = error
            if self._active() and self.settings.events.get("supla"):
                self._emit(f"SUPLA: {error}", 0)

    # --- wysyłka ------------------------------------------------------------

    def _priority_now(self, message: _Message) -> int:
        quiet = self.settings.quiet
        if quiet is not None and message.priority == 0 and not message.test and quiet.allows(self._local_time()):
            return -1  # godziny ciszy: wiadomość bez dźwięku
        return message.priority

    async def run(self) -> None:
        """Zadanie wysyłki: kolejne wiadomości z kolejki, z ponowieniami."""
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SEC)) as session:
            while True:
                message = await self._queue.get()
                try:
                    await self._deliver(session, message)
                except asyncio.CancelledError:
                    raise
                except Exception:  # wysyłka nie może zatrzymać łącznika
                    log.exception("powiadomienia: błąd wysyłki")

    async def _deliver(self, session: aiohttp.ClientSession, message: _Message) -> None:
        account = self.account
        if not account.configured or (self.status["blocked"] and not message.test):
            self.status["dropped"] += 1
            return
        self.status["sending"] = True
        try:
            for attempt in range(3):
                status, error = await self._post(session, account, message)
                self.status.update(last_http=status or None, last_error=error, last_time=self._wall())
                if status == 200:
                    self.status["sent"] += 1
                    self.status["blocked"] = False
                    return
                if 400 <= status < 500:
                    # Złe klucze albo limit konta: ponawianie nic nie da; wysyłka czeka na nowe klucze albo udaną próbę.
                    self.status["failed"] += 1
                    self.status["blocked"] = True
                    log.warning("powiadomienia: %s - wysyłka wstrzymana do zmiany kluczy albo udanej próby", error)
                    return
                log.warning("powiadomienia: wysyłka nieudana (%s)%s", error, ", ponawiam" if attempt < 2 else ", wiadomość porzucona")
                if attempt < 2:
                    await self._sleep(RETRY_DELAYS[attempt])
            self.status["failed"] += 1
        finally:
            self.status["sending"] = False

    async def _post(self, session: aiohttp.ClientSession, account: Account, message: _Message) -> tuple[int, str | None]:
        priority = self._priority_now(message)
        form = {"token": account.token, "user": account.user, "title": TITLE, "priority": str(priority), "message": message.text}
        if account.device:
            form["device"] = account.device
        if priority == 2:  # alarmowy: Pushover powtarza co minutę przez pół godziny albo do potwierdzenia
            form.update(retry="60", expire="1800")
        try:
            async with session.post(self._url, data=form) as response:
                if response.status == 200:
                    return 200, None
                why = ""
                try:
                    reply = await response.json(content_type=None)
                    errors = reply.get("errors") if isinstance(reply, dict) else None
                    why = str(errors[0]) if isinstance(errors, list) and errors else ""
                except (ValueError, aiohttp.ContentTypeError):
                    pass
                return response.status, f"Pushover: HTTP {response.status}" + (f", {logs.clean(why)[:80]}" if why else "")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            return 0, f"błąd połączenia: {type(err).__name__}"

    async def drain(self) -> None:
        """Testy: wysyła wszystko z kolejki bez zadania w tle."""
        async with aiohttp.ClientSession() as session:
            while not self._queue.empty():
                await self._deliver(session, self._queue.get_nowait())

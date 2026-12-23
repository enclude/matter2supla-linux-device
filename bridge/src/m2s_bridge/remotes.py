# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Piloty: gesty przycisków (Matter: klaster Switch, Zigbee: komendy klastrów klienckich) -> akcje lokalne.

Pilot nie jest kanałem SUPLA (tak samo w bramce ESP): przypisania gestów do akcji trzyma bramka
(`config/remotes.json`), a akcje wykonuje sama, bez SUPLA Cloud (actions.py).

Matter (Generic Switch, np. IKEA BILRESA): kontroler przysyła zdarzenia `node_event` klastra Switch
(0x003B): InitialPress=1, LongPress=2, ShortRelease=3, LongRelease=4, MultiPressOngoing=5,
MultiPressComplete=6. Rozpoznanie gestów przeniesione z bramki ESP (m2s_remote.cpp):
- przycisk podwójny (2 endpointy Switch: I, O) i pokrętło (9 endpointów: 3 części x obrót w prawo,
  obrót w lewo, wciśnięcie); inne układy (tylko Linux) jako zwykłe przyciski 1..N,
- „krótko” od razu przy naciśnięciu, gdy przycisk nie ma przypisanego „podwójnie” ani „przytrzymania”;
  bez „podwójnie” - przy puszczeniu; inaczej po zakończeniu serii (MultiPressComplete z licznikiem 1),
- przytrzymanie z akcją krokową (jaśniej, ciemniej, biel) powtarza ją co 0,4 s, najwyżej 10 s,
- ząbki pokrętła: pierwszy od razu, kolejne z różnicy licznika serii (4% na ząbek).
Zdarzenia starsze niż bieżące połączenie z urządzeniem (bufor urządzenia wysłany po ponownej subskrypcji)
nie wyzwalają akcji: łącznik pomija numery zdarzeń, które już widział, i zdarzenia, których znacznik
czasu urządzenia wskazuje na chwilę sprzed ponad STALE_SEC (porównanie z poprzednim zdarzeniem węzła).

Zigbee: biblioteka zha zgłasza komendy wysłane przez pilota jako `zha_event` urządzenia (zigbee.py);
każda rozpoznana komenda to gest (np. „1:on”, „1:up_hold”, „1:stop”). Urządzenie, które wysyła OnOff, a samo
go nie ma (ClientList deskryptora z zigbee_model), staje się pilotem od razu po sparowaniu; gesty znanych
modeli (ZIGBEE_PRESETS) są widoczne od razu, pozostałe panel poznaje po pierwszym naciśnięciu (lista `seen`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import actions
from .config import is_zigbee

log = logging.getLogger(__name__)

FILE_NAME = "remotes.json"
SWITCH_CLUSTER = 0x003B
DESCRIPTOR_CLUSTER = 0x001D
POWER_SOURCE_BATTERY = "47/12"  # PowerSource.BatPercentRemaining: 0-200 (0,5%)

EV_INITIAL_PRESS, EV_LONG_PRESS, EV_SHORT_RELEASE, EV_LONG_RELEASE, EV_MULTI_ONGOING, EV_MULTI_COMPLETE = 1, 2, 3, 4, 5, 6

DUAL, WHEEL, BUTTONS, ZIGBEE = "dual", "wheel", "buttons", "zigbee"
LAYOUT_LABELS = {
    DUAL: "przycisk podwójny (I / O)",
    WHEEL: "pokrętło (3 kanały)",
    BUTTONS: "przyciski",
    ZIGBEE: "pilot Zigbee",
}
MAX_REMOTES = 32           # ESP: 8
MAX_SEEN = 40              # gesty pilota Zigbee zapamiętane do wyboru w panelu
MAX_NAME = 66              # jak w ESP
HOLD_REPEAT_SEC = 0.4      # ESP: kHoldRepeatMs
HOLD_LIMIT_SEC = 10.0      # ESP: kHoldLimitMs
PRESS_PENDING_SEC = 1.5    # ESP: kPressPendingMs
ROTATION_IDLE_SEC = 3.0    # ESP: kRotationIdleMs
STALE_SEC = 10.0           # zdarzenie starsze o tyle od oczekiwanego czasu odbioru = zaległe, bez akcji

BUTTON_KINDS = ("short", "double", "hold", "release")
KIND_LABELS = {"short": "krótko", "double": "podwójnie", "hold": "przytrzymanie", "release": "puszczenie po przytrzymaniu"}
WHEEL_KINDS = ("right", "left", "press", "double", "hold", "release")
WHEEL_LABELS = {
    "right": "obrót w prawo",
    "left": "obrót w lewo",
    "press": "wciśnięcie",
    "double": "wciśnięcie podwójnie",
    "hold": "przytrzymanie",
    "release": "puszczenie po przytrzymaniu",
}
# Kolejność gestów w bramce ESP (numer gestu w rekordzie pilota) - do importu kopii `.m2s`.
ESP_DUAL = ("I:short", "I:double", "I:hold", "O:short", "O:double", "O:hold")
ESP_WHEEL_KINDS = ("right", "left", "press", "double", "hold")

ZIGBEE_LABELS = {
    "on": "włącz (I)",
    "off": "wyłącz (O)",
    "toggle": "przełącz",
    "up": "jaśniej, krótko",
    "down": "ciemniej, krótko",
    "up_hold": "jaśniej, przytrzymanie",
    "down_hold": "ciemniej, przytrzymanie",
    "stop": "puszczenie",
    "left": "strzałka w lewo",
    "right": "strzałka w prawo",
    "left_hold": "strzałka w lewo, przytrzymanie",
    "right_hold": "strzałka w prawo, przytrzymanie",
    "release": "puszczenie strzałki",
    "level": "ustaw jasność",
}
# Gesty znanych pilotów Zigbee, widoczne w panelu od razu po sparowaniu (inne - po pierwszym naciśnięciu).
# IKEA E1743 (TRADFRI on/off switch): I/O krótko = on/off, przytrzymanie I = move_with_on_off w górę,
# przytrzymanie O = move w dół, puszczenie = stop_with_on_off.
E1743_GESTURES = ("1:on", "1:off", "1:up_hold", "1:down_hold", "1:stop")
ZIGBEE_PRESETS = {"TRADFRI on/off switch": E1743_GESTURES, "E1743": E1743_GESTURES}
ONOFF_CLUSTER = 0x0006
ZIGBEE_KEY = re.compile(r"\d{1,3}:[a-z0-9_]{1,40}")


def esp_gesture_key(layout: str, index: int) -> str | None:
    """Klucz gestu dla numeru gestu z bramki ESP (przycisk podwójny 0-5, pokrętło 0-14)."""
    if layout == DUAL and 0 <= index < len(ESP_DUAL):
        return ESP_DUAL[index]
    if layout == WHEEL and 0 <= index < 15:
        return f"{index // 5 + 1}:{ESP_WHEEL_KINDS[index % 5]}"
    return None


def switch_endpoints(attributes: dict[str, Any]) -> list[int]:
    """Endpointy z klastrem Switch (lista klastrów deskryptora albo atrybuty klastra), rosnąco."""
    found: set[int] = set()
    for path, value in attributes.items():
        parts = str(path).split("/")
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        endpoint = int(parts[0])
        if parts[1] == str(SWITCH_CLUSTER):
            found.add(endpoint)
        elif parts[1] == str(DESCRIPTOR_CLUSTER) and parts[2] == "1" and isinstance(value, list) and SWITCH_CLUSTER in value:
            found.add(endpoint)
    found.discard(0)
    return sorted(found)


def zigbee_controller(attributes: dict[str, Any]) -> bool:
    """Urządzenie Zigbee, które wysyła OnOff (klient), a samo nie ma OnOff do sterowania - pilot, przycisk."""
    sends = has_server = False
    for path, value in attributes.items():
        parts = str(path).split("/")
        if len(parts) != 3 or parts[1] != str(DESCRIPTOR_CLUSTER) or not isinstance(value, list):
            continue
        if parts[2] == "2" and ONOFF_CLUSTER in value:
            sends = True
        elif parts[2] == "1" and ONOFF_CLUSTER in value:
            has_server = True
    return sends and not has_server


def layout_for(count: int) -> str:
    return DUAL if count == 2 else (WHEEL if count == 9 else BUTTONS)


def battery_of(attributes: dict[str, Any]) -> int | None:
    for path, value in attributes.items():
        if str(path).endswith("/" + POWER_SOURCE_BATTERY) and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 200:
            return value // 2
    return None


@dataclass
class Binding:
    target: int
    action: str
    value: int | None = None

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"target": self.target, "action": self.action}
        if self.value is not None:
            data["value"] = self.value
        return data


@dataclass
class Remote:
    node_id: int
    layout: str
    endpoints: list[int] = field(default_factory=list)
    name: str = ""
    bindings: dict[str, Binding] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)  # tylko Zigbee: gesty już naciśnięte

    def gestures(self) -> list[tuple[str, str]]:
        """Gesty pilota: (klucz, opis) w kolejności dla panelu."""
        if self.layout == DUAL:
            return [(f"{b}:{k}", f"{b} {KIND_LABELS[k]}") for b in ("I", "O") for k in BUTTON_KINDS]
        if self.layout == WHEEL:
            return [(f"{p}:{k}", f"Kanał {p}: {WHEEL_LABELS[k]}") for p in (1, 2, 3) for k in WHEEL_KINDS]
        if self.layout == BUTTONS:
            return [(f"{i}:{k}", f"Przycisk {i}: {KIND_LABELS[k]}") for i in range(1, len(self.endpoints) + 1) for k in BUTTON_KINDS]
        keys = list(dict.fromkeys([*self.seen, *self.bindings]))
        many = len({k.split(":")[0] for k in keys}) > 1
        return [(k, zigbee_label(k, many)) for k in keys]

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"node_id": self.node_id, "layout": self.layout, "name": self.name}
        if self.endpoints:
            data["endpoints"] = list(self.endpoints)
        data["bindings"] = {k: b.as_dict() for k, b in self.bindings.items()}
        if self.seen:
            data["seen"] = list(self.seen)
        return data


def zigbee_label(key: str, with_endpoint: bool = True) -> str:
    endpoint, _, name = key.partition(":")
    label = ZIGBEE_LABELS.get(name, name.replace("_", " "))
    return f"Endpoint {endpoint}: {label}" if with_endpoint else label


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def zigbee_gesture(data: dict[str, Any]) -> str | None:
    """`zha_event` z komendą pilota -> klucz gestu albo None (zdarzenie nie jest naciśnięciem)."""
    command = data.get("command")
    endpoint = _int(data.get("endpoint_id"))
    cluster = _int(data.get("cluster_id"))
    if not isinstance(command, str) or endpoint is None or cluster is None or command.startswith("attribute_"):
        return None
    args = data.get("args") if isinstance(data.get("args"), list) else []
    first = _int(args[0]) if args else None
    name: str | None = None
    if cluster == 0x0006:
        name = {"on": "on", "off": "off", "toggle": "toggle", "off_with_effect": "off",
                "on_with_timed_off": "on", "on_with_recall_global_scene": "on"}.get(command)
    elif cluster == 0x0008:
        if command in ("step", "step_with_on_off"):
            name = "down" if first == 1 else "up"
        elif command in ("move", "move_with_on_off"):
            name = "down_hold" if first == 1 else "up_hold"
        elif command in ("stop", "stop_with_on_off"):
            name = "stop"
        elif command in ("move_to_level", "move_to_level_with_on_off"):
            name = "level"
    elif cluster == 0x0005:
        # Piloty IKEA (STYRBAR, TRADFRI): strzałki jako komendy producenta w klastrze Scenes.
        if command == "press":
            name = {256: "left", 257: "right"}.get(first or 0)
        elif command == "hold":
            name = {3328: "left_hold", 3329: "right_hold"}.get(first or 0)
        elif command == "release":
            name = "release"
        elif command == "recall" and len(args) > 1 and _int(args[1]) is not None:
            name = f"scene_{_int(args[1])}"
    if name is None:
        name = re.sub(r"[^a-z0-9_]", "_", f"c{cluster:x}_{command.lower()}")[:40]
    return f"{endpoint}:{name}"


class RemoteStore:
    """Plik `config/remotes.json`: piloty z przypisaniami i lista pominiętych węzłów."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.error: str | None = None

    def load(self) -> tuple[list[Remote], list[int]]:
        if self.path is None or not self.path.exists():
            return [], []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            remotes = [parse_remote(item) for item in raw.get("remotes", [])]
            ignored = [int(n) for n in raw.get("ignored", [])]
            return remotes[:MAX_REMOTES], ignored
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            self.error = f"nie można odczytać {self.path.name}: {err}"
            log.error("piloty: %s", self.error)
            return [], []

    def save(self, remotes: list[Remote], ignored: list[int]) -> None:
        if self.path is None:
            return
        data = {"version": 1, "remotes": [r.as_dict() for r in remotes], "ignored": sorted(set(ignored))}
        write_json(self.path, data)
        self.error = None


def write_json(path: Path, data: Any, mode: int = 0o644) -> None:
    """Zapis atomowy: plik tymczasowy obok, potem podmiana."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    os.chmod(tmp, mode)
    tmp.replace(path)


def parse_remote(item: dict[str, Any]) -> Remote:
    layout = str(item["layout"])
    if layout not in LAYOUT_LABELS:
        raise ValueError(f"nieznany układ pilota: {layout}")
    bindings = {}
    for key, b in (item.get("bindings") or {}).items():
        value = b.get("value")
        bindings[str(key)] = Binding(int(b["target"]), str(b["action"]), None if value is None else int(value))
    return Remote(
        node_id=int(item["node_id"]),
        layout=layout,
        endpoints=[int(e) for e in item.get("endpoints", [])],
        name=str(item.get("name") or "")[:MAX_NAME],
        bindings=bindings,
        seen=[str(k) for k in item.get("seen", [])][:MAX_SEEN],
    )


@dataclass
class _State:
    """Stan rozpoznawania gestów jednego pilota (tylko w pamięci, jak g_state w ESP)."""

    fired: dict[int, bool] = field(default_factory=dict)
    early: dict[int, bool] = field(default_factory=dict)
    pending: dict[int, float] = field(default_factory=dict)  # wciśnięcie czeka na koniec serii (czas)
    rot_base: dict[int, int] = field(default_factory=dict)
    rot_time: dict[int, float] = field(default_factory=dict)
    hold: tuple[str, float, float] | None = None  # (gest, początek, ostatnie powtórzenie)
    last: tuple[str, float] | None = None          # ostatni gest i czas (zegar ścienny)
    # Zdarzenia Matter: najwyższy numer i punkt odniesienia znacznika czasu (czas urządzenia, czas odbioru).
    event_number: int = -1
    reference: tuple[int, int, float] | None = None  # (rodzaj znacznika, znacznik, czas odbioru)


class RemoteService:
    """Piloty bramki: rejestr (plik), rozpoznawanie gestów i wykonanie przypisanych akcji."""

    def __init__(
        self,
        runner: actions.ActionRunner,
        store: RemoteStore,
        action_log: actions.ActionLog | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.runner = runner
        self.store = store
        self.log = action_log or actions.ActionLog()
        self._clock = clock
        self._wall = wall
        self.remotes, self.ignored = store.load()
        self._state: dict[int, _State] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        # Powiadomienia o gestach (notify.py): wywołanie (węzeł, gest) po rozpoznaniu gestu.
        self.gesture_listeners: list[Callable[[int, str], None]] = []
        # Węzły bramki i nazwa urządzenia nadana poza zakładką „Akcje” (manager.py: sekcja `names`).
        self.nodes: Callable[[], dict[int, dict[str, Any]]] = dict
        self.local_name: Callable[[int], str | None] = lambda _node_id: None

    # --- rejestr ------------------------------------------------------------

    def find(self, node_id: int) -> Remote | None:
        return next((r for r in self.remotes if r.node_id == node_id), None)

    def _get(self, node_id: int) -> Remote:
        remote = self.find(node_id)
        if remote is None:
            raise ValueError("nie ma takiego pilota")
        return remote

    def _save(self) -> None:
        self.store.save(self.remotes, self.ignored)

    def title(self, remote: Remote) -> str:
        """Nazwa pilota do pokazania: nadana pilotowi, potem nazwa urządzenia w bramce, na końcu model.

        Nowy pilot zapisuje w `name` model urządzenia, więc taka nazwa nie zasłania nazwy z bramki.
        """
        automatic = remote.name in ZIGBEE_PRESETS or remote.name == _product(self.nodes().get(remote.node_id) or {})
        if remote.name and not automatic:
            return remote.name
        return self.local_name(remote.node_id) or remote.name

    def _state_of(self, node_id: int) -> _State:
        return self._state.setdefault(node_id, _State())

    def is_remote_node(self, attributes: dict[str, Any]) -> bool:
        return bool(switch_endpoints(attributes))

    def sync(self, nodes: dict[int, dict[str, Any]]) -> list[Remote]:
        """Węzły Matter z klastrem Switch stają się pilotami (chyba że pominięte); zmiana endpointów - aktualizacja."""
        added: list[Remote] = []
        changed = False
        for node_id, node in nodes.items():
            if is_zigbee(node_id):
                existing = self.find(node_id)
                if existing is not None:
                    # Pierwszy gest mógł przyjść przed odczytem modelu.
                    for key in ZIGBEE_PRESETS.get(_product(node), ()):
                        if key not in existing.seen and len(existing.seen) < MAX_SEEN:
                            existing.seen.append(key)
                            changed = True
                    continue
                remote = self._zigbee_sync(node_id, node)
                if remote is not None:
                    added.append(remote)
                continue
            endpoints = switch_endpoints(node.get("attributes") or {})
            if not endpoints:
                continue
            remote = self.find(node_id)
            if remote is None:
                if node_id in self.ignored or len(self.remotes) >= MAX_REMOTES:
                    continue
                remote = Remote(node_id, layout_for(len(endpoints)), endpoints, name=_product(node))
                self.remotes.append(remote)
                added.append(remote)
                self.log.add("pilot", f"nowy pilot: {self.title(remote) or node_id} ({LAYOUT_LABELS[remote.layout]})")
            elif remote.endpoints != endpoints and remote.layout != ZIGBEE:
                remote.endpoints = endpoints
                remote.layout = layout_for(len(endpoints))
                valid = {k for k, _ in remote.gestures()}
                remote.bindings = {k: b for k, b in remote.bindings.items() if k in valid}
                self._state.pop(node_id, None)
                changed = True
        if added or changed:
            try:
                self._save()
            except OSError as err:
                log.error("piloty: zapis nie powiódł się: %s", err)
        return added

    def _zigbee_sync(self, node_id: int, node: dict[str, Any]) -> Remote | None:
        """Pilot Zigbee widoczny w panelu od razu po sparowaniu (bez czekania na pierwsze naciśnięcie)."""
        attributes = node.get("attributes") or {}
        if node_id in self.ignored or len(self.remotes) >= MAX_REMOTES:
            return None
        name = _product(node)
        if name not in ZIGBEE_PRESETS and not zigbee_controller(attributes):
            return None
        remote = Remote(node_id, ZIGBEE, name=name, seen=list(ZIGBEE_PRESETS.get(name, ())))
        self.remotes.append(remote)
        self.log.add("pilot", f"nowy pilot Zigbee: {self.title(remote) or node_id}")
        return remote

    def rename(self, node_id: int, name: str) -> None:
        remote = self._get(node_id)
        name = " ".join(str(name).split())
        # Zatwierdzenie podpowiedzianej nazwy z bramki nie tworzy kopii: pilot dalej pokazuje jej zmiany.
        remote.name = "" if name == self.local_name(node_id) else name[:MAX_NAME]
        self._save()

    def set_bindings(self, node_id: int, bindings: dict[str, Any]) -> None:
        """Zastępuje przypisania pilota; ValueError z opisem dla panelu przy błędnym wpisie."""
        remote = self._get(node_id)
        known = {k for k, _ in remote.gestures()}
        result: dict[str, Binding] = {}
        for key, item in bindings.items():
            key = str(key)
            if key not in known and not (remote.layout == ZIGBEE and ZIGBEE_KEY.fullmatch(key)):
                raise ValueError(f"pilot nie ma gestu {key}")
            if item is None or not item.get("action") or item.get("target") is None:
                continue
            target = item["target"]
            if isinstance(target, bool) or not isinstance(target, int):
                raise ValueError("kanał musi być liczbą")
            action = str(item["action"])
            value = actions.check_action(self.runner.target(target), action, item.get("value"))
            result[key] = Binding(target, action, value)
        remote.bindings = result
        self._state_of(node_id).hold = None
        self._save()

    def remove(self, node_id: int) -> None:
        """Usuwa pilota z bramki; węzeł trafia na listę pominiętych (nie wróci sam przy następnym zdarzeniu)."""
        remote = self._get(node_id)
        self.remotes.remove(remote)
        if node_id not in self.ignored:
            self.ignored.append(node_id)
        self._state.pop(node_id, None)
        self._save()

    def restore(self, node_id: int) -> None:
        """Węzeł z listy pominiętych znowu może być pilotem (Matter: od razu, Zigbee: po naciśnięciu)."""
        if node_id in self.ignored:
            self.ignored.remove(node_id)
            self._save()

    def forget_node(self, node_id: int) -> None:
        """Węzeł usunięty z kontrolera albo z sieci Zigbee: pilot i wpis na liście pominiętych znikają."""
        remote = self.find(node_id)
        if remote is None and node_id not in self.ignored:
            return
        if remote is not None:
            self.remotes.remove(remote)
        if node_id in self.ignored:
            self.ignored.remove(node_id)
        self._state.pop(node_id, None)
        self._save()

    def forget_channel(self, channel: int) -> None:
        """Kanał usunięty: przypisania gestów do niego znikają (jak reguły w rules.py)."""
        changed = False
        for remote in self.remotes:
            kept = {k: b for k, b in remote.bindings.items() if b.target != channel}
            if len(kept) != len(remote.bindings):
                remote.bindings, changed = kept, True
        if changed:
            self._save()

    def copy(self, to: int, source: int) -> None:
        """Przypisania jednego pilota na drugi tego samego układu (np. nowy pilot w miejsce zepsutego)."""
        dst, src = self._get(to), self._get(source)
        if to == source:
            raise ValueError("wybierz innego pilota")
        if dst.layout != src.layout or (dst.layout == BUTTONS and len(dst.endpoints) != len(src.endpoints)):
            raise ValueError("piloty mają inny układ przycisków")
        dst.bindings = {k: Binding(b.target, b.action, b.value) for k, b in src.bindings.items()}
        if dst.layout == ZIGBEE:
            dst.seen = list(dict.fromkeys([*dst.seen, *src.seen]))[:MAX_SEEN]
        if not self.title(dst):
            dst.name = src.name
        self._state_of(to).hold = None
        self._save()

    # --- zdarzenia ----------------------------------------------------------

    def matter_event(self, data: Any) -> None:
        """Zdarzenie `node_event` od kontrolera Matter; inne klastry niż Switch są pomijane."""
        if not isinstance(data, dict) or data.get("cluster_id") != SWITCH_CLUSTER:
            return
        node_id, endpoint, event_id = data.get("node_id"), data.get("endpoint_id"), data.get("event_id")
        if not isinstance(node_id, int) or not isinstance(endpoint, int) or not isinstance(event_id, int):
            return
        remote = self.find(node_id)
        if remote is None or remote.layout == ZIGBEE:
            return
        state = self._state_of(node_id)
        if self._stale(state, data):
            return
        fields = data.get("data") if isinstance(data.get("data"), dict) else {}
        count = fields.get("totalNumberOfPressesCounted") if event_id == EV_MULTI_COMPLETE else fields.get("currentNumberOfPressesCounted")
        count = count if isinstance(count, int) and not isinstance(count, bool) else 0
        if endpoint not in remote.endpoints:
            return
        self.switch_event(remote, remote.endpoints.index(endpoint), event_id, count)

    def _stale(self, state: _State, data: dict[str, Any]) -> bool:
        """Zdarzenie już widziane albo zaległe (wysłane z bufora urządzenia po ponownym połączeniu)."""
        number = data.get("event_number")
        if isinstance(number, int):
            if number <= state.event_number:
                return True
            state.event_number = number
        kind, stamp = data.get("timestamp_type"), data.get("timestamp")
        now = self._clock()
        if not isinstance(stamp, int) or kind not in (0, 1):
            return False
        reference, state.reference = state.reference, (kind, stamp, now)
        if reference is None or reference[0] != kind or stamp < reference[1]:
            return False  # pierwsze zdarzenie albo urządzenie uruchomiło się ponownie (licznik od zera)
        expected = reference[2] + (stamp - reference[1]) / 1000.0
        if now - expected > STALE_SEC:
            log.info("pilot %s: zdarzenie zaległe o %.0f s - bez akcji", data.get("node_id"), now - expected)
            return True
        return False

    def switch_event(self, remote: Remote, index: int, event: int, count: int = 0) -> None:
        """Zdarzenie Switch na endpoincie o numerze `index` (kolejność rosnąca endpointów)."""
        if remote.layout == DUAL:
            button = "I" if index == 0 else "O"
            self._button(remote, index, {k: f"{button}:{k}" for k in BUTTON_KINDS}, event, count)
        elif remote.layout == WHEEL:
            part = index // 3 + 1
            if index % 3 == 2:
                keys = {"short": f"{part}:press", "double": f"{part}:double", "hold": f"{part}:hold", "release": f"{part}:release"}
                self._button(remote, index, keys, event, count)
            else:
                self._rotation(remote, index, f"{part}:{'right' if index % 3 == 0 else 'left'}", event, count)
        else:
            self._button(remote, index, {k: f"{index + 1}:{k}" for k in BUTTON_KINDS}, event, count)

    def _has(self, remote: Remote, key: str) -> bool:
        return key in remote.bindings

    def _button(self, remote: Remote, epi: int, keys: dict[str, str], event: int, count: int) -> None:
        state = self._state_of(remote.node_id)
        now = self._clock()
        if event == EV_INITIAL_PRESS:
            state.fired[epi] = False
            state.early[epi] = False
            state.pending[epi] = now
            # Bez przypisań do „podwójnie” i „przytrzymania” nie ma na co czekać: akcja od razu przy naciśnięciu.
            if not self._has(remote, keys["double"]) and not self._has(remote, keys["hold"]):
                self._fire(remote, keys["short"], actions.BUTTON_STEP, True)
                state.fired[epi] = True
        elif event == EV_SHORT_RELEASE:
            if not state.fired.get(epi) and epi not in state.pending:
                state.pending[epi] = now
            if not state.fired.get(epi) and not self._has(remote, keys["double"]):
                self._fire(remote, keys["short"], actions.BUTTON_STEP, True)
                state.fired[epi] = True
        elif event == EV_LONG_PRESS:
            state.pending.pop(epi, None)
            self._note(remote, keys["hold"])
            if state.fired.get(epi):
                return  # akcja „krótko” poszła już przy naciśnięciu
            self._fire(remote, keys["hold"], actions.BUTTON_STEP, True, note=False)
            binding = remote.bindings.get(keys["hold"])
            if binding is not None and binding.action in actions.STEP_ACTIONS:
                state.hold = (keys["hold"], now, now)
        elif event == EV_LONG_RELEASE:
            if state.hold is not None and state.hold[0] == keys["hold"]:
                state.hold = None
            if not state.fired.get(epi):
                self._fire(remote, keys["release"], actions.BUTTON_STEP, True)
        elif event == EV_MULTI_COMPLETE:
            state.pending.pop(epi, None)
            if state.early.get(epi):  # rozstrzygnięte wcześniej przez obrót pokrętła
                state.early[epi] = state.fired[epi] = False
                return
            if count == 1:
                if not state.fired.get(epi):  # wykonane już przy naciśnięciu albo puszczeniu - drugi raz nie
                    self._fire(remote, keys["short"], actions.BUTTON_STEP, True)
            elif count == 2:
                self._fire(remote, keys["double"], actions.BUTTON_STEP, True)
            # 0 = przepełnienie licznika (więcej naciśnięć, niż obsługuje pilot): pomijamy
            state.fired[epi] = False

    def _rotation(self, remote: Remote, epi: int, key: str, event: int, count: int) -> None:
        state = self._state_of(remote.node_id)
        now = self._clock()
        if now - state.rot_time.get(epi, -1e9) > ROTATION_IDLE_SEC:
            state.rot_base[epi] = 0
        state.rot_time[epi] = now
        if event == EV_INITIAL_PRESS:
            # Wciśnięcie tej samej części pokrętła czeka jeszcze na „podwójnie”: obrót rozstrzyga je jako „krótko”,
            # żeby jego akcja (np. przełącz) wykonała się przed zmianą jasności, a nie pół sekundy po niej.
            press = (epi // 3) * 3 + 2
            part = epi // 3 + 1
            since = state.pending.get(press)
            if since is not None and not state.fired.get(press) and now - since < PRESS_PENDING_SEC:
                self._fire(remote, f"{part}:press", actions.BUTTON_STEP, True)
                state.fired[press] = state.early[press] = True
            state.pending.pop(press, None)
            state.rot_base[epi] = state.rot_base.get(epi, 0) + 1
            self._fire(remote, key, actions.WHEEL_STEP, True)
        elif event in (EV_MULTI_ONGOING, EV_MULTI_COMPLETE):
            base = state.rot_base.get(epi, 0)
            if count > base:
                self._fire(remote, key, (count - base) * actions.WHEEL_STEP, False, note=False)
            state.rot_base[epi] = 0 if event == EV_MULTI_COMPLETE else count

    def zigbee_event(self, node_id: int, data: Any, name: str = "", model: str = "") -> None:
        """`zha_event` urządzenia Zigbee: komenda pilota -> gest; nowy pilot dopisuje się sam przy pierwszym naciśnięciu."""
        if not isinstance(data, dict):
            return
        key = zigbee_gesture(data)
        if key is None:
            return
        remote = self.find(node_id)
        new = remote is None
        if remote is None:
            if node_id in self.ignored or len(self.remotes) >= MAX_REMOTES:
                return
            remote = Remote(node_id, ZIGBEE, name=name[:MAX_NAME], seen=list(ZIGBEE_PRESETS.get(model, ())))
            self.remotes.append(remote)
            self.log.add("pilot", f"nowy pilot Zigbee: {self.title(remote) or node_id}")
        if key not in remote.seen:
            remote.seen = [*remote.seen, key][-MAX_SEEN:]
            new = True
        if new:
            try:
                self._save()
            except OSError as err:
                log.error("piloty: zapis nie powiódł się: %s", err)
        state = self._state_of(node_id)
        now = self._clock()
        endpoint, _, command = key.partition(":")
        if command in ("stop", "release"):
            state.hold = None
        self._fire(remote, key, actions.BUTTON_STEP, True)
        binding = remote.bindings.get(key)
        if command.endswith("_hold") and binding is not None and binding.action in actions.STEP_ACTIONS:
            state.hold = (key, now, now)

    # --- wykonanie ----------------------------------------------------------

    def _note(self, remote: Remote, key: str) -> None:
        self._state_of(remote.node_id).last = (key, self._wall())
        self._notify_gesture(remote, key)

    def _notify_gesture(self, remote: Remote, key: str) -> None:
        for listener in list(self.gesture_listeners):
            try:
                listener(remote.node_id, key)
            except Exception:  # powiadomienie nie może zatrzymać pilota
                log.exception("piloty: błąd odbiorcy gestu")

    def _fire(self, remote: Remote, key: str, amount: int, first: bool, note: bool = True) -> None:
        """Wykonuje akcję gestu; `first` = początek gestu (akcje jednorazowe tylko wtedy)."""
        if note:
            self._note(remote, key)
        binding = remote.bindings.get(key)
        if binding is None or (not first and binding.action not in actions.STEP_ACTIONS):
            return
        label = dict(remote.gestures()).get(key, key)
        text = f"{self.title(remote) or remote.node_id}, {label} -> kanał {binding.target}: {actions.action_text(binding.action, binding.value)}"
        self._spawn(self._run(binding, amount, text, first))

    async def _run(self, binding: Binding, amount: int, text: str, first: bool) -> None:
        ok = await self.runner.run(binding.target, binding.action, amount, binding.value)
        if first or not ok:  # powtórzenia przytrzymania bez wpisu w dzienniku zdarzeń
            self.log.add("pilot", text + ("" if ok else " (niewykonane)"), ok)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def idle(self) -> None:
        """Czeka na wykonanie zleconych akcji (testy)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def tick(self) -> None:
        """Powtarzanie akcji krokowych przy przytrzymaniu (wołane co ok. 0,1 s)."""
        now = self._clock()
        for remote in self.remotes:
            state = self._state.get(remote.node_id)
            if state is None or state.hold is None:
                continue
            key, start, last = state.hold
            if now - start > HOLD_LIMIT_SEC:
                state.hold = None
            elif now - last >= HOLD_REPEAT_SEC:
                state.hold = (key, start, now)
                self._fire(remote, key, actions.BUTTON_STEP, False, note=False)

    def test(self, node_id: int, key: str) -> None:
        """Próba z panelu: akcja gestu jak przy naciśnięciu."""
        remote = self._get(node_id)
        if key not in remote.bindings:
            raise ValueError("ten gest nie ma przypisanej akcji")
        self._notify_gesture(remote, key)
        self._fire(remote, key, actions.BUTTON_STEP, True, note=False)

    # --- panel --------------------------------------------------------------

    def view(self, nodes: dict[int, dict[str, Any]]) -> dict[str, Any]:
        items = []
        for remote in self.remotes:
            node = nodes.get(remote.node_id)
            attributes = (node or {}).get("attributes") or {}
            state = self._state.get(remote.node_id)
            last = None
            if state is not None and state.last is not None:
                last = {"key": state.last[0], "label": dict(remote.gestures()).get(state.last[0], state.last[0]), "time": state.last[1]}
            items.append(
                {
                    "node_id": str(remote.node_id),
                    "transport": "zigbee" if is_zigbee(remote.node_id) else "matter",
                    "name": self.title(remote),
                    "model_label": "IKEA E1743" if remote.layout == ZIGBEE and _product(node or {}) in ZIGBEE_PRESETS else "",
                    "layout": remote.layout,
                    "layout_label": LAYOUT_LABELS[remote.layout] + (f" ({len(remote.endpoints)})" if remote.layout == BUTTONS else ""),
                    "online": bool(node and node.get("available")),
                    "known": node is not None,
                    "battery": battery_of(attributes),
                    "gestures": [
                        {"key": k, "label": label, "binding": remote.bindings[k].as_dict() if k in remote.bindings else None}
                        for k, label in remote.gestures()
                    ],
                    "last": last,
                }
            )
        ignored_names = {str(n): name for n in self.ignored if (name := self.local_name(n))}
        return {"remotes": items, "ignored": [str(n) for n in self.ignored], "ignored_names": ignored_names, "limit": MAX_REMOTES, "error": self.store.error}


def _product(node: dict[str, Any]) -> str:
    product = (node.get("attributes") or {}).get("0/40/3")
    return str(product)[:MAX_NAME] if isinstance(product, str) else ""

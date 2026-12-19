# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Dopasowanie funkcji nowego urządzenia do kanałów starego (zamiana urządzenia pod kanałem).

Kanał SUPLA nie może zmienić typu, więc nowe urządzenie przejmuje kanał tylko wtedy, gdy ma funkcję
tego samego rodzaju: przekaźnik za przekaźnik, światło z bielą za takie samo, RGB za RGB, czujnik za
taki sam czujnik, roleta za roletę (roleta na dwóch przekaźnikach - urządzenie z dwoma przekaźnikami).
Najpierw szukamy funkcji na tym samym numerze endpointu, potem na dowolnym. Zamiana jest „wszystko
albo nic”: brak któregokolwiek rodzaju odrzuca całość. Wyjątkiem jest licznik energii - gdy nowe
urządzenie go nie ma, kanał licznika zostaje odłączony (offline), a reszta przechodzi.

Czyste funkcje, bez stanu łącznika - testowane osobno.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import relay_cover
from .config import GROUP_LIGHT_TYPES, GROUP_MEMBER_TYPE

# Rodzaje, których brak w nowym urządzeniu nie blokuje zamiany (kanał zostaje odłączony).
OPTIONAL_KINDS = ("meter",)

KIND_LABEL = {
    "onoff": "przekaźnik / gniazdko",
    "light_cct": "światło z regulacją bieli",
    "light_rgb": "światło kolorowe",
    "meter": "licznik energii",
    "cover": "roleta",
    "cover_relays": "roleta na dwóch przekaźnikach",
    "leak": "czujnik zalania",
    "climate": "czujnik temperatury i wilgotności",
    "co2": "czujnik CO2",
    "pm25": "czujnik pyłu PM2.5",
    "thermo": "czujnik temperatury",
    "motion": "czujnik ruchu",
    "contact": "czujnik otwarcia",
}


class ReplaceError(ValueError):
    """Nowe urządzenie nie pasuje do kanałów starego - nic nie zostało zmienione."""


@dataclass(frozen=True)
class Slot:
    """Funkcja urządzenia: rodzaj (typ z devices.yaml), endpoint i - dla rolety na przekaźnikach - endpoint „dół”."""

    kind: str
    endpoint: int
    endpoint_down: int | None = None


@dataclass(frozen=True)
class Match:
    mapping: dict[Slot, Slot]  # funkcja starego urządzenia -> funkcja nowego
    missing: tuple[Slot, ...]  # funkcje opcjonalne (licznik), których nowe urządzenie nie ma
    unused: tuple[Slot, ...]  # funkcje nowego urządzenia, które nie przejęły niczego


def label(kind: str) -> str:
    return KIND_LABEL.get(kind, kind)


def match(targets: list[Slot], found: list[Slot]) -> Match:
    """Przypisuje każdej funkcji starego urządzenia funkcję nowego; ReplaceError, gdy się nie da."""
    targets = list(dict.fromkeys(targets))
    used: set[Slot] = set()
    mapping: dict[Slot, Slot] = {}
    # Roleta na dwóch przekaźnikach najpierw: potrzebuje pary wolnych przekaźników, zanim zajmą je inne kanały.
    for target in (t for t in targets if t.kind == relay_cover.RELAY_COVER_TYPE):
        relays = sorted(s.endpoint for s in found if s.kind == "onoff" and s not in used)
        if target.endpoint in relays and target.endpoint_down in relays:
            pair: tuple[int, int] | None = (target.endpoint, target.endpoint_down)  # type: ignore[assignment]
        else:
            pair = relay_cover.pick_endpoints(relays)
        if pair is None:
            raise ReplaceError("nowe urządzenie nie ma dwóch wolnych przekaźników, a stare było roletą na dwóch przekaźnikach")
        used |= {s for s in found if s.kind == "onoff" and s.endpoint in pair}
        mapping[target] = Slot(relay_cover.RELAY_COVER_TYPE, pair[0], pair[1])
    rest = [t for t in targets if t.kind != relay_cover.RELAY_COVER_TYPE]
    for same_endpoint in (True, False):
        for target in rest:
            if target in mapping:
                continue
            for slot in found:
                if slot in used or slot.kind != target.kind or (same_endpoint and slot.endpoint != target.endpoint):
                    continue
                mapping[target] = slot
                used.add(slot)
                break
    missing = [t for t in rest if t not in mapping]
    blocking = [t for t in missing if t.kind not in OPTIONAL_KINDS]
    if blocking:
        target = blocking[0]
        raise ReplaceError(
            f"nowe urządzenie nie ma funkcji „{label(target.kind)}”, którą miało stare (endpoint {target.endpoint}) - "
            "typu kanału SUPLA nie wolno zmienić"
        )
    return Match(mapping=mapping, missing=tuple(missing), unused=tuple(s for s in found if s not in used))


def match_group_lights(channels: Match, memberships: list[tuple[int, str]]) -> dict[int, Slot]:
    """Zachowaj własne kanały świateł. Dla pozostałych wystarczą możliwości wymagane przez grupę."""
    allowed: dict[int, set[str]] = {}
    for endpoint, group in memberships:
        # Starsze konfiguracje mogą zawierać to samo światło w kilku grupach.
        allowed.setdefault(endpoint, set(GROUP_LIGHT_TYPES[group])).intersection_update(GROUP_LIGHT_TYPES[group])
    own = {old.endpoint: new for old, new in channels.mapping.items() if old.kind in GROUP_MEMBER_TYPE.values()}
    free = list(channels.unused)
    result = {}
    # Najpierw grupy o największych wymaganiach, żeby np. nie zająć jedynej lampy RGB dla grupy WW.
    for endpoint in sorted(allowed, key=lambda e: len(allowed[e])):
        slot = own.get(endpoint)
        if slot is None:
            candidates = [s for s in free if s.kind in allowed[endpoint]]
            if candidates:
                slot = min(candidates, key=lambda s: s.endpoint != endpoint)
                free.remove(slot)
        if slot is None or slot.kind not in allowed[endpoint]:
            raise ReplaceError(f"nowe urządzenie nie obsługuje funkcji wymaganych przez grupę (endpoint {endpoint})")
        result[endpoint] = slot
    return result

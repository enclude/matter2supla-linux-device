# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Mapa sieci Thread z diagnostyki samych urządzeń Matter (klaster ThreadNetworkDiagnostics).

Źródła (żadne nie wymaga dostępu do Dockera):
- atrybuty węzłów, które łącznik i tak dostaje od kontrolera: rola `0/53/1`, tablica sąsiadów
  `0/53/7`, tablica tras `0/53/8`, identyfikator routera-lidera `0/53/13`, RLOC16 `0/53/64` (nowsze
  urządzenia), a własny adres rozszerzony (EUI-64) z GeneralDiagnostics `0/51/0` (pole 4 interfejsu
  typu 4 = Thread). Kontroler odczytuje tablice sąsiadów i tras raz na dobę; przycisk „Odśwież” w
  panelu czyta je od razu (`read_attribute`) z urządzeń zasilanych z sieci,
- border router: pudełko radiowe (radios.py, `GET /api/thread/diagnostics` - adres, rola oraz jego
  własne tablice sąsiadów, dzieci i routerów), a bez pudełka opcjonalnie REST border routera OpenThread
  (`GET /node`, domyślnie http://127.0.0.1:8081: tylko adres i rola). Bez obu border router i tak jest
  na mapie, jako router spoza kontrolera (zwykle lider sieci).

Model wyniku nie zależy od rodzaju sieci (ten sam widok posłuży mapie Zigbee):
  nodes: id, label, detail, kind (border_router | router | end_device | sleepy | unknown), role,
         last_role, leader, parent, address, short_address, node_id, available, external
  links: a, b, quality_ab / quality_ba (0-3: jakość odbioru w `a` od `b` / w `b` od `a`),
         rssi_ab / rssi_ba (dBm: sygnał odbierany w `a` od `b` / w `b` od `a`), age_s,
         child (łącze z rodzicem), via (neighbor | route)

RSSI to pola AverageRssi / LastRssi z NeighborTableStruct, czyli pomiar urządzenia, które podaje tablicę
(connectedhomeip wpisuje tam `otNeighborInfo.mAverageRssi` / `mLastRssi`). Dla łącza urządzenia z border
routerem z REST OTBR (bez tablic) znany jest więc tylko kierunek border router -> urządzenie; `ot-ctl neighbor
table` na border routerze pokazuje kierunek odwrotny i może się różnić o kilkadziesiąt dB (inna moc nadajników).

Urządzenie niedostępne: `role` = None (rola z pamięci kontrolera bywa nieaktualna, np. dawny lider), ostatnia
znana rola w `last_role`; nie jest liderem ani nie dostaje rodzica z adresu.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import os
import time
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

ROLE_ATTRIBUTE = "0/53/1"
NEIGHBOR_TABLE = "0/53/7"
ROUTE_TABLE = "0/53/8"
CHANNEL_ATTRIBUTE = "0/53/0"
LEADER_ROUTER_ID = "0/53/13"
RLOC16_ATTRIBUTE = "0/53/64"
NETWORK_INTERFACES = "0/51/0"
COMMISSIONING_FEATURES = "0/49/65532"
THREAD_FEATURE = 1 << 1
THREAD_INTERFACE_TYPE = 4
# Odczytywane przy odświeżeniu (tylko te, które urządzenie ma).
REFRESH_PATHS = (ROLE_ATTRIBUTE, NEIGHBOR_TABLE, ROUTE_TABLE, LEADER_ROUTER_ID, RLOC16_ATTRIBUTE, NETWORK_INTERFACES)

ROLES = {1: "unassigned", 2: "sleepy_end_device", 3: "end_device", 4: "reed", 5: "router", 6: "leader"}
ROUTER_ROLES = ("router", "leader")
CHILD_MASK = 0x01FF  # część RLOC16 z numerem dziecka; 0 = sam router

DEFAULT_OTBR_URL = "http://127.0.0.1:8081"
OTBR_TIMEOUT_SEC = 3.0
OTBR_CACHE_SEC = 60.0
REFRESH_CONCURRENCY = 3
REFRESH_NODE_TIMEOUT_SEC = 15.0
REFRESH_TOTAL_SEC = 45.0
REFRESH_MIN_GAP_SEC = 20.0  # częstsze odświeżanie oddaje wynik poprzedniego (odczyt to ruch radiowy)

BORDER_ROUTER_ID = "br"


# --- odczyt atrybutów ---------------------------------------------------------------

def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def ext_address(value: Any) -> str | None:
    """Adres rozszerzony (EUI-64) jako 16 znaków hex: z liczby, base64 albo listy bajtów."""
    raw: bytes | None = None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if not 0 < value < 1 << 64:
            return None
        return f"{value:016X}"
    if isinstance(value, str) and value:
        # 16 znaków hex (REST border routera); base64 z 8-9 bajtów ma 12 znaków, więc się nie myli.
        text = value.removeprefix("0x").removeprefix("0X")
        if len(text) == 16 and all(c in "0123456789abcdefABCDEF" for c in text):
            return None if not int(text, 16) else text.upper()
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return None
    elif isinstance(value, list) and all(isinstance(b, int) and 0 <= b <= 255 for b in value):
        raw = bytes(value)
    if raw is None or len(raw) < 8:
        return None
    raw = raw[-8:]  # część urządzeń dokleja bajt typu TLV na początku
    if not any(raw):
        return None
    return raw.hex().upper()


def own_address(attributes: dict[str, Any]) -> str | None:
    interfaces = attributes.get(NETWORK_INTERFACES)
    if not isinstance(interfaces, list):
        return None
    items = [i for i in interfaces if isinstance(i, dict)]
    thread = [i for i in items if i.get("7") == THREAD_INTERFACE_TYPE] or items[:1]
    for item in thread:
        found = ext_address(item.get("4"))
        if found:
            return found
    return None


def is_thread(attributes: dict[str, Any]) -> bool:
    features = attributes.get(COMMISSIONING_FEATURES)
    if isinstance(features, int) and not isinstance(features, bool):
        return bool(features & THREAD_FEATURE)
    return ROLE_ATTRIBUTE in attributes or NEIGHBOR_TABLE in attributes


def _rssi(average: Any, last: Any) -> int | None:
    """Sygnał w dBm: średni, a gdy go nie ma albo jest poza zakresem (OpenThread: 127 = brak pomiaru,
    0 = jeszcze bez średniej) - ostatni. Wartości spoza -128..-1 odrzucane."""
    for value in (_int(average), _int(last)):
        if value is not None and -128 <= value < 0:
            return value
    return None


def parse_neighbors(value: Any) -> list[dict[str, Any]]:
    """NeighborTableStruct: 0 ExtAddress, 1 Age, 2 Rloc16, 5 LQI, 6 AverageRssi, 7 LastRssi,
    10 RxOnWhenIdle, 11 FullThreadDevice, 13 IsChild. Wpisy bez adresu i bez RLOC16 są pomijane."""
    result = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict):
            continue
        ext, rloc = ext_address(entry.get("0")), _int(entry.get("2"))
        if ext is None and rloc is None:
            continue
        rssi = _rssi(entry.get("6"), entry.get("7"))
        lqi = _int(entry.get("5"))
        result.append({
            "ext": ext,
            "rloc16": rloc,
            "age": _int(entry.get("1")),
            "lqi": lqi if lqi is not None and 0 <= lqi <= 255 else None,
            "rssi": rssi,
            "rx_on": entry.get("10") is True,
            "ftd": entry.get("11") is True,
            "child": entry.get("13") is True,
        })
    return result


def parse_routes(value: Any) -> list[dict[str, Any]]:
    """RouteTableStruct: 0 ExtAddress, 1 Rloc16, 2 RouterId, 4 PathCost, 5 LQIIn, 6 LQIOut, 7 Age,
    8 Allocated, 9 LinkEstablished. Zostają tylko bezpośrednie łącza (LinkEstablished)."""
    result = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict) or entry.get("9") is not True or entry.get("8") is False:
            continue
        ext, rloc = ext_address(entry.get("0")), _int(entry.get("1"))
        if ext is None and rloc is None:
            continue
        lqi_in, lqi_out = _int(entry.get("5")), _int(entry.get("6"))
        result.append({
            "ext": ext,
            "rloc16": rloc,
            "lqi_in": lqi_in if lqi_in is not None and 0 <= lqi_in <= 3 else None,
            "lqi_out": lqi_out if lqi_out is not None and 0 <= lqi_out <= 3 else None,
            "age": _int(entry.get("7")),
        })
    return result


def _quality(lqi: int | None) -> int | None:
    """Jakość łącza w skali 0-3. OpenThread podaje LQI 0-3; większe wartości (skala 0-255) przeliczamy."""
    if lqi is None:
        return None
    if lqi <= 3:
        return lqi
    return 3 if lqi >= 192 else 2 if lqi >= 128 else 1 if lqi >= 64 else 0


# --- budowa mapy ----------------------------------------------------------------------

def build(
    nodes: dict[int, dict[str, Any]],
    labels: dict[int, dict[str, str]] | None = None,
    border_router: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Mapa z atrybutów węzłów (jak w BridgeCore.nodes) i opcjonalnych danych border routera."""
    labels = labels or {}
    now = time.time() if now is None else now
    info: dict[str, dict[str, Any]] = {}
    for node_id, node in sorted(nodes.items()):
        attrs = node.get("attributes") or {}
        if not isinstance(attrs, dict) or not is_thread(attrs):
            continue
        role_value = _int(attrs.get(ROLE_ATTRIBUTE))
        own = labels.get(node_id, {})
        info[f"n{node_id}"] = {
            "id": f"n{node_id}",
            "node_id": str(node_id),
            "label": own.get("label") or f"węzeł {node_id}",
            "detail": own.get("detail", ""),
            "available": bool(node.get("available")),
            "ext": own_address(attrs),
            "rloc16": _int(attrs.get(RLOC16_ATTRIBUTE)),
            "role": ROLES.get(role_value) if role_value is not None else None,
            "neighbors": parse_neighbors(attrs.get(NEIGHBOR_TABLE)),
            "routes": parse_routes(attrs.get(ROUTE_TABLE)),
            "leader_id": _int(attrs.get(LEADER_ROUTER_ID)),
            "channel": _int(attrs.get(CHANNEL_ATTRIBUTE)),
            "external": False,
        }
    if border_router and border_router.get("ext_address"):
        info[BORDER_ROUTER_ID] = {
            "id": BORDER_ROUTER_ID, "node_id": None,
            "label": border_router.get("label") or "Border router (ten serwer)",
            "detail": border_router.get("detail") or "OpenThread Border Router", "available": True,
            "ext": border_router["ext_address"], "rloc16": border_router.get("rloc16"),
            "role": border_router.get("role"), "neighbors": list(border_router.get("neighbors") or []),
            "routes": list(border_router.get("routes") or []), "leader_id": border_router.get("leader_id"),
            "channel": border_router.get("channel"), "external": False,
        }
    by_ext = {item["ext"]: key for key, item in info.items() if item["ext"]}
    by_rloc = {item["rloc16"]: key for key, item in info.items() if item["rloc16"] is not None}

    def resolve(ext: str | None, rloc: int | None, hint: dict[str, Any]) -> str:
        key = by_ext.get(ext) if ext else None
        if key is None and ext is None and rloc is not None:
            key = by_rloc.get(rloc)
        if key is None:
            key = f"x{ext}" if ext else f"r{rloc:04x}"
            info[key] = {
                "id": key, "node_id": None, "label": "", "detail": "", "available": True, "ext": ext,
                "rloc16": rloc, "role": None, "neighbors": [], "routes": [], "leader_id": None,
                "channel": None, "external": True, "seen_as": hint,
            }
            if ext:
                by_ext[ext] = key
        item = info[key]
        if item["rloc16"] is None and rloc is not None:
            item["rloc16"] = rloc
        if rloc is not None:
            by_rloc.setdefault(rloc, key)
        return key

    observations: dict[tuple[str, str], dict[str, Any]] = {}
    parent: dict[str, str] = {}
    # Dzieci w tablicy border routera: to dane z tej chwili (REST OTBR albo diagnostyka pudełka).
    # Tablica sąsiadów urządzenia uśpionego jest z pamięci kontrolera i bywa sprzed godzin - odświeżanie
    # mapy jej nie czyta - więc po przeniesieniu sieci na inny border router wskazywałaby dawnego rodzica.
    br_children: set[str] = set()
    stale = [key for key, item in info.items() if not item["available"]]
    for key in stale:
        # Rola z pamięci kontrolera jest z czasu, gdy urządzenie odpowiadało (np. dawny lider).
        info[key]["last_role"], info[key]["role"] = info[key]["role"], None
    for key in list(info):
        item = info[key]
        if not item["available"]:
            continue  # tablice niedostępnego urządzenia są nieaktualne
        end_device = item["role"] in ("end_device", "sleepy_end_device", "reed")
        for entry in item["neighbors"]:
            other = resolve(entry["ext"], entry["rloc16"], entry)
            if other == key:
                continue
            observations[(key, other)] = {"lqi": _quality(entry["lqi"]), "rssi": entry["rssi"], "age": entry["age"],
                                          "via": "neighbor"}
            if entry["child"] and key == BORDER_ROUTER_ID:
                parent[other] = key
                br_children.add(other)
            elif entry["child"]:
                parent.setdefault(other, key)
            elif end_device and key not in br_children:
                parent[key] = other  # tablica sąsiadów urządzenia końcowego zawiera jego rodzica
        for route in item["routes"]:
            other = resolve(route["ext"], route["rloc16"], {"ftd": True, "rx_on": True, "child": False})
            if other == key:
                continue
            if (key, other) not in observations and route["lqi_in"]:
                observations[(key, other)] = {"lqi": route["lqi_in"], "rssi": None, "age": route["age"], "via": "route"}
            if (other, key) not in observations and route["lqi_out"]:
                observations[(other, key)] = {"lqi": route["lqi_out"], "rssi": None, "age": route["age"], "via": "route"}

    # Urządzenie końcowe ma w tablicy tylko rodzica - gdy border router zgłasza je jako swoje dziecko,
    # pozostałe łącza z jego tablicy są nieaktualne; dawny rodzic spoza kontrolera znika z mapy.
    for child in br_children:
        if info[child]["role"] not in ("end_device", "sleepy_end_device"):
            continue
        for pair in [pair for pair in observations if child in pair and BORDER_ROUTER_ID not in pair]:
            del observations[pair]
            other = pair[0] if pair[1] == child else pair[1]
            if info[other]["external"] and parent.get(other) is None and other not in parent.values() and not any(
                    other in kept_pair for kept_pair in observations):
                del info[other]

    # Rodzic z RLOC16 (dziecko ma numer routera-rodzica w starszych bitach), gdy nie wynika z tablic.
    for key, item in info.items():
        rloc = item["rloc16"]
        if not item["available"]:
            continue  # adres niedostępnego urządzenia jest nieaktualny
        if key not in parent and rloc is not None and rloc & CHILD_MASK:
            owner = by_rloc.get(rloc & ~CHILD_MASK & 0xFFFF)
            if owner and owner != key:
                parent[key] = owner

    # Lider: rola zgłoszona przez węzeł albo border router, a gdy nikt jej nie zgłasza - numer routera-lidera.
    leaders = {key for key, item in info.items() if item["role"] == "leader"}
    if not leaders:
        ids = [item["leader_id"] for item in info.values() if item["leader_id"] is not None and item["available"]]
        if ids:
            leader_id = max(set(ids), key=ids.count)
            owner = by_rloc.get(leader_id << 10)
            if owner and info[owner]["available"]:
                leaders.add(owner)

    def kind_of(key: str, item: dict[str, Any]) -> str:
        if key == BORDER_ROUTER_ID:
            return "border_router"
        role = item["role"] or item.get("last_role")  # kształt na mapie: ostatni znany rodzaj urządzenia
        if role in ROUTER_ROLES:
            return "router"
        if role == "sleepy_end_device":
            return "sleepy"
        if role in ("end_device", "reed"):
            return "end_device"
        if key in leaders or key in parent.values() or item["routes"]:
            return "router"
        seen = item.get("seen_as")
        if key in parent or (seen and seen.get("child")):
            return "end_device" if (seen or {}).get("rx_on", True) else "sleepy"
        if item["rloc16"] is not None:
            return "end_device" if item["rloc16"] & CHILD_MASK else "router"
        if seen and seen.get("ftd") and seen.get("rx_on"):
            return "router"
        return "unknown"

    result_nodes = []
    for key, item in info.items():
        kind = kind_of(key, item)
        label = item["label"]
        if item["external"]:
            label = (
                "Lider sieci spoza kontrolera (zwykle border router)" if key in leaders
                else "Router spoza kontrolera" if kind == "router"
                else "Urządzenie spoza kontrolera"
            )
        result_nodes.append({
            "id": key,
            "label": label,
            "detail": item["detail"],
            "kind": kind,
            "role": item["role"] or ("leader" if key in leaders else None),
            "last_role": item.get("last_role"),
            "leader": key in leaders,
            "parent": parent.get(key) if kind in ("end_device", "sleepy", "unknown") else None,
            "address": item["ext"],
            "short_address": None if item["rloc16"] is None else f"0x{item['rloc16']:04x}",
            "node_id": item["node_id"],
            "available": item["available"],
            "external": item["external"],
            "channel": item["channel"],
            "has_tables": bool(item["neighbors"] or item["routes"]),
        })

    links: dict[tuple[str, str], dict[str, Any]] = {}
    for (a, b), obs in observations.items():
        first, second = sorted((a, b))
        link = links.setdefault((first, second), {
            "a": first, "b": second, "quality_ab": None, "quality_ba": None, "rssi_ab": None, "rssi_ba": None,
            "age_s": None, "child": False, "via": "route",
        })
        side = "ab" if a == first else "ba"
        link[f"quality_{side}"] = obs["lqi"]
        link[f"rssi_{side}"] = obs["rssi"]
        if obs["age"] is not None:
            link["age_s"] = obs["age"] if link["age_s"] is None else min(link["age_s"], obs["age"])
        if obs["via"] == "neighbor":
            link["via"] = "neighbor"
    for child, owner in parent.items():
        key = tuple(sorted((child, owner)))
        if key in links:
            links[key]["child"] = True  # type: ignore[index]
        else:
            first, second = key
            links[key] = {"a": first, "b": second, "quality_ab": None, "quality_ba": None, "rssi_ab": None,  # type: ignore[index]
                          "rssi_ba": None, "age_s": None, "child": True, "via": "address"}
    # Łącze martwe w obu kierunkach (LQI 0) nie jest łączem - chyba że to rodzic urządzenia.
    kept = [
        link for link in links.values()
        if link["child"] or any((link[q] or 0) > 0 for q in ("quality_ab", "quality_ba"))
    ]

    kinds = {n["id"]: n["kind"] for n in result_nodes}
    center = (
        BORDER_ROUTER_ID if BORDER_ROUTER_ID in info
        else next(iter(sorted(leaders)), None)
        or next((n["id"] for n in result_nodes if n["kind"] == "router"), None)
    )
    order = {"border_router": 0, "router": 1, "end_device": 2, "sleepy": 2, "unknown": 3}
    result_nodes.sort(key=lambda n: (n["id"] != center, order[n["kind"]], n["external"], n["label"].lower()))
    notes = []
    if info and not any(n["has_tables"] for n in result_nodes):
        notes.append("Urządzenia nie podały jeszcze tablic sąsiadów - użyj „Odśwież”.")
    if stale:
        notes.append(f"Niedostępnych urządzeń: {len(stale)} - bez ich łączy i aktualnej roli (dane byłyby nieaktualne).")
    return {
        "network": "thread",
        "built_at": now,
        "center": center,
        "nodes": result_nodes,
        "links": sorted(kept, key=lambda link: (kinds.get(link["a"]) != "border_router", link["a"], link["b"])),
        "notes": notes,
    }


# --- border router (REST OTBR) ---------------------------------------------------------

_OT_ROLES = {0: "disabled", 1: "detached", 2: "child", 3: "router", 4: "leader"}


def parse_otbr_node(data: Any) -> dict[str, Any] | None:
    """Odpowiedź `GET /node` z REST ot-br-posix. Nowsze wersje: klucze `extAddress`, `rloc16`
    (tekst 0x....), `state` (nazwa roli); starsze: `ExtAddress`, `Rloc16` (liczba), `State`."""
    if not isinstance(data, dict):
        return None
    lower = {str(k).lower(): v for k, v in data.items()}
    ext = ext_address(lower.get("extaddress"))
    if ext is None:
        return None
    rloc = lower.get("rloc16")
    if isinstance(rloc, str):
        try:
            rloc = int(rloc, 16) if rloc.lower().startswith("0x") else int(rloc)
        except ValueError:
            rloc = None
    state = lower.get("state")
    if isinstance(state, int) and not isinstance(state, bool):
        state = _OT_ROLES.get(state)
    role = {"leader": "leader", "router": "router", "child": "end_device"}.get(str(state).lower()) if state else None
    return {"ext_address": ext, "rloc16": _int(rloc), "role": role}


def parse_box_diagnostics(data: Any, name: str = "", detail: str = "") -> dict[str, Any] | None:
    """`GET /api/thread/diagnostics` pudełka radiowego (radio-firmware/README.md) -> border router
    w modelu mapy: adres i rola oraz tablice sąsiadów (z dziećmi) i routerów w tej samej postaci co
    z klastra ThreadNetworkDiagnostics (`parse_neighbors`, `parse_routes`)."""
    if not isinstance(data, dict) or not isinstance(data.get("self"), dict):
        return None
    me = data["self"]
    ext = ext_address(me.get("ext_addr"))
    if ext is None:
        return None
    role = {"leader": "leader", "router": "router", "child": "end_device"}.get(str(me.get("role")))
    neighbors: dict[str, dict[str, Any]] = {}

    def add(entry: Any, child: bool) -> None:
        if not isinstance(entry, dict):
            return
        other, rloc = ext_address(entry.get("ext_addr")), _int(entry.get("rloc16"))
        if other is None and rloc is None:
            return
        rssi = _rssi(entry.get("avg_rssi"), entry.get("last_rssi"))
        lqi = _int(entry.get("link_quality_in"))
        neighbors[other or f"r{rloc}"] = {
            "ext": other, "rloc16": rloc, "age": _int(entry.get("age_s")),
            "lqi": lqi if lqi is not None and 0 <= lqi <= 3 else None,
            "rssi": rssi,
            "rx_on": entry.get("rx_on_when_idle") is True, "ftd": entry.get("full_thread_device") is True,
            "child": child or entry.get("is_child") is True,
        }

    for entry in data.get("neighbors") or []:
        add(entry, False)
    for entry in data.get("children") or []:
        add(entry, True)  # dzieci uśpione mogą nie być w tablicy sąsiadów
    routes = []
    for entry in data.get("routers") or []:
        if not isinstance(entry, dict) or entry.get("link_established") is not True:
            continue
        other, rloc = ext_address(entry.get("ext_addr")), _int(entry.get("rloc16"))
        if other == ext or (other is None and rloc is None):
            continue
        lqi_in, lqi_out = _int(entry.get("link_quality_in")), _int(entry.get("link_quality_out"))
        routes.append({
            "ext": other, "rloc16": rloc,
            "lqi_in": lqi_in if lqi_in is not None and 0 <= lqi_in <= 3 else None,
            "lqi_out": lqi_out if lqi_out is not None and 0 <= lqi_out <= 3 else None,
            "age": _int(entry.get("age_s")),
        })
    return {
        "ext_address": ext, "rloc16": _int(me.get("rloc16")), "role": role,
        "leader_id": _int(me.get("leader_router_id")), "channel": _int(me.get("channel")),
        "neighbors": list(neighbors.values()), "routes": routes,
        "label": name or "Pudełko radiowe (border router)", "detail": detail or "pudełko radiowe Thread",
        "source": "box",
    }


BoxProvider = Callable[[float], Awaitable["dict[str, Any] | None"]]


class ThreadMapService:
    """Odświeżanie tablic sąsiadów na żądanie i zapytanie o border router (z pamięcią podręczną)."""

    def __init__(self, otbr_url: str | None = None):
        url = os.environ.get("M2S_OTBR_REST", DEFAULT_OTBR_URL) if otbr_url is None else otbr_url
        self.otbr_url = url.rstrip("/") or None
        self.refreshed_at: float | None = None
        self.last_refresh: dict[str, Any] | None = None
        self._refresh_task: asyncio.Task[dict[str, Any]] | None = None
        self._br: dict[str, Any] | None = None
        self._br_at = 0.0
        self._br_error: str | None = None
        # Pudełko radiowe jako border router (radios.py); ma pierwszeństwo przed REST OTBR.
        self.box_provider: BoxProvider | None = None

    async def border_router(self) -> dict[str, Any] | None:
        if time.monotonic() - self._br_at < OTBR_CACHE_SEC:
            return self._br
        self._br_at = time.monotonic()
        if self.box_provider is not None:
            try:
                box = await self.box_provider(0.0)  # pamięć podręczna jest tutaj (OTBR_CACHE_SEC)
            except Exception as err:  # pudełko nie może zatrzymać mapy
                log.info("mapa Thread: diagnostyka pudełka niedostępna (%s)", err)
                box = None
            if box is not None:
                detail = " · ".join(p for p in ("pudełko radiowe", box.get("chip"), box.get("fw")) if p)
                self._br = parse_box_diagnostics(box.get("diagnostics"), str(box.get("name") or ""), detail)
                self._br_error = None if self._br else "nieznany format diagnostyki pudełka"
                if self._br is not None:
                    return self._br
        if not self.otbr_url:
            self._br = None
            return None
        import aiohttp

        try:
            timeout = aiohttp.ClientTimeout(total=OTBR_TIMEOUT_SEC)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(f"{self.otbr_url}/node", headers={"Accept": "application/json"}) as response:
                    response.raise_for_status()
                    self._br = parse_otbr_node(await response.json(content_type=None))
                    self._br_error = None if self._br else "nieznany format odpowiedzi"
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            if self._br_error is None:
                log.info("mapa Thread: REST border routera niedostępny (%s) - mapa bez niego", err or type(err).__name__)
            self._br, self._br_error = None, str(err) or type(err).__name__
        return self._br

    @property
    def border_router_error(self) -> str | None:
        return self._br_error

    async def refresh(self, client: Any, nodes: dict[int, dict[str, Any]]) -> dict[str, Any]:
        """Odczytuje tablice sąsiadów i tras z urządzeń zasilanych z sieci; wspólne dla równoczesnych żądań."""
        if self._refresh_task is not None and not self._refresh_task.done():
            return await asyncio.shield(self._refresh_task)
        if self.refreshed_at is not None and time.time() - self.refreshed_at < REFRESH_MIN_GAP_SEC and self.last_refresh:
            return self.last_refresh
        self._br_at = 0.0  # border router też od nowa
        self._refresh_task = asyncio.create_task(self._refresh(client, nodes))
        return await asyncio.shield(self._refresh_task)

    async def _refresh(self, client: Any, nodes: dict[int, dict[str, Any]]) -> dict[str, Any]:
        started = time.monotonic()
        targets, skipped = [], 0
        for node_id, node in nodes.items():
            attrs = node.get("attributes") or {}
            if not node.get("available") or not is_thread(attrs):
                continue
            if ROLES.get(_int(attrs.get(ROLE_ATTRIBUTE)) or 0) == "sleepy_end_device":
                skipped += 1  # urządzenie na baterii odpowiada rzadko; jego rodzic i tak je zna
                continue
            paths = [p for p in REFRESH_PATHS if p in attrs]
            if paths:
                targets.append((node_id, paths))
        semaphore = asyncio.Semaphore(REFRESH_CONCURRENCY)
        done, failed = 0, 0

        async def read(node_id: int, paths: list[str]) -> None:
            nonlocal done, failed
            async with semaphore:
                try:
                    result = await client.command(
                        "read_attribute", node_id=node_id, attribute_path=paths, timeout=REFRESH_NODE_TIMEOUT_SEC
                    )
                except Exception as err:  # jedno urządzenie nie może zatrzymać mapy
                    log.debug("mapa Thread: węzeł %d: %s", node_id, err)
                    failed += 1
                    return
                node = nodes.get(node_id)
                if isinstance(result, dict) and node is not None:
                    node["attributes"].update({str(k): v for k, v in result.items() if str(k) in paths})
                    done += 1
                else:
                    failed += 1

        tasks = [asyncio.create_task(read(node_id, paths)) for node_id, paths in targets]
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=REFRESH_TOTAL_SEC)
            for task in pending:
                task.cancel()
            failed += len(pending)
        await self.border_router()
        self.refreshed_at = time.time()
        self.last_refresh = {
            "read": done,
            "failed": failed,
            "skipped_sleepy": skipped,
            "duration_s": round(time.monotonic() - started, 1),
            "at": self.refreshed_at,
        }
        log.info(
            "mapa Thread: odczytano %d urządzeń, bez odpowiedzi %d, pominięto na baterii %d (%.1f s)",
            done, failed, skipped, self.last_refresh["duration_s"],
        )
        return self.last_refresh

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Czy host ma trasę do sieci Thread za pudełkiem radiowym.

Pudełko (router graniczny Thread w sieci Wi-Fi) ogłasza w sieci lokalnej komunikaty Router
Advertisement z opcją trasy (Route Information Option, RFC 4191) do prefiksu OMR sieci Thread.
Kontroler Matter dociera do urządzeń Thread tylko wtedy, gdy host przyjmie tę opcję i zainstaluje
trasę do prefiksu OMR przez adres link-local pudełka. Bez trasy pakiety idą bramą domyślną (jeśli
jest) albo nigdzie - urządzenia są wtedy „niedostępne”, choć pudełko działa.

Łącznik działa w sieci hosta (`network_mode: host`), więc `/proc/net/ipv6_route` i
`/proc/sys/net/ipv6/conf/*` w kontenerze pokazują tablicę tras i ustawienia hosta. Odczyt nie
wymaga uprawnień ani netlinka. Wynik to opis dla panelu z konkretną poprawką.
"""

from __future__ import annotations

import dataclasses
import ipaddress
from pathlib import Path
from typing import Any

ROUTE_FILE = Path("/proc/net/ipv6_route")
SYSCTL_DIR = Path("/proc/sys/net/ipv6/conf")
RTF_GATEWAY = 0x0002
RTF_REJECT = 0x0200


@dataclasses.dataclass(frozen=True)
class Route:
    network: ipaddress.IPv6Network
    gateway: ipaddress.IPv6Address | None
    metric: int
    flags: int
    device: str

    @property
    def is_default(self) -> bool:
        return self.network.prefixlen == 0


def _address(text: str) -> ipaddress.IPv6Address:
    return ipaddress.IPv6Address(bytes.fromhex(text))


def parse_ipv6_route(text: str) -> list[Route]:
    """Wiersze `/proc/net/ipv6_route`: cel, długość, źródło, długość, brama, metryka, licznik
    odwołań, użycia, flagi, interfejs (wartości szesnastkowo). Trasy odrzucające i lokalne
    (`lo`) są pomijane."""
    routes = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 10:
            continue
        try:
            dest, plen = _address(parts[0]), int(parts[1], 16)
            gateway = _address(parts[4])
            metric, flags = int(parts[5], 16), int(parts[8], 16)
        except ValueError:
            continue
        device = parts[9]
        if device == "lo" or flags & RTF_REJECT:
            continue
        try:
            network = ipaddress.IPv6Network((dest, plen))
        except ValueError:
            continue
        routes.append(Route(network, gateway if flags & RTF_GATEWAY and int(gateway) else None, metric, flags, device))
    return routes


def best_route(routes: list[Route], prefix: ipaddress.IPv6Network) -> Route | None:
    """Trasa, którą jądro wybierze dla adresów z `prefix`: najdłuższy pasujący prefiks, potem metryka."""
    matching = [r for r in routes if prefix.subnet_of(r.network) or prefix == r.network]
    if not matching:
        return None
    return sorted(matching, key=lambda r: (-r.network.prefixlen, r.metric))[0]


def read_sysctl(interface: str, name: str, base: Path = SYSCTL_DIR) -> str | None:
    try:
        return (base / interface / name).read_text(encoding="ascii").strip()
    except OSError:
        return None


# Poprawki według źródeł (NetworkManager: src/core/ndisc/nm-lndp-ndisc.c i nm-device.c; systemd-networkd:
# networkd-ndisc.c; jądro: net/ipv6/ndisc.c i ip-sysctl.rst). NetworkManager i systemd-networkd same
# obsługują RA (ustawiają w jądrze accept_ra=0) i instalują trasy z opcji RIO także z RA routera, który
# nie jest bramą domyślną (czas życia routera 0). Na sprzęcie niesprawdzone.
FIX_NM = (
    "NetworkManager (np. Raspberry Pi OS): sudo nmcli connection modify <połączenie> ipv6.method auto "
    "ipv6.ignore-auto-routes no && sudo nmcli connection up <połączenie> (wymaga NetworkManagera 1.42 lub nowszego)"
)
FIX_NETWORKD = (
    "systemd-networkd: w pliku .network interfejsu [Network] IPv6AcceptRA=yes "
    "(i bez UseRoutePrefix=no w [IPv6AcceptRA]), potem sudo networkctl reload"
)
FIX_KERNEL = (
    "Sam kernel (bez NetworkManagera i networkd, także w kontenerze LXC): net.ipv6.conf.<interfejs>.accept_ra = 2 "
    "i net.ipv6.conf.<interfejs>.accept_ra_rt_info_max_plen = 64 w /etc/sysctl.d/, potem sudo sysctl --system "
    "(robi to sudo ./host/setup-host.sh <interfejs>)"
)


def diagnose(
    omr_prefix: str | None,
    interface: str | None = None,
    route_text: str | None = None,
    sysctl_base: Path = SYSCTL_DIR,
) -> dict[str, Any]:
    """Ocena trasy do prefiksu OMR pudełka. `level`: ok / warn / bad / unknown."""
    result: dict[str, Any] = {"level": "unknown", "omr_prefix": omr_prefix or None, "interface": interface or None,
                              "route": None, "sysctl": {}, "message": "", "fix": []}
    if interface:
        result["sysctl"] = {
            name: read_sysctl(interface, name, sysctl_base)
            for name in ("accept_ra", "accept_ra_rt_info_max_plen", "forwarding")
        }
    if not omr_prefix:
        result["message"] = "Pudełko nie podało jeszcze prefiksu OMR (sieć Thread nie działa albo router graniczny dopiero startuje)."
        return result
    try:
        prefix = ipaddress.IPv6Network(omr_prefix, strict=False)
    except ValueError:
        result["message"] = f"Nieczytelny prefiks OMR: {omr_prefix}"
        return result
    if route_text is None:
        try:
            route_text = ROUTE_FILE.read_text(encoding="ascii")
        except OSError as err:
            result["message"] = f"Nie można odczytać tablicy tras IPv6 ({err.strerror or err})."
            return result
    route = best_route(parse_ipv6_route(route_text), prefix)
    if route is not None:
        result["route"] = {
            "network": str(route.network),
            "gateway": str(route.gateway) if route.gateway else None,
            "device": route.device,
            "metric": route.metric,
        }
    ra = result["sysctl"].get("accept_ra")
    plen = result["sysctl"].get("accept_ra_rt_info_max_plen")
    if ra == "0":
        # Jądro nie przetwarza RA - robi to program w przestrzeni użytkownika (NetworkManager albo
        # systemd-networkd) i to on musi przyjąć opcję trasy. Bez nich RA nikt nie obsługuje.
        fixes = [FIX_NM, FIX_NETWORKD, FIX_KERNEL]
    elif plen is not None and plen.isdigit() and int(plen) < prefix.prefixlen:
        fixes = [FIX_KERNEL]  # jądro obsługuje RA, ale odrzuca opcje trasy dłuższe niż accept_ra_rt_info_max_plen
    else:
        fixes = [FIX_KERNEL, FIX_NM, FIX_NETWORKD]
    if route is not None and not route.is_default and route.gateway is not None and route.gateway.is_link_local:
        if interface and route.device != interface:
            result["level"] = "warn"
            result["message"] = (
                f"Trasa do sieci Thread ({route.network}) prowadzi przez interfejs {route.device}, "
                f"a kontroler Matter używa {interface}. Zwykle działa, jeśli oba są w tej samej sieci."
            )
        else:
            result["level"] = "ok"
            result["message"] = f"Host ma trasę do sieci Thread {route.network} przez {route.gateway} ({route.device})."
        return result
    if route is not None and not route.is_default:
        result["level"] = "warn"
        result["message"] = (
            f"Host ma trasę {route.network} przez {route.device}, ale nie przez adres link-local routera "
            "granicznego - sprawdź, czy to trasa ogłoszona przez pudełko."
        )
        return result
    result["level"] = "bad"
    via = (
        f" Pakiety do sieci Thread pójdą bramą domyślną ({route.gateway}), która najpewniej jej nie zna."
        if route is not None and route.gateway is not None else ""
    )
    result["message"] = (
        f"Host nie ma trasy do sieci Thread {prefix} za pudełkiem.{via} Kontroler Matter nie dotrze do "
        "urządzeń Thread. Host musi przyjmować z komunikatów Router Advertisement opcję trasy (RIO)."
    )
    result["fix"] = fixes
    return result

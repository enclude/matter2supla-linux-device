#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Jednorazowe przygotowanie hosta pod OTBR. Odpowiada skryptowi `setup-host`
# z openthread/ot-br-posix (etc/docker/border-router): przyjmowanie RA mimo włączonego
# forwardingu oraz forwarding IPv6/IPv4.
# Z opcją --box (radiem Thread jest pudełko w sieci, bez otbr): tylko przyjmowanie RA z opcją trasy
# do sieci Thread (RIO), bez forwardingu - host jest wtedy zwykłym klientem w sieci lokalnej.
# W LXC z profilem systemd-networkd generowanym przez PVE włączamy też RIO po restarcie.
# Użycie: sudo ./host/setup-host.sh [--box] <interfejs-LAN>     (np. eth0)
set -euo pipefail

BOX=0
if [ "${1:-}" = --box ]; then BOX=1; shift; fi
IF="${1:?podaj interfejs LAN, np. eth0 (ip -br link)}"
[[ "$IF" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}$ ]] || { echo "Nieprawidłowy interfejs LAN" >&2; exit 1; }
[ -d "/proc/sys/net/ipv6/conf/${IF}" ] || { echo "Brak interfejsu ${IF} lub IPv6 wyłączone" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }

# Panel uruchamia aktualizację z UMask=0077. networkd odczytuje plik jako systemd-network.
umask 022
# W nazwie VLAN kropka należy do nazwy interfejsu (sysctl zamienia ukośnik na kropkę).
KEY="net.ipv6.conf.${IF//./\/}"
PROFILE="/etc/systemd/network/$IF.network"
PCT_RA=0
if [ "$BOX" = 1 ] && [ -f "$PROFILE" ] && [ "$(systemd-detect-virt --container 2>/dev/null || true)" = lxc ] &&
   LC_ALL=C networkctl status --no-pager "$IF" 2>/dev/null | grep -F "Network File: $PROFILE" >/dev/null &&
   grep -Eiq '^[[:space:]]*IPv6AcceptRA[[:space:]]*=[[:space:]]*(no|false|0|off)[[:space:]]*$' "$PROFILE"; then
  # PVE odtwarza profil przy starcie kontenera. Zostaw plik bazowy, dodaj ustawienia dla jego interfejsu.
  # Bez restartu i przeładowania sieci: teraz trasę przyjmie jądro, po restarcie zrobi to networkd.
  PCT_RA=1
  mkdir -p "$PROFILE.d"
  cat > "$PROFILE.d/90-matter2supla-thread.conf" <<CONF
[Network]
IPv6AcceptRA=yes

[IPv6AcceptRA]
UseRoutePrefix=yes
UseGateway=no
UseDNS=no
UseDomains=no
DHCPv6Client=no
CONF
  echo "Włączono przyjmowanie tras Thread po restarcie w $PROFILE.d/90-matter2supla-thread.conf."
fi

# W kontenerze część ustawień globalnych jest tylko do odczytu. Wczytaj jedynie plik bramki.
CONF=/etc/sysctl.d/60-otbr.conf
{
  if [ "$PCT_RA" = 1 ]; then echo "$KEY.accept_ra_defrtr = 0"; fi
  echo "$KEY.accept_ra_rt_info_max_plen = 64"
  echo "$KEY.accept_ra = 2"
  if [ "$BOX" = 0 ]; then
    echo "net.ipv6.conf.all.forwarding = 1"
    echo "net.ipv4.ip_forward = 1"
  fi
} > "$CONF"
sysctl -p "$CONF"
if [ "$BOX" = 0 ] && [ ! -c /dev/net/tun ]; then
  echo "UWAGA: brak /dev/net/tun (modprobe tun)" >&2
fi

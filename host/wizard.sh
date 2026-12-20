#!/bin/bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# shellcheck disable=SC2154   # pola BOX_*, PROBE_* ustawia m2s_kv (printf -v) z wyniku host/lib-radio-box.py
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Kreator instalacji bramki: pyta (po polsku, z wykrytymi wartościami domyślnymi), pokazuje podsumowanie
# i dopiero po potwierdzeniu instaluje - przez host/install.sh (ten sam silnik co instalacja bez pytań).
# Po wyborze radia USB kreator może przygotować wgranie firmware. Pudełko radiowe podłączone kablem
# USB dostaje Wi-Fi z konsoli, a potem jest przejmowane przez bramkę
# z odciskiem certyfikatu odczytanym kablem. Ponowne uruchomienie jest bezpieczne: .env, dane, parowania
# i sieć Thread zostają, zmieniają się tylko wybrane ustawienia.
#
# Użycie: sudo ./host/wizard.sh [opcje]           (zwykle przez ./install.sh z katalogu głównego repozytorium)
#         sudo ./host/wizard.sh --web            (kreator WWW przy pierwszej instalacji)
#   --yes                  bez pytań i bez wgrywania firmware: opcje, wartości wykryte i domyślne
#   --selected-ports-only z --yes: sprawdź tylko podane porty USB, bez automatycznego wyboru
#   --iface=NAZWA          interfejs LAN (domyślnie ten z trasy domyślnej)
#   --panel=lan|local      panel w sieci lokalnej (domyślnie) albo tylko na tym urządzeniu
#   --password=generate|keep  hasło panelu: wylosuj (domyślnie w nowej instalacji) albo zostaw obecne;
#                          własne hasło: --secrets-stdin z wierszem M2S_WEB_PASSWORD=...
#   --import-esp=on|off    zaplanuj import kopii Matter2Supla ESP po pierwszej instalacji (domyślnie off)
#   --import-zigbee=none|z2m|z2s  zaplanuj import sieci Zigbee po pierwszej instalacji (domyślnie none)
#   --thread=box|usb|none  radio Thread: pudełko w sieci Wi-Fi, dongle USB z ot_rcp, na razie bez radia
#   --thread-port=PORT     port dongla Thread (np. /dev/ttyUSB0 albo /dev/serial/by-id/...)
#   --box-port=PORT        port pudełka radiowego podłączonego kablem (domyślnie: wykryte)
#   --box-wifi=ask|matter|keep|skip  Wi-Fi pudełka: nowe dane, sieć urządzeń Matter over Wi-Fi, bez zmian, pomiń
#   --box-thread=new|move|none  sieć Thread na pudełku: nowa, przeniesiona z dongla USB, bez zmian
#   --no-adopt             nie przejmuj pudełka automatycznie (tylko Wi-Fi; przejęcie w panelu)
#   --zigbee=none|ncp|ncp-usb|usb|esp  Zigbee: bez, pudełko Zigbee z koordynatorem w Wi-Fi, ta sama płytka
#                          przy USB, dongle USB, płytka ESP z ot_rcp przy USB
#   --zigbee-port=PORT     port dongla, płytki ESP lub pudełka Zigbee przy kablu
#   --zigbee-radio=znp|ezsp  rodzaj dongla Zigbee (domyślnie z nazwy produktu)
#   --bluetooth=phone|host|none  parowanie: telefon, adapter tego komputera, bez Bluetootha
#   --backup=GG:MM|off     godzina codziennej kopii zapasowej (domyślnie 03:30)
#   --host-maintenance=on|off  import .m2s, odtwarzanie i stan początkowy z panelu (domyślnie off)
#   --panel-update=on|off  przycisk „Aktualizuj” w panelu (domyślnie: on w nowej instalacji, w istniejącej bez zmian)
#   --update-check=on|off  informacja o nowych wydaniach w panelu (domyślnie on)
#   --channel-deletion=auto|on|off  usuwanie kanałów w SUPLA Cloud (domyślnie auto)
#   --secrets-stdin        sekrety ze standardowego wejścia, wiersze KLUCZ=wartość: M2S_WEB_PASSWORD,
#                          SUPLA_SERVER, SUPLA_MAIL, BOX_WIFI_SSID, BOX_WIFI_PASSWORD (nie w argumentach procesu)
#   --log=PLIK             dziennik (domyślnie /var/log/matter2supla-install.log, bez haseł i e-maila)
# Kody wyjścia: 0 gotowe, 1 błąd w kroku instalacji (komunikat podaje krok i sposób ponowienia), 2 złe opcje,
# 3 brak terminala bez --yes albo system nieobsługiwany, 4 przerwane przez użytkownika.
set -euo pipefail
umask 022

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-radio-box.sh
. host/lib-radio-box.sh
# shellcheck source=host/lib-usb-flash.sh
. host/lib-usb-flash.sh
m2s_require_safe_layout
if [ "${1:-}" = --web ] && [ "$#" = 1 ]; then
  [ ! -e .env ] && [ ! -L .env ] || { echo "Kreator WWW jest dostępny tylko przy pierwszej instalacji." >&2; exit 2; }
  if ! { : </dev/tty; } 2>/dev/null; then
    echo "Kreator WWW wymaga aktywnego terminala. Kod dostępu wyświetla tylko w terminalu." >&2
    exit 3
  fi
  m2s_host_lock || exit 1
  export M2S_HOST_LOCK_FD
  exec python3 -I -S "$DIR/host/web-installer.py"
fi

SYSFS="${M2S_SYSFS:-/sys}"
PROCFS="${M2S_PROC:-/proc}"
DOCS="https://enclude.github.io/matter2supla-linux-device"
FLASHER="https://matter2supla.zjawa.tech"

# --- opcje -----------------------------------------------------------------------------------------------
YES=0; SECRETS=0; ADOPT=1; LOG="/var/log/matter2supla-install.log"
SELECTED_PORTS_ONLY=0; IMPORT_ESP=""; IMPORT_ZIGBEE=""
IFACE=""; PANEL=""; PASSWORD_MODE=""; THREAD=""; THREAD_PORT=""; BOX_PORT=""; BOX_WIFI=""; BOX_THREAD=""
ZIGBEE=""; ZIGBEE_PORT=""; ZIGBEE_RADIO=""; BLUETOOTH=""; BACKUP=""; MAINTENANCE=""; PANEL_UPDATE=""; UPDATE_CHECK=""; DELETION=""
usage() { sed -n '/^# Użycie/,/^# Kody wyjścia/p' "$0" | sed 's/^# \{0,1\}//'; }
bad() { echo "Zła opcja: $(printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9=:/._-' '?') (lista: --help)" >&2; exit 2; }
for arg in "$@"; do
  value="${arg#*=}"
  case "$arg" in
    --yes|-y) YES=1 ;;
    --selected-ports-only) SELECTED_PORTS_ONLY=1 ;;
    --secrets-stdin) SECRETS=1 ;;
    --no-adopt) ADOPT=0 ;;
    -h|--help) usage; exit 0 ;;
    --iface=*) [[ "$value" =~ ^[A-Za-z0-9._@-]{1,15}$ ]] || bad "$arg"; IFACE="$value" ;;
    --panel=lan|--panel=local) PANEL="$value" ;;
    --password=generate|--password=keep) PASSWORD_MODE="$value" ;;
    --import-esp=on|--import-esp=off) IMPORT_ESP="$value" ;;
    --import-zigbee=none|--import-zigbee=z2m|--import-zigbee=z2s) IMPORT_ZIGBEE="$value" ;;
    --thread=box|--thread=usb|--thread=none) THREAD="$value" ;;
    --thread-port=/*|--box-port=/*|--zigbee-port=/*)
      [[ "$value" =~ ^/[A-Za-z0-9._:/+@=-]+$ && "$value" != *..* ]] || bad "$arg"
      case "$arg" in --thread-port=*) THREAD_PORT="$value" ;; --box-port=*) BOX_PORT="$value" ;; *) ZIGBEE_PORT="$value" ;; esac ;;
    --box-wifi=ask|--box-wifi=matter|--box-wifi=keep|--box-wifi=skip) BOX_WIFI="$value" ;;
    --box-thread=new|--box-thread=move|--box-thread=none) BOX_THREAD="$value" ;;
    --zigbee=none|--zigbee=usb|--zigbee=esp|--zigbee=box|--zigbee=ncp|--zigbee=ncp-usb) ZIGBEE="$value" ;;
    --zigbee-radio=znp|--zigbee-radio=ezsp) ZIGBEE_RADIO="$value" ;;
    --bluetooth=phone|--bluetooth=host|--bluetooth=none) BLUETOOTH="$value" ;;
    --backup=off) BACKUP=off ;;
    --backup=*) [[ "$value" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || bad "$arg"; BACKUP="$value" ;;
    --host-maintenance=on|--host-maintenance=off) MAINTENANCE="$value" ;;
    --panel-update=on|--panel-update=off) PANEL_UPDATE="$value" ;;
    --update-check=on|--update-check=off) UPDATE_CHECK="$value" ;;
    --channel-deletion=auto|--channel-deletion=on|--channel-deletion=off) DELETION="$value" ;;
    --log=/*) [[ "$value" =~ ^/[A-Za-z0-9._/-]+$ ]] || bad "$arg"; LOG="$value" ;;
    *) bad "$arg" ;;
  esac
done
[ "$SELECTED_PORTS_ONLY" = 0 ] || [ "$YES" = 1 ] || bad --selected-ports-only

PW=""; PW2=""; SUPLA_SERVER=""; SUPLA_MAIL=""; WIFI_SSID=""; WIFI_PASS=""; WIFI_PASS2=""
if [ "$SECRETS" = 1 ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      M2S_WEB_PASSWORD=*) PW="${line#*=}"; PASSWORD_MODE=own ;;
      SUPLA_SERVER=*) SUPLA_SERVER="${line#*=}" ;;
      SUPLA_MAIL=*) SUPLA_MAIL="${line#*=}" ;;
      BOX_WIFI_SSID=*) WIFI_SSID="${line#*=}" ;;
      BOX_WIFI_PASSWORD=*) WIFI_PASS="${line#*=}" ;;
      ''|'#'*) ;;
      *) echo "--secrets-stdin: nieznany klucz $(printf '%s' "${line%%=*}" | LC_ALL=C tr -c 'A-Za-z0-9_' '?')" >&2; exit 2 ;;
    esac
  done
  [ -z "$WIFI_SSID" ] || [ -n "$BOX_WIFI" ] || BOX_WIFI=ask
fi
exec </dev/null   # pytania czyta wyłącznie z terminala (także przy `curl ... | sudo bash`)

# --- terminal ----------------------------------------------------------------------------------------------
TTY=0
if [ "$YES" = 0 ]; then
  if { exec 3<>/dev/tty; } 2>/dev/null; then
    TTY=1
  else
    echo "Kreator zadaje pytania w terminalu, a tu go nie ma (np. uruchomienie z crona albo przez ssh bez -t)." >&2
    echo "Uruchom w terminalu albo bez pytań: dodaj --yes i wybierz opcje (lista: sudo ./host/wizard.sh --help)." >&2
    exit 3
  fi
fi
out() { if [ "$TTY" = 1 ]; then printf '%s\n' "$*" >&3; fi; }   # tylko na terminal - nie do dziennika

ask() {   # ask ZMIENNA "pytanie" "domyślna"
  local __reply
  printf '%s%s: ' "$2" "${3:+ [$3]}" >&3
  IFS= read -r __reply <&3 || { echo >&3; echo "Przerwano." >&2; exit 4; }
  printf -v "$1" '%s' "${__reply:-$3}"
}
ask_secret() {   # ask_secret ZMIENNA "pytanie": bez echa, nie trafia do dziennika ani historii powłoki
  local __reply
  printf '%s: ' "$2" >&3
  IFS= read -rs __reply <&3 || { echo >&3; echo "Przerwano." >&2; exit 4; }
  printf '\n' >&3
  printf -v "$1" '%s' "$__reply"
}
# Wartości trafiają do .env bez cudzysłowów: bez spacji, cudzysłowów, znaków sterujących i $ # \ `.
ENV_UNSAFE='[[:space:][:cntrl:]"'"'"'$#`\\]'
env_value_ok() { ! [[ "$1" =~ $ENV_UNSAFE ]]; }
yesno() {   # yesno "pytanie" t|n - kod 0 dla „tak”
  local answer hint="t/N"
  [ "$2" = t ] && hint="T/n"
  while :; do
    ask answer "$1 ($hint)" ""
    case "${answer:-$2}" in t|T|tak|TAK|y|Y|yes) return 0 ;; n|N|nie|NIE|no) return 1 ;; esac
  done
}
choose() {   # choose ZMIENNA "pytanie" domyślny-klucz klucz1 "opis1" klucz2 "opis2" ...
  local var="$1" question="$2" default="$3" i=1 n answer key
  shift 3
  local -a keys=()
  out "$question"
  while [ $# -ge 2 ]; do
    keys+=("$1")
    out "  $i) $2$([ "$1" = "$default" ] && echo "  <- domyślnie")"
    i=$((i + 1)); shift 2
  done
  while :; do
    ask answer "Wybór (numer, Enter = domyślny)" ""
    if [ -z "$answer" ]; then printf -v "$var" '%s' "$default"; return; fi
    if [[ "$answer" =~ ^[0-9]+$ ]] && [ "$answer" -ge 1 ] && [ "$answer" -le "${#keys[@]}" ]; then
      n=$((10#$answer - 1)); key="${keys[$n]}"; printf -v "$var" '%s' "$key"; return
    fi
    out "Wpisz numer od 1 do ${#keys[@]}."
  done
}
section() { out ""; out "== $*"; }

# --- dziennik (bez haseł i e-maila: te nigdy nie idą na standardowe wyjście) ---------------------------------
LOG_DIR="$(dirname -- "$LOG")"
if [ -d "$LOG_DIR" ] && [ ! -L "$LOG" ] && touch "$LOG" 2>/dev/null; then
  chmod 600 "$LOG"
  exec > >(tee -a "$LOG") 2>&1
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') kreator instalacji (wersja plików: $(git -c safe.directory="$DIR" -c core.fsmonitor= -c core.hooksPath=/dev/null -C "$DIR" describe --tags --always 2>/dev/null || echo ?))"
else
  LOG=""
fi

# --- stan obecny ---------------------------------------------------------------------------------------
EXISTING=0
[ -f .env ] && EXISTING=1
env_now() { m2s_env_get "$1" 2>/dev/null || true; }
CUR_MODE=""; CUR_COMPOSE=""; CUR_HOST=""; CUR_ZIGBEE=none; CUR_BLUETOOTH=none
if [ "$EXISTING" = 1 ]; then
  CUR_MODE="$(thread_mode)"
  CUR_COMPOSE="$(env_now COMPOSE_FILE)"
  CUR_HOST="$(m2s_bridge_read config/devices.yaml 2>/dev/null | sed -n '/^web:/,/^[a-z]/ s/^  host: *//p' | head -1 | tr -d "\"' " || true)"
  case "$CUR_COMPOSE" in
    *zigbee-ncp-usb*) CUR_ZIGBEE=ncp-usb ;; *zigbee-ncp*) CUR_ZIGBEE=ncp ;;
    *zigbee-usb*) CUR_ZIGBEE=usb ;; *zigbee-esp*) CUR_ZIGBEE=esp ;; *zigbee-box*) CUR_ZIGBEE=box ;;
  esac
  case "$CUR_COMPOSE" in
    *ble-proxy*) CUR_BLUETOOTH=phone ;; *bluetooth.yml*) CUR_BLUETOOTH=host ;;
  esac
fi

# --- wykrywanie ------------------------------------------------------------------------------------------
out "Matter2Supla - kreator instalacji. Do potwierdzenia na końcu niczego nie zmieniam."
[ "$EXISTING" = 1 ] && out "Wykryto istniejącą instalację w $DIR: dane, parowania i sieć Thread zostają; obecne ustawienia są domyślnymi odpowiedziami."

net_candidates() {
  local path name
  for path in "$SYSFS"/class/net/*; do
    name="${path##*/}"
    case "$name" in lo|docker*|br-*|veth*|wpan*|virbr*|tun*|tap*|wg*|zt*|tailscale*|"*") continue ;; esac
    echo "$name"
  done
}
iface_note() {
  local name="$1" note="" addr
  addr="$(ip -o -4 addr show dev "$name" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1 || true)"
  [ -n "$addr" ] && note="$addr" || note="bez adresu IPv4"
  [ -d "$SYSFS/class/net/$name/wireless" ] && note="$note, Wi-Fi"
  if [ ! -d "$PROCFS/sys/net/ipv6/conf/$name" ] || [ "$(cat "$PROCFS/sys/net/ipv6/conf/$name/disable_ipv6" 2>/dev/null || echo 0)" = 1 ]; then
    note="$note, IPv6 wyłączone"
  fi
  printf '%s' "$note"
}

DEFAULT_IFACE="$(env_now INFRA_IF)"
[ -n "$DEFAULT_IFACE" ] || DEFAULT_IFACE="$(ip -o route show default 2>/dev/null | awk '{print $5; exit}' || true)"
mapfile -t IFACES < <(net_candidates)
[ -n "$DEFAULT_IFACE" ] || DEFAULT_IFACE="${IFACES[0]:-}"

section "1. Sieć lokalna"
if [ -z "$IFACE" ] && [ "$TTY" = 1 ]; then
  out "Interfejsy:"
  for name in "${IFACES[@]}"; do out "  $name ($(iface_note "$name"))"; done
  while :; do
    ask IFACE "Interfejs, którym ten komputer jest w sieci lokalnej" "$DEFAULT_IFACE"
    [ -d "$SYSFS/class/net/$IFACE" ] && break
    out "Nie ma interfejsu „$IFACE”."
  done
fi
IFACE="${IFACE:-$DEFAULT_IFACE}"
[ -n "$IFACE" ] && [ -d "$SYSFS/class/net/$IFACE" ] || { echo "Nie znaleziono interfejsu LAN - podaj --iface=NAZWA (ip -br link)." >&2; exit 2; }
NOTE="$(iface_note "$IFACE")"
ADDRESS="$(ip -o -4 addr show dev "$IFACE" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1 || true)"
case "$NOTE" in *"IPv6 wyłączone"*)
  echo "UWAGA: IPv6 na $IFACE jest wyłączone - Matter go wymaga (włącz IPv6 w systemie, potem uruchom kreator ponownie)." >&2 ;;
esac
case "$NOTE" in *Wi-Fi*)
  out "Uwaga: $IFACE to Wi-Fi. Działa, ale kabel jest pewniejszy (multicast i mDNS), a dwa interfejsy w tej samej"
  out "podsieci (kabel i Wi-Fi) utrudniają routing do sieci Thread." ;;
esac

section "2. Panel WWW"
if [ "$EXISTING" = 1 ] && [ -z "$PANEL" ]; then
  case "${CUR_HOST:-127.0.0.1}" in 127.0.0.1|::1|localhost) PANEL=local ;; *) PANEL=lan ;; esac
  out "Panel: $([ "$PANEL" = lan ] && echo "w sieci lokalnej" || echo "tylko na tym urządzeniu") (bez zmian; zmiana: dokumentacja, Panel WWW -> Dostęp)."
elif [ -z "$PANEL" ] && [ "$TTY" = 1 ]; then
  choose PANEL "Gdzie ma być dostępny panel?" lan \
    lan "w sieci lokalnej: https://${ADDRESS:-<adres>}:8099 (potrzebne m.in. do parowania przez telefon)" \
    local "tylko na tym urządzeniu: http://127.0.0.1:8099 (z innego komputera przez tunel SSH)"
fi
PANEL="${PANEL:-lan}"
HAS_PASSWORD=0; PANEL_SET_PASSWORD=0
[ -n "$(env_now M2S_WEB_PASSWORD)" ] && HAS_PASSWORD=1
# Hasło ustawione w samym panelu (config/web-password.json, skrót) - kreator go nie zna, zapyta przy przejęciu pudełka.
if [ "$HAS_PASSWORD" = 0 ] && [ "$EXISTING" = 1 ] && m2s_bridge_exists config/web-password.json; then
  HAS_PASSWORD=1; PANEL_SET_PASSWORD=1
fi
if [ -z "$PASSWORD_MODE" ]; then
  PASSWORD_MODE=generate
  [ "$HAS_PASSWORD" = 1 ] && PASSWORD_MODE=keep
  if [ "$TTY" = 1 ]; then
    if [ "$HAS_PASSWORD" = 1 ]; then
      choose PASSWORD_MODE "Hasło panelu jest już ustawione (.env)." keep keep "zostaw obecne" generate "wylosuj nowe" own "wpiszę własne"
    else
      choose PASSWORD_MODE "Hasło panelu:" generate generate "wylosuj silne hasło (pokażę je raz, na końcu)" own "wpiszę własne"
    fi
  fi
fi
if [ "$PASSWORD_MODE" = keep ] && [ "$HAS_PASSWORD" = 0 ]; then PASSWORD_MODE=generate; fi
if [ "$PASSWORD_MODE" = own ] && [ -z "$PW" ]; then
  [ "$TTY" = 1 ] || { echo "Własne hasło panelu bez terminala: --secrets-stdin z wierszem M2S_WEB_PASSWORD=..." >&2; exit 2; }
  while :; do
    ask_secret PW "Hasło panelu (10-128 znaków, bez spacji, cudzysłowów i znaków \$ # \\ \`)"
    ask_secret PW2 "Powtórz hasło"
    if [ "$PW" != "$PW2" ]; then out "Hasła się różnią."; continue; fi
    if [ "${#PW}" -lt 10 ] || [ "${#PW}" -gt 128 ] || ! env_value_ok "$PW"; then out "Hasło nie spełnia warunków."; continue; fi
    break
  done
  unset PW2
fi
if [ "$PASSWORD_MODE" = generate ]; then
  PW="$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20)"
fi
SHOW_PASSWORD=0
[ "$PASSWORD_MODE" = generate ] && SHOW_PASSWORD=1

if [ "$EXISTING" = 0 ]; then
  if [ "$TTY" = 1 ]; then
    section "Import po instalacji"
    if [ -z "$IMPORT_ESP" ]; then
      if yesno "Czy przenosisz kopię z Matter2Supla ESP (.m2s)?" n; then IMPORT_ESP=on; else IMPORT_ESP=off; fi
    fi
    if [ -z "$IMPORT_ZIGBEE" ]; then
      choose IMPORT_ZIGBEE "Czy przenosisz sieć Zigbee?" none \
        none "bez importu" z2m "Zigbee2MQTT (Z2M)" z2s "Zigbee2Supla (Z2S)"
    fi
  fi
else
  IMPORT_ESP=off; IMPORT_ZIGBEE=none
fi
IMPORT_ESP="${IMPORT_ESP:-off}"
IMPORT_ZIGBEE="${IMPORT_ZIGBEE:-none}"
if [ "$IMPORT_ESP" = on ]; then
  BOX_THREAD=none
  SUPLA_SERVER=""; SUPLA_MAIL=""
fi
if [ "$IMPORT_ZIGBEE" = z2s ]; then
  [ -z "$ZIGBEE" ] || [ "$ZIGBEE" = ncp ] || { echo "Import Z2S wymaga --zigbee=ncp (pudełko Zigbee po Wi-Fi)." >&2; exit 2; }
  ZIGBEE=ncp
  out "Import Z2S wymaga pudełka Zigbee po Wi-Fi z firmware obsługującym import."
fi
if [ "$SELECTED_PORTS_ONLY" = 1 ]; then
  for selected_port in "$THREAD_PORT" "$BOX_PORT" "$ZIGBEE_PORT"; do
    [ -z "$selected_port" ] || [ -c "$selected_port" ] ||
      { echo "Wybrany port nie jest dostępnym urządzeniem szeregowym: $selected_port" >&2; exit 2; }
  done
fi

# --- radia ---------------------------------------------------------------------------------------------
section "3. Radio Thread"
SCANNED=0
declare -A CHECKED_PORTS=()
scan_radios() {
  local port requested
  local -a probe_ports=() other_ports=() selected_ports=()
  out "Szukam płytek i dongli USB..."
  if [ "$SELECTED_PORTS_ONLY" = 0 ] || [ -n "$THREAD_PORT$BOX_PORT$ZIGBEE_PORT" ]; then
    m2s_ports_scan
  fi
  CHECKED_PORTS=()
  if [ "$SELECTED_PORTS_ONLY" = 1 ]; then
    for port in "${M2S_PORTS[@]}"; do
      for requested in "$THREAD_PORT" "$BOX_PORT" "$ZIGBEE_PORT"; do
        if [[ -n "$requested" && "$requested" -ef "$port" ]]; then
          selected_ports+=("$port")
          break
        fi
      done
    done
    M2S_PORTS=("${selected_ports[@]}")
  fi
  for port in "${M2S_PORTS[@]}"; do
    [ "${M2S_PORT_KIND[$port]}" = esp ] && [ "${M2S_PORT_BUSY[$port]}" = 0 ] || continue
    if [ "$EXISTING" = 0 ] || [ "${1:-}" = probe ]; then
      probe_ports+=("$port")
      continue
    fi
    for requested in "$THREAD_PORT" "$BOX_PORT" "$ZIGBEE_PORT"; do
      if [[ -n "$requested" && "$requested" -ef "$port" ]]; then
        probe_ports+=("$port")
        continue 2
      fi
    done
    other_ports+=("$port")
  done
  if [ "$TTY" = 1 ] && [ "${#other_ports[@]}" -gt 0 ]; then
    out "Odpytanie wolnego portu może zresetować płytkę z mostkiem CH340."
    if yesno "Sprawdzić firmware pozostałych płytek USB?" n; then
      probe_ports+=("${other_ports[@]}")
    fi
  fi
  if [ "${#probe_ports[@]}" -gt 0 ]; then
    out "Sprawdzam odpowiedzi firmware na portach USB..."
    m2s_ports_probe "${probe_ports[@]}"
    for port in "${probe_ports[@]}"; do CHECKED_PORTS[$port]=1; done
  fi
  SCANNED=1
  if [ "${#M2S_PORTS[@]}" -eq 0 ]; then
    out "  (brak portów szeregowych USB)"
  else
    for port in "${M2S_PORTS[@]}"; do out "  $(m2s_port_label "$port")"; done
  fi
}
ports_with() {   # ports_with <firmware|rodzaj>: dostępne porty z danym firmware albo rodzajem USB
  local port
  for port in "${M2S_PORTS[@]}"; do
    [ "${M2S_PORT_BUSY[$port]}" = 0 ] || continue
    [ "${M2S_PORT_FW[$port]}" = "$1" ] || [ "${M2S_PORT_KIND[$port]}" = "$1" ] && echo "$port"
  done
  return 0
}
if command -v python3 >/dev/null 2>&1; then scan_radios; else out "(brak python3 - wykrywanie płytek po instalacji pakietów: uruchom kreator ponownie)"; fi
mapfile -t RCP_PORTS < <(ports_with ot_rcp)
mapfile -t THREAD_BOXES < <(ports_with thread-br)
mapfile -t ZIGBEE_BOXES < <(ports_with zigbee-ncp)
mapfile -t ZIGBEE_RCP_BOXES < <(ports_with zigbee-rcp)

if [ -z "$THREAD" ]; then
  if [ "$EXISTING" = 1 ]; then
    THREAD="$CUR_MODE"; [ "$THREAD" = unknown ] && THREAD=usb
  elif [ "${#RCP_PORTS[@]}" -gt 0 ] && [ "${#THREAD_BOXES[@]}" -eq 0 ]; then
    THREAD=usb
  else
    THREAD=box
  fi
  if [ "$TTY" = 1 ]; then
    [ "$EXISTING" = 1 ] && out "Ta instalacja używa: $([ "$CUR_MODE" = box ] && echo "pudełka radiowego w sieci" || echo "dongla USB z otbr")."
    choose THREAD "Skąd bramka ma radio Thread?" "$THREAD" \
      usb "dongle USB z firmware ot_rcp przy tym komputerze (sprawdzone najdłużej)" \
      box "pudełko radiowe w sieci Wi-Fi (ESP32-C6/C5 z firmware pudełka) - bez urządzeń USB przy serwerze, zalecane" \
      none "na razie bez radia Thread (tylko urządzenia Matter over Wi-Fi; radio można dodać później)"
  fi
fi
MOVE_TO_BOX=0
if [ "$EXISTING" = 1 ] && [ "$CUR_MODE" = box ] && [ "$THREAD" = usb ]; then
  echo "Powrót z pudełka do dongla USB: sudo ./host/use-radio-box.sh --usb (kreator tego nie robi)." >&2
  THREAD=box
fi
[ "$EXISTING" = 1 ] && [ "$CUR_MODE" != box ] && [ "$THREAD" = box ] && MOVE_TO_BOX=1
[ "$EXISTING" = 1 ] && [ "$THREAD" = none ] && THREAD="$CUR_MODE"

choose_port() {   # choose_port ZMIENNA "pytanie" port...: wybór portu z listy (domyślnie pierwszy)
  local var="$1" question="$2" port
  shift 2
  local -a args=()
  for port in "$@"; do args+=("$port" "$(m2s_port_label "$port")"); done
  if [ "$TTY" = 1 ] && [ $# -gt 1 ]; then
    choose "$var" "$question" "$1" "${args[@]}"
  else
    printf -v "$var" '%s' "${1:-}"
  fi
}

scanned_port() {
  local port
  for port in "${M2S_PORTS[@]}"; do
    if [[ "$1" -ef "$port" ]]; then return 0; fi
  done
  return 1
}

FLASH_PORTS=()
declare -A FLASH_KIND=() FLASH_DEVICE=() FLASH_ID=()
pick_esp_port() {   # zmienna wyboru, rodzaj firmware, pytanie, porty zarezerwowane przez inne radio
  local result="$1" kind="$2" question="$3" requested="${!1}" port selected="" other identity
  shift 3
  local -a compatible=() candidates=()
  printf -v "$result" '%s' ""
  [ "$SELECTED_PORTS_ONLY" = 0 ] || [ -n "$requested" ] || return 0
  for port in "${M2S_PORTS[@]}"; do
    if [[ -n "$requested" && ! "$requested" -ef "$port" ]]; then
      continue
    fi
    for other in "$@"; do
      if [[ -n "$other" && "$other" -ef "$port" ]]; then
        continue 2
      fi
    done
    [ "${M2S_PORT_KIND[$port]}" = esp ] || continue
    [ "${M2S_PORT_BUSY[$port]}" = 0 ] || continue
    if [ "${M2S_PORT_FW[$port]}" = "$kind" ]; then
      compatible+=("$port")
    elif [ "$TTY" = 1 ] && [ "${CHECKED_PORTS[$port]:-0}" = 1 ]; then
      if [ "$kind" != ot_rcp ] && [ "${M2S_PORT_USB[$port]}" = 303a:1001 ]; then
        out "  $port: natywne USB Espressif. Firmware $kind z wydania udostępnia konsolę na UART0."
        out "  Dla XIAO ESP32-C6 użyj zewnętrznego adaptera USB-UART podłączonego do UART0"
        out "  albo wgraj wariant z konsolą USB Serial/JTAG ręcznie, a potem wróć do kreatora."
        continue
      fi
      case "${M2S_PORT_FW[$port]}" in
        thread-br|zigbee-ncp|zigbee-rcp)
          if [ "${M2S_PORT_CLAIMED[$port]:-}" != 0 ] || [ "${M2S_PORT_NETWORK[$port]:-}" != 0 ]; then
            out "  $port: do zmiany firmware pudełko musi być zwolnione i bez zapisanej sieci."
            continue
          fi ;;
      esac
      candidates+=("$port")
    fi
  done
  if [ "${#compatible[@]}" -eq 0 ] && [ "${#candidates[@]}" -eq 0 ]; then return 0; fi
  choose_port selected "$question" "${compatible[@]}" "${candidates[@]}"
  if [ "${M2S_PORT_FW[$selected]}" = "$kind" ]; then
    printf -v "$result" '%s' "${requested:-$selected}"
    return 0
  fi
  out "  $(m2s_port_label "$selected")"
  out "Wgranie firmware skasuje całą pamięć radia. Przed zapisem sprawdzę, czy jest pusta."
  if yesno "Zaplanować wgranie $kind na $selected?" n; then
    if ! identity="$(m2s_radio usb-identity "$selected")"; then
      out "Pominięto wgrywanie. Nie udało się potwierdzić tożsamości portu $selected."
      return 0
    fi
    FLASH_PORTS+=("$selected")
    FLASH_KIND[$selected]="$kind"
    FLASH_DEVICE[$selected]="$(m2s_port_path "$selected")"
    FLASH_ID[$selected]="$identity"
    printf -v "$result" '%s' "$selected"
  fi
}

THREAD_DEVICE=""
if [ "$SELECTED_PORTS_ONLY" = 1 ] && [ "$THREAD" = usb ] && [ -z "$THREAD_PORT" ]; then
  echo "Radio Thread po USB wymaga jawnego --thread-port w trybie --selected-ports-only." >&2
  exit 2
fi
if [ "$THREAD" = usb ] && { [ "$EXISTING" = 0 ] || [ -n "$THREAD_PORT" ]; }; then
  if [ -z "$THREAD_PORT" ] || scanned_port "$THREAD_PORT"; then
    pick_esp_port THREAD_PORT ot_rcp "Który port to dongle Thread?" "$ZIGBEE_PORT"
    if [ -z "$THREAD_PORT" ]; then
      echo "Nie widzę dongla Thread (płytki ESP z ot_rcp). Podłącz go i uruchom kreator ponownie, wgraj firmware" >&2
      echo "ze strony $FLASHER („Radio Thread po USB”) albo wybierz pudełko radiowe (--thread=box)." >&2
      exit 2
    fi
  fi
  THREAD_DEVICE="$(m2s_port_path "$THREAD_PORT")"
fi

# Pudełka przy kablu: Wi-Fi z konsoli i przejęcie. Pudełko Thread przy wyborze pudełka, pudełko Zigbee - niżej.
BOX_THREAD_PORT=""
if [ "$THREAD" = box ]; then
  BOX_THREAD_PORT="$BOX_PORT"
  if [ -z "$BOX_PORT" ] || scanned_port "$BOX_PORT"; then
    pick_esp_port BOX_THREAD_PORT thread-br "Które pudełko Thread ustawić?" "$ZIGBEE_PORT"
  fi
  if [ "$SELECTED_PORTS_ONLY" = 1 ] && [ -n "$BOX_PORT" ] && [ -z "$BOX_THREAD_PORT" ]; then
    echo "Wybrany port $BOX_PORT jest zajęty lub nie odpowiada na nim pudełko Thread." >&2
    exit 2
  fi
  if [ -z "$BOX_THREAD_PORT" ] && [ "$TTY" = 1 ] && [ "$SCANNED" = 1 ] && [ "$EXISTING" = 0 ]; then
    out "Pudełko Thread przy kablu USB nie zostało znalezione. Jeśli masz płytkę z firmware pudełka ($FLASHER,"
    out "„Pudełko radiowe Thread”), podłącz ją teraz kablem do tego komputera - kreator ustawi jej Wi-Fi i przejmie ją."
    while yesno "Sprawdzić porty ponownie?" n; do
      scan_radios probe
      mapfile -t ZIGBEE_BOXES < <(ports_with zigbee-ncp)
      mapfile -t ZIGBEE_RCP_BOXES < <(ports_with zigbee-rcp)
      BOX_THREAD_PORT="$BOX_PORT"
      pick_esp_port BOX_THREAD_PORT thread-br "Które pudełko Thread ustawić?" "$ZIGBEE_PORT"
      [ -z "$BOX_THREAD_PORT" ] || break
    done
  fi
  [ -n "$BOX_THREAD_PORT" ] || out "Pudełko przejmiesz później: podłącz je kablem i uruchom sudo ./host/radio-box.sh (albo zakładka Radia w panelu)."
fi

section "4. Zigbee"
if [ -z "$ZIGBEE" ]; then
  ZIGBEE="$CUR_ZIGBEE"
  mapfile -t ZB_DONGLES < <(ports_with zigbee-znp; ports_with zigbee-ezsp)
  [ "$EXISTING" = 0 ] && [ "${#ZB_DONGLES[@]}" -gt 0 ] && ZIGBEE=usb
  [ "$EXISTING" = 0 ] && [ "${#ZIGBEE_BOXES[@]}" -gt 0 ] && ZIGBEE=ncp
  if [ "$TTY" = 1 ]; then
    # Pudełko Zigbee po Wi-Fi (zigbee-rcp) wycofane z kreatora 2026-12-18 - w menu tylko, gdy ta instalacja
    # już go używa (działa dalej dla urządzeń zasilanych z sieci).
    ZB_KEEP_BOX=()
    [ "$ZIGBEE" = box ] && ZB_KEEP_BOX=(box "pudełko Zigbee w sieci Wi-Fi - bez zmian (wycofane; urządzenia na baterii i parowanie tylko z radiem przy USB)")
    ZB_NONE=(none "bez Zigbee")
    if [ "$IMPORT_ZIGBEE" = z2m ]; then
      ZB_NONE=()
      [ "$ZIGBEE" != none ] || ZIGBEE=ncp
    fi
    choose ZIGBEE "Urządzenia Zigbee:" "$ZIGBEE" \
      "${ZB_NONE[@]}" \
      ncp-usb "płytka z firmware pudełka Zigbee z koordynatorem przy USB" \
      usb "dongle USB (Sonoff ZBDongle-P albo ZBDongle-E)" \
      esp "płytka ESP32-C5/C6/H2 z ot_rcp przy USB (Ziggurat, eksperymentalne)" \
      ncp "pudełko Zigbee z koordynatorem w sieci Wi-Fi (ESP32-C5/C6) - bez urządzeń USB przy serwerze" \
      "${ZB_KEEP_BOX[@]}"
  fi
fi
if [ "$IMPORT_ZIGBEE" = z2m ] && [ "$ZIGBEE" = none ]; then
  echo "Przejęcie sieci Zigbee2MQTT wymaga wyboru radia Zigbee." >&2
  exit 2
fi
if [ "$SELECTED_PORTS_ONLY" = 1 ]; then
  case "$ZIGBEE" in
    usb|esp|ncp-usb)
      [ -n "$ZIGBEE_PORT" ] || { echo "Radio Zigbee po USB wymaga jawnego --zigbee-port w trybie --selected-ports-only." >&2; exit 2; } ;;
  esac
fi
ZIGBEE_DEVICE=""; BOX_ZIGBEE_PORT=""; KEEP_ZIGBEE=0
if [ "$EXISTING" = 1 ] && [ "$ZIGBEE" = "$CUR_ZIGBEE" ] && [ -z "$ZIGBEE_PORT$ZIGBEE_RADIO" ]; then
  KEEP_ZIGBEE=1
fi
case "$ZIGBEE" in
  usb)
    if [ "$KEEP_ZIGBEE" = 1 ]; then
      ZIGBEE_DEVICE="$(env_now ZIGBEE_DEVICE)"
      ZIGBEE_RADIO="$(env_now M2S_ZIGBEE_RADIO)"
    else
      if [ -z "$ZIGBEE_PORT" ]; then
        mapfile -t ZB_DONGLES < <(ports_with zigbee-znp; ports_with zigbee-ezsp)
        if [ "${#ZB_DONGLES[@]}" -gt 0 ]; then
          choose_port ZIGBEE_PORT "Który port to dongle Zigbee?" "${ZB_DONGLES[@]}"
        else
          out "Nie rozpoznałem dongla Zigbee po nazwie produktu - użyję reguły udev /dev/zigbee (host/99-zigbee.rules.example)."
        fi
      fi
      if [ -n "$ZIGBEE_PORT" ]; then
        ZIGBEE_DEVICE="$(m2s_port_path "$ZIGBEE_PORT")"
        if [ -z "$ZIGBEE_RADIO" ]; then
          ZIGBEE_RADIO=znp
          for port in "${M2S_PORTS[@]}"; do
            if [[ "$ZIGBEE_PORT" -ef "$port" ]] && [ "${M2S_PORT_KIND[$port]}" = zigbee-ezsp ]; then
              ZIGBEE_RADIO=ezsp
              break
            fi
          done
          if [ "$TTY" = 1 ]; then
            choose ZIGBEE_RADIO "Rodzaj dongla:" "$ZIGBEE_RADIO" znp "Z-Stack (ZBDongle-P, CC2652) - sprawdzony" ezsp "Silicon Labs EZSP (ZBDongle-E) - niesprawdzony"
          fi
        fi
      fi
    fi ;;
  esp)
    if [ "$KEEP_ZIGBEE" = 1 ]; then
      ZIGBEE_DEVICE="$(env_now ZIGBEE_RCP_DEVICE)"
    else
      if [ -z "$ZIGBEE_PORT" ] || scanned_port "$ZIGBEE_PORT"; then
        pick_esp_port ZIGBEE_PORT ot_rcp "Który port to płytka Zigbee z ot_rcp?" "$THREAD_PORT" "$BOX_THREAD_PORT"
      fi
      [ -n "$ZIGBEE_PORT" ] || { echo "Brak wybranej płytki Zigbee z ot_rcp. Podłącz płytkę lub wybierz inny tryb Zigbee." >&2; exit 2; }
      ZIGBEE_DEVICE="$(m2s_port_path "$ZIGBEE_PORT")"
    fi
    ;;
  ncp)
    BOX_ZIGBEE_PORT="$ZIGBEE_PORT"
    if [ -z "$ZIGBEE_PORT" ] || scanned_port "$ZIGBEE_PORT"; then
      pick_esp_port BOX_ZIGBEE_PORT zigbee-ncp "Które pudełko Zigbee ustawić?" "$THREAD_PORT" "$BOX_THREAD_PORT"
    fi
    if [ "$SELECTED_PORTS_ONLY" = 1 ] && [ -n "$ZIGBEE_PORT" ] && [ -z "$BOX_ZIGBEE_PORT" ]; then
      echo "Wybrany port $ZIGBEE_PORT jest zajęty lub nie odpowiada na nim pudełko Zigbee z koordynatorem." >&2
      exit 2
    fi
    [ -n "$BOX_ZIGBEE_PORT" ] || out "Pudełko Zigbee możesz przejąć później w zakładce Radia."
    ;;
  ncp-usb)
    if [ "$KEEP_ZIGBEE" = 1 ]; then
      ZIGBEE_DEVICE="$(env_now ZIGBEE_DEVICE)"
    else
      if [ -z "$ZIGBEE_PORT" ] || scanned_port "$ZIGBEE_PORT"; then
        pick_esp_port ZIGBEE_PORT zigbee-ncp "Który port to płytka Zigbee z koordynatorem?" "$THREAD_PORT" "$BOX_THREAD_PORT"
      fi
      [ -n "$ZIGBEE_PORT" ] || { echo "Brak wybranej płytki Zigbee z koordynatorem. Podłącz płytkę lub wybierz inny tryb Zigbee." >&2; exit 2; }
      ZIGBEE_DEVICE="$(m2s_port_path "$ZIGBEE_PORT")"
    fi
    ;;
  box)
    echo "Pudełko zigbee-rcp po Wi-Fi jest wycofane. Urządzenia na baterii nie dają się przez nie sparować." >&2
    out "Urządzenia zasilane z sieci działają dalej. Do parowania użyj koordynatora Zigbee."
    out "Opis: $DOCS/instrukcja/zigbee/"
    if [ "$SELECTED_PORTS_ONLY" = 1 ]; then
      BOX_ZIGBEE_PORT="$ZIGBEE_PORT"
    elif [ "${#ZIGBEE_RCP_BOXES[@]}" -gt 0 ]; then
      choose_port BOX_ZIGBEE_PORT "Które pudełko Zigbee ustawić?" "${ZIGBEE_RCP_BOXES[@]}"
    else
      out "Pudełko Zigbee przy kablu nie zostało znalezione - przejmiesz je później (sudo ./host/radio-box.sh albo panel)."
    fi ;;
esac

# Zakończ wybór portów przed pytaniami o Wi-Fi.
RADIO_THREAD_PORT="${THREAD_DEVICE:-$BOX_THREAD_PORT}"
RADIO_ZIGBEE_PORT="${ZIGBEE_DEVICE:-$BOX_ZIGBEE_PORT}"
if [ "$THREAD" = usb ] && [ -z "$RADIO_THREAD_PORT" ]; then
  RADIO_THREAD_PORT="$(env_now RCP_DEVICE)"
  RADIO_THREAD_PORT="${RADIO_THREAD_PORT:-/dev/thread-rcp}"
fi
case "$ZIGBEE" in
  usb|ncp-usb) RADIO_ZIGBEE_PORT="${RADIO_ZIGBEE_PORT:-/dev/zigbee}" ;;
  esp) RADIO_ZIGBEE_PORT="${RADIO_ZIGBEE_PORT:-/dev/zigbee-rcp}" ;;
esac
if [[ -n "$RADIO_THREAD_PORT" && -n "$RADIO_ZIGBEE_PORT" && "$RADIO_THREAD_PORT" -ef "$RADIO_ZIGBEE_PORT" ]]; then
  echo "Radio Zigbee i Thread to ten sam port." >&2
  exit 2
fi

BOX_PORTS=()
[ -n "$BOX_THREAD_PORT" ] && BOX_PORTS+=("$BOX_THREAD_PORT")
[ -n "$BOX_ZIGBEE_PORT" ] && BOX_PORTS+=("$BOX_ZIGBEE_PORT")
declare -A BOX_ID=() BOX_FP=() BOX_NEEDS_WIFI=() BOX_ADOPT=() BOX_KIND=() BOX_SERIAL=()
[ -z "$BOX_THREAD_PORT" ] || BOX_KIND[$BOX_THREAD_PORT]=thread-br
if [ -n "$BOX_ZIGBEE_PORT" ]; then
  case "$ZIGBEE" in ncp) BOX_KIND[$BOX_ZIGBEE_PORT]=zigbee-ncp ;; box) BOX_KIND[$BOX_ZIGBEE_PORT]=zigbee-rcp ;; esac
fi
read_box_status() {   # port z wyboru użytkownika; BOX_SERIAL przechowuje ścieżkę po ewentualnym flashowaniu
  local selected="$1"
  m2s_box_probe "${BOX_SERIAL[$selected]}" 2>/dev/null && [ "$BOX_firmware" = "${BOX_KIND[$selected]}" ] ||
    { echo "Pudełko na ${BOX_SERIAL[$selected]} nie odpowiada jako ${BOX_KIND[$selected]}." >&2; return 1; }
  BOX_ID[$selected]="$BOX_id"
  BOX_FP[$selected]="$BOX_fingerprint"
}
if [ "${#BOX_PORTS[@]}" -gt 0 ]; then
  section "5. Wi-Fi dla pudełek radiowych"
  NEED_WIFI=0
  for port in "${BOX_PORTS[@]}"; do
    BOX_SERIAL[$port]="$(m2s_port_path "$port")"
    BOX_ADOPT[$port]="$ADOPT"
    BOX_NEEDS_WIFI[$port]=0
    if [ -n "${FLASH_KIND[$port]:-}" ]; then
      BOX_ID[$port]="$port po wgraniu"
      if [ "$BOX_WIFI" != keep ] && [ "$BOX_WIFI" != skip ]; then
        BOX_NEEDS_WIFI[$port]=1; NEED_WIFI=1
      fi
      continue
    fi
    read_box_status "$port" || exit 2
    out "Pudełko $BOX_id ($BOX_firmware, $BOX_chip): Wi-Fi $(case "$BOX_wifi" in connected) echo "połączone, adres $BOX_ip" ;; unset) echo "nieustawione" ;; *) echo "bez połączenia" ;; esac)."
    [ "$BOX_claimed" = 1 ] && out "  Pudełko ma już właściciela - jeśli to ta bramka (ponowna instalacja), zostanie rozpoznane; jeśli nie: \`unclaim yes\` w jego konsoli (kasuje sieć Thread pudełka)."
    [ "$BOX_https" = 1 ] || out "  Uwaga: pudełko nie ma działającego API HTTPS (status w konsoli podaje przyczynę) - przejęcie się nie uda."
    if [ "$BOX_WIFI" = keep ] || [ "$BOX_WIFI" = skip ]; then
      continue
    elif [ "$BOX_wifi" != connected ] || [ "$BOX_WIFI" = ask ] || [ "$BOX_WIFI" = matter ]; then
      BOX_NEEDS_WIFI[$port]=1; NEED_WIFI=1
    elif [ "$TTY" = 1 ] && [ -z "$BOX_WIFI" ] && yesno "  Zmienić sieć Wi-Fi tego pudełka?" n; then
      BOX_NEEDS_WIFI[$port]=1; NEED_WIFI=1
    fi
  done
  if [ "$NEED_WIFI" = 1 ] && [ "$BOX_WIFI" != skip ] && [ "$BOX_WIFI" != keep ] && [ -z "$WIFI_SSID" ]; then
    if [ "$BOX_WIFI" = matter ] || { [ "$TTY" = 1 ] && [ -z "$BOX_WIFI" ] && m2s_bridge_exists config/wifi.json \
        && yesno "Użyć sieci zapisanej dla urządzeń Matter over Wi-Fi?" t; }; then
      { IFS= read -r WIFI_SSID; IFS= read -r WIFI_PASS; } < <(m2s_bridge_read config/wifi.json 4096 2>/dev/null \
        | python3 -I -S -c 'import json,sys; d=json.load(sys.stdin); print(d["ssid"]); print(d["password"])' 2>/dev/null || true)
      [ -n "$WIFI_SSID" ] || { echo "Brak zapisanej sieci Matter over Wi-Fi (config/wifi.json)." >&2; [ "$TTY" = 1 ] || exit 2; }
    fi
    if [ -z "$WIFI_SSID" ]; then
      [ "$TTY" = 1 ] || { echo "Wi-Fi pudełka bez terminala: --secrets-stdin z BOX_WIFI_SSID i BOX_WIFI_PASSWORD albo --box-wifi=matter." >&2; exit 2; }
      out "Sieć Wi-Fi, do której mają się łączyć pudełka (ta sama sieć lokalna co ten komputer, bez izolacji klientów;"
      out "ESP32-C6: tylko 2,4 GHz). Dane trafiają tylko do pudełka - kreator ich nie zapisuje."
      while :; do
        ask WIFI_SSID "Nazwa sieci Wi-Fi (SSID)" ""
        [ -n "$WIFI_SSID" ] && [ "$(printf '%s' "$WIFI_SSID" | wc -c)" -le 32 ] && break
        out "Nazwa: 1-32 bajty."
      done
      while :; do
        ask_secret WIFI_PASS "Hasło sieci Wi-Fi (Enter = sieć otwarta)"
        [ -z "$WIFI_PASS" ] && break
        if [ "$(printf '%s' "$WIFI_PASS" | wc -c)" -lt 8 ] || [ "$(printf '%s' "$WIFI_PASS" | wc -c)" -gt 64 ]; then out "Hasło WPA2/WPA3: 8-63 znaki (albo 64 cyfry szesnastkowe)."; continue; fi
        ask_secret WIFI_PASS2 "Powtórz hasło"
        [ "$WIFI_PASS" = "$WIFI_PASS2" ] && break
        out "Hasła się różnią."
      done
      unset WIFI_PASS2
    fi
  fi
  if [ "$TTY" = 1 ] && [ "$ADOPT" = 1 ]; then
    ADOPT_DEFAULT=t
    [ "$EXISTING" = 0 ] || ADOPT_DEFAULT=n
    for port in "${BOX_PORTS[@]}"; do
      if ! yesno "Przejąć pudełko na $port w panelu po instalacji?" "$ADOPT_DEFAULT"; then
        BOX_ADOPT[$port]=0
      fi
    done
  fi
  if [ -n "$BOX_THREAD_PORT" ] && [ "${BOX_ADOPT[$BOX_THREAD_PORT]}" = 0 ]; then
    BOX_THREAD=none
  elif [ -z "$BOX_THREAD" ] && [ -n "$BOX_THREAD_PORT" ]; then
    BOX_THREAD=new
    [ "$MOVE_TO_BOX" = 1 ] && BOX_THREAD=move
    if [ "$TTY" = 1 ]; then
      if [ "$MOVE_TO_BOX" = 1 ]; then
        choose BOX_THREAD "Sieć Thread na pudełku:" move move "przenieś obecną sieć z dongla USB (urządzenia zostają sparowane)" none "nic nie zmieniaj - zrobię to w panelu"
      else
        choose BOX_THREAD "Sieć Thread na pudełku:" new new "utwórz nową sieć Thread" none "nic nie zmieniaj - zrobię to w panelu"
      fi
    fi
  fi
fi
[ "$MOVE_TO_BOX" = 1 ] && [ "${BOX_THREAD:-none}" != move ] && MOVE_TO_BOX=0
ADOPT_REQUESTED=0
for port in "${BOX_PORTS[@]}"; do
  if [ "${BOX_ADOPT[$port]}" = 1 ]; then ADOPT_REQUESTED=1; fi
done

section "6. Bluetooth do parowania"
HAS_BT=0
[ -d "$SYSFS/class/bluetooth/hci0" ] && HAS_BT=1
if [ -z "$BLUETOOTH" ]; then
  if [ "$EXISTING" = 1 ]; then BLUETOOTH="$CUR_BLUETOOTH"
  elif [ "$PANEL" = lan ]; then BLUETOOTH=phone
  elif [ "$HAS_BT" = 1 ]; then BLUETOOTH=host
  else BLUETOOTH=none; fi
  if [ "$TTY" = 1 ]; then
    out "Adapter Bluetooth w tym komputerze: $([ "$HAS_BT" = 1 ] && echo "jest" || echo "brak")."
    choose BLUETOOTH "Przez co parować nowe urządzenia Matter?" "$BLUETOOTH" \
      phone "telefon z Androidem (Chrome) - panel w sieci lokalnej po HTTPS; działa z każdym serwerem" \
      host "adapter Bluetooth tego komputera (urządzenie musi być w jego zasięgu)" \
      none "bez Bluetootha (urządzenia udostępnione z innej aplikacji, Matter over Wi-Fi)"
  fi
fi
if [ "$BLUETOOTH" = phone ] && [ "$PANEL" != lan ]; then
  echo "UWAGA: parowanie przez telefon wymaga panelu w sieci lokalnej - zmieniam na $([ "$HAS_BT" = 1 ] && echo "adapter tego komputera" || echo "bez Bluetootha")." >&2
  BLUETOOTH=none; [ "$HAS_BT" = 1 ] && BLUETOOTH=host
fi

section "7. Konto SUPLA"
HAS_ACCOUNT=0
{ [ -n "$(env_now SUPLA_MAIL)" ] || m2s_bridge_exists config/supla/account.json; } && HAS_ACCOUNT=1
if [ "$IMPORT_ESP" = on ]; then
  out "Przy pełnej migracji konto SUPLA pochodzi z kopii ESP. Przy imporcie samej sieci wpiszesz je w panelu po migracji."
elif [ -n "$SUPLA_SERVER" ] && [ -z "$SUPLA_MAIL" ]; then
  echo "Podaj e-mail konta SUPLA albo pozostaw oba pola puste." >&2; exit 2
elif [ -z "$SUPLA_MAIL" ] && [ "$TTY" = 1 ]; then
  if [ "$HAS_ACCOUNT" = 1 ]; then
    out "Konto SUPLA jest już wpisane - bez zmian (zmiana w panelu, sekcja „Konto SUPLA”)."
  else
    out "E-mail konta SUPLA możesz podać teraz albo później w panelu (Enter = później)."
    while :; do
      ask SUPLA_MAIL "E-mail konta SUPLA" ""
      [ -z "$SUPLA_MAIL" ] && break
      env_value_ok "$SUPLA_MAIL" && [[ "$SUPLA_MAIL" =~ ^[^@]+@[^@]+\.[^@]+$ ]] && break
      out "To nie wygląda na adres e-mail."
    done
    if [ -n "$SUPLA_MAIL" ]; then
      out "Zostaw pusty serwer dla SUPLA Cloud. Klient wyszuka go przez HTTPS, wysyłając e-mail i identyfikator bramki (GUID)."
      while :; do
        ask SUPLA_SERVER "Serwer SUPLA (opcjonalny, wpisz dla prywatnej instancji)" ""
        [ -z "$SUPLA_SERVER" ] && break
        SUPLA_SERVER="${SUPLA_SERVER#https://}"; SUPLA_SERVER="${SUPLA_SERVER%%/*}"
        [[ "$SUPLA_SERVER" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,62}[A-Za-z0-9])?$ ]] && break
        out "To nie wygląda na nazwę serwera."
      done
    fi
  fi
fi

section "8. Ustawienia dodatkowe"
TIMER_INSTALLED=0
[ -f "${M2S_SYSTEMD_DIR:-/etc/systemd/system}/m2s-backup.timer" ] && TIMER_INSTALLED=1
CUR_MAINTENANCE=off
[ "$(env_now M2S_HOST_MAINTENANCE)" != 1 ] || CUR_MAINTENANCE=on
if [ -z "$MAINTENANCE" ]; then
  MAINTENANCE="$CUR_MAINTENANCE"
  if [ "$TTY" = 1 ]; then
    out "Aby przenieść urządzenia z bramki ESP przez przeglądarkę, włącz import pliku .m2s."
    out "Razem z odtwarzaniem i stanem początkowym daje to posiadaczowi hasła panelu pełną kontrolę nad hostem."
    if yesno "Włączyć import .m2s, odtwarzanie kopii i stan początkowy z panelu?" "$([ "$MAINTENANCE" = on ] && echo t || echo n)"; then
      MAINTENANCE=on
    else
      MAINTENANCE=off
    fi
  fi
fi
# Aktualizacja z panelu: w nowej instalacji domyślnie włączona (tylko najnowsze oficjalne wydanie, z kopią
# i wycofaniem); w istniejącej bez zmian - ponowne uruchomienie kreatora niczego samo nie włącza.
CUR_PANEL_UPDATE=off
if [ "$EXISTING" = 0 ] || [ "$(env_now M2S_PANEL_UPDATE)" = 1 ]; then CUR_PANEL_UPDATE=on; fi
PANEL_UPDATE="${PANEL_UPDATE:-$CUR_PANEL_UPDATE}"
CUR_DELETION="$(env_now M2S_CHANNEL_DELETION)"
CUR_DELETION="${CUR_DELETION:-auto}"
DELETION="${DELETION:-$CUR_DELETION}"
[ -n "$UPDATE_CHECK" ] || UPDATE_CHECK=on
if [ "$TTY" = 1 ]; then
  out "Domyślnie: codzienna kopia zapasowa $([ "$TIMER_INSTALLED" = 1 ] && echo "(harmonogram bez zmian)" || echo "o 03:30"),"
  out "import .m2s i odtwarzanie z panelu $([ "$MAINTENANCE" = on ] && echo "włączone" || echo "wyłączone"), aktualizacja z panelu $([ "$PANEL_UPDATE" = on ] && echo "włączona" || echo "wyłączona"),"
  out "informacja o nowych wydaniach, usuwanie kanałów w SUPLA Cloud: $DELETION."
  if yesno "Zmienić te ustawienia?" n; then
    while :; do
      ask answer "Godzina codziennej kopii zapasowej (GG:MM, „off” = bez harmonogramu)" "${BACKUP:-03:30}"
      if [ "$answer" = off ] || [[ "$answer" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; then BACKUP="$answer"; break; fi
      out "Podaj godzinę jak 03:30 albo off."
    done
    out "Przycisk „Aktualizuj” w panelu instaluje tylko najnowsze wydanie z oficjalnego repozytorium, najpierw robi"
    out "kopię, a przy błędzie wraca do poprzedniej wersji. Harmonogram aktualizacji działa niezależnie od przycisku."
    if yesno "Włączyć aktualizację bramki z panelu?" "$([ "$PANEL_UPDATE" = on ] && echo t || echo n)"; then PANEL_UPDATE=on; else PANEL_UPDATE=off; fi
    if [ "$EXISTING" = 0 ]; then
      if yesno "Pokazywać w panelu informację o nowych wydaniach (raz na dobę pytanie do GitHuba)?" t; then UPDATE_CHECK=on; else UPDATE_CHECK=off; fi
    fi
    choose DELETION "Usuwanie pojedynczych kanałów w SUPLA Cloud (serwer pamięta raz przyjęte ustawienie na zawsze):" "$DELETION" \
      auto "domyślnie (włączone w nowej instalacji, wyłączone po przeniesieniu z 0.5.x i z bramki ESP)" \
      on "włączone" off "wyłączone"
  fi
fi

# --- podsumowanie ---------------------------------------------------------------------------------------
describe_box() {
  local selected="$1"
  if [ -z "$selected" ]; then
    echo "przejęcie później"
    return
  fi
  printf '%s (USB %s), Wi-Fi%s, %s\n' "${BOX_ID[$selected]}" "$selected" \
    "$([ "${BOX_NEEDS_WIFI[$selected]}" = 1 ] && [ -n "$WIFI_SSID" ] && echo " - nowa sieć" || echo " bez zmian")" \
    "$([ "${BOX_ADOPT[$selected]}" = 1 ] && echo "przejęcie z odciskiem z kabla" || echo "bez przejęcia")"
}
describe_thread() {
  case "$THREAD" in
    usb) echo "dongle USB z ot_rcp${THREAD_DEVICE:+: $THREAD_DEVICE}" ;;
    box) if [ -n "$BOX_THREAD_PORT" ]; then
           echo "pudełko $(describe_box "$BOX_THREAD_PORT"), sieć Thread: $(case "$BOX_THREAD" in new) echo nowa ;; move) echo "przeniesiona z dongla" ;; *) echo "bez zmian" ;; esac)"
         else echo "pudełko w sieci (przejęcie później)"; fi ;;
    none) echo "na razie bez radia Thread" ;;
  esac
}
case "$IMPORT_ZIGBEE" in
  z2m) ZIGBEE_SOURCE="Zigbee2MQTT" ;;
  z2s) ZIGBEE_SOURCE="Zigbee2Supla (Z2S)" ;;
  none) ZIGBEE_SOURCE="bez importu" ;;
esac
SUMMARY=(
  "Katalog:           $DIR$([ "$EXISTING" = 1 ] && echo " (istniejąca instalacja)")"
  "Interfejs LAN:     $IFACE (${ADDRESS:-bez IPv4})"
  "Panel:             $([ "$PANEL" = lan ] && echo "w sieci lokalnej, HTTPS" || echo "tylko na tym urządzeniu")"
  "Hasło panelu:      $(case "$PASSWORD_MODE" in keep) echo "bez zmian" ;; generate) echo "wylosowane (pokażę na końcu)" ;; *) echo "własne" ;; esac)"
  "Radio Thread:      $(describe_thread)"
  "Zigbee:            $(case "$ZIGBEE" in none) echo bez ;; usb) echo "dongle USB ${ZIGBEE_DEVICE:-/dev/zigbee} (${ZIGBEE_RADIO:-znp})" ;; esp) echo "płytka ESP $ZIGBEE_DEVICE" ;; ncp-usb) echo "płytka z koordynatorem Zigbee $ZIGBEE_DEVICE" ;; ncp|box) echo "pudełko Zigbee w sieci Wi-Fi, $(describe_box "$BOX_ZIGBEE_PORT")" ;; esac)"
  "Bluetooth:         $(case "$BLUETOOTH" in phone) echo "telefon" ;; host) echo "adapter tego komputera" ;; *) echo "bez" ;; esac)"
  "Konto SUPLA:       $(if [ "$IMPORT_ESP" = on ]; then echo "z kopii ESP albo później w panelu"; elif [ -n "$SUPLA_MAIL" ]; then echo "${SUPLA_SERVER:-SUPLA Cloud (automatycznie)}, e-mail podany"; elif [ "$HAS_ACCOUNT" = 1 ]; then echo "bez zmian"; else echo "później w panelu"; fi)"
  "Kopia zapasowa:    $(case "${BACKUP:-}" in off) echo "bez harmonogramu" ;; '') [ "$TIMER_INSTALLED" = 1 ] && echo "bez zmian" || echo "codziennie 03:30" ;; *) echo "codziennie $BACKUP" ;; esac)"
  "Import .m2s i odtwarzanie z panelu: $([ "$MAINTENANCE" = on ] && echo włączone || echo wyłączone); aktualizacja z panelu: $([ "$PANEL_UPDATE" = on ] && echo włączona || echo wyłączona)"
  "Nowe wydania:      $([ "$UPDATE_CHECK" = on ] && echo "informacja w panelu" || echo "bez sprawdzania"); usuwanie kanałów: $DELETION"
)
if [ "$EXISTING" = 0 ]; then
  SUMMARY+=("Migracja Matter2Supla ESP: $([ "$IMPORT_ESP" = on ] && echo "po instalacji" || echo "bez importu")"
            "Migracja Zigbee:   $ZIGBEE_SOURCE")
fi
for port in "${FLASH_PORTS[@]}"; do
  SUMMARY+=("Wgranie firmware: ${FLASH_KIND[$port]} na $port. Wgranie skasuje całą pamięć radia.")
done
section "Podsumowanie"
for line in "${SUMMARY[@]}"; do out "  $line"; done
if [ "$TTY" = 1 ] && ! yesno "Zainstalować z tymi ustawieniami?" t; then
  out "Przerwano - nic nie zostało zmienione."
  exit 4
fi
# Do dziennika: podsumowanie bez haseł i bez e-maila (nazwy sieci Wi-Fi też nie).
printf '  %s\n' "${SUMMARY[@]}"

# --- wykonanie -------------------------------------------------------------------------------------------
CURRENT_STEP=""
FLASH_STARTED=0
FLASH_DONE=0
on_exit() {
  local code=$?
  if [ "$code" -ne 0 ] && [ "$FLASH_DONE" -gt 0 ]; then
    echo "Liczba już zaprogramowanych płytek: $FLASH_DONE. Przerwanie instalacji nie cofa zapisu." >&2
  fi
  if [ "$code" -ne 0 ] && [ "$code" -ne 4 ] && [ -n "$CURRENT_STEP" ]; then
    echo >&2
    echo "BŁĄD w kroku: $CURRENT_STEP (kod $code)." >&2
    if [ "$FLASH_STARTED" = 1 ]; then echo "Odczytaj stan radia przed ewentualnym ponowieniem wgrywania." >&2; fi
    echo "Aby wrócić do kreatora: sudo $DIR/host/wizard.sh${LOG:+ - dziennik: $LOG}" >&2
  fi
}
trap on_exit EXIT
m2s_host_lock || exit 1
step() { CURRENT_STEP="$1"; echo; echo "== $1"; }

for port in "${FLASH_PORTS[@]}"; do
  step "Wgranie ${FLASH_KIND[$port]} na $port"
  device="${FLASH_DEVICE[$port]}"
  if [ "$(m2s_radio usb-identity "$device")" != "${FLASH_ID[$port]}" ]; then
    echo "Port $device zmienił tożsamość. Podłącz wybraną płytkę i uruchom kreator ponownie." >&2
    exit 1
  fi
  FLASH_STARTED=1
  m2s_usb_flash "$device" "${FLASH_KIND[$port]}" "${FLASH_ID[$port]}"
  FLASH_DONE=$((FLASH_DONE + 1))
  if [ -n "${BOX_KIND[$port]:-}" ]; then
    BOX_SERIAL[$port]="$M2S_USB_FLASH_PORT"
    read_box_status "$port" || exit 1
  else
    status="$(m2s_radio identify "$M2S_USB_FLASH_PORT")" || exit 1
    m2s_box_clear FLASH_STATUS
    m2s_kv FLASH_STATUS "$status"
    if [ "$FLASH_STATUS_firmware" != "${FLASH_KIND[$port]}" ]; then
      echo "Radio na $M2S_USB_FLASH_PORT nie odpowiada jako ${FLASH_KIND[$port]}." >&2
      exit 1
    fi
    if [ "$port" = "$THREAD_PORT" ]; then THREAD_DEVICE="$M2S_USB_FLASH_PORT"; fi
    if [ "$port" = "$ZIGBEE_PORT" ]; then ZIGBEE_DEVICE="$M2S_USB_FLASH_PORT"; fi
  fi
done

for port in "${BOX_PORTS[@]}"; do
  [ "${BOX_NEEDS_WIFI[$port]}" = 1 ] && [ -n "$WIFI_SSID" ] || continue
  step "Wi-Fi pudełka ${BOX_ID[$port]} ($port)"
  echo "Łączenie pudełka z siecią Wi-Fi (do 30 s)..."
  if ! m2s_box_wifi "${BOX_SERIAL[$port]}" "$WIFI_SSID" "$WIFI_PASS" "${BOX_ID[$port]}" "${BOX_FP[$port]}"; then
    case "$BOX_result" in
      fail) echo "Pudełko nie połączyło się z siecią (złe hasło, sieć 5 GHz dla ESP32-C6, zasięg) - ustawienia pudełka bez zmian." >&2 ;;
      *) echo "Konsola pudełka nie potwierdziła ustawienia Wi-Fi ($BOX_result)." >&2 ;;
    esac
    exit 1
  fi
  if [ "$BOX_id" != "${BOX_ID[$port]}" ] ||
     { [ -n "${BOX_FP[$port]}" ] && [ "$BOX_fingerprint" != "${BOX_FP[$port]}" ]; }; then
    echo "Pudełko na ${BOX_SERIAL[$port]} zmieniło tożsamość. Przejęcie zostało przerwane." >&2
    exit 1
  fi
  echo "Pudełko ${BOX_ID[$port]} w sieci Wi-Fi, adres ${BOX_ip:-?}."
  BOX_FP[$port]="$BOX_fingerprint"
done
unset WIFI_PASS
[ "$ADOPT_REQUESTED" = 0 ] || echo "Pozostaw pudełko podłączone do końca instalacji - kreator otworzy w nim okno przejęcia z konsoli."

step "Instalacja (host/install.sh)"
if [ "$THREAD" = usb ] && [ -n "$THREAD_DEVICE" ]; then
  m2s_radio check "$THREAD_DEVICE" >/dev/null || exit 1
fi
if [ "$KEEP_ZIGBEE" = 0 ]; then
  case "$ZIGBEE" in
    usb|ncp-usb) CHECK_ZIGBEE="${ZIGBEE_DEVICE:-/dev/zigbee}" ;;
    esp) CHECK_ZIGBEE="${ZIGBEE_DEVICE:-/dev/zigbee-rcp}" ;;
    *) CHECK_ZIGBEE="" ;;
  esac
  if [ -n "$CHECK_ZIGBEE" ] && [ -e "$CHECK_ZIGBEE" ]; then
    m2s_radio check "$CHECK_ZIGBEE" >/dev/null || exit 1
  fi
fi
ARGS=()
[ "$PANEL" = lan ] && ARGS+=(--lan)
if [ "$EXISTING" = 0 ]; then
  case "$THREAD" in usb) ARGS+=(--thread=usb) ;; *) ARGS+=(--thread=box) ;; esac
fi
[ -n "$THREAD_DEVICE" ] && ARGS+=("--thread-device=$THREAD_DEVICE")
if [ "$KEEP_ZIGBEE" = 0 ]; then
  ARGS+=("--zigbee=$ZIGBEE")
  [ -n "$ZIGBEE_DEVICE" ] && ARGS+=("--zigbee-device=$ZIGBEE_DEVICE")
  [ -n "$ZIGBEE_RADIO" ] && [ "$ZIGBEE" = usb ] && ARGS+=("--zigbee-radio=$ZIGBEE_RADIO")
fi
[ "$EXISTING" = 1 ] && [ "$BLUETOOTH" = "$CUR_BLUETOOTH" ] || ARGS+=("--bluetooth=$BLUETOOTH")
[ "$EXISTING" = 1 ] && [ "$MAINTENANCE" = "$CUR_MAINTENANCE" ] || ARGS+=("--host-maintenance=$MAINTENANCE")
[ "$EXISTING" = 1 ] && [ "$PANEL_UPDATE" = "$CUR_PANEL_UPDATE" ] || ARGS+=("--panel-update=$PANEL_UPDATE")
[ "$EXISTING" = 1 ] && [ "$DELETION" = "$CUR_DELETION" ] || ARGS+=("--channel-deletion=$DELETION")
ARGS+=("--update-check=$UPDATE_CHECK")
[ -n "$BACKUP" ] && ARGS+=("--backup=$BACKUP")
ARGS+=(--secrets-stdin "$IFACE")
echo "host/install.sh ${ARGS[*]}"
# Sekrety potokiem z wbudowanego printf: nie ma ich w argumentach procesów ani w plikach.
{
  [ "$PASSWORD_MODE" = keep ] || printf 'M2S_WEB_PASSWORD=%s\n' "$PW"
  [ -z "$SUPLA_MAIL" ] || printf 'SUPLA_SERVER=%s\nSUPLA_MAIL=%s\n' "$SUPLA_SERVER" "$SUPLA_MAIL"
} | ./host/install.sh "${ARGS[@]}"
[ "$PASSWORD_MODE" = keep ] && PW="$(env_now M2S_WEB_PASSWORD)"

step "Panel WWW - czekam, aż odpowie"
PANEL_OK=0
if [ -z "$PW" ] && [ "$PANEL_SET_PASSWORD" = 1 ] && [ "$TTY" = 1 ] && [ "$ADOPT_REQUESTED" = 1 ]; then
  ask_secret PW "Hasło panelu (ustawione w panelu; potrzebne do przejęcia pudełka)"
fi
if [ -z "$PW" ]; then
  echo "Hasło panelu nieznane kreatorowi - sprawdzenie panelu i przejęcie pudełka pominięte."
elif m2s_panel "$PW" panel-wait >/dev/null; then
  PANEL_OK=1
  echo "Panel odpowiada."
else
  echo "UWAGA: panel nie odpowiada - sprawdź: sudo docker compose logs bridge" >&2
fi

for port in "${BOX_PORTS[@]}"; do
  [ "$PANEL_OK" = 1 ] || break
  [ "${BOX_ADOPT[$port]}" = 1 ] || continue
  id="${BOX_ID[$port]}"; fp="${BOX_FP[$port]}"
  step "Przejęcie pudełka $id"
  [ -n "$fp" ] || { echo "Pudełko nie podało odcisku certyfikatu (API HTTPS wyłączone) - przejmij je w panelu po naprawie." >&2; exit 1; }
  echo "Odcisk certyfikatu odczytany kablem: $(sed 's/../&:/g; s/:$//' <<<"${fp^^}")"
  echo "Czekam, aż łącznik zobaczy pudełko w sieci (mDNS, do 3 min)..."
  m2s_box_adopt "$PW" "$id" "$fp" "${BOX_SERIAL[$port]}" || exit 1
  if [ "$port" = "$BOX_THREAD_PORT" ] && [ "${BOX_THREAD:-none}" != none ]; then
    step "Sieć Thread na pudełku $id ($BOX_THREAD)"
    m2s_panel "$PW" panel-thread "$id" "$BOX_THREAD" >/dev/null
    if [ "$BOX_THREAD" = move ]; then
      step "Wyłączenie dongla USB (host/use-radio-box.sh)"
      ./host/use-radio-box.sh --yes
    fi
  fi
  if [ "$port" = "$BOX_ZIGBEE_PORT" ]; then
    step "Pudełko $id jako radio Zigbee"
    m2s_panel "$PW" panel-zigbee "$id" >/dev/null
  fi
done
CURRENT_STEP=""

# --- wynik -----------------------------------------------------------------------------------------------
START_PAGE=""
[ "$IMPORT_ESP" != on ] || START_PAGE=esp
[ "$IMPORT_ZIGBEE" = none ] || START_PAGE="${START_PAGE:+$START_PAGE-}$IMPORT_ZIGBEE"
START_URL="$(m2s_panel_url)"
if [ -n "$START_PAGE" ]; then
  START_URL="$(M2S_PANEL_URL= m2s_panel_url)"
  if [ "$PANEL" = lan ] && [ -n "$ADDRESS" ] && [[ "$START_URL" = http://127.0.0.1:* ]]; then
    START_URL="https://$ADDRESS:${START_URL##*:}"
  fi
  START_URL="${START_URL%/}/#start-$START_PAGE"
fi
RESULT=("" "Gotowe." "Panel: $START_URL")
[ "$PANEL" = lan ] && RESULT+=("  (przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki - panel: System -> HTTPS)")
[ "$PANEL" = local ] && RESULT+=("  z innego komputera: ssh -L 8099:127.0.0.1:8099 <ten-host>, potem http://localhost:8099")
printf '%s\n' "${RESULT[@]}"
if [ "$SHOW_PASSWORD" = 1 ] && [ "$TTY" = 1 ]; then
  out "Hasło panelu: $PW"
  out "  (pokazane tylko teraz, nie ma go w dzienniku; zapisane w $DIR/.env jako M2S_WEB_PASSWORD)"
else
  echo "Hasło panelu: w $DIR/.env (M2S_WEB_PASSWORD)."
fi
unset PW
NEXT=("Dalej:")
if [ "$IMPORT_ESP" = on ]; then
  NEXT+=("  - odłącz źródłową bramkę ESP i pozostaw ją wyłączoną. Import .m2s wykonaj przed parowaniem, tworzeniem kanałów i importem Zigbee.")
  if [ "$MAINTENANCE" = on ]; then
    NEXT+=("  - zaimportuj kopię .m2s w Ustawienia → System → Import z bramki ESP")
  else
    NEXT+=("  - zaimportuj kopię .m2s na hoście: sudo $DIR/host/import-esp.sh <plik.m2s> (dla samego Thread i Matter dodaj --network-only)")
  fi
  if [ "$THREAD" != usb ]; then
    NEXT+=("  - po imporcie sprawdź zakładkę Radia i w razie potrzeby wybierz „Wgraj sieć Thread z kopii ESP”")
  fi
  NEXT+=("  - sprawdź urządzenia Matter. Jeśli import obejmował tylko sieć, konto SUPLA ustaw w panelu.")
else
  [ -n "$SUPLA_MAIL" ] || [ "$HAS_ACCOUNT" = 1 ] || NEXT+=("  - w panelu wpisz e-mail konta SUPLA (dla prywatnej instancji podaj też jej serwer)")
fi
if [ "$THREAD" = box ] && { [ -z "$BOX_THREAD_PORT" ] || [ "${BOX_ADOPT[$BOX_THREAD_PORT]}" = 0 ] || [ "$PANEL_OK" = 0 ]; }; then
  NEXT+=("  - pudełko radiowe: podłącz je kablem i uruchom sudo $DIR/host/radio-box.sh (albo zakładka Radia w panelu)")
fi
if [ "$ZIGBEE" = ncp ] && { [ -z "$BOX_ZIGBEE_PORT" ] || [ "${BOX_ADOPT[$BOX_ZIGBEE_PORT]}" = 0 ] || [ "$PANEL_OK" = 0 ]; }; then
  NEXT+=("  - pudełko Zigbee: przejmij je w panelu (zakładka Radia) i wybierz „Użyj jako radio Zigbee” (albo sudo $DIR/host/radio-box.sh --zigbee)")
fi
case "$IMPORT_ZIGBEE" in
  z2m) NEXT+=("  - zatrzymaj źródłowe Zigbee2MQTT. W panelu wybierz Sieć → Zigbee → Przejęcie sieci z Zigbee2MQTT, pozostawiając radio bez nowej sieci.") ;;
  z2s) NEXT+=("  - wyłącz źródłową bramkę Z2S. W panelu wybierz Sieć → Zigbee → Import sieci z Z2S (eksperymentalny).") ;;
esac
[ -n "$START_PAGE" ] || NEXT+=("  - sparuj pierwsze urządzenie: zakładka Parowanie ($DOCS/pierwsze-kroki/parowanie/)")
NEXT+=("Dokumentacja: $DOCS/")
[ -n "$LOG" ] && NEXT+=("Dziennik instalacji: $LOG")
printf '%s\n' "${NEXT[@]}"

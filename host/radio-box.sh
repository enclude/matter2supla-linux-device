#!/bin/bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# shellcheck disable=SC2154   # pola BOX_*, ADOPT_* ustawia m2s_kv (printf -v) z wyniku host/lib-radio-box.py
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Pudełko radiowe podłączone kablem USB do serwera bramki: Wi-Fi z konsoli pudełka, przejęcie przez bramkę
# z odciskiem certyfikatu odczytanym kablem (zamiast zaufania przy pierwszym kontakcie), potem nowa sieć
# Thread na pudełku albo wybór pudełka Zigbee jako radia Zigbee bramki. Dla kolejnego pudełka po instalacji (pierwsze ustawia
# kreator host/wizard.sh). Firmware nie jest wgrywany - płytkę z innym firmware wgrywa się stroną
# https://matter2supla.zjawa.tech.
#
# Użycie: sudo ./host/radio-box.sh [--port=PORT] [--wifi=ask|matter|keep] [--thread=new|none]
#                                  [--zigbee|--no-zigbee] [--no-adopt] [--yes]
#   --port=PORT    port pudełka (domyślnie: jedyne wykryte pudełko)
#   --wifi=...     ask - zapytaj o sieć (domyślnie, gdy pudełko nie jest w Wi-Fi), matter - sieć zapisana dla urządzeń
#                  Matter over Wi-Fi (config/wifi.json), keep - bez zmian
#   --thread=...   pudełko Thread: new - nowa sieć Thread na pudełku (gdy bramka nie ma jeszcze radia Thread), none - nic
#                  (przeniesienie sieci z dongla USB: panel, zakładka Radia, potem host/use-radio-box.sh)
#   --zigbee       pudełko Zigbee z koordynatorem: użyj go jako radia Zigbee bramki (--no-zigbee: nie)
#   --no-adopt     tylko Wi-Fi (przejęcie w panelu)
#   --yes          bez pytań (Wi-Fi wtedy tylko przez --wifi=matter albo standardowe wejście: dwa wiersze, nazwa i hasło)
# Kody wyjścia: 0 gotowe, 1 błąd, 2 złe opcje albo brak pudełka, 3 brak terminala bez --yes.
#
# Pudełko Zigbee po Wi-Fi z samym radiem (zigbee-rcp) jest wycofane z kreatora i strony wgrywania (2026-12-18),
# ale już używane pudełka obsługuje się dalej tak samo (--zigbee: dodatek docker-compose.zigbee-box.yml).
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
# shellcheck source=host/lib-radio-box.sh
. host/lib-radio-box.sh
m2s_require_safe_layout

PORT=""; WIFI=""; THREAD=""; ZIGBEE=""; ADOPT=1; YES=0
for arg in "$@"; do
  case "$arg" in
    --port=/*) PORT="${arg#*=}"; [[ "$PORT" =~ ^/[A-Za-z0-9._:/+@=-]+$ && "$PORT" != *..* ]] || { echo "Zły port" >&2; exit 2; } ;;
    --wifi=ask|--wifi=matter|--wifi=keep) WIFI="${arg#*=}" ;;
    --thread=new|--thread=none) THREAD="${arg#*=}" ;;
    --zigbee) ZIGBEE=1 ;;
    --no-zigbee) ZIGBEE=0 ;;
    --no-adopt) ADOPT=0 ;;
    --yes|-y) YES=1 ;;
    -h|--help) sed -n '/^# Użycie/,/^# Kody wyjścia/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Nieznana opcja: $(printf '%s' "$arg" | LC_ALL=C tr -c 'A-Za-z0-9=:/._-' '?')" >&2; exit 2 ;;
  esac
done
[ -f .env ] || { echo "Brak .env - najpierw instalacja: sudo ./host/wizard.sh" >&2; exit 2; }

SSID=""; PASS=""; PASS2=""
TTY=0
if [ "$YES" = 0 ]; then
  { exec 3<>/dev/tty; } 2>/dev/null || { echo "Brak terminala - uruchom w terminalu albo z --yes." >&2; exit 3; }
  TTY=1
elif [ ! -t 0 ] && [ "$WIFI" != matter ] && [ "$WIFI" != keep ]; then
  IFS= read -r SSID || true
  IFS= read -r PASS || true
fi
exec </dev/null
say() { if [ "$TTY" = 1 ]; then printf '%s\n' "$*" >&3; else printf '%s\n' "$*"; fi; }
ask() { local __reply; printf '%s%s: ' "$2" "${3:+ [$3]}" >&3; IFS= read -r __reply <&3 || exit 4; printf -v "$1" '%s' "${__reply:-$3}"; }
ask_secret() { local __reply; printf '%s: ' "$2" >&3; IFS= read -rs __reply <&3 || exit 4; printf '\n' >&3; printf -v "$1" '%s' "$__reply"; }
yesno() { local a; ask a "$1 ($([ "$2" = t ] && echo T/n || echo t/N))" ""; case "${a:-$2}" in t|T|tak|y|Y) return 0 ;; *) return 1 ;; esac; }

if [ -z "$PORT" ]; then
  m2s_ports_scan
  m2s_ports_probe
  for p in "${M2S_PORTS[@]}"; do   # zajętych portów (np. radio Zigbee w kontenerze) nie otwieramy wcale
    [ "${M2S_PORT_BUSY[$p]}" = 0 ] || say "Pominięty: $(m2s_port_label "$p")"
  done
  BOXES=()
  for p in "${M2S_PORTS[@]}"; do
    case "${M2S_PORT_FW[$p]}" in thread-br|zigbee-ncp|zigbee-rcp) BOXES+=("$p") ;; esac
  done
  if [ "${#BOXES[@]}" -eq 0 ]; then
    echo "Nie znalazłem pudełka radiowego przy kablu USB. Porty:" >&2
    for p in "${M2S_PORTS[@]}"; do echo "  $(m2s_port_label "$p")" >&2; done
    echo "Płytkę bez firmware pudełka wgraj stroną https://matter2supla.zjawa.tech („Pudełko radiowe”)." >&2
    exit 2
  fi
  if [ "${#BOXES[@]}" -gt 1 ]; then
    echo "Kilka pudełek przy kablu - wybierz jedno: --port=PORT" >&2
    for p in "${BOXES[@]}"; do echo "  $(m2s_port_label "$p")" >&2; done
    exit 2
  fi
  PORT="${BOXES[0]}"
fi
RC=0
m2s_box_probe "$PORT" || RC=$?
case "$RC" in
  0) ;;
  7|8) echo "Port $PORT jest (albo może być) zajęty przez inny program - nie otwieram go (opis wyżej)." >&2; exit 2 ;;
  *) echo "Na $PORT nie odpowiada konsola pudełka radiowego." >&2; exit 2 ;;
esac
ID="$BOX_id"; KIND="$BOX_firmware"; FP="$BOX_fingerprint"
say "Pudełko $ID ($KIND $BOX_version, $BOX_chip) na $PORT; Wi-Fi: $BOX_wifi${BOX_ip:+, adres $BOX_ip}; właściciel: $([ "$BOX_claimed" = 1 ] && echo jest || echo brak)."

if [ -z "$WIFI" ]; then
  WIFI=keep
  [ "$BOX_wifi" = connected ] || WIFI=ask
  [ "$TTY" = 1 ] && [ "$WIFI" = keep ] && yesno "Zmienić sieć Wi-Fi pudełka?" n && WIFI=ask
  if [ "$TTY" = 1 ] && [ "$WIFI" = ask ] && m2s_bridge_exists config/wifi.json && yesno "Użyć sieci zapisanej dla urządzeń Matter over Wi-Fi?" t; then
    WIFI=matter
  fi
fi
if [ "$WIFI" = matter ]; then
  { IFS= read -r SSID; IFS= read -r PASS; } < <(m2s_bridge_read config/wifi.json 4096 2>/dev/null \
    | python3 -I -S -c 'import json,sys; d=json.load(sys.stdin); print(d["ssid"]); print(d["password"])' 2>/dev/null || true)
  [ -n "$SSID" ] || { echo "Brak zapisanej sieci Matter over Wi-Fi (config/wifi.json)." >&2; exit 2; }
elif [ "$WIFI" = ask ] && [ -z "$SSID" ]; then
  [ "$TTY" = 1 ] || { echo "Wi-Fi bez terminala: dwa wiersze na standardowym wejściu albo --wifi=matter." >&2; exit 2; }
  ask SSID "Nazwa sieci Wi-Fi (SSID; ESP32-C6 tylko 2,4 GHz)" ""
  while :; do
    ask_secret PASS "Hasło sieci Wi-Fi (Enter = sieć otwarta)"
    [ -z "$PASS" ] && break
    ask_secret PASS2 "Powtórz hasło"
    [ "$PASS" = "$PASS2" ] && break
    say "Hasła się różnią."
  done
  unset PASS2
fi
if [ "$WIFI" != keep ]; then
  say "Łączenie pudełka z siecią Wi-Fi (do 30 s)..."
  if ! m2s_box_wifi "$PORT" "$SSID" "$PASS" "$ID" "$FP"; then
    echo "Pudełko nie połączyło się z siecią (${BOX_result:-błąd}) - jego ustawienia Wi-Fi bez zmian." >&2
    exit 1
  fi
  say "Pudełko w sieci Wi-Fi, adres ${BOX_ip:-?}."
  FP="${BOX_fingerprint:-$FP}"
fi
unset PASS
[ "$ADOPT" = 1 ] || { say "Gotowe (bez przejęcia - przejmij pudełko w panelu, zakładka Radia)."; exit 0; }
[ -n "$FP" ] || { echo "Pudełko nie podało odcisku certyfikatu (API HTTPS wyłączone) - polecenie status w konsoli podaje przyczynę." >&2; exit 1; }

PW="$(m2s_env_get M2S_WEB_PASSWORD 2>/dev/null || true)"
if [ -z "$PW" ]; then
  [ "$TTY" = 1 ] || { echo "Hasło panelu nie jest w .env - uruchom w terminalu (zapytam o nie)." >&2; exit 1; }
  ask_secret PW "Hasło panelu"
fi
say "Odcisk certyfikatu odczytany kablem: $(sed 's/../&:/g; s/:$//' <<<"${FP^^}")"
say "Czekam, aż bramka zobaczy pudełko w sieci (mDNS, do 3 min)..."
m2s_box_adopt "$PW" "$ID" "$FP" "$PORT" || exit 1
say "Pudełko $ID przejęte przez bramkę (certyfikat przypięty, zgodny z odczytem z kabla)."

if [ "$KIND" = thread-br ]; then
  if [ -z "$THREAD" ]; then
    THREAD=none
    [ "$TTY" = 1 ] && yesno "Utworzyć nową sieć Thread na pudełku? (nie wybieraj, jeśli bramka ma już sieć z urządzeniami)" n && THREAD=new
  fi
  if [ "$THREAD" = new ]; then
    say "Tworzenie sieci Thread na pudełku i przekazanie jej kontrolerowi Matter (do kilku minut)..."
    m2s_panel "$PW" panel-thread "$ID" new >/dev/null || exit 1
  else
    say "Sieć Thread: wybierz w panelu (zakładka Radia) - nowa, przeniesiona z dongla albo z kopii bramki."
  fi
elif [ "$KIND" = zigbee-ncp ]; then
  if [ -z "$ZIGBEE" ]; then
    ZIGBEE=0
    [ "$TTY" = 1 ] && yesno "Używać tego pudełka jako radia Zigbee bramki?" t && ZIGBEE=1
  fi
  if [ "$ZIGBEE" = 1 ]; then
    m2s_panel "$PW" panel-zigbee "$ID" >/dev/null || exit 1
    case "$(m2s_env_get COMPOSE_FILE 2>/dev/null || true)" in
      *docker-compose.zigbee-ncp.yml*) say "Sieć Zigbee: pudełko dostanie ją z kopii bramki (albo utworzysz nową w panelu, zakładka Zigbee)." ;;
      *) say "Włącz jeszcze dodatek pudełka Zigbee z koordynatorem: sudo ./host/install.sh --zigbee=ncp (albo kreator)." ;;
    esac
  fi
elif [ "$KIND" = zigbee-rcp ]; then
  say "Pudełko Zigbee po Wi-Fi jest wycofane: działa z urządzeniami zasilanymi z sieci, ale urządzeń na baterii"
  say "nie da się przez nie sparować - do parowania radio przy USB (opis: instrukcja, „Zigbee”)."
  if [ -z "$ZIGBEE" ]; then
    ZIGBEE=0
    [ "$TTY" = 1 ] && yesno "Używać tego pudełka jako radia Zigbee bramki?" t && ZIGBEE=1
  fi
  if [ "$ZIGBEE" = 1 ]; then
    m2s_panel "$PW" panel-zigbee "$ID" >/dev/null || exit 1
    case "$(m2s_env_get COMPOSE_FILE 2>/dev/null || true)" in
      *zigbee-box*) ;;
      *) say "Włącz jeszcze dodatek pudełka Zigbee: sudo ./host/install.sh --zigbee=box (albo kreator)." ;;
    esac
  fi
fi
unset PW
say "Gotowe."

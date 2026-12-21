#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Przełącza tylko jedno radio na raz. W trybie --plan nie otwiera żadnego portu.
set -euo pipefail
set +x
umask 077
DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$DIR"
. host/lib-safe-io.sh
. host/lib-thread-mode.sh
. host/lib-radio-box.sh
. host/lib-usb-flash.sh
. host/lib-switch-radio.sh

usage() {
  cat <<'HELP'
sudo ./host/switch-radio.sh [--plan] [--radio=zigbee|thread] [--to=usb|wifi] [--port=/dev/...]
sudo ./host/switch-radio.sh --recover

Bez opcji skrypt pokaże dostępne porty i możliwe zmiany. Pracuje z tą samą płytką.
  --plan     Pokaż wykryte porty i możliwe kierunki. Bez otwierania USB i zmian.
  --radio    Zigbee z M2S-ZNCP albo Thread dla Matter. Jedno radio na raz.
  --to       Nowe połączenie. Domyślnie przeciwne do obecnego.
  --port     Port wybranej płytki. Dla USB → Wi-Fi musi to być port używany przez tę usługę.
  --recover  Wróć po przerwaniu ostatniej niedokończonej zmiany w tej instalacji.

Zigbee wymaga wcześniejszego przejęcia pudełka Wi-Fi w tej bramce.
Thread wymaga ESP32-C5/C6 z mostkiem USB-UART i zmiany firmware.
Przed zmianą powstaje kopia hosta. Na czas kopii i konfiguracji nastąpi przerwa w pracy usług.
HELP
}

ROLE="" TO="" REQUESTED="" PLAN=0 RECOVER=0
for arg in "$@"; do
  case "$arg" in
    --help|-h) usage; exit 0 ;;
    --plan|--list) PLAN=1 ;;
    --recover) RECOVER=1 ;;
    --radio=thread|--radio=zigbee) ROLE="${arg#*=}" ;;
    --to=usb|--to=wifi) TO="${arg#*=}" ;;
    --port=/dev/?*) REQUESTED="${arg#*=}" ;;
    *) usage >&2; exit 2 ;;
  esac
done
if ((RECOVER)) && [ "$#" != 1 ]; then die "Użyj --recover bez pozostałych opcji."; fi
for key in COMPOSE_FILE COMPOSE_PROFILES COMPOSE_PATH_SEPARATOR COMPOSE_ENV_FILES COMPOSE_PROJECT_NAME \
           COMPOSE_DISABLE_ENV_FILE RCP_DEVICE RCP_BAUDRATE ZIGBEE_DEVICE INFRA_IF M2S_VERSION; do
  if [[ -v "$key" ]]; then die "Usuń nadpisanie $key w powłoce. Skrypt korzysta z .env tej instalacji."; fi
done
[ -f .env ] && [ ! -L .env ] || die "Brak pliku .env działającej bramki."
if ((! PLAN)); then
  [ "$EUID" = 0 ] || die "Do wykonania zmiany użyj sudo."
  m2s_require_safe_layout
  exec 3<>/dev/tty || die "Potrzebny jest terminal."
  m2s_host_lock
  m2s_root_only_dir "$ROOT_BACKUP"
  if ((RECOVER)); then
    recover
    exit 0
  fi
  [ ! -e "$ACTIVE" ] || die "Została niedokończona zmiana. Uruchom sudo ./host/switch-radio.sh --recover."
fi

read_modes
show_ports
if ((PLAN)); then
  [ -z "$ROLE" ] || choose_direction
  if [ -n "$REQUESTED" ]; then
    find_port "$REQUESTED"
    echo "Wskazany port jest widoczny jako $PORT."
  fi
  echo "To podgląd konfiguracji i USB. Potwierdzenie firmware i tożsamości wymaga otwarcia wybranego portu."
  exit 0
fi
if [ -z "$ROLE" ]; then
  printf 'Które radio przełączyć? [1] Zigbee   [2] Thread dla Matter   [Enter] anuluj  ' >&3
  IFS= read -r answer <&3
  case "$answer" in
    1) ROLE=zigbee ;;
    2) ROLE=thread ;;
    '') exit 0 ;;
    *) die "Nieprawidłowy wybór." ;;
  esac
fi
choose_direction
choose_port
preflight
echo "Skrypt wykona kopię hosta, zatrzyma łącznik i sprawdzi wybraną płytkę."
echo "Otwarcie $PORT może zrestartować ESP. Podczas zmiany nie odłączaj płytki."
if [ "$ROLE" = thread ]; then
  echo "Potrzebna jest zmiana firmware i kopia całej pamięci flash. Każdy zapis wymaga osobnego potwierdzenia."
else
  echo "Sieć i parowania pozostaną na koordynatorze. Przed startem bramka porówna dane sieci i liczniki."
fi
printf 'Wpisz PRZELACZ, aby rozpocząć (Enter anuluje): ' >&3
IFS= read -r answer <&3
if [ "$answer" != PRZELACZ ]; then echo "Anulowano. Niczego nie zmieniono."; exit 0; fi

prepare_backup
trap 'on_exit "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
begin_change
if [ "$ROLE" = zigbee ]; then
  change_zigbee
else
  change_thread
fi
finish_change
echo "Gotowe. Radio $ROLE korzysta teraz z połączenia $TO. Kopie i poprzednie ustawienia są w $WORK."
if [ "$TO" = wifi ]; then echo "Zostaw zasilanie ESP. USB nie jest już potrzebne do komunikacji."; fi

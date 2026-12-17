#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Instalacja bramki jednym poleceniem. Bezpieczna do ponownego uruchomienia: niczego, co już
# istnieje (plik .env, sieć Thread, dane parowań), nie nadpisuje.
#
# Katalog projektu musi należeć do roota w całej ścieżce (zalecane: sudo git clone ... /opt/matter2supla):
# skrypty z host/ działają jako root, także z jednostek systemd uruchamianych przez panel WWW. Instalacja
# w katalogu domowym albo innym katalogu zwykłego użytkownika jest odrzucana z instrukcją przeniesienia.
#
# Użycie (w katalogu projektu, z podłączonym donglem albo z pudełkiem radiowym w sieci):
#   sudo ./host/install.sh [--lan] [--thread=usb|box] [--zigbee=usb|esp] [--fix-owner] [interfejs]
#     --fix-owner kod projektu i .env na właściciela root, bez zapisu dla grupy i innych (dane łącznika
#                 w config/ i data/ bez zmian) - tylko gdy katalogi nadrzędne już należą do roota
#     --lan       panel WWW dostępny z sieci lokalnej, z wylosowanym hasłem
#                 (bez tej opcji panel działa tylko na tym urządzeniu: 127.0.0.1:8099)
#     --zigbee=usb  także Zigbee z donglem USB (Sonoff ZBDongle-P) - reguła udev /dev/zigbee po nazwie produktu
#     --zigbee=esp  także Zigbee z drugą płytką ESP (ot_rcp + Ziggurat) - wymaga gotowych reguł udev
#                 /dev/thread-rcp i /dev/zigbee-rcp (host/99-zigbee.rules.example: płytki po gnieździe USB)
#     --thread=usb  radio Thread: dongle USB z firmware ot_rcp i kontener otbr
#     --thread=box  radio Thread: pudełko radiowe w sieci (ESP32 z Wi-Fi), bez dongla i bez otbr
#                 Domyślnie: dongle, jeśli jest podłączony (albo /dev/thread-rcp istnieje), w przeciwnym razie pudełko.
#                 W istniejącej instalacji tryb zostaje bez zmian (przełączenie: host/use-radio-box.sh).
#     interfejs   interfejs LAN; domyślnie ten z trasy domyślnej
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"

LAN=0; IFACE=""; ZIGBEE=""; THREAD=""; FIX_OWNER=0
for arg in "$@"; do
  case "$arg" in
    --lan) LAN=1 ;;
    --fix-owner) FIX_OWNER=1 ;;
    --thread=usb|--thread=box) THREAD="${arg#--thread=}" ;;
    --zigbee=usb|--zigbee=esp) ZIGBEE="${arg#--zigbee=}" ;;
    -*) echo "Nieznana opcja: $arg" >&2; exit 1 ;;
    *) IFACE="$arg" ;;
  esac
done
step() { echo; echo "== $*"; }
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
if [ "$FIX_OWNER" = 1 ]; then
  m2s_fix_layout "$DIR"
  echo "Właściciele w $DIR poprawieni (root, bez zapisu dla innych)."
fi
m2s_require_safe_layout

step "1/7 Interfejs sieciowy"
if [ -z "$IFACE" ] && [ -f .env ]; then IFACE="$(grep -E '^INFRA_IF=' .env | cut -d= -f2 || true)"; fi
[ -n "$IFACE" ] || IFACE="$(ip -o route show default | awk '{print $5; exit}')"
[ -n "$IFACE" ] && [ -d "/sys/class/net/$IFACE" ] || { echo "Nie znaleziono interfejsu LAN - podaj go jako argument (ip -br link)." >&2; exit 1; }
ADDRESS="$(ip -o -4 addr show dev "$IFACE" | awk '{print $4}' | cut -d/ -f1 | head -1)"
echo "Interfejs: $IFACE ${ADDRESS:+($ADDRESS)}"

step "2/7 Docker"
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1 || ! docker buildx version >/dev/null 2>&1; then
  command -v apt-get >/dev/null || { echo "Zainstaluj Dockera z wtyczkami compose i buildx, potem uruchom skrypt ponownie." >&2; exit 1; }
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  COMPOSE=docker-compose
  apt-cache show docker-compose-v2 >/dev/null 2>&1 && COMPOSE=docker-compose-v2   # Ubuntu
  apt-get install -y -qq docker.io docker-buildx "$COMPOSE"
  systemctl enable --now docker
fi
docker --version
# setpriv (util-linux): zlecenia z panelu zapisują pliki łącznika z jego prawami, nie jako root.
if ! command -v setpriv >/dev/null; then
  command -v apt-get >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq util-linux
  command -v setpriv >/dev/null || { echo "Brak polecenia setpriv (pakiet util-linux) - zainstaluj je i uruchom skrypt ponownie." >&2; exit 1; }
fi
# python3: wymiana plików z katalogami łącznika bez podążania za dowiązaniami (host/lib-safe-io.py).
if ! command -v python3 >/dev/null; then
  command -v apt-get >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-minimal
  command -v python3 >/dev/null || { echo "Brak python3 - zainstaluj go i uruchom skrypt ponownie." >&2; exit 1; }
fi

step "3/7 Radio Thread i ustawienia systemu"
if [ -f .env ]; then
  CURRENT_MODE="$(ensure_thread_profile)"
  if [ -n "$THREAD" ] && [ "$THREAD" != "$CURRENT_MODE" ]; then
    echo "Ta instalacja używa radia Thread w trybie „$CURRENT_MODE”; zmiana: sudo ./host/use-radio-box.sh (opis w skrypcie)." >&2
    exit 1
  fi
  THREAD="$CURRENT_MODE"
fi
if [ -z "$THREAD" ]; then
  ZIGBEE_PORT="$(readlink -f /dev/zigbee 2>/dev/null || true)"
  if [ -e /dev/thread-rcp ] || { ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true; } | grep -vxF "${ZIGBEE_PORT:-/brak}" | grep -q .; then
    THREAD=usb
  else
    THREAD=box
  fi
fi
if [ "$THREAD" = box ]; then
  echo "Radio Thread: pudełko radiowe w sieci (bez dongla USB i bez otbr)."
  ./host/setup-host.sh --box "$IFACE" >/dev/null && echo "Przyjmowanie tras do sieci Thread włączone (/etc/sysctl.d/60-otbr.conf)."
else
  echo "Radio Thread: dongle USB z otbr."
  ./host/setup-host.sh "$IFACE" >/dev/null && echo "Przekazywanie pakietów włączone (/etc/sysctl.d/60-otbr.conf)."
fi

step "4/7 Dongle Thread"
if [ "$ZIGBEE" = usb ] && [ ! -e /dev/zigbee ]; then
  # Dongle Zigbee po nazwie produktu (nie po numerze seryjnym) - reguła z przykładu, bez zmian.
  grep -v '^#' host/99-zigbee.rules.example | grep 'SYMLINK+="zigbee"' > /etc/udev/rules.d/99-zigbee.rules
  udevadm control --reload && udevadm trigger --subsystem-match=tty && sleep 1
  [ -e /dev/zigbee ] || { echo "Brak /dev/zigbee - dongle niepodłączony albo ma inną nazwę produktu; popraw /etc/udev/rules.d/99-zigbee.rules (opis w host/99-zigbee.rules.example)." >&2; exit 1; }
fi
if [ "$ZIGBEE" = esp ] && { [ ! -e /dev/zigbee-rcp ] || [ ! -e /dev/thread-rcp ]; }; then
  echo "Dwie płytki ESP rozróżnia tylko gniazdo USB: utwórz reguły /dev/thread-rcp i /dev/zigbee-rcp według" >&2
  echo "host/99-zigbee.rules.example, potem uruchom skrypt ponownie." >&2
  exit 1
fi
if [ "$ZIGBEE" = esp ] && [ "$(readlink -f /dev/thread-rcp)" = "$(readlink -f /dev/zigbee-rcp)" ]; then
  echo "/dev/thread-rcp i /dev/zigbee-rcp wskazują ten sam port - reguła po identyfikatorach łapie obie płytki;" >&2
  echo "zastąp ją regułami po gnieździe USB (host/99-zigbee.rules.example)." >&2
  exit 1
fi
[ "$ZIGBEE" = usb ] && echo "Dongle Zigbee: /dev/zigbee -> $(readlink /dev/zigbee)"
[ "$ZIGBEE" = esp ] && echo "Płytka Zigbee: /dev/zigbee-rcp -> $(readlink /dev/zigbee-rcp)"
if [ "$THREAD" = box ]; then
  echo "Pominięte - radiem Thread jest pudełko w sieci."
elif [ ! -e /dev/thread-rcp ]; then
  # Porty z nazwą Zigbee nie są kandydatami na dongle Thread.
  ZIGBEE_PORT="$(readlink -f /dev/zigbee 2>/dev/null || true)"
  mapfile -t PORTS < <(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | grep -vxF "${ZIGBEE_PORT:-/brak}" || true)
  if [ "${#PORTS[@]}" -ne 1 ]; then
    echo "Znaleziono ${#PORTS[@]} portów szeregowych USB (${PORTS[*]:-brak}). Zostaw podłączony tylko dongle" >&2
    echo "albo utwórz regułę ręcznie według host/99-thread-rcp.rules.example, potem uruchom skrypt ponownie." >&2
    exit 1
  fi
  VID="$(udevadm info -q property -n "${PORTS[0]}" | sed -n 's/^ID_VENDOR_ID=//p')"
  PID="$(udevadm info -q property -n "${PORTS[0]}" | sed -n 's/^ID_MODEL_ID=//p')"
  [ -n "$VID" ] && [ -n "$PID" ] || { echo "Nie udało się odczytać identyfikatorów USB portu ${PORTS[0]}." >&2; exit 1; }
  echo "SUBSYSTEM==\"tty\", ATTRS{idVendor}==\"$VID\", ATTRS{idProduct}==\"$PID\", SYMLINK+=\"thread-rcp\"" \
    > /etc/udev/rules.d/99-thread-rcp.rules
  udevadm control --reload && udevadm trigger --subsystem-match=tty && sleep 1
fi
if [ "$THREAD" = usb ]; then
  [ -e /dev/thread-rcp ] || { echo "Brak /dev/thread-rcp mimo reguły udev." >&2; exit 1; }
  echo "Dongle: /dev/thread-rcp -> $(readlink /dev/thread-rcp)"
fi

step "5/7 Bluetooth (potrzebny do parowania nowych urządzeń)"
BLUETOOTH=0
if [ -d /sys/class/bluetooth/hci0 ]; then
  if ! command -v bluetoothctl >/dev/null && command -v apt-get >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq bluez
  fi
  command -v rfkill >/dev/null && rfkill unblock bluetooth || true
  systemctl enable --now bluetooth >/dev/null 2>&1 || true
  BLUETOOTH=1
  echo "Adapter Bluetooth: jest."
else
  echo "Brak adaptera Bluetooth - parowanie tylko urządzeń udostępnionych z innej aplikacji."
fi

step "6/7 Konfiguracja"
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|^INFRA_IF=.*|INFRA_IF=$IFACE|" .env
  set_thread_mode "$THREAD"
  ADDONS="docker-compose.yml"
  [ "$BLUETOOTH" = 1 ] && ADDONS="$ADDONS:docker-compose.bluetooth.yml"
  [ -n "$ZIGBEE" ] && ADDONS="$ADDONS:docker-compose.zigbee-$ZIGBEE.yml"
  if [ "$ADDONS" != docker-compose.yml ]; then
    printf '\n# Dodatki (Bluetooth, Zigbee)\nCOMPOSE_FILE=%s\n' "$ADDONS" >> .env
  fi
  if [ "$LAN" = 1 ]; then
    PASSWORD="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20)"
    sed -i "s|^M2S_WEB_PASSWORD=.*|M2S_WEB_PASSWORD=$PASSWORD|" .env
  fi
  chmod 600 .env
  echo "Utworzono .env."
else
  echo ".env już istnieje - bez zmian."
  if [ -n "$ZIGBEE" ] && ! grep -q "^COMPOSE_FILE=.*docker-compose.zigbee-$ZIGBEE.yml" .env; then
    if grep -q '^COMPOSE_FILE=' .env; then
      sed -i "s|^COMPOSE_FILE=.*|&:docker-compose.zigbee-$ZIGBEE.yml|" .env
    else
      printf '\n# Dodatek Zigbee\nCOMPOSE_FILE=docker-compose.yml:docker-compose.zigbee-%s.yml\n' "$ZIGBEE" >> .env
    fi
    echo "Dopisano dodatek Zigbee do COMPOSE_FILE w .env."
  fi
fi
mkdir -p data/otbr data/matter data/supla data/bridge data/zigbee
chown -h 0:0 data data/otbr && chmod go-w data data/otbr   # katalogi, w których skrypty hosta piszą jako root
chown -R -h 1000:1000 data/matter data/supla data/bridge data/zigbee config
chmod 700 data/zigbee
m2s_bridge_mkdir config/supla 700
if ! m2s_bridge_exists config/devices.yaml; then
  # Odczyt wzoru i zapis bez podążania za dowiązaniami (config/ należy do łącznika).
  WEB_ADDRESS=""
  [ "$LAN" = 1 ] && WEB_ADDRESS="$ADDRESS"
  m2s_bridge_read config/devices.example.yaml \
    | if [ -n "$WEB_ADDRESS" ]; then sed "/^web:/,/^[a-z]/ s|^  host: .*|  host: $WEB_ADDRESS|"; else cat; fi \
    | m2s_bridge_write config/devices.yaml 644
  echo "Utworzono config/devices.yaml."
else
  echo "config/devices.yaml już istnieje - bez zmian."
fi
m2s_backup_dir backups   # root:1000 0750 - łącznik tylko czyta kopie (host/lib-safe-io.sh)

step "7/7 Sieć Thread i start usług (pierwsza budowa obrazów trwa kilka-kilkanaście minut)"
./host/init-thread.sh
./host/install-backup-timer.sh daily 14 >/dev/null && echo "Codzienna kopia zapasowa: włączona (03:30, 14 kopii)."

WEB_HOST="$(m2s_bridge_read config/devices.yaml | sed -n '/^web:/,/^[a-z]/ s/^  host: *//p' | head -1)"
PASSWORD="$(grep -E '^M2S_WEB_PASSWORD=' .env | cut -d= -f2)"
echo
echo "Gotowe. Panel: http://${WEB_HOST:-127.0.0.1}:8099"
if [ -n "$PASSWORD" ]; then
  echo "Hasło panelu jest w pliku $DIR/.env (M2S_WEB_PASSWORD)."
elif [ "${WEB_HOST:-127.0.0.1}" = "127.0.0.1" ]; then
  echo "Panel działa tylko lokalnie; z innego komputera: ssh -L 8099:127.0.0.1:8099 <ten-host>"
fi
if [ "$THREAD" = box ]; then
  echo "W panelu: zakładka „Radia” - przejmij pudełko i utwórz sieć Thread; potem wpisz konto SUPLA i sparuj urządzenia."
else
  echo "W panelu: wpisz konto SUPLA, potem sparuj urządzenia."
fi

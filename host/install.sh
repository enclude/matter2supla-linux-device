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
#   sudo ./host/install.sh [--lan] [--thread=usb|box] [--zigbee=ncp|ncp-usb|usb|esp] [interfejs]
#     --lan       panel WWW dostępny z sieci lokalnej (https://<adres>:8099), z wylosowanym hasłem
#                 (bez tej opcji panel działa tylko na tym urządzeniu: 127.0.0.1:8099)
#     --zigbee=ncp  także Zigbee z pudełkiem Zigbee z koordynatorem w Wi-Fi (ESP32-C5/C6, wybór w panelu)
#     --zigbee=ncp-usb  także Zigbee z płytką ESP z firmware pudełka Zigbee z koordynatorem przy USB
#                 (port: --zigbee-device albo reguła udev /dev/zigbee)
#     --zigbee=usb  także Zigbee z donglem USB (Sonoff ZBDongle-P) - reguła udev /dev/zigbee po nazwie produktu
#     --zigbee=esp  także Zigbee z drugą płytką ESP (ot_rcp + Ziggurat) - wymaga gotowych reguł udev
#                 /dev/thread-rcp i /dev/zigbee-rcp (host/99-zigbee.rules.example: płytki po gnieździe USB)
#     --zigbee=none  bez Zigbee
#     --thread=usb  radio Thread: dongle USB z firmware ot_rcp i kontener otbr
#     --thread=box  radio Thread: pudełko radiowe w sieci (ESP32 z Wi-Fi), bez dongla i bez otbr
#                 Domyślnie: dongle, jeśli jest podłączony (albo /dev/thread-rcp istnieje), w przeciwnym razie pudełko.
#                 W istniejącej instalacji tryb zostaje bez zmian (przełączenie: host/use-radio-box.sh).
#     interfejs   interfejs LAN; domyślnie ten z trasy domyślnej
#   Opcje dla kreatora (host/wizard.sh) i instalacji bez pytań; w istniejącym .env zmieniają tylko swoje ustawienie:
#     --thread-device=ŚCIEŻKA  stała ścieżka dongla Thread (np. /dev/serial/by-id/...) zamiast reguły udev
#     --zigbee-device=ŚCIEŻKA  stała ścieżka radia Zigbee (dongla albo płytki ESP) zamiast reguły udev
#     --zigbee-radio=znp|ezsp  rodzaj dongla Zigbee (Z-Stack albo Silicon Labs)
#     --bluetooth=host|phone|none  parowanie: adapter tego komputera, telefon (panel w LAN) albo bez Bluetootha
#                              (domyślnie w nowej instalacji: adapter, jeśli jest)
#     --backup=GG:MM|off       godzina codziennej kopii zapasowej (domyślnie 03:30) albo bez harmonogramu
#     --host-maintenance=on|off  zlecenia odtworzenia i stanu początkowego z panelu (M2S_HOST_MAINTENANCE)
#     --panel-update=on|off    przycisk „Aktualizuj” w panelu: najnowsze wydanie, z kopią i wycofaniem (M2S_PANEL_UPDATE)
#     --update-check=on|off    sprawdzanie nowych wydań przez łącznik (tylko przy tworzeniu config/devices.yaml)
#     --channel-deletion=auto|on|off  usuwanie kanałów w SUPLA Cloud (M2S_CHANNEL_DELETION; auto = bez wpisu)
#     --secrets-stdin          ze standardowego wejścia wiersze KLUCZ=wartość: M2S_WEB_PASSWORD, SUPLA_SERVER,
#                              SUPLA_MAIL - sekrety nie trafiają do argumentów procesu (widocznych dla wszystkich)
# Kody wyjścia: 0 - gotowe, 1 - błąd w trakcie (komunikat mówi, w którym kroku), 2 - złe opcje.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"

LAN=0; IFACE=""; ZIGBEE=""; THREAD=""; THREAD_DEVICE=""; ZIGBEE_DEVICE=""; ZIGBEE_RADIO=""; BLUETOOTH_MODE=""
BACKUP=""; MAINTENANCE=""; PANEL_UPDATE=""; UPDATE_CHECK=""; DELETION=""; SECRETS=0
bad_value() { echo "Zła wartość opcji: $(printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9=:/._-' '?')" >&2; exit 2; }
for arg in "$@"; do
  case "$arg" in
    --lan) LAN=1 ;;
    --thread=usb|--thread=box) THREAD="${arg#--thread=}" ;;
    --zigbee=usb|--zigbee=esp|--zigbee=box|--zigbee=ncp|--zigbee=ncp-usb|--zigbee=none) ZIGBEE="${arg#--zigbee=}" ;;
    --thread-device=*) THREAD_DEVICE="${arg#*=}" ;;
    --zigbee-device=*) ZIGBEE_DEVICE="${arg#*=}" ;;
    --zigbee-radio=znp|--zigbee-radio=ezsp) ZIGBEE_RADIO="${arg#*=}" ;;
    --bluetooth=host|--bluetooth=phone|--bluetooth=none) BLUETOOTH_MODE="${arg#*=}" ;;
    --backup=off) BACKUP=off ;;
    --backup=*) [[ "${arg#*=}" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || bad_value "$arg"; BACKUP="${arg#*=}" ;;
    --host-maintenance=on|--host-maintenance=off) MAINTENANCE="${arg#*=}" ;;
    --panel-update=on|--panel-update=off) PANEL_UPDATE="${arg#*=}" ;;
    --update-check=on|--update-check=off) UPDATE_CHECK="${arg#*=}" ;;
    --channel-deletion=auto|--channel-deletion=on|--channel-deletion=off) DELETION="${arg#*=}" ;;
    --secrets-stdin) SECRETS=1 ;;
    --*=*) bad_value "$arg" ;;
    -*) echo "Nieznana opcja: $arg" >&2; exit 2 ;;
    *) IFACE="$arg" ;;
  esac
done
for path in "$THREAD_DEVICE" "$ZIGBEE_DEVICE"; do
  if [ -n "$path" ] && { ! [[ "$path" =~ ^/[A-Za-z0-9._:/+@=-]+$ ]] || [[ "$path" == *..* ]]; }; then bad_value "$path"; fi
done
[ -z "$ZIGBEE_DEVICE" ] || [ "$ZIGBEE" = usb ] || [ "$ZIGBEE" = esp ] || [ "$ZIGBEE" = ncp-usb ] || { echo "--zigbee-device wymaga --zigbee=usb, esp albo ncp-usb" >&2; exit 2; }
NEW_PASSWORD=""; NEW_SUPLA_SERVER=""; NEW_SUPLA_MAIL=""
if [ "$SECRETS" = 1 ]; then
  # Wiersze KLUCZ=wartość. Treści wierszy nie wypisujemy (to sekrety); dalej standardowe wejście z /dev/null.
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      M2S_WEB_PASSWORD=*) NEW_PASSWORD="${line#*=}" ;;
      SUPLA_SERVER=*) NEW_SUPLA_SERVER="${line#*=}" ;;
      SUPLA_MAIL=*) NEW_SUPLA_MAIL="${line#*=}" ;;
      ''|'#'*) ;;
      *) echo "--secrets-stdin: nieznany klucz $(printf '%s' "${line%%=*}" | LC_ALL=C tr -c 'A-Za-z0-9_' '?')" >&2; exit 2 ;;
    esac
  done
  exec </dev/null
fi
# Wartości trafiają do .env bez cudzysłowów (tak czytają je docker compose i skrypty hosta): bez spacji,
# cudzysłowów, znaków sterujących i znaków $ # \ `.
ENV_UNSAFE='[[:space:][:cntrl:]"'"'"'$#`\\]'
env_value_ok() { ! [[ "$1" =~ $ENV_UNSAFE ]]; }   # bez grep i <<<: sekret nie trafia do innego procesu ani pliku
if [ -n "$NEW_PASSWORD" ] && { [ "${#NEW_PASSWORD}" -lt 10 ] || [ "${#NEW_PASSWORD}" -gt 128 ] || ! env_value_ok "$NEW_PASSWORD"; }; then
  echo "Hasło panelu: 10-128 znaków, bez spacji, cudzysłowów i znaków \$ # \\ \`" >&2; exit 2
fi
if [ -n "$NEW_SUPLA_SERVER" ] && ! [[ "$NEW_SUPLA_SERVER" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,62}[A-Za-z0-9])?$ ]]; then
  echo "Serwer SUPLA: sama nazwa hosta, np. svr1.supla.org" >&2; exit 2
fi
if [ -n "$NEW_SUPLA_SERVER" ] && [ -z "$NEW_SUPLA_MAIL" ]; then
  echo "Podaj e-mail konta SUPLA albo pozostaw oba pola puste." >&2; exit 2
fi
if [ -n "$NEW_SUPLA_MAIL" ] && { [ "${#NEW_SUPLA_MAIL}" -gt 254 ] || ! env_value_ok "$NEW_SUPLA_MAIL" || ! [[ "$NEW_SUPLA_MAIL" =~ ^[^@]+@[^@]+\.[^@]+$ ]]; }; then
  echo "Adres e-mail konta SUPLA wygląda na niepoprawny" >&2; exit 2
fi
step() { echo; echo "== $*"; }
release_version() {   # X.Y.Z, gdy pliki projektu to wydanie (tag vX.Y.Z w repozytorium); edge dla innej wersji
  # z repozytorium; pusto bez .git (archiwum) - wtedy compose bierze `latest`. Git jak w host/update.sh:
  # repozytorium roota, bez poleceń z jego konfiguracji.
  local tag
  [ -d .git ] && command -v git >/dev/null || return 0
  tag="$(git -c safe.directory="$DIR" -c core.fsmonitor= -c core.hooksPath=/dev/null -C "$DIR" \
           describe --tags --exact-match --match 'v[0-9]*' HEAD 2>/dev/null || true)"
  if [[ "$tag" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]]; then echo "${BASH_REMATCH[1]}"; else echo edge; fi
}
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout

SYSFS="${M2S_SYSFS:-/sys}"
step "1/7 Interfejs sieciowy"
if [ -z "$IFACE" ] && [ -f .env ]; then IFACE="$(grep -E '^INFRA_IF=' .env | cut -d= -f2 || true)"; fi
[ -n "$IFACE" ] || IFACE="$(ip -o route show default | awk '{print $5; exit}')"
[ -n "$IFACE" ] && [ -d "$SYSFS/class/net/$IFACE" ] || { echo "Nie znaleziono interfejsu LAN - podaj go jako argument (ip -br link)." >&2; exit 1; }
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
# python3 z ctypes i tarfile: wymiana plików z katalogami łącznika bez podążania za dowiązaniami
# (host/lib-safe-io.py; python3-minimal nie ma ctypes, a bez niego pomocnik odmawia pracy).
if ! python3 -I -S -c 'import ctypes, tarfile, fnmatch, secrets' >/dev/null 2>&1; then
  command -v apt-get >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3
  python3 -I -S -c 'import ctypes, tarfile' >/dev/null 2>&1 \
    || { echo "Brak python3 z modułami ctypes i tarfile - zainstaluj pakiet python3 i uruchom skrypt ponownie." >&2; exit 1; }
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
  ZIGBEE_PORT="$(readlink -f "${ZIGBEE_DEVICE:-/dev/zigbee}" 2>/dev/null || true)"
  if [ -e /dev/thread-rcp ] || { ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true; } | grep -vxF "${ZIGBEE_PORT:-/brak}" | grep -q .; then
    THREAD=usb
  else
    THREAD=box
  fi
fi
if [ "$THREAD" = box ]; then
  echo "Radio Thread: pudełko radiowe w sieci (bez dongla USB i bez otbr)."
  ./host/setup-host.sh --box "$IFACE" || echo "UWAGA: sprawdź trasę Thread w zakładce Radia." >&2
else
  echo "Radio Thread: dongle USB z otbr."
  ./host/setup-host.sh "$IFACE" >/dev/null && echo "Przekazywanie pakietów włączone (/etc/sysctl.d/60-otbr.conf)."
fi

step "4/7 Porty radia USB"
# Ścieżka podana przez kreator (stała nazwa z /dev/serial/by-id albo by-path) zastępuje regułę udev.
port_must_exist() { [ -e "$1" ] || { echo "Brak $1 - radio odłączone? Podłącz je i uruchom skrypt ponownie." >&2; exit 1; }; }
if [ "$ZIGBEE" = usb ] && [ -n "$ZIGBEE_DEVICE" ]; then
  port_must_exist "$ZIGBEE_DEVICE"
  echo "Dongle Zigbee: $ZIGBEE_DEVICE -> $(readlink -f "$ZIGBEE_DEVICE")"
elif [ "$ZIGBEE" = usb ]; then
  if [ ! -e /dev/zigbee ]; then
    # Dongle Zigbee po nazwie produktu (nie po numerze seryjnym) - reguła z przykładu, bez zmian.
    grep -v '^#' host/99-zigbee.rules.example | grep 'SYMLINK+="zigbee"' > /etc/udev/rules.d/99-zigbee.rules
    udevadm control --reload && udevadm trigger --subsystem-match=tty && sleep 1
    [ -e /dev/zigbee ] || { echo "Brak /dev/zigbee - dongle niepodłączony albo ma inną nazwę produktu; popraw /etc/udev/rules.d/99-zigbee.rules (opis w host/99-zigbee.rules.example)." >&2; exit 1; }
  fi
  echo "Dongle Zigbee: /dev/zigbee -> $(readlink /dev/zigbee)"
fi
if [ "$ZIGBEE" = esp ]; then
  ZIGBEE_PORT_PATH="${ZIGBEE_DEVICE:-/dev/zigbee-rcp}"
  THREAD_PORT_PATH="${THREAD_DEVICE:-/dev/thread-rcp}"
  if [ -z "$ZIGBEE_DEVICE" ] && { [ ! -e /dev/zigbee-rcp ] || { [ "$THREAD" = usb ] && [ -z "$THREAD_DEVICE" ] && [ ! -e /dev/thread-rcp ]; }; }; then
    echo "Dwie płytki ESP rozróżnia tylko gniazdo USB: utwórz reguły /dev/thread-rcp i /dev/zigbee-rcp według" >&2
    echo "host/99-zigbee.rules.example (albo użyj kreatora: sudo ./host/wizard.sh), potem uruchom skrypt ponownie." >&2
    exit 1
  fi
  port_must_exist "$ZIGBEE_PORT_PATH"
  if [ "$THREAD" = usb ] && [ -e "$THREAD_PORT_PATH" ] && [ "$(readlink -f "$THREAD_PORT_PATH")" = "$(readlink -f "$ZIGBEE_PORT_PATH")" ]; then
    echo "Radio Thread ($THREAD_PORT_PATH) i Zigbee ($ZIGBEE_PORT_PATH) wskazują ten sam port - reguła po identyfikatorach" >&2
    echo "łapie obie płytki; zastąp ją regułami po gnieździe USB (host/99-zigbee.rules.example) albo użyj kreatora." >&2
    exit 1
  fi
  echo "Płytka Zigbee: $ZIGBEE_PORT_PATH -> $(readlink -f "$ZIGBEE_PORT_PATH")"
fi
if [ "$ZIGBEE" = ncp-usb ]; then
  port_must_exist "${ZIGBEE_DEVICE:-/dev/zigbee}"
  echo "Płytka Zigbee z koordynatorem: ${ZIGBEE_DEVICE:-/dev/zigbee} -> $(readlink -f "${ZIGBEE_DEVICE:-/dev/zigbee}")"
fi
if [ "$ZIGBEE" = ncp ]; then
  echo "Radio Zigbee: pudełko Zigbee z koordynatorem w sieci Wi-Fi (przejęcie i wybór w panelu, zakładka Radia)."
fi
if [ "$ZIGBEE" = box ]; then
  # Pudełko Zigbee po Wi-Fi (zigbee-rcp) wycofane z kreatora i strony wgrywania 2026-12-18; opcja działa dalej
  # dla istniejących instalacji, ale nie jest już oferowana.
  echo "UWAGA: --zigbee=box (pudełko Zigbee po Wi-Fi) jest wycofane: urządzenia na baterii nie dają się przez nie" >&2
  echo "sparować, a łącze zrywa się przy parowaniu. Urządzenia zasilane z sieci działają dalej; do parowania i urządzeń" >&2
  echo "na baterii pudełko Zigbee z koordynatorem (--zigbee=ncp) albo radio przy USB (--zigbee=usb albo --zigbee=esp). Opis: https://enclude.github.io/matter2supla-linux-device/instrukcja/zigbee/" >&2
  echo "Radio Zigbee: pudełko w sieci Wi-Fi (wybór w panelu, zakładka Radia)."
fi
if [ "$THREAD" = box ]; then
  echo "Dongle Thread: pominięte - radiem Thread jest pudełko w sieci."
elif [ -n "$THREAD_DEVICE" ]; then
  port_must_exist "$THREAD_DEVICE"
  echo "Dongle Thread: $THREAD_DEVICE -> $(readlink -f "$THREAD_DEVICE")"
elif [ ! -e /dev/thread-rcp ] && [ -z "$(m2s_env_get RCP_DEVICE 2>/dev/null | grep -v '^/dev/thread-rcp$' || true)" ]; then
  # Porty z nazwą Zigbee nie są kandydatami na dongle Thread.
  ZIGBEE_PORT="$(readlink -f "${ZIGBEE_DEVICE:-/dev/zigbee}" 2>/dev/null || true)"
  mapfile -t PORTS < <(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | grep -vxF "${ZIGBEE_PORT:-/brak}" || true)
  if [ "${#PORTS[@]}" -ne 1 ]; then
    echo "Znaleziono ${#PORTS[@]} portów szeregowych USB (${PORTS[*]:-brak}). Zostaw podłączony tylko dongle," >&2
    echo "wybierz port w kreatorze (sudo ./host/wizard.sh) albo utwórz regułę ręcznie według" >&2
    echo "host/99-thread-rcp.rules.example, potem uruchom skrypt ponownie." >&2
    exit 1
  fi
  VID="$(udevadm info -q property -n "${PORTS[0]}" | sed -n 's/^ID_VENDOR_ID=//p')"
  PID="$(udevadm info -q property -n "${PORTS[0]}" | sed -n 's/^ID_MODEL_ID=//p')"
  [ -n "$VID" ] && [ -n "$PID" ] || { echo "Nie udało się odczytać identyfikatorów USB portu ${PORTS[0]}." >&2; exit 1; }
  echo "SUBSYSTEM==\"tty\", ATTRS{idVendor}==\"$VID\", ATTRS{idProduct}==\"$PID\", SYMLINK+=\"thread-rcp\"" \
    > /etc/udev/rules.d/99-thread-rcp.rules
  udevadm control --reload && udevadm trigger --subsystem-match=tty && sleep 1
fi
if [ "$THREAD" = usb ] && [ -z "$THREAD_DEVICE" ]; then
  CONFIGURED_RCP="$(m2s_env_get RCP_DEVICE 2>/dev/null || true)"
  CONFIGURED_RCP="${CONFIGURED_RCP:-/dev/thread-rcp}"
  [ -e "$CONFIGURED_RCP" ] || { echo "Brak $CONFIGURED_RCP mimo reguły udev." >&2; exit 1; }
  echo "Dongle Thread: $CONFIGURED_RCP -> $(readlink -f "$CONFIGURED_RCP")"
fi

step "5/7 Bluetooth (potrzebny do parowania nowych urządzeń)"
HAS_ADAPTER=0
[ -d "$SYSFS/class/bluetooth/hci0" ] && HAS_ADAPTER=1
if [ -z "$BLUETOOTH_MODE" ] && [ ! -f .env ]; then
  BLUETOOTH_MODE=none
  [ "$HAS_ADAPTER" = 1 ] && BLUETOOTH_MODE=host
fi
case "${BLUETOOTH_MODE:-keep}" in
  host|keep)
    if [ "$HAS_ADAPTER" = 1 ]; then
      if ! command -v bluetoothctl >/dev/null && command -v apt-get >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq bluez
      fi
      command -v rfkill >/dev/null && rfkill unblock bluetooth || true
      systemctl enable --now bluetooth >/dev/null 2>&1 || true
      echo "Adapter Bluetooth: jest${BLUETOOTH_MODE:+ - parowanie przez adapter tego komputera}."
    elif [ "$BLUETOOTH_MODE" = host ]; then
      echo "UWAGA: brak adaptera Bluetooth (/sys/class/bluetooth/hci0) - parowanie przez Bluetooth nie zadziała," >&2
      echo "       dopóki go nie podłączysz (albo wybierz parowanie przez telefon: --bluetooth=phone)." >&2
    else
      echo "Brak adaptera Bluetooth."
    fi ;;
  phone) echo "Parowanie przez Bluetooth telefonu (Chrome na Androidzie, panel po HTTPS w sieci lokalnej)." ;;
  none) echo "Bez Bluetootha - parowanie tylko urządzeń udostępnionych z innej aplikacji (albo Matter over Wi-Fi)." ;;
esac

step "6/7 Konfiguracja"
env_set() {   # env_set KLUCZ wartość: podmienia (pierwsze wystąpienie, kolejne usuwa) albo dopisuje wiersz w .env.
  # Wartość przez środowisko awk (nie w argumentach - te widzi każdy w /proc/*/cmdline), zapis przez mv.
  M2S_KEY="$1" M2S_VALUE="$2" awk 'BEGIN { k = ENVIRON["M2S_KEY"]; v = ENVIRON["M2S_VALUE"] }
    index($0, k "=") == 1 { if (!done) print k "=" v; done = 1; next } { print }
    END { if (!done) print k "=" v }' .env | m2s_root_write .env 600
}
env_unset() { M2S_KEY="$1" awk 'index($0, ENVIRON["M2S_KEY"] "=") != 1' .env | m2s_root_write .env 600; }
compose_files() {   # bieżąca lista COMPOSE_FILE z .env po zmianach z opcji --bluetooth i --zigbee
  local current item out="docker-compose.yml"
  current="$(m2s_env_get COMPOSE_FILE 2>/dev/null || true)"
  for item in ${current//:/ }; do
    case "$item" in
      docker-compose.yml) continue ;;
      docker-compose.bluetooth.yml|docker-compose.ble-proxy.yml) [ -n "$BLUETOOTH_MODE" ] && continue ;;
      docker-compose.zigbee-*.yml) [ -n "$ZIGBEE" ] && continue ;;
    esac
    out="$out:$item"
  done
  case "$BLUETOOTH_MODE" in
    host) out="$out:docker-compose.bluetooth.yml" ;;
    phone) out="$out:docker-compose.ble-proxy.yml" ;;
  esac
  case "$ZIGBEE" in usb|esp|box|ncp|ncp-usb) out="$out:docker-compose.zigbee-$ZIGBEE.yml" ;; esac
  echo "$out"
}
random_password() { head -c 18 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20; }
if [ ! -f .env ]; then
  install -m 600 -o 0 -g 0 .env.example .env   # od razu 0600: za chwilę trafi tu hasło panelu
  env_set INFRA_IF "$IFACE"
  # Obrazy w wersji pobranych plików: bez M2S_VERSION compose bierze `latest` (ostatnie wydanie), a klon
  # gałęzi main bywa od niego nowszy - nowe pliki compose i skrypty ze starymi obrazami.
  IMAGE_VERSION="$(release_version)"
  if [ -n "$IMAGE_VERSION" ]; then
    printf '\n# Wersja obrazów bridge i supla (host/update.sh zmienia ją przy aktualizacji)\nM2S_VERSION=%s\n' "$IMAGE_VERSION" >> .env
    case "$IMAGE_VERSION" in
      edge) echo "UWAGA: pliki projektu nie są wydaniem (gałąź main) - obrazy w wersji rozwojowej (M2S_VERSION=edge)." >&2
            echo "       Przejście na najnowsze wydanie (pliki i obrazy): sudo ./host/update.sh" >&2 ;;
      *) echo "Wersja: $IMAGE_VERSION (obrazy bridge i supla w tej samej wersji co pliki projektu)." ;;
    esac
  fi
  set_thread_mode "$THREAD"
  ADDONS="$(compose_files)"
  if [ "$ADDONS" != docker-compose.yml ]; then
    printf '\n# Dodatki (Bluetooth, Zigbee)\nCOMPOSE_FILE=%s\n' "$ADDONS" >> .env
  fi
  if [ "$LAN" = 1 ] && [ -z "$NEW_PASSWORD" ]; then
    env_set M2S_WEB_PASSWORD "$(random_password)"
  fi
  chmod 600 .env
  echo "Utworzono .env."
else
  echo ".env już istnieje - zostaje (najwyżej z dopisanymi brakującymi ustawieniami i zmianami z podanych opcji)."
  # Starsze instalacje (i .env przeniesiony z kopii przez host/restore.sh) nie mają M2S_VERSION: compose
  # wziąłby `latest`, a nie wersję tych plików projektu.
  IMAGE_VERSION="$(release_version)"
  if [ -n "$IMAGE_VERSION" ] && [ -z "$(m2s_env_get M2S_VERSION || true)" ]; then
    { [ -z "$(tail -c1 .env)" ] || echo; printf 'M2S_VERSION=%s\n' "$IMAGE_VERSION"; } >> .env
    echo "Plik .env: dopisano M2S_VERSION=$IMAGE_VERSION (wersja plików projektu)."
  fi
  if [ -n "$ZIGBEE$BLUETOOTH_MODE" ]; then
    ADDONS="$(compose_files)"
    if [ "$ADDONS" != "$(m2s_env_get COMPOSE_FILE 2>/dev/null || echo docker-compose.yml)" ]; then
      env_set COMPOSE_FILE "$ADDONS"
      echo "Plik .env: COMPOSE_FILE=$ADDONS"
    fi
  fi
fi
# Zmiany z opcji (kreator): tylko podane ustawienia, reszta .env bez zmian.
[ -n "$THREAD_DEVICE" ] && env_set RCP_DEVICE "$THREAD_DEVICE"
{ [ "$ZIGBEE" = usb ] || [ "$ZIGBEE" = ncp-usb ]; } && [ -n "$ZIGBEE_DEVICE" ] && env_set ZIGBEE_DEVICE "$ZIGBEE_DEVICE"
[ "$ZIGBEE" = esp ] && [ -n "$ZIGBEE_DEVICE" ] && env_set ZIGBEE_RCP_DEVICE "$ZIGBEE_DEVICE"
[ -n "$ZIGBEE_RADIO" ] && env_set M2S_ZIGBEE_RADIO "$ZIGBEE_RADIO"
if [ -n "$NEW_PASSWORD" ]; then env_set M2S_WEB_PASSWORD "$NEW_PASSWORD"; echo "Plik .env: hasło panelu zapisane (M2S_WEB_PASSWORD)."; fi
if [ -n "$NEW_SUPLA_MAIL" ]; then
  env_set SUPLA_SERVER "$NEW_SUPLA_SERVER"
  env_set SUPLA_MAIL "$NEW_SUPLA_MAIL"
  echo "Plik .env: konto SUPLA zapisane."
fi
case "$MAINTENANCE" in
  on) env_set M2S_HOST_MAINTENANCE 1 ;;
  off) env_unset M2S_HOST_MAINTENANCE ;;
esac
case "$PANEL_UPDATE" in
  on) env_set M2S_PANEL_UPDATE 1 ;;
  off) env_unset M2S_PANEL_UPDATE ;;
esac
case "$DELETION" in
  on|off) env_set M2S_CHANNEL_DELETION "$DELETION" ;;
  auto) env_unset M2S_CHANNEL_DELETION ;;
esac
unset NEW_PASSWORD
if [ "$BLUETOOTH_MODE" = phone ] && [ "$LAN" != 1 ] && ! m2s_bridge_exists config/devices.yaml; then
  echo "UWAGA: parowanie przez telefon wymaga panelu w sieci lokalnej (--lan) - bez tego telefon nie otworzy panelu." >&2
fi
# config/ nie ma w repozytorium (katalog łącznika) - na czystej instalacji trzeba go założyć.
mkdir -p data/otbr data/matter data/supla data/bridge data/zigbee config
chown -h 0:0 data data/otbr && chmod go-w data data/otbr   # katalogi, w których skrypty hosta piszą jako root
m2s_chown_bridge data/matter data/supla data/bridge data/zigbee config
chmod 700 data/zigbee
m2s_bridge_mkdir config/supla 700
if ! m2s_bridge_exists config/devices.yaml; then
  # Odczyt wzoru i zapis bez podążania za dowiązaniami (config/ należy do łącznika).
  WEB_ADDRESS=""
  [ "$LAN" = 1 ] && WEB_ADDRESS="$ADDRESS"
  cat devices.example.yaml \
    | if [ -n "$WEB_ADDRESS" ]; then sed "/^web:/,/^[a-z]/ s|^  host: .*|  host: $WEB_ADDRESS|"; else cat; fi \
    | if [ "$UPDATE_CHECK" = off ]; then sed 's/^update_check: true/update_check: false/'; else cat; fi \
    | m2s_bridge_write config/devices.yaml 644
  echo "Utworzono config/devices.yaml."
else
  echo "config/devices.yaml już istnieje - bez zmian."
  [ -z "$UPDATE_CHECK" ] || echo "(sprawdzanie aktualizacji zmienia się w istniejącej instalacji w config/devices.yaml: update_check)"
fi
# Panel nasłuchujący w LAN bez hasła w .env nie wystartuje (pierwsze hasło z banera da się ustawić tylko
# z pętli zwrotnej, na której wtedy nic nie nasłuchuje) - przy --lan brakujące hasło jest losowane także
# w istniejącym .env. Wpisane hasło zostaje bez zmian.
CONFIGURED_HOST="$(m2s_bridge_read config/devices.yaml | sed -n '/^web:/,/^[a-z]/ s/^  host: *//p' | head -1 | tr -d "\"'")"
case "${CONFIGURED_HOST:-127.0.0.1}" in
  127.0.0.1|::1|localhost)
    if [ "$LAN" = 1 ]; then
      echo "UWAGA: --lan nie zmienia istniejącego config/devices.yaml (web.host: ${CONFIGURED_HOST:-127.0.0.1}) - panel zostaje" >&2
      echo "       tylko na tym urządzeniu. Z sieci: web.host w config/devices.yaml = adres tego hosta, hasło w .env" >&2
      echo "       (M2S_WEB_PASSWORD), potem sudo docker compose up -d bridge (opis: dokumentacja, Panel WWW -> Dostęp)." >&2
    fi
    ;;
  *)
    if [ "$LAN" = 1 ] && [ -z "$(grep -E '^M2S_WEB_PASSWORD=' .env | tail -1 | cut -d= -f2- | tr -d "\"'" || true)" ]; then
      env_set M2S_WEB_PASSWORD "$(random_password)"
      echo "Panel w LAN wymaga hasła - wylosowano je i zapisano w .env (M2S_WEB_PASSWORD)."
    fi
    ;;
esac
# Pozostałości wersji 0.5.x w katalogu łącznika (np. po przeniesieniu danych przez host/restore.sh):
# konfiguracja brokera jest teraz w mosquitto/ (katalog roota), wzór urządzeń w devices.example.yaml.
m2s_bridge_rmtree config/mosquitto 2>/dev/null || true
m2s_bridge_rm config/devices.example.yaml 2>/dev/null || true
m2s_backup_dir backups   # root:1000 0750 - łącznik tylko czyta kopie (host/lib-safe-io.sh)

step "7/7 Sieć Thread i start usług (pierwsza budowa obrazów trwa kilka-kilkanaście minut)"
./host/init-thread.sh
SYSTEMD_DIR="${M2S_SYSTEMD_DIR:-/etc/systemd/system}"
if [ "$BACKUP" = off ]; then
  ./host/install-backup-timer.sh --refresh >/dev/null
  if [ -f "$SYSTEMD_DIR/m2s-backup.timer" ]; then
    systemctl disable --now m2s-backup.timer >/dev/null 2>&1 || true
    echo "Codzienna kopia zapasowa: wyłączona (kopia ręczna z panelu działa dalej)."
  else
    echo "Codzienna kopia zapasowa: bez harmonogramu (włączenie: sudo ./host/install-backup-timer.sh)."
  fi
elif [ -z "$BACKUP" ] && [ -f "$SYSTEMD_DIR/m2s-backup.timer" ]; then
  ./host/install-backup-timer.sh --refresh >/dev/null && echo "Kopia zapasowa: harmonogram bez zmian."
else
  ./host/install-backup-timer.sh daily 14 "${BACKUP:-03:30}" >/dev/null \
    && echo "Codzienna kopia zapasowa: włączona (${BACKUP:-03:30}, 14 kopii)."
fi

echo "Restart łącznika we wtorki między 02:30 a 04:00 czasu hosta."
if m2s_auto_update_enabled; then
  echo "Miesięczne aktualizacje są domyślnie włączone. Zmień ustawienie w panelu w Ustawienia → Aktualizacje."
else
  echo "Miesięczne aktualizacje wyłączone w .env."
fi

WEB_HOST="$(m2s_bridge_read config/devices.yaml | sed -n '/^web:/,/^[a-z]/ s/^  host: *//p' | head -1 | tr -d "\"'")"
WEB_HOST="${WEB_HOST:-127.0.0.1}"
env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- | tr -d "\"'" || true; }
PASSWORD="$(env_value M2S_WEB_PASSWORD)"
TLS="$(env_value M2S_WEB_TLS | tr '[:upper:]' '[:lower:]')"
case "$WEB_HOST" in
  127.0.0.1|::1|localhost) LOCAL_ONLY=1 ;;
  *) LOCAL_ONLY=0 ;;
esac
SHOWN_HOST="$WEB_HOST"
case "$WEB_HOST" in 0.0.0.0|::) SHOWN_HOST="${ADDRESS:-$WEB_HOST}" ;; esac
case "$SHOWN_HOST" in *:*) SHOWN_HOST="[$SHOWN_HOST]" ;; esac
echo
if [ "$LOCAL_ONLY" = 1 ]; then
  # Zwykły HTTP z pętli zwrotnej (także przez tunel SSH) działa bez przekierowania na HTTPS.
  echo "Gotowe. Panel (tylko na tym urządzeniu): http://127.0.0.1:8099"
  echo "Z innego komputera: ssh -L 8099:127.0.0.1:8099 <ten-host>, potem http://localhost:8099"
elif [ "$TLS" = off ] || [ "$TLS" = 0 ] || [ "$TLS" = no ] || [ "$TLS" = false ] || [ "$TLS" = nie ] || [ "$TLS" = http ]; then
  echo "Gotowe. Panel: http://$SHOWN_HOST:8099 (HTTPS wyłączone w .env: M2S_WEB_TLS)"
else
  echo "Gotowe. Panel: https://$SHOWN_HOST:8099"
  if [ -z "$(env_value M2S_WEB_TLS_CERT)" ]; then
    echo "Przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki (Diagnostyka → HTTPS i certyfikat)."
  fi
fi
if [ -n "$PASSWORD" ]; then
  echo "Hasło panelu jest w pliku $DIR/.env (M2S_WEB_PASSWORD)."
elif [ "$LOCAL_ONLY" = 1 ]; then
  echo "Hasła jeszcze nie ma: ustaw je w banerze panelu otwartego z tego urządzenia albo w .env (M2S_WEB_PASSWORD)."
fi
if [ "$THREAD" = box ]; then
  echo "W panelu: zakładka „Radia” - przejmij pudełko i utwórz sieć Thread; potem wpisz konto SUPLA i sparuj urządzenia."
else
  echo "W panelu: wpisz konto SUPLA, potem sparuj urządzenia."
fi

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
#   sudo ./host/install.sh [--lan] [--thread=usb|box] [--zigbee=usb|esp] [interfejs]
#     --lan       panel WWW dostępny z sieci lokalnej (https://<adres>:8099), z wylosowanym hasłem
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

LAN=0; IFACE=""; ZIGBEE=""; THREAD=""
for arg in "$@"; do
  case "$arg" in
    --lan) LAN=1 ;;
    --thread=usb|--thread=box) THREAD="${arg#--thread=}" ;;
    --zigbee=usb|--zigbee=esp) ZIGBEE="${arg#--zigbee=}" ;;
    -*) echo "Nieznana opcja: $arg" >&2; exit 1 ;;
    *) IFACE="$arg" ;;
  esac
done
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
  install -m 600 -o 0 -g 0 .env.example .env   # od razu 0600: za chwilę trafi tu hasło panelu
  sed -i "s|^INFRA_IF=.*|INFRA_IF=$IFACE|" .env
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
  echo ".env już istnieje - zostaje (najwyżej z dopisanymi brakującymi ustawieniami, opis niżej)."
  # Starsze instalacje (i .env przeniesiony z kopii przez host/restore.sh) nie mają M2S_VERSION: compose
  # wziąłby `latest`, a nie wersję tych plików projektu.
  IMAGE_VERSION="$(release_version)"
  if [ -n "$IMAGE_VERSION" ] && [ -z "$(m2s_env_get M2S_VERSION || true)" ]; then
    { [ -z "$(tail -c1 .env)" ] || echo; printf 'M2S_VERSION=%s\n' "$IMAGE_VERSION"; } >> .env
    echo "Plik .env: dopisano M2S_VERSION=$IMAGE_VERSION (wersja plików projektu)."
  fi
  if [ -n "$ZIGBEE" ] && ! grep -q "^COMPOSE_FILE=.*docker-compose.zigbee-$ZIGBEE.yml" .env; then
    if grep -q '^COMPOSE_FILE=' .env; then
      sed -i "s|^COMPOSE_FILE=.*|&:docker-compose.zigbee-$ZIGBEE.yml|" .env
    else
      printf '\n# Dodatek Zigbee\nCOMPOSE_FILE=docker-compose.yml:docker-compose.zigbee-%s.yml\n' "$ZIGBEE" >> .env
    fi
    echo "Dopisano dodatek Zigbee do COMPOSE_FILE w .env."
  fi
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
    | m2s_bridge_write config/devices.yaml 644
  echo "Utworzono config/devices.yaml."
else
  echo "config/devices.yaml już istnieje - bez zmian."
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
      PASSWORD="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20)"
      if grep -q '^M2S_WEB_PASSWORD=' .env; then
        sed -i "s|^M2S_WEB_PASSWORD=.*|M2S_WEB_PASSWORD=$PASSWORD|" .env
      else
        printf '\nM2S_WEB_PASSWORD=%s\n' "$PASSWORD" >> .env
      fi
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
./host/install-backup-timer.sh daily 14 >/dev/null && echo "Codzienna kopia zapasowa: włączona (03:30, 14 kopii)."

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
    echo "Przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki (panel: System → HTTPS i certyfikat)."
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

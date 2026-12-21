# shellcheck shell=bash disable=SC2154   # pola CFG_*, SAVED_* i BOX_* ustawia m2s_kv
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Funkcje host/switch-radio.sh. Na hoście są tylko zaufane pliki roota.
# Stan łącznika czytamy i zapisujemy przez lib-safe-io, a operacje sieci wykonuje łącznik.
ROOT_BACKUP=/var/backups/matter2supla-radio
ACTIVE="$ROOT_BACKUP/active"
Z_GUARD=data/zigbee/transport-guard.json
Z_READY=data/zigbee/transport-ready.json
PORT="" DEVICE="" IDENTITY="" FROM="" WORK="" IFACE=""
WIFI_NAME="" WIFI_PASS=""

die() { echo "Błąd: $*" >&2; exit 1; }
conf() { python3 -I -S "$DIR/host/lib-radio-config.py" "$@"; }
otbr() { python3 -I -S "$DIR/host/lib-otbr-migration.py" "$@"; }
running() { [ -n "$(docker compose ps -q --status running "$1")" ]; }
live() {
  local -a call=(timeout -k 5 90 docker compose exec -T bridge m2s-bridge radio-transfer "$1")
  case "$1" in
    matter-after|thread-source) "${call[@]}" ;;
    *) "${call[@]}" </dev/null ;;
  esac
}
offline() { timeout -k 10 240 docker compose run --rm --no-deps --pull never -T bridge "$@"; }
# Kopia, plan i wpis kontrolny muszą przetrwać nagły restart hosta w czasie programowania.
durable() {
  python3 -I -S -c '
import os, sys
for p in sys.argv[1:]:
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
' "$@"
}
phase() {
  printf '%s\n' "$1" | m2s_root_write "$WORK/phase"
  durable "$WORK/phase" "$WORK"
}
persist_plan() {
  local f
  local -a files=()
  for f in "$WORK"/* "$WORK/host"/*; do
    if [ -f "$f" ]; then files+=("$f"); fi
  done
  durable "${files[@]}" "$WORK/host" "$WORK" "$ROOT_BACKUP"
}
bound_dataset() {
  printf '%s\n%s\n' "$SAVED_id" "$SAVED_fingerprint" | live thread-source
}

read_modes() {
  local data
  CFG_other_baud=0
  data="$(conf show <"${1:-.env}")"
  m2s_kv CFG "$data"
  IFACE="$CFG_infra"
}

show_ports() {
  local p i=0
  m2s_ports_scan
  echo "Połączenia z .env"
  case "$CFG_zigbee" in
    wifi) echo "  Zigbee    Wi-Fi → USB (M2S-ZNCP, bez zmiany firmware)" ;;
    usb)  echo "  Zigbee    USB ($CFG_zigbee_port) → Wi-Fi (wcześniej przejęte pudełko)" ;;
    *)    echo "  Zigbee    brak dodatku M2S-ZNCP. ZNP, EZSP i Ziggurat nie obsługują tej zmiany." ;;
  esac
  case "$CFG_thread" in
    wifi) echo "  Thread    Wi-Fi → USB (jeśli w panelu jest wybrane pudełko Thread)" ;;
    usb)  echo "  Thread    USB ($CFG_thread_port) → Wi-Fi (jeśli to ESP32-C5/C6 z USB-UART)" ;;
    *)    echo "  Thread    nieustalony profil. Sprawdź COMPOSE_PROFILES." ;;
  esac
  echo "Porty szeregowe USB (bez otwierania)"
  for p in "${M2S_PORTS[@]}"; do
    i=$((i + 1))
    printf '  [%d] %s\n' "$i" "$(m2s_port_label "$p")" | m2s_term_text
  done
  if [ "$i" = 0 ]; then
    echo "  Nie znaleziono portów. Sprawdź przewód do danych i przekazanie USB do kontenera PVE."
  fi
}

choose_direction() {
  if [ "$ROLE" = thread ]; then
    FROM="$CFG_thread"; SOURCE_DEVICE="$CFG_thread_port"
  else
    FROM="$CFG_zigbee"; SOURCE_DEVICE="$CFG_zigbee_port"
  fi
  case "$FROM" in
    usb) TO="${TO:-wifi}" ;;
    wifi) TO="${TO:-usb}" ;;
    *) die "Brak obsługiwanej konfiguracji radia $ROLE." ;;
  esac
  [ "$FROM" != "$TO" ] || die "Radio $ROLE już korzysta z $TO."
  echo "Wybrana zmiana dla $ROLE: $FROM → $TO."
}

same_port() {
  [ "$1" = "$2" ] || [ "$1" -ef "$2" ] ||
    { [ -c "$1" ] && [ -c "$2" ] &&
      [ "$(stat -Lc '%t:%T' -- "$1" 2>/dev/null || echo x)" = "$(stat -Lc '%t:%T' -- "$2" 2>/dev/null || echo y)" ]; }
}

find_port() {
  local candidate
  for candidate in "${M2S_PORTS[@]}"; do
    if same_port "$1" "$candidate"; then PORT="$candidate"; return 0; fi
  done
  die "Nie znaleziono wskazanego portu wśród wykrytych urządzeń USB."
}

choose_port() {
  local pick key other
  if [ -z "$REQUESTED" ] && [ "$FROM" = usb ]; then REQUESTED="$SOURCE_DEVICE"; fi
  if [ -z "$REQUESTED" ]; then
    [ "${#M2S_PORTS[@]}" -gt 0 ] || die "Nie ma urządzenia do przełączenia."
    printf 'Numer portu wybranego pudełka (Enter anuluje): ' >&3
    IFS= read -r pick <&3
    [ -n "$pick" ] || exit 0
    [[ "$pick" =~ ^[1-9][0-9]{0,3}$ ]] && ((pick <= ${#M2S_PORTS[@]})) || die "Nieprawidłowy numer."
    REQUESTED="${M2S_PORTS[pick-1]}"
  fi
  find_port "$REQUESTED"
  [ "${M2S_PORT_KIND[$PORT]}" = esp ] || die "To nie jest rozpoznany port ESP."
  if [ "$FROM" = usb ]; then
    same_port "$PORT" "$SOURCE_DEVICE" || die "Wybrano inny port niż używany przez tę usługę."
  else
    [ "${M2S_PORT_BUSY[$PORT]}" = 0 ] || die "Port zajęty, przypisany lub brak dostępu do stanu portu."
  fi
  while IFS='=' read -r key other; do
    if [ "$FROM" = usb ]; then
      case "$ROLE:$key" in thread:RCP_DEVICE|zigbee:ZIGBEE_DEVICE) continue ;; esac
    fi
    if same_port "$other" "$PORT"; then die "Ten port jest już przypisany do $key."; fi
  done < <(m2s_configured_ports)
  if [ "$ROLE" = thread ] && [[ "${M2S_PORT_USB[$PORT]}" = 303a:* ]]; then
    die "Dla Thread użyj mostka USB-UART. Obraz thread-br z wydania nie ma konsoli USB Serial/JTAG."
  fi
  IDENTITY="$(m2s_radio usb-identity "$PORT")"
  [[ "$IDENTITY" =~ ^[0-9a-f]{64}$ ]] || die "Brak jednoznacznego identyfikatora USB."
  DEVICE="$(m2s_port_path "$PORT")"
  # Dwukropek w by-path jest w krótkiej składni Compose separatorem urządzeń.
  if [[ "$DEVICE" == *:* ]]; then DEVICE="$PORT"; fi
  if [ "$TO" = usb ] && [ "$DEVICE" = "$PORT" ]; then
    echo "Uwaga, brak stałej nazwy zgodnej z Compose. Po przepięciu sprawdź, czy numer portu się nie zmienił."
  fi
  echo "Wybrane urządzenie: $PORT, ścieżka $DEVICE." | m2s_term_text
}

check_port() {
  [ "$(m2s_radio usb-identity "$PORT")" = "$IDENTITY" ] || die "Zmieniła się tożsamość portu USB."
  m2s_radio check "$PORT" >/dev/null
}

require_saved_box() {
  local data
  data="$(live "$ROLE-id")" || die "Wymagane jest wcześniej przejęte pudełko $ROLE. Nie kasuj aktywnej sieci."
  m2s_kv SAVED "$data"
  [[ "${SAVED_id:-}" =~ ^[a-f0-9]{12}$ && "${SAVED_fingerprint:-}" =~ ^[a-f0-9]{64}$ ]] ||
    die "Brak potwierdzonego ID i odcisku wybranego radia."
}

preflight() {
  docker compose config -q
  running bridge || die "Uruchom najpierw działającą bramkę."
  docker compose exec -T bridge m2s-bridge radio-transfer --help </dev/null >/dev/null ||
    die "Zaktualizuj także obraz łącznika do wersji obsługującej zmianę radia."
  if [ "$FROM" = wifi ] || [ "$ROLE" = zigbee ]; then require_saved_box; fi
  if [ "$FROM" = wifi ]; then check_port; fi
  if [ "$ROLE" = zigbee ]; then
    if m2s_bridge_exists "$Z_GUARD" || m2s_bridge_exists "$Z_READY"; then die "Niedokończona zmiana łącza Zigbee."; fi
    m2s_bridge_exists data/zigbee/zigbee.db || die "Brak bazy działającej sieci Zigbee."
    return
  fi
  [[ "$IFACE" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}$ ]] || die "Sprawdź INFRA_IF w .env."
  running matter-server || die "Kontroler Matter nie działa."
  if [ "$FROM" = usb ]; then
    [ "$CFG_other_baud" = 0 ] || die "Zmiana Thread wymaga ot_rcp z ustawieniem RCP_BAUDRATE=460800."
    running otbr || die "OTBR nie działa. Brak źródła sieci Thread."
    otbr read >/dev/null
  else
    if [ -n "$(docker ps -q --filter name='^otbr$')" ]; then die "Działa też OTBR. Najpierw ustal aktywny router."; fi
    [ -c /dev/net/tun ] || die "Brak /dev/net/tun. W PVE przekaż również to urządzenie do PCT."
    bound_dataset | otbr validate >/dev/null
  fi
}

ask_wifi() {
  printf 'Nazwa sieci Wi-Fi: ' >&3
  IFS= read -r WIFI_NAME <&3
  [ -n "$WIFI_NAME" ] || die "Nie podano sieci Wi-Fi."
  printf 'Hasło Wi-Fi (ukryte): ' >&3
  IFS= read -rs WIFI_PASS <&3
  printf '\n' >&3
  printf '%s\n%s\n' "$WIFI_NAME" "$WIFI_PASS" | m2s_radio validate-wifi
}

prepare_backup() {
  echo "1/5  Przygotowuję kopię i sprawdzam docelową konfigurację."
  WORK="$(mktemp -d "$ROOT_BACKUP/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")"
  echo "Prywatny katalog powrotu: $WORK"
  m2s_root_write "$WORK/before" <.env
  if [ "$TO" = usb ]; then
    conf set "$ROLE" usb "$DEVICE" <.env >"$WORK/next"
  else
    conf set "$ROLE" wifi <.env >"$WORK/next"
  fi
  docker compose --env-file "$WORK/next" config -q
  if [ "$ROLE" = thread ]; then
    if [ "$TO" = usb ]; then
      docker compose --env-file "$WORK/next" pull otbr
    else
      ask_wifi
    fi
    live matter-before >"$WORK/matter"
    [ -s "$WORK/matter" ] || die "Brak stanu parowań Matter."
  fi
  printf '%s\n' "$DIR" "$ROLE" "$FROM" "$TO" "$PORT" "$DEVICE" "$IDENTITY" >"$WORK/plan"
  M2S_BACKUP_DIR="$WORK/host" M2S_BACKUP_KIND=radio ./host/backup.sh
  running bridge || die "Łącznik nie działa po kopii."
  if [ "$ROLE" = thread ]; then
    # Nie zastępuj listy urządzeń pustym wynikiem z rozruchu kontrolera po kopii.
    wait_for 90 matter_after
    if [ "$TO" = usb ]; then
      bound_dataset | otbr validate >"$WORK/dataset"
    else
      otbr read >"$WORK/dataset"
      otbr eui64 >"$WORK/eui64"
    fi
  fi
  cmp -s .env "$WORK/before" || die "Podczas przygotowania zmieniła się konfiguracja."
}

wait_for() {
  local until=$((SECONDS + $1))
  shift
  while ! "$@"; do
    if ((SECONDS >= until)); then die "Nie uzyskano potwierdzenia w kroku $1."; fi
    sleep 3
  done
}

begin_change() {
  echo "2/5  Zatrzymuję usługę przed otwarciem wybranego portu."
  persist_plan
  phase prepared
  printf '%s\n' "${WORK##*/}" | m2s_root_write "$ACTIVE"
  durable "$ACTIVE" "$ROOT_BACKUP"
  docker compose stop bridge
  if running bridge; then die "Łącznik nadal działa."; fi
  if m2s_bridge_exists config/radios.json; then
    m2s_bridge_read config/radios.json | m2s_root_write "$WORK/radios"
  elif [ "$ROLE" = zigbee ] || [ "$FROM" = wifi ]; then
    die "Brak rejestru pudełek."
  else
    touch "$WORK/no-radios"
  fi
  if [ "$ROLE" = thread ] && [ "$FROM" = usb ]; then
    docker compose stop otbr
    if running otbr; then die "OTBR nadal działa."; fi
  fi
  persist_plan
  phase stopped
  check_port
}

write_env() {
  cmp -s .env "$WORK/before" || die "Plik .env zmienił się w czasie przełączania."
  m2s_root_write .env 600 <"$WORK/next"
  durable .env .
  docker compose config -q
}

start_bridge() {
  docker compose up -d --no-deps --no-build --pull never bridge
  wait_for 40 running bridge
}

box_on_cable() {
  check_port
  m2s_box_probe "$PORT" || die "Brak odpowiedzi konsoli pudełka."
  [[ "$BOX_firmware" = "$1" && "$BOX_id" =~ ^[0-9a-f]{12}$ && "$BOX_fingerprint" =~ ^[0-9a-f]{64}$ ]] ||
    die "Nie udało się potwierdzić roli, ID i certyfikatu przez kabel."
}

check_selected() {
  box_on_cable "$1"
  [ "$BOX_id" = "$SAVED_id" ] && [ "$BOX_fingerprint" = "$SAVED_fingerprint" ] && [ "$BOX_claimed" = 1 ] ||
    die "Płytka, jej odcisk albo stan przejęcia różni się od wybranego radia."
}

zigbee_ready() {
  local data
  data="$(m2s_bridge_read "$Z_READY" 128 2>/dev/null)" || return 1
  [[ "$data" =~ \"via\"[[:space:]]*:[[:space:]]*\"$1\" ]] && running bridge
}

change_zigbee() {
  echo "3/5  Czytam sieć z koordynatora na dotychczasowym łączu."
  offline zigbee-checkpoint --arm </dev/null
  offline zigbee-checkpoint </dev/null
  m2s_bridge_read "$Z_GUARD" | m2s_root_write "$WORK/zigbee.json"
  [ -s "$WORK/zigbee.json" ] || die "Nie powstała kopia ustawień koordynatora."
  durable "$WORK/zigbee.json"
  phase checkpoint
  check_selected zigbee-ncp
  check_port
  if [ "$TO" = usb ]; then
    same_port "$PORT" "$DEVICE" || die "Stała nazwa USB wskazuje teraz inny port."
  fi
  echo "4/5  Przełączam dodatek Zigbee w Compose. Pamięć koordynatora pozostaje bez zmian."
  write_env
  phase testing
  start_bridge
  echo "5/5  Czekam na tę samą sieć Zigbee przez $TO."
  wait_for 120 zigbee_ready "$TO"
}

# setup-host.sh zapisuje tylko te pliki i parametry. Przy powrocie przywracamy
# także poprzednie wartości działającego jądra (bez globalnego sysctl --system).
net_paths() {
  SYSCTL_FILE=/etc/sysctl.d/60-otbr.conf
  DROPIN="/etc/systemd/network/$IFACE.network.d/90-matter2supla-thread.conf"
}
save_net() {
  local k f n base="net.ipv6.conf.${IFACE//./\/}"
  net_paths
  for n in sysctl dropin; do
    f="$SYSCTL_FILE"; if [ "$n" = dropin ]; then f="$DROPIN"; fi
    [ ! -L "$f" ] || die "Plik ustawień sieci jest dowiązaniem."
    if [ -e "$f" ]; then
      [ -f "$f" ] && [ "$(stat -c '%u:%h' "$f")" = 0:1 ] || die "Nieprawidłowy plik ustawień sieci."
      cp -p -- "$f" "$WORK/$n"
    fi
  done
  local -a keys=("$base.accept_ra" "$base.accept_ra_rt_info_max_plen")
  if [ "$TO" = usb ]; then
    keys+=(net.ipv6.conf.all.forwarding net.ipv4.ip_forward)
  else
    keys+=("$base.accept_ra_defrtr")
  fi
  local value
  for k in "${keys[@]}"; do
    value="$(sysctl -n "$k")"
    [[ "$value" =~ ^-?[0-9]+$ ]] || die "Brak wartości $k."
    printf '%s %s\n' "$k" "$value" >>"$WORK/kernel"
  done
  touch "$WORK/net-saved"
  persist_plan
}
restore_net() {
  local n f k value rc=0
  [ -f "$WORK/net-saved" ] || return 0
  net_paths
  for n in sysctl dropin; do
    f="$SYSCTL_FILE"; if [ "$n" = dropin ]; then f="$DROPIN"; fi
    if [ -f "$WORK/$n" ]; then
      m2s_root_write "$f" "$(stat -c %a "$WORK/$n")" <"$WORK/$n" || rc=1
    else
      rm -f -- "$f" || rc=1
    fi
  done
  while read -r k value; do
    if [ "$(sysctl -n "$k")" != "$value" ]; then
      sysctl -w "$k=$value" >/dev/null || rc=1
    fi
  done <"$WORK/kernel"
  return "$rc"
}

# Nazwy leżą w data/ obok stanu OTBR. rename odmawia przenoszenia między
# systemami plików, także gdy katalog danych jest osobnym punktem montowania.
move_otbr() {
  m2s_root_dir "$1" && [ ! -L "$1" ] && [ ! -e "$2" ] && [ ! -L "$2" ] ||
    die "Nieprawidłowy katalog danych OTBR lub zajęta nazwa kopii."
  python3 -I -S -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "$1" "$2"
  durable data
}

thread_usb() {
  local eui
  # Przez ten sam zapisany odcisk i ID potwierdź sieć po wyłączeniu panelu.
  { cat "$WORK/dataset"; printf '%s\n%s\n' "$SAVED_id" "$SAVED_fingerprint" |
    offline radio-transfer thread-source; } | otbr compare
  check_selected thread-br
  save_net
  ./host/setup-host.sh "$IFACE"
  phase flashing
  m2s_usb_migrate_flash "$PORT" ot_rcp "$IDENTITY" "$WORK/flash" "$SAVED_id"
  PORT="$M2S_USB_FLASH_PORT"
  check_port
  same_port "$PORT" "$DEVICE" || die "Nazwa portu po wgraniu jest inna. Sprawdź podłączenie."
  eui="$(python3 -I -S -c 'import json,sys; print(json.load(sys.stdin)["eui64"])' <"$WORK/flash/flash.json")"
  [[ "$eui" =~ ^[0-9a-f]{16}$ ]] || die "Brak adresu układu w kopii."
  verify_rcp "$eui"
  check_port
  # Czysty stan OTBR. Stare dane mogą pochodzić z zupełnie innej sieci.
  if [ -e data/otbr ] || [ -L data/otbr ]; then
    move_otbr data/otbr "data/.m2s-otbr-${WORK##*/}-before"
  else
    touch "$WORK/no-otbr"
    durable "$WORK/no-otbr" "$WORK"
  fi
  mkdir -m 700 data/otbr
  durable data
  write_env
  phase testing
  echo "4/5  Włączam OTBR i przenoszę aktywne dane sieci Thread."
  docker compose up -d --no-deps --no-build --pull never otbr
  [ "$(otbr eui64)" = "$eui" ] || die "OTBR zgłosił inne radio niż programator."
  otbr apply <"$WORK/dataset"
  m2s_root_write data/otbr/dataset-active.txt <"$WORK/dataset"
  offline set-thread-dataset - <"$WORK/dataset" >/dev/null
  { printf '%s\n%s\n' "$SAVED_id" "$SAVED_fingerprint"; cat "$WORK/dataset"; } |
    offline radio-transfer thread-usb
  otbr verify <"$WORK/dataset"
}

verify_rcp() {
  local data OLD_firmware="" OLD_eui64=""
  data="$(m2s_radio rcp-identity "$PORT")" || die "Brak odpowiedzi ot_rcp na wybranym porcie."
  m2s_kv OLD "$data"
  [[ "$OLD_firmware" = ot_rcp && "$OLD_eui64" =~ ^[a-f0-9]{16}$ && "$OLD_eui64" = "$1" ]] ||
    die "Adres fabryczny radia Thread na porcie USB nie zgadza się z oczekiwanym."
}

thread_wifi() {
  local chip_id pin eui
  eui="$(cat "$WORK/eui64")"
  verify_rcp "$eui"
  save_net
  ./host/setup-host.sh --box "$IFACE"
  # Po zatrzymaniu OTBR usuń jego przypisanie. Bez tego programator odmawia pracy.
  write_env
  phase flashing
  m2s_usb_migrate_flash "$PORT" thread-br "$IDENTITY" "$WORK/flash" "$eui"
  PORT="$M2S_USB_FLASH_PORT"
  box_on_cable thread-br
  chip_id="$(python3 -I -S -c 'import json,sys; print(json.load(sys.stdin)["mac"])' <"$WORK/flash/flash.json")"
  [ "$BOX_id" = "$chip_id" ] && [ "$BOX_claimed" = 0 ] || die "Po wgraniu nie potwierdzono tożsamości układu."
  pin="$BOX_fingerprint"
  check_port
  m2s_box_wifi "$PORT" "$WIFI_NAME" "$WIFI_PASS" "$chip_id" "$pin" ||
    die "Pudełko nie połączyło się z Wi-Fi."
  unset WIFI_NAME WIFI_PASS
  [ "$BOX_id" = "$chip_id" ] && [ "$BOX_fingerprint" = "$pin" ] && [ "$BOX_wifi" = connected ] &&
    [ -n "$BOX_ip" ] || die "Pudełko nie potwierdziło połączenia i certyfikatu."
  phase testing
  echo "4/5  Przejmuję pudełko z odciskiem z kabla i wgrywam tę samą sieć Thread."
  { printf '%s\n%s\n%s\n' "$chip_id" "$pin" "$BOX_ip"; cat "$WORK/dataset"; } |
    offline radio-transfer thread-wifi
  { cat "$WORK/dataset"; offline radio-transfer thread-read </dev/null; } | otbr compare
}

matter_after() { live matter-after <"$WORK/matter" 2>/dev/null; }
change_thread() {
  echo "3/5  Sprawdzam źródło i przygotowuję zmianę firmware Thread."
  if [ "$TO" = usb ]; then thread_usb; else thread_wifi; fi
  start_bridge
  echo "5/5  Sprawdzam sieć Thread i parowania Matter."
  if [ "$TO" = wifi ]; then
    wait_for 120 live thread-route
  else
    otbr verify <"$WORK/dataset"
  fi
  wait_for 150 matter_after
}

clear_state() {
  # Po potwierdzeniu sieci dokończ samo sprzątanie również po awarii.
  phase "$1"
  if [ "$ROLE" = zigbee ]; then
    m2s_bridge_rm "$Z_READY" "$Z_GUARD"
  fi
  rm -f -- "$ACTIVE"
  durable "$ROOT_BACKUP"
}

finish_change() {
  running bridge || die "Łącznik wyłączył się po zmianie."
  cmp -s .env "$WORK/next" || die "Konfiguracja została zmieniona."
  clear_state "done"
  trap - EXIT INT TERM HUP
  local old="data/.m2s-otbr-${WORK##*/}-before"
  if [ -d "$old" ]; then
    mv -T -- "$old" "$WORK/otbr-before" || echo "Poprzedni stan OTBR pozostał w $old." >&2
  fi
}

load_change() {
  local name
  [ -f "$ACTIVE" ] && [ ! -L "$ACTIVE" ] || die "Brak przerwanej migracji."
  name="$(cat "$ACTIVE")"
  [[ "$name" =~ ^[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{8}$ ]] || die "Nieprawidłowy identyfikator migracji."
  WORK="$ROOT_BACKUP/$name"
  [ ! -L "$WORK" ] && m2s_root_dir "$WORK" || die "Nieprawidłowy katalog migracji."
  local -a plan
  mapfile -t plan <"$WORK/plan"
  [ "${#plan[@]}" = 7 ] && [ "${plan[0]}" = "$DIR" ] || die "To inna instalacja bramki."
  ROLE="${plan[1]}"; FROM="${plan[2]}"; TO="${plan[3]}"
  PORT="${plan[4]}"; DEVICE="${plan[5]}"; IDENTITY="${plan[6]}"
  [[ "$ROLE" =~ ^(zigbee|thread)$ && "$FROM:$TO" =~ ^(usb:wifi|wifi:usb)$ &&
     "$IDENTITY" =~ ^[a-f0-9]{64}$ ]] || die "Nieprawidłowy plan migracji."
  read_modes "$WORK/before"
  cmp -s .env "$WORK/before" || cmp -s .env "$WORK/next" ||
    die "Konfiguracja .env zmieniła się poza skryptem. Kopia znajduje się w $WORK."
}

rollback() {
  local current net_error=0
  load_change
  current="$(cat "$WORK/phase")"
  case "$current" in
    done|restored) clear_state "$current"; return 0 ;;
    prepared|stopped|checkpoint|flashing|testing|recovering) ;;
    *) die "Nieznany etap przełączenia." ;;
  esac
  echo "Wracam do konfiguracji sprzed przerwanej zmiany."
  phase recovering
  docker compose stop bridge
  if [ "$ROLE" = thread ]; then
    docker compose --profile usb-thread stop otbr
    if [ -f "$WORK/flash/write-started" ] && [ ! -e "$WORK/flash-restored" ]; then
      # Na czas powrotu firmware żaden profil nie może używać tego portu.
      if [ "$FROM" = wifi ]; then
        m2s_root_write .env 600 <"$WORK/before"
      else
        m2s_root_write .env 600 <"$WORK/next"
      fi
      PORT="$(m2s_radio usb-resolve "$IDENTITY")"
      check_port
      m2s_usb_restore_flash "$PORT" "$IDENTITY" "$WORK/flash"
      touch "$WORK/flash-restored"
      durable "$WORK/flash-restored" "$WORK"
    fi
    local old="data/.m2s-otbr-${WORK##*/}-before"
    if [ -d "$old" ] || [ -f "$WORK/no-otbr" ]; then
      if [ -d data/otbr ]; then
        move_otbr data/otbr "data/.m2s-otbr-${WORK##*/}-failed"
      fi
      if [ -d "$old" ]; then move_otbr "$old" data/otbr; fi
    fi
    if [ -f "$WORK/radios" ]; then
      m2s_bridge_write config/radios.json 600 <"$WORK/radios"
    elif [ -f "$WORK/no-radios" ]; then
      m2s_bridge_rm config/radios.json
    fi
    restore_net || net_error=1
  elif m2s_bridge_exists "$Z_GUARD"; then
    m2s_bridge_rm "$Z_READY"
  fi
  m2s_root_write .env 600 <"$WORK/before"
  docker compose config -q
  if [ "$FROM" = usb ]; then
    PORT="$(m2s_radio usb-resolve "$IDENTITY")"
    check_port
    if [ "$ROLE" = thread ]; then
      same_port "$PORT" "$CFG_thread_port" || die "Pierwotna ścieżka USB nie wskazuje na to samo radio."
      verify_rcp "$(cat "$WORK/eui64")"
      docker compose up -d --no-deps --no-build --pull never otbr
      [ "$(otbr eui64)" = "$(cat "$WORK/eui64")" ] || die "Po powrocie OTBR używa innego radia."
      otbr verify <"$WORK/dataset"
    else
      same_port "$PORT" "$CFG_zigbee_port" || die "Pierwotna ścieżka USB nie wskazuje na to samo radio."
    fi
  fi
  start_bridge
  if [ "$ROLE" = zigbee ] && m2s_bridge_exists "$Z_GUARD"; then
    wait_for 120 zigbee_ready "$FROM"
  elif [ "$ROLE" = thread ]; then
    if [ "$FROM" = wifi ]; then
      wait_for 120 live thread-route
      { cat "$WORK/dataset"; live thread-read </dev/null; } | otbr compare
    fi
    wait_for 150 matter_after
  fi
  if ((net_error)); then die "Usługi wznowione. Sprawdź ustawienia sieci i ponów --recover."; fi
  clear_state restored
  echo "Przywrócono poprzednie połączenie $FROM. Kopia pozostaje w $WORK."
}

on_exit() {
  local rc="$1"
  trap - EXIT INT TERM HUP
  [ -e "$ACTIVE" ] || exit "$rc"
  echo "Przerwano zmianę na etapie $(cat "$WORK/phase"). Kopie są w $WORK." >&2
  echo "W razie potrzeby użyj sudo ./host/switch-radio.sh --recover." >&2
  if [ -e "$WORK/flash/write-started" ]; then
    echo "Rozpoczęto zapis ESP. Zostaw podłączoną tę samą płytkę. Przywrócenie flash wymaga potwierdzenia." >&2
  else
    rollback
  fi
  exit "$rc"
}

recover() {
  local answer
  load_change
  echo "Przerwana zmiana radia $ROLE ($FROM → $TO). Katalog kopii: $WORK."
  printf 'Wpisz WROC, aby wrócić do ustawień sprzed tej operacji (Enter anuluje): ' >&3
  IFS= read -r answer <&3
  [ "$answer" = WROC ] || exit 0
  rollback
}

#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Import kopii zapasowej bramki ESP (plik .m2s z panelu bramki) do świeżej instalacji wersji Linux.
# Po pełnym imporcie bramka Linux jest TYM SAMYM urządzeniem SUPLA (ten sam GUID i AUTHKEY, te same kanały)
# i tym samym kontrolerem Matter w tej samej sieci Thread - urządzeń nie paruje się od nowa.
#
# Warunki: świeża instalacja (host/install.sh, bez kanałów i bez sparowanych urządzeń) i bramka ESP
# WYŁĄCZONA NA STAŁE - dwie bramki z tą samą tożsamością psują się nawzajem (SUPLA, Matter i Thread).
#
# Użycie: sudo ./host/import-esp.sh [opcje] <plik.m2s>
#         sudo ./host/import-esp.sh --rollback <katalog pre-import-RRRRMMDD-GGMMSS>
# Opcje:
#   --dry-run            tylko sprawdza plik i pokazuje podsumowanie (nic nie zatrzymuje ani nie zapisuje)
#   --yes                bez pytań o potwierdzenie (także o wyłączenie bramki ESP)
#   --network-only       tylko sieć Thread i urządzenia Matter, bez konta i kanałów SUPLA, bez --with-wifi
#   --with-wifi          sieć Wi-Fi bramki ESP jako sieć dla urządzeń Matter over Wi-Fi (config/wifi.json)
#   --force-empty-check  przyjmij niepusty data/matter bez sprawdzenia w kontrolerze, że nie ma w nim
#                        urządzeń (np. gdy kontroler nie startuje). Kanały w config/devices.yaml blokują
#                        import zawsze. Dotychczasowe dane i tak trafiają do kopii i do katalogu pre-import-*.
#
# Kolejność: sprawdzenie pliku (próba w kontenerze łącznika) -> sprawdzenie instalacji -> pełna kopia
# (host/backup.sh do backups-update/) -> zatrzymanie usług -> dotychczasowe dane do pre-import-*/ ->
# import (m2s-bridge import-esp w kontenerze łącznika) -> MATTER_VENDOR_ID i MATTER_FABRIC_ID w .env ->
# sieć Thread z kopii (dongle: ot-ctl, pudełko: m2s-bridge radio-dataset --set) -> kontroler Matter
# i łącznik -> kontrola konfiguracji SUPLA -> supla na końcu. Przy „Channel conflict” supla jest od razu
# zatrzymywane, a skrypt wypisuje kroki wycofania.
#
# Import działa w kontenerze łącznika jako uid 1000, z podłączonymi tylko katalogami, które zapisuje
# (config/, data/matter, data/supla, data/esp-import) i plikiem kopii do odczytu; dataset Thread zapisuje
# do katalogu roboczego, a do data/otbr (katalog roota) przenosi go ten skrypt po sprawdzeniu formatu.
# Pliki w config/ (katalog łącznika) skrypt czyta, zapisuje i usuwa z prawami uid 1000 (host/lib-safe-io.sh).
#
# Z panelu WWW (sekcja „Import z bramki ESP”) skrypt uruchamia host/maintenance.sh z --yes, po zleceniu
# action=esp_import; kody wyjścia: 0 - import zakończony, 1 - błąd (przed zmianami albo z przywróceniem stanu),
# 2 - serwer SUPLA odrzucił urządzenie (supla zatrzymane, wycofanie przez --rollback).
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout

DRY=0; YES=0; WIFI=0; NETWORK_ONLY=0; FORCE_EMPTY=0; ROLLBACK=""; FILE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --yes|-y) YES=1 ;;
    --with-wifi) WIFI=1 ;;
    --network-only) NETWORK_ONLY=1 ;;
    --force-empty-check) FORCE_EMPTY=1 ;;
    --rollback) ROLLBACK="${2:?podaj katalog pre-import-*}"; shift ;;
    -h|--help) sed -n '4,27p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "Nieznana opcja: $1" >&2; exit 1 ;;
    *) [ -z "$FILE" ] || { echo "Podaj jeden plik kopii" >&2; exit 1; }; FILE="$1" ;;
  esac
  shift
done

die() { echo "BŁĄD: $*" >&2; exit 1; }
say() { echo "== $*"; }
confirm() {
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || die "brak potwierdzenia - uruchom w terminalu albo dodaj --yes"
  local answer
  read -r -p "$1 [t/N] " answer
  [[ "$answer" =~ ^[tTyY] ]] || { echo "Przerwano."; exit 1; }
}
set_env_var() {   # set_env_var <nazwa> <wartość>: podmienia albo dopisuje linię, reszty .env nie rusza
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  else
    [ -z "$(tail -c1 .env)" ] || echo >> .env
    echo "$1=$2" >> .env
  fi
}
otctl() { docker exec otbr ot-ctl "$@" 2>&1 | tr -d '\r'; }

[ "$(id -u)" -eq 0 ] || die "uruchom przez sudo"
[ -f .env ] || die "brak pliku .env - to nie wygląda na zainstalowaną bramkę (host/install.sh)"
# Jedna praca roota naraz (kopia, odtworzenie, aktualizacja); z panelu blokadę ma już host/maintenance.sh.
if [ "$DRY" != 1 ]; then
  m2s_host_lock 2>/dev/null || die "trwa inna praca na hoście (kopia zapasowa, odtworzenie albo aktualizacja) - spróbuj za kilka minut"
fi

if [ "$NETWORK_ONLY" = 1 ]; then
  [ "$WIFI" = 0 ] || die "nie można łączyć --network-only z --with-wifi"
  [ -z "$ROLLBACK" ] || die "przy --rollback tryb importu jest odczytywany z katalogu pre-import"
fi

# Pliki config/, które import zapisuje albo które opisują dotychczasową tożsamość SUPLA.
CONFIG_FILES="devices.yaml virtual-state.json fingerprints.json remotes.json rules.json notify.json pushover.json wifi.json
supla/account.json supla/supla-device.yaml supla/channels.lock.json supla/identity.json supla/identity-status.json"

DATA_DIRS="matter supla"
# Do ręcznego wycofania używamy znacznika w prywatnym katalogu roota.
if [ "$NETWORK_ONLY" = 1 ] || { [ -n "$ROLLBACK" ] && [ -f "$ROLLBACK/network-only" ]; }; then
  CONFIG_FILES="devices.yaml"
  DATA_DIRS="matter"
fi
CONFIG_FILES+=" esp-thread.txt"

wait_otbr() {   # czeka, aż border router odpowie; kod 1 po minucie bez odpowiedzi
  local state=""
  for _ in $(seq 1 30); do
    state="$(otctl state | head -1 || true)"
    case "$state" in disabled|detached|child|router|leader) return 0 ;; esac
    sleep 2
  done
  return 1
}

apply_dataset() {   # apply_dataset <hex>: sieć Thread z datasetu na donglu (otbr); wypisuje rolę, kod 1 bez roli
  local state=""
  otctl thread stop >/dev/null || true
  otctl ifconfig down >/dev/null || true
  otctl dataset set active "$1" | grep -q Done || return 1
  otctl ifconfig up >/dev/null
  otctl thread start >/dev/null
  for _ in $(seq 1 45); do
    state="$(otctl state | head -1)"
    case "$state" in leader|router|child) echo "$state"; return 0 ;; esac
    sleep 2
  done
  echo "${state:-brak}"
  return 1
}

config_aside() {   # config_aside <plik w config/> <cel>: treść pliku łącznika do katalogu roota, oryginał usunięty
  m2s_bridge_exists "config/$1" || return 0
  mkdir -p "$(dirname "$2")"
  ( umask 077; m2s_bridge_read "config/$1" 16777216 > "$2" ) || return 1
  m2s_bridge_rm "config/$1"
}

restore_from() {   # restore_from <katalog pre-import>: przywraca stan sprzed importu (bez kopii zapasowej)
  local safe="$1" failed item mode
  failed="failed-import-$(date +%Y%m%d-%H%M%S)"
  # Od razu tylko dla roota: przeniesione tu drzewa łącznika nie są potem zmieniane rekurencyjnie (chmod -R).
  ( umask 077; mkdir -p "$failed/data/otbr" "$failed/config/supla" )
  chown -h 0:0 "$failed"; chmod 700 "$failed"
  for item in $DATA_DIRS esp-import; do
    [ -e "data/$item" ] && mv "data/$item" "$failed/data/"
  done
  for item in $CONFIG_FILES; do
    config_aside "$item" "$failed/config/$item"
  done
  [ -f data/otbr/dataset-active.txt ] && mv data/otbr/dataset-active.txt "$failed/data/otbr/"
  for item in $DATA_DIRS; do
    [ -e "$safe/data/$item" ] && mv "$safe/data/$item" "data/"
  done
  for item in $CONFIG_FILES; do
    if [ -f "$safe/config/$item" ] && [ ! -L "$safe/config/$item" ]; then
      mode="$(stat -c %a "$safe/config/$item")"
      { [ "$(dirname "$item")" = . ] || m2s_bridge_mkdir "config/$(dirname "$item")" 700; } \
        && cat -- "$safe/config/$item" | m2s_bridge_write "config/$item" "$mode" \
        || echo "UWAGA: nie przywrócono config/$item - kopia: $DIR/$safe/config/$item" >&2
    fi
  done
  if [ -f "$safe/data/otbr/dataset-active.txt" ]; then
    m2s_root_write data/otbr/dataset-active.txt 600 < "$safe/data/otbr/dataset-active.txt" || true
  fi
  [ -f "$safe/.env" ] && cp -a "$safe/.env" .env
  echo "Stan po imporcie przeniesiony do $DIR/$failed (zawiera sekrety)."
}

restore_thread() {   # sieć Thread sprzed importu na donglu; bez zapisanego datasetu dongle wychodzi z sieci ESP
  [ "$(thread_mode)" = usb ] || {
    echo "Pudełko radiowe nadal ma sieć Thread z kopii ESP - w panelu (zakładka „Radia”) utwórz nową sieć albo"
    echo "odtwórz poprzednią (dataset w data/otbr/dataset-active.txt, jeśli jest)."
    return 0
  }
  docker compose up -d otbr >/dev/null 2>&1 || true
  wait_otbr || { echo "UWAGA: border router nie odpowiada - sprawdź sieć Thread: docker exec otbr ot-ctl state"; return 0; }
  if [ -f data/otbr/dataset-active.txt ]; then
    local role
    role="$(apply_dataset "$(head -1 data/otbr/dataset-active.txt | tr -d '\r\n ')")" \
      && echo "Dongle wrócił do sieci Thread sprzed importu (rola: $role)." \
      || echo "UWAGA: dongle nie wrócił do sieci sprzed importu (rola: $role) - sprawdź: docker exec otbr ot-ctl state"
  else
    otctl thread stop >/dev/null || true
    otctl ifconfig down >/dev/null || true
    otctl factoryreset >/dev/null || true
    echo "Dongle opuścił sieć Thread z kopii ESP (brak zapisanej sieci sprzed importu) - nową utworzy: sudo ./host/init-thread.sh"
  fi
}

if [ -n "$ROLLBACK" ]; then
  SAFE="${ROLLBACK%/}"
  [ -d "$SAFE" ] && [ -f "$SAFE/.env" ] || die "$SAFE nie jest katalogiem pre-import-* z tego skryptu"
  echo "Wycofanie importu: wraca stan z $SAFE (sprzed importu)."
  confirm "Zatrzymać usługi i przywrócić stan sprzed importu?"
  docker compose --profile "$THREAD_PROFILE" stop >/dev/null 2>&1 || true
  restore_from "$SAFE"
  restore_thread
  docker compose up -d
  echo "Przywrócono stan sprzed importu (pełna kopia sprzed importu jest w backups-update/)."
  echo "Ta bramka nie używa już tożsamości bramki ESP - bramkę ESP można włączyć z powrotem."
  exit 0
fi

[ -n "$FILE" ] || die "podaj plik kopii bramki ESP (.m2s); pomoc: $0 --help"
FILE="$(readlink -f "$FILE")"
[ -f "$FILE" ] && [ -r "$FILE" ] || die "nie można odczytać $FILE"
grep -q 'MATTER_VENDOR_ID' docker-compose.yml || die "docker-compose.yml nie przekazuje MATTER_VENDOR_ID - zaktualizuj bramkę (host/update.sh)"

if [ "$NETWORK_ONLY" = 1 ] && m2s_bridge_exists config/supla/supla-device.yaml; then
  die "istnieje konfiguracja kanałów SUPLA - import wymaga świeżej instalacji"
fi
# Usługa ma PrivateTmp=yes. Docker montuje ścieżki z hosta, gdzie prywatnego /tmp usługi nie widać.
WORK="$(mktemp -d "$DIR/.m2s-import.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
# Kontener łącznika działa jako uid 1000: kopia (z sekretami) tylko dla tego użytkownika. Katalog roboczy
# zostaje katalogiem roota (0711 - tylko przejście), więc uid 1000 nie podmieni w nim wpisów.
install -m 0600 -o 1000 -g 1000 "$FILE" "$WORK/kopia.m2s"
mkdir -m 0700 "$WORK/root" "$WORK/otbr"
chmod 711 "$WORK"
IMPORT_ARGS=()
[ "$WIFI" = 1 ] && IMPORT_ARGS+=(--with-wifi)
[ "$NETWORK_ONLY" = 1 ] && IMPORT_ARGS+=(--network-only)

# --- 1. próba w kontenerze łącznika: plik, wersja firmware, odwzorowanie (nic nie zapisuje) ---
say "Sprawdzam kopię (próba bez zapisu)"
docker compose run --rm --no-deps -T bridge import-esp --help >/dev/null 2>&1 \
  || die "obraz łącznika nie zna polecenia import-esp - zaktualizuj bramkę (host/update.sh) albo zbuduj obraz (docker compose build bridge)"
# Wszystkie zapisy roota w $WORK/root przed oddaniem go uid 1000 - potem uid 1000 może tam podmieniać wpisy.
mkdir -m 0700 "$WORK/root/config"
# Odczyt bez podążania za dowiązaniami: dowiązanie w config/ nie przeniesie tu pliku spoza katalogu łącznika.
if m2s_bridge_exists config/devices.yaml; then
  ( umask 077; m2s_bridge_read config/devices.yaml 16777216 > "$WORK/root/config/devices.yaml" )
fi
m2s_chown_bridge "$WORK/root"
set +e
docker compose run --rm --no-deps -T -v "$WORK:/import:ro" bridge \
  import-esp /import/kopia.m2s --output-root /import/root --dry-run "${IMPORT_ARGS[@]}" 2>&1 | m2s_term_text
STATUS=$?
set -e
[ "$STATUS" = 0 ] || die "import niemożliwy (szczegóły w dzienniku)"
[ "$DRY" = 1 ] && { echo "Próba (--dry-run): niczego nie zmieniono."; exit 0; }

# --- 2. sprawdzenie instalacji ---
say "Sprawdzam instalację"
MODE="$(ensure_thread_profile)"
[ "$MODE" = unknown ] && die "nie wiadomo, skąd bramka ma radio Thread (COMPOSE_PROFILES w .env)"
MATTER_DATA="$(find data/matter -mindepth 1 -maxdepth 1 ! -name logs 2>/dev/null | head -1 || true)"
if [ -n "$MATTER_DATA" ]; then
  if [ -n "$(docker compose ps -q --status running matter-server 2>/dev/null)" ] \
     && NODES="$(docker compose run --rm --no-deps -T bridge nodes 2>/dev/null)"; then
    if grep -q 'node_id=' <<<"$NODES"; then
      echo "$NODES" | grep 'node_id=' | m2s_term_text
      die "kontroler Matter ma już sparowane urządzenia - import jest tylko do świeżej instalacji"
    fi
    echo "Kontroler Matter działa i nie ma sparowanych urządzeń - jego dane trafią do kopii i na bok."
  elif [ "$FORCE_EMPTY" = 1 ]; then
    echo "UWAGA: data/matter nie jest pusty, a kontroler nie odpowiada - --force-empty-check: przyjmuję bez sprawdzenia."
  else
    die "data/matter nie jest pusty, a kontroler Matter nie odpowiada - nie da się sprawdzić, że nie ma w nim urządzeń.
Uruchom usługi (docker compose up -d) i powtórz albo dodaj --force-empty-check, jeśli wiesz, że to świeża instalacja."
  fi
fi
if [ "$NETWORK_ONLY" = 1 ]; then
  echo "Tylko sieć Thread i urządzenia Matter. Konto i tożsamość SUPLA tej instalacji pozostaną bez zmian."
elif [ -s data/supla/guid_auth.yaml ]; then
  echo "Ta instalacja ma już własną tożsamość SUPLA (data/supla/guid_auth.yaml) - zostanie odłożona na bok;"
  echo "jeśli zdążyła się zarejestrować, usuń to puste urządzenie w SUPLA Cloud."
fi
cat <<MSG

Bramka ESP musi być WYŁĄCZONA NA STAŁE (odłączona od zasilania) - przed importem i po nim.
Włączona bramka ESP z tym samym kontrolerem Matter psułaby pracę obu.
MSG
confirm "Bramka ESP jest wyłączona i nie zostanie włączona. Kontynuować import?"

# --- 3. pełna kopia i zatrzymanie usług ---
UPDATE_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")"
say "Pełna kopia zapasowa do $UPDATE_DIR"
M2S_BACKUP_DIR="$UPDATE_DIR" M2S_BACKUP_KEEP="${M2S_UPDATE_KEEP:-5}" "$DIR/host/backup.sh"
say "Zatrzymuję usługi"
docker compose --profile "$THREAD_PROFILE" stop >/dev/null

SAFE="pre-import-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$SAFE/data/otbr" "$SAFE/config/supla"
chmod 700 "$SAFE"
cp -a .env "$SAFE/.env"
[ "$NETWORK_ONLY" = 0 ] || touch "$SAFE/network-only"
for item in $DATA_DIRS; do
  [ -e "data/$item" ] && mv "data/$item" "$SAFE/data/"
done
for item in $CONFIG_FILES; do
  if [ "$item" = devices.yaml ]; then
    if m2s_bridge_exists config/devices.yaml; then ( umask 077; m2s_bridge_read config/devices.yaml 16777216 > "$SAFE/config/devices.yaml" ); fi
  else
    config_aside "$item" "$SAFE/config/$item"
  fi
done
[ -f data/otbr/dataset-active.txt ] && cp -a data/otbr/dataset-active.txt "$SAFE/data/otbr/"
rm -rf data/esp-import
# data/ należy do roota: nowe katalogi nie mogą zostać podmienione, zanim dostaną właściciela uid 1000.
mkdir -p data/matter data/esp-import data/otbr
chown -h 1000:1000 data/matter data/esp-import config
SUPLA_MOUNT=()
if [ "$NETWORK_ONLY" = 0 ]; then
  mkdir -p data/supla
  chown -h 1000:1000 data/supla
  m2s_bridge_mkdir config/supla 700
  SUPLA_MOUNT=(-v "$DIR/data/supla:/m2s/data/supla")
fi
echo "Dotychczasowy stan odłożony do $DIR/$SAFE"

fail() {   # błąd po zmianach: przywrócenie stanu sprzed importu i start usług
  echo "BŁĄD: $*" >&2
  echo "Przywracam stan sprzed importu..." >&2
  docker compose --profile "$THREAD_PROFILE" stop >/dev/null 2>&1 || true
  restore_from "$SAFE" >&2
  restore_thread >&2
  docker compose up -d >/dev/null 2>&1 || true
  echo "Przywrócono stan sprzed importu (pełna kopia: $UPDATE_DIR)." >&2
  exit 1
}

# --- 4. import ---
say "Import"
# Jako uid 1000 (użytkownik obrazu), tylko z katalogami, które import zapisuje; dataset Thread do $WORK/otbr.
chown -h 1000:1000 "$WORK/otbr"
docker compose run --rm --no-deps -T -v "$DIR/config:/m2s/config" -v "$DIR/data/matter:/m2s/data/matter" \
  "${SUPLA_MOUNT[@]}" -v "$DIR/data/esp-import:/m2s/data/esp-import" \
  -v "$WORK/otbr:/m2s/data/otbr" -v "$WORK/kopia.m2s:/import/kopia.m2s:ro" bridge \
  import-esp /import/kopia.m2s --output-root /m2s --replace "${IMPORT_ARGS[@]}" 2>&1 | m2s_term_text \
  || fail "import nie powiódł się"
IMPORT_ENV="$(m2s_bridge_read data/esp-import/import.env 65536)" || fail "import nie zapisał data/esp-import/import.env"
IMPORTED_DATASET="$(m2s_io "$WORK/otbr" read dataset-active.txt 4096 2>/dev/null | head -1 | tr -d '\r\n ' || true)"
[[ "$IMPORTED_DATASET" =~ ^[0-9a-fA-F]{20,510}$ ]] || fail "import nie zapisał poprawnego datasetu sieci Thread"
printf '%s\n' "$IMPORTED_DATASET" | m2s_root_write data/otbr/dataset-active.txt 600 \
  || fail "nie można zapisać data/otbr/dataset-active.txt (katalog musi należeć do roota)"
VENDOR="$(sed -n 's/^MATTER_VENDOR_ID=\([0-9]\{1,5\}\)$/\1/p' <<<"$IMPORT_ENV")"
FABRIC="$(sed -n 's/^MATTER_FABRIC_ID=\([0-9]\{1,20\}\)$/\1/p' <<<"$IMPORT_ENV")"
NODES_EXPECTED="$(sed -n 's/^M2S_IMPORT_NODES=\([0-9]*\)$/\1/p' <<<"$IMPORT_ENV")"
CHANNELS="$(sed -n 's/^M2S_IMPORT_CHANNELS=\([0-9]*\)$/\1/p' <<<"$IMPORT_ENV")"
[ -n "$VENDOR" ] && [ -n "$FABRIC" ] || fail "brak MATTER_VENDOR_ID albo MATTER_FABRIC_ID w data/esp-import/import.env"
if [ "$NETWORK_ONLY" = 1 ]; then
  [ "$CHANNELS" = 0 ] && grep -qx 'M2S_IMPORT_NETWORK_ONLY=1' <<<"$IMPORT_ENV" \
    || fail "łącznik nie potwierdził importu tylko sieci Thread i urządzeń Matter"
fi
# Przed pierwszym startem kontrolera: bez tych wartości matterjs-server utworzyłby nowy kontroler zamiast przejąć ten z kopii.
set_env_var MATTER_VENDOR_ID "$VENDOR"
set_env_var MATTER_FABRIC_ID "$FABRIC"
echo "Plik .env: MATTER_VENDOR_ID=$VENDOR, MATTER_FABRIC_ID=$FABRIC"
DATASET="$(head -1 data/otbr/dataset-active.txt | tr -d '\r\n ')"
[[ "$DATASET" =~ ^[0-9a-fA-F]{20,}$ ]] || fail "brak datasetu sieci Thread po imporcie"

# --- 5. sieć Thread z kopii ---
THREAD_OK=0
if [ "$MODE" = usb ]; then
  say "Sieć Thread z kopii na donglu (otbr)"
  docker compose up -d otbr >/dev/null
  wait_otbr || fail "border router nie odpowiada (docker logs otbr)"
  if STATE="$(apply_dataset "$DATASET")"; then THREAD_OK=1; fi
  echo "Rola w sieci Thread: $STATE"
fi

# --- 6. kontroler Matter i łącznik (supla jeszcze nie) ---
say "Uruchamiam kontroler Matter i łącznik"
docker compose up -d mqtt matter-server bridge >/dev/null
NODES=""
for _ in $(seq 1 40); do
  NODES="$(docker compose exec -T bridge m2s-bridge nodes 2>/dev/null)" && break
  NODES=""
  sleep 3
done
[ -n "$NODES" ] || fail "kontroler Matter nie odpowiada (docker logs matter-server)"
MLOG="$(docker logs matter-server 2>&1 | sed 's/\x1b\[[0-9;]*m//g' || true)"
if ! grep -q 'Added legacy fabric' <<<"$MLOG" || grep -q 'Legacy data error\|Skipped migration\|other than the legacy one' <<<"$MLOG"; then
  grep -i 'legacy' <<<"$MLOG" | tail -5 >&2 || true
  fail "kontroler Matter nie przejął danych z kopii"
fi
NODES_FOUND="$(grep -c 'node_id=' <<<"$NODES" || true)"
echo "Kontroler Matter przejął kontroler z kopii: węzłów $NODES_FOUND z $NODES_EXPECTED."

if [ "$MODE" = box ]; then
  say "Sieć Thread z kopii na pudełku radiowym"
  if printf '%s\n' "$DATASET" | docker compose exec -T bridge m2s-bridge radio-dataset --set --if-empty 2>&1 | m2s_term_text; then
    THREAD_OK=1
  else
    # Brak przypisanego radia, inna sieć albo niedostępne pudełko. Użytkownik dokończy w panelu.
    printf '%s\n' "$DATASET" | m2s_bridge_write config/esp-thread.txt 600 \
      || fail "nie udało się przygotować sieci Thread z kopii ESP dla panelu"
  fi
elif [ "$THREAD_OK" = 1 ]; then
  printf '%s\n' "$DATASET" | docker compose exec -T bridge m2s-bridge set-thread-dataset - >/dev/null \
    || echo "UWAGA: nie udało się przekazać datasetu kontrolerowi (parowanie nowych urządzeń) - powtórz: sudo ./host/init-thread.sh"
fi

# --- 7. kontrola konfiguracji SUPLA, supla na końcu ---
if [ "$NETWORK_ONLY" = 1 ]; then
  # Entrypoint czeka na konfigurację, dopóki użytkownik nie doda pierwszego kanału.
  docker compose up -d supla >/dev/null || fail "nie udało się uruchomić usługi SUPLA"
  RESULT=network_only
else
  say "Sprawdzam konfigurację SUPLA"
  sleep 5
  LOCKED="$(m2s_bridge_read config/supla/channels.lock.json 16777216 2>/dev/null | grep -c '"type"' || true)"
  [ "$LOCKED" = "$CHANNELS" ] || fail "config/supla/channels.lock.json ma $LOCKED kanałów zamiast $CHANNELS"
  if docker logs bridge 2>&1 | grep -q 'konfiguracja SUPLA:'; then
    docker logs bridge 2>&1 | grep 'konfiguracja SUPLA:' | tail -3 >&2
    fail "łącznik zgłasza błąd konfiguracji SUPLA"
  fi
  docker compose up -d supla >/dev/null
  RESULT=""
  for _ in $(seq 1 45); do
    SLOG="$(docker logs supla 2>&1 || true)"
    if grep -q 'Channel conflict' <<<"$SLOG"; then RESULT=conflict; break; fi
    if grep -q 'Incorrect device GUID\|Incorrect AuthKey\|Bad credentials\|Registration disabled\|Device limit exceeded\|Device is disabled\|ODMOWA STARTU' <<<"$SLOG"; then
      RESULT=refused; break
    fi
    if grep -q 'Registered and ready' <<<"$SLOG"; then RESULT=ok; break; fi
    sleep 2
  done
  if [ "$RESULT" = conflict ] || [ "$RESULT" = refused ]; then
    docker compose stop supla >/dev/null
    grep 'Channel conflict\|Incorrect\|Bad credentials\|disabled\|limit\|ODMOWA' <<<"$SLOG" | tail -3 >&2
    cat >&2 <<MSG

STOP: serwer SUPLA odrzucił urządzenie ($RESULT) - supla zatrzymane, żeby nie próbowało w kółko.
Nic nie zostało usunięte ani w SUPLA Cloud, ani w bramce. Wycofanie:
  sudo ./host/import-esp.sh --rollback $SAFE
Potem możesz włączyć z powrotem bramkę ESP (ta bramka nie używa już jej tożsamości).
Zgłoś problem razem z data/esp-import/summary.txt (bez sekretów) i fragmentem: docker logs supla
MSG
    exit 2
  fi
fi

# --- 8. raport ---
ONLINE="$(docker compose exec -T bridge m2s-bridge nodes 2>/dev/null | grep -c 'dostępny=tak' || true)"
echo
echo "Import zakończony."
echo "  Węzły Matter: $NODES_FOUND przeniesionych (w kopii $NODES_EXPECTED), dostępnych teraz: $ONLINE"
echo "  (urządzenia zgłaszają się po kilku minutach - sprawdź: docker compose exec bridge m2s-bridge nodes)"
case "$RESULT" in
  network_only) echo "  SUPLA: pominięto konto i kanały z kopii. Skonfiguruj SUPLA i dodaj kanały w panelu" ;;
  ok) echo "  SUPLA: Registered and ready - to samo urządzenie, kanałów: $CHANNELS" ;;
  *) echo "  SUPLA: brak potwierdzenia rejestracji po 90 s - sprawdź: docker logs supla (szukaj „Registered and ready”)" ;;
esac
if [ "$THREAD_OK" != 1 ]; then
  if [ "$MODE" = box ]; then
    echo "  Sieć Thread: w zakładce Radia wybierz pudełko i opcję „Wgraj sieć Thread z kopii ESP”."
  else
    echo "  Sieć Thread: NIE ustawiona - patrz komunikaty wyżej; bez niej urządzenia są niedostępne."
  fi
fi
echo "  Podsumowanie importu: data/esp-import/summary.txt; stan sprzed importu: $SAFE; kopia: $UPDATE_DIR"
echo "  Wycofanie: sudo ./host/import-esp.sh --rollback $SAFE"
echo "Bramki ESP nie włączaj ponownie."

# shellcheck shell=bash disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wspólne funkcje skryptów host/* uruchamianych jako root: układ katalogu projektu i bezpieczna wymiana
# plików z katalogami, do których może pisać łącznik (uid 1000).
#
# 1. Katalog projektu (kod, host/*.sh, pliki compose, .env) należy do roota i nikt poza nim w nim nie pisze -
#    także w żadnym katalogu nadrzędnym aż do „/”. Inaczej każdy, kto może zmienić host/maintenance.sh,
#    .env (COMPOSE_FILE) albo podmienić katalog, ma roota przez jednostki systemd. `m2s_require_safe_layout`
#    sprawdza to na początku każdego skryptu roota, a instalacja jednostek i aktualizacja bez tego odmawiają.
#
# 2. Katalogi config/, data/matter, data/supla, data/bridge, data/zigbee należą do uid 1000. Każdy, kto może
#    w nich pisać, może podmienić plik na dowiązanie symboliczne albo twarde, także w trakcie działania
#    skryptu. Uid 1000 na hoście to zwykle prawdziwe konto z katalogiem domowym (i sudo), więc samo
#    zrzucenie uprawnień nie wystarcza. Dlatego root nigdy nie otwiera ścieżek w tych katalogach po nazwie:
#    każdy odczyt, zapis, usunięcie i pakowanie robi host/lib-safe-io.py (openat z O_NOFOLLOW od deskryptora
#    katalogu, zapis przez nowy plik tymczasowy i renameat, odczyt tylko zwykłych plików z jednym
#    dowiązaniem). Pomocnik startuje jako root i sam, przed dostępem do plików, zrzuca uprawnienia do
#    uid 1000 bez grup i wyłącza możliwość śledzenia (PR_SET_DUMPABLE=0) - samo `setpriv` + exec zostawiało
#    proces, który konto uid 1000 mogło śledzić ptrace, zatrzymać albo podszyć się pod jego wyjście.
#    Wejście, wyjście i błędy to zawsze potoki (nigdy terminal roota), każde wywołanie ma limit czasu.
#
# 3. Root zapisuje bezpośrednio tylko w katalogach należących do niego w całej ścieżce (`m2s_root_write`),
#    a katalogi kopii zapasowych (`m2s_backup_dir`) są root:1000 0750 - bez dowiązań i plików specjalnych.
#
# Plik jest dołączany przez `source`, sam niczego nie robi.

M2S_BRIDGE_UID=1000
M2S_SAFE_IO_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/lib-safe-io.py"

m2s_io() {   # m2s_io <katalog> <operacja> [argumenty]: host/lib-safe-io.py (zrzuca uprawnienia sam; opis operacji tam)
  if ! command -v python3 >/dev/null 2>&1; then
    echo "brak python3 - nie da się bezpiecznie wymieniać plików z łącznikiem (apt-get install python3)" >&2
    return 126
  fi
  local limit="${M2S_IO_TIMEOUT:-120}"
  case "${2:-}" in pack|rmtree) limit="${M2S_IO_TIMEOUT_LONG:-1800}" ;; esac
  # Dane wejściowe tylko dla „write” i zawsze przez potok; poza tym /dev/null. Wyjście i błędy przez
  # potoki czytane tutaj, nie przez terminal. Zatrzymany albo zawieszony pomocnik kończy `timeout`.
  local -
  set -o pipefail
  if [ "${2:-}" = write ]; then
    cat | { timeout -k 10 "$limit" python3 -I -S "$M2S_SAFE_IO_PY" "$@" 2>&1 1>&3 3>&- | cat >&2; } 3>&1 | cat
  else
    { timeout -k 10 "$limit" python3 -I -S "$M2S_SAFE_IO_PY" "$@" </dev/null 2>&1 1>&3 3>&- | cat >&2; } 3>&1 | cat
  fi
}

m2s_bridge_split() {   # m2s_bridge_split <ścieżka>: „katalog-łącznika<TAB>reszta” (config/..., data/<katalog>/...)
  case "$1" in
    config/?*) printf 'config\t%s\n' "${1#config/}" ;;
    data/?*/?*) local rest="${1#data/}"; printf 'data/%s\t%s\n' "${rest%%/*}" "${rest#*/}" ;;
    /*/?*) printf '%s\t%s\n' "$(dirname -- "$1")" "$(basename -- "$1")" ;;
    *) echo "m2s_bridge_split: ścieżka spoza katalogów łącznika: $1" >&2; return 2 ;;
  esac
}

m2s_bridge_op() {   # m2s_bridge_op <operacja> <ścieżka> [argumenty]
  local op="$1" split base rel
  split="$(m2s_bridge_split "$2")" || return 2
  base="${split%%$'\t'*}"; rel="${split#*$'\t'}"
  shift 2
  m2s_io "$base" "$op" "$rel" "$@"
}

m2s_bridge_write() {   # m2s_bridge_write <plik> [prawa] [--sanitize]: standardowe wejście do pliku łącznika
  cat | m2s_bridge_op write "$1" "${2:-600}" "${@:3}"
}

m2s_bridge_read() {   # m2s_bridge_read <plik> [limit bajtów]: treść pliku łącznika na standardowe wyjście
  m2s_bridge_op read "$1" "${2:-16777216}" | cat
  return "${PIPESTATUS[0]}"
}

m2s_bridge_exists() { m2s_bridge_op exists "$1" 2>/dev/null; }   # 0 - zwykły plik
m2s_bridge_rm() { local f; for f in "$@"; do m2s_bridge_op rm "$f" || return 1; done; }
m2s_bridge_rmtree() { m2s_bridge_op rmtree "$1"; }
m2s_bridge_mkdir() { m2s_bridge_op mkdir "$1" "${2:-700}"; }

m2s_root_dir() {   # m2s_root_dir <katalog>: katalog roota bez zapisu dla innych - także każdy nadrzędny
  local path
  [ -d "$1" ] && [ ! -L "$1" ] || return 1
  path="$(cd "$1" && pwd -P)" || return 1
  while :; do
    case "$(stat -c %u -- "$path")" in 0|"$EUID") ;; *) return 1 ;; esac
    # Katalog nadrzędny z bitem sticky (np. /tmp) chroni wpisy roota przed podmianą.
    if [ -n "$(find "$path" -maxdepth 0 -perm /022 2>/dev/null)" ] && [ -z "$(find "$path" -maxdepth 0 -perm -1000)" ]; then
      return 1
    fi
    [ "$path" = / ] && return 0
    path="$(dirname -- "$path")"
  done
}

m2s_root_write() {   # m2s_root_write <plik> [prawa]: standardowe wejście do pliku w katalogu roota (plik tymczasowy + mv)
  local dir tmp
  dir="$(dirname -- "$1")"
  m2s_root_dir "$dir" || { echo "katalog $dir nie należy wyłącznie do roota - nie zapisuję $1" >&2; return 1; }
  tmp="$(mktemp "$dir/.m2s-tmp.XXXXXX")" || return 1
  if cat > "$tmp" && chmod "${2:-600}" "$tmp" && mv -fT -- "$tmp" "$1"; then return 0; fi
  rm -f -- "$tmp"
  return 1
}

m2s_backup_dir() {   # m2s_backup_dir <katalog>: katalog kopii root:1000 0750, kopie stanu root:1000 0640
  # Łącznik (gid 1000) czyta kopie do pobrania z panelu, ale nie może ich zmienić, podmienić ani dopisać
  # własnych - root rozpakowuje je przy odtworzeniu. Najpierw katalog: od tej chwili uid 1000 nie zmieni
  # w nim żadnego wpisu. Instalacje sprzed tej zmiany miały katalog uid 1000 0700, więc mogą w nim zostać
  # podłożone dowiązania i pliki specjalne: są usuwane (sama nazwa, cel zostaje nietknięty), a podkatalog
  # zatrzymuje pracę - root zapisuje tu tylko przez mktemp i mv, ale nie zgaduje, co jest w środku.
  local dir="$1" bad
  [ ! -L "$dir" ] || { echo "katalog kopii $dir jest dowiązaniem symbolicznym - odmawiam" >&2; return 1; }
  mkdir -p -- "$dir"
  m2s_root_dir "$(dirname -- "$dir")" || { echo "katalog nadrzędny $dir nie należy wyłącznie do roota - odmawiam" >&2; return 1; }
  chown -h 0:"$M2S_BRIDGE_UID" -- "$dir"
  chmod 750 -- "$dir"
  find "$dir" -mindepth 1 -maxdepth 1 \( \( ! -type f ! -type d \) -o \( -type f -links +1 \) \) -exec rm -f -- {} +
  bad="$(find "$dir" -mindepth 1 -maxdepth 1 -type d -print -quit)"
  [ -z "$bad" ] || { echo "w katalogu kopii jest podkatalog $bad - przenieś go, potem powtórz" >&2; return 1; }
  find "$dir" -mindepth 1 -maxdepth 1 -type f ! -user 0 -exec chown -h 0:"$M2S_BRIDGE_UID" -- {} +
  find "$dir" -mindepth 1 -maxdepth 1 -type f -regextype posix-extended \
    -regex '.*/m2s-(backup|manual|reset)-[0-9]{8}-[0-9]{6}\.tar\.gz' -exec chmod 640 -- {} +
  find "$dir" -mindepth 1 -maxdepth 1 -type f -perm /022 -exec chmod go-w -- {} +
}

m2s_root_only_dir() {   # m2s_root_only_dir <katalog>: katalog root:root 0700 (dzienniki, kopie wysłane z panelu)
  local dir="$1"
  [ ! -L "$dir" ] || { echo "$dir jest dowiązaniem symbolicznym - odmawiam" >&2; return 1; }
  mkdir -p -- "$dir"
  chown -h 0:0 -- "$dir"
  chmod 700 -- "$dir"
  m2s_root_dir "$dir"
}

m2s_env_get() {   # m2s_env_get <klucz> [plik]: wartość z .env odczytana jak przez docker compose
  # (spacje wokół, cudzysłowy, komentarz „ #” po wartości bez cudzysłowów, „export ”); ostatnie wystąpienie.
  local key="$1" file="${2:-${DIR:-.}/.env}" line value result="" found=0
  [ -f "$file" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=[[:space:]]*(.*)$ ]] || continue
    [ "${BASH_REMATCH[2]}" = "$key" ] || continue
    value="${BASH_REMATCH[3]}"
    if [[ "$value" =~ ^\"([^\"]*)\" ]] || [[ "$value" =~ ^\'([^\']*)\' ]]; then
      value="${BASH_REMATCH[1]}"
    else
      [[ "$value" =~ ^(.*[^[:space:]]|)[[:space:]]+#.*$ ]] && value="${BASH_REMATCH[1]}"
      [[ "$value" == \#* ]] && value=""
      value="${value%"${value##*[![:space:]]}"}"
    fi
    result="$value"; found=1
  done < "$file"
  [ "$found" = 1 ] && printf '%s' "$result"
}

m2s_maintenance_enabled() {   # zlecenia odtworzenia i stanu początkowego z panelu: tylko przy jawnym M2S_HOST_MAINTENANCE=1
  [ "$(m2s_env_get M2S_HOST_MAINTENANCE 2>/dev/null)" = 1 ]
}

m2s_auto_update_enabled() {   # brak ustawienia oznacza zgodę, błędna wartość blokuje automat
  local value
  value="$(m2s_env_get M2S_AUTO_UPDATE 2>/dev/null || echo 1)"
  [ "$value" = 1 ]
}

m2s_panel_update_enabled() {   # aktualizacja bramki zlecana z panelu: tylko przy jawnym M2S_PANEL_UPDATE=1
  [ "$(m2s_env_get M2S_PANEL_UPDATE 2>/dev/null)" = 1 ]
}

m2s_host_lock() {   # m2s_host_lock [sekundy]: jedna praca roota naraz (aktualizacja, kopia, odtworzenie, stan początkowy)
  # Blokada flock na logs/host.lock (katalog tylko dla roota) trzymana do końca procesu. Skrypty uruchamiane przez
  # skrypt, który ją już ma (update.sh -> backup.sh, maintenance.sh -> restore.sh), dziedziczą deskryptor
  # i zmienną M2S_HOST_LOCK_HELD - nie czekają same na siebie. Bez argumentu: od razu błąd, gdy zajęta.
  local wait="${1:-0}" real
  real="$(cd "$DIR" && pwd -P)" || return 1
  [ "${M2S_HOST_LOCK_HELD:-}" = "$real" ] && return 0
  command -v flock >/dev/null || { echo "brak polecenia flock (pakiet util-linux)" >&2; return 1; }
  m2s_root_only_dir "$real/logs" || return 1
  exec {M2S_HOST_LOCK_FD}>>"$real/logs/host.lock" || return 1
  local -a mode=(-n)
  [ "$wait" -gt 0 ] 2>/dev/null && mode=(-w "$wait")
  if ! flock "${mode[@]}" "$M2S_HOST_LOCK_FD"; then
    echo "trwa inna praca na hoście (aktualizacja, kopia zapasowa, odtworzenie albo stan początkowy) - spróbuj za kilka minut" >&2
    return 1
  fi
  export M2S_HOST_LOCK_HELD="$real"
}

m2s_safe_text() {   # m2s_safe_text <tekst> [długość]: tekst z archiwum/zlecenia do komunikatu - bez znaków spoza listy
  printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._/:=+ -' '?' | head -c "${2:-120}"
}

m2s_term_text() {   # filtr: wyjście łącznika albo kontenera (nazwy urządzeń, odpowiedzi pudełek) na terminal roota -
  # bez znaków sterujących (sekwencje ESC i CSI mogłyby zmieniać terminal); polskie litery zostają.
  LC_ALL=C tr -d '\000-\010\013-\037\177' | LC_ALL=C sed 's/\xc2[\x80-\x9f]//g'
}

# Wspólny format dla update.sh i wywołanej przez niego kopii. Panel czyta ostatni
# wiersz „== ”. Każdy z sześciu kroków ma tę samą wagę, niezależnie od czasu trwania.
m2s_update_progress() {   # numer kroku, procent kroku, opis wykonywanej czynności
  local total=$(( (($1 - 1) * 100 + $2) / 6 ))
  printf '== %s/6 [%d%% całości, %d%% kroku] %s\n' "$1" "$total" "$2" "$3"
}

# --- układ katalogu projektu -------------------------------------------------------------------------

# Wpisy katalogu projektu, które nie są kodem: dane, kopie, dzienniki, katalogi robocze skryptów.
M2S_STATE_ENTRIES=(config data backups backups-update backups-upload logs rcp-build .env
                   'pre-restore-*' 'pre-import-*' 'failed-import-*' '.m2s-*')

m2s_layout_problems() {   # m2s_layout_problems <katalog projektu>: „PARENT|TREE opis” w wierszach; pusto = dobrze
  local real path owner mode entry
  real="$(cd "$1" && pwd -P)" || { echo "TREE brak katalogu $1"; return; }
  path="$(dirname -- "$real")"
  while :; do
    owner="$(stat -c %u -- "$path")"; mode="$(stat -c %a -- "$path")"
    if [ "$owner" != 0 ] && [ "$owner" != "$EUID" ]; then
      echo "PARENT $path: właściciel uid $owner (ma być root)"
    elif [ $((8#$mode & 8#022)) -ne 0 ] && [ $((8#$mode & 8#1000)) -eq 0 ]; then
      echo "PARENT $path: zapis dla grupy albo innych (prawa $mode)"
    fi
    [ "$path" = / ] && break
    path="$(dirname -- "$path")"
  done
  local -a prune=()
  for entry in "${M2S_STATE_ENTRIES[@]}"; do prune+=(-path "$real/$entry" -o); done
  # Sam katalog projektu i cały kod: właściciel root, bez zapisu dla grupy i innych (dowiązania - tylko właściciel).
  find "$real" \( "${prune[@]}" -false \) -prune -o \( ! -uid "$EUID" -o \( ! -type l -perm /022 \) \) \
    -printf 'TREE %p: właściciel uid %U, prawa %m\n' 2>/dev/null | head -20
  if [ -e "$real/.env" ] || [ -L "$real/.env" ]; then
    if [ -L "$real/.env" ] || [ ! -f "$real/.env" ]; then echo "TREE $real/.env: to nie jest zwykły plik"
    elif [ "$(stat -c %u "$real/.env")" != "$EUID" ] || [ -n "$(find "$real/.env" -perm /077)" ]; then
      echo "TREE $real/.env: ma należeć do roota z prawami 600 (jest uid $(stat -c %u "$real/.env"), $(stat -c %a "$real/.env"))"
    fi
  fi
  # Pliki z kilkoma dowiązaniami twardymi w kodzie: ta sama treść pod nazwą, którą ktoś inny może zmienić.
  find "$real" \( "${prune[@]}" -false \) -prune -o -type f -links +1 -printf 'TREE %p: kilka dowiązań twardych\n' 2>/dev/null | head -5
  # Git uruchamiany jako root (host/update.sh): bez poleceń i przekierowań z konfiguracji repozytorium.
  if [ -f "$real/.git/config" ] && LC_ALL=C grep -Eiq \
      '^[[:space:]]*\[[[:space:]]*(include|includeif|filter|diff|merge|credential|url|alias)([[:space:]"]|\])|^[[:space:]]*(fsmonitor|hookspath|sshcommand|askpass|editor|pager|gitproxy|worktree|textconv|fsmonitorhookversion)[[:space:]]*=' \
      "$real/.git/config"; then
    echo "TREE $real/.git/config: polecenia albo przekierowania (include, filter, fsmonitor, hooksPath, sshCommand, url...)"
  fi
  if [ -d "$real/.git/hooks" ]; then
    find "$real/.git/hooks" -mindepth 1 ! -name '*.sample' -printf 'TREE %p: hak gita\n' 2>/dev/null | head -5
  fi
  # Pliki compose wczytywane bez pytania albo spoza projektu (COMPOSE_FILE ich nie wymienia, compose bierze override sam).
  local compose
  for compose in "$real"/compose.y*ml "$real"/compose.override.y*ml "$real"/docker-compose*.y*ml; do
    [ -e "$compose" ] || continue
    case "${compose##*/}" in
      docker-compose.yml|docker-compose.bluetooth.yml|docker-compose.ble-proxy.yml|docker-compose.zigbee-esp.yml|docker-compose.zigbee-usb.yml|docker-compose.zigbee-box.yml|docker-compose.zigbee-ncp.yml|docker-compose.zigbee-ncp-usb.yml) ;;
      *) echo "TREE $compose: nieznany plik compose (docker compose mógłby go wczytać)" ;;
    esac
  done
  for entry in data data/otbr logs backups-upload; do
    if [ -L "$real/$entry" ]; then echo "TREE $real/$entry: dowiązanie symboliczne"
    elif [ -d "$real/$entry" ] && { [ "$(stat -c %u "$real/$entry")" != "$EUID" ] || [ -n "$(find "$real/$entry" -maxdepth 0 -perm /022)" ]; }; then
      echo "TREE $real/$entry: ma należeć do roota bez zapisu dla innych"
    fi
  done
}

m2s_require_safe_layout() {   # m2s_require_safe_layout [katalog]: kończy pracę, gdy układ nie jest bezpieczny
  local dir="${1:-$DIR}" problems real
  problems="$(m2s_layout_problems "$dir")"
  [ -n "$problems" ] || return 0
  real="$(cd "$dir" 2>/dev/null && pwd -P || echo "$dir")"
  {
    echo "BŁĄD: katalog projektu $real nie jest bezpieczny dla skryptów uruchamianych jako root (także przez"
    echo "jednostki systemd i panel WWW) - kto może zmienić ten kod, ma uprawnienia roota. Problemy:"
    printf '%s\n' "$problems" | sed -E 's/^(PARENT|TREE) /  - /'
    echo "Samo zmienienie właściciela nie wystarcza: nie wiadomo, co zmieniono, póki katalog nie należał do roota."
    echo "Instalacje z wersji 0.5.x i starszych tak wyglądają - to jednorazowe przeniesienie. Pobierz kod od nowa"
    echo "do /opt/matter2supla i przenieś tylko dane, przez kontrolę kopii zapasowej (parowania, sieć Thread"
    echo "i urządzenie SUPLA zostają). Opis: dokumentacja, Aktualizacje -> „Aktualizacja z wersji 0.5.x i starszych”."
    echo "  cd $real && sudo docker compose --profile usb-thread down"
    echo "  sudo tar -C $real -czf /root/m2s-migracja.tar.gz --exclude=data/matter/logs data config .env"
    if [ "$real" = /opt/matter2supla ]; then
      echo "  sudo mv /opt/matter2supla /opt/matter2supla-stary"
    fi
    echo "  sudo git clone https://github.com/enclude/matter2supla-linux-device.git /opt/matter2supla"
    echo "  cd /opt/matter2supla && sudo ./host/restore.sh /root/m2s-migracja.tar.gz --with-env"
    echo "  sudo ./host/install.sh [--lan]"
    echo "(restore.sh pokaże ustawienia przenoszone z .env i zapyta o zgodę; install.sh uruchomi usługi z tymi danymi"
    echo "i przeniesie jednostki kopii zapasowej. Potem starego katalogu nie uruchamiaj - można go usunąć.)"
  } >&2
  exit 1
}

m2s_chown_bridge() {   # m2s_chown_bridge <ścieżka>...: drzewa dla łącznika (uid 1000) - bez plików z kilkoma
  # dowiązaniami twardymi: chown oddałby łącznikowi i-węzeł, który ma też inną nazwę (np. skrypt w host/).
  local bad path
  for path in "$@"; do
    [ -e "$path" ] || [ -L "$path" ] || { echo "BŁĄD: brak $(m2s_safe_text "$path") - nie zmieniam właściciela" >&2; return 1; }
  done
  bad="$(find "$@" -xdev -type f -links +1 -print -quit 2>/dev/null)" || true
  [ -z "$bad" ] || { echo "BŁĄD: $(m2s_safe_text "$bad") ma kilka dowiązań twardych - nie zmieniam właściciela" >&2; return 1; }
  chown -R -h "$M2S_BRIDGE_UID:$M2S_BRIDGE_UID" -- "$@"
}

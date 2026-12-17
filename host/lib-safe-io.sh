# shellcheck shell=bash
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
#    dowiązaniem), uruchomiony z prawami uid 1000 bez grup. Dane płyną przez potoki: proces uid 1000 nie
#    dostaje deskryptorów plików otwartych przez roota.
#
# 3. Root zapisuje bezpośrednio tylko w katalogach należących do niego w całej ścieżce (`m2s_root_write`),
#    a katalogi kopii zapasowych (`m2s_backup_dir`) są root:1000 0750 - bez dowiązań i plików specjalnych.
#
# Plik jest dołączany przez `source`, sam niczego nie robi.

M2S_BRIDGE_UID=1000
M2S_SAFE_IO_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/lib-safe-io.py"

m2s_as_bridge() {   # m2s_as_bridge <polecenie...>: polecenie z prawami uid/gid 1000, bez grup i możliwości
  if ! command -v setpriv >/dev/null 2>&1; then
    echo "brak polecenia setpriv (pakiet util-linux) - nie da się bezpiecznie zapisać plików łącznika" >&2
    return 126
  fi
  setpriv --reuid="$M2S_BRIDGE_UID" --regid="$M2S_BRIDGE_UID" --clear-groups --inh-caps=-all --no-new-privs -- "$@"
}

m2s_io() {   # m2s_io <katalog> <operacja> [argumenty]: host/lib-safe-io.py jako uid 1000 (opis operacji tam)
  if ! command -v python3 >/dev/null 2>&1; then
    echo "brak python3 - nie da się bezpiecznie wymieniać plików z łącznikiem (apt-get install python3-minimal)" >&2
    return 126
  fi
  m2s_as_bridge python3 -I -S "$M2S_SAFE_IO_PY" "$@"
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

m2s_safe_text() {   # m2s_safe_text <tekst> [długość]: tekst z archiwum/zlecenia do komunikatu - bez znaków spoza listy
  printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._/:=+ -' '?' | head -c "${2:-120}"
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
  for entry in data data/otbr logs backups-upload; do
    if [ -L "$real/$entry" ]; then echo "TREE $real/$entry: dowiązanie symboliczne"
    elif [ -d "$real/$entry" ] && { [ "$(stat -c %u "$real/$entry")" != "$EUID" ] || [ -n "$(find "$real/$entry" -maxdepth 0 -perm /022)" ]; }; then
      echo "TREE $real/$entry: ma należeć do roota bez zapisu dla innych"
    fi
  done
}

m2s_require_safe_layout() {   # m2s_require_safe_layout [katalog]: kończy pracę, gdy układ nie jest bezpieczny
  local dir="${1:-$DIR}" problems
  problems="$(m2s_layout_problems "$dir")"
  [ -n "$problems" ] || return 0
  {
    echo "BŁĄD: katalog projektu $dir może zmieniać ktoś inny niż root - skrypty uruchamiane jako root"
    echo "(także przez jednostki systemd i panel WWW) dałyby mu uprawnienia roota. Problemy:"
    printf '%s\n' "$problems" | sed -E 's/^(PARENT|TREE) /  - /'
    if grep -q '^PARENT ' <<<"$problems"; then
      echo "Katalog nadrzędny należy do zwykłego użytkownika albo każdy może w nim pisać. Przenieś projekt"
      echo "do katalogu roota i napraw właścicieli:"
      echo "  sudo mv $dir /opt/matter2supla && cd /opt/matter2supla && sudo ./host/install.sh --fix-owner"
    else
      echo "Naprawa (właściciel root, bez zapisu dla innych; dane łącznika bez zmian):"
      echo "  sudo $dir/host/install.sh --fix-owner"
    fi
  } >&2
  exit 1
}

m2s_fix_layout() {   # m2s_fix_layout <katalog projektu>: kod i .env na roota, bez zapisu dla innych (install.sh --fix-owner)
  local real entry name skip state
  real="$(cd "$1" && pwd -P)" || return 1
  if m2s_layout_problems "$real" | grep -q '^PARENT '; then
    m2s_require_safe_layout "$real"
  fi
  chown -h 0:0 -- "$real"
  chmod go-w -- "$real"
  shopt -s nullglob dotglob
  for entry in "$real"/*; do
    name="${entry##*/}"; skip=0
    for state in "${M2S_STATE_ENTRIES[@]}"; do
      # shellcheck disable=SC2053  # wzorzec z listy
      [[ "$name" == $state ]] && skip=1
    done
    [ "$skip" = 1 ] && continue
    chown -R -h 0:0 -- "$entry"
    [ -L "$entry" ] || chmod -R go-w -- "$entry"
  done
  shopt -u nullglob dotglob
  if [ -f "$real/.env" ] && [ ! -L "$real/.env" ]; then chown -h 0:0 -- "$real/.env"; chmod 600 -- "$real/.env"; fi
  for entry in data data/otbr; do
    if [ -d "$real/$entry" ] && [ ! -L "$real/$entry" ]; then chown -h 0:0 -- "$real/$entry"; chmod go-w -- "$real/$entry"; fi
  done
}

# shellcheck shell=bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wspólne funkcje skryptów host/* uruchamianych jako root: bezpieczne operacje na plikach w katalogach,
# do których może pisać łącznik (uid 1000).
#
# Zasada: katalogi config/, data/matter, data/supla, data/bridge, data/zigbee należą do uid 1000.
# Każdy, kto może w nich pisać (proces łącznika albo użytkownik uid 1000 na hoście), może podmienić
# plik na dowiązanie symboliczne, także w trakcie działania skryptu. Dlatego root:
#   - nigdy nie otwiera do zapisu, nie skraca, nie zmienia właściciela ani praw ścieżki w tych
#     katalogach - robi to `m2s_as_bridge` / `m2s_bridge_write` z prawami uid 1000 (dowiązanie
#     prowadzi wtedy najwyżej tam, dokąd uid 1000 i tak ma dostęp),
#   - pliki od łącznika (zlecenia, wysłana kopia) czyta też jako uid 1000, więc nie odczyta przez
#     dowiązanie pliku dostępnego tylko dla roota,
#   - zapisuje bezpośrednio tylko w katalogach należących do roota i niezapisywalnych dla innych
#     (`m2s_root_write`), a katalogi kopii zapasowych (`m2s_backup_dir`) są root:1000 0750.
#
# Plik jest dołączany przez `source`, sam niczego nie robi.

M2S_BRIDGE_UID=1000

m2s_as_bridge() {   # m2s_as_bridge <polecenie...>: polecenie z prawami uid/gid 1000, bez grup dodatkowych
  if ! command -v setpriv >/dev/null 2>&1; then
    echo "brak polecenia setpriv (pakiet util-linux) - nie da się bezpiecznie zapisać plików łącznika" >&2
    return 126
  fi
  setpriv --reuid="$M2S_BRIDGE_UID" --regid="$M2S_BRIDGE_UID" --clear-groups --no-new-privs -- "$@"
}

m2s_bridge_write() {   # m2s_bridge_write <plik> [prawa]: standardowe wejście do pliku jako uid 1000, zapis atomowy
  # shellcheck disable=SC2016  # zmienne rozwija powłoka uruchomiona jako uid 1000
  m2s_as_bridge /bin/sh -c 'umask 077; t="$1.m2s-tmp.$$"
    if cat > "$t" && chmod "$2" "$t" && mv -f "$t" "$1"; then exit 0; fi
    rm -f "$t"; exit 1' m2s-write "$1" "${2:-600}"
}

m2s_bridge_read() {   # m2s_bridge_read <plik> [bajtów]: treść pliku łącznika (odczyt jako uid 1000, z limitem czasu)
  m2s_as_bridge timeout 10 head -c "${2:-65536}" -- "$1"
}

m2s_root_dir() {   # m2s_root_dir <katalog>: prawdziwy katalog roota (właściciela skryptu), bez zapisu dla grupy i innych
  [ -d "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %u -- "$1")" = "$EUID" ] && [ -z "$(find "$1" -maxdepth 0 -perm /022)" ]
}

m2s_root_write() {   # m2s_root_write <plik> [prawa]: standardowe wejście do pliku w katalogu roota (plik tymczasowy + mv)
  local dir tmp
  dir="$(dirname -- "$1")"
  m2s_root_dir "$dir" || { echo "katalog $dir nie należy wyłącznie do roota - nie zapisuję $1" >&2; return 1; }
  tmp="$(mktemp "$dir/.m2s-tmp.XXXXXX")" || return 1
  if cat > "$tmp" && chmod "${2:-600}" "$tmp" && mv -f -- "$tmp" "$1"; then return 0; fi
  rm -f -- "$tmp"
  return 1
}

m2s_backup_dir() {   # m2s_backup_dir <katalog>: katalog kopii root:1000 0750, kopie stanu root:1000 0640
  # Łącznik (gid 1000) czyta kopie do pobrania z panelu, ale nie może ich zmienić, podmienić ani dopisać
  # własnych - root rozpakowuje je przy odtworzeniu. Najpierw katalog: od tej chwili uid 1000 nie zmieni
  # w nim żadnego wpisu, więc zmiana właściciela plików w środku nie trafi w podstawione dowiązanie.
  local dir="$1"
  [ ! -L "$dir" ] || { echo "katalog kopii $dir jest dowiązaniem symbolicznym - odmawiam" >&2; return 1; }
  mkdir -p -- "$dir"
  chown -h 0:"$M2S_BRIDGE_UID" -- "$dir"
  chmod 750 -- "$dir"
  find "$dir" -mindepth 1 -maxdepth 1 -type f -links 1 ! -user 0 -exec chown -h 0:"$M2S_BRIDGE_UID" -- {} +
  find "$dir" -mindepth 1 -maxdepth 1 -type f -links 1 -regextype posix-extended \
    -regex '.*/m2s-(backup|manual|reset|upload)-[0-9]{8}-[0-9]{6}\.tar\.gz' -exec chmod 640 -- {} +
  find "$dir" -mindepth 1 -maxdepth 1 -type f -links 1 -perm /022 -exec chmod go-w -- {} +
}

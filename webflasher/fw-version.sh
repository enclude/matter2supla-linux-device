#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Wypisuje wersję firmware pudełka radiowego (radio-firmware/) do pokazania na stronie i wpisania
# do firmware (rekord TXT `fw`, GET /api/status).
#
# Użycie: fw-version.sh <katalog-główny-repozytorium> [--no-dirty]
#
# Kolejność źródeł:
#   1. zmienna M2S_FW_VERSION (argument budowy obrazu o tej samej nazwie), jeśli niepusta,
#   2. repozytorium git (katalog .git): `git describe --tags --always` ostatniego commitu, który
#      zmienił radio-firmware/, z końcówką `-dirty`, gdy radio-firmware/ ma niezatwierdzone zmiany
#      (pomijane z --no-dirty),
#   3. plik webflasher/fw-version.txt (zapisuje go pack.sh w paczce do wdrożenia, bez .git),
#   4. w przeciwnym razie błąd - obraz z nieznaną wersją nie powinien trafić na stronę.
#
# Wersja liczona od ostatniej zmiany radio-firmware/, a nie od HEAD: zmiana samej strony nie zmienia
# wersji firmware, więc nie przebudowuje go (cache Dockera) i nie udaje nowego wydania.
set -euo pipefail

ROOT="${1:?Użycie: $0 <katalog-główny-repozytorium> [--no-dirty]}"
DIRTY=1
[ "${2:-}" = "--no-dirty" ] && DIRTY=0

if [ -n "${M2S_FW_VERSION:-}" ]; then
  printf '%s\n' "$M2S_FW_VERSION"
  exit 0
fi

if [ -e "$ROOT/.git" ] && command -v git >/dev/null 2>&1; then
  # safe.directory: w budowie obrazu pliki kontekstu mają innego właściciela niż proces git.
  g() { git -c safe.directory='*' -c core.fileMode=false -C "$ROOT" "$@"; }
  if commit="$(g log -1 --format=%H -- radio-firmware 2>/dev/null)" && [ -n "$commit" ]; then
    version="$(g describe --tags --always "$commit")"
    if [ "$DIRTY" = 1 ]; then
      if ! g diff --quiet HEAD -- radio-firmware 2>/dev/null \
         || [ -n "$(g ls-files --others --exclude-standard -- radio-firmware 2>/dev/null)" ]; then
        version="$version-dirty"
      fi
    fi
    printf '%s\n' "$version"
    exit 0
  fi
fi

if [ -s "$ROOT/webflasher/fw-version.txt" ]; then
  head -n 1 "$ROOT/webflasher/fw-version.txt"
  exit 0
fi

echo "Nie da się ustalić wersji firmware pudełka: brak M2S_FW_VERSION, repozytorium git i pliku webflasher/fw-version.txt." >&2
echo "Zbuduj obraz z klonu repozytorium, z paczki z webflasher/pack.sh albo podaj M2S_FW_VERSION=<wersja>." >&2
exit 1

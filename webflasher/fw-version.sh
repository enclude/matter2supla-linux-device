#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Wypisuje wersję zestawu firmware radia (pudełka z radio-firmware/ i ot_rcp) do wpisania do firmware
# pudełka (rekord TXT `fw`, GET /api/status) i do spisu firmware.json. Używa go GitHub Actions
# (.github/workflows/firmware.yml); na serwerze strony to samo liczy update-edge.sh.
#
# Użycie: fw-version.sh <katalog-główny-repozytorium> [--no-dirty]
#
# Kolejność źródeł:
#   1. zmienna M2S_FW_VERSION (argument budowy obrazu o tej samej nazwie), jeśli niepusta,
#   2. repozytorium git (katalog .git): `git describe --tags --always` ostatniego commitu, który
#      zmienił firmware (FW_PATHS niżej: radio-firmware/ i skrypty budowy), z końcówką `-dirty`, gdy
#      te ścieżki mają niezatwierdzone zmiany (pomijane z --no-dirty),
#   3. plik webflasher/fw-version.txt (zapisuje go pack.sh w paczce do wdrożenia, bez .git),
#   4. w przeciwnym razie błąd - obraz z nieznaną wersją nie powinien trafić na stronę.
#
# Wersja liczona od ostatniej zmiany firmware, a nie od HEAD: zmiana samej strony nie zmienia
# wersji firmware i nie udaje nowej wersji (serwer strony buduje wersję rozwojową tylko po zmianie).
set -euo pipefail

ROOT="${1:?Użycie: $0 <katalog-główny-repozytorium> [--no-dirty]}"
DIRTY=1
[ "${2:-}" = "--no-dirty" ] && DIRTY=0
# Ta sama lista w update-edge.sh i w filtrze `paths` workflow firmware.yml.
FW_PATHS=(radio-firmware webflasher/build-firmware.sh webflasher/build-inside.sh webflasher/build-all.sh
          webflasher/firmware_tool.py webflasher/idf-image.txt)

if [ -n "${M2S_FW_VERSION:-}" ]; then
  printf '%s\n' "$M2S_FW_VERSION"
  exit 0
fi

if [ -e "$ROOT/.git" ] && command -v git >/dev/null 2>&1; then
  # safe.directory: w budowie obrazu pliki kontekstu mają innego właściciela niż proces git.
  g() { git -c safe.directory='*' -c core.fileMode=false -C "$ROOT" "$@"; }
  if commit="$(g log -1 --format=%H -- "${FW_PATHS[@]}" 2>/dev/null)" && [ -n "$commit" ]; then
    version="$(g describe --tags --always "$commit")"
    if [ "$DIRTY" = 1 ]; then
      if ! g diff --quiet HEAD -- "${FW_PATHS[@]}" 2>/dev/null \
         || [ -n "$(g ls-files --others --exclude-standard -- "${FW_PATHS[@]}" 2>/dev/null)" ]; then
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

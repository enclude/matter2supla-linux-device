#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Automatyczne odświeżanie strony wgrywania - do crona na serwerze strony, co 10 minut
# (plik /etc/cron.d/matter2supla-webflasher):
#   */10 * * * * root /opt/matter2supla-webflasher/webflasher/auto-update.sh >> /var/log/matter2supla-webflasher.log 2>&1
#
#  1. Strona (update-page.sh): nowy commit w main zmieniający site/, nginx.conf, Dockerfile, diag/ albo
#     docs/wspolne/ - budowa obrazów i restart kontenerów, z powrotem do poprzednich przy błędzie.
#  2. Wydanie (kanał stable): jedno pobranie małego pliku firmware.json spod releases/latest/download
#     (przekierowanie, bez API GitHuba i jego limitów); przy innej wersji niż na stronie - fetch-release.sh.
#  3. Gałąź main (kanał edge): update-edge.sh - budowa firmware tylko, gdy zmienił się firmware.
# Katalogi kanałów firmware podmieniane są atomowo, a nginx czyta je wprost z dysku. Bez zmian skrypt nic
# nie wypisuje. Wstrzymanie: plik state/pause (touch), wznowienie: usunięcie go.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${M2S_REPO:-enclude/matter2supla-linux-device}"
ROOT="${FIRMWARE_DIR:-$HERE/firmware}"
export M2S_REPO="$REPO" FIRMWARE_DIR="$ROOT"
exec 9>"$HERE/.auto-update.lock"
flock -n 9 || exit 0   # poprzednie uruchomienie jeszcze trwa (budowa trwa kilkanaście minut)
mkdir -p "$ROOT" "$HERE/state"
[ -e "$HERE/state/pause" ] && exit 0
# shellcheck source=lib-repo.sh
source "$HERE/lib-repo.sh"
rc=0

# 1. strona
"$HERE/update-page.sh" || rc=1

# 2. wydanie
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
code="$(curl -sSL --proto '=https' --max-time 60 --max-filesize 300000 -o "$TMP" -w '%{http_code}' \
  "https://github.com/$REPO/releases/latest/download/firmware.json" || true)"
if [ "$code" = 200 ]; then
  NEW="$(python3 -I "$HERE/firmware_tool.py" field --file "$TMP" --key version)" || { echo "$(date -Is) nieprawidłowy firmware.json wydania"; rc=1; NEW=""; }
  OLD="$(python3 -I "$HERE/firmware_tool.py" field --file "$ROOT/stable/firmware.json" --key version 2>/dev/null || echo brak)"
  # Nieudane pobranie albo sprawdzenie nie jest ponawiane dla tej samej wersji, dopóki nie zmieni się wdrożona kopia
  # automatu (np. nowy rodzaj firmware wymaga nowego firmware_tool.py); ręcznie od razu: ./fetch-release.sh.
  MARK="$NEW $(automat_id)"
  if [ -n "$NEW" ] && [ "$NEW" != "$OLD" ] && [ "$MARK" != "$(state_get stable-failed)" ]; then
    echo "$(date -Is) nowe wydanie: $OLD -> $NEW"
    "$HERE/fetch-release.sh" || { echo "$(date -Is) pobranie wydania $NEW nieudane (bez ponawiania do zmiany automatu)"; state_set stable-failed "$MARK"; rc=1; }
  fi
elif [ "$code" != 404 ]; then
  # 404 = najnowsze wydanie nie ma firmware (wydania sprzed workflow firmware.yml) - to nie błąd.
  echo "$(date -Is) sprawdzenie wydania: HTTP $code"
  rc=1
fi

# 3. gałąź main
"$HERE/update-edge.sh" || rc=1
exit "$rc"

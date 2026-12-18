#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Wersja rozwojowa firmware (kanał edge): gdy na gałęzi main publicznego repozytorium pojawił się nowy
# commit zmieniający firmware, buduje zestaw (build-all.sh, kontener ESP-IDF bez uprawnień) i podmienia
# katalog kanału edge (firmware_tool.py install). Bez zmian kończy pracę bez wypisywania czegokolwiek.
# Nieudana budowa albo nieudane sprawdzenie zestawu (firmware_tool.py install) nie są ponawiane dla tego samego
# commitu, dopóki nie zmieni się wdrożona kopia automatu (state/edge-failed = "<commit> <automat_id>"); ponowienie
# od razu: --force. Stan dla strony /dev: firmware/automat.json (write_status w lib-repo.sh).
# Uruchamiany przez auto-update.sh; ręcznie: ./update-edge.sh [--force]
# Dziennik budowy: logs/edge-<commit>.log (5 ostatnich).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${FIRMWARE_DIR:-$HERE/firmware}"
LOGS="$HERE/logs"
# shellcheck source=lib-repo.sh
source "$HERE/lib-repo.sh"
# Ta sama lista w fw-version.sh i w filtrze `paths` workflow firmware.yml.
FW_PATHS=(radio-firmware webflasher/build-firmware.sh webflasher/build-inside.sh webflasher/build-all.sh
          webflasher/firmware_tool.py webflasher/idf-image.txt)
FORCE=0; [ "${1:-}" = "--force" ] && FORCE=1

sync_repo
COMMIT="$(last_commit "${FW_PATHS[@]}")"
CURRENT=""
[ -f "$ROOT/edge/firmware.json" ] && CURRENT="$(python3 -I "$HERE/firmware_tool.py" field --file "$ROOT/edge/firmware.json" --key commit 2>/dev/null || true)"
MARK="$COMMIT $(automat_id)"
if [ "$FORCE" = 0 ]; then
  [ "$COMMIT" = "$CURRENT" ] && exit 0
  [ "$MARK" = "$(state_get edge-failed)" ] && exit 0
fi

VERSION="$(g describe --tags --always "$COMMIT")"
echo "$(date -Is) edge: budowa $VERSION (${COMMIT:0:12})"
TMP="$(mktemp -d)"
cleanup() { rm -rf "$TMP"; state_del edge-building; write_status; }
trap cleanup EXIT
state_set edge-building "$COMMIT $(now_utc)"
write_status
failed() {   # failed <etap> <komunikat>
  state_set edge-failed "$MARK"
  state_set edge-failed-stage "$1"
  state_set edge-failed-at "$(now_utc)"
  echo "$(date -Is) edge: $2 - bez ponawiania dla tego commitu, dopóki nie zmieni się automat na serwerze (od razu: ./update-edge.sh --force), dziennik: $LOG" >&2
}
mkdir -p "$TMP/src" "$LOGS"
g archive --format=tar "$COMMIT" -- radio-firmware webflasher | tar -xf - -C "$TMP/src"
LOG="$LOGS/edge-${COMMIT:0:12}.log"
if ! M2S_BUILD_CPUS="${M2S_BUILD_CPUS:-4}" M2S_BUILD_MEMORY="${M2S_BUILD_MEMORY:-3g}" \
     bash "$HERE/build-all.sh" "$TMP/src" "$TMP/out" "$VERSION" "$COMMIT" edge > "$LOG" 2>&1; then
  failed budowa "budowa nieudana"
  tail -n 20 "$LOG" >&2
  exit 1
fi
# Sprawdzenie i instalacja wdrożoną (nie pobraną) kopią narzędzia. Nowy rodzaj firmware w repozytorium kończy się
# tutaj, dopóki nie wdroży się ręcznie nowego firmware_tool.py (README: „Wdrożenie”).
if ! OUT="$(python3 -I "$HERE/firmware_tool.py" install --src "$TMP/out" --root "$ROOT" --channel edge 2>&1)"; then
  printf '%s\n' "$OUT" >> "$LOG"
  failed sprawdzenie "zestaw zbudowany, ale wdrożony firmware_tool.py go odrzucił"
  printf '%s\n' "$OUT" >&2
  exit 1
fi
printf '%s\n' "$OUT"
state_del edge-failed edge-failed-stage edge-failed-at
ls -1t "$LOGS"/edge-*.log 2>/dev/null | tail -n +6 | xargs -r rm -f
echo "$(date -Is) edge: strona podaje $VERSION"

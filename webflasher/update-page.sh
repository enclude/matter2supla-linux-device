#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Sama strona (site/, nginx.conf, Dockerfile, usługa diag, kroje z docs/wspolne/): gdy na gałęzi main pojawił
# się nowy commit zmieniający te pliki, buduje obrazy z tego commitu i restartuje kontenery.
#
# Granica zaufania: z repozytorium pochodzi tylko TREŚĆ obrazów (budowa przez BuildKit w kontenerach budowy,
# bez dostępu do plików serwera poza wypakowanym commitem). Plik docker-compose.yml (porty, wolumeny,
# uprawnienia kontenerów) i skrypty automatu są brane z wdrożonej kopii, nie z repozytorium - ich zmiany
# wdraża się ręcznie. Skrypt porównuje wdrożoną kopię z gałęzią (HOST_FILES w lib-repo.sh), przypomina o różnicy
# w dzienniku raz na dobę i zapisuje ją w firmware/automat.json dla strony /dev - sam niczego nie wdraża. Dzięki
# temu nadpisanie gałęzi main nie daje wykonania poleceń na serwerze poza budową obrazów i startem kontenerów
# z tymi samymi ograniczeniami.
#
# Poprzednie obrazy zostają pod tagiem :poprzednia; gdy nowa strona nie odpowiada, skrypt wraca do nich sam.
# Dane usługi diag (wolumen diag-data) i katalog firmware nie są częścią obrazów - przeżywają aktualizację.
# Uruchamiany przez auto-update.sh; ręcznie: ./update-page.sh [--force]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
LOGS="$HERE/logs"
# shellcheck source=lib-repo.sh
source "$HERE/lib-repo.sh"
PAGE_PATHS=(webflasher/site webflasher/nginx.conf webflasher/Dockerfile webflasher/Dockerfile.dockerignore
            webflasher/diag docs/wspolne)
IMAGES=(matter2supla-webflasher matter2supla-webflasher-diag)
PORT="${WEBFLASHER_PORT:-3001}"
[ -f "$HERE/.env" ] && PORT="$(sed -n 's/^WEBFLASHER_PORT=\([0-9]\{1,5\}\)$/\1/p' "$HERE/.env" | tail -n1)"
PORT="${PORT:-3001}"
FORCE=0; [ "${1:-}" = "--force" ] && FORCE=1

sync_repo
# Automat na serwerze starszy niż repozytorium: przypomnienie w dzienniku raz na dobę, dopóki ktoś go nie wdroży.
OUTDATED="$(host_outdated | paste -sd' ' -)"
if [ -n "$OUTDATED" ]; then
  [ -n "$(state_get host-pending-since)" ] || state_set host-pending-since "$(now_utc)"
  if [ "$(date -u +%F) $OUTDATED" != "$(state_get host-notified)" ]; then
    echo "$(date -Is) UWAGA: automat na serwerze starszy niż repozytorium od $(state_get host-pending-since) (pliki: $OUTDATED) - wdroż go ręcznie (webflasher/README.md, „Wdrożenie”); przypomnienie raz na dobę"
    state_set host-notified "$(date -u +%F) $OUTDATED"
  fi
else
  state_del host-pending-since host-notified host-commit
fi
state_set host-outdated "$OUTDATED"
write_status

COMMIT="$(last_commit "${PAGE_PATHS[@]}")"
if [ "$FORCE" = 0 ]; then
  [ "$COMMIT" = "$(state_get page-commit)" ] && exit 0
  [ "$COMMIT" = "$(state_get page-failed)" ] && exit 0
fi
echo "$(date -Is) strona: budowa z ${COMMIT:0:12}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/src" "$LOGS"
g archive --format=tar "$COMMIT" -- webflasher docs/wspolne | tar -xf - -C "$TMP/src"

dc() { WEBFLASHER_SRC="$TMP/src" docker compose -f "$HERE/docker-compose.yml" "$@"; }
retag() {   # retag <z> <na>: wszystkie obrazy strony
  local i
  for i in "${IMAGES[@]}"; do
    docker image inspect "$i:$1" >/dev/null 2>&1 && docker tag "$i:$1" "$i:$2"
  done
  return 0
}
healthy() {
  local i
  for i in $(seq 1 20); do
    if [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/")" = 200 ] &&
       [ "$(curl -s -o /dev/null -w '%{http_code}' -X POST --data-binary x "http://127.0.0.1:$PORT/api/diag")" = 400 ]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

LOG="$LOGS/page-${COMMIT:0:12}.log"
OLD_IDS=()
for i in "${IMAGES[@]}"; do OLD_IDS+=("$(docker image inspect -f '{{.Id}}' "$i:poprzednia" 2>/dev/null || true)"); done
retag local poprzednia
if ! dc build --pull > "$LOG" 2>&1; then
  retag poprzednia local
  state_set page-failed "$COMMIT"
  echo "$(date -Is) strona: budowa nieudana (bez ponawiania dla tego commitu), dziennik: $LOG" >&2
  tail -n 20 "$LOG" >&2
  exit 1
fi
dc up -d --no-build >> "$LOG" 2>&1
if ! healthy; then
  echo "$(date -Is) strona: nowa wersja nie odpowiada - powrót do poprzednich obrazów" >&2
  retag poprzednia local
  dc up -d --no-build >> "$LOG" 2>&1 || true
  state_set page-failed "$COMMIT"
  exit 1
fi
state_set page-commit "$COMMIT"
ls -1t "$LOGS"/page-*.log 2>/dev/null | tail -n +6 | xargs -r rm -f
# Obrazy sprzed poprzedniej wersji (już bez tagu) - tylko nasze, po identyfikatorze; użyte albo otagowane zostają.
for id in "${OLD_IDS[@]}"; do [ -n "$id" ] && docker rmi "$id" >/dev/null 2>&1 || true; done
echo "$(date -Is) strona: działa wersja z ${COMMIT:0:12}"

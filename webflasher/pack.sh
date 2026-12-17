#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Paczka do wdrożenia strony wgrywania na serwerze bez klonu repozytorium: archiwum tar (na standardowe
# wyjście) z zatwierdzonymi plikami webflasher/ i docs/wspolne/ z podanego commitu (domyślnie HEAD).
# Niezatwierdzone zmiany do paczki nie trafiają. Firmware nie jest w paczce: na serwerze dostarcza go
# auto-update.sh (wydanie GitHub i budowa wersji rozwojowej z gałęzi main).
#
# Użycie:  ./webflasher/pack.sh [commit] > m2s-webflasher.tar
# Na serwerze: tar -xf m2s-webflasher.tar -C <katalog> && cd <katalog>/webflasher && docker compose up -d --build
set -euo pipefail

REF="${1:-HEAD}"
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PATHS=(webflasher docs/wspolne)

if [ -t 1 ]; then
  echo "Przekieruj wynik do pliku: $0 [commit] > m2s-webflasher.tar" >&2
  exit 1
fi
if [ "$REF" = HEAD ] && [ -n "$(git -C "$ROOT" status --porcelain -- "${PATHS[@]}")" ]; then
  echo "Uwaga: niezatwierdzone zmiany w ${PATHS[*]} nie trafią do paczki (pakowany jest commit $REF)." >&2
fi
echo "Paczka: $(git -C "$ROOT" rev-parse --short "$REF")" >&2
git -C "$ROOT" archive --format=tar "$REF" -- "${PATHS[@]}"

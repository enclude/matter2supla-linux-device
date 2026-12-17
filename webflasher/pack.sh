#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Paczka do wdrożenia strony wgrywania na serwerze bez klonu repozytorium: archiwum tar (na standardowe
# wyjście) z zatwierdzonymi plikami webflasher/, radio-firmware/ i docs/wspolne/ z podanego commitu
# (domyślnie HEAD) oraz plikiem webflasher/fw-version.txt z wersją firmware pudełka (fw-version.sh).
# Niezatwierdzone zmiany do paczki nie trafiają.
#
# Użycie:  ./webflasher/pack.sh [commit] > m2s-webflasher.tar
# Na serwerze: tar -xf m2s-webflasher.tar -C <katalog> && cd <katalog>/webflasher && docker compose up -d --build
set -euo pipefail

REF="${1:-HEAD}"
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PATHS=(webflasher radio-firmware docs/wspolne)

if [ -t 1 ]; then
  echo "Przekieruj wynik do pliku: $0 [commit] > m2s-webflasher.tar" >&2
  exit 1
fi
if [ "$REF" = HEAD ] && [ -n "$(git -C "$ROOT" status --porcelain -- "${PATHS[@]}")" ]; then
  echo "Uwaga: niezatwierdzone zmiany w ${PATHS[*]} nie trafią do paczki (pakowany jest commit $REF)." >&2
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
git -C "$ROOT" archive --format=tar "$REF" -- "${PATHS[@]}" | tar -xf - -C "$TMP"

# Wersja jak przy budowie z klonu, ale dla pakowanego commitu (bez -dirty: pakowane są tylko zatwierdzone pliki).
commit="$(git -C "$ROOT" log -1 --format=%H "$REF" -- radio-firmware)"
version="$(git -C "$ROOT" describe --tags --always "$commit")"
printf '%s\n' "$version" > "$TMP/webflasher/fw-version.txt"
echo "Paczka: $(git -C "$ROOT" rev-parse --short "$REF"), firmware pudełka $version" >&2

tar -C "$TMP" -cf - .

#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Firmware z wydania GitHub (kanał stable): pobiera pliki wydania (firmware.json, SHA256SUMS i obrazy
# wymienione w spisie), sprawdza nazwy, rozmiary, sumy SHA-256 i nagłówki obrazów (firmware_tool.py),
# dopisuje manifesty ESP Web Tools i podmienia katalog kanału stable.
# Użycie: ./fetch-release.sh [tag, np. v0.6.0]   (bez argumentu: najnowsze wydanie)
# Kod 3 = wydanie nie zawiera firmware (np. wydania sprzed workflow firmware.yml).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${M2S_REPO:-enclude/matter2supla-linux-device}"
ROOT="${FIRMWARE_DIR:-$HERE/firmware}"
TAG="${1:-}"
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "nieprawidłowe M2S_REPO" >&2; exit 1; }
if [ -n "$TAG" ]; then
  [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "nieprawidłowy tag: $TAG" >&2; exit 1; }
  BASE="https://github.com/$REPO/releases/download/$TAG"
else
  BASE="https://github.com/$REPO/releases/latest/download"
fi
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
get() { curl -fsSL --proto '=https' --max-time 300 --max-filesize 9000000 -o "$TMP/new/$1" "$BASE/$1"; }
mkdir "$TMP/new"
code="$(curl -sSL --proto '=https' --max-time 60 --max-filesize 300000 -o "$TMP/new/firmware.json" -w '%{http_code}' "$BASE/firmware.json" || true)"
if [ "$code" = 404 ]; then
  echo "wydanie ${TAG:-najnowsze} nie zawiera firmware (brak firmware.json)" >&2
  exit 3
fi
[ "$code" = 200 ] || { echo "pobranie firmware.json nie powiodło się (HTTP $code)" >&2; exit 1; }
# Nazwy plików tylko ze sprawdzonego spisu (dozwolone wzorce nazw, bez ścieżek).
NAMES="$(python3 -I "$HERE/firmware_tool.py" names --file "$TMP/new/firmware.json")"
get SHA256SUMS
while read -r name; do get "$name"; done <<< "$NAMES"
python3 -I "$HERE/firmware_tool.py" install --src "$TMP/new" --root "$ROOT" --channel stable

#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Część budowy firmware radia uruchamiana W KONTENERZE ESP-IDF (wywołuje ją webflasher/build-all.sh).
# Repozytorium jest pod /repo (tylko do odczytu), radio-firmware/ dodatkowo pod /src (tego układu
# oczekuje radio-firmware/build-docker.sh --inside), wynik trafia do /dist.
#   1. ot_rcp (niezmieniony przykład ESP-IDF) dla C5/C6/H2, porty UART i USB - webflasher/build-firmware.sh,
#   2. pudełka radiowe thread-br, zigbee-ncp i (wycofane) zigbee-rcp dla C6/C5 (testy czystego C, obrazy scalone i OTA),
#   3. spis firmware.json i SHA256SUMS - webflasher/firmware_tool.py assemble.
# Zmienne: M2S_FW_VERSION (wersja), M2S_COMMIT, M2S_CHANNEL (stable|edge), HOST_UID/HOST_GID (właściciel /dist).
set -euo pipefail
: "${M2S_FW_VERSION:?brak M2S_FW_VERSION}"
. "$IDF_PATH/export.sh" >/dev/null
IDF_VERSION="$(git -C "$IDF_PATH" describe --tags --always 2>/dev/null || echo unknown)"

echo "== ot_rcp (ESP-IDF $IDF_VERSION)"
bash /repo/webflasher/build-firmware.sh /tmp/ot-rcp

echo "== pudełka radiowe $M2S_FW_VERSION"
mkdir -p /out
M2S_FW_VERSION="$M2S_FW_VERSION" HOST_UID=0 HOST_GID=0 bash /src/build-docker.sh --inside

echo "== spis"
python3 /repo/webflasher/firmware_tool.py assemble --ot /tmp/ot-rcp --box /out --dist /dist \
  --version "$M2S_FW_VERSION" --commit "${M2S_COMMIT:-}" --idf "$IDF_VERSION" --channel "${M2S_CHANNEL:-edge}"
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /dist

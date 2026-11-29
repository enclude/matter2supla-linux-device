#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Przygotowuje katalog esp-firmware/ z firmware bramki ESP32-S3 dla podstrony /esp.
# Użycie: ./prepare-esp-firmware.sh <plik gateway-esp32s3.bin> [wersja]
#   (plik powstaje w repozytorium matter2supla-esp: scripts/build-gateway.sh -> out/gateway/)
set -euo pipefail
BIN="${1:?plik gateway-esp32s3.bin}"
VERSION="${2:-dev}"
DIR="$(cd "$(dirname "$0")" && pwd)/esp-firmware"
mkdir -p "$DIR"
cp "$BIN" "$DIR/gateway-esp32s3.bin"
cat > "$DIR/manifest-gateway.json" <<JSON
{
  "name": "Matter2Supla - bramka (ESP32-S3)",
  "version": "$VERSION",
  "new_install_prompt_erase": true,
  "new_install_improv_wait_time": 0,
  "builds": [
    {"chipFamily": "ESP32-S3", "serialType": "uart", "parts": [{"path": "gateway-esp32s3.bin", "offset": 0}]}
  ]
}
JSON
# Sam obraz aplikacji (od adresu 0x30000 w scalonym obrazie) do aktualizacji OTA z panelu bramki.
python3 -I -c "import sys; d=open(sys.argv[1],'rb').read(); open(sys.argv[2],'wb').write(d[0x30000:])" "$BIN" "$DIR/gateway-esp32s3-app.bin"
(cd "$DIR" && sha256sum gateway-esp32s3.bin gateway-esp32s3-app.bin > SHA256SUMS)
echo "gotowe: $DIR (zbuduj obraz: docker compose up -d --build)"

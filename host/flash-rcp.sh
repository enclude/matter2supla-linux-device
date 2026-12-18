#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Buduje i wgrywa na ESP32-C5 gotowy przykład `ot_rcp` z ESP-IDF (radio Thread, RCP).
# To niezmieniony firmware Espressifa - w tym repozytorium nie ma własnego kodu dla ESP.
# UWAGA: erase-flash kasuje dotychczasowy firmware płytki i jego parowania.
# Wymaga ESP-IDF 5.5.x. Użycie: ./host/flash-rcp.sh /dev/ttyUSB0
set -euo pipefail

PORT="${1:?podaj port szeregowy płytki, np. /dev/ttyUSB0}"
# Port otwarty przez inny program (np. zigbee-serial albo otbr w kontenerze) - nie wgrywamy: wgrywanie
# resetuje płytkę i przestawia wspólne ustawienia portu także temu programowi.
RC=0
python3 -I -S "$(cd "$(dirname "$0")" && pwd -P)/lib-radio-box.py" check "$PORT" >/dev/null || RC=$?
case "$RC" in
  0) ;;
  8) echo "Bez roota nie widać wszystkich procesów - upewnij się, że ${PORT} nie jest używany (docker compose ps)." >&2 ;;
  *) echo "Najpierw zatrzymaj program, który używa portu ${PORT}." >&2; exit 1 ;;
esac
: "${IDF_PATH:?najpierw: source ~/esp/esp-idf/export.sh}"

WORK="$(mktemp -d)"
cp -R "${IDF_PATH}/examples/openthread/ot_rcp" "${WORK}/ot_rcp"
cd "${WORK}/ot_rcp"
idf.py set-target esp32c5
idf.py build
idf.py -p "${PORT}" erase-flash flash
echo "Gotowe. Domyślnie RCP pracuje na UART0, 460800 bodów."

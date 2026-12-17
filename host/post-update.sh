#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Zadania na hoście po aktualizacji: uruchamia go host/update.sh po udanej aktualizacji (od wersji,
# która ten plik zawiera), można też ręcznie. Bezpieczny do wielokrotnego uruchamiania.
#   - jednostki systemd kopii zapasowej i zleceń z panelu (odtworzenie, stan początkowy) odświeżone
#     z zachowaniem harmonogramu i liczby kopii; bez zainstalowanego timera nic się nie dzieje
# Użycie: sudo ./host/post-update.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
mkdir -p data/bridge data/zigbee && chown 1000:1000 data/bridge data/zigbee
bash host/install-backup-timer.sh --refresh

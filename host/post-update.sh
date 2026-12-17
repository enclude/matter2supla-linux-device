#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Zadania na hoście po aktualizacji: uruchamia go host/update.sh po udanej aktualizacji (od wersji,
# która ten plik zawiera), można też ręcznie. Bezpieczny do wielokrotnego uruchamiania.
#   - jednostki systemd kopii zapasowej i zleceń z panelu (odtworzenie, stan początkowy) odświeżone
#     z zachowaniem harmonogramu i liczby kopii; bez zainstalowanego timera nic się nie dzieje
#   - właściciele katalogów, w których skrypty hosta działają jako root (host/lib-safe-io.sh): data/
#     i data/otbr należą do roota, katalogi kopii backups/ i backups-update/ są root:1000 0750 (łącznik
#     tylko czyta kopie) - instalacje sprzed tej zmiany miały je jako uid 1000
#   - kopie wysłane z panelu (m2s-upload-*) przeniesione z backups/ do backups-upload/ (tylko root)
# Wymaga bezpiecznego układu katalogu projektu (host/lib-safe-io.sh, m2s_require_safe_layout).
# Użycie: sudo ./host/post-update.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
command -v setpriv >/dev/null || echo "UWAGA: brak polecenia setpriv - zainstaluj pakiet util-linux (zlecenia z panelu nie zadziałają)" >&2
command -v python3 >/dev/null || echo "UWAGA: brak python3 - zainstaluj pakiet python3-minimal (zlecenia z panelu nie zadziałają)" >&2
for dir in data data/otbr; do
  if [ -L "$dir" ]; then
    echo "UWAGA: $dir jest dowiązaniem symbolicznym - właściciel bez zmian (powinien być root, bez zapisu dla innych)" >&2
  elif [ -d "$dir" ]; then
    chown -h 0:0 "$dir" && chmod go-w "$dir"
  fi
done
mkdir -p data/bridge data/zigbee && chown -h 1000:1000 data/bridge data/zigbee
m2s_require_safe_layout   # po naprawie data/ i data/otbr; resztę naprawia: sudo ./host/install.sh --fix-owner
m2s_backup_dir "$DIR/backups"
if compgen -G "$DIR/backups/m2s-upload-*.tar.gz" >/dev/null; then
  m2s_root_only_dir "$DIR/backups-upload"
  mv -f -- "$DIR"/backups/m2s-upload-*.tar.gz "$DIR/backups-upload/"
fi
[ ! -d "$DIR/logs" ] || m2s_root_only_dir "$DIR/logs"
UPDATE_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")"
[ ! -d "$UPDATE_DIR" ] || m2s_backup_dir "$UPDATE_DIR"
bash host/install-backup-timer.sh --refresh

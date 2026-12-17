#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Instaluje codzienną kopię zapasową jako timer systemd (domyślnie 03:30, 14 ostatnich kopii)
# oraz obsługę kopii ręcznej zlecanej z panelu WWW: panel zapisuje plik config/backup-request,
# a systemd (jednostka .path) uruchamia wtedy host/backup.sh. Kontener panelu nie dostaje przez to
# żadnych uprawnień do hosta ani do Dockera.
# Tak samo działa odtworzenie kopii i stan początkowy z panelu: plik config/maintenance-request
# uruchamia host/maintenance.sh (jednostki m2s-maintenance.path i .service).
# Plik config/host-units mówi panelowi, które jednostki są zainstalowane.
#
# Użycie: sudo ./host/install-backup-timer.sh [daily|weekly] [liczba-kopii]
#         sudo ./host/install-backup-timer.sh --refresh   odświeża jednostki z zachowaniem harmonogramu
#                                                       i liczby kopii (host/update.sh, host/post-update.sh);
#                                                       bez zainstalowanego timera nic nie robi
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=host/lib-safe-io.sh
. "$DIR/host/lib-safe-io.sh"
SYSTEMD="${M2S_SYSTEMD_DIR:-/etc/systemd/system}"
if [ "${1:-}" = --refresh ]; then
  [ -f "$SYSTEMD/m2s-backup.timer" ] || { echo "Kopia zapasowa z harmonogramem nie jest zainstalowana - pomijam."; exit 0; }
  CALENDAR="$(sed -n 's/^OnCalendar=//p' "$SYSTEMD/m2s-backup.timer" | head -1)"
  KEEP="$(sed -n 's/^Environment=M2S_BACKUP_KEEP=\([0-9][0-9]*\)$/\1/p' "$SYSTEMD/m2s-backup.service" | head -1)"
  [[ "$CALENDAR" =~ ^[A-Za-z0-9\ \*:,./-]+$ ]] || CALENDAR="*-*-* 03:30:00"
  KEEP="${KEEP:-14}"
else
  WHEN="${1:-daily}"; KEEP="${2:-14}"
  case "$WHEN" in
    daily)  CALENDAR="*-*-* 03:30:00" ;;
    weekly) CALENDAR="Sun *-*-* 03:30:00" ;;
    *) echo "Pierwszy argument: daily, weekly albo --refresh" >&2; exit 1 ;;
  esac
  [[ "$KEEP" =~ ^[0-9]+$ ]] || { echo "Liczba kopii: liczba" >&2; exit 1; }
fi

cat > "$SYSTEMD/m2s-backup.service" <<UNIT
[Unit]
Description=Matter2Supla - kopia zapasowa
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory=$DIR
Environment=M2S_BACKUP_KEEP=$KEEP
ExecStart=$DIR/host/backup.sh
UNIT
cat > "$SYSTEMD/m2s-backup.timer" <<UNIT
[Unit]
Description=Matter2Supla - harmonogram kopii zapasowej

[Timer]
OnCalendar=$CALENDAR
Persistent=true

[Install]
WantedBy=timers.target
UNIT
cat > "$SYSTEMD/m2s-backup-manual.service" <<UNIT
[Unit]
Description=Matter2Supla - kopia zapasowa zlecona z panelu
After=docker.service
Requires=docker.service
StartLimitIntervalSec=600
StartLimitBurst=5

[Service]
Type=oneshot
WorkingDirectory=$DIR
Environment=M2S_BACKUP_KIND=manual
ExecStart=$DIR/host/backup.sh
# Wynik dla panelu i zdjęcie zlecenia - także po błędzie, żeby jednostka .path nie ruszała w kółko.
# Zapis w config/ (katalog łącznika) z prawami uid 1000 - patrz host/lib-safe-io.sh.
ExecStopPost=$DIR/host/backup.sh --finish
UNIT
cat > "$SYSTEMD/m2s-backup-manual.path" <<UNIT
[Unit]
Description=Matter2Supla - zlecenie kopii zapasowej z panelu

[Path]
PathExists=$DIR/config/backup-request

[Install]
WantedBy=multi-user.target
UNIT
cat > "$SYSTEMD/m2s-backup-prune.service" <<UNIT
[Unit]
Description=Matter2Supla - usuwanie przeterminowanych kopii ręcznych

[Service]
Type=oneshot
WorkingDirectory=$DIR
ExecStart=$DIR/host/backup.sh --prune
UNIT
cat > "$SYSTEMD/m2s-backup-prune.timer" <<UNIT
[Unit]
Description=Matter2Supla - co godzinę: usuwanie przeterminowanych kopii ręcznych

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
UNIT
cat > "$SYSTEMD/m2s-maintenance.service" <<UNIT
[Unit]
Description=Matter2Supla - odtworzenie kopii albo stan początkowy zlecony z panelu
After=docker.service
Requires=docker.service
StartLimitIntervalSec=600
StartLimitBurst=3

[Service]
Type=oneshot
WorkingDirectory=$DIR
TimeoutStartSec=45min
ExecStart=$DIR/host/maintenance.sh
# Zdjęcie zlecenia i wynik dla panelu także wtedy, gdy skrypt został przerwany.
ExecStopPost=$DIR/host/maintenance.sh --finish
UNIT
cat > "$SYSTEMD/m2s-maintenance.path" <<UNIT
[Unit]
Description=Matter2Supla - zlecenie odtworzenia albo stanu początkowego z panelu

[Path]
PathExists=$DIR/config/maintenance-request

[Install]
WantedBy=multi-user.target
UNIT
# Stare zlecenia nie mogą niczego wyzwolić przy instalacji.
rm -f "$DIR/config/backup-request" "$DIR/config/maintenance-request"
mkdir -p "$DIR/config"
printf 'backup=1\nmaintenance=1\n' | m2s_bridge_write "$DIR/config/host-units" 644 \
  || echo "UWAGA: nie zapisano config/host-units (panel nie pokaże przycisków kopii i odtworzenia)" >&2
systemctl daemon-reload
systemctl enable --now m2s-backup.timer m2s-backup-prune.timer m2s-backup-manual.path m2s-maintenance.path
systemctl list-timers m2s-backup.timer --no-pager | head -3

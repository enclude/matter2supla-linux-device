#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Instaluje codzienną kopię zapasową jako timer systemd (domyślnie 03:30, 14 ostatnich kopii)
# oraz obsługę kopii ręcznej zlecanej z panelu WWW: panel zapisuje plik config/backup-request,
# a systemd (jednostka .path) uruchamia wtedy host/backup.sh. Kontener panelu nie dostaje przez to
# żadnych uprawnień do hosta ani do Dockera.
# Odtworzenie kopii, stan początkowy i import kopii bramki ESP z panelu (plik config/maintenance-request uruchamia host/maintenance.sh,
# jednostki m2s-maintenance.path i .service) są instalowane tylko przy M2S_HOST_MAINTENANCE=1 w .env -
# hasło panelu dawałoby inaczej uprawnienia roota. Bez tego jednostki są wyłączane i usuwane.
# Aktualizacja bramki z panelu (plik config/update-request uruchamia host/panel-update.sh, jednostki
# m2s-update.path i .service) ma osobny wyłącznik: M2S_PANEL_UPDATE=1 w .env - tak samo instalowana albo usuwana.
# Plik config/host-units mówi panelowi, które jednostki są zainstalowane.
#
# Użycie: sudo ./host/install-backup-timer.sh [daily|weekly] [liczba-kopii] [GG:MM]
#         sudo ./host/install-backup-timer.sh --refresh   odświeża jednostki z zachowaniem harmonogramu
#                                                       i liczby kopii (host/update.sh, host/post-update.sh);
#                                                       bez timera kopii odświeża tylko zadania bramki
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=host/lib-safe-io.sh
. "$DIR/host/lib-safe-io.sh"
# Jednostki uruchamiają skrypty z tego katalogu jako root: tylko gdy nikt poza rootem nie może ich zmienić.
m2s_require_safe_layout
# Zlecenia z panelu (odtworzenie, stan początkowy): włączane jawnie, M2S_HOST_MAINTENANCE=1 w .env.
MAINTENANCE=0
m2s_maintenance_enabled && MAINTENANCE=1
# Aktualizacja do najnowszego wydania z panelu: osobno, M2S_PANEL_UPDATE=1 w .env.
PANEL_UPDATE=0
m2s_panel_update_enabled && PANEL_UPDATE=1
SYSTEMD="${M2S_SYSTEMD_DIR:-/etc/systemd/system}"
AUTO_UPDATE=0
m2s_auto_update_enabled && AUTO_UPDATE=1

# Niezależne od harmonogramu kopii i uprawnień panelu. Nie nadrabiaj nocnych zadań po starcie.
install_gateway_timers() {
  local name calendar delay command
  mkdir -p "$SYSTEMD"
  for name in bridge-restart auto-update; do
    if [ "$name" = bridge-restart ]; then
      calendar="Tue *-*-* 02:30:00"
      delay=90min
      command=restart-bridge.sh
    else
      calendar="Wed *-*-01..07 04:15:00"
      delay=30min
      command="update.sh --auto"
    fi
    cat > "$SYSTEMD/m2s-$name.service" <<UNIT
[Unit]
Description=Matter2Supla - $name
After=docker.service
Requisite=docker.service

[Service]
Type=oneshot
WorkingDirectory=$DIR
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
TimeoutStartSec=60min
KillMode=mixed
TimeoutStopSec=15min
ExecStart=$DIR/host/$command
UNIT
    cat > "$SYSTEMD/m2s-$name.timer" <<UNIT
[Unit]
Description=Matter2Supla - harmonogram $name

[Timer]
OnCalendar=$calendar
RandomizedDelaySec=$delay
AccuracySec=1us
Persistent=false

[Install]
WantedBy=timers.target
UNIT
  done
  systemctl daemon-reload
  systemctl enable --now m2s-bridge-restart.timer
  if [ "$AUTO_UPDATE" = 1 ]; then
    systemctl enable --now m2s-auto-update.timer
  else
    systemctl disable --now m2s-auto-update.timer
  fi
}

if [ "${1:-}" = --refresh ]; then
  if [ ! -f "$SYSTEMD/m2s-backup.timer" ]; then
    install_gateway_timers
    printf 'auto_update=%s\n' "$AUTO_UPDATE" | m2s_bridge_write "$DIR/config/host-units" 644
    echo "Bez harmonogramu kopii - odświeżono tylko zadania bramki."
    exit 0
  fi
  CALENDAR="$(sed -n 's/^OnCalendar=//p' "$SYSTEMD/m2s-backup.timer" | head -1)"
  KEEP="$(sed -n 's/^Environment=M2S_BACKUP_KEEP=\([0-9][0-9]*\)$/\1/p' "$SYSTEMD/m2s-backup.service" | head -1)"
  [[ "$CALENDAR" =~ ^[A-Za-z0-9\ \*:,./-]+$ ]] || CALENDAR="*-*-* 03:30:00"
  KEEP="${KEEP:-14}"
else
  WHEN="${1:-daily}"; KEEP="${2:-14}"; AT="${3:-03:30}"
  [[ "$AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || { echo "Godzina kopii: GG:MM, np. 03:30" >&2; exit 1; }
  case "$WHEN" in
    daily)  CALENDAR="*-*-* $AT:00" ;;
    weekly) CALENDAR="Sun *-*-* $AT:00" ;;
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
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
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
# Bez limitu startów: po jego przekroczeniu systemd na stałe wyłączyłby jednostkę .path.
StartLimitIntervalSec=0

[Service]
Type=oneshot
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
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
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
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
StartLimitIntervalSec=0

[Service]
Type=oneshot
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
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
cat > "$SYSTEMD/m2s-update.service" <<UNIT
[Unit]
Description=Matter2Supla - aktualizacja do najnowszego wydania zlecona z panelu
After=docker.service
Requires=docker.service
StartLimitIntervalSec=0

[Service]
Type=oneshot
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
WorkingDirectory=$DIR
TimeoutStartSec=60min
# Zatrzymanie: sygnał tylko do skryptu, który przekazuje go host/update.sh - ten wycofuje zmiany.
KillMode=mixed
TimeoutStopSec=15min
# Skrypt podmienia pliki projektu, także siebie - działa z kopii w katalogu roboczym (patrz jego opis).
ExecStart=$DIR/host/panel-update.sh
# Zdjęcie zlecenia i przerwana próba w historii dla panelu także wtedy, gdy skrypt został przerwany.
ExecStopPost=$DIR/host/panel-update.sh --finish
UNIT
cat > "$SYSTEMD/m2s-update.path" <<UNIT
[Unit]
Description=Matter2Supla - zlecenie aktualizacji z panelu

[Path]
PathExists=$DIR/config/update-request

[Install]
WantedBy=multi-user.target
UNIT
# Stare zlecenia nie mogą niczego wyzwolić przy instalacji. Zlecenie aktualizacji zostaje, gdy aktualizacja właśnie
# trwa (ten skrypt uruchamia wtedy host/post-update.sh z nowej wersji) - skrypt zdjął je zresztą na początku.
mkdir -p "$DIR/config"
m2s_bridge_rm "$DIR/config/backup-request" "$DIR/config/maintenance-request" "$DIR/config/update-request" || true
# esp_import=2 oznacza obsługę importu pełnego oraz samej sieci Thread i urządzeń Matter.
printf 'backup=1\nmaintenance=%s\nupdate=%s\nesp_import=%s\nauto_update=%s\n' "$MAINTENANCE" "$PANEL_UPDATE" "$((2 * MAINTENANCE))" "$AUTO_UPDATE" | m2s_bridge_write "$DIR/config/host-units" 644 \
  || echo "UWAGA: nie zapisano config/host-units (panel nie pokaże przycisków kopii i odtworzenia)" >&2
install_gateway_timers
if [ "${1:-}" != --refresh ] || systemctl is-enabled --quiet m2s-backup.timer; then
  systemctl enable --now m2s-backup.timer
fi
systemctl enable --now m2s-backup-prune.timer m2s-backup-manual.path
if [ "$MAINTENANCE" = 1 ]; then
  systemctl enable --now m2s-maintenance.path
else
  systemctl disable --now m2s-maintenance.path 2>/dev/null || true
  rm -f "$SYSTEMD/m2s-maintenance.path" "$SYSTEMD/m2s-maintenance.service"
  systemctl daemon-reload
  echo "Zlecenia odtworzenia i stanu początkowego z panelu: wyłączone (włączenie: M2S_HOST_MAINTENANCE=1 w .env," \
       "potem sudo ./host/install-backup-timer.sh --refresh)."
fi
if [ "$PANEL_UPDATE" = 1 ]; then
  systemctl enable --now m2s-update.path
else
  # Bez „stop” usługi: gdy ten skrypt działa w ramach aktualizacji z panelu, zatrzymałby ją w połowie.
  systemctl disable --now m2s-update.path 2>/dev/null || true
  rm -f "$SYSTEMD/m2s-update.path" "$SYSTEMD/m2s-update.service"
  systemctl daemon-reload
  echo "Aktualizacja z panelu: wyłączona (włączenie: M2S_PANEL_UPDATE=1 w .env, potem sudo ./host/install-backup-timer.sh --refresh)."
fi
systemctl list-timers m2s-backup.timer --no-pager | head -3

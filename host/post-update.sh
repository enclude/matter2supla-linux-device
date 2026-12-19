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
#   - odtworzenie i stan początkowy z panelu są od tej wersji domyślnie wyłączone: jednostka
#     m2s-maintenance.path jest wyłączana, chyba że .env ma jawnie M2S_HOST_MAINTENANCE=1
#   - aktualizacja z panelu (m2s-update.path, host/panel-update.sh) jest instalowana tylko przy jawnym
#     M2S_PANEL_UPDATE=1 w .env - aktualizacja niczego nie włącza sama
#   - konfiguracja brokera jest w mosquitto/ (katalog roota): dawne config/mosquitto i
#     config/devices.example.yaml (katalog łącznika) są usuwane
#   - instalacje z donglem USB sprzed profili compose dostają COMPOSE_PROFILES=usb-thread w .env (bez tego
#     otbr nie wstałby przy następnym `docker compose up`); data/bridge i data/zigbee założone przez Dockera
#     jako root (aktualizacja skryptem z 0.5.x) dostają właściciela uid 1000, a łącznik jest uruchamiany ponownie
# Wymaga bezpiecznego układu katalogu projektu (host/lib-safe-io.sh, m2s_require_safe_layout).
# Użycie: sudo ./host/post-update.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
command -v python3 >/dev/null || echo "UWAGA: brak python3 - zainstaluj pakiet python3 (skrypty hosta nie wymienią plików z łącznikiem)" >&2
for dir in data data/otbr; do
  if [ -L "$dir" ]; then
    echo "UWAGA: $dir jest dowiązaniem symbolicznym - właściciel bez zmian (powinien być root, bez zapisu dla innych)" >&2
  elif [ -d "$dir" ]; then
    chown -h 0:0 "$dir" && chmod go-w "$dir"
  fi
done
m2s_require_safe_layout   # po naprawie data/ i data/otbr
RESTART_BRIDGE=0
for dir in data/bridge data/zigbee; do
  if [ -d "$dir" ] && [ ! -L "$dir" ] && [ "$(stat -c %u "$dir")" != 1000 ]; then
    # Założony przez Dockera jako root, więc łącznik nic w nim nie zapisał - pusty albo tylko z katalogami.
    if [ -n "$(find "$dir" -mindepth 1 ! -type d -print -quit)" ]; then
      echo "UWAGA: $dir nie należy do uid 1000 i nie jest pusty - właściciel bez zmian (sprawdź ręcznie)" >&2
      continue
    fi
    chown -R -h 1000:1000 -- "$dir" && RESTART_BRIDGE=1
  fi
done
mkdir -p data/bridge data/zigbee && chown -h 1000:1000 data/bridge data/zigbee
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
MODE="$(ensure_thread_profile)"
# Import sprzed obsługi wyboru radia w panelu mógł zakończyć się bez pudełka.
# Udostępnij sieć do wyboru tylko raz. Samo uaktualnienie niczego nie wysyła do radia.
offer_imported_thread() {
  local meta=data/esp-import/import.env file=data/otbr/dataset-active.txt info key entry dataset
  [ "$MODE" = box ] && m2s_bridge_exists "$meta" || return 0
  info="$(m2s_bridge_read "$meta" 65536)" || return 1
  grep -qx 'M2S_THREAD_HANDOFF=1' <<<"$info" && return 0
  for key in MATTER_VENDOR_ID MATTER_FABRIC_ID; do
    entry="$(grep -E "^$key=[0-9]+$" <<<"$info")" || return 0
    [[ "$entry" != *$'\n'* ]] && grep -Fxq "$entry" .env || return 0
  done
  if ! m2s_bridge_exists config/esp-thread.txt && {
    ! m2s_bridge_exists config/radios.json || m2s_bridge_read config/radios.json 1048576 |
      python3 -I -S -c 'import json,sys; sys.exit(bool(json.load(sys.stdin).get("thread_radio")))' 2>/dev/null
  }; then
    m2s_root_dir data/otbr && [ -f "$file" ] && [ ! -L "$file" ] || return 1
    dataset="$(head -c 513 "$file")" || return 1
    [[ "$dataset" =~ ^([0-9a-fA-F]{2}){10,255}$ ]] || return 1
    printf '%s\n' "$dataset" | m2s_bridge_write config/esp-thread.txt 600 || return 1
    echo "Sieć Thread z importu ESP czeka na wybór pudełka w zakładce Radia."
  fi
  printf '%s\nM2S_THREAD_HANDOFF=1\n' "$info" | m2s_bridge_write "$meta" 600
}
offer_imported_thread || echo "UWAGA: nie przygotowano sieci Thread z poprzedniego importu ESP." >&2
# Starsze kontenery PVE mogły utracić trasę po restarcie. Inne instalacje zachowują ustawienia.
if [ "$MODE" = box ] && [ "$(systemd-detect-virt --container 2>/dev/null || true)" = lxc ]; then
  IFACE="$(sed -n 's/^INFRA_IF=//p' .env | tail -1)"
  bash host/setup-host.sh --box "$IFACE" || echo "UWAGA: sprawdź trasę Thread w zakładce Radia." >&2
fi
m2s_backup_dir "$DIR/backups"
if compgen -G "$DIR/backups/m2s-upload-*.tar.gz" >/dev/null; then
  m2s_root_only_dir "$DIR/backups-upload"
  mv -f -- "$DIR"/backups/m2s-upload-*.tar.gz "$DIR/backups-upload/"
fi
[ ! -d "$DIR/logs" ] || m2s_root_only_dir "$DIR/logs"
UPDATE_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")"
[ ! -d "$UPDATE_DIR" ] || m2s_backup_dir "$UPDATE_DIR"
SYSTEMD="${M2S_SYSTEMD_DIR:-/etc/systemd/system}"
if [ -f "$SYSTEMD/m2s-maintenance.path" ] && ! m2s_maintenance_enabled; then
  systemctl disable --now m2s-maintenance.path 2>/dev/null || true
  rm -f -- "$SYSTEMD/m2s-maintenance.path" "$SYSTEMD/m2s-maintenance.service"
  systemctl daemon-reload || true
  echo "UWAGA: odtworzenie i stan początkowy z panelu są od tej wersji domyślnie WYŁĄCZONE (dają pełny dostęp do hosta)."
  echo "       Z konsoli: sudo ./host/restore.sh, sudo ./host/factory-reset.sh. Włączenie w panelu: M2S_HOST_MAINTENANCE=1"
  echo "       w .env, potem sudo ./host/install-backup-timer.sh --refresh"
fi
# Konfiguracja brokera przeniesiona do mosquitto/ (należy do roota); stare pliki z katalogu łącznika znikają.
m2s_bridge_rmtree config/mosquitto 2>/dev/null || echo "UWAGA: nie usunięto config/mosquitto (nieużywane)" >&2
m2s_bridge_rm config/devices.example.yaml 2>/dev/null || true
bash host/install-backup-timer.sh --refresh
if [ "$RESTART_BRIDGE" = 1 ] && [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  docker compose restart bridge >/dev/null 2>&1 && echo "Łącznik uruchomiony ponownie (data/bridge należy teraz do uid 1000)."
fi

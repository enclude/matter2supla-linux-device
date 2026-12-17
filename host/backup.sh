#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Kopia zapasowa stanu instalacji: data/ (tożsamość kontrolera Matter, sieć Thread, GUID/AUTHKEY
# SUPLA, historia energii, sieć Zigbee), config/ (mapowanie kanałów, konto SUPLA, tokeny pudełek
# radiowych w radios.json) i .env. Kod projektu nie jest kopiowany -
# pochodzi z repozytorium.
#
# Na czas pakowania (kilkanaście sekund) zatrzymywane są matter-server i supla, żeby pliki były
# spójne; border router działa bez przerwy. Kopia ZAWIERA SEKRETY - przechowuj ją bezpiecznie.
#
# Użycie: sudo ./host/backup.sh           kopia z harmonogramu (pliki m2s-backup-*)
#         sudo ./host/backup.sh --prune   tylko usuwa przeterminowane kopie ręczne
#         sudo ./host/backup.sh --finish  wynik kopii ręcznej dla panelu (ExecStopPost jednostki
#                                         m2s-backup-manual.service, zmienna SERVICE_RESULT)
# Zmienne: M2S_BACKUP_DIR (domyślnie ./backups), M2S_BACKUP_KEEP (ile kopii zostawić, domyślnie 14),
#          M2S_BACKUP_KIND=manual - kopia ręczna (zlecana z panelu WWW): pliki m2s-manual-*,
#          zostają najwyżej M2S_MANUAL_KEEP (3) i znikają po M2S_MANUAL_DAYS (3) dniach;
#          M2S_BACKUP_KIND=reset - kopia przed stanem początkowym (host/factory-reset.sh): pliki
#          m2s-reset-*, zostaje najwyżej M2S_RESET_KEEP (5).
#          Kopie wysłane z przeglądarki do odtworzenia (m2s-upload-*, host/maintenance.sh) znikają
#          tak jak ręczne, po M2S_MANUAL_DAYS dniach.
#
# Katalog kopii należy do roota (root:1000, 0750), kopie są root:1000 0640: łącznik je czyta (pobieranie
# z panelu), ale nie może ich zmienić - root je rozpakowuje przy odtworzeniu (host/lib-safe-io.sh).
# Do archiwum trafiają tylko zwykłe pliki i katalogi: dowiązania i pliki specjalne w data/ i config/
# są pomijane (odtworzenie i tak by takiej kopii nie przyjęło).
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
DEST="${M2S_BACKUP_DIR:-$DIR/backups}"
KEEP="${M2S_BACKUP_KEEP:-14}"
MANUAL_KEEP="${M2S_MANUAL_KEEP:-3}"
MANUAL_DAYS="${M2S_MANUAL_DAYS:-3}"
PREFIX="m2s-backup"
case "${M2S_BACKUP_KIND:-}" in
  manual) PREFIX="m2s-manual"; KEEP="$MANUAL_KEEP" ;;
  reset)  PREFIX="m2s-reset"; KEEP="${M2S_RESET_KEEP:-5}" ;;
esac
OUT="$DEST/$PREFIX-$(date +%Y%m%d-%H%M%S).tar.gz"

prune_manual() {  # kopie ręczne są tymczasowe: znikają same po kilku dniach
  [ -d "$DEST" ] || return 0
  find "$DEST" -maxdepth 1 -type f \( -name 'm2s-manual-*.tar.gz' -o -name 'm2s-upload-*.tar.gz' \) \
    -mmin "+$((MANUAL_DAYS * 1440))" -delete
}
if [ "${1:-}" = --prune ]; then prune_manual; exit 0; fi
if [ "${1:-}" = --finish ]; then
  # Wynik dla panelu i zdjęcie zlecenia - także po błędzie, żeby jednostka .path nie ruszała w kółko.
  # config/ należy do łącznika: zapis i usunięcie z prawami uid 1000, nie przez ścieżkę jako root.
  printf '%s\n' "${SERVICE_RESULT:-unknown}" | tr -cd 'a-z-\n' | m2s_bridge_write config/backup-result 644 || true
  m2s_as_bridge rm -f -- config/backup-request || true
  exit 0
fi

m2s_backup_dir "$DEST"   # root:1000 0750 - panel WWW (gid 1000) udostępnia kopie do pobrania

# Dataset sieci Thread osobno, czytelnie: plik ustawień OTBR jest przypisany do konkretnego
# dongla, a dataset pozwala odtworzyć tę samą sieć także na innym donglu albo na pudełku radiowym.
# Źródło: działający otbr (dongle USB), a bez niego pudełko radiowe przez łącznik (m2s-bridge radio-dataset).
DATASET=""
if [ -n "$(docker ps -q --filter name='^otbr$' 2>/dev/null)" ]; then
  DATASET="$(docker exec otbr ot-ctl dataset active -x 2>/dev/null | head -1 | tr -d '\r\n' || true)"
elif [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  DATASET="$(docker compose exec -T bridge m2s-bridge radio-dataset 2>/dev/null | head -1 | tr -d '\r\n' || true)"
fi
if [[ "$DATASET" =~ ^[0-9a-fA-F]{20,}$ ]]; then
  [ -e data/otbr ] || [ -L data/otbr ] || mkdir -p data/otbr
  printf '%s\n' "$DATASET" | m2s_root_write data/otbr/dataset-active.txt 600 \
    || echo "UWAGA: nie zapisano datasetu Thread (data/otbr musi należeć do roota: sudo ./host/post-update.sh)" >&2
else
  echo "UWAGA: nie udało się odczytać datasetu Thread (ani z otbr, ani z pudełka radiowego) - kopia bez niego" >&2
fi

STOPPED=""
restart() { [ -z "$STOPPED" ] || docker compose start $STOPPED >/dev/null 2>&1 || echo "BŁĄD: nie udało się uruchomić: $STOPPED" >&2; }
trap restart EXIT
for service in matter-server supla; do
  if [ -n "$(docker compose ps -q --status running "$service" 2>/dev/null)" ]; then
    STOPPED="$STOPPED $service"
  fi
done
[ -z "$STOPPED" ] || docker compose stop $STOPPED >/dev/null 2>&1

# Historia energii (SQLite łącznika, data/bridge/energy.db): łącznik działa dalej, więc zamiast
# pliku w trakcie zapisu do archiwum trafia jego spójna kopia, pod tą samą nazwą.
ENERGY_TAR=()
SKIP_DB=()
SNAP=data/bridge/energy-backup.db
if [ -f data/bridge/energy.db ] && [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  if docker compose exec -T bridge m2s-bridge energy-backup /data/energy-backup.db >/dev/null 2>&1 && [ -f "$SNAP" ]; then
    SKIP_DB+=(data/bridge/energy.db data/bridge/energy.db-wal data/bridge/energy.db-shm)
    ENERGY_TAR=("--transform=s,^data/bridge/energy-backup\.db\$,data/bridge/energy.db,")
  else
    echo "UWAGA: nie udało się zrobić kopii historii energii - w archiwum będzie plik bazy w trakcie pracy" >&2
  fi
fi

# Sieć Zigbee (SQLite łącznika, data/zigbee/zigbee.db - przy radiu Ziggurat jedyne źródło sieci):
# tak samo spójna kopia z działającego łącznika. Plik coordinator_backup.json obok trafia do archiwum wprost.
ZIGBEE_SNAP=data/zigbee/zigbee-backup.db
if [ -f data/zigbee/zigbee.db ] && [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  if docker compose exec -T bridge m2s-bridge zigbee-backup /zigbee/zigbee-backup.db >/dev/null 2>&1 && [ -f "$ZIGBEE_SNAP" ]; then
    SKIP_DB+=(data/zigbee/zigbee.db data/zigbee/zigbee.db-wal data/zigbee/zigbee.db-shm)
    ENERGY_TAR+=("--transform=s,^data/zigbee/zigbee-backup\.db\$,data/zigbee/zigbee.db,")
  else
    echo "UWAGA: nie udało się zrobić kopii bazy sieci Zigbee - w archiwum będzie plik bazy w trakcie pracy" >&2
  fi
fi

# Lista elementów: tylko zwykłe pliki i katalogi (find bez podążania za dowiązaniami); pliki obsługi
# zleceń panelu, dziennik kontrolera Matter (duży, a do odtworzenia niepotrzebny) i pliki baz
# zastąpione spójną kopią są pomijane.
SKIP=(data/matter/logs config/backup-request config/backup-result config/maintenance-request
      config/maintenance-result.json config/maintenance.log 'config/restore-upload.tar.gz*' config/host-units
      "${SKIP_DB[@]}")
PRUNE=()
for path in "${SKIP[@]}"; do PRUNE+=(-path "$path" -o); done
mkdir -p data config

# Dwie części archiwum. Katalogi łącznika (zapis dla uid 1000) pakuje proces z prawami uid 1000: root
# otwierający tam ścieżki z wcześniej zrobionej listy poszedłby za katalogiem podmienionym w międzyczasie
# na dowiązanie (np. data/bridge/x -> /root/.ssh) i włożył plik roota do kopii, którą łącznik pobiera.
# Root pakuje tylko .env i katalogi w data/, w których nikt poza nim nie pisze (data/otbr), a na końcu
# dokleja część łącznika jako gotowe archiwum (bez otwierania ścieżek z niej).
BRIDGE_DIRS=" config data/matter data/supla data/bridge data/zigbee "
BRIDGE_TOP=(config)
ROOT_TOP=()
[ -f .env ] && [ ! -L .env ] && ROOT_TOP+=(.env)
shopt -s nullglob dotglob
for entry in data/*; do
  if [[ "$BRIDGE_DIRS" == *" $entry "* ]]; then
    BRIDGE_TOP+=("$entry")
  elif m2s_root_dir data && { { [ -f "$entry" ] && [ ! -L "$entry" ]; } || { m2s_root_dir "$entry" \
        && [ -z "$(find "$entry" -type d \( ! -user "$EUID" -o -perm /022 \) -print -quit)" ]; }; }; then
    ROOT_TOP+=("$entry")
  else
    BRIDGE_TOP+=("$entry")   # katalog, w którym może pisać ktoś poza rootem - tylko z prawami uid 1000
  fi
done
shopt -u nullglob dotglob
m2s_root_dir data || echo "UWAGA: katalog data/ nie należy wyłącznie do roota (sudo ./host/post-update.sh)" >&2
STAGE="$(mktemp -d "$DEST/.m2s-stage.XXXXXX")"
trap 'rm -rf -- "$STAGE"; restart' EXIT
SKIPPED="$(m2s_as_bridge find "${BRIDGE_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o ! -type f ! -type d -print | wc -l)"
if [ "${#ROOT_TOP[@]}" -gt 0 ]; then
  SKIPPED=$((SKIPPED + $(find "${ROOT_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o ! -type f ! -type d -print | wc -l)))
fi
[ "$SKIPPED" = 0 ] || echo "UWAGA: pominięto $SKIPPED dowiązań albo plików specjalnych w data/ i config/" >&2
( umask 077
  { printf 'data\0'
    [ "${#ROOT_TOP[@]}" = 0 ] || find "${ROOT_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o \( -type f -o -type d \) -print0
  } | tar --null --no-recursion -T - --numeric-owner -cf "$STAGE/root.tar"
  m2s_as_bridge find "${BRIDGE_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o \( -type f -o -type d \) -print0 \
    > "$STAGE/bridge.list"
  m2s_as_bridge tar --null --no-recursion -T - --numeric-owner "${ENERGY_TAR[@]}" -cf - \
    < "$STAGE/bridge.list" > "$STAGE/bridge.tar"
  tar -A -f "$STAGE/root.tar" "$STAGE/bridge.tar"
  gzip -c "$STAGE/root.tar" > "$OUT.tmp" )
rm -rf -- "$STAGE"
m2s_as_bridge rm -f -- "$SNAP" "$ZIGBEE_SNAP" || true   # pliki w katalogach łącznika usuwa uid 1000
restart; STOPPED=""; trap - EXIT

tar -tzf "$OUT.tmp" >/dev/null   # kontrola, że archiwum da się odczytać
chown 0:1000 "$OUT.tmp"
chmod 640 "$OUT.tmp"
mv -f -- "$OUT.tmp" "$OUT"

# Rotacja: zostają najnowsze kopie.
# Nazwy z katalogu są sprawdzane przed usunięciem (nie są dzielone na słowa jak w xargs).
ls -1t "$DEST"/$PREFIX-*.tar.gz 2>/dev/null | tail -n +"$((KEEP + 1))" | while IFS= read -r old; do
  if [[ "${old##*/}" =~ ^$PREFIX-[0-9]{8}-[0-9]{6}\.tar\.gz$ ]]; then rm -f -- "$old"; fi
done
prune_manual

echo "Kopia: $OUT ($(du -h "$OUT" | cut -f1)), plików: $(tar -tzf "$OUT" | wc -l), zachowanych kopii: $(ls -1 "$DEST"/$PREFIX-*.tar.gz | wc -l)"

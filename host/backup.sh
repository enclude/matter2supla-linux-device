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
# shellcheck source=host/lib-archive.sh
. host/lib-archive.sh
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

# Zwykła kopia (ręczna, z harmonogramu lub przed resetem) zachowuje dotychczasowe wyjście.
backup_progress() {
  if [ "${M2S_UPDATE_PROGRESS:-0}" = 1 ]; then
    m2s_update_progress 3 "$1" "Kopia zapasowa - $2"
  fi
}

prune_manual() {  # kopie ręczne i wysłane z panelu są tymczasowe: znikają same po kilku dniach
  if [ -d "$DEST" ] && [ ! -L "$DEST" ]; then
    find "$DEST" -maxdepth 1 -type f \( -name 'm2s-manual-*.tar.gz' -o -name 'm2s-upload-*.tar.gz' \) \
      -mmin "+$((MANUAL_DAYS * 1440))" -delete
  fi
  if [ -d "$DIR/backups-upload" ] && [ ! -L "$DIR/backups-upload" ]; then
    find "$DIR/backups-upload" -maxdepth 1 -type f -name 'm2s-upload-*.tar.gz' -mmin "+$((MANUAL_DAYS * 1440))" -delete
  fi
}
m2s_require_safe_layout
if [ "${1:-}" = --prune ]; then prune_manual; exit 0; fi
if [ "${1:-}" = --finish ]; then
  # Wynik dla panelu i zdjęcie zlecenia - także po błędzie, żeby jednostka .path nie ruszała w kółko.
  # config/ należy do łącznika: zapis i usunięcie bez podążania za dowiązaniami (host/lib-safe-io.py).
  printf '%s\n' "${SERVICE_RESULT:-unknown}" | tr -cd 'a-z-\n' | m2s_bridge_write config/backup-result 644 || true
  m2s_bridge_rm config/backup-request || true
  exit 0
fi
# Jedna praca roota naraz: kopia w trakcie aktualizacji albo odtworzenia czeka (najwyżej M2S_LOCK_WAIT s).
m2s_host_lock "${M2S_LOCK_WAIT:-1800}" || exit 1

# Kopia ręczna (zlecana z panelu, czyli przez łącznik) zatrzymuje kontroler i supla-device: najwyżej raz
# na M2S_MANUAL_GAP_MIN minut, liczone przez hosta - także gdy poprzednia się nie udała.
if [ "${M2S_BACKUP_KIND:-}" = manual ]; then
  m2s_root_only_dir "$DIR/logs" || exit 1
  if [ -f "$DIR/logs/backup-manual.last" ] && [ -n "$(find "$DIR/logs/backup-manual.last" -mmin "-${M2S_MANUAL_GAP_MIN:-10}")" ]; then
    echo "BŁĄD: kopia ręczna najwyżej raz na ${M2S_MANUAL_GAP_MIN:-10} minut - pominięta" >&2; exit 1
  fi
  : | m2s_root_write "$DIR/logs/backup-manual.last" 600
fi

m2s_backup_dir "$DEST"   # root:1000 0750 - panel WWW (gid 1000) udostępnia kopie do pobrania

# Kopia działa bez pytań. timeout tworzy grupę procesów w tle, a docker compose exec -T
# nadal czyta stdin. Odczyt z terminala zatrzymałby całą grupę (SIGTTIN), także sam timeout.
exec </dev/null

# Dataset sieci Thread osobno, czytelnie: plik ustawień OTBR jest przypisany do konkretnego
# dongla, a dataset pozwala odtworzyć tę samą sieć także na innym donglu albo na pudełku radiowym.
# Źródło: działający otbr (dongle USB), a bez niego pudełko radiowe przez łącznik (m2s-bridge radio-dataset).
backup_progress 5 "odczytuję sieć Thread"
DATASET=""
if [ -n "$(docker ps -q --filter name='^otbr$' 2>/dev/null)" ]; then
  DATASET="$(timeout 60 docker exec otbr ot-ctl dataset active -x 2>/dev/null | head -1 | tr -d '\r\n' || true)"
elif [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  DATASET="$(timeout 60 docker compose exec -T bridge m2s-bridge radio-dataset 2>/dev/null | head -1 | tr -d '\r\n' || true)"
fi
if [[ "$DATASET" =~ ^[0-9a-fA-F]{20,}$ ]]; then
  [ -e data/otbr ] || [ -L data/otbr ] || mkdir -p data/otbr
  printf '%s\n' "$DATASET" | m2s_root_write data/otbr/dataset-active.txt 600 \
    || echo "UWAGA: nie zapisano datasetu Thread (data/otbr musi należeć do roota: sudo ./host/post-update.sh)" >&2
else
  echo "UWAGA: nie udało się odczytać datasetu Thread (ani z otbr, ani z pudełka radiowego) - kopia bez niego" >&2
fi

backup_progress 10 "zatrzymuję usługi Matter i SUPLA"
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
backup_progress 15 "przygotowuję historię energii"
ENERGY_RENAME=()
SKIP_DB=()
SNAP=data/bridge/energy-backup.db
if [ -f data/bridge/energy.db ] && [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  if timeout 300 docker compose exec -T bridge m2s-bridge energy-backup /data/energy-backup.db >/dev/null 2>&1 && [ -f "$SNAP" ]; then
    SKIP_DB+=(data/bridge/energy.db data/bridge/energy.db-wal data/bridge/energy.db-shm)
    ENERGY_RENAME=(--rename data/bridge/energy-backup.db=data/bridge/energy.db)
  else
    echo "UWAGA: nie udało się zrobić kopii historii energii - w archiwum będzie plik bazy w trakcie pracy" >&2
  fi
fi

# Sieć Zigbee (SQLite łącznika, data/zigbee/zigbee.db - przy radiu Ziggurat jedyne źródło sieci):
# tak samo spójna kopia z działającego łącznika. Plik coordinator_backup.json obok trafia do archiwum wprost.
backup_progress 20 "przygotowuję dane Zigbee"
ZIGBEE_SNAP=data/zigbee/zigbee-backup.db
if [ -f data/zigbee/zigbee.db ] && [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; then
  if timeout 300 docker compose exec -T bridge m2s-bridge zigbee-backup /zigbee/zigbee-backup.db >/dev/null 2>&1 && [ -f "$ZIGBEE_SNAP" ]; then
    SKIP_DB+=(data/zigbee/zigbee.db data/zigbee/zigbee.db-wal data/zigbee/zigbee.db-shm)
    ENERGY_RENAME+=(--rename data/zigbee/zigbee-backup.db=data/zigbee/zigbee.db)
  else
    echo "UWAGA: nie udało się zrobić kopii bazy sieci Zigbee - w archiwum będzie plik bazy w trakcie pracy" >&2
  fi
fi

# Pomijane: pliki obsługi zleceń panelu (także wysłane kopie do odtworzenia i importu z bramki ESP), dziennik kontrolera Matter (duży, a do odtworzenia niepotrzebny),
# pliki firmware urządzeń Zigbee (pobrane i wgrane w panelu - do odtworzenia niepotrzebne)
# i pliki baz zastąpione spójną kopią.
SKIP=(data/matter/logs data/bridge/zigbee-ota config/backup-request config/backup-result config/maintenance-request
      config/maintenance-result.json config/maintenance.log 'config/restore-upload.tar.gz*' 'config/esp-import-upload.m2s*' config/host-units config/auto-update.disabled
      config/backup-status config/update-request config/update-status.json config/update.log
      'config/.m2s-tmp-*' "${SKIP_DB[@]}")
PRUNE=()
for path in "${SKIP[@]}"; do PRUNE+=(-path "$path" -o); done
PACK_EXCLUDE=()
for path in "${SKIP[@]}"; do PACK_EXCLUDE+=(--exclude "$path"); done
mkdir -p data config

# Dwie części archiwum. Katalogi łącznika (zapis dla uid 1000) pakuje host/lib-safe-io.py z prawami uid 1000,
# od deskryptorów katalogów bez podążania za dowiązaniami (symbolicznymi i twardymi): nic spoza tych katalogów
# nie trafi do kopii, którą łącznik pobiera - ani plik roota, ani plik z katalogu domowego konta uid 1000.
# Root pakuje tylko .env i katalogi w data/, w których nikt poza nim nie pisze (data/otbr), sprawdza nazwy
# w części łącznika i dokleja ją jako gotowe archiwum (bez otwierania ścieżek z niej).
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
    echo "UWAGA: pomijam data/${entry#data/} - nie jest katalogiem łącznika ani wyłącznie roota" >&2
  fi
done
shopt -u nullglob dotglob
m2s_root_dir data || echo "UWAGA: katalog data/ nie należy wyłącznie do roota (sudo ./host/post-update.sh)" >&2
backup_progress 25 "pakuję dane hosta"
STAGE="$(mktemp -d "$DEST/.m2s-stage.XXXXXX")"
trap 'rm -rf -- "$STAGE"; restart' EXIT
SKIPPED=0
if [ "${#ROOT_TOP[@]}" -gt 0 ]; then
  SKIPPED="$(find "${ROOT_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o ! -type f ! -type d -print | wc -l)"
fi
( umask 077
  { printf 'data\0'
    [ "${#ROOT_TOP[@]}" = 0 ] || find "${ROOT_TOP[@]}" \( "${PRUNE[@]}" -false \) -prune -o \( -type f -o -type d \) -print0
  } | tar --null --no-recursion -T - --numeric-owner -cf "$STAGE/root.tar"
  backup_progress 35 "pakuję konfigurację i dane łącznika"
  # Wyjście i błędy przez potoki: proces uid 1000 nie dostaje deskryptorów plików roota.
  { m2s_io "$DIR" pack "${BRIDGE_TOP[@]}" "${PACK_EXCLUDE[@]}" "${ENERGY_RENAME[@]}" 2>&1 1>&3 3>&- \
      | cat > "$STAGE/pack.err"; } 3>&1 | cat > "$STAGE/bridge.tar"
) || { sed 's/^/  /' "$STAGE/pack.err" >&2; echo "BŁĄD: pakowanie nie powiodło się" >&2; exit 1; }
PACK_SKIPPED="$(sed -n 's/^SKIPPED \([0-9]*\)$/\1/p' "$STAGE/pack.err" | tail -1)"
SKIPPED=$((SKIPPED + ${PACK_SKIPPED:-0}))
[ "$SKIPPED" = 0 ] || echo "UWAGA: KOPIA NIEPEŁNA - pominięto $SKIPPED elementów data/ i config/ (dowiązania, pliki specjalne," \
  "katalogi bez praw, nazwy spoza drukowalnego ASCII, ścieżki ponad 1024 znaki albo przekroczone limity liczby i rozmiaru). Panel pokazuje to przy kopii." >&2
# Część łącznika: wyłącznie zwykłe pliki i katalogi pod jego katalogami.
backup_progress 45 "sprawdzam skład archiwum"
BRIDGE_RE="^(${BRIDGE_TOP[*]})(/|\$)"; BRIDGE_RE="${BRIDGE_RE// /|}"
BAD="$(LC_ALL=C tar --quoting-style=escape -tvf "$STAGE/bridge.tar" | awk '{ t = substr($1, 1, 1); if (t != "-" && t != "d") print }' | head -1)"
[ -z "$BAD" ] || { echo "BŁĄD: niedozwolony element w części łącznika" >&2; exit 1; }
BAD="$(LC_ALL=C tar --quoting-style=escape -tf "$STAGE/bridge.tar" | grep -Ev "$BRIDGE_RE" | head -1 || true)"
[ -z "$BAD" ] || { echo "BŁĄD: element spoza katalogów łącznika: $(m2s_safe_text "$BAD")" >&2; exit 1; }
( umask 077
  tar -A -f "$STAGE/root.tar" "$STAGE/bridge.tar"
  backup_progress 50 "kompresuję dane"
  gzip -c "$STAGE/root.tar" > "$STAGE/out.tar.gz" )
m2s_bridge_rm "$SNAP" "$ZIGBEE_SNAP" || true   # pliki w katalogach łącznika usuwa uid 1000
backup_progress 60 "wznawiam usługi"
restart; STOPPED=""

# Samokontrola: kopia musi przejść dokładnie tę kontrolę, którą przejdzie przy odtworzeniu (host/lib-archive.sh).
# Kopia, której nie dałoby się odtworzyć, jest błędem teraz, a nie odkryciem w dniu awarii.
backup_progress 65 "sprawdzam możliwość odtworzenia"
m2s_check_archive "$STAGE/out.tar.gz" || { echo "BŁĄD: kopia nie przeszłaby kontroli przy odtworzeniu - odrzucona" >&2; exit 1; }
backup_progress 70 "zapisuję kopię stanu"
chown -h 0:1000 "$STAGE/out.tar.gz"
chmod 640 "$STAGE/out.tar.gz"
mv -fT -- "$STAGE/out.tar.gz" "$OUT"   # katalog roboczy jest w katalogu kopii: rename, bez zgadywanych nazw
rm -rf -- "$STAGE"; trap - EXIT
# Dla panelu: ile elementów pominięto w każdej z ostatnich kopii (kopia niepełna).
{ m2s_bridge_read config/backup-status 65536 2>/dev/null || true; printf '%s %s\n' "${OUT##*/}" "$SKIPPED"; } \
  | LC_ALL=C grep -E '^m2s-[a-z]+-[0-9]{8}-[0-9]{6}\.tar\.gz [0-9]{1,9}$' | tail -50 \
  | m2s_bridge_write config/backup-status 644 || echo "UWAGA: nie zapisano config/backup-status" >&2

# Rotacja: zostają najnowsze kopie.
# Nazwy z katalogu są sprawdzane przed usunięciem (nie są dzielone na słowa jak w xargs).
ls -1t "$DEST"/$PREFIX-*.tar.gz 2>/dev/null | tail -n +"$((KEEP + 1))" | while IFS= read -r old; do
  if [[ "${old##*/}" =~ ^$PREFIX-[0-9]{8}-[0-9]{6}\.tar\.gz$ ]]; then rm -f -- "$old"; fi
done
prune_manual

echo "Kopia: $OUT ($(du -h "$OUT" | cut -f1)), plików: $(tar -tzf "$OUT" | wc -l), zachowanych kopii: $(ls -1 "$DEST"/$PREFIX-*.tar.gz | wc -l)"

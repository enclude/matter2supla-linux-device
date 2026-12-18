#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wykonuje zlecenie z panelu WWW: odtworzenie kopii albo stan początkowy. Uruchamiany przez systemd
# (m2s-maintenance.path -> m2s-maintenance.service z host/install-backup-timer.sh), gdy łącznik
# zapisze plik config/maintenance-request. Łącznik nie ma dostępu do Dockera ani do data/ - całą pracę
# wykonuje ten skrypt jako root.
#
# Zlecenie to wiersze klucz=wartość. Przyjmowane są wyłącznie klucze i wartości z poniższej listy;
# nazwa kopii musi pasować do wzorca nazw z host/backup.sh i jest szukana tylko w backups/ oraz
# backups-update/ (zwykły plik, nie dowiązanie). Kopia wysłana z przeglądarki leży w
# config/restore-upload.tar.gz. Żadna wartość ze zlecenia nie trafia do powłoki jako polecenie albo ścieżka.
#
# config/ należy do łącznika (uid 1000), więc wszystko, co ten skrypt tam czyta albo zapisuje (zlecenie,
# wynik, dziennik, wysłana kopia), idzie przez host/lib-safe-io.py: bez podążania za dowiązaniami, zapis
# przez nowy plik i rename. Wybrana kopia jest kopiowana do katalogu roboczego roota i tylko ta kopia
# jest sprawdzana i odtwarzana (host/restore.sh robi to samo jeszcze raz przed rozpakowaniem). Kopia
# wysłana z przeglądarki to treść spoza bramki: po kontroli trafia do backups-upload/ (tylko root),
# nie obok prawdziwych kopii, a host/restore.sh przyjmuje ją tylko z --untrusted-upload.
#
# Zlecenia z panelu są domyślnie wyłączone: działają tylko przy M2S_HOST_MAINTENANCE=1 w .env (inaczej skrypt
# odmawia, a host/install-backup-timer.sh nie instaluje jednostki m2s-maintenance.path).
#
#   action=restore source=backups|update archive=<nazwa> scope=full|identity
#   action=restore source=upload archive=upload scope=full|identity
#   action=factory keep_identity=0|1 keep_thread=0|1
#
# Wynik: config/maintenance-result.json (stan running/ok/error, opis). Dziennik: logs/maintenance.log (tylko
# root); oczyszczona kopia jego końca trafia do config/maintenance.log przy każdej zmianie stanu.
set -uo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR" || exit 1
# shellcheck source=host/lib-archive.sh
. host/lib-archive.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout
REQUEST=config/maintenance-request
RESULT=config/maintenance-result.json
LOG=config/maintenance.log
LOGDIR="$DIR/logs"
LOGFILE="$LOGDIR/maintenance.log"
UPLOAD=config/restore-upload.tar.gz
UPLOAD_DIR="$DIR/backups-upload"

json_text() {  # tekst jako wartość JSON: bez znaków sterujących, z ucieczką \ i "
  printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | head -c 600
}
STARTED="$(date +%s)"; ACTION=""; ARCHIVE_NAME=""
result() {  # result <stan> <opis>
  local finished=""
  [ "$1" = running ] || finished=", \"finished\": $(date +%s)"
  printf '{"action": "%s", "state": "%s", "message": "%s", "archive": "%s", "started": %s%s}\n' \
    "$ACTION" "$1" "$(json_text "$2")" "$ARCHIVE_NAME" "$STARTED" "$finished" | m2s_bridge_write "$RESULT" 640
  publish_log
}
publish_log() {  # koniec dziennika roota, bez znaków sterujących, jako config/maintenance.log dla użytkownika panelu
  [ -f "$LOGFILE" ] && [ ! -L "$LOGFILE" ] || return 0
  tail -c 65536 -- "$LOGFILE" | m2s_bridge_write "$LOG" 640 --sanitize || true
}
fail() { result error "$1"; echo "BŁĄD: $1" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
if ! command -v python3 >/dev/null; then
  echo "Brak python3 - nie da się bezpiecznie wymieniać plików z łącznikiem, zlecenie pominięte" >&2; exit 1
fi
if [ "${1:-}" = --finish ]; then
  # ExecStopPost: zlecenie zdjęte, a wynik „w toku” po przerwaniu (limit czasu, zatrzymanie) zamieniony na błąd.
  m2s_bridge_rm "$REQUEST"
  CURRENT="$(m2s_bridge_read "$RESULT" 4096 2>/dev/null || true)"
  if grep -q '"state": "running"' <<<"$CURRENT"; then
    ACTION="$(sed -n 's/.*"action": "\(restore\|factory\)".*/\1/p' <<<"$CURRENT" | head -1)"
    ARCHIVE_NAME="$(sed -n 's/.*"archive": "\([^"]*\)".*/\1/p' <<<"$CURRENT" | head -1)"
    m2s_valid_backup_name "$ARCHIVE_NAME" || ARCHIVE_NAME=""
    STARTED="$(sed -n 's/.*"started": \([0-9]\{1,12\}\).*/\1/p' <<<"$CURRENT" | head -1)"
    STARTED="${STARTED:-0}"
    result error "przerwane (systemd: ${SERVICE_RESULT:-?}) - szczegóły w logs/maintenance.log"
  fi
  exit 0
fi
m2s_bridge_exists "$REQUEST" || { echo "Brak zlecenia $REQUEST" >&2; exit 0; }
RAW="$(m2s_bridge_read "$REQUEST" 1024 || true)"
m2s_bridge_rm "$REQUEST"   # zlecenie wykonuje się raz, także po błędzie
if ! m2s_maintenance_enabled; then
  fail "zlecenia z panelu są wyłączone na tym hoście (włączenie: M2S_HOST_MAINTENANCE=1 w .env)"
fi
if ! m2s_host_lock 2>/dev/null; then
  fail "trwa inna praca na hoście (aktualizacja, kopia zapasowa) - zleć ponownie za kilka minut"
fi
# Dziennik w katalogu roota (dziennik systemd też go dostaje); panel widzi tylko oczyszczoną kopię końca.
m2s_root_only_dir "$LOGDIR" || fail "katalog dziennika $LOGDIR nie należy wyłącznie do roota"
exec > >(tee -a -- "$LOGFILE") 2>&1
LOG_PID=$!

# Katalog roboczy roota (0700) na kopię wybranego archiwum.
STAGE="$(mktemp -d "$DIR/.m2s-maintenance.XXXXXX")" || fail "nie można utworzyć katalogu roboczego"
# shellcheck disable=SC2329  # wywoływana przez trap
finish_log() { rm -rf -- "$STAGE"; exec >&- 2>&-; wait "$LOG_PID" 2>/dev/null; publish_log; }
trap finish_log EXIT
COPY="$STAGE/kopia.tar.gz"

declare -A REQ=()
while IFS= read -r line; do
  [ -n "$line" ] || continue
  [[ "$line" =~ ^([a-z_]{1,32})=([A-Za-z0-9._-]{0,80})$ ]] || fail "niedozwolony wiersz zlecenia"
  case "${BASH_REMATCH[1]}" in
    action|source|archive|scope|keep_identity|keep_thread|requested) REQ[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}" ;;
    *) fail "nieznany klucz zlecenia: ${BASH_REMATCH[1]}" ;;
  esac
done <<< "$RAW"
ACTION="${REQ[action]:-}"
case "$ACTION" in restore|factory) ;; *) ACTION=""; fail "nieznane zlecenie" ;; esac
REQUESTED="${REQ[requested]:-0}"
[[ "$REQUESTED" =~ ^[0-9]{1,12}$ ]] || fail "niepoprawny czas zlecenia"
# Zlecenie sprzed godziny (np. host był wyłączony) jest nieważne - panel pokaże błąd zamiast niespodzianki.
[ $(( $(date +%s) - REQUESTED )) -le 3600 ] || fail "zlecenie przeterminowane - zleć ponownie w panelu"

if [ "$ACTION" = factory ]; then
  KEEP_IDENTITY="${REQ[keep_identity]:-}"; KEEP_THREAD="${REQ[keep_thread]:-}"
  [[ "$KEEP_IDENTITY" =~ ^[01]$ ]] || fail "niepoprawna wartość keep_identity"
  [[ "$KEEP_THREAD" =~ ^[01]$ ]] || fail "niepoprawna wartość keep_thread"
  ARGS=(--yes --start)
  [ "$KEEP_IDENTITY" = 0 ] && ARGS+=(--drop-identity)
  [ "$KEEP_THREAD" = 0 ] && ARGS+=(--new-thread)
  result running "Stan początkowy w toku"
  echo "Stan początkowy z panelu: zachowana tożsamość SUPLA=$KEEP_IDENTITY, sieć Thread=$KEEP_THREAD"
  if "$DIR/host/factory-reset.sh" "${ARGS[@]}"; then
    BACKUP="$(ls -1t "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}"/m2s-reset-*.tar.gz 2>/dev/null | head -1)"
    ARCHIVE_NAME="$(basename "${BACKUP:-}")"
    result ok "Stan początkowy gotowy. Kopia sprzed resetu: ${ARCHIVE_NAME:-brak}"
    exit 0
  fi
  fail "stan początkowy nie powiódł się - szczegóły w logs/maintenance.log"
fi

# --- odtworzenie -------------------------------------------------------------------------------------
SCOPE="${REQ[scope]:-}"
case "$SCOPE" in full|identity) ;; *) fail "niepoprawny zakres odtworzenia" ;; esac
SOURCE="${REQ[source]:-}"
case "$SOURCE" in
  backups) BASE="$DIR/backups" ;;
  update)  BASE="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")" ;;
  upload)  BASE="$UPLOAD_DIR" ;;
  *) fail "nieznane źródło kopii" ;;
esac
if [ "$SOURCE" = upload ]; then
  [ "${REQ[archive]:-}" = upload ] || fail "niepoprawna nazwa kopii"
  m2s_bridge_exists "$UPLOAD" || fail "brak wysłanej kopii"
  ARCHIVE_NAME="m2s-upload-$(date +%Y%m%d-%H%M%S).tar.gz"
  # Odczyt bez podążania za dowiązaniami, przez potok do nowego pliku roota; oryginał znika.
  m2s_bridge_read "$UPLOAD" 4294967296 > "$COPY" || fail "nie można odczytać wysłanej kopii"
  m2s_bridge_rm "$UPLOAD"
else
  ARCHIVE_NAME="${REQ[archive]:-}"
  m2s_valid_backup_name "$ARCHIVE_NAME" && [[ "$ARCHIVE_NAME" != m2s-upload-* ]] || { ARCHIVE_NAME=""; fail "niepoprawna nazwa kopii"; }
  # Katalog kopii przejęty przez roota (bez dowiązań i plików specjalnych): odczyt bez ryzyka podmiany.
  m2s_backup_dir "$BASE" || fail "katalog kopii $BASE jest niepoprawny (uruchom: sudo ./host/post-update.sh)"
  FILE="$BASE/$ARCHIVE_NAME"
  [ -f "$FILE" ] && [ ! -L "$FILE" ] || fail "nie ma kopii $ARCHIVE_NAME"
  cat -- "$FILE" > "$COPY" || fail "nie można odczytać kopii $ARCHIVE_NAME"
fi
if ! REASON="$(m2s_check_archive "$COPY" 2>&1)"; then
  fail "kopia odrzucona: $(printf '%s' "$REASON" | tail -1)"
fi
if [ "$SOURCE" = upload ]; then
  # Wysłana kopia zostaje kilka dni w katalogu tylko dla roota (host/backup.sh --prune), osobno od kopii bramki.
  # Najwyżej M2S_UPLOAD_KEEP (2) najnowszych - kolejne wysyłki nie zapełnią dysku.
  if m2s_root_only_dir "$BASE"; then
    find "$BASE" -maxdepth 1 -type f -name 'm2s-upload-*.tar.gz' -printf '%T@ %p\n' | sort -rn \
      | tail -n +"${M2S_UPLOAD_KEEP:-2}" | cut -d' ' -f2- | while IFS= read -r old; do
      [[ "${old##*/}" =~ ^m2s-upload-[0-9]{8}-[0-9]{6}\.tar\.gz$ ]] && rm -f -- "$old"
    done
  fi
  if m2s_root_only_dir "$BASE" && KEEP_TMP="$(mktemp "$BASE/.m2s-tmp.XXXXXX")"; then
    if ! { cp -- "$COPY" "$KEEP_TMP" && mv -fT -- "$KEEP_TMP" "$BASE/$ARCHIVE_NAME"; }; then
      rm -f -- "$KEEP_TMP"; echo "UWAGA: nie udało się zachować wysłanej kopii w $BASE"
    fi
  else
    echo "UWAGA: nie udało się zachować wysłanej kopii w $BASE"
  fi
fi

UNTRUSTED=()
[ "$SOURCE" = upload ] && UNTRUSTED=(--untrusted-upload)   # treść spoza bramki: bez data/otbr z archiwum
if [ "$SCOPE" = identity ]; then
  result running "Odtwarzanie tożsamości SUPLA"
  if "$DIR/host/restore.sh" "$COPY" --identity-only --force "${UNTRUSTED[@]}"; then
    result ok "Tożsamość SUPLA odtworzona z $ARCHIVE_NAME"
    exit 0
  fi
  fail "odtworzenie tożsamości SUPLA nie powiodło się - szczegóły w logs/maintenance.log"
fi
result running "Odtwarzanie kopii $ARCHIVE_NAME"
# Kopia bieżącego stanu przed odtworzeniem: restore.sh i tak przenosi go do pre-restore-*, a ta kopia
# pozwala cofnąć odtworzenie także z panelu (lista kopii, backups-update/).
M2S_BACKUP_KIND=reset M2S_BACKUP_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")" "$DIR/host/backup.sh" \
  || echo "UWAGA: kopia stanu przed odtworzeniem się nie udała - stan zostanie tylko w katalogu pre-restore-*"
if "$DIR/host/restore.sh" "$COPY" --force --keep-env --start "${UNTRUSTED[@]}"; then
  result ok "Odtworzono z $ARCHIVE_NAME"
  exit 0
fi
fail "odtworzenie nie powiodło się - szczegóły w logs/maintenance.log; poprzedni stan jest w katalogu pre-restore-*"

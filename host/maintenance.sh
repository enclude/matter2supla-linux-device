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
# config/restore-upload.tar.gz i przed odtworzeniem jest przenoszona do backups/m2s-upload-*.tar.gz.
# Żadna wartość ze zlecenia nie trafia do powłoki jako polecenie albo ścieżka.
#
#   action=restore source=backups|update archive=<nazwa> scope=full|identity
#   action=restore source=upload archive=upload scope=full|identity
#   action=factory keep_identity=0|1 keep_thread=0|1
#
# Wynik: config/maintenance-result.json (stan running/ok/error, opis), dziennik: config/maintenance.log.
set -uo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR" || exit 1
# shellcheck source=host/lib-archive.sh
. host/lib-archive.sh
REQUEST=config/maintenance-request
RESULT=config/maintenance-result.json
LOG=config/maintenance.log
UPLOAD=config/restore-upload.tar.gz

json_text() {  # tekst jako wartość JSON: bez znaków sterujących, z ucieczką \ i "
  printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | head -c 600
}
STARTED="$(date +%s)"; ACTION=""; ARCHIVE_NAME=""
result() {  # result <stan> <opis>
  local finished=""
  [ "$1" = running ] || finished=", \"finished\": $(date +%s)"
  printf '{"action": "%s", "state": "%s", "message": "%s", "archive": "%s", "started": %s%s}\n' \
    "$ACTION" "$1" "$(json_text "$2")" "$ARCHIVE_NAME" "$STARTED" "$finished" > "$RESULT.tmp"
  chown 1000:1000 "$RESULT.tmp" 2>/dev/null
  mv -f "$RESULT.tmp" "$RESULT"
}
fail() { result error "$1"; echo "BŁĄD: $1" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo (zwykle uruchamia go systemd)" >&2; exit 1; }
if [ "${1:-}" = --finish ]; then
  # ExecStopPost: zlecenie zdjęte, a wynik „w toku” po przerwaniu (limit czasu, zatrzymanie) zamieniony na błąd.
  rm -f "$REQUEST"
  if grep -qs '"state": "running"' "$RESULT"; then
    sed -i -e 's/"state": "running"/"state": "error"/' \
      -e "s/\"message\": \"[^\"]*\"/\"message\": \"przerwane (systemd: $(json_text "${SERVICE_RESULT:-?}")) - szczegóły w config\/maintenance.log\"/" "$RESULT"
  fi
  exit 0
fi
[ -f "$REQUEST" ] && [ ! -L "$REQUEST" ] || { echo "Brak zlecenia $REQUEST" >&2; exit 0; }
RAW="$(head -c 1024 "$REQUEST")"
rm -f "$REQUEST"   # zlecenie wykonuje się raz, także po błędzie
: > "$LOG"; chown 1000:1000 "$LOG" 2>/dev/null; chmod 640 "$LOG"
exec > >(tee -a "$LOG") 2>&1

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
  fail "stan początkowy nie powiódł się - szczegóły w config/maintenance.log"
fi

# --- odtworzenie -------------------------------------------------------------------------------------
SCOPE="${REQ[scope]:-}"
case "$SCOPE" in full|identity) ;; *) fail "niepoprawny zakres odtworzenia" ;; esac
SOURCE="${REQ[source]:-}"
case "$SOURCE" in
  backups) BASE="$DIR/backups" ;;
  update)  BASE="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")" ;;
  upload)  BASE="$DIR/backups" ;;
  *) fail "nieznane źródło kopii" ;;
esac
if [ "$SOURCE" = upload ]; then
  [ "${REQ[archive]:-}" = upload ] || fail "niepoprawna nazwa kopii"
  [ -f "$UPLOAD" ] && [ ! -L "$UPLOAD" ] || fail "brak wysłanej kopii"
  mkdir -p "$BASE"; chown 1000:1000 "$BASE"; chmod 700 "$BASE"
  ARCHIVE_NAME="m2s-upload-$(date +%Y%m%d-%H%M%S).tar.gz"
  mv -f "$UPLOAD" "$BASE/$ARCHIVE_NAME"
  chown 1000:1000 "$BASE/$ARCHIVE_NAME"; chmod 600 "$BASE/$ARCHIVE_NAME"
else
  ARCHIVE_NAME="${REQ[archive]:-}"
  m2s_valid_backup_name "$ARCHIVE_NAME" || { ARCHIVE_NAME=""; fail "niepoprawna nazwa kopii"; }
fi
FILE="$BASE/$ARCHIVE_NAME"
[ -f "$FILE" ] && [ ! -L "$FILE" ] || fail "nie ma kopii $ARCHIVE_NAME"
[ "$(dirname "$(readlink -f "$FILE")")" = "$(readlink -f "$BASE")" ] || fail "kopia spoza katalogu kopii"
if ! REASON="$(m2s_check_archive "$FILE" 2>&1)"; then
  fail "kopia odrzucona: $(printf '%s' "$REASON" | tail -1)"
fi

if [ "$SCOPE" = identity ]; then
  result running "Odtwarzanie tożsamości SUPLA"
  if "$DIR/host/restore.sh" "$FILE" --identity-only --force --no-check; then
    result ok "Tożsamość SUPLA odtworzona z $ARCHIVE_NAME"
    exit 0
  fi
  fail "odtworzenie tożsamości SUPLA nie powiodło się - szczegóły w config/maintenance.log"
fi
result running "Odtwarzanie kopii $ARCHIVE_NAME"
# Kopia bieżącego stanu przed odtworzeniem: restore.sh i tak przenosi go do pre-restore-*, a ta kopia
# pozwala cofnąć odtworzenie także z panelu (lista kopii, backups-update/).
M2S_BACKUP_KIND=reset M2S_BACKUP_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")" "$DIR/host/backup.sh" \
  || echo "UWAGA: kopia stanu przed odtworzeniem się nie udała - stan zostanie tylko w katalogu pre-restore-*"
if "$DIR/host/restore.sh" "$FILE" --force --keep-env --start --no-check; then
  result ok "Odtworzono z $ARCHIVE_NAME"
  exit 0
fi
fail "odtworzenie nie powiodło się - szczegóły w config/maintenance.log; poprzedni stan jest w katalogu pre-restore-*"

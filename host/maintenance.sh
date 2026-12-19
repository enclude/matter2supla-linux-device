#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wykonuje zlecenie z panelu WWW: odtworzenie kopii, stan początkowy albo import kopii bramki ESP (.m2s).
# Uruchamiany przez systemd
# (m2s-maintenance.path -> m2s-maintenance.service z host/install-backup-timer.sh), gdy łącznik
# zapisze plik config/maintenance-request. Łącznik nie ma dostępu do Dockera ani do data/ - całą pracę
# wykonuje ten skrypt jako root.
#
# Zlecenie to wiersze klucz=wartość. Przyjmowane są wyłącznie klucze i wartości z poniższej listy;
# nazwa kopii musi pasować do wzorca nazw z host/backup.sh i jest szukana tylko w backups/ oraz
# backups-update/ (zwykły plik, nie dowiązanie). Kopia wysłana z przeglądarki leży w
# config/restore-upload.tar.gz, kopia bramki ESP - w config/esp-import-upload.m2s. Żadna wartość ze zlecenia nie
# trafia do powłoki jako polecenie albo ścieżka.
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
#   action=esp_import with_wifi=0|1 [network_only=0|1]
#
# Import kopii bramki ESP: plik (wszystkie sekrety bramki) jest czytany przez host/lib-safe-io.py z limitem 256 kB
# do katalogu roboczego roota, a oryginał w config/ znika - przy każdym przebiegu tego skryptu, także po błędzie,
# przy innym zleceniu i w --finish. Kontrola łącznika służy tylko podglądowi: całość sprawdza od nowa
# host/import-esp.sh (próba w kontenerze łącznika z obrazu roota, świeża instalacja, kontroler bez urządzeń).
# Uruchamiany z --yes: pytanie o wyłączenie bramki ESP zastępuje pole wyboru w panelu (host i tak nie umiałby
# tego sprawdzić). Bez --force-empty-check - gdy kontroler Matter nie odpowiada, import z panelu odmawia.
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
ESP_UPLOAD=config/esp-import-upload.m2s
ESP_MAX=262144   # esp_import.FILE_MAX
UPLOAD_DIR="$DIR/backups-upload"

json_text() {  # tekst jako wartość JSON: bez znaków sterujących, przycięty przed ucieczką \ i " (cięcie nie psuje JSON)
  printf '%s' "$1" | tr -d '\000-\037' | head -c 600 | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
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
  # ExecStopPost: zlecenie i kopia bramki ESP zdjęte, a wynik „w toku” po przerwaniu (limit czasu, zatrzymanie)
  # zamieniony na błąd.
  m2s_bridge_rm "$REQUEST"
  m2s_bridge_rm "$ESP_UPLOAD" 2>/dev/null || true
  CURRENT="$(m2s_bridge_read "$RESULT" 4096 2>/dev/null || true)"
  if grep -q '"state": "running"' <<<"$CURRENT"; then
    ACTION="$(sed -n 's/.*"action": "\(restore\|factory\|esp_import\)".*/\1/p' <<<"$CURRENT" | head -1)"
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
# Kopia bramki ESP (sekrety) nie zostaje w config/ po żadnym przebiegu: zlecenie importu najpierw kopiuje ją
# niżej do katalogu roboczego roota, a każde zakończenie skryptu (pułapka EXIT) usuwa oryginał.
# shellcheck disable=SC2329  # wywoływana przez trap
drop_esp_upload() { m2s_bridge_rm "$ESP_UPLOAD" 2>/dev/null || true; }
trap drop_esp_upload EXIT
if ! m2s_maintenance_enabled; then
  fail "zlecenia z panelu są wyłączone na tym hoście (włączenie: M2S_HOST_MAINTENANCE=1 w .env)"
fi
if ! m2s_host_lock 2>/dev/null; then
  fail "trwa inna praca na hoście (aktualizacja, kopia zapasowa) - zleć ponownie za kilka minut"
fi
# Dziennik w katalogu roota (dziennik systemd też go dostaje); panel widzi tylko oczyszczoną kopię końca.
m2s_root_only_dir "$LOGDIR" || fail "katalog dziennika $LOGDIR nie należy wyłącznie do roota"
# Systemd dodaje własny czas. Tylko plik i jego kopia dla panelu potrzebują prefiksu.
write_log() {
  local line
  exec 3>>"$LOGFILE" || { cat; return; }
  while IFS= read -r line || [ -n "$line" ]; do
    printf '[%(%Y-%m-%d %H:%M:%S %z)T] %s\n' -1 "$line" >&3
    printf '%s\n' "$line"
  done
}
exec > >(write_log) 2>&1
LOG_PID=$!

# Katalog roboczy roota (0700) na kopię wybranego archiwum.
STAGE="$(mktemp -d "$DIR/.m2s-maintenance.XXXXXX")" || fail "nie można utworzyć katalogu roboczego"
# shellcheck disable=SC2329  # wywoływana przez trap
finish_log() { rm -rf -- "$STAGE"; drop_esp_upload; exec >&- 2>&-; wait "$LOG_PID" 2>/dev/null; publish_log; }
trap finish_log EXIT
COPY="$STAGE/kopia.tar.gz"

declare -A REQ=()
while IFS= read -r line; do
  [ -n "$line" ] || continue
  [[ "$line" =~ ^([a-z_]{1,32})=([A-Za-z0-9._-]{0,80})$ ]] || fail "niedozwolony wiersz zlecenia"
  case "${BASH_REMATCH[1]}" in
    action|source|archive|scope|keep_identity|keep_thread|with_wifi|network_only|requested)
      key="${BASH_REMATCH[1]}"
      [ -z "${REQ[$key]+x}" ] || fail "powtórzony klucz zlecenia: $key"
      REQ[$key]="${BASH_REMATCH[2]}" ;;
    *) fail "nieznany klucz zlecenia: ${BASH_REMATCH[1]}" ;;
  esac
done <<< "$RAW"
ACTION="${REQ[action]:-}"
case "$ACTION" in restore|factory|esp_import) ;; *) ACTION=""; fail "nieznane zlecenie" ;; esac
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

# --- import kopii bramki ESP --------------------------------------------------------------------------
if [ "$ACTION" = esp_import ]; then
  WITH_WIFI="${REQ[with_wifi]:-}"
  [[ "$WITH_WIFI" =~ ^[01]$ ]] || fail "niepoprawna wartość with_wifi"
  NETWORK_ONLY="${REQ[network_only]-0}"
  [[ "$NETWORK_ONLY" =~ ^[01]$ ]] || fail "niepoprawna wartość network_only"
  [ "$NETWORK_ONLY" = 0 ] || [ "$WITH_WIFI" = 0 ] || fail "nie można łączyć network_only z with_wifi"
  m2s_bridge_exists "$ESP_UPLOAD" || fail "brak wysłanej kopii bramki ESP - wyślij plik w panelu jeszcze raz"
  ESP_COPY="$STAGE/kopia.m2s"
  # Odczyt bez podążania za dowiązaniami, z limitem, do nowego pliku roota; oryginał znika od razu.
  if ! m2s_bridge_read "$ESP_UPLOAD" "$ESP_MAX" > "$ESP_COPY"; then
    fail "nie można odczytać wysłanej kopii bramki ESP (najwyżej $ESP_MAX B, zwykły plik)"
  fi
  drop_esp_upload
  printf 'M2SBAK1\0' | cmp -s -n 8 - "$ESP_COPY" || fail "wysłany plik nie jest kopią bramki ESP (.m2s)"
  IMPORT_ARGS=(--yes)
  [ "$WITH_WIFI" = 1 ] && IMPORT_ARGS+=(--with-wifi)
  [ "$NETWORK_ONLY" = 1 ] && IMPORT_ARGS+=(--network-only)
  OUT="$STAGE/import.out"
  : > "$OUT"
  result running "sprawdzanie pliku"
  echo "Import kopii bramki ESP z panelu (tylko Thread i Matter: $NETWORK_ONLY, sieć Wi-Fi z kopii: $WITH_WIFI)"
  # Etapy host/import-esp.sh (wiersze „== …”) jako postęp dla panelu.
  "$DIR/host/import-esp.sh" "${IMPORT_ARGS[@]}" "$ESP_COPY" < /dev/null 2>&1 | while IFS= read -r line; do
    printf '%s\n' "$line"
    printf '%s\n' "$line" >> "$OUT"
    case "$line" in "== "*) result running "${line#== }" ;; esac
  done
  RC="${PIPESTATUS[0]}"
  rm -f -- "$ESP_COPY"
  SAFE="$(grep -aoE 'pre-import-[0-9]{8}-[0-9]{6}' "$OUT" | tail -1 || true)"
  ROLLBACK="${SAFE:+ Wycofanie na hoście: sudo ./host/import-esp.sh --rollback $SAFE}"
  # Łącznik wypisuje „Błąd:” przed ogólnym komunikatem „BŁĄD:” skryptu.
  REASON="$(sed -nE '/^(Błąd|BŁĄD): /{s/^[^:]+: //;p;q;}' "$OUT")"
  case "$RC" in
    0)
      SUMMARY="$(grep -aE '^  (Węzły Matter|SUPLA|Sieć Thread):' "$OUT" | sed 's/^  //' | paste -sd ';' - | sed 's/;/; /g')"
      result ok "Import zakończony. ${SUMMARY:-szczegóły w dzienniku}.$ROLLBACK Bramki ESP nie włączaj ponownie."
      exit 0 ;;
    2)
      fail "serwer SUPLA odrzucił urządzenie (konflikt kanałów albo odmowa) - supla zatrzymane, nic nie zostało usunięte ani w SUPLA Cloud, ani w bramce.$ROLLBACK Potem bramkę ESP można włączyć z powrotem." ;;
    *)
      if grep -aq 'Przywrócono stan sprzed importu' "$OUT"; then
        fail "${REASON:-import nie powiódł się} - przywrócono stan sprzed importu, usługi uruchomione"
      elif [ -n "$SAFE" ]; then
        fail "${REASON:-import przerwany} - import przerwany w trakcie, stan sprzed importu jest w $SAFE.$ROLLBACK"
      fi
      fail "${REASON:-import nie powiódł się (kod $RC)} - niczego nie zmieniono" ;;
  esac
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

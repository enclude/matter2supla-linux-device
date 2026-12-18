#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Aktualizacja bramki zlecona z panelu WWW („Aktualizuj”). Uruchamiany przez systemd (m2s-update.path ->
# m2s-update.service z host/install-backup-timer.sh), gdy łącznik zapisze plik config/update-request.
# Całą pracę robi host/update.sh (kopia stanu przed zmianami, wycofanie przy błędzie, host/post-update.sh
# z nowej wersji) w trybie --expect: wyłącznie do najnowszego wydania z oficjalnego repozytorium, które
# host sam odczytuje z GitHuba, i wyłącznie w górę.
#
# Łącznik nie jest zaufany, więc zlecenie nie niesie niczego, co wybiera cel: tylko numer wersji, którą
# użytkownik potwierdził w panelu (X.Y.Z). Host aktualizuje, tylko gdy to jest właśnie najnowsze wydanie
# i jest nowsze od zainstalowanego - przejęty łącznik może więc najwyżej przyspieszyć instalację
# oficjalnego wydania, które i tak byłoby następnym. Do tego: wyłącznik M2S_PANEL_UPDATE=1 w .env
# (domyślnie wyłączone), najwyżej jedna próba na 15 minut liczona przez hosta (zmienna środowiska
# M2S_PANEL_UPDATE_GAP_MIN, nie z .env), blokada wspólna z kopią, odtworzeniem i stanem początkowym (m2s_host_lock).
#
# Zlecenie (wiersze klucz=wartość, inne klucze i wartości - odrzucenie):
#   action=update
#   target=X.Y.Z
#   requested=<czas uniksowy>
#
# Wynik dla panelu: config/update-status.json (stan bieżącej próby z etapem, odrzucone zlecenie, historia
# ostatnich prób), oczyszczony koniec dziennika: config/update.log. Prawdziwy stan i dziennik są w logs/
# (tylko root): panel-update.state, panel-update.history, panel-update.log. Zapisy w config/ przez
# host/lib-safe-io.py, jak w host/maintenance.sh.
#
# Skrypt w trakcie pracy podmienia pliki projektu (także siebie i host/lib-safe-io.*), więc najpierw
# kopiuje siebie i pomocnika wymiany plików do katalogu roboczego roota i działa z tej kopii.
#
# Użycie: sudo ./host/panel-update.sh            wykonuje czekające zlecenie
#         sudo ./host/panel-update.sh --finish   (ExecStopPost) zdjęcie zlecenia, przerwana próba jako błąd
set -uo pipefail

REQUEST=config/update-request
STATUS=config/update-status.json
PANEL_LOG=config/update.log
HISTORY_KEEP=10

stage_and_exec() {   # pierwsze wywołanie: kopia skryptu i pomocnika do katalogu roboczego roota, potem exec kopii
  local dir stage
  dir="$(cd "$(dirname "$0")/.." && pwd)" || exit 1
  [ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
  stage="$(mktemp -d "$dir/.m2s-panel-update.XXXXXX")" || exit 1
  cp -- "$dir/host/panel-update.sh" "$dir/host/lib-safe-io.sh" "$dir/host/lib-safe-io.py" "$stage/" || { rm -rf -- "$stage"; exit 1; }
  M2S_PANEL_UPDATE_STAGE="$stage" M2S_PANEL_UPDATE_DIR="$dir" exec bash "$stage/panel-update.sh" "$@"
}

json_text() {   # tekst jako wartość JSON: bez znaków sterujących, przycięty przed ucieczką \ i " (cięcie nie psuje JSON)
  printf '%s' "$1" | tr -d '\000-\037\177' | head -c "${2:-400}" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}
version_or() { if [[ "$1" =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$ ]]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

# Bieżąca próba: zmienne P_*; zapis w logs/panel-update.state (root) i publikacja dla panelu.
P_STATE=""; P_FROM=""; P_TO=""; P_STARTED=0; P_FINISHED=0; P_REQUESTED=0; P_PHASE=""; P_MESSAGE=""; P_BACKUP=""
entry_json() {
  local finished="null" backup="null"
  [ "$P_FINISHED" -gt 0 ] 2>/dev/null && finished="$P_FINISHED"
  [[ "$P_BACKUP" =~ ^m2s-backup-[0-9]{8}-[0-9]{6}\.tar\.gz$ ]] && backup="\"$P_BACKUP\""
  printf '{"state": "%s", "from": "%s", "to": "%s", "requested": %s, "started": %s, "finished": %s, "phase": "%s", "message": "%s", "backup": %s}' \
    "$P_STATE" "$(version_or "$P_FROM" nieznana)" "$(version_or "$P_TO" nieznana)" "${P_REQUESTED:-0}" "${P_STARTED:-0}" "$finished" \
    "$(json_text "$P_PHASE" 160)" "$(json_text "$P_MESSAGE")" "$backup"
}
save_state() {   # stan bieżącej próby (dla --finish po przerwaniu) - tylko w katalogu roota
  printf 'P_STATE=%q\nP_FROM=%q\nP_TO=%q\nP_STARTED=%q\nP_REQUESTED=%q\n' "$P_STATE" "$P_FROM" "$P_TO" "$P_STARTED" "$P_REQUESTED" \
    | m2s_root_write "$LOGDIR/panel-update.state" 600
}
load_state() {   # odczyt własnego pliku roota: tylko znane zmienne o sprawdzonych wartościach
  local line key value
  [ -f "$LOGDIR/panel-update.state" ] && [ ! -L "$LOGDIR/panel-update.state" ] || return 1
  while IFS= read -r line; do
    [[ "$line" =~ ^(P_STATE|P_FROM|P_TO|P_STARTED|P_REQUESTED)=([A-Za-z0-9._]{0,40})$ ]] || continue
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    case "$key" in P_STARTED|P_REQUESTED) [[ "$value" =~ ^[0-9]{1,12}$ ]] || value=0 ;; esac
    printf -v "$key" '%s' "$value"
  done < "$LOGDIR/panel-update.state"
}
publish() {   # config/update-status.json: bieżąca próba, odrzucone zlecenie, historia (najnowsze pierwsze)
  local last="null" refused="null" history=""
  if [ -n "$P_STATE" ]; then
    last="$(entry_json)"
  elif [ -f "$LOGDIR/panel-update.history" ] && [ ! -L "$LOGDIR/panel-update.history" ]; then
    last="$(tail -n 1 "$LOGDIR/panel-update.history")"   # brak próby w toku: ostatnia zakończona
  fi
  if [ -f "$LOGDIR/panel-update.refused" ] && [ ! -L "$LOGDIR/panel-update.refused" ]; then
    refused="$(head -c 2048 "$LOGDIR/panel-update.refused")"
  fi
  if [ -f "$LOGDIR/panel-update.history" ] && [ ! -L "$LOGDIR/panel-update.history" ]; then
    history="$(tail -n "$HISTORY_KEEP" "$LOGDIR/panel-update.history" | tac | paste -sd ',' -)"
  fi
  [ -n "$last" ] || last="null"
  printf '{"version": 1, "last": %s, "refused": %s, "history": [%s]}\n' "$last" "${refused:-null}" "$history" \
    | m2s_bridge_write "$STATUS" 644 || echo "UWAGA: nie zapisano $STATUS" >&2
}
publish_log() {   # koniec dziennika roota, bez znaków sterujących, dla panelu
  [ -f "$LOGFILE" ] && [ ! -L "$LOGFILE" ] || return 0
  tail -c 32768 -- "$LOGFILE" | m2s_bridge_write "$PANEL_LOG" 644 --sanitize || true
}
finish_attempt() {   # finish_attempt <stan> <opis>: koniec próby - historia, publikacja, stan roota usunięty
  P_STATE="$1"; P_MESSAGE="$2"; P_FINISHED="$(date +%s)"; P_PHASE=""
  local line
  line="$(entry_json)"
  { [ -f "$LOGDIR/panel-update.history" ] && tail -n "$((HISTORY_KEEP - 1))" "$LOGDIR/panel-update.history"; echo "$line"; } \
    | m2s_root_write "$LOGDIR/panel-update.history" 600
  rm -f -- "$LOGDIR/panel-update.state"
  publish
  publish_log
}
refuse() {   # zlecenie odrzucone przed rozpoczęciem: bieżąca próba i historia bez zmian, osobny wpis „refused”
  local requested="${REQ_REQUESTED:-0}"
  [[ "$requested" =~ ^[0-9]{1,12}$ ]] || requested=0
  printf '{"time": %s, "requested": %s, "target": "%s", "message": "%s"}' "$(date +%s)" "$requested" \
    "$(version_or "${REQ_TARGET:-}" "")" "$(json_text "$1")" | m2s_root_write "$LOGDIR/panel-update.refused" 600
  load_state || true
  publish
  echo "Zlecenie aktualizacji odrzucone: $1" >&2
  exit 1
}

finish_mode() {   # ExecStopPost: zlecenie zdjęte; próba przerwana (limit czasu, zatrzymanie) - błąd w historii
  m2s_bridge_rm "$REQUEST" 2>/dev/null || true
  m2s_root_only_dir "$LOGDIR" || exit 0
  if load_state && [ "$P_STATE" = running ]; then
    finish_attempt error "przerwane (systemd: $(m2s_safe_text "${SERVICE_RESULT:-?}" 40)) - stan usług sprawdź na hoście: docker compose ps"
  fi
  exit 0
}

watch_update() {   # watch_update <pid>: etap z wierszy „== …” host/update.sh dla panelu
  local pid="$1" phase
  while kill -0 "$pid" 2>/dev/null; do
    sleep 2
    phase="$(grep -a '^== ' "$LOGFILE" 2>/dev/null | tail -1 | sed 's/^== //')"
    if [ -n "$phase" ] && [ "$phase" != "$P_PHASE" ]; then
      P_PHASE="$phase"; publish; publish_log
    fi
  done
}

main() {
  DIR="$M2S_PANEL_UPDATE_DIR"; STAGE="$M2S_PANEL_UPDATE_STAGE"
  # shellcheck disable=SC2064   # katalog roboczy znany teraz
  trap "rm -rf -- '$STAGE'" EXIT
  cd "$DIR" || exit 1
  [ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
  # shellcheck source=host/lib-safe-io.sh
  . "$STAGE/lib-safe-io.sh"   # z kopii: M2S_SAFE_IO_PY wskazuje pomocnika w katalogu roboczym
  m2s_require_safe_layout
  command -v python3 >/dev/null || { echo "Brak python3 - zlecenie pominięte" >&2; exit 1; }
  LOGDIR="$DIR/logs"
  LOGFILE="$LOGDIR/panel-update.log"
  [ "${1:-}" = --finish ] && finish_mode

  m2s_bridge_exists "$REQUEST" || { echo "Brak zlecenia $REQUEST"; exit 0; }
  local raw line
  raw="$(m2s_bridge_read "$REQUEST" 1024 || true)"
  m2s_bridge_rm "$REQUEST"   # zlecenie wykonuje się raz, także po błędzie
  m2s_root_only_dir "$LOGDIR" || { echo "katalog $LOGDIR nie należy wyłącznie do roota" >&2; exit 1; }
  REQ_TARGET=""; REQ_REQUESTED=0
  local action="" seen=""
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    [[ "$line" =~ ^([a-z_]{1,32})=([A-Za-z0-9._-]{0,40})$ ]] || refuse "niedozwolony wiersz zlecenia"
    case " $seen " in *" ${BASH_REMATCH[1]} "*) refuse "powtórzony klucz zlecenia" ;; esac
    seen+=" ${BASH_REMATCH[1]}"
    case "${BASH_REMATCH[1]}" in
      action) action="${BASH_REMATCH[2]}" ;;
      target) REQ_TARGET="${BASH_REMATCH[2]}" ;;
      requested) REQ_REQUESTED="${BASH_REMATCH[2]}" ;;
      *) refuse "nieznany klucz zlecenia" ;;
    esac
  done <<< "$raw"
  m2s_panel_update_enabled || refuse "aktualizacja z panelu jest wyłączona na tym hoście (włączenie: M2S_PANEL_UPDATE=1 w .env, potem sudo ./host/install-backup-timer.sh --refresh)"
  [ "$action" = update ] || refuse "nieznane zlecenie"
  [[ "$REQ_TARGET" =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$ ]] || refuse "niepoprawny numer wersji w zleceniu"
  [[ "$REQ_REQUESTED" =~ ^[0-9]{1,12}$ ]] || { REQ_REQUESTED=0; refuse "niepoprawny czas zlecenia"; }
  # Zlecenie sprzed godziny (np. host był wyłączony) jest nieważne - panel pokaże błąd zamiast niespodzianki.
  local age=$(( $(date +%s) - REQ_REQUESTED ))
  [ "$age" -le 3600 ] || refuse "zlecenie przeterminowane - zleć ponownie w panelu"
  [ "$age" -ge -300 ] || refuse "czas zlecenia z przyszłości - sprawdź zegar hosta"
  # Najwyżej jedna próba na M2S_PANEL_UPDATE_GAP_MIN minut, liczona przez hosta (także po nieudanej).
  local gap="${M2S_PANEL_UPDATE_GAP_MIN:-15}"
  [[ "$gap" =~ ^[0-9]{1,4}$ ]] || gap=15
  if [ -f "$LOGDIR/panel-update.last" ] && [ -n "$(find "$LOGDIR/panel-update.last" -mmin "-$gap" 2>/dev/null)" ]; then
    refuse "aktualizację z panelu można zlecić najwyżej raz na $gap minut - spróbuj później"
  fi
  m2s_host_lock 2>/dev/null || refuse "trwa inna praca na hoście (kopia zapasowa, odtworzenie albo aktualizacja) - zleć ponownie za kilka minut"
  : | m2s_root_write "$LOGDIR/panel-update.last" 600
  rm -f -- "$LOGDIR/panel-update.refused"

  # Dziennik roota: nowy dla każdej próby (poprzedni jako .1).
  [ ! -f "$LOGFILE" ] || mv -f -- "$LOGFILE" "$LOGFILE.1"
  : > "$LOGFILE"
  P_STATE=running; P_TO="$REQ_TARGET"; P_REQUESTED="$REQ_REQUESTED"; P_STARTED="$(date +%s)"; P_FINISHED=0
  P_FROM="$(m2s_env_get M2S_VERSION 2>/dev/null || true)"; P_PHASE="przygotowanie"; P_MESSAGE=""; P_BACKUP=""
  save_state
  publish
  echo "Aktualizacja z panelu: $(version_or "$P_FROM" nieznana) -> $REQ_TARGET ($(date -Is))" >> "$LOGFILE"

  # Pliki projektu z prawami jak po git clone (jednostka systemd ma UMask=0077: mosquitto/ musiałby
  # być nieczytelny dla brokera); update.sh dostaje wszystko na wejściu, nic nie trafia do terminala.
  umask 022
  local pid rc=0
  "$DIR/host/update.sh" --yes --expect="$REQ_TARGET" < /dev/null >> "$LOGFILE" 2>&1 &
  pid=$!
  # Zatrzymanie jednostki: sygnał do update.sh, który wycofuje zmiany (KillMode=mixed daje mu na to czas).
  # shellcheck disable=SC2064
  trap "kill -TERM $pid 2>/dev/null" TERM INT
  watch_update "$pid"
  wait "$pid"; rc=$?
  while kill -0 "$pid" 2>/dev/null; do wait "$pid"; rc=$?; done   # wait przerwany sygnałem
  trap - TERM INT

  local text reason="" from
  text="$(tr -d '\000' < "$LOGFILE")"
  P_BACKUP="$(grep -aoE 'm2s-backup-[0-9]{8}-[0-9]{6}\.tar\.gz' <<<"$text" | tail -1 || true)"
  from="$(grep -a '^Zainstalowana:' <<<"$text" | head -1 | sed 's/^Zainstalowana:[[:space:]]*//')"
  P_FROM="$(version_or "$from" "$(version_or "$P_FROM" nieznana)")"
  reason="$(grep -a '^BŁĄD: ' <<<"$text" | tail -1 | sed 's/^BŁĄD: //')"
  if [ "$rc" -eq 0 ]; then
    finish_attempt ok "Zaktualizowano do $REQ_TARGET"
  elif grep -aq 'przywracam poprzedni stan' <<<"$text"; then
    if [ -z "$reason" ]; then   # przyczyna: ostatni zwykły wiersz przed nagłówkiem wycofania
      reason="$(sed -n '/przywracam poprzedni stan/q;p' <<<"$text" | grep -avE '^(== |$|Obserwuję)' | tail -1)"
    fi
    finish_attempt rolled_back "${reason:-nieznana przyczyna} - przywrócono wersję $P_FROM"
  else
    reason="${reason:-błąd (kod $rc)}"
    [[ "$reason" == *"nic nie zostało zmienione"* ]] || reason+=" - nic nie zostało zmienione"
    finish_attempt error "$reason"
  fi
  [ "$rc" -eq 0 ]
}

if [ -z "${M2S_PANEL_UPDATE_STAGE:-}" ]; then stage_and_exec "$@"; fi
# Całość w funkcjach, wywołanie i wyjście w jednej linii (jak w host/update.sh).
main "$@"; exit

#!/bin/bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Aktualizacja bramki do wybranego wydania. Co miesiąc przez m2s-auto-update.timer,
# z panelu WWW tylko przez host/panel-update.sh, po kliknięciu „Aktualizuj” i przy M2S_PANEL_UPDATE=1.
#
# Użycie (w katalogu projektu):
#   sudo ./host/update.sh [--check] [--yes] [--without-backup|--skip-backup] [wersja]
#     --auto     z harmonogramu, tylko nowsze wydanie z kopią, bez dodatkowych argumentów
#     --check    tylko pokaż wersję zainstalowaną i najnowsze wydanie, niczego nie zmieniaj
#     --yes      nie pytaj o potwierdzenie
#     --skip-backup  pomiń kopię stanu i trwałe archiwum projektu, zachowaj automatyczne wycofanie
#     --without-backup  aktualizuj, mimo że kopia stanu się nie udała (np. treść łącznika blokuje kopię,
#                a aktualizacja zawiera poprawki bezpieczeństwa); kopia plików projektu i tak powstaje
#     wersja     np. 0.3.0 albo v0.3.0; domyślnie najnowsze wydanie z GitHuba
#     --expect=X.Y.Z  tryb zlecenia z panelu: tylko do najnowszego wydania, tylko gdy jest nim X.Y.Z i jest
#                nowsze od zainstalowanego wydania; bez wersji w argumencie i bez opcji pomijania kopii
#
# Kolejność: kontrole wstępne (w tym pobranie obrazów nowej wersji) -> kopia zapasowa stanu
# i dotychczasowych plików projektu do OSOBNEGO katalogu -> nowe pliki projektu -> M2S_VERSION
# w .env -> `docker compose pull bridge supla` i `up -d` -> sprawdzenie, że usługi działają
# stabilnie, a łącznik zgłasza nową wersję. Gdy coś zawiedzie po rozpoczęciu zmian, skrypt
# przywraca poprzednie pliki, .env i obrazy i uruchamia usługi ponownie.
#
# Nie są zmieniane: .env (poza linią M2S_VERSION i dopisaniem brakującej COMPOSE_PROFILES), data/, config/
# (katalog łącznika: git i tar jako root nigdy w nim nie piszą), katalogi kopii oraz obrazy obcych usług
# (otbr, matter-server, mqtt).
#
# Zmienne:
#   M2S_UPDATE_BACKUP_DIR  katalog kopii sprzed aktualizacji (domyślnie ./backups-update) - celowo
#                          inny niż ./backups, żeby rotacja codziennych kopii ich nie usunęła
#   M2S_UPDATE_KEEP        ile kopii sprzed aktualizacji zostawić (domyślnie 5)
#   M2S_UPDATE_WAIT        ile sekund obserwować usługi po starcie (domyślnie 45)
set -euo pipefail

REPO="enclude/matter2supla-linux-device"
API_URL="https://api.github.com/repos/$REPO/releases/latest"
REPO_URL="https://github.com/$REPO.git"   # zlecenie z panelu: tagi tylko stąd, nie z remote w .git/config
ROLLBACK_TAG="przed-aktualizacja"
OWN_SERVICES=(bridge supla)   # tylko obrazy tego projektu są pobierane i podmieniane
UNKNOWN="nieznana"

DIR="$(cd "$(dirname "$0")/.." && pwd)"
TMP=""
CHANGED=0          # 1 od chwili rozpoczęcia zmian do pomyślnego końca - wtedy wyjście = wycofanie
MODE=""            # git | tar
PREV_REF=""
WATCHED=()
STATE_BACKUP=""
PROJECT_BACKUP=""
UPDATE_DIR=""
CURRENT="$UNKNOWN"
TARGET=""
declare -A OLD_ID=() OLD_REF=()

die() { echo "BŁĄD: $*" >&2; exit 1; }

usage() { sed -n '5,17p' "$0" | sed 's/^# \{0,1\}//'; }

fetch() {   # fetch <adres> [plik]; bez pliku wynik trafia na standardowe wyjście
  if command -v curl >/dev/null; then
    curl -fsSL --retry 2 --connect-timeout 15 --max-time 300 -H "User-Agent: matter2supla" -o "${2:--}" "$1"
  elif command -v wget >/dev/null; then
    wget -q -T 30 -U matter2supla -O "${2:--}" "$1"
  else
    die "potrzebny jest curl albo wget"
  fi
}

latest_release() {   # numer najnowszego wydania (bez „v”) albo błąd
  local json tag
  json="$(fetch "$API_URL" 2>/dev/null)" || return 1
  tag="$(printf '%s' "$json" | grep -o '"tag_name"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed 's/.*"\([^"]*\)"$/\1/')"
  [[ "$tag" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
  echo "${tag#v}"
}

is_number() { [[ "$1" =~ ^[0-9]+(\.[0-9]+)*$ ]]; }
newer() {   # newer A B: czy A jest nowsze niż B (obie liczbowe)
  is_number "$1" && is_number "$2" && [ "$1" != "$2" ] \
    && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]
}

container() { docker compose ps -a -q "$1" 2>/dev/null | head -1; }

build_version() {   # wersja wbudowana w obraz działającego kontenera; stare obrazy jej nie mają
  local id value
  id="$(container "$1")"
  [ -n "$id" ] || { echo "$UNKNOWN"; return; }
  # Z kontenera, na terminal roota: tylko znaki wersji (bez sekwencji sterujących terminala).
  value="$(docker exec "$id" printenv M2S_BUILD_VERSION 2>/dev/null | LC_ALL=C tr -cd 'A-Za-z0-9._+-' | head -c 64 || true)"
  echo "${value:-$UNKNOWN}"
}

g() {   # git w katalogu projektu jako root; repozytorium należy do roota (m2s_require_safe_layout), a i tak
  # bez poleceń z konfiguracji repozytorium (haki, fsmonitor, sshCommand, pager, edytor)
  git -c safe.directory="$DIR" -c core.fsmonitor= -c core.hooksPath=/dev/null -c core.sshCommand=ssh \
    -c core.pager=cat -c core.editor=false -c core.askPass= -c protocol.ext.allow=never -c protocol.file.allow=never \
    -C "$DIR" "$@"
}

g_checkout() {   # g_checkout <ref>: przejście na wersję bez zapisu roota w config/ (katalog łącznika)
  # Starsze wydania miały w config/ pliki z repozytorium: git zapisywałby je i usuwał jako root w katalogu,
  # w którym łącznik może podmieniać dowiązania. Na czas przejścia config/ jest odsuwany (rename w katalogu
  # roota), a to, co git w nim utworzy, jest usuwane.
  local aside="" rc=0
  if [ -e "$DIR/config" ] || [ -L "$DIR/config" ]; then
    if ! aside="$(mktemp -d "$DIR/.m2s-config-aside.XXXXXX")" || ! mv -T -- "$DIR/config" "$aside/config"; then
      echo "BŁĄD: nie można odsunąć config/ na czas zmiany wersji" >&2; return 1
    fi
  fi
  g checkout --quiet --force --detach "$1" || rc=$?
  # config/ utworzony teraz przez git należy do roota - łącznik nie mógł w nim nic zmienić ani podłożyć
  if [ -d "$DIR/config" ] && [ ! -L "$DIR/config" ] && [ "$(stat -c %u "$DIR/config")" = "$EUID" ]; then rm -rf -- "$DIR/config"; fi
  if [ -n "$aside" ]; then mv -T -- "$aside/config" "$DIR/config" && rmdir -- "$aside"; fi
  return "$rc"
}

apply_tree() {   # nakłada drzewo plików na katalog projektu (bez config/); istniejące katalogi bez zmian
  tar -C "$1" --exclude=./config -cf - . | tar -C "$DIR" -xpf - --no-overwrite-dir
}

set_env_version() {   # dopisuje albo podmienia linię M2S_VERSION, reszty .env nie rusza
  if grep -q '^M2S_VERSION=' .env; then
    sed -i "s|^M2S_VERSION=.*|M2S_VERSION=$1|" .env
  else
    [ -z "$(tail -c1 .env)" ] || echo >> .env
    echo "M2S_VERSION=$1" >> .env
  fi
}

snapshot() {   # „usługa stan czas-startu liczba-restartów” dla obserwowanych usług
  local service id
  for service in "${WATCHED[@]}"; do
    id="$(container "$service")"
    if [ -z "$id" ]; then
      echo "$service brak"
    else
      echo "$service $(docker inspect -f '{{.State.Status}} {{.State.StartedAt}} {{.RestartCount}}' "$id" 2>/dev/null || echo brak)"
    fi
  done
}

verify() {   # usługi działają bez restartów przez M2S_UPDATE_WAIT sekund, a obrazy zgłaszają wersję docelową
  local wait="${M2S_UPDATE_WAIT:-45}" base now service version elapsed=0
  [[ "$wait" =~ ^[0-9]{1,9}$ ]] || { echo "Nieprawidłowa liczba sekund M2S_UPDATE_WAIT" >&2; return 1; }
  wait=$((10#$wait))
  sleep 10
  base="$(snapshot)"
  if grep -qv ' running ' <<<"$base"; then
    echo "Nie wszystkie usługi działają:" >&2; echo "$base" >&2; return 1
  fi
  m2s_update_progress 6 10 "Obserwuję usługi przez ${wait} s"
  while [ "$elapsed" -lt "$wait" ]; do
    local interval=5
    if ((wait - elapsed < interval)); then interval=$((wait - elapsed)); fi
    sleep "$interval"
    elapsed=$((elapsed + interval))
    now="$(snapshot)"
    if [ "$now" != "$base" ]; then
      echo; echo "Usługa zatrzymała się albo uruchomiła ponownie:" >&2; echo "$now" >&2; return 1
    fi
    m2s_update_progress 6 "$((10 + 70 * elapsed / wait))" "Usługi bez restartów ($elapsed/$wait s)"
  done
  m2s_update_progress 6 85 "Sprawdzam wersje usług"
  for service in "${OWN_SERVICES[@]}"; do
    version="$(build_version "$service")"
    if [ "$version" != "$TARGET" ]; then
      echo "Usługa $service zgłasza wersję „$version” zamiast „$TARGET”." >&2; return 1
    fi
  done
}

rollback() {
  set +e
  echo >&2
  echo "== Aktualizacja nie powiodła się - przywracam poprzedni stan" >&2
  cd "$DIR" || return
  if [ "$MODE" = git ] && [ -n "$PREV_REF" ]; then
    g_checkout "$PREV_REF" && echo "Pliki projektu: przywrócone ($PREV_REF)." >&2
  elif [ "$MODE" = tar ] && [ -f "$TMP/project.tar.gz" ]; then
    tar -C "$DIR" -xzpf "$TMP/project.tar.gz" --no-overwrite-dir && echo "Pliki projektu: przywrócone z archiwum." >&2
  fi
  if [ -f "$TMP/env.before" ]; then
    cat "$TMP/env.before" > .env && echo "Plik .env: przywrócony." >&2
  fi
  local service
  for service in "${!OLD_ID[@]}"; do
    # Poprzedni obraz wraca pod nazwę, z której korzystała dotychczasowa konfiguracja.
    docker tag "${OLD_ID[$service]}" "${OLD_REF[$service]}" && echo "Obraz $service: przywrócony." >&2
  done
  if docker compose up -d --no-build >/dev/null 2>&1; then
    echo "Usługi uruchomione ponownie w poprzedniej wersji." >&2
  else
    echo "UWAGA: nie udało się uruchomić usług - sprawdź: docker compose ps, docker compose logs" >&2
  fi
  echo >&2
  echo "Kopia stanu sprzed aktualizacji:  ${STATE_BACKUP:-brak}" >&2
  echo "Archiwum plików projektu:         ${PROJECT_BACKUP:-brak}" >&2
  echo "Dane (data/, config/) nie były zmieniane; kopię stanu odtwarza w razie potrzeby host/restore.sh." >&2
}

on_exit() {
  local code=$?
  trap - EXIT INT TERM
  if [ "$CHANGED" = 1 ]; then
    rollback
    [ "$code" -ne 0 ] || code=1
  fi
  [ -z "$TMP" ] || rm -rf "$TMP"
  exit "$code"
}

archive_project() {
  # Bez config/: to katalog łącznika (pliki z repozytorium w nim nakłada apply_config).
  local -a exclude=(./data ./backups ./backups-update ./backups-upload ./logs ./.git ./rcp-build './pre-restore-*'
                    './pre-import-*' './failed-import-*' './.m2s-*' ./.env ./config)
  case "$UPDATE_DIR/" in "$DIR"/*) exclude+=("./${UPDATE_DIR#"$DIR"/}") ;; esac
  ( umask 077
    tar --numeric-owner -czpf "$TMP/project.tar.gz" -C "$DIR" --anchored "${exclude[@]/#/--exclude=}" . )
  m2s_update_progress 3 85 "Sprawdzam archiwum projektu do wycofania aktualizacji"
  tar -tzf "$TMP/project.tar.gz" >/dev/null
}

backup_before_update() {
  local keep="$1" without_backup="$2" stamp
  stamp="$(date +%Y%m%d-%H%M%S)"
  m2s_update_progress 3 0 "Kopia zapasowa do $UPDATE_DIR"
  if M2S_UPDATE_PROGRESS=1 M2S_BACKUP_DIR="$UPDATE_DIR" M2S_BACKUP_KEEP="$keep" "$DIR/host/backup.sh"; then
    STATE_BACKUP="$(ls -1t "$UPDATE_DIR"/m2s-backup-*.tar.gz 2>/dev/null | head -1 || true)"
  fi
  if [ ! -f "$STATE_BACKUP" ]; then
    # Treść łącznika (uid 1000) nie może na stałe zablokować aktualizacji, także z poprawkami bezpieczeństwa:
    # bez kopii stanu aktualizacja idzie dalej tylko na jawne życzenie. Kod i obrazy i tak da się wycofać.
    [ "$without_backup" = 1 ] || die "kopia stanu nie powstała (komunikat wyżej) - nic nie zostało zmienione. Napraw przyczynę
albo, jeśli aktualizacja jest pilna, uruchom ponownie z --without-backup (dane data/ i config/ nie są przez nią zmieniane)."
    echo "UWAGA: AKTUALIZACJA BEZ KOPII STANU (--without-backup). Ostatnie kopie: $DIR/backups/." >&2
    STATE_BACKUP="(brak - --without-backup)"
  fi
  m2s_update_progress 3 75 "Kopia zapasowa - pakuję pliki projektu"
  archive_project
  PROJECT_BACKUP="$UPDATE_DIR/m2s-project-$stamp.tar.gz"
  m2s_update_progress 3 90 "Kopia zapasowa - zapisuję archiwum projektu"
  local keep_tmp
  if m2s_backup_dir "$UPDATE_DIR"; then
    keep_tmp="$(mktemp "$UPDATE_DIR/.m2s-tmp.XXXXXX")"
    cp -- "$TMP/project.tar.gz" "$keep_tmp" && mv -fT -- "$keep_tmp" "$PROJECT_BACKUP"
    ls -1t "$UPDATE_DIR"/m2s-project-*.tar.gz | tail -n +"$((keep + 1))" | while IFS= read -r old; do
      if [[ "${old##*/}" =~ ^m2s-project-[0-9]{8}-[0-9]{6}\.tar\.gz$ ]]; then rm -f -- "$old"; fi
    done
  else
    PROJECT_BACKUP="$TMP/project.tar.gz (tylko na czas aktualizacji - $UPDATE_DIR nie należy do roota)"
  fi
  echo "Pliki projektu: $PROJECT_BACKUP"
}

main() {
  local auto=0 check=0 yes=0 without_backup=0 skip_backup=0 wanted="" expect="" arg
  for arg in "$@"; do
    case "$arg" in
      --auto) [ "$#" = 1 ] || die "--auto nie przyjmuje dodatkowych argumentów"
              auto=1; yes=1 ;;
      --check) check=1 ;;
      --expect=*) expect="${arg#--expect=}"
                  [[ "$expect" =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$ ]] || die "--expect: wersja ma mieć postać X.Y.Z" ;;
      --yes|-y) yes=1 ;;
      --without-backup) without_backup=1 ;;
      --skip-backup) skip_backup=1 ;;
      -h|--help) usage; exit 0 ;;
      -*) echo "Nieznana opcja: $arg" >&2; usage >&2; exit 1 ;;
      *) [ -z "$wanted" ] || die "podaj najwyżej jedną wersję"; wanted="$arg" ;;
    esac
  done
  if [ "$skip_backup" = 1 ] && [ "$without_backup" = 1 ]; then
    die "wybierz albo --skip-backup, albo --without-backup"
  fi
  if [ -n "$expect" ] && { [ -n "$wanted" ] || [ "$skip_backup" = 1 ] || [ "$without_backup" = 1 ] || [ "$check" = 1 ]; }; then
    die "--expect nie łączy się z wersją w argumencie, --skip-backup, --without-backup ani --check"
  fi
  [ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
  # shellcheck source=host/lib-safe-io.sh
  . "$DIR/host/lib-safe-io.sh"
  # Repozytorium i skrypty zwykłego użytkownika nie są aktualizowane jako root - najpierw naprawa układu.
  m2s_require_safe_layout
  # Nie w trakcie kopii, odtworzenia ani drugiej aktualizacji (zlecenie z panelu ma już blokadę - dziedziczy ją).
  if [ "$check" != 1 ] && ! m2s_host_lock; then
    if [ "$auto" = 1 ]; then echo "Host zajęty - pomijam autoaktualizację."; exit 0; fi
    die "inna praca na hoście trwa - nic nie zostało zmienione"
  fi
  if [ "$auto" = 1 ]; then
    m2s_auto_update_enabled || { echo "Autoaktualizacja wyłączona na hoście."; exit 0; }
    # Tylko kod 3 oznacza brak wpisu. Przy błędzie odczytu nie rozpoczynaj aktualizacji.
    if m2s_bridge_exists "$DIR/config/auto-update.disabled"; then
      echo "Autoaktualizacja wyłączona w panelu."
      exit 0
    else
      [ "$?" = 3 ] || die "nie można sprawdzić ustawienia autoaktualizacji"
    fi
  fi
  command -v docker >/dev/null && docker compose version >/dev/null 2>&1 || die "brak Dockera z wtyczką compose"

  UPDATE_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")"
  local keep="${M2S_UPDATE_KEEP:-5}"
  [[ "$keep" =~ ^[1-9][0-9]*$ ]] || die "M2S_UPDATE_KEEP musi być liczbą dodatnią"
  cd "$DIR"
  [ -f docker-compose.yml ] || die "w $DIR nie ma docker-compose.yml"
  trap on_exit EXIT
  trap 'exit 130' INT TERM

  if [ "$check" = 1 ]; then echo "== Wersje"; else m2s_update_progress 1 0 "Sprawdzam wersje"; fi
  CURRENT="$(build_version bridge)"
  if [ "$auto" = 1 ] && ! [[ "$CURRENT" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Nie rozpoznano zainstalowanego wydania - pomijam autoaktualizację."
    exit 0
  fi
  local latest=""
  if [ -n "$wanted" ]; then
    TARGET="${wanted#v}"
    [[ "$TARGET" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "wersja ma mieć postać X.Y.Z (np. 0.3.0), jest: $wanted"
  fi
  if [ -z "$TARGET" ] || [ "$check" = 1 ]; then
    latest="$(latest_release)" || latest=""
  fi
  echo "Zainstalowana:      $CURRENT"
  if [ "$check" = 1 ]; then
    echo "Najnowsze wydanie:  ${latest:-nie udało się odczytać (brak sieci, brak wydań albo limit zapytań GitHuba)}"
    if [ -n "$latest" ] && [ "$latest" = "$CURRENT" ]; then
      echo "Zainstalowana wersja jest aktualna."
    elif [ -n "$latest" ] && { newer "$latest" "$CURRENT" || ! is_number "$CURRENT"; }; then
      echo "Aktualizacja: sudo ./host/update.sh"
    fi
    exit 0
  fi
  if [ -z "$TARGET" ]; then
    [ -n "$latest" ] || die "nie udało się odczytać najnowszego wydania z GitHuba - podaj wersję jako argument"
    TARGET="$latest"
  fi
  echo "Docelowa:           $TARGET"
  if [ -n "$expect" ]; then
    # Zlecenie z panelu (łącznik nie jest zaufany): wyłącznie najnowsze wydanie, które potwierdził użytkownik,
    # i wyłącznie w górę - bez cofania, bez ponownej instalacji tej samej wersji, bez instalacji spoza wydań.
    [ "$TARGET" = "$expect" ] || die "najnowsze wydanie to $TARGET, a panel zlecił $expect - odśwież panel i zleć ponownie"
    is_number "$CURRENT" || die "zainstalowana wersja ($CURRENT) nie jest wydaniem - pierwszą aktualizację zrób na hoście: sudo ./host/update.sh"
    newer "$TARGET" "$CURRENT" || die "wersja $TARGET nie jest nowsza od zainstalowanej ($CURRENT) - nic do zrobienia"
  fi
  if [ "$CURRENT" = "$TARGET" ]; then
    echo "Ta wersja jest już zainstalowana - nic do zrobienia."
    exit 0
  fi
  if newer "$CURRENT" "$TARGET"; then
    # Bez wskazanej wersji skrypt tylko podnosi wersję; cofnięcie wymaga jawnego argumentu.
    if [ -z "$wanted" ]; then
      echo "Zainstalowana wersja jest nowsza niż najnowsze wydanie - nic do zrobienia (starszą wersję podaj jako argument)."
      exit 0
    fi
    echo "UWAGA: wersja docelowa jest STARSZA od zainstalowanej."
  fi

  if [ "$skip_backup" = 1 ]; then
    echo "UWAGA: --skip-backup pomija kopię danych i konfiguracji oraz trwałe archiwum projektu." >&2
  fi
  if [ "$yes" != 1 ]; then
    [ -t 0 ] || die "brak potwierdzenia - uruchom w terminalu albo dodaj --yes"
    local answer
    read -r -p "Zaktualizować $CURRENT -> $TARGET? Usługi bridge i supla zostaną na chwilę zatrzymane. [t/N] " answer
    case "$answer" in t|T|tak|TAK|y|Y) ;; *) echo "Przerwano - nic nie zostało zmienione."; exit 0 ;; esac
  fi

  m2s_update_progress 2 0 "Kontrole wstępne (jeszcze bez zmian)"
  [ -f .env ] || die "brak pliku .env - to nie wygląda na zainstalowaną bramkę (patrz host/install.sh)"
  TMP="$(mktemp -d)"
  if [ -e .git ]; then
    MODE=git
    command -v git >/dev/null || die "katalog projektu jest repozytorium git, a polecenia git nie ma"
    # config/ należy do łącznika - jego zmiany nie blokują aktualizacji (i nie są nadpisywane)
    if [ -n "$(g status --porcelain --untracked-files=no -- . ':(exclude)config')" ]; then
      g status --short --untracked-files=no -- . ':(exclude)config' >&2
      die "w katalogu projektu są lokalne zmiany (lista wyżej). Zatwierdź je albo wycofaj (git stash) i uruchom skrypt ponownie."
    fi
    PREV_REF="$(g symbolic-ref -q --short HEAD || g rev-parse HEAD)"
    if [ -n "$expect" ] || [ "$auto" = 1 ]; then
      g fetch --quiet --tags "$REPO_URL" || die "git fetch z $REPO_URL nie powiódł się"
    else
      g fetch --quiet --tags || die "git fetch nie powiódł się"
    fi
    g rev-parse -q --verify "refs/tags/v$TARGET^{commit}" >/dev/null || die "w repozytorium nie ma tagu v$TARGET"
    echo "Pliki projektu: repozytorium git (teraz: $PREV_REF), przejście na tag v$TARGET."
  else
    MODE=tar
    mkdir "$TMP/new"
    fetch "https://github.com/$REPO/archive/refs/tags/v$TARGET.tar.gz" "$TMP/source.tar.gz" \
      || die "nie udało się pobrać plików wersji $TARGET (czy takie wydanie istnieje?)"
    tar -xzf "$TMP/source.tar.gz" -C "$TMP/new" --strip-components=1 --no-same-owner
    [ -f "$TMP/new/docker-compose.yml" ] || die "pobrane archiwum nie zawiera projektu"
    # Nic z listy rzeczy nietykalnych nie może przyjść z archiwum, nawet gdyby się w nim znalazło.
    rm -rf "$TMP/new/.env" "$TMP/new/data" "$TMP/new/backups" "$TMP/new/backups-update" \
      "$TMP/new/config/devices.yaml" "$TMP/new/config/supla"
    chown -R -h 0:0 "$TMP/new"
    chmod -R go-w "$TMP/new"
    echo "Pliki projektu: pobrane archiwum wydania v$TARGET (katalog nie jest repozytorium git)."
  fi

  local service id ref repo
  local -a running=()
  mapfile -t running < <(docker compose ps --services --status running 2>/dev/null || true)
  WATCHED=("${OWN_SERVICES[@]}")
  for service in "${running[@]}"; do
    [[ " ${WATCHED[*]} " == *" $service "* ]] || WATCHED+=("$service")
  done
  for service in "${OWN_SERVICES[@]}"; do
    id="$(container "$service")"
    [ -n "$id" ] || continue
    OLD_ID[$service]="$(docker inspect -f '{{.Image}}' "$id")"
    OLD_REF[$service]="$(docker inspect -f '{{.Config.Image}}' "$id")"
  done
  # Obrazy nowej wersji pobieramy zawczasu: jeśli nie są opublikowane, kończymy bez żadnych zmian.
  m2s_update_progress 2 50 "Pobieram obrazy wersji $TARGET"
  M2S_VERSION="$TARGET" docker compose pull --quiet "${OWN_SERVICES[@]}" \
    || die "nie udało się pobrać obrazów wersji $TARGET - nic nie zostało zmienione"

  if [ "$skip_backup" = 1 ]; then
    STATE_BACKUP="pominięto (--skip-backup)"
    PROJECT_BACKUP="pominięto (--skip-backup)"
    m2s_update_progress 3 0 "Pomijam kopię zapasową (--skip-backup)"
    # Git wycofuje kod przez checkout. Poza repozytorium trzeba zachować go do końca próby.
    if [ "$MODE" = tar ]; then
      m2s_update_progress 3 75 "Przygotowuję tymczasowe pliki do wycofania aktualizacji"
      archive_project
    fi
  else
    backup_before_update "$keep" "$without_backup"
  fi
  ( umask 077; cat .env > "$TMP/env.before" )
  for service in "${!OLD_ID[@]}"; do
    # Stały tag na poprzednim obrazie: nie zniknie przy sprzątaniu obrazów i da się do niego wrócić.
    ref="${OLD_REF[$service]}"; repo="${ref%%@*}"
    case "${repo##*/}" in *:*) repo="${repo%:*}" ;; esac
    docker tag "${OLD_ID[$service]}" "$repo:$ROLLBACK_TAG"
    echo "Poprzedni obraz $service: $repo:$ROLLBACK_TAG"
  done

  m2s_update_progress 3 100 "Przygotowano pliki do wycofania aktualizacji"
  CHANGED=1
  m2s_update_progress 4 0 "Pliki projektu w wersji $TARGET"
  if [ "$MODE" = git ]; then
    g_checkout "v$TARGET"
    # Na pewno ten commit, na który wskazuje tag (a nie np. gałąź o tej samej nazwie).
    [ "$(g rev-parse HEAD)" = "$(g rev-parse "refs/tags/v$TARGET^{commit}")" ] || die "po zmianie wersji HEAD nie wskazuje tagu v$TARGET"
  else
    apply_tree "$TMP/new"
  fi
  # Nowe pliki w układzie, który przyjmą skrypty roota (kontrolą z nowej wersji: zna jej pliki compose).
  m2s_update_progress 4 70 "Sprawdzam układ katalogu projektu"
  local problems
  problems="$( . "$DIR/host/lib-safe-io.sh" && m2s_layout_problems "$DIR" )" || problems="TREE kontrola układu nie zadziałała"
  [ -z "$problems" ] || { printf '%s\n' "$problems" >&2; die "pliki nowej wersji mają niebezpieczny układ (lista wyżej)"; }
  echo "Gotowe."

  m2s_update_progress 5 0 "Przygotowuję konfigurację usług"
  # Katalogi historii energii i sieci Zigbee łącznika: gdy ich brak, Docker utworzyłby je jako root.
  mkdir -p data/bridge data/zigbee && chown -h 1000:1000 data/bridge data/zigbee
  set_env_version "$TARGET"
  # Od wersji z pudełkami radiowymi otbr jest w profilu usb-thread: dotychczasowe instalacje z donglem
  # dostają COMPOSE_PROFILES=usb-thread w .env (wycofanie przywraca .env sprzed aktualizacji).
  if [ -f host/lib-thread-mode.sh ]; then
    # shellcheck source=host/lib-thread-mode.sh
    . host/lib-thread-mode.sh
    ensure_thread_profile >/dev/null
  fi
  m2s_update_progress 5 30 "Sprawdzam obrazy kontenerów"
  docker compose pull --quiet "${OWN_SERVICES[@]}"
  m2s_update_progress 5 60 "Uruchamiam usługi"
  docker compose up -d --no-build

  m2s_update_progress 6 0 "Czekam na uruchomienie usług"
  verify
  CHANGED=0
  # Zadania nowej wersji na hoście (np. nowe jednostki systemd). Plik pochodzi już z nowej wersji;
  # błąd nie wycofuje aktualizacji, tylko jest zgłaszany.
  m2s_update_progress 6 95 "Odświeżam zadania na hoście"
  if [ -f host/post-update.sh ]; then
    bash host/post-update.sh || echo "UWAGA: host/post-update.sh zakończył się błędem - uruchom go ręcznie: sudo ./host/post-update.sh" >&2
  fi

  echo
  m2s_update_progress 6 100 "Aktualizacja zakończona."
  echo "  Wersja przed:            $CURRENT"
  echo "  Wersja po:               $(build_version bridge)"
  echo "  Kopia stanu:             $STATE_BACKUP"
  echo "  Poprzednie pliki:        $PROJECT_BACKUP"
  echo "  Poprzednie obrazy:       tag :$ROLLBACK_TAG"
  echo "Obrazy otbr, matter-server i mqtt nie były aktualizowane (osobno, po kopii: docs/instrukcja/aktualizacje.md)."
}

# Całość jest w funkcjach, a wywołanie i wyjście w jednej linii: skrypt podmienia własny plik
# w trakcie działania, a bash czyta plik przyrostowo.
main "$@"; exit

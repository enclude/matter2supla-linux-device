#!/bin/bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Odtworzenie instalacji z kopii zapasowej - także na innym urządzeniu.
#
# Na nowym urządzeniu najpierw: Docker, katalog projektu z repozytorium, ./host/setup-host.sh <interfejs>,
# reguła udev dla dongla (host/99-thread-rcp.rules.example) albo pudełko radiowe w sieci. Potem:
#   sudo ./host/restore.sh /ścieżka/m2s-backup-RRRRMMDD-GGMMSS.tar.gz [opcje]
# Po odtworzeniu popraw w .env INFRA_IF i w config/devices.yaml web.host, jeśli nowe urządzenie
# ma inny interfejs lub adres IP, i uruchom: docker compose up -d --build
#
# Opcje:
#   --force          zastąp istniejące dane (bez tego skrypt odmawia, gdy w data/ coś jest)
#   --with-env       przenieś też ustawienia z .env kopii: pokazuje zmiany i pyta (tylko w terminalu);
#                    przyjmowane są wyłącznie znane klucze ze sprawdzonymi wartościami (lista ENV_KEYS)
#   --keep-env       domyślnie: .env tego hosta zostaje, .env z kopii trafia do pre-restore-*/.env.z-kopii
#   --identity-only  odtwórz tylko tożsamość SUPLA (data/supla/guid_auth.yaml) - gdy supla-device
#                    odmawia startu, bo pliku brak; reszta instalacji bez zmian
#   --start          po odtworzeniu uruchom usługi (docker compose up -d)
#   --untrusted-upload  kopia wysłana przez panel WWW (backups-upload/, m2s-upload-*): treść spoza bramki,
#                    bez tej opcji skrypt jej nie przyjmie; z archiwum nie są brane pliki border routera
#                    (data/otbr) poza sprawdzonym datasetem sieci Thread ani urząd certyfikacji panelu
#                    (data/bridge/tls - łącznik utworzy nowy)
#   --no-check       bez znaczenia (zostawione dla zgodności) - kontrola archiwum jest zawsze
#
# .env z kopii nigdy nie jest przenoszony bez --with-env: COMPOSE_FILE, RCP_DEVICE czy profile decydują,
# jakie kontenery i z jakimi urządzeniami uruchamia root, a część każdej kopii pochodzi od łącznika.
#
# Odtwarzana jest kopia pliku w katalogu roboczym dostępnym tylko dla roota (nowy i-węzeł): ona jest
# sprawdzana (host/lib-archive.sh: tylko zwykłe pliki i katalogi w data/, config/ i .env, bez ścieżek
# bezwzględnych i „..”, bez dowiązań, urządzeń i bitów setuid), rozpakowywana do osobnego katalogu,
# sprawdzana ponownie już po rozpakowaniu i dopiero wtedy przenoszona na miejsce. Kto może pisać do
# pliku źródłowego (np. katalog kopii, plik wysłany z panelu), nie zmieni już tego, co rozpakuje root.
# Właściciele i prawa po odtworzeniu nie pochodzą z archiwum: data/ - root 0755, data/otbr - root, pliki
# 0600 i katalogi 0700; config/ i data/{matter,supla,bridge,zigbee} - uid 1000, 0600/0700; .env - root 0600.
# Inne katalogi w data/ z kopii są pomijane.
# Dotychczasowy stan zostaje w katalogu pre-restore-RRRRMMDD-GGMMSS: data/ i config/ są tam przenoszone
# w całości przez rename(2) - bez pakowania i usuwania treści łącznika, której root nie może ufać (katalog
# bez praw, tysiące poziomów, dowiązania). Wszystko, co może się nie udać, dzieje się przed pierwszym
# przeniesieniem; po nim błąd przywraca poprzednie data/, config/ i usługi.
#
# NIE uruchamiaj jednocześnie starej i odtworzonej instalacji: miałyby tę samą tożsamość
# w Matter, Thread i SUPLA.
set -euo pipefail

ARCHIVE_ARG=""; FORCE=0; WITH_ENV=0; IDENTITY_ONLY=0; START=0; UNTRUSTED=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --keep-env) WITH_ENV=0 ;;
    --with-env) WITH_ENV=1 ;;
    --untrusted-upload) UNTRUSTED=1 ;;
    --identity-only) IDENTITY_ONLY=1 ;;
    --start) START=1 ;;
    --no-check) ;;   # dawniej: pomiń kontrolę; teraz kontrola jest zawsze
    -*) echo "Nieznana opcja: $arg" >&2; exit 2 ;;
    *) [ -z "$ARCHIVE_ARG" ] || { echo "Podaj jeden plik kopii" >&2; exit 2; }; ARCHIVE_ARG="$arg" ;;
  esac
done
[ -n "$ARCHIVE_ARG" ] || { echo "Użycie: sudo ./host/restore.sh <kopia.tar.gz> [--force] [--with-env] [--identity-only] [--start]" >&2; exit 2; }
ARCHIVE="$(readlink -f "$ARCHIVE_ARG")"
[ -f "$ARCHIVE" ] || { echo "Brak pliku $ARCHIVE" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-archive.sh
. host/lib-archive.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout
m2s_host_lock || exit 1   # nie w trakcie aktualizacji, kopii ani stanu początkowego
case "$ARCHIVE" in "$DIR"/backups-upload/*) UPLOADED=1 ;; *) UPLOADED=0 ;; esac
[[ "${ARCHIVE##*/}" == m2s-upload-* ]] && UPLOADED=1
if [ "$UPLOADED" = 1 ] && [ "$UNTRUSTED" != 1 ]; then
  echo "To kopia wysłana przez panel WWW (spoza bramki) - odtworzenie jej wymaga --untrusted-upload." >&2
  exit 1
fi
[ "$WITH_ENV" = 1 ] && [ "$UNTRUSTED" = 1 ] && { echo "--with-env nie łączy się z --untrusted-upload." >&2; exit 2; }
[ "$WITH_ENV" != 1 ] || [ -t 0 ] || { echo "--with-env wymaga terminala (pokazuje zmiany i pyta)." >&2; exit 2; }

# Katalog roboczy tylko dla roota (mktemp: 0700), w katalogu projektu - ten sam system plików co data/
# i config/, więc rozpakowane drzewo trafia na miejsce przez rename(2), a nie przez kopiowanie.
STAGE="$(mktemp -d "$DIR/.m2s-restore.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT
COPY="$STAGE/kopia.tar.gz"
# Własna kopia pliku (nowy i-węzeł): sprawdzana i rozpakowywana jest wyłącznie ona. Zmiana oryginału po
# kontroli (np. przez deskryptor otwarty do zapisu przez tego, kto wysłał plik) nic już nie zmienia.
( umask 077; cat -- "$ARCHIVE" > "$COPY" )
m2s_check_archive "$COPY" || { echo "Kopia odrzucona - niczego nie zmieniono." >&2; exit 1; }
STAMP="$(date +%Y%m%d-%H%M%S)"
TREE="$STAGE/drzewo"
mkdir "$TREE"

unpacked_ok() {   # unpacked_ok: rozpakowane drzewo ma tylko zwykłe pliki i katalogi, bez setuid/setgid/sticky
  local bad
  bad="$(find "$TREE" -mindepth 1 \( \( ! -type f ! -type d \) -o -perm /7000 -o \( -type f -links +1 \) \) -print -quit)"
  [ -z "$bad" ] || { echo "Kopia odrzucona po rozpakowaniu ($(m2s_safe_text "${bad#"$TREE"/}")) - niczego nie zmieniono." >&2; return 1; }
  bad="$(find "$TREE" -mindepth 1 -maxdepth 1 ! -name data ! -name config ! -name .env -print -quit)"
  [ -z "$bad" ] || { echo "Kopia odrzucona po rozpakowaniu ($(m2s_safe_text "${bad#"$TREE"/}")) - niczego nie zmieniono." >&2; return 1; }
}

# Klucze .env przyjmowane z kopii (--with-env) i dozwolone wartości. Reszta jest pomijana. Bez M2S_VERSION:
# wersję obrazów wyznaczają pliki projektu na tym hoście (kopia z wcześniejszej wersji wskazałaby stare
# obrazy do nowych plików compose; brakującą linię dopisuje host/install.sh). Bez M2S_HOST_MAINTENANCE:
# zlecenia z panelu do hosta włącza się świadomie na każdym hoście.
declare -A ENV_KEYS=(
  [INFRA_IF]='[A-Za-z0-9_.-]{1,15}'
  [COMPOSE_PROFILES]='(usb-thread)?'
  [COMPOSE_FILE]='docker-compose(\.[a-z0-9-]+)?\.yml(:docker-compose(\.[a-z0-9-]+)?\.yml){0,5}'
  [RCP_DEVICE]='/dev/(thread-rcp|tty(USB|ACM)[0-9]{1,3}|serial/by-id/[A-Za-z0-9._:-]{1,200})'
  [RCP_BAUDRATE]='[0-9]{4,7}'
  [SUPLA_SERVER]='[A-Za-z0-9.-]{0,253}'
  [SUPLA_MAIL]='[A-Za-z0-9._%+@-]{0,254}'
  [M2S_WEB_PASSWORD]='[A-Za-z0-9._~+=@%,:/-]{0,128}'
  [TZ]='[A-Za-z0-9_+/-]{1,64}'
  [M2S_WEB_HOSTS]='[A-Za-z0-9.,-]{0,512}'
  [M2S_WEB_TLS]='[A-Za-z0-9]{0,8}'
  [M2S_CHANNEL_DELETION]='[A-Za-z0-9]{0,8}'
  # Kontroler Matter przeniesiony z bramki ESP (host/import-esp.sh): bez tych wartości założyłby nowy, pusty fabric.
  [MATTER_VENDOR_ID]='[0-9]{1,5}'
  [MATTER_FABRIC_ID]='[0-9]{1,20}'
)
merge_env() {   # merge_env <.env z kopii>: pokazuje zmiany dozwolonych kluczy, pyta i zapisuje .env tego hosta
  local source="$1" line key value current file ok answer
  local -A wanted=()
  while IFS= read -r line || [ -n "$line" ]; do
    [[ "$line" =~ ^([A-Z0-9_]{1,40})=(.*)$ ]] || continue
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    if [ -z "${ENV_KEYS[$key]+x}" ]; then echo "  pomijam klucz spoza listy: $(m2s_safe_text "$key" 40)"; continue; fi
    if ! [[ "$value" =~ ^(${ENV_KEYS[$key]})$ ]]; then echo "  pomijam $key: niedozwolona wartość"; continue; fi
    if [ "$key" = COMPOSE_FILE ]; then
      ok=1
      for file in ${value//:/ }; do [ -f "$file" ] || ok=0; done
      [ "$ok" = 1 ] || { echo "  pomijam COMPOSE_FILE: plik spoza projektu"; continue; }
    fi
    wanted[$key]="$value"
  done < "$source"
  [ "${#wanted[@]}" -gt 0 ] || { echo "W .env z kopii nie ma ustawień do przeniesienia."; return 0; }
  echo "Zmiany w .env tego hosta:"
  for key in "${!wanted[@]}"; do
    # Bez .env (nowy host, sam klon repozytorium) nie ma bieżących wartości - sed nie może przerwać skryptu.
    current="$({ sed -n "s/^$key=//p" .env 2>/dev/null || true; } | head -1)"
    [ "$current" = "${wanted[$key]}" ] && continue
    if [ "$key" = M2S_WEB_PASSWORD ]; then echo "  $key: (zmiana hasła)"; else echo "  $key: '$current' -> '${wanted[$key]}'"; fi
  done
  read -r -p "Zapisać te zmiany w .env? [tak/N] " answer
  [ "$answer" = tak ] || { echo ".env bez zmian."; return 0; }
  local merged; merged="$(cat .env 2>/dev/null || true)"
  for key in "${!wanted[@]}"; do
    if grep -q "^$key=" <<<"$merged"; then
      merged="$(printf '%s\n' "$merged" | awk -v k="$key" -v v="${wanted[$key]}" 'index($0, k "=") == 1 { print k "=" v; next } { print }')"
    else
      merged="$(printf '%s\n%s=%s' "$merged" "$key" "${wanted[$key]}")"
    fi
  done
  printf '%s\n' "$merged" | m2s_root_write .env 600
  echo ".env zaktualizowany."
}

# --- tylko tożsamość SUPLA ---------------------------------------------------------------------------
if [ "$IDENTITY_ONLY" = 1 ]; then
  GUID=data/supla/guid_auth.yaml
  m2s_archive_has "$COPY" "$GUID" || { echo "W kopii nie ma $GUID - wybierz inną kopię." >&2; exit 1; }
  if [ -s "$GUID" ] && [ "$FORCE" != 1 ]; then
    echo "$GUID już istnieje - odtworzenie go zastąpi (dodaj --force, jeśli to zamierzone)." >&2
    exit 1
  fi
  ( umask 077; tar --no-same-owner --no-same-permissions -xzf "$COPY" -C "$TREE" "$GUID" )
  unpacked_ok || exit 1
  grep -Eq '^[[:space:]]*guid[[:space:]]*:' "$TREE/$GUID" || { echo "Plik $GUID w kopii nie zawiera GUID." >&2; exit 1; }
  if [ ! -e data/supla ] && [ ! -L data/supla ]; then
    mkdir -p data/supla
    chown -h 1000:1000 data/supla   # nowy katalog w data/ (root) - nikt nie zdążył go podmienić
  fi
  # data/supla należy do uid 1000 (kontener supla): zapis bez podążania za dowiązaniami (host/lib-safe-io.py).
  if m2s_bridge_exists "$GUID"; then
    m2s_bridge_op mv "$GUID" "guid_auth.yaml.przed-odtworzeniem-$STAMP"
  fi
  cat -- "$TREE/$GUID" | m2s_bridge_write "$GUID" 600
  echo "Odtworzono tożsamość SUPLA z $ARCHIVE."
  # Kontener supla sam zauważy plik (sprawdza co kilka sekund); restart tylko, gdy już pracował
  # z inną tożsamością.
  if [ -n "$(docker compose ps -q --status running supla 2>/dev/null)" ] && [ "$FORCE" = 1 ]; then
    docker compose restart supla >/dev/null 2>&1 || true
  fi
  [ "$START" = 1 ] && docker compose up -d supla >/dev/null 2>&1 || true
  exit 0
fi

# --- pełne odtworzenie -------------------------------------------------------------------------------
if [ -d data ] && [ -n "$(ls -A data 2>/dev/null)" ] && [ "$FORCE" != 1 ]; then
  echo "W $DIR/data są już dane. Odtworzenie je zastąpi - dodaj --force, jeśli to zamierzone." >&2
  exit 1
fi
[ ! -L data ] && [ ! -L config ] || { echo "data/ albo config/ jest dowiązaniem symbolicznym - odtworzenie tego nie obsługuje." >&2; exit 1; }

# Z dotychczasowego config/ przechodzą do nowego tylko ustawienia tego hosta (lista jak w maintenance.py,
# CONFIG_KEEP) i pliki obsługi zleceń panelu; reszta config/ pochodzi z kopii (po odtworzeniu nie zostają
# np. reguły dodane po jej zrobieniu).
CONFIG_KEEP=(web-sessions.json web-password.json auto-update.disabled host-units maintenance-request maintenance-result.json maintenance.log backup-status
             update-request update-status.json update.log)
EXCLUDE=()
for keep in "${CONFIG_KEEP[@]}"; do EXCLUDE+=("--exclude=config/$keep"); done

# Rozpakowanie do katalogu roboczego (usługi jeszcze działają, nic na miejscu się nie zmienia), kontrola
# rozpakowanego drzewa, właściciele i prawa według stałych reguł - nic z metadanych archiwum.
( umask 077; tar --no-same-owner --no-same-permissions -xzf "$COPY" -C "$TREE" "${EXCLUDE[@]}" )
unpacked_ok || exit 1
[ -d "$TREE/data" ] && [ -d "$TREE/config" ] || { echo "Kopia bez data/ albo config/ - niczego nie zmieniono." >&2; exit 1; }
for entry in "$TREE"/data/* "$TREE"/data/.[!.]*; do
  [ -e "$entry" ] || continue
  case "${entry##*/}" in matter|supla|bridge|zigbee|otbr) ;;
    *) echo "Pomijam nieznany katalog z kopii: data/$(m2s_safe_text "${entry##*/}" 60)"; rm -rf -- "$entry" ;;
  esac
done
if [ "$UNTRUSTED" = 1 ] && [ -d "$TREE/data/otbr" ]; then
  # Pliki border routera (działa jako root) nie przychodzą z kopii spoza bramki - tylko dataset do sprawdzenia niżej.
  find "$TREE/data/otbr" -mindepth 1 ! -path "$TREE/data/otbr/dataset-active.txt" -delete
fi
if [ "$UNTRUSTED" = 1 ] && [ -e "$TREE/data/bridge/tls" ]; then
  # Urząd certyfikacji panelu z kopii spoza bramki: klucz zna ten, kto ją wysłał. Łącznik utworzy nowy urząd
  # (telefony z zainstalowanym dawnym urzędem trzeba skonfigurować ponownie).
  echo "Pomijam urząd certyfikacji panelu z wysłanej kopii (data/bridge/tls) - łącznik utworzy nowy."
  rm -rf -- "$TREE/data/bridge/tls"
fi
KEPT_DATASET=""
[ -f "$TREE/data/otbr/dataset-active.txt" ] && KEPT_DATASET="$(head -c 1100 "$TREE/data/otbr/dataset-active.txt" | head -1 | tr -d '\r\n')"
if [ -f "$TREE/data/otbr/dataset-active.txt" ] && ! [[ "$KEPT_DATASET" =~ ^[0-9a-fA-F]{20,1024}$ ]]; then
  echo "UWAGA: data/otbr/dataset-active.txt w kopii nie jest datasetem (hex) - pomijam go."
  rm -f -- "$TREE/data/otbr/dataset-active.txt"
fi
chown -h 0:0 "$TREE/data" && chmod 755 "$TREE/data"
[ -d "$TREE/data/otbr" ] && chown -R -h 0:0 "$TREE/data/otbr" && chmod -R go-rwx "$TREE/data/otbr"
for item in matter supla bridge zigbee; do   # katalogi kontenerów działających jako uid 1000
  mkdir -p "$TREE/data/$item"
done
chmod -R u+rwX,go-rwx "$TREE/data" "$TREE/config"
chmod 755 "$TREE/data"
[ -f "$TREE/.env" ] && chown -h 0:0 "$TREE/.env" && chmod 600 "$TREE/.env"
for entry in data config; do
  if [ -e "$entry" ] && [ "$(stat -c %d "$TREE")" != "$(stat -c %d "$entry")" ]; then
    echo "$entry/ jest na innym systemie plików niż katalog projektu - niczego nie zmieniono." >&2; exit 1
  fi
done

# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
RUNNING="$(docker compose ps -q --status running 2>/dev/null || true)"
# Z profilem usb-thread jawnie: zatrzymuje też otbr, nawet gdy .env nie ma jeszcze COMPOSE_PROFILES.
docker compose --profile "$THREAD_PROFILE" down 2>/dev/null || true
# Ustawienia tego hosta z config/ (łącznik już stoi): odczyt bez podążania za dowiązaniami, zapis w drzewie
# roboczym roota. Plik, którego nie da się odczytać, jest pomijany - nie zatrzymuje odtworzenia.
for name in "${CONFIG_KEEP[@]}"; do
  m2s_bridge_exists "config/$name" || continue
  ( umask 077; m2s_bridge_read "config/$name" 16777216 > "$TREE/config/$name" ) \
    || { echo "UWAGA: nie przeniesiono config/$name"; rm -f -- "$TREE/config/$name"; }
done
m2s_chown_bridge "$TREE/config" "$TREE/data/matter" "$TREE/data/supla" "$TREE/data/bridge" "$TREE/data/zigbee"

# Od tej chwili zmiany na miejscu. Każdy błąd przywraca poprzedni stan (trap), potem usuwa katalog roboczy.
SAFE="pre-restore-$STAMP"
mkdir -m 700 "$SAFE"
MOVED_DATA=0; MOVED_CONFIG=0; PLACED_DATA=0; PLACED_CONFIG=0; COMMITTED=0
undo() {
  [ "$COMMITTED" = 1 ] && return 0
  set +e
  echo "BŁĄD w trakcie odtwarzania - przywracam poprzedni stan." >&2
  [ "$PLACED_CONFIG" = 1 ] && mv -T -- config "$STAGE/config-odrzucony"
  [ "$PLACED_DATA" = 1 ] && mv -T -- data "$STAGE/data-odrzucony"
  [ "$MOVED_CONFIG" = 1 ] && mv -T -- "$SAFE/config" config
  [ "$MOVED_DATA" = 1 ] && mv -T -- "$SAFE/data" data
  rm -f -- "$SAFE/.env"
  rmdir -- "$SAFE" 2>/dev/null
  [ -z "$RUNNING" ] || docker compose up -d >/dev/null 2>&1 || echo "Uruchom usługi ręcznie: docker compose up -d" >&2
}
trap 'undo; rm -rf -- "$STAGE"' EXIT
[ -f .env ] && cp -a .env "$SAFE/"
if [ -e data ]; then mv -T -- data "$SAFE/data"; MOVED_DATA=1; fi
if [ -e config ]; then mv -T -- config "$SAFE/config"; MOVED_CONFIG=1; fi
# Na miejsce przez rename(2) w katalogu roota: łącznik nie może podmienić ani data, ani config.
mv -T -- "$TREE/data" data; PLACED_DATA=1
mv -T -- "$TREE/config" config; PLACED_CONFIG=1
COMMITTED=1
echo "Dotychczasowy stan przeniesiony do $DIR/$SAFE"
if [ -f "$TREE/.env" ]; then
  if [ "$WITH_ENV" = 1 ]; then
    merge_env "$TREE/.env"
  fi
  mv -f -- "$TREE/.env" "$SAFE/.env.z-kopii"
  echo "Plik .env z kopii: $DIR/$SAFE/.env.z-kopii"
fi

echo "Odtworzono z $ARCHIVE."
MODE="$(ensure_thread_profile)"
if [ "$START" = 1 ]; then
  docker compose up -d
  echo "Usługi uruchomione."
else
  echo "Sprawdź INFRA_IF w .env oraz web.host w config/devices.yaml, potem: docker compose up -d --build"
fi
if [ "$MODE" = box ]; then
  echo "Radio Thread: pudełko radiowe w sieci (COMPOSE_PROFILES bez usb-thread w .env)."
  RADIOS="$(m2s_bridge_read config/radios.json 1048576 2>/dev/null || true)"
  if grep -q '"thread_radio": "' <<<"$RADIOS"; then
    cat <<MSG
Pudełko zapisane w kopii (config/radios.json) zwykle ma nadal swoją sieć Thread - po starcie usług
sprawdź: docker compose exec -T bridge m2s-bridge radio-status
Jeśli pudełko było zresetowane albo to inne pudełko: przejmij je w panelu (zakładka „Radia”), wybierz
„Odtwórz z kopii” i wklej dataset z data/otbr/dataset-active.txt (albo: sudo ./host/use-radio-box.sh --push-dataset).
MSG
  fi
elif [ -f data/otbr/dataset-active.txt ]; then
  cat <<MSG
Jeśli używasz INNEGO dongla niż w chwili robienia kopii, border router nie znajdzie swoich
ustawień. Przywróć wtedy sieć Thread z zapisanego datasetu:
  docker exec otbr ot-ctl dataset set active \$(cat data/otbr/dataset-active.txt)
  docker exec otbr ot-ctl ifconfig up && docker exec otbr ot-ctl thread start
Zamiast dongla możesz użyć pudełka radiowego: panel, zakładka „Radia”, „Odtwórz z kopii”, potem
sudo ./host/use-radio-box.sh
MSG
fi
if [ -f data/zigbee/zigbee.db ]; then
  cat <<MSG
Sieć Zigbee wróci z bazy data/zigbee/zigbee.db: radio Ziggurat i pusty dongle USB dostaną ją
przy starcie łącznika same. Dongle USB z INNĄ siecią łącznik odrzuci (niezgodne ustawienia sieci) -
wyczyść go albo użyj tego samego dongla co przy robieniu kopii.
MSG
fi

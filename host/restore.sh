#!/bin/bash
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
#   --keep-env       zostaw .env tego hosta (interfejs, hasło panelu, profile); .env z kopii trafia
#                    do katalogu pre-restore-* jako .env.z-kopii - tak odtwarza panel WWW
#   --identity-only  odtwórz tylko tożsamość SUPLA (data/supla/guid_auth.yaml) - gdy supla-device
#                    odmawia startu, bo pliku brak; reszta instalacji bez zmian
#   --start          po odtworzeniu uruchom usługi (docker compose up -d)
#   --no-check       bez znaczenia (zostawione dla zgodności) - kontrola archiwum jest zawsze
#
# Odtwarzana jest kopia pliku w katalogu roboczym dostępnym tylko dla roota (nowy i-węzeł): ona jest
# sprawdzana (host/lib-archive.sh: tylko zwykłe pliki i katalogi w data/, config/ i .env, bez ścieżek
# bezwzględnych i „..”, bez dowiązań, urządzeń i bitów setuid), rozpakowywana do osobnego katalogu,
# sprawdzana ponownie już po rozpakowaniu i dopiero wtedy przenoszona na miejsce. Kto może pisać do
# pliku źródłowego (np. katalog kopii, plik wysłany z panelu), nie zmieni już tego, co rozpakuje root.
# Właściciele po odtworzeniu: data/ i data/otbr - root, data/{matter,supla,bridge,zigbee} - uid 1000,
# .env - root (0600), pozostałe pliki jak w kopii.
# Dotychczasowy stan zostaje w katalogu pre-restore-RRRRMMDD-GGMMSS.
#
# NIE uruchamiaj jednocześnie starej i odtworzonej instalacji: miałyby tę samą tożsamość
# w Matter, Thread i SUPLA.
set -euo pipefail

ARCHIVE_ARG=""; FORCE=0; KEEP_ENV=0; IDENTITY_ONLY=0; START=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --keep-env) KEEP_ENV=1 ;;
    --identity-only) IDENTITY_ONLY=1 ;;
    --start) START=1 ;;
    --no-check) ;;   # dawniej: pomiń kontrolę; teraz kontrola jest zawsze
    -*) echo "Nieznana opcja: $arg" >&2; exit 2 ;;
    *) [ -z "$ARCHIVE_ARG" ] || { echo "Podaj jeden plik kopii" >&2; exit 2; }; ARCHIVE_ARG="$arg" ;;
  esac
done
[ -n "$ARCHIVE_ARG" ] || { echo "Użycie: sudo ./host/restore.sh <kopia.tar.gz> [--force] [--keep-env] [--identity-only] [--start]" >&2; exit 2; }
ARCHIVE="$(readlink -f "$ARCHIVE_ARG")"
[ -f "$ARCHIVE" ] || { echo "Brak pliku $ARCHIVE" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-archive.sh
. host/lib-archive.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh

# Katalog roboczy tylko dla roota (mktemp: 0700), w katalogu projektu - ten sam system plików co data/
# i config/, więc rozpakowane drzewo trafia na miejsce przez rename(2), a nie przez kopiowanie.
STAGE="$(mktemp -d "$DIR/.m2s-restore.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT
COPY="$STAGE/kopia.tar.gz"
# Własna kopia pliku (nowy i-węzeł): sprawdzana i rozpakowywana jest wyłącznie ona. Zmiana oryginału po
# kontroli (np. przez deskryptor otwarty do zapisu przez tego, kto wysłał plik) nic już nie zmienia.
cat -- "$ARCHIVE" > "$COPY"
m2s_check_archive "$COPY" || { echo "Kopia odrzucona - niczego nie zmieniono." >&2; exit 1; }
STAMP="$(date +%Y%m%d-%H%M%S)"
TREE="$STAGE/drzewo"
mkdir "$TREE"

unpacked_ok() {   # unpacked_ok: rozpakowane drzewo ma tylko zwykłe pliki i katalogi, bez setuid/setgid/sticky
  local bad
  bad="$(find "$TREE" -mindepth 1 \( \( ! -type f ! -type d \) -o -perm /7000 -o \( -type f -links +1 \) \) -print -quit)"
  [ -z "$bad" ] || { echo "Kopia odrzucona po rozpakowaniu (${bad#"$TREE"/}) - niczego nie zmieniono." >&2; return 1; }
  bad="$(find "$TREE" -mindepth 1 -maxdepth 1 ! -name data ! -name config ! -name .env -print -quit)"
  [ -z "$bad" ] || { echo "Kopia odrzucona po rozpakowaniu (${bad#"$TREE"/}) - niczego nie zmieniono." >&2; return 1; }
}

# --- tylko tożsamość SUPLA ---------------------------------------------------------------------------
if [ "$IDENTITY_ONLY" = 1 ]; then
  GUID=data/supla/guid_auth.yaml
  m2s_archive_has "$COPY" "$GUID" || { echo "W kopii nie ma $GUID - wybierz inną kopię." >&2; exit 1; }
  if [ -s "$GUID" ] && [ "$FORCE" != 1 ]; then
    echo "$GUID już istnieje - odtworzenie go zastąpi (dodaj --force, jeśli to zamierzone)." >&2
    exit 1
  fi
  tar --no-same-owner --no-same-permissions -xzf "$COPY" -C "$TREE" "$GUID"
  unpacked_ok || exit 1
  grep -Eq '^[[:space:]]*guid[[:space:]]*:' "$TREE/$GUID" || { echo "Plik $GUID w kopii nie zawiera GUID." >&2; exit 1; }
  if [ ! -e data/supla ] && [ ! -L data/supla ]; then
    mkdir -p data/supla
    chown -h 1000:1000 data/supla   # nowy katalog w data/ (root) - nikt nie zdążył go podmienić
  fi
  # data/supla należy do uid 1000 (kontener supla): zapis z jego prawami, nie przez ścieżkę jako root.
  if m2s_as_bridge test -e "$GUID"; then
    m2s_as_bridge mv -f -- "$GUID" "$GUID.przed-odtworzeniem-$STAMP"
  fi
  m2s_bridge_write "$GUID" 600 < "$TREE/$GUID"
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

# W config/ zostają pliki z repozytorium i ustawienia tego hosta (lista jak w maintenance.py,
# CONFIG_KEEP) oraz pliki obsługi zleceń panelu. Pozostałe są usuwane przed rozpakowaniem, żeby po
# odtworzeniu nie zostały pliki spoza kopii (np. reguły dodane po jej zrobieniu).
CONFIG_KEEP=(mosquitto devices.example.yaml web-sessions.json host-units
             maintenance-request maintenance-result.json maintenance.log restore-upload.tar.gz)
EXCLUDE=()
for keep in "${CONFIG_KEEP[@]}"; do EXCLUDE+=("--exclude=config/$keep"); done

# Rozpakowanie do katalogu roboczego (usługi jeszcze działają, nic na miejscu się nie zmienia), kontrola
# rozpakowanego drzewa i właściciele według stałych reguł.
tar --numeric-owner -xzpf "$COPY" -C "$TREE" "${EXCLUDE[@]}"
unpacked_ok || exit 1
[ -d "$TREE/data" ] && [ -d "$TREE/config" ] || { echo "Kopia bez data/ albo config/ - niczego nie zmieniono." >&2; exit 1; }
chown -h 0:0 "$TREE/data" && chmod 755 "$TREE/data"
[ -d "$TREE/data/otbr" ] && chown -R -h 0:0 "$TREE/data/otbr"
for item in matter supla bridge zigbee; do   # katalogi kontenerów działających jako uid 1000
  mkdir -p "$TREE/data/$item"
  chown -h 1000:1000 "$TREE/data/$item"
done
[ -f "$TREE/.env" ] && chown -h 0:0 "$TREE/.env" && chmod 600 "$TREE/.env"
mkdir -p config
[ "$(stat -c %d "$TREE")" = "$(stat -c %d config)" ] || { echo "config/ jest na innym systemie plików niż katalog projektu - niczego nie zmieniono." >&2; exit 1; }

# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# Z profilem usb-thread jawnie: zatrzymuje też otbr, nawet gdy .env nie ma jeszcze COMPOSE_PROFILES.
docker compose --profile "$THREAD_PROFILE" down 2>/dev/null || true
SAFE=""
if [ -d data ] || [ -d config/supla ] || [ -f config/devices.yaml ] || [ -f .env ]; then
  SAFE="pre-restore-$STAMP"
  mkdir -p "$SAFE"
  chmod 700 "$SAFE"
  [ -d data ] && mv data "$SAFE/"
  [ -d config ] && cp -a config "$SAFE/"
  [ -f .env ] && cp -a .env "$SAFE/"
  echo "Dotychczasowy stan przeniesiony do $DIR/$SAFE"
fi
for entry in config/* config/.[!.]*; do
  [ -e "$entry" ] || [ -L "$entry" ] || continue
  name="${entry#config/}"
  keep=0
  for k in "${CONFIG_KEEP[@]}"; do [ "$name" = "$k" ] && keep=1; done
  [ "$keep" = 1 ] || rm -rf -- "$entry"
done
# Na miejsce przez rename(2): nie podąża za dowiązaniem w miejscu docelowym, tylko je zastępuje.
mv -T -- "$TREE/data" data
for entry in "$TREE"/config/* "$TREE"/config/.[!.]*; do
  [ -e "$entry" ] || continue
  mv -fT -- "$entry" "config/${entry##*/}"
done
if [ -f "$TREE/.env" ]; then
  if [ "$KEEP_ENV" = 1 ]; then
    if [ -z "$SAFE" ]; then SAFE="pre-restore-$STAMP"; mkdir -p "$SAFE"; chmod 700 "$SAFE"; fi
    mv -f -- "$TREE/.env" "$SAFE/.env.z-kopii"
    echo "Plik .env tego hosta został bez zmian; .env z kopii: $DIR/$SAFE/.env.z-kopii"
  else
    mv -fT -- "$TREE/.env" .env
  fi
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
  if grep -qs '"thread_radio": "' config/radios.json; then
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

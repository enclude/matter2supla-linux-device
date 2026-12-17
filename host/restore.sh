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
#   --no-check       pomiń kontrolę archiwum (tylko dla własnych, zaufanych plików)
#
# Archiwum jest przed rozpakowaniem sprawdzane (host/lib-archive.sh): tylko zwykłe pliki i katalogi
# w data/, config/ i .env, bez ścieżek bezwzględnych i „..”, bez dowiązań i bitów setuid.
# Dotychczasowy stan zostaje w katalogu pre-restore-RRRRMMDD-GGMMSS.
#
# NIE uruchamiaj jednocześnie starej i odtworzonej instalacji: miałyby tę samą tożsamość
# w Matter, Thread i SUPLA.
set -euo pipefail

ARCHIVE_ARG=""; FORCE=0; KEEP_ENV=0; IDENTITY_ONLY=0; START=0; CHECK=1
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --keep-env) KEEP_ENV=1 ;;
    --identity-only) IDENTITY_ONLY=1 ;;
    --start) START=1 ;;
    --no-check) CHECK=0 ;;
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
if [ "$CHECK" = 1 ]; then
  m2s_check_archive "$ARCHIVE" || { echo "Kopia odrzucona - niczego nie zmieniono." >&2; exit 1; }
else
  tar -tzf "$ARCHIVE" >/dev/null
fi
STAMP="$(date +%Y%m%d-%H%M%S)"

# --- tylko tożsamość SUPLA ---------------------------------------------------------------------------
if [ "$IDENTITY_ONLY" = 1 ]; then
  GUID=data/supla/guid_auth.yaml
  m2s_archive_has "$ARCHIVE" "$GUID" || { echo "W kopii nie ma $GUID - wybierz inną kopię." >&2; exit 1; }
  if [ -s "$GUID" ] && [ "$FORCE" != 1 ]; then
    echo "$GUID już istnieje - odtworzenie go zastąpi (dodaj --force, jeśli to zamierzone)." >&2
    exit 1
  fi
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  tar --no-same-owner --no-same-permissions -xzf "$ARCHIVE" -C "$TMP" "$GUID"
  grep -Eq '^[[:space:]]*guid[[:space:]]*:' "$TMP/$GUID" || { echo "Plik $GUID w kopii nie zawiera GUID." >&2; exit 1; }
  mkdir -p data/supla
  [ -e "$GUID" ] && mv -f "$GUID" "$GUID.przed-odtworzeniem-$STAMP"
  cp "$TMP/$GUID" "$GUID"
  chmod 600 "$GUID"
  chown 1000:1000 "$GUID"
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

# W config/ zostają pliki z repozytorium i ustawienia tego hosta (lista jak w maintenance.py,
# CONFIG_KEEP) oraz pliki obsługi zleceń panelu. Pozostałe są usuwane przed rozpakowaniem, żeby po
# odtworzeniu nie zostały pliki spoza kopii (np. reguły dodane po jej zrobieniu).
CONFIG_KEEP=(mosquitto devices.example.yaml web-sessions.json host-units
             maintenance-request maintenance-result.json maintenance.log restore-upload.tar.gz)
EXCLUDE=()
for keep in "${CONFIG_KEEP[@]}"; do EXCLUDE+=("--exclude=config/$keep"); done
[ "$KEEP_ENV" = 1 ] && EXCLUDE+=("--exclude=.env")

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
if [ -d config ]; then
  for entry in config/* config/.[!.]*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    name="${entry#config/}"
    keep=0
    for k in "${CONFIG_KEEP[@]}"; do [ "$name" = "$k" ] && keep=1; done
    [ "$keep" = 1 ] || rm -rf -- "$entry"
  done
fi
tar --numeric-owner -xzpf "$ARCHIVE" -C "$DIR" "${EXCLUDE[@]}"
if [ "$KEEP_ENV" = 1 ] && m2s_archive_has "$ARCHIVE" .env; then
  if [ -z "$SAFE" ]; then SAFE="pre-restore-$STAMP"; mkdir -p "$SAFE"; chmod 700 "$SAFE"; fi
  ( umask 077; tar -xzOf "$ARCHIVE" .env > "$SAFE/.env.z-kopii" )
  echo "Plik .env tego hosta został bez zmian; .env z kopii: $DIR/$SAFE/.env.z-kopii"
fi
# Katalogi zapisywane przez łącznik (uid 1000) - starsze kopie mogą ich nie mieć.
mkdir -p data/bridge data/zigbee
chown 1000:1000 data/bridge data/zigbee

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

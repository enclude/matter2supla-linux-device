#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Odtworzenie instalacji z kopii zapasowej - także na innym urządzeniu.
#
# Na nowym urządzeniu najpierw: Docker, katalog projektu z repozytorium, ./host/setup-host.sh <interfejs>,
# reguła udev dla dongla (host/99-thread-rcp.rules.example) albo pudełko radiowe w sieci. Potem:
#   sudo ./host/restore.sh /ścieżka/m2s-backup-RRRRMMDD-GGMMSS.tar.gz
# Po odtworzeniu popraw w .env INFRA_IF i w config/devices.yaml web.host, jeśli nowe urządzenie
# ma inny interfejs lub adres IP, i uruchom: docker compose up -d --build
#
# NIE uruchamiaj jednocześnie starej i odtworzonej instalacji: miałyby tę samą tożsamość
# w Matter, Thread i SUPLA.
set -euo pipefail

ARCHIVE="$(readlink -f "${1:?podaj plik kopii zapasowej}")"
[ -f "$ARCHIVE" ] || { echo "Brak pliku $ARCHIVE" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
tar -tzf "$ARCHIVE" >/dev/null

if [ -d data ] && [ -n "$(ls -A data 2>/dev/null)" ] && [ "${2:-}" != "--force" ]; then
  echo "W $DIR/data są już dane. Odtworzenie je zastąpi - dodaj --force, jeśli to zamierzone." >&2
  exit 1
fi

# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# Z profilem usb-thread jawnie: zatrzymuje też otbr, nawet gdy .env nie ma jeszcze COMPOSE_PROFILES.
docker compose --profile "$THREAD_PROFILE" down 2>/dev/null || true
if [ -d data ] || [ -d config/supla ] || [ -f config/devices.yaml ]; then
  SAFE="pre-restore-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$SAFE"
  [ -d data ] && mv data "$SAFE/"
  [ -d config ] && cp -a config "$SAFE/"
  [ -f .env ] && cp -a .env "$SAFE/"
  echo "Dotychczasowy stan przeniesiony do $DIR/$SAFE"
fi
tar --numeric-owner -xzpf "$ARCHIVE" -C "$DIR"

echo "Odtworzono z $ARCHIVE."
echo "Sprawdź INFRA_IF w .env oraz web.host w config/devices.yaml, potem: docker compose up -d --build"
MODE="$(ensure_thread_profile)"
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

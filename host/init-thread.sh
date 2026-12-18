#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Uruchamia border router i tworzy sieć Thread, jeśli jeszcze jej nie ma, a potem przekazuje
# jej dane kontrolerowi Matter. Bezpieczny do wielokrotnego uruchamiania: istniejącej sieci
# NIGDY nie tworzy od nowa (nowa sieć odcięłaby wszystkie sparowane urządzenia).
# Z pudełkiem radiowym zamiast dongla USB (COMPOSE_PROFILES bez usb-thread w .env) tylko uruchamia
# usługi - sieć Thread tworzy się wtedy w panelu, w zakładce „Radia”.
# Użycie: sudo ./host/init-thread.sh   (M2S_NO_PULL=1 - bez pobierania i budowy obrazów)
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh

otctl() { docker exec otbr ot-ctl "$@" 2>&1 | tr -d '\r'; }

pull_or_build() {
  # Gotowe obrazy z GHCR, jeśli są dostępne; w przeciwnym razie budowa na miejscu (trwa dłużej).
  # Pobierane są tylko obrazy tego projektu - wersje pozostałych usług zostają bez zmian.
  # M2S_NO_PULL=1 (host/factory-reset.sh): obrazy zostają takie, jakie są.
  [ "${M2S_NO_PULL:-0}" = 1 ] && return 0
  if [ "${M2S_BUILD:-0}" = 1 ] || ! docker compose pull --quiet bridge supla 2>/dev/null; then
    echo "Buduję obrazy lokalnie (pierwszy raz trwa to kilka-kilkanaście minut)."
    docker compose build --quiet bridge supla
  fi
}

# --remove-orphans: po zmianie dodatku w COMPOSE_FILE (np. zigbee-esp -> zigbee-box przez install.sh) kontener
# usługi z poprzedniego dodatku zostałby jako sierota - zigbee-serial trzymałby port płytki. Kontenera z wyłączonego
# profilu (otbr bez usb-thread) compose nie traktuje jak sieroty i go nie usuwa.
if [ "$(ensure_thread_profile)" = box ]; then
  pull_or_build
  docker compose up -d --remove-orphans
  echo "Radio Thread: pudełko w sieci (bez dongla USB i bez kontenera otbr)."
  if docker compose exec -T bridge m2s-bridge radio-status 2>/dev/null | m2s_term_text; then
    exit 0
  fi
  echo "Otwórz panel, zakładka „Radia”: przejmij pudełko i wybierz „Nowa sieć Thread” (albo przenieś"
  echo "istniejącą sieć). Pudełko musi być w tej samej sieci lokalnej co ten host."
  exit 0
fi

docker compose up -d otbr >/dev/null
echo -n "Czekam na border router"
for _ in $(seq 1 30); do
  STATE="$(otctl state | head -1 || true)"
  case "$STATE" in disabled|detached|child|router|leader) break ;; esac
  echo -n "."; sleep 2
done
echo
case "$STATE" in
  disabled|detached|child|router|leader) ;;
  *) echo "Border router nie odpowiada (stan: ${STATE:-brak}). Sprawdź: docker logs otbr" >&2
     echo "Najczęstsza przyczyna: brak dongla pod /dev/thread-rcp albo zły INFRA_IF w .env." >&2
     exit 1 ;;
esac

if otctl dataset active -x | head -1 | grep -qE '^[0-9a-fA-F]{20,}$'; then
  echo "Sieć Thread już istnieje - zostaje bez zmian."
else
  echo "Tworzę nową sieć Thread."
  otctl dataset init new >/dev/null
  otctl dataset commit active >/dev/null
fi
if [ "$(otctl state | head -1)" = "disabled" ]; then
  otctl ifconfig up >/dev/null
  otctl thread start >/dev/null
fi
echo -n "Czekam na rolę w sieci"
for _ in $(seq 1 30); do
  STATE="$(otctl state | head -1)"
  case "$STATE" in leader|router|child) break ;; esac
  echo -n "."; sleep 2
done
echo " $STATE"
case "$STATE" in leader|router|child) ;; *) echo "Sieć Thread nie wystartowała (stan: $STATE)." >&2; exit 1 ;; esac

DATASET="$(otctl dataset active -x | head -1)"
pull_or_build
docker compose up -d --remove-orphans
echo -n "Czekam na kontroler Matter"
for _ in $(seq 1 40); do
  # Dataset (sekret sieci) przez standardowe wejście, nie w argumentach (widocznych w /proc/*/cmdline).
  if printf '%s\n' "$DATASET" | docker compose run --rm -T bridge set-thread-dataset - >/dev/null 2>&1; then
    echo; echo "Dane sieci Thread przekazane kontrolerowi Matter."; exit 0
  fi
  echo -n "."; sleep 3
done
echo
echo "Nie udało się przekazać danych sieci kontrolerowi. Sprawdź: docker logs matter-server" >&2
exit 1

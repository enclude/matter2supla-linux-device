#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Stan początkowy bramki: usuwa sieć Matter (fabric kontrolera i parowania), urządzenia, sieć Zigbee,
# reguły, piloty, powiadomienia, historię energii, dane Wi-Fi i pudełka radiowe. Kod projektu,
# .env (interfejs, hasło panelu, profile), kopie zapasowe i zapisane kody parowania urządzeń Matter
# (config/pairing-codes.json - potrzebne właśnie przy ponownym parowaniu) zostają.
#
# Użycie: sudo ./host/factory-reset.sh [--drop-identity] [--new-thread] [--yes] [--start]
#   domyślnie          tożsamość SUPLA ZOSTAJE (GUID/AuthKey, konto): w SUPLA Cloud to nadal to samo
#                      urządzenie, a jego kanały zostają jako wolne - nowe urządzenia podłącza się do nich
#                      przy parowaniu albo dostają kolejne numery (SUPLA nie pozwala usuwać kanałów)
#   --drop-identity    usuń też tożsamość SUPLA i konto: po starcie powstanie NOWE urządzenie w SUPLA
#                      Cloud (stare trzeba usunąć w Cloud ręcznie, razem z historią)
#   --new-thread       usuń też sieć Thread (dataset); domyślnie sieć Thread zostaje
#   --yes              bez pytania (panel WWW); w terminalu skrypt prosi o wpisanie słowa RESET
#   --start            po wyczyszczeniu uruchom usługi (dongle USB: host/init-thread.sh)
#
# Przed czyszczeniem ZAWSZE powstaje kopia zapasowa w backups-update/ (pliki m2s-reset-*, osobna
# rotacja - codzienne kopie jej nie usuną). Bez udanej kopii skrypt niczego nie usuwa.
#
# Urządzenia Matter i Zigbee zostają sparowane po swojej stronie (pamiętają starą sieć): przed
# ponownym parowaniem każde trzeba zresetować fabrycznie według instrukcji producenta.
set -euo pipefail

DROP_IDENTITY=0; NEW_THREAD=0; YES=0; START=0
for arg in "$@"; do
  case "$arg" in
    --drop-identity) DROP_IDENTITY=1 ;;
    --new-thread) NEW_THREAD=1 ;;
    --yes) YES=1 ;;
    --start) START=1 ;;
    *) echo "Nieznana opcja: $arg" >&2
       echo "Użycie: sudo ./host/factory-reset.sh [--drop-identity] [--new-thread] [--yes] [--start]" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout
m2s_host_lock || exit 1   # nie w trakcie aktualizacji, kopii ani odtworzenia
MODE="$(thread_mode)"
[ "$MODE" = unknown ] && MODE="$(usb_thread_detected && echo usb || echo box)"

echo "Stan początkowy bramki w $DIR:"
echo "  usuwane: sieć Matter i parowania, urządzenia, sieć Zigbee, reguły, piloty, powiadomienia,"
echo "           historia energii, dane Wi-Fi, pudełka radiowe"
if [ "$DROP_IDENTITY" = 1 ]; then
  echo "  tożsamość SUPLA: USUWANA - powstanie nowe urządzenie w SUPLA Cloud"
else
  echo "  tożsamość SUPLA: zostaje (to samo urządzenie w SUPLA Cloud, kanały jako wolne)"
fi
if [ "$NEW_THREAD" = 1 ]; then echo "  sieć Thread: USUWANA"; else echo "  sieć Thread: zostaje"; fi
if [ "$YES" != 1 ]; then
  [ -t 0 ] || { echo "Bez terminala dodaj --yes." >&2; exit 1; }
  read -r -p "Wpisz RESET, aby kontynuować: " answer
  [ "$answer" = RESET ] || { echo "Przerwano - niczego nie zmieniono."; exit 1; }
fi

# 1. Kopia zapasowa - bez niej nic nie jest usuwane.
RESET_DIR="$(readlink -m "${M2S_UPDATE_BACKUP_DIR:-$DIR/backups-update}")"
if ! M2S_BACKUP_KIND=reset M2S_BACKUP_DIR="$RESET_DIR" "$DIR/host/backup.sh"; then
  echo "BŁĄD: kopia zapasowa się nie udała - stan początkowy przerwany, niczego nie usunięto." >&2
  exit 1
fi
BACKUP="$(ls -1t "$RESET_DIR"/m2s-reset-*.tar.gz 2>/dev/null | head -1 || true)"
[ -n "$BACKUP" ] || { echo "BŁĄD: nie widzę kopii w $RESET_DIR - przerwano." >&2; exit 1; }
echo "Kopia sprzed resetu: $BACKUP"

# 2. Zatrzymanie wszystkiego (z profilem dongla, żeby zatrzymać też otbr).
docker compose --profile "$THREAD_PROFILE" down

# 3. Dane.
wipe_dir() {  # wipe_dir <katalog>: pusty katalog z właścicielem uid 1000
  rm -rf -- "$1"   # data/ należy do roota: katalog w nim nie może zostać podmieniony
  mkdir -p "$1"
  chown -h 1000:1000 "$1"
}
wipe_dir data/matter
wipe_dir data/bridge
wipe_dir data/zigbee
if [ "$NEW_THREAD" = 1 ]; then
  rm -rf -- data/otbr
  mkdir -p data/otbr
fi
[ "$DROP_IDENTITY" = 1 ] && wipe_dir data/supla
for entry in data/* data/.[!.]*; do   # inne katalogi w data/ (np. po starszych wersjach) - usuwane
  [ -e "$entry" ] || [ -L "$entry" ] || continue
  case "${entry#data/}" in matter|bridge|zigbee|otbr|supla) ;; *) rm -rf -- "$entry" ;; esac
done

# 4. Konfiguracja: zostają ustawienia tego hosta i - zależnie od wyboru - tożsamość SUPLA z listą kanałów
# oraz pudełko radiowe z siecią Thread.
KEEP=(web-sessions.json web-password.json auto-update.disabled host-units maintenance-request maintenance-result.json maintenance.log backup-status
      update-request update-status.json update.log pairing-codes.json)
if [ "$DROP_IDENTITY" != 1 ]; then
  KEEP+=(supla devices.yaml)
fi
[ "$NEW_THREAD" != 1 ] && [ "$MODE" = box ] && KEEP+=(radios.json)
for entry in config/* config/.[!.]*; do
  [ -e "$entry" ] || [ -L "$entry" ] || continue
  name="${entry#config/}"
  keep=0
  for k in "${KEEP[@]}"; do [ "$name" = "$k" ] && keep=1; done
  [ "$keep" = 1 ] || m2s_bridge_rmtree "config/$name"   # bez podążania za dowiązaniami (host/lib-safe-io.py)
done
m2s_bridge_rm config/supla/identity-status.json config/supla/new-identity \
  || echo "UWAGA: config/supla nie jest zwykłym katalogiem - pliki stanu tożsamości zostały" >&2
if [ "$DROP_IDENTITY" = 1 ] && [ -f .env ]; then
  sed -i -e 's/^SUPLA_SERVER=.*/SUPLA_SERVER=/' -e 's/^SUPLA_MAIL=.*/SUPLA_MAIL=/' .env
fi

# 5. Zachowana tożsamość: kanały jako wolne miejsca (bez urządzeń), ta sama lista i te same typy.
if [ "$DROP_IDENTITY" != 1 ] && m2s_bridge_exists config/devices.yaml; then
  if ! docker compose run --rm --no-deps -T bridge factory-channels; then
    echo "UWAGA: nie udało się przekształcić config/devices.yaml - przywracam go z kopii, kanały wskazują stare urządzenia." >&2
    # Sama treść pliku z kopii (bez metadanych z archiwum), zapisana z prawami łącznika.
    tar -xzOf "$BACKUP" config/devices.yaml | m2s_bridge_write config/devices.yaml 644 || true
  fi
fi
echo "Stan początkowy gotowy."

# 6. Start.
if [ "$START" = 1 ]; then
  if [ "$MODE" = usb ]; then
    M2S_NO_PULL=1 "$DIR/host/init-thread.sh"
  else
    docker compose up -d
    if [ "$NEW_THREAD" != 1 ] && [ -s data/otbr/dataset-active.txt ]; then
      DATASET="$(head -c 1100 data/otbr/dataset-active.txt | head -1 | tr -d '\r\n ')"
      if [[ "$DATASET" =~ ^[0-9a-fA-F]{20,1024}$ ]]; then
        # Dataset (sekret sieci) przez standardowe wejście, nie w argumentach (widocznych w /proc/*/cmdline).
        for _ in $(seq 1 40); do
          printf '%s\n' "$DATASET" | docker compose run --rm -T bridge set-thread-dataset - >/dev/null 2>&1 \
            && { echo "Dane sieci Thread przekazane kontrolerowi Matter."; break; }
          sleep 3
        done
      else
        echo "UWAGA: data/otbr/dataset-active.txt nie zawiera datasetu (hex) - kontroler Matter go nie dostał." >&2
      fi
    fi
  fi
else
  echo "Uruchom usługi: sudo ./host/init-thread.sh (albo docker compose up -d)."
fi
cat <<MSG
Urządzenia Matter i Zigbee nadal pamiętają starą sieć. Przed ponownym parowaniem zresetuj każde
fabrycznie (instrukcja producenta), potem paruj w panelu jak nowe.
Cofnięcie resetu: sudo ./host/restore.sh $BACKUP --force --keep-env --start
MSG

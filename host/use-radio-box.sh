#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Przełączenie bramki z dongla USB (kontener otbr) na pudełko radiowe w sieci - i z powrotem.
#
# Kolejność przy przenoszeniu sieci Thread z dongla na pudełko (bez ponownego parowania urządzeń):
#   1. w panelu, zakładka „Radia”: przejmij pudełko i wybierz „Przenieś sieć z dongla USB” -
#      łącznik wysyła dataset do pudełka, czeka, aż dołączy do sieci, i przekazuje go kontrolerowi,
#   2. dopiero potem ten skrypt: zatrzymuje i usuwa kontener otbr, wyłącza profil usb-thread w .env.
# Zatrzymanie otbr wcześniej niż w kroku 2 zostawiłoby sieć bez routera granicznego.
#
# Użycie (w katalogu projektu):
#   sudo ./host/use-radio-box.sh                pudełko już jest radiem Thread (krok 1 zrobiony w panelu)
#   sudo ./host/use-radio-box.sh --push-dataset dataset z działającego otbr albo z data/otbr/dataset-active.txt
#                                               (zapis z kopii zapasowej) trafia do pudełka zapisanego w
#                                               config/radios.json jako radio Thread, np. po odtworzeniu kopii
#   sudo ./host/use-radio-box.sh --usb          powrót do dongla USB: profil usb-thread i start otbr
#   dodatkowo --yes                             bez pytania o potwierdzenie
#
# Dane data/otbr zostają (to także kopia ustawień dongla). Powrót do dongla po dłuższej pracy na
# pudełku: dongle ma starszą kopię sieci - zwykle dołącza do niej sam, bo klucz i kanał są te same.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-thread-mode.sh
. host/lib-thread-mode.sh
# shellcheck source=host/lib-safe-io.sh
. host/lib-safe-io.sh
m2s_require_safe_layout
[ -f .env ] || { echo "Brak pliku .env - to nie wygląda na zainstalowaną bramkę (host/install.sh)." >&2; exit 1; }

PUSH=0; USB=0; YES=0
for arg in "$@"; do
  case "$arg" in
    --push-dataset) PUSH=1 ;;
    --usb) USB=1 ;;
    --yes|-y) YES=1 ;;
    -h|--help) sed -n '4,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Nieznana opcja: $arg" >&2; exit 1 ;;
  esac
done

confirm() {
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || { echo "Brak potwierdzenia - uruchom w terminalu albo dodaj --yes" >&2; exit 1; }
  local answer
  read -r -p "$1 [t/N] " answer
  case "$answer" in t|T|tak|TAK|y|Y) ;; *) echo "Przerwano - nic nie zostało zmienione."; exit 0 ;; esac
}

bridge_running() { [ -n "$(docker compose ps -q --status running bridge 2>/dev/null)" ]; }

MODE="$(ensure_thread_profile)"

if [ "$USB" = 1 ]; then
  [ -e "${RCP_DEVICE:-/dev/thread-rcp}" ] || { echo "Brak dongla pod /dev/thread-rcp - podłącz go (reguła udev: host/install.sh)." >&2; exit 1; }
  echo "UWAGA: dwa routery graniczne tej samej sieci (pudełko i dongle) mogą działać razem, ale bramka"
  echo "używa jednego. Po przełączeniu wybierz w panelu „Zwolnij” przy pudełku albo je wyłącz."
  confirm "Włączyć dongle USB (otbr) jako radio Thread?"
  set_thread_mode usb
  docker compose up -d otbr
  echo "Profil usb-thread włączony, otbr uruchomiony. Stan sieci: docker exec otbr ot-ctl state"
  exit 0
fi

bridge_running || { echo "Łącznik (bridge) nie działa - uruchom: docker compose up -d" >&2; exit 1; }

if [ "$PUSH" = 1 ]; then
  DATASET=""
  if [ -n "$(docker ps -q --filter name='^otbr$')" ]; then
    DATASET="$(docker exec otbr ot-ctl dataset active -x 2>/dev/null | head -1 | tr -d '\r\n' || true)"
  fi
  if ! [[ "$DATASET" =~ ^[0-9a-fA-F]{20,}$ ]] && [ -f data/otbr/dataset-active.txt ]; then
    DATASET="$(head -1 data/otbr/dataset-active.txt | tr -d '\r\n ')"
  fi
  [[ "$DATASET" =~ ^[0-9a-fA-F]{20,}$ ]] || { echo "Brak datasetu: otbr nie działa, a data/otbr/dataset-active.txt nie istnieje." >&2; exit 1; }
  confirm "Wysłać dataset sieci Thread do pudełka (radia Thread wybranego w panelu)?"
  # Dataset przez standardowe wejście - nie trafia na listę procesów.
  printf '%s\n' "$DATASET" | docker compose exec -T bridge m2s-bridge radio-dataset --set 2>&1 | m2s_term_text
fi

echo "Sprawdzam pudełko i trasę do sieci Thread…"
set +e
docker compose exec -T bridge m2s-bridge radio-status 2>&1 | m2s_term_text   # odpowiedzi pudełka: bez znaków sterujących
STATUS=$?
set -e
case "$STATUS" in
  0) ;;
  2) echo "Pudełko działa, ale host nie ma trasy do sieci Thread albo pudełko nie jest w sieci - popraw według wskazówek wyżej," >&2
     echo "inaczej kontroler Matter nie dotrze do urządzeń. Skrypt kończy bez zmian." >&2
     exit 1 ;;
  *) echo "Pudełko nie jest jeszcze radiem Thread bramki albo nie odpowiada - najpierw krok 1 w panelu (zakładka „Radia”)." >&2
     exit 1 ;;
esac

if [ "$MODE" = box ] && [ -z "$(docker ps -a -q --filter name='^otbr$')" ]; then
  echo "Bramka już używa pudełka - kontenera otbr nie ma. Nic do zrobienia."
  exit 0
fi
confirm "Zatrzymać i usunąć kontener otbr (dongle USB przestanie być routerem granicznym)?"
set_thread_mode box
if [ -n "$(docker ps -a -q --filter name='^otbr$')" ]; then
  docker stop otbr >/dev/null && docker rm otbr >/dev/null
fi
echo "Kontener otbr zatrzymany i usunięty, profil usb-thread wyłączony w .env (dane data/otbr zostają)."
echo "Dongle można odłączyć. Powrót do niego: sudo ./host/use-radio-box.sh --usb"
if grep -qs 'forwarding = 1' /etc/sysctl.d/60-otbr.conf; then
  echo "Przekazywanie pakietów (forwarding) z /etc/sysctl.d/60-otbr.conf nie jest już potrzebne - patrz"
  echo "sudo ./host/setup-host.sh --box <interfejs> (zmiana działa po ponownym uruchomieniu systemu)."
fi

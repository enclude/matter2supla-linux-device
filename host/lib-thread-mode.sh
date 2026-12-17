# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wspólne funkcje skryptów host/*: skąd bramka ma radio Thread.
#
#   usb  dongle USB z firmware ot_rcp i kontener otbr (profil compose `usb-thread`)
#   box  pudełko radiowe w sieci (router graniczny Thread na ESP32 z Wi-Fi) - bez otbr
#
# Tryb zapisuje linia COMPOSE_PROFILES w .env: z `usb-thread` - dongle, bez niego - pudełko.
# Starsze instalacje nie mają tej linii; `ensure_thread_profile` dopisuje ją raz, rozpoznając
# dongle po istniejącym kontenerze otbr, regule /dev/thread-rcp albo danych w data/otbr.
# Uwaga: COMPOSE_PROFILES ustawione w środowisku powłoki ma pierwszeństwo przed .env.
#
# Plik jest dołączany przez `source` (katalog bieżący = katalog projektu), sam niczego nie robi.

THREAD_PROFILE="usb-thread"

env_profiles() {   # zawartość COMPOSE_PROFILES z .env; kod 1, gdy linii nie ma
  [ -f .env ] && grep -q '^COMPOSE_PROFILES=' .env || return 1
  grep '^COMPOSE_PROFILES=' .env | tail -1 | cut -d= -f2- | tr -d '"'"'"' '
}

thread_mode() {   # usb | box | unknown (instalacja sprzed profili, bez linii w .env)
  local profiles
  profiles="$(env_profiles)" || { echo unknown; return; }
  case ",$profiles," in *",$THREAD_PROFILE,"*) echo usb ;; *) echo box ;; esac
}

usb_thread_detected() {   # czy ta instalacja używa dongla USB z otbr
  [ -n "$(docker ps -a -q --filter name='^otbr$' 2>/dev/null)" ] && return 0
  [ -e /dev/thread-rcp ] && return 0
  [ -n "$(ls -A data/otbr 2>/dev/null)" ]
}

set_env_profiles() {   # set_env_profiles <lista>: podmienia albo dopisuje linię, reszty .env nie rusza
  if grep -q '^COMPOSE_PROFILES=' .env; then
    sed -i "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$1|" .env
  else
    [ -z "$(tail -c1 .env)" ] || echo >> .env
    printf '# Radio Thread: usb-thread = dongle USB z otbr; bez niego = pudełko radiowe w sieci (host/use-radio-box.sh)\nCOMPOSE_PROFILES=%s\n' "$1" >> .env
  fi
}

set_thread_mode() {   # set_thread_mode usb|box: dodaje albo usuwa profil, inne profile zostają
  local profiles item out=""
  profiles="$(env_profiles || true)"
  for item in ${profiles//,/ }; do
    [ "$item" = "$THREAD_PROFILE" ] || out="${out:+$out,}$item"
  done
  [ "$1" = usb ] && out="${out:+$out,}$THREAD_PROFILE"
  set_env_profiles "$out"
}

ensure_thread_profile() {   # migracja: dopisuje COMPOSE_PROFILES, jeśli go brak; wypisuje tryb
  [ -f .env ] || { echo unknown; return; }
  if ! env_profiles >/dev/null; then
    if usb_thread_detected; then
      set_env_profiles "$THREAD_PROFILE"
      echo "Plik .env: dopisano COMPOSE_PROFILES=$THREAD_PROFILE (dongle USB z otbr, jak dotąd)." >&2
    else
      set_env_profiles ""
      echo "Plik .env: dopisano pusty COMPOSE_PROFILES (bez dongla USB - radiem Thread będzie pudełko w sieci)." >&2
    fi
  fi
  thread_mode
}

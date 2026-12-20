#!/bin/bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Matter2Supla - instalacja jednym poleceniem:
#
#   curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash
#   curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash -s -- --web
#
# Albo w dwóch krokach (najpierw przeczytaj, co uruchamiasz):
#   curl -fsSLo m2s-install.sh https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh
#   less m2s-install.sh && sudo bash m2s-install.sh
#
# Co robi (i nic poza tym): sprawdza system (Debian, Ubuntu albo Raspberry Pi OS, 64-bit, nie WSL), doinstalowuje
# git, python3, curl i ca-certificates (dla --web również iproute2 i openssl), ustala najnowsze wydanie, pobiera je jako root do
# /opt/matter2supla (bez zapisu dla grupy i innych - tego wymagają skrypty hosta), sprawdza, że pobrał
# dokładnie ten tag, i uruchamia kreator host/wizard.sh z pobranej wersji. Kreator pyta i niczego nie zmienia
# do potwierdzenia. Istniejącej instalacji nie nadpisuje: proponuje aktualizację (host/update.sh) albo
# ponowne uruchomienie kreatora (z zachowaniem .env i danych).
#
# Opcje (przy `curl ... | sudo bash -s -- OPCJE`):
#   --web             pierwsza instalacja w przeglądarce (tymczasowy HTTPS, kod tylko w terminalu)
#   --edge            gałąź main (wersja rozwojowa) zamiast najnowszego wydania
#   --version=X.Y.Z   wybrane wydanie
#   --dir=ŚCIEŻKA     katalog instalacji (domyślnie /opt/matter2supla)
#   --update          istniejąca instalacja: od razu aktualizacja (host/update.sh)
#   --yes             bez pytań (kreator też: --yes, wartości wykryte i z opcji)
#   pozostałe opcje trafiają do kreatora (lista: host/wizard.sh --help), np. --iface=eth0 --thread=box
# Kody wyjścia: 0 gotowe, 1 błąd (pobieranie, pakiety), 2 złe opcje, 3 system nieobsługiwany albo brak terminala,
# 4 przerwane; po uruchomieniu kreatora - jego kody.
#
# Cały skrypt jest w funkcji wywoływanej w ostatnim wierszu: przerwane pobieranie (`curl | bash`) nie wykona
# niczego w połowie.

m2s_bootstrap() {
  set -euo pipefail
  umask 022
  local repo_url="${M2S_REPO_URL:-https://github.com/enclude/matter2supla-linux-device.git}"
  local api_url="${M2S_API_URL:-https://api.github.com/repos/enclude/matter2supla-linux-device/releases/latest}"
  local fs_root="${M2S_FS_ROOT:-}" proc="${M2S_PROC:-/proc}"
  local dir=/opt/matter2supla edge=0 version="" update=0 yes=0 tty=0 web=0 arg
  local -a wizard_args=()
  for arg in "$@"; do
    case "$arg" in
      --edge) edge=1 ;;
      --version=*) version="${arg#*=}"; version="${version#v}"
                   [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Wersja: X.Y.Z" >&2; return 2; } ;;
      --dir=/*) dir="${arg#*=}"; [[ "$dir" =~ ^/[A-Za-z0-9._/-]+$ && "$dir" != *..* ]] || { echo "Zły katalog" >&2; return 2; } ;;
      --update) update=1 ;;
      --web) web=1 ;;
      --yes|-y) yes=1; wizard_args+=(--yes) ;;
      -h|--help) echo "Opis i opcje: początek pliku install.sh w repozytorium enclude/matter2supla-linux-device."; return 0 ;;
      --*) wizard_args+=("$arg") ;;
      *) echo "Nieznany argument: $(printf '%s' "$arg" | LC_ALL=C tr -c 'A-Za-z0-9=:/._-' '?')" >&2; return 2 ;;
    esac
  done
  dir="${dir%/}"
  if [ "$web" = 1 ]; then
    if [ "$update" = 1 ] || [ "${#wizard_args[@]}" -ne 0 ]; then
      echo "Przy --web wybierz ustawienia w przeglądarce. Nie łącz tej opcji z --update, --yes ani opcjami kreatora." >&2
      return 2
    fi
    wizard_args+=(--web)
  fi

  say() { printf '%s\n' "$*"; }
  fail() { echo "BŁĄD: $1" >&2; return "${2:-1}"; }
  if [ "$yes" = 0 ] && { exec 3<>/dev/tty; } 2>/dev/null; then tty=1; fi
  ask_yes() {   # ask_yes "pytanie" t|n; przy --yes odpowiedź domyślna (bez przejścia na main „po cichu”)
    local reply
    [ "$yes" = 1 ] && { [ "$2" = t ]; return; }
    [ "$tty" = 1 ] || return 1
    printf '%s (%s) ' "$1" "$([ "$2" = t ] && echo T/n || echo t/N)" >&3
    IFS= read -r reply <&3 || return 1
    case "${reply:-$2}" in t|T|tak|TAK|y|Y|yes) return 0 ;; *) return 1 ;; esac
  }
  git_root() { git -c core.hooksPath=/dev/null -c core.fsmonitor= -c safe.directory="*" "$@" </dev/null; }

  say "Matter2Supla - instalacja"
  [ "$(id -u)" -eq 0 ] || fail "uruchom przez sudo (curl ... | sudo bash)" 3
  [ "$(uname -s)" = Linux ] || fail "potrzebny Linux" 3
  if [ -n "${WSL_DISTRO_NAME:-}" ] || grep -qiE 'microsoft|wsl' "$proc/sys/kernel/osrelease" 2>/dev/null; then
    fail "to jest WSL. Bramka wymaga prawdziwego Linuksa w sieci lokalnej (Raspberry Pi, mini-PC, maszyna
       wirtualna z mostkowaną kartą sieciową): NAT w WSL2 psuje mDNS, multicast i IPv6, bez których Matter nie działa." 3
  fi
  if [ -e "$fs_root/.dockerenv" ]; then
    fail "to jest kontener Dockera - bramka sama uruchamia kontenery i potrzebuje sieci hosta; instaluj na hoście." 3
  fi
  local os_id="" os_like="" os_name="" arch=""
  if [ -r "$fs_root/etc/os-release" ]; then
    os_id="$(sed -n 's/^ID=//p' "$fs_root/etc/os-release" | tr -d '"' | head -1)"
    os_like="$(sed -n 's/^ID_LIKE=//p' "$fs_root/etc/os-release" | tr -d '"' | head -1)"
    os_name="$(sed -n 's/^PRETTY_NAME=//p' "$fs_root/etc/os-release" | tr -d '"' | head -1)"
  fi
  case " $os_id $os_like " in
    *" debian "*|*" ubuntu "*|*" raspbian "*) ;;
    *) fail "system ${os_name:-nieznany} nie jest obsługiwany przez instalację jednym poleceniem (Debian, Ubuntu,
       Raspberry Pi OS). Instalacja ręczna: https://enclude.github.io/matter2supla-linux-device/pierwsze-kroki/instalacja/" 3 ;;
  esac
  arch="$(dpkg --print-architecture 2>/dev/null || true)"
  case "$arch" in
    amd64|arm64) ;;
    *) fail "architektura ${arch:-nieznana}: potrzebny system 64-bitowy (amd64 albo arm64; na Raspberry Pi -
       Raspberry Pi OS 64-bit)" 3 ;;
  esac
  say "System: ${os_name:-$os_id} ($arch)"
  if [ "$web" = 1 ] && [ "$tty" != 1 ]; then
    fail "kod dostępu do instalatora WWW wymaga terminala. Przy SSH dodaj -t." 3
  fi

  # Istniejąca instalacja: nic nie nadpisujemy.
  if [ -e "$dir" ] || [ -L "$dir" ]; then
    if [ ! -d "$dir/.git" ] || [ ! -f "$dir/host/install.sh" ]; then
      fail "$dir już istnieje i nie jest instalacją bramki z repozytorium git - nie ruszam go. Wybierz inny katalog
       (--dir=...) albo przenieś ten." 3
    fi
    if [ ! -f "$dir/host/wizard.sh" ]; then
      fail "w $dir jest starsza instalacja (bez kreatora, wersja 0.5.x lub starsza). Przejście na nową wersję to
       jednorazowe przeniesienie danych - NIE samo host/update.sh. Opis: dokumentacja, Aktualizacje ->
       „Aktualizacja z wersji 0.5.x i starszych” (https://enclude.github.io/matter2supla-linux-device/instrukcja/aktualizacje/)." 3
    fi
    if [ "$web" = 1 ]; then
      [ ! -e "$dir/.env" ] && [ ! -L "$dir/.env" ] || fail "bramka jest już zainstalowana. Otwórz zwykły panel bramki na porcie 8099." 3
      [ -f "$dir/host/web-installer.py" ] || fail "ta wersja nie ma kreatora WWW. Uruchom kreator w terminalu lub wybierz nowsze wydanie." 3
      exec "$dir/host/wizard.sh" --web
    fi
    say "Bramka jest już zainstalowana w $dir ($(git_root -C "$dir" describe --tags --always 2>/dev/null || echo "wersja nieznana"))."
    if [ "$update" = 1 ]; then
      say "Aktualizacja: host/update.sh (kopia zapasowa przed zmianą, wycofanie przy błędzie)."
      if [ "$yes" = 1 ]; then exec "$dir/host/update.sh" --yes; else exec "$dir/host/update.sh"; fi
    fi
    if [ "$tty" = 1 ]; then
      local choice
      printf '%s\n' "  1) aktualizacja do najnowszego wydania (sudo ./host/update.sh)" \
                    "  2) kreator ponownie - ustawienia, pudełko radiowe (.env, dane i parowania zostają)" \
                    "  3) nic nie rób" >&3
      printf 'Wybór [2]: ' >&3
      IFS= read -r choice <&3 || choice=3
      case "${choice:-2}" in
        1) exec "$dir/host/update.sh" ;;
        2) exec "$dir/host/wizard.sh" "${wizard_args[@]}" ;;
        *) say "Bez zmian."; return 4 ;;
      esac
    fi
    [ "$yes" = 1 ] || fail "brak terminala - uruchom w terminalu albo dodaj --yes (kreator) lub --update" 3
    exec "$dir/host/wizard.sh" "${wizard_args[@]}"
  fi
  [ "$yes" = 1 ] || [ "$tty" = 1 ] || fail "kreator potrzebuje terminala (pytania czyta z /dev/tty). Uruchom w terminalu
       albo bez pytań: curl ... | sudo bash -s -- --yes [opcje kreatora]" 3

  # Katalog nadrzędny: tylko root może w nim zmieniać wpisy (skrypty hosta sprawdzają to przy każdym uruchomieniu).
  local parent owner mode
  parent="$(dirname -- "$dir")"
  mkdir -p -- "$parent"
  owner="$(stat -c %u -- "$parent")"; mode="$(stat -c %a -- "$parent")"
  if { [ "$owner" != 0 ] && [ "$owner" != "$EUID" ]; } || [ $((8#$mode & 8#022)) -ne 0 ]; then
    fail "$parent nie należy wyłącznie do roota (właściciel $owner, prawa $mode) - wybierz inny katalog (--dir=...)" 3
  fi

  # Pakiety potrzebne przed kreatorem (Dockera instaluje host/install.sh po potwierdzeniu w kreatorze).
  local -a missing=()
  command -v git >/dev/null 2>&1 || missing+=(git)
  python3 -I -S -c 'import ctypes, tarfile, termios' >/dev/null 2>&1 || missing+=(python3)
  [ -e /etc/ssl/certs/ca-certificates.crt ] || missing+=(ca-certificates)
  command -v curl >/dev/null 2>&1 || missing+=(curl)
  if [ "$web" = 1 ]; then
    command -v openssl >/dev/null 2>&1 || missing+=(openssl)
    command -v ip >/dev/null 2>&1 || missing+=(iproute2)
  fi

  # Wersja: najnowsze wydanie z API GitHuba, awaryjnie najnowszy tag vX.Y.Z z repozytorium.
  local tag=""
  if [ "$edge" = 1 ]; then
    tag=main
  elif [ -n "$version" ]; then
    tag="v$version"
  else
    tag="$(curl -fsSL --retry 2 --connect-timeout 15 --max-time 60 -H "User-Agent: matter2supla" "$api_url" 2>/dev/null \
           | sed -n 's/^ *"tag_name": *"\(v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*\)".*/\1/p' | head -1 || true)"
    if [ -z "$tag" ] && command -v git >/dev/null 2>&1; then
      tag="$(git_root ls-remote --tags --refs "$repo_url" 'v*' 2>/dev/null | sed -n 's|.*refs/tags/\(v[0-9]*\.[0-9]*\.[0-9]*\)$|\1|p' \
             | sort -t. -k1,1V -k2,2n -k3,3n | tail -1 || true)"
    fi
    if [ -z "$tag" ]; then
      [ "$web" = 0 ] || fail "brak wersji do instalacji. Sprawdź połączenie z GitHubem lub podaj --version=X.Y.Z." 1
      ask_yes "Nie udało się ustalić najnowszego wydania (brak połączenia z GitHubem?). Zainstalować wersję rozwojową (main)?" n \
        || fail "brak wersji do instalacji - sprawdź połączenie z internetem albo podaj --version=X.Y.Z" 1
      tag=main
    fi
  fi

  say ""
  say "Plan:"
  [ "${#missing[@]}" -eq 0 ] || say "  - pakiety: ${missing[*]} (apt-get)"
  say "  - pobranie $([ "$tag" = main ] && echo "wersji rozwojowej (gałąź main)" || echo "wydania $tag") do $dir (właściciel root)"
  if [ "$web" = 1 ]; then
    say "  - uruchomienie instalatora WWW na czas konfiguracji. Instalację bramki zatwierdzisz w przeglądarce."
  else
    say "  - kreator: pytania o sieć, radio, panel i konto; zmiany w systemie dopiero po potwierdzeniu w kreatorze"
    ask_yes "Kontynuować?" t || { say "Przerwano - nic nie zostało zmienione."; return 4; }
  fi

  if [ "${#missing[@]}" -gt 0 ]; then
    command -v apt-get >/dev/null 2>&1 || fail "brak apt-get - zainstaluj ręcznie: ${missing[*]}" 1
    DEBIAN_FRONTEND=noninteractive apt-get update -qq </dev/null || fail "apt-get update nie powiódł się" 1
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}" </dev/null || fail "instalacja pakietów nie powiodła się" 1
  fi

  # Klon do katalogu tymczasowego obok docelowego, przeniesienie dopiero po sprawdzeniu.
  local tmp
  tmp="$(mktemp -d "$parent/.matter2supla-new.XXXXXX")"
  # shellcheck disable=SC2064   # ścieżka ustalona teraz
  trap "rm -rf -- '$tmp'" EXIT
  say "Pobieranie $repo_url ..."
  GIT_TERMINAL_PROMPT=0 git_root clone --quiet "$repo_url" "$tmp/repo" || fail "git clone nie powiódł się" 1
  if [ "$tag" != main ]; then
    git_root -C "$tmp/repo" rev-parse --verify --quiet "refs/tags/$tag^{commit}" >/dev/null \
      || fail "w repozytorium nie ma tagu $tag" 1
    git_root -C "$tmp/repo" checkout --quiet --detach "refs/tags/$tag" || fail "nie udało się przełączyć na $tag" 1
    [ "$(git_root -C "$tmp/repo" rev-parse HEAD)" = "$(git_root -C "$tmp/repo" rev-parse "refs/tags/$tag^{commit}")" ] \
      || fail "pobrane pliki nie odpowiadają tagowi $tag" 1
    [ "$(git_root -C "$tmp/repo" describe --tags --exact-match HEAD 2>/dev/null)" = "$tag" ] || fail "HEAD nie jest tagiem $tag" 1
  fi
  if [ "$web" = 1 ] && [ ! -f "$tmp/repo/host/web-installer.py" ]; then
    fail "wydanie $tag nie ma kreatora WWW. Wybierz wersję 0.12.0 lub nowszą albo instalację w terminalu." 3
  fi
  if [ ! -f "$tmp/repo/host/wizard.sh" ]; then
    say "Wydanie $tag nie ma jeszcze kreatora (jest od wersji 0.6.0)."
    ask_yes "Zainstalować zamiast niego wersję rozwojową (main)?" n || fail "wybierz --edge albo instalację ręczną (dokumentacja: Instalacja)" 3
    git_root -C "$tmp/repo" checkout --quiet main || fail "nie udało się przełączyć na main" 1
    tag=main
  fi
  say "Pobrano: $tag, commit $(git_root -C "$tmp/repo" rev-parse --short=12 HEAD) ($(git_root -C "$tmp/repo" log -1 --format=%cs HEAD))"
  chown -R 0:0 -- "$tmp/repo"
  chmod -R go-w -- "$tmp/repo"
  chmod 755 -- "$tmp/repo"
  mv -T -- "$tmp/repo" "$dir" || fail "nie udało się utworzyć $dir" 1
  rm -rf -- "$tmp"
  trap - EXIT
  say "Kod w $dir. Uruchamiam kreator."
  say ""
  exec "$dir/host/wizard.sh" "${wizard_args[@]}"
}

m2s_bootstrap "$@"

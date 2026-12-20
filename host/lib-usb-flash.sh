# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Funkcje kreatora. Nie uruchamiaj przy --yes. Dane do Wi-Fi nie trafiają do programu wgrywającego.

m2s_usb_program() (
  set -eu
  local tmp
  tmp="$(mktemp -d /tmp/m2s-usb.XXXXXXXX)" || exit 1
  trap 'rm -rf -- "$tmp"' EXIT
  cd "$tmp" || exit 1
  if ! python3 -I -m venv env >/dev/null 2>&1; then
    if [ "${4:-}" != --web-fd ]; then
      yesno "Do przygotowania esptool potrzebny jest pakiet python3-venv. Zainstalować go?" n || exit 4
    fi
    apt-get update && apt-get install -y python3-venv || exit 1
    python3 -I -m venv --clear env || exit 1
  fi
  out "Przygotowuję esptool 5.2.0 w tymczasowym środowisku Pythona."
  env/bin/python -I -m pip --isolated install --disable-pip-version-check --no-cache-dir -q 'esptool==5.2.0' || exit 1
  export M2S_CONFIGURED_PORTS
  M2S_CONFIGURED_PORTS="$(m2s_configured_ports)"
  if [ "${4:-}" = --web-fd ]; then
    env/bin/python -I "$DIR/host/flash-usb.py" "$@" </dev/null || exit $?
  else
    env/bin/python -I "$DIR/host/flash-usb.py" "$@" <&3 >&3 2>&3 || exit $?
  fi
)

m2s_usb_flash() {
  local port="$1" kind="$2" identity="$3" current i
  M2S_USB_FLASH_PORT=""
  [ "$TTY" = 1 ] && [ "$YES" = 0 ] || return 4
  [ -n "$identity" ] && [ "$(m2s_radio usb-identity "$port")" = "$identity" ] || return 1
  m2s_radio check "$port" >/dev/null || return 1
  m2s_usb_program "$port" "$kind" "$identity" || return $?
  # Po resecie USB może wrócić z innym numerem. Nie zgadujemy po kolejności.
  for i in {1..15}; do
    sleep 1
    current="$(m2s_radio usb-resolve "$identity" 2>/dev/null)" || continue
    m2s_radio check "$current" >/dev/null || return 1
    M2S_USB_FLASH_PORT="$current"
    if [ "$port" -ef "$current" ]; then M2S_USB_FLASH_PORT="$port"; fi
    return 0
  done
  echo "Po wgraniu nie znaleziono tego samego portu USB. Sprawdź podłączenie." >&2
  return 1
}

# Osobny proces uruchamiany wyłącznie przez kreator WWW. Zgoda na przygotowanie
# programatora nie potwierdza kasowania. O nie pyta flash-usb.py w sesji ROM.
if [[ "${BASH_SOURCE[0]}" = "$0" ]]; then
  set -euo pipefail
  [ "$#" = 5 ] && [ "$4" = --web-fd ] && [[ "$5" =~ ^[0-9]+$ ]] && [ -S "/proc/$$/fd/$5" ] || exit 2
  DIR="$(cd "$(dirname "$0")/.." && pwd)"
  cd "$DIR"
  . host/lib-safe-io.sh
  . host/lib-thread-mode.sh
  . host/lib-radio-box.sh
  [ ! -e .env ] && [ ! -L .env ] || exit 2
  m2s_require_safe_layout
  m2s_host_lock
  m2s_radio check "$1" >/dev/null
  [ "$(m2s_radio usb-identity "$1")" = "$3" ] || exit 1
  export DEBIAN_FRONTEND=noninteractive
  out() { echo "$*"; }
  m2s_usb_program "$@"
fi

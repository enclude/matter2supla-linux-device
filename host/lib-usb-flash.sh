# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Programowanie z kreatora i zmiana roli Thread z terminala. Dane Wi-Fi nie trafiają do argumentów programu.

m2s_usb_environment() {
  local runtime="$1" mode="$2"
  shift 2
  if ! python3 -I -m venv "$@" "$runtime" >/dev/null 2>&1; then
    if [ "$mode" != --web-fd ]; then
      yesno "Do przygotowania esptool potrzebny jest pakiet python3-venv. Zainstalować go?" n || return 4
    fi
    apt-get update && apt-get install -y python3-venv || return 1
    python3 -I -m venv --clear "$@" "$runtime" || return 1
  fi
  if [ "$runtime" = env ]; then
    out "Przygotowuję esptool 5.2.0 w tymczasowym środowisku Pythona."
  else
    out "Przygotowuję esptool 5.2.0 do wgrania i odzyskiwania."
  fi
  "$runtime/bin/python" -I -m pip --isolated install --disable-pip-version-check --no-cache-dir -q 'esptool==5.2.0'
}

m2s_usb_program() (
  set -eu
  local tmp
  tmp="$(mktemp -d /tmp/m2s-usb.XXXXXXXX)" || exit 1
  trap 'rm -rf -- "$tmp"' EXIT
  cd "$tmp" || exit 1
  m2s_usb_environment env "${4:-}" || exit $?
  export M2S_CONFIGURED_PORTS
  M2S_CONFIGURED_PORTS="$(m2s_configured_ports)" || exit 1
  if [ "${4:-}" = --web-fd ]; then
    env/bin/python -I "$DIR/host/flash-usb.py" "$@" </dev/null || exit $?
  else
    env/bin/python -I "$DIR/host/flash-usb.py" "$@" <&3 >&3 2>&3 || exit $?
  fi
)

m2s_usb_find_port() {
  local port="$1" identity="$2" current i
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

m2s_usb_flash() {
  local port="$1" kind="$2" identity="$3"
  M2S_USB_FLASH_PORT=""
  [ "$TTY" = 1 ] && [ "$YES" = 0 ] || return 4
  [ -n "$identity" ] && [ "$(m2s_radio usb-identity "$port")" = "$identity" ] || return 1
  m2s_radio check "$port" >/dev/null || return 1
  m2s_usb_program "$port" "$kind" "$identity" || return $?
  m2s_usb_find_port "$port" "$identity"
}

m2s_usb_migrate_or_restore() {
  local port="$1" identity="$3"
  M2S_USB_FLASH_PORT=""
  [ -t 3 ] || return 4
  [ "$EUID" = 0 ] && [[ "$identity" =~ ^[a-f0-9]{64}$ ]] || return 1
  [ "$(m2s_radio usb-identity "$port")" = "$identity" ] || return 1
  m2s_radio check "$port" >/dev/null || return 1
  (
    local mode="$4" backup="$5" runtime="${5}.esptool" tmp
    out() { printf '%s\n' "$*" >&3; }
    yesno() {
      local answer
      printf '%s [t/N] ' "$1" >&3
      IFS= read -r answer <&3 && [[ "$answer" =~ ^([tTyY]|[tT][aA][kK]|[yY][eE][sS])$ ]]
    }
    umask 077
    tmp="$(mktemp -d /tmp/m2s-usb.XXXXXXXX)" || exit 1
    trap 'rm -rf -- "$tmp"' EXIT
    cd "$tmp" || exit 1
    if [ "$mode" = --backup-dir ]; then
      yesno "Pobrać esptool do prywatnego katalogu tej migracji, aby odzyskiwanie działało bez internetu?" n || exit 4
      python3 -I -S "$DIR/host/flash-usb.py" --reserve-runtime "$backup" <&3 >&3 2>&3 || exit 1
      m2s_usb_environment "$runtime" "$mode" --copies <&3 >&3 2>&3 || exit $?
      python3 -I -S "$DIR/host/flash-usb.py" --seal-runtime "$backup" <&3 >&3 2>&3 || exit 1
    else
      python3 -I -S "$DIR/host/flash-usb.py" --check-runtime "$backup" <&3 >&3 2>&3 || exit 1
    fi
    export M2S_CONFIGURED_PORTS
    M2S_CONFIGURED_PORTS="$(m2s_configured_ports)" || exit 1
    "$runtime/bin/python" -I -B "$DIR/host/flash-usb.py" "$@" <&3 >&3 2>&3
  ) || return $?
  m2s_usb_find_port "$port" "$identity"
}

# Nadrzędny skrypt trzyma blokadę hosta, odkłada dane sieci i zwalnia port.
# fd 3 to terminal. Katalog kopii tworzy programator. Identyfikator ESP przechodzi potokiem.
m2s_usb_migrate_flash() {
  M2S_USB_FLASH_PORT=""
  case "${2:-}" in
    ot_rcp)
      [ "$#" = 5 ] && [[ "$5" =~ ^[a-f0-9]{12}$ ]] || return 1
      m2s_usb_migrate_or_restore "$1" "$2" "$3" --backup-dir "$4" --expect-box-fd 4 4< <(printf '%s\n' "$5")
      ;;
    thread-br)
      [ "$#" = 5 ] && [[ "$5" =~ ^[a-f0-9]{16}$ ]] || return 1
      m2s_usb_migrate_or_restore "$1" "$2" "$3" --backup-dir "$4" --expect-rcp-fd 4 4< <(printf '%s\n' "$5")
      ;;
    *) return 1 ;;
  esac
}

m2s_usb_restore_flash() {
  M2S_USB_FLASH_PORT=""
  [ "$#" = 3 ] || return 1
  m2s_usb_migrate_or_restore "$1" restore "$2" --restore-dir "$3"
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

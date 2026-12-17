# shellcheck shell=bash
# shellcheck disable=SC1111   # polskie cudzysłowy „…” w komunikatach są zamierzone
# shellcheck disable=SC2154,SC2034   # pola BOX_*, PROBE_* (printf -v w m2s_kv) i tablice M2S_PORT_* dla skryptów
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wspólne funkcje host/wizard.sh i host/radio-box.sh: porty szeregowe USB, pudełko radiowe przy kablu
# (Wi-Fi z konsoli, odcisk certyfikatu) i przejęcie pudełka przez panel łącznika z odciskiem odczytanym kablem.
# Właściwa praca - host/lib-radio-box.py (biblioteka standardowa Pythona); tu tylko wywołania i odczyt wyników.
#
# Hasła (Wi-Fi pudełka, panel) przechodzą do pomocnika wyłącznie potokiem z wbudowanego `printf` - nie ma ich
# w argumentach żadnego procesu ani w plikach. Wynik pomocnika (klucz=wartość) jest wczytywany do zmiennych
# po sprawdzeniu nazwy klucza, bez `eval`.
#
# Plik jest dołączany przez `source` (zmienna DIR = katalog projektu), sam niczego nie robi.

M2S_RADIO_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/lib-radio-box.py"

m2s_radio() {   # m2s_radio <polecenie> [argumenty]: pomocnik z limitem czasu
  timeout -k 5 "${M2S_RADIO_TIMEOUT:-900}" python3 -I -S "$M2S_RADIO_PY" "$@"
}

m2s_kv() {   # m2s_kv <przedrostek> <tekst klucz=wartość>: ustawia zmienne <przedrostek>_<klucz>
  local key value
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^[a-z_]{1,20}$ ]] || continue
    printf -v "${1}_${key}" '%s' "$value"
  done <<<"$2"
}

m2s_box_clear() {   # m2s_box_clear <przedrostek>: zeruje pola wyniku probe
  local key
  for key in firmware version chip id hostname wifi ip claimed window network role fingerprint https result; do
    printf -v "${1}_${key}" '%s' ""
  done
}

# --- porty --------------------------------------------------------------------------------------------

M2S_PORTS=()                      # porty urządzeń (np. /dev/ttyUSB0)
declare -A M2S_PORT_STABLE=()     # port -> ścieżka stała (by-id albo by-path; pusto, gdy jej nie ma)
declare -A M2S_PORT_USB=()        # port -> VID:PID
declare -A M2S_PORT_PRODUCT=()    # port -> producent i nazwa produktu
declare -A M2S_PORT_KIND=()       # port -> esp | zigbee-znp | zigbee-ezsp | other
declare -A M2S_PORT_BUSY=()       # port -> 1, gdy inny proces ma go otwartego
declare -A M2S_PORT_FW=()         # port -> thread-br | zigbee-rcp | ot_rcp | "" (po m2s_ports_probe)
declare -A M2S_PORT_INFO=()       # port -> opis firmware dla człowieka

m2s_ports_scan() {   # wypełnia tablice M2S_PORT_*
  local line port stable usb product kind busy
  M2S_PORTS=()
  M2S_PORT_STABLE=(); M2S_PORT_USB=(); M2S_PORT_PRODUCT=(); M2S_PORT_KIND=(); M2S_PORT_BUSY=(); M2S_PORT_FW=(); M2S_PORT_INFO=()
  command -v python3 >/dev/null 2>&1 || return 0
  while IFS= read -r line; do
    # Tabulator jest dla `read` białym znakiem (puste pola by się sklejały) - podział po znaku 0x1f.
    IFS=$'\x1f' read -r port stable usb product kind busy <<<"${line//$'\t'/$'\x1f'}"
    [ -n "$port" ] || continue
    M2S_PORTS+=("$port")
    M2S_PORT_STABLE[$port]="$stable"; M2S_PORT_USB[$port]="$usb"; M2S_PORT_PRODUCT[$port]="$product"
    M2S_PORT_KIND[$port]="$kind"; M2S_PORT_BUSY[$port]="$busy"; M2S_PORT_FW[$port]=""; M2S_PORT_INFO[$port]=""
  done < <(m2s_radio scan 2>/dev/null || true)
}

m2s_ports_probe() {   # rozpoznaje firmware płytek ESP: pudełko (konsola) albo ot_rcp (Spinel); zajętych nie rusza
  local port out
  for port in "${M2S_PORTS[@]}"; do
    [ "${M2S_PORT_KIND[$port]}" = esp ] || continue
    if [ "${M2S_PORT_BUSY[$port]}" = 1 ]; then
      M2S_PORT_INFO[$port]="używany przez inny program (np. otbr)"
      continue
    fi
    m2s_box_clear PROBE
    if out="$(m2s_radio probe "$port" 2>/dev/null)"; then
      m2s_kv PROBE "$out"
      M2S_PORT_FW[$port]="$PROBE_firmware"
      M2S_PORT_INFO[$port]="pudełko $PROBE_firmware $PROBE_version ($PROBE_chip), id $PROBE_id"
    elif out="$(m2s_radio rcp "$port" 2>/dev/null)"; then
      m2s_kv PROBE "$out"
      M2S_PORT_FW[$port]=ot_rcp
      M2S_PORT_INFO[$port]="ot_rcp: ${PROBE_rcp:-?}"
    else
      M2S_PORT_INFO[$port]="płytka bez firmware pudełka ani ot_rcp (albo inny firmware)"
    fi
  done
}

m2s_port_label() {   # m2s_port_label <port>: jeden wiersz opisu dla człowieka
  local port="$1" text
  text="$port"
  [ -n "${M2S_PORT_STABLE[$port]}" ] && text="$text (${M2S_PORT_STABLE[$port]##*/})"
  text="$text - ${M2S_PORT_PRODUCT[$port]:--} [${M2S_PORT_USB[$port]:-?}]"
  [ -n "${M2S_PORT_INFO[$port]}" ] && text="$text: ${M2S_PORT_INFO[$port]}"
  printf '%s' "$text"
}

m2s_port_path() {   # m2s_port_path <port>: ścieżka do zapisania w .env (stała, jeśli jest)
  printf '%s' "${M2S_PORT_STABLE[$1]:-$1}"
}

# --- pudełko przy kablu ---------------------------------------------------------------------------------

m2s_box_probe() {   # m2s_box_probe <port>: pola BOX_* z polecenia status; kod 0 = pudełko odpowiada
  local out
  m2s_box_clear BOX
  out="$(m2s_radio probe "$1")" || return $?
  m2s_kv BOX "$out"
}

m2s_box_wifi() {   # m2s_box_wifi <port> <nazwa sieci> <hasło>: Wi-Fi z konsoli; pola BOX_* po połączeniu
  # Argumenty funkcji to zmienne powłoki, nie argumenty procesu; do pomocnika tylko potokiem.
  local out rc=0
  m2s_box_clear BOX
  out="$(printf '%s\n%s\n' "$2" "$3" | m2s_radio wifi "$1")" || rc=$?
  m2s_kv BOX "$out"
  return "$rc"
}

m2s_box_claim_window() {   # m2s_box_claim_window <port>: otwiera okno przejęcia z konsoli (fizyczny dostęp)
  local out
  out="$(m2s_radio claim-window "$1")" || return $?
  m2s_box_clear BOX
  m2s_kv BOX "$out"
}

# --- panel łącznika --------------------------------------------------------------------------------------

m2s_panel_url() {   # adres panelu na tym hoście: z config/devices.yaml (web.host, web.port) i M2S_WEB_TLS
  if [ -n "${M2S_PANEL_URL:-}" ]; then printf '%s' "$M2S_PANEL_URL"; return; fi
  local yaml host port tls scheme=https
  yaml="$(m2s_bridge_read config/devices.yaml 2>/dev/null || true)"
  host="$(sed -n '/^web:/,/^[a-z]/ s/^  host: *//p' <<<"$yaml" | head -1 | tr -d "\"' ")"
  port="$(sed -n '/^web:/,/^[a-z]/ s/^  port: *//p' <<<"$yaml" | head -1 | tr -d "\"' ")"
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || port=8099
  tls="$(m2s_env_get M2S_WEB_TLS 2>/dev/null | tr '[:upper:]' '[:lower:]' || true)"
  case "$tls" in off|0|no|false|nie|http) scheme=http ;; esac
  case "${host:-127.0.0.1}" in
    # Pętla zwrotna (także przy nasłuchu na wszystkich adresach): zwykły HTTP jest tu dozwolony.
    127.0.0.1|localhost|::1|0.0.0.0|::) printf 'http://127.0.0.1:%s' "$port" ;;
    *:*) printf '%s://[%s]:%s' "$scheme" "$host" "$port" ;;
    *) printf '%s://%s:%s' "$scheme" "$host" "$port" ;;
  esac
}

m2s_panel() {   # m2s_panel <hasło> <polecenie> [argumenty]: pomocnik panelu, hasło potokiem
  local password="$1"; shift
  printf '%s\n' "$password" | m2s_radio "$1" "$(m2s_panel_url)" "${@:2}"
}

m2s_box_adopt() {   # m2s_box_adopt <hasło panelu> <id> <odcisk z konsoli> [port]
  # Przejęcie z odciskiem odczytanym kablem: łącznik przypina certyfikat tylko wtedy, gdy pod adresem pudełka
  # w sieci odpowiada dokładnie ten certyfikat (zamiast zaufania przy pierwszym kontakcie). Okno przejęcia
  # (15 min od startu pudełka) otwiera się ponownie z konsoli, jeśli pudełko jest jeszcze przy kablu.
  local password="$1" id="$2" fp="$3" port="${4:-}" out rc=0
  if [ -n "$port" ] && [ -e "$port" ] && m2s_box_probe "$port" 2>/dev/null && [ "$BOX_id" = "$id" ] \
      && [ "$BOX_claimed" = 0 ] && [ "${BOX_window:-0}" -lt 120 ]; then
    m2s_box_claim_window "$port" >/dev/null 2>&1 || true
  fi
  out="$(m2s_panel "$password" panel-adopt "$id" "$fp")" || rc=$?
  m2s_kv ADOPT "$out"
  return "$rc"
}

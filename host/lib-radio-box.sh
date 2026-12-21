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
    [[ "$key" =~ ^[a-z_][a-z0-9_]{0,19}$ ]] || continue
    printf -v "${1}_${key}" '%s' "$value"
  done <<<"$2"
}

m2s_box_clear() {   # m2s_box_clear <przedrostek>: zeruje pola wyniku probe
  local key
  for key in firmware version chip id hostname wifi ip claimed window network role fingerprint https result rcp busy; do
    printf -v "${1}_${key}" '%s' ""
  done
}

# --- porty --------------------------------------------------------------------------------------------

M2S_PORTS=()                      # porty urządzeń (np. /dev/ttyUSB0)
declare -A M2S_PORT_STABLE=()     # port -> ścieżka stała (by-id albo by-path; pusto, gdy jej nie ma)
declare -A M2S_PORT_USB=()        # port -> VID:PID
declare -A M2S_PORT_PRODUCT=()    # port -> producent i nazwa produktu
declare -A M2S_PORT_KIND=()       # port -> esp | zigbee-znp | zigbee-ezsp | other
declare -A M2S_PORT_BUSY=()       # port -> 0 wolny, 1 otwarty przez inny proces, 2 używany przez tę instalację,
                                  #         3 nie da się sprawdzić (nie root); niewolnych porty nie otwieramy
declare -A M2S_PORT_WHO=()        # port -> kto go trzyma (proces, pid, kontener) albo klucze z .env
declare -A M2S_PORT_FW=()         # port -> thread-br | zigbee-ncp | zigbee-rcp | ot_rcp | "" (po m2s_ports_probe)
declare -A M2S_PORT_CHIP=()       # port -> esp32c5 | esp32c6 | esp32h2 | "" (rodzaj podany przez firmware)
declare -A M2S_PORT_CLAIMED=()    # port -> 0 | 1 | "" (czy pudełko ma właściciela)
declare -A M2S_PORT_NETWORK=()    # port -> 0 | 1 | "" (czy pudełko ma sieć Thread/Zigbee)
declare -A M2S_PORT_INFO=()       # port -> opis firmware dla człowieka

m2s_configured_ports() {   # wiersze KLUCZ=ścieżka: porty radiowe, których używa ta instalacja (z .env)
  [ -f "${DIR:-.}/.env" ] || return 0
  local files profiles key default value
  files="$(m2s_env_get COMPOSE_FILE 2>/dev/null || true)"
  profiles="$(m2s_env_get COMPOSE_PROFILES 2>/dev/null || true)"
  # Jak docker compose: pusta wartość w .env = ścieżka domyślna z plików compose.
  for key in RCP_DEVICE ZIGBEE_RCP_DEVICE ZIGBEE_DEVICE; do
    case "$key" in
      RCP_DEVICE) [[ ",$profiles," == *,usb-thread,* ]] || continue; default=/dev/thread-rcp ;;
      ZIGBEE_RCP_DEVICE) [[ "$files" == *zigbee-esp* ]] || continue; default=/dev/zigbee-rcp ;;
      ZIGBEE_DEVICE) [[ "$files" == *zigbee-usb* || "$files" == *zigbee-ncp-usb* ]] || continue; default=/dev/zigbee ;;
    esac
    value="$(m2s_env_get "$key" 2>/dev/null || true)"
    printf '%s=%s\n' "$key" "${value:-$default}"
  done
  return 0
}

m2s_ports_scan() {   # wypełnia tablice M2S_PORT_*; portów nie otwiera
  local line port stable usb product kind busy who configured
  M2S_PORTS=()
  M2S_PORT_STABLE=(); M2S_PORT_USB=(); M2S_PORT_PRODUCT=(); M2S_PORT_KIND=(); M2S_PORT_BUSY=(); M2S_PORT_WHO=()
  M2S_PORT_FW=(); M2S_PORT_INFO=(); M2S_PORT_CHIP=(); M2S_PORT_CLAIMED=(); M2S_PORT_NETWORK=()
  command -v python3 >/dev/null 2>&1 || return 0
  configured="$(m2s_configured_ports)"
  while IFS= read -r line; do
    # Tabulator jest dla `read` białym znakiem (puste pola by się sklejały) - podział po znaku 0x1f.
    IFS=$'\x1f' read -r port stable usb product kind busy who <<<"${line//$'\t'/$'\x1f'}"
    [ -n "$port" ] || continue
    M2S_PORTS+=("$port")
    M2S_PORT_STABLE[$port]="$stable"; M2S_PORT_USB[$port]="$usb"; M2S_PORT_PRODUCT[$port]="$product"
    M2S_PORT_KIND[$port]="$kind"; M2S_PORT_BUSY[$port]="${busy:-3}"; M2S_PORT_WHO[$port]="$who"
    M2S_PORT_FW[$port]=""; M2S_PORT_INFO[$port]="$(m2s_port_busy_text "$port")"
    M2S_PORT_CHIP[$port]=""; M2S_PORT_CLAIMED[$port]=""; M2S_PORT_NETWORK[$port]=""
  done < <(M2S_CONFIGURED_PORTS="$configured" m2s_radio scan 2>/dev/null || true)
}

m2s_port_busy_text() {   # m2s_port_busy_text <port>: dlaczego port jest pominięty (pusto, gdy wolny)
  case "${M2S_PORT_BUSY[$1]}" in
    1) printf 'zajęty przez %s - pomijam, nie otwieram' "${M2S_PORT_WHO[$1]:-inny program}" ;;
    2) printf 'używany przez tę instalację (%s w .env) - pomijam; sprawdzisz go, podając go jawnie (--port=)' "${M2S_PORT_WHO[$1]}" ;;
    3) printf 'nie da się sprawdzić, czy jest wolny (uruchom przez sudo) - pomijam' ;;
  esac
}

m2s_ports_probe() {   # rozpoznaje firmware wolnych płytek ESP: ot_rcp (Spinel, najpierw) albo pudełko (konsola)
  local port out rc chip
  # Bez listy radio-box.sh sprawdza wszystkie wolne porty. Kreator podaje tylko wybrane.
  if [ "$#" -eq 0 ]; then set -- "${M2S_PORTS[@]}"; fi
  for port in "$@"; do
    [ "${M2S_PORT_KIND[$port]}" = esp ] || continue
    [ "${M2S_PORT_BUSY[$port]}" = 0 ] || continue
    m2s_box_clear PROBE
    rc=0
    out="$(m2s_radio identify "$port" 2>/dev/null)" || rc=$?
    m2s_kv PROBE "$out"
    M2S_PORT_FW[$port]=""; M2S_PORT_CHIP[$port]=""; M2S_PORT_CLAIMED[$port]=""; M2S_PORT_NETWORK[$port]=""
    if [ "$rc" = 7 ] || [ "$rc" = 8 ]; then
      M2S_PORT_BUSY[$port]=$((rc == 7 ? 1 : 3)); M2S_PORT_WHO[$port]="$PROBE_busy"
      M2S_PORT_INFO[$port]="$(m2s_port_busy_text "$port")"
    elif [ "$rc" = 0 ] && [ "$PROBE_firmware" = ot_rcp ]; then
      M2S_PORT_FW[$port]=ot_rcp
      M2S_PORT_CHIP[$port]="$PROBE_chip"
      M2S_PORT_INFO[$port]="ot_rcp: ${PROBE_rcp:-?}"
    elif [ "$rc" = 0 ]; then
      M2S_PORT_FW[$port]="$PROBE_firmware"
      M2S_PORT_CLAIMED[$port]="$PROBE_claimed"
      M2S_PORT_NETWORK[$port]="$PROBE_network"
      chip="${PROBE_chip,,}"; chip="${chip//-/}"
      case "$chip" in esp32c5|esp32c6|esp32h2) M2S_PORT_CHIP[$port]="$chip" ;; esac
      M2S_PORT_INFO[$port]="pudełko $PROBE_firmware $PROBE_version ($PROBE_chip), id $PROBE_id"
    elif [ "$rc" = 3 ]; then
      M2S_PORT_INFO[$port]="stan firmware nieustalony (brak odpowiedzi na Spinel i status)"
    else
      M2S_PORT_INFO[$port]="stan firmware nieustalony (błąd odczytu portu)"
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

m2s_box_wifi() {   # m2s_box_wifi <port> <nazwa sieci> <hasło> <id> <odcisk>: Wi-Fi z konsoli; pola BOX_* po połączeniu
  # Argumenty funkcji to zmienne powłoki, nie argumenty procesu; do pomocnika tylko potokiem.
  local out rc=0
  m2s_box_clear BOX
  out="$(printf '%s\n%s\n' "$2" "$3" | m2s_radio wifi "$1" "$4" "$5")" || rc=$?
  m2s_kv BOX "$out"
  return "$rc"
}

m2s_box_claim_window() {   # m2s_box_claim_window <port> <id> <odcisk>: otwiera okno przejęcia z konsoli (fizyczny dostęp)
  local out
  out="$(m2s_radio claim-window "$1" "$2" "$3")" || return $?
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
    m2s_box_claim_window "$port" "$id" "$fp" >/dev/null 2>&1 || true
  fi
  out="$(m2s_panel "$password" panel-adopt "$id" "$fp")" || rc=$?
  m2s_kv ADOPT "$out"
  return "$rc"
}

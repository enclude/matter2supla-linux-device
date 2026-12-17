#!/bin/sh
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Uruchamia supla-device i restartuje go, gdy łącznik zapisze nową konfigurację
# (np. po automatycznym dopisaniu kanału). Czeka też, aż konfiguracja w ogóle powstanie.
#
# Ochrona tożsamości SUPLA: supla-device bez pliku guid_auth.yaml po cichu tworzy nowy GUID i AuthKey,
# czyli NOWE urządzenie w SUPLA Cloud - bez historii, nazw, scen i powiadomień starego. Dlatego po
# pierwszym ustaleniu tożsamości jej odcisk (skrót GUID, bez AuthKey) trafia do pliku obok konfiguracji
# (config/supla/identity.json, poza katalogiem danych). Gdy odcisk jest zapisany, a guid_auth.yaml
# zniknął albo jest uszkodzony (np. utracony wolumen, nieudane odtworzenie), supla-device NIE startuje,
# dopóki plik nie wróci z kopii albo użytkownik świadomie nie poprosi w panelu o nową tożsamość
# (plik config/supla/new-identity z odciskiem zapamiętanej tożsamości). Stan dla panelu:
# config/supla/identity-status.json. Pierwsze uruchomienie (bez odcisku) działa jak dotąd, a istniejący
# guid_auth.yaml bez odcisku (dotychczasowe instalacje, odtworzenie, import kopii z ESP) jest przyjmowany.
CONFIG="${SUPLA_CONFIG:-/etc/supla-device/supla-device.yaml}"
CONFIG_DIR="$(dirname "$CONFIG")"
STATE_DIR="${SUPLA_STATE_DIR:-/var/lib/supla-device}"
GUID_FILE="$STATE_DIR/guid_auth.yaml"
MARKER="$CONFIG_DIR/identity.json"
STATUS="$CONFIG_DIR/identity-status.json"
NEW_REQUEST="$CONFIG_DIR/new-identity"
GUARD_RETRY_SEC="${M2S_IDENTITY_RETRY_SEC:-5}"
# Rozszerzenie m2s_device (supla-device/extensions/m2s_device): opcja `m2s` z pliku konfiguracji
# oraz katalog na raport konfliktu kanałów (conflict-report.json) i stan rejestracji (supla-status.json).
# Odrzucona rejestracja nie kończy procesu - supla-device sam ponawia ją co 1-60 s, bez restartu tutaj.
export M2S_SUPLA_CONFIG="$CONFIG"
export M2S_SUPLA_STATUS_DIR="$CONFIG_DIR"
CHILD=""
LAST_STATUS=""

stop_child() {
    if [ -n "$CHILD" ] && kill -0 "$CHILD" 2>/dev/null; then
        kill -TERM "$CHILD" 2>/dev/null
        wait "$CHILD" 2>/dev/null
    fi
    CHILD=""
}
trap 'stop_child; exit 0' TERM INT

checksum() { cksum "$CONFIG" 2>/dev/null || echo none; }

guid_fingerprint() {
    # 16 znaków szesnastkowych SHA-256 z GUID; nic, gdy pliku nie ma albo nie ma w nim GUID i AuthKey.
    [ -s "$GUID_FILE" ] || return 1
    guid="$(sed -n 's/^[[:space:]]*guid[[:space:]]*:[[:space:]]*["'"'"']\{0,1\}\([0-9A-Fa-f]\{32\}\)["'"'"']\{0,1\}[[:space:]]*$/\1/p' "$GUID_FILE" | head -n 1 | tr 'a-f' 'A-F')"
    auth="$(sed -n 's/^[[:space:]]*authkey[[:space:]]*:[[:space:]]*["'"'"']\{0,1\}[0-9A-Fa-f]\{32\}["'"'"']\{0,1\}[[:space:]]*$/x/p' "$GUID_FILE" | head -n 1)"
    [ -n "$guid" ] && [ -n "$auth" ] || return 1
    printf '%s' "$guid" | sha256sum | cut -c1-16
}

marker_fingerprint() {
    sed -n 's/.*"fingerprint"[[:space:]]*:[[:space:]]*"\([0-9a-f]\{16\}\)".*/\1/p' "$MARKER" 2>/dev/null | head -n 1
}

write_file() {  # zapis atomowy; błąd (np. katalog tylko do odczytu) zgłasza kodem wyjścia
    printf '%s\n' "$2" > "$1.tmp" 2>/dev/null && mv -f "$1.tmp" "$1" 2>/dev/null
}

set_status() {  # set_status <stan> <odcisk> <oczekiwany> <opis>; zapis tylko przy zmianie
    [ "$LAST_STATUS" = "$1|$2|$3" ] && return 0
    if write_file "$STATUS" "{\"state\": \"$1\", \"fingerprint\": \"$2\", \"expected\": \"$3\", \"message\": \"$4\", \"time\": $(date +%s)}"; then
        LAST_STATUS="$1|$2|$3"
    elif [ -z "$LAST_STATUS" ]; then
        LAST_STATUS="$1|$2|$3"
        echo "supla: UWAGA - nie można zapisać $STATUS (katalog tylko do odczytu?) - panel nie pokaże stanu tożsamości SUPLA"
    fi
}

remember() {  # remember <odcisk>: zapis odcisku tożsamości
    if write_file "$MARKER" "{\"fingerprint\": \"$1\", \"since\": $(date +%s)}"; then
        return 0
    fi
    echo "supla: UWAGA - nie można zapisać $MARKER - ochrona tożsamości SUPLA nie działa (sprawdź, czy config/supla jest podłączony do zapisu i należy do uid 1000)"
    return 1
}

move_damaged() {  # uszkodzonego pliku nie nadpisujemy: zostaje obok pod inną nazwą
    if [ -e "$GUID_FILE" ]; then
        aside="$GUID_FILE.uszkodzony-$(date +%Y%m%d-%H%M%S)"
        mv -f "$GUID_FILE" "$aside" && echo "supla: uszkodzony guid_auth.yaml przeniesiony do $aside"
    fi
}

REFUSED_AT=""
identity_guard() {
    # 0 - można uruchomić supla-device, 1 - start wstrzymany (tożsamość zapamiętana, a pliku nie ma).
    fp="$(guid_fingerprint)" || fp=""
    expected="$(marker_fingerprint)"
    if [ -n "$fp" ]; then
        REFUSED_AT=""
        rm -f "$NEW_REQUEST" 2>/dev/null
        if [ -z "$expected" ]; then
            remember "$fp" && echo "supla: tożsamość SUPLA zapamiętana (odcisk $fp)"
            set_status adopted "$fp" "" "Tozsamosc SUPLA zapamietana"
        elif [ "$fp" != "$expected" ]; then
            echo "supla: UWAGA - guid_auth.yaml ma inną tożsamość SUPLA niż zapamiętana ($expected -> $fp)."
            echo "supla: plik pochodzi z odtworzonej albo zaimportowanej kopii - przyjmuję go; w SUPLA Cloud to urządzenie z tamtej kopii."
            remember "$fp"
            set_status changed "$fp" "$expected" "Tozsamosc SUPLA zmieniona przez plik guid_auth.yaml z kopii"
        else
            set_status ok "$fp" "$expected" ""
        fi
        return 0
    fi
    if [ -z "$expected" ]; then
        # Pierwsze uruchomienie: supla-device utworzy tożsamość, odcisk zapisze pętla nadzoru.
        move_damaged
        set_status new "" "" "Nowa tozsamosc SUPLA - pierwsze uruchomienie"
        return 0
    fi
    if [ -f "$NEW_REQUEST" ] && [ "$(head -c 64 "$NEW_REQUEST" | tr -d '[:space:]')" = "$expected" ]; then
        echo "supla: na prośbę z panelu tworzona jest NOWA tożsamość SUPLA (poprzednia: $expected) - w SUPLA Cloud powstanie nowe urządzenie."
        move_damaged
        rm -f "$NEW_REQUEST" "$MARKER"
        REFUSED_AT=""
        set_status new "" "$expected" "Nowa tozsamosc SUPLA na prosbe z panelu"
        return 0
    fi
    rm -f "$NEW_REQUEST" 2>/dev/null   # zlecenie dla innej tożsamości jest nieważne
    now="$(date +%s)"
    if [ -z "$REFUSED_AT" ] || [ $((now - REFUSED_AT)) -ge 1800 ]; then
        REFUSED_AT="$now"
        what="brak pliku guid_auth.yaml"
        [ -e "$GUID_FILE" ] && what="plik guid_auth.yaml jest uszkodzony"
        echo "supla: ODMOWA STARTU - tożsamość SUPLA tej bramki jest zapamiętana (odcisk $expected), a $what."
        echo "supla: start utworzyłby NOWE urządzenie w SUPLA Cloud, bez historii, scen i powiadomień starego."
        echo "supla: odtwórz guid_auth.yaml z kopii (panel: System, Tożsamość SUPLA; albo sudo ./host/restore.sh --identity-only <kopia>)"
        echo "supla: albo świadomie utwórz nową tożsamość w panelu. Do tego czasu supla-device nie działa."
    fi
    state=missing
    [ -e "$GUID_FILE" ] && state=damaged
    set_status "$state" "" "$expected" "Brak tozsamosci SUPLA - start wstrzymany"
    return 1
}

WAITING=0
while :; do
    if [ ! -s "$CONFIG" ]; then
        [ "$WAITING" = 0 ] && echo "supla: czekam na $CONFIG (powstanie po dodaniu pierwszego urządzenia)"
        WAITING=1
        sleep 2 & wait $!
        continue
    fi
    WAITING=0
    if ! identity_guard; then
        sleep "$GUARD_RETRY_SEC" & wait $!
        continue
    fi
    SUM="$(checksum)"
    echo "supla: start supla-device"
    supla-device-linux -c "$CONFIG" "$@" &
    CHILD=$!
    TRACK=1
    while kill -0 "$CHILD" 2>/dev/null; do
        sleep 2 & wait $!
        if [ "$TRACK" = 1 ] && [ ! -s "$MARKER" ] && fp="$(guid_fingerprint)"; then
            # Tożsamość utworzona przez supla-device przy pierwszym starcie (albo po zgodzie z panelu);
            # jedna próba zapisu na uruchomienie.
            TRACK=0
            remember "$fp" && echo "supla: tożsamość SUPLA zapamiętana (odcisk $fp)"
            set_status ok "$fp" "$fp" ""
        fi
        if [ "$(checksum)" != "$SUM" ]; then
            echo "supla: konfiguracja zmieniona - restart supla-device"
            stop_child
            break
        fi
    done
    if [ -n "$CHILD" ]; then
        wait "$CHILD"; echo "supla: supla-device zakończył pracę (kod $?) - ponowny start za 5 s"
        CHILD=""
        sleep 5 & wait $!
    fi
done

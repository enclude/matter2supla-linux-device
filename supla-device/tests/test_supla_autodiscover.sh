#!/bin/sh
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

set -eu

image="${1:-m2s-supla-autodiscover:build}"
test_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
docker run --rm -i --pull=never --network=none \
  --add-host cache.supla.org:127.0.0.1 \
  --add-host private.example.invalid:127.0.0.1 \
  -v "$test_dir:/tests:ro" --entrypoint sh "$image" -se <<'CONTAINER'
# Kompilacja z tym samym SDK i rozszerzeniami co właściwa binarka.
flags=CMakeFiles/supla-device-linux.dir/flags.make
defines=$(sed -n 's/^CXX_DEFINES = //p' "$flags")
includes=$(sed -n 's/^CXX_INCLUDES = //p' "$flags")
# shellcheck disable=SC2086
c++ $defines $includes -std=c++17 /tests/supla_autodiscover_fixture.cpp -o /tmp/cache-fixture \
  -Wl,--start-group libsupladevicelib.a libsuplalinuxlib.a -Wl,--end-group \
  _deps/mqttc-build/libmqttc.a -lyaml-cpp -lssl -lcrypto -ldl -lcurl
testdir=$(mktemp -d)
cfg="$testdir/config.yaml"
mkdir "$testdir/state"

guid() {
  printf 'guid: "%s"\nauthkey: "1234567890aabbccddeeff1234567890"\n' "$1" > "$testdir/state/guid_auth.yaml"
}

config() {
  cat > "$cfg" <<YAML
name: Test autodiscover
state_files_path: $testdir/state
supla:
  server: '$1'
  mail: '$2'
mqtt:
  host: 127.0.0.1
  port: 1883
  use_ssl: false
channels:
- type: VirtualRelay
  name: Przekaźnik testowy
  channel_number: 3
YAML
}

startup() {
  rc=0
  timeout 4 ./supla-device-linux -c "$cfg" > "$testdir/start.log" 2>&1 || rc=$?
  if [ "$rc" != 124 ]; then
    cat "$testdir/start.log" >&2
    echo "Nieoczekiwane zakończenie supla-device: $rc" >&2
    exit 1
  fi
}

match_log() {
  if ! grep -Fq "$1" "$testdir/start.log"; then
    cat "$testdir/start.log" >&2
    echo "Brakuje wpisu w logu: $1" >&2
    exit 1
  fi
}

# Zimny start z samym adresem e-mail rzeczywiście uruchamia natywne autodiscover.
# Kontener nie ma drogi do publicznego DNS ani do serwera.
guid 00112233445566778899001122334455
config "" user@example.invalid
startup
match_log "Trying to get it from AD"

# Zapis i odczyt to osobne procesy, więc korzystają z config_storage.bin.
# Z tym samym e-mailem i GUID właściwy proces wybiera zapamiętany serwer.
/tmp/cache-fixture "$cfg" "" cache.supla.org
/tmp/cache-fixture "$cfg" cache.supla.org
startup
match_log "cache.supla.org"
if grep -Fq "Trying to get it from AD" "$testdir/start.log"; then
  cat "$testdir/start.log" >&2
  echo "Ponowiono autodiscover mimo zapamiętanego wyniku." >&2
  exit 1
fi

# Zmiana jednego z danych identyfikujących unieważnia stary wynik.
config "" other@example.invalid
/tmp/cache-fixture "$cfg" "" cache.supla.org
guid 00112233445566778899123456789123
/tmp/cache-fixture "$cfg" "" cache.supla.org

# Własna nazwa ma pierwszeństwo. Powrót do wyboru automatycznego nie użyje
# ani poprzedniego zapamiętanego hosta, ani nieskojarzonego wpisu z dawnego SDK.
config private.example.invalid other@example.invalid
/tmp/cache-fixture "$cfg" private.example.invalid old.example.invalid
config "" other@example.invalid
/tmp/cache-fixture "$cfg" ""

echo "Autodiscover SUPLA: start, zapis i unieważnianie wyniku sprawdzone."
CONTAINER

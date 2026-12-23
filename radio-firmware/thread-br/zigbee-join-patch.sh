#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Kieruje wywołania apsme_update_device_indication() z wnętrza esp-zigbee-lib 2.1.1 do main/zncp_join.c.
# Uruchamiane przez build-docker.sh w tymczasowej kopii projektu: zigbee-join-patch.sh <libesp-zigbee-core.zczr.release.a>
# Sumy obejmują obiekty, z których odtworzono sygnatury, układ wpisu dołączającego, stany klucza łącza i warunek
# otwartej sieci. Obiekty 2.1.1 dla C5 i C6 są jednakowe bajt w bajt. Po zmianie biblioteki sprawdź kod od nowa
# (radio-firmware/README.md), nie same sumy.
set -euo pipefail
lib="$(realpath "${1:?Użycie: $0 <biblioteka.a>}")"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
cd "$dir"
riscv32-esp-elf-ar x "$lib" aps_commands.c.obj zdo_app_tc.c.obj zdo_app_secur.c.obj aps_secur_keys.c.obj nwk_join_srv.c.obj
sha256sum -c --quiet - <<'SUMS' || { echo "Nieznany kod esp-zigbee-lib w $lib - przerwano budowę" >&2; exit 1; }
9ee0bda0cf8567ed6276faee2d5ade1fe61df2aca653beb9d71e365556c29b5c  aps_commands.c.obj
651559fbe127f426a435d4984d3e4cba05528d25a0d2ca7af2c906aae574abe9  zdo_app_tc.c.obj
e44350d00450fdcf693adcf7d793308c5c7939be772f487d7b8e26017a10ccac  zdo_app_secur.c.obj
ada01b0d27cda993afa1d8f3d28558ae11a2d42d9cc1eeea37a8904a40788114  aps_secur_keys.c.obj
e887c40b8cc87f243c28cf3fc8759484485d4291cae3bf1adb2fd129cb5e6487  nwk_join_srv.c.obj
SUMS
riscv32-esp-elf-objcopy --redefine-sym apsme_update_device_indication=m2s_update_device_indication aps_commands.c.obj
riscv32-esp-elf-ar rs "$lib" aps_commands.c.obj

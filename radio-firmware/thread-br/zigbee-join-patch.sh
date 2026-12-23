#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Kieruje wywołania apsme_update_device_indication() z wnętrza esp-zigbee-lib 2.1.1 do main/zncp_join.c.
# Uruchamiane przez build-docker.sh w tymczasowej kopii projektu: zigbee-join-patch.sh <libesp-zigbee-core.zczr.release.a>
# Sumy obejmują oba obiekty, z których odtworzono sygnatury i układ wpisu dołączającego. Obiekty 2.1.1 dla C5 i C6
# są jednakowe bajt w bajt. Po zmianie biblioteki sprawdź kod od nowa (radio-firmware/README.md), nie same sumy.
set -euo pipefail
lib="$(realpath "${1:?Użycie: $0 <biblioteka.a>}")"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
cd "$dir"
riscv32-esp-elf-ar x "$lib" aps_commands.c.obj zdo_app_tc.c.obj
sha256sum -c --quiet - <<'SUMS' || { echo "Nieznany kod esp-zigbee-lib w $lib - przerwano budowę" >&2; exit 1; }
9ee0bda0cf8567ed6276faee2d5ade1fe61df2aca653beb9d71e365556c29b5c  aps_commands.c.obj
651559fbe127f426a435d4984d3e4cba05528d25a0d2ca7af2c906aae574abe9  zdo_app_tc.c.obj
SUMS
riscv32-esp-elf-objcopy --redefine-sym apsme_update_device_indication=m2s_update_device_indication aps_commands.c.obj
riscv32-esp-elf-ar rs "$lib" aps_commands.c.obj

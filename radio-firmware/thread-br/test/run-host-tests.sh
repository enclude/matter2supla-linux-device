#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Testy czystego C, wyboru priorytetu C5 z atrapą sterownika i ponownych skojarzeń z atrapą stosu (gcc, GNU ld).
# Plik wykonywalny trafia do /tmp, nie do repozytorium.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
core="$here/../components/m2s_core"
bin="$(mktemp -d /tmp/m2s-core-test.XXXXXX)/test_core"
"${CC:-gcc}" -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g \
  -I"$core/include" -I"$here/tx_stub" "$here/test_core.c" "$core"/*.c \
  "$here/../main/zncp_tx.c" "$here/../main/zncp_join.c" "$here/tx_stub/driver.c" \
  -Wl,--wrap=ieee802154_set_txrx_pti -Wl,--wrap=ieee802154_tx_break_coex_nums_update -o "$bin"
"$bin"
rm -rf "$(dirname "$bin")"

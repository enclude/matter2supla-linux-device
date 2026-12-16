#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Kompiluje i uruchamia testy czystego C (components/m2s_core) zwykłym gcc na komputerze.
# Plik wykonywalny trafia do /tmp, nie do repozytorium.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
core="$here/../components/m2s_core"
bin="$(mktemp -d /tmp/m2s-core-test.XXXXXX)/test_core"
"${CC:-gcc}" -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g \
  -I"$core/include" "$here/test_core.c" "$core"/*.c -o "$bin"
"$bin"
rm -rf "$(dirname "$bin")"

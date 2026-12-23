#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Testy czystego C, wyboru priorytetu C5 z atrapą sterownika, ponownych skojarzeń,
# zmiany sieci i kluczy z atrapami stosu i NVS oraz kontroli ELF (gcc, GNU ld, python3).
# Plik wykonywalny trafia do /tmp, nie do repozytorium.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
core="$here/../components/m2s_core"
bin="$(mktemp -d /tmp/m2s-core-test.XXXXXX)/test_core"
"${CC:-gcc}" -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g \
  -I"$core/include" -I"$here/tx_stub" -I"$here/../main" "$here/test_core.c" "$core"/*.c \
  "$here/../main/zncp_tx.c" "$here/../main/zncp_join.c" "$here/../main/zncp_form.c" \
  "$here/../main/zncp_keys.c" "$here/tx_stub/driver.c" "$here/tx_stub/nvs.c" \
  -Wl,--wrap=ieee802154_set_txrx_pti -Wl,--wrap=ieee802154_tx_break_coex_nums_update -o "$bin"
"$bin"
rm -rf "$(dirname "$bin")"

# Kontrola przekierowania: poprawny ELF przechodzi, a obcy wywołujący i sama wzmianka o symbolu nie.
elf() {
  printf '%s <%s>:\n' 42000000 "$1"; shift
  local op
  for op in "$@"; do printf '42000000:\t00000097          \t%s\t%s <%s>\n' "${op%%:*}" "ra,42000000" "${op#*:}"; done
}
good() {
  elf apsme_update_device_request jal:m2s_update_device_indication
  elf "${1:-aps_handle_cmd}" "${2:-jalr}:m2s_update_device_indication"
  elf m2s_update_device_indication jal:nwk_is_permit_joining jal:zdo_tc_joiner_list_find_by_extaddr \
    jal:aps_secur_key_pair_find jal:zdo_app_tc_reject_joiner j:apsme_update_device_indication
}
check() { python3 -I "$here/check-join-elf.py" >/dev/null 2>&1; }
good | check || { echo "check-join-elf.py odrzuca poprawny ELF" >&2; exit 1; }
for bad in "obcy jal" "aps_handle_cmd addi" "aps_handle_cmd beqz"; do
  # shellcheck disable=SC2086
  if good $bad | check; then echo "check-join-elf.py przyjmuje: $bad" >&2; exit 1; fi
done
if { good; elf obcy jal:m2s_update_device_indication; } | check; then
  echo "check-join-elf.py przyjmuje trzeciego wywołującego" >&2; exit 1
fi
echo "Kontrola ELF ponownych skojarzeń: OK"

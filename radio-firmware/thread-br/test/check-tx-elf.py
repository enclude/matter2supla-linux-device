#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sprawdza wynik riscv32-esp-elf-objdump -dt dla C5 5 GHz po linkowaniu.

Samo --wrap nie zgłasza błędu, gdy po zmianie ESP-IDF zniknie wywołanie
z innej jednostki kompilacji, np. po przeniesieniu funkcji do nagłówka.
"""
import re
import sys

pti = "ieee802154_set_txrx_pti"
brk = "ieee802154_tx_break_coex_nums_update"
tx_hook, break_hook = "__wrap_" + pti, "__wrap_" + brk
iram = {tx_hook, break_hook}
required = {
    ("ieee802154_transmit", tx_hook),
    ("ieee802154_receive", tx_hook),
    ("ieee802154_isr", tx_hook),  # wznowienie nasłuchu po TX
    ("ieee802154_isr", break_hook),
    (tx_hook, "esp_coex_ieee802154_txrx_pti_set"),
    (tx_hook, pti),
    (break_hook, brk),
}
caller = ""
for line in sys.stdin:
    if ".iram0.text" in line and " F " in line:
        iram.discard(line.split()[-1])
    if symbol := re.match(r"^[0-9a-f]+ <(\w+)>:", line):
        caller = symbol[1]
    elif "ieee802154" in line and (target := re.search(r"<(\w+)>$", line)):
        required.discard((caller, target[1]))
if iram or required:
    sys.exit(f"C5 5 GHz - sprawdź sterownik ESP-IDF. Brak w IRAM {sorted(iram)}, brak wywołań {sorted(required)}")
print("C5 5 GHz - sprawdzono w ELF wybór priorytetu TX, powrót do RX i statystyki")

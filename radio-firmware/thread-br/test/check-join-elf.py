#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sprawdza wynik riscv32-esp-elf-objdump -d wariantu z esp-zigbee-lib 2.1.1 po linkowaniu.

Zgłoszenia dołączenia (własne i z routerów) mają iść przez main/zncp_join.c, a oryginał ma być
wywoływany tylko stamtąd. Bez tego obraz zbuduje się, ale nie sparuje części urządzeń.
"""
import re
import sys

hook, original = "m2s_update_device_indication", "apsme_update_device_indication"
helpers = ("nwk_is_permit_joining", "zdo_tc_joiner_list_find_by_extaddr", "zdo_app_tc_reject_joiner")
callers = {hook: set(), original: set()}
called = set()
caller = ""
for line in sys.stdin:
    if symbol := re.match(r"^[0-9a-f]+ <([^>]+)>:", line):
        caller = symbol[1]
    elif target := re.search(r"<(\w+)>$", line.rstrip()):
        if target[1] in callers and target[1] != caller:
            callers[target[1]].add(caller)
        if caller == hook:
            called.add(target[1])
missing = set(helpers) - called
if len(callers[hook]) != 2 or "apsme_update_device_request" not in callers[hook] \
        or callers[original] != {hook} or missing:
    sys.exit(f"Ponowne skojarzenia - złe przekierowanie w ELF: {callers}, brak wywołań {sorted(missing)}")
print("Ponowne skojarzenia - sprawdzono w ELF przekierowanie do zncp_join.c")

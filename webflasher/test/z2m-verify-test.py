# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test firmware_tool.py verify-z2m na sztucznych obrazach. Uruchomienie: python3 webflasher/test/z2m-verify-test.py"""
import hashlib
import os
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import firmware_tool as ft  # noqa: E402

C5, C6 = ft.Z2M_FILES


def image(chip, version, project=b"m2s_zigbee_ncp", secver=1):
    d = bytearray(400)
    d[0], d[23] = 0xE9, 1
    struct.pack_into("<H", d, 12, ft.CHIP_ID[chip])
    struct.pack_into("<I", d, 32, 0xABCD5432)
    d[48:48 + len(version)] = version.encode()
    d[80:80 + len(project)] = project
    struct.pack_into("<II", d, 288, 0x5653324D, secver)
    return bytes(d) + hashlib.sha256(d).digest()


def check(change=None, tag="v1.2.3", sums=None, extra=None):
    files = {C5: image("esp32c5", "v1.2.3-c5-z2m211-5g"), C6: image("esp32c6", "v1.2.3-xiao-z2m211")}
    files.update(change or {})
    with tempfile.TemporaryDirectory() as d:
        for name, data in {**files, **(extra or {})}.items():
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
        with open(os.path.join(d, ft.Z2M_SUMS), "w", encoding="ascii") as f:
            for name, data in files.items():
                f.write("%s  ./%s\n" % ((sums or {}).get(name) or hashlib.sha256(data).hexdigest(), name))
        return ft.main(["verify-z2m", "--dir", d, "--tag", tag])


good = image("esp32c5", "v1.2.3-c5-z2m211-5g")
assert check() == 0
assert check(tag="") == 0
BAD = {
    "inny układ": dict(change={C5: image("esp32c6", "v1.2.3-c5-z2m211-5g")}),
    "inna rola": dict(change={C5: image("esp32c5", "v1.2.3-c5-z2m211-5g", b"m2s_thread_br")}),
    "brak numeru bezpieczeństwa": dict(change={C5: image("esp32c5", "v1.2.3-c5-z2m211-5g", secver=0)}),
    "zwykła wersja": dict(change={C5: image("esp32c5", "v1.2.3")}, tag=""),
    "końcówka drugiego wariantu": dict(change={C6: image("esp32c6", "v1.2.3-c5-z2m211-5g")}, tag=""),
    "wersja inna niż tag": dict(tag="v1.2.4"),
    "ucięty obraz": dict(change={C5: good[:-1]}),
    "zła suma": dict(sums={C5: "0" * 64}),
    "dodatkowy plik": dict(extra={"obcy.bin": b"x"}),
}
for what, args in BAD.items():
    assert check(**args) == 1, what
print("verify-z2m: OK (%d odmów)" % len(BAD))

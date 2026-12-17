# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Syntetyczne kopie bramki ESP (.m2s) do testów importu.

Składanie pliku jak `backup_build` w `gateway/main/m2s_backup.cpp` (nagłówek 64 B, wpisy NVS, bajt 0, SHA-256),
rekordy w układach z `m2s_*.h` (rozmiary jak REC w `webflasher/site/file.js`). Wszystkie dane są wymyślone:
klucze to powtórzone bajty, adresy z domen przykładowych, numery węzłów małe i okrągłe.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field
from typing import Any

T_U8, T_U16, T_U32, T_U64, T_STR, T_BLOB = 0x01, 0x02, 0x04, 0x08, 0x21, 0x42


def kvs_key(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()[:15] if len(name) >= 16 else name


# ---- TLV Matter (koder testowy) --------------------------------------------------------------------------------------------


def tlv_uint(tag: int | None, value: int) -> bytes:
    for etype, size in ((0x04, 1), (0x05, 2), (0x06, 4), (0x07, 8)):
        if value < 1 << (8 * size):
            return _ctl(tag, etype) + value.to_bytes(size, "little")
    raise ValueError(value)


def tlv_bytes(tag: int | None, value: bytes) -> bytes:
    return _ctl(tag, 0x10) + bytes([len(value)]) + value


def tlv_str(tag: int | None, value: str) -> bytes:
    raw = value.encode()
    return _ctl(tag, 0x0C) + bytes([len(raw)]) + raw


def tlv_struct(tag: int | None, *items: bytes) -> bytes:
    return _ctl(tag, 0x15) + b"".join(items) + b"\x18"


def tlv_array(tag: int | None, *items: bytes) -> bytes:
    return _ctl(tag, 0x16) + b"".join(items) + b"\x18"


def tlv_list(tag: int | None, *items: bytes) -> bytes:
    return _ctl(tag, 0x17) + b"".join(items) + b"\x18"


def _ctl(tag: int | None, etype: int) -> bytes:
    return bytes([etype]) if tag is None else bytes([0x20 | etype, tag])


def matter_cert(subject: list[bytes], public_key: bytes) -> bytes:
    """Certyfikat Matter w TLV z polami, które czyta importer (podpis wymyślony)."""
    return tlv_struct(
        None,
        tlv_bytes(1, b"\x01"),
        tlv_uint(2, 1),
        tlv_list(3, tlv_uint(20, 1)),
        tlv_uint(4, 0),
        tlv_uint(5, 0),
        tlv_list(6, *subject),
        tlv_uint(7, 1),
        tlv_uint(8, 1),
        tlv_bytes(9, public_key),
        tlv_list(10),
        tlv_bytes(11, b"\x55" * 64),
    )


ROOT_PUB = b"\x04" + bytes(range(1, 65))
ROOT_PRIV = b"\x11" * 32


def matter_kvs(vendor_id: int = 4891, fabric_id: int = 1, node_id: int = 112233, fabric_index: int = 1) -> dict[str, bytes]:
    """Przestrzeń CHIP_KVS kontrolera ESP: klucze CA (zestaw 0, nazwy zapisane skrótem) i wpisy fabric."""
    rcac = matter_cert([tlv_uint(20, 1)], ROOT_PUB)
    noc = matter_cert([tlv_uint(17, node_id), tlv_uint(21, fabric_id)], b"\x04" + b"\x22" * 64)
    icac = matter_cert([tlv_uint(19, 2)], b"\x04" + b"\x33" * 64)
    meta = tlv_struct(None, tlv_uint(0, vendor_id), tlv_str(1, ""))
    key = tlv_struct(None, tlv_uint(4, 0), tlv_uint(5, 0x1234), tlv_bytes(6, b"\x44" * 16))
    keyset = tlv_struct(None, tlv_uint(1, 0), tlv_uint(2, 1), tlv_array(3, key, key, key), tlv_uint(7, 0))
    p = f"f/{fabric_index:x}"
    return {
        kvs_key("ExampleOpCredsCAKey0"): ROOT_PUB + ROOT_PRIV,
        kvs_key("ExampleOpCredsICAKey0"): b"\x04" + b"\x33" * 64 + b"\x12" * 32,
        kvs_key("ExampleCARootCert0"): b"\x30\x82\x01\x00" + ROOT_PUB + b"\x00" * 16,  # „DER” z kluczem w środku
        kvs_key("ExampleCAIntermediateCert0"): b"\x30\x82\x01\x00" + b"\x00" * 32,
        f"{p}/r": rcac,
        f"{p}/n": noc,
        f"{p}/i": icac,
        f"{p}/m": meta,
        f"{p}/k/0": keyset,
        "g/fidx": tlv_struct(None, tlv_uint(0, fabric_index + 1), tlv_array(1, tlv_uint(None, fabric_index))),
        kvs_key(f"f/{fabric_index:x}/s/000000000000000A"): b"\x99" * 40,  # sesja - importer ją pomija
    }


def thread_dataset(name: str = "Test-Siec", channel: int = 15) -> bytes:
    tlvs = [
        (14, b"\x00" * 8),
        (0, b"\x00" + channel.to_bytes(2, "big")),
        (53, b"\x00\x1f\xff\xe0"),
        (2, bytes.fromhex("1111111122222222")),
        (7, bytes.fromhex("fd00000000000001")),
        (5, b"\x5a" * 16),
        (3, name.encode()),
        (1, (0x1234).to_bytes(2, "big")),
        (4, b"\x6b" * 16),
        (12, b"\x02\xa0\xf7\xf8"),
    ]
    return b"".join(bytes([t, len(v)]) + v for t, v in tlvs)


# ---- rekordy m2s -----------------------------------------------------------------------------------------------------------


def entry(node: int, endpoint: int, kind: int, flags: int = 0, extra: int = 0) -> bytes:
    return struct.pack("<QHBBI", node, endpoint, kind, flags, extra)


def group(kind: int, members: list[tuple[int, int]]) -> bytes:
    raw = bytearray(136)
    raw[0], raw[1] = kind, len(members)
    for k, (node, endpoint) in enumerate(members):
        struct.pack_into("<QH", raw, 8 + k * 16, node, endpoint)
    return bytes(raw)


def remote(node: int, rtype: int, endpoints: list[int], rules: dict[int, tuple[int, int]], name: str) -> bytes:
    raw = bytearray(120)
    struct.pack_into("<Q", raw, 0, node)
    raw[8], raw[9] = rtype, len(endpoints)
    raw[10:10 + len(endpoints)] = bytes(endpoints)
    for g in range(15):
        channel, action = rules.get(g, (-1, 0))
        struct.pack_into("<bB", raw, 20 + g * 2, channel, action)
    encoded = name.encode()[:65]
    raw[50:50 + len(encoded)] = encoded
    return bytes(raw)


def sensor_rule(src: int, event: int, dst: int, action: int, enabled: bool = True, cond: int = 0, cond_state: int = 0,
                window: int = 0) -> bytes:
    return struct.pack("<BBbBBBBB", src, event, dst, action, int(enabled), cond, cond_state, window)


def level_rule(src: int, what: int, direction: int, minutes: int, level: int, dst: int, action: int, enabled: bool = True,
               cond: int = 0, cond_state: int = 0, window: int = 0) -> bytes:
    return struct.pack("<BBBBibBBBBBxx", src, what, direction, minutes, level, dst, action, int(enabled), cond, cond_state,
                       window)


def rule_window(start: int, end: int, days: int = 0x7F) -> bytes:
    return struct.pack("<HHBxxx", start, end, days)


def notify_rule(rtype: int, src: int = 0, event: int = 0, what: int = 0, level: int = 0, node: int = 0, priority: int = 0,
                enabled: bool = True, minutes: int = 0, text: str = "") -> bytes:
    raw = bytearray(88)
    struct.pack_into("<BBBBiQbBB", raw, 0, rtype, src, event, what, level, node, priority, int(enabled), minutes)
    encoded = text.encode()[:67]
    raw[20:20 + len(encoded)] = encoded
    return bytes(raw)


def notify_config(token: str, user: str, device: str = "", enabled: bool = True, events: int = 0x0B, offline_min: int = 30,
                  battery_pct: int = 15) -> bytes:
    raw = bytearray(104)
    raw[0:len(token)] = token.encode()
    raw[36:36 + len(user)] = user.encode()
    raw[72:72 + len(device)] = device.encode()
    raw[100:104] = bytes([int(enabled), events, offline_min, battery_pct])
    return bytes(raw)


def devinfo(node: int, vendor_id: int, product_id: int, vendor: str, product: str, software: str, seq: int = 1) -> bytes:
    raw = bytearray(96)
    struct.pack_into("<QIHH", raw, 0, node, seq, vendor_id, product_id)
    for offset, size, text in ((16, 24, vendor), (40, 32, product), (72, 24, software)):
        encoded = text.encode()[:size - 1]
        raw[offset:offset + len(encoded)] = encoded
    return bytes(raw)


def virtual_light(r: int = 0, g: int = 255, b: int = 0, color: int = 0, white: int = 0, temperature: int = 0,
                  last_color: int = 100, last_white: int = 100, parts: int = 1) -> bytes:
    return bytes([r, g, b, color, white, temperature, last_color, last_white, parts, 0, 0, 0])


def relay_cover_state(closing: int, opening: int, position: int) -> bytes:
    return struct.pack("<IIIbxxx", 0x4D325243, closing, opening, position)


# ---- plik ------------------------------------------------------------------------------------------------------------------


@dataclass
class BackupBuilder:
    firmware: str = "v0.1.38"
    kind: int = 0
    entries: list[tuple[str, str, int, bytes]] = field(default_factory=list)

    def add(self, ns: str, key: str, vtype: int, value: bytes) -> BackupBuilder:
        self.entries = [e for e in self.entries if (e[0], e[1]) != (ns, key)]
        self.entries.append((ns, key, vtype, value))
        return self

    def blob(self, ns: str, key: str, value: bytes) -> BackupBuilder:
        return self.add(ns, key, T_BLOB, value)

    def text(self, ns: str, key: str, value: str) -> BackupBuilder:
        return self.add(ns, key, T_STR, value.encode())

    def u64(self, ns: str, key: str, value: int) -> BackupBuilder:
        return self.add(ns, key, T_U64, value.to_bytes(8, "little"))

    def remove(self, ns: str, key: str) -> BackupBuilder:
        self.entries = [e for e in self.entries if (e[0], e[1]) != (ns, key)]
        return self

    def build(self) -> bytes:
        header = bytearray(64)
        header[0:8] = b"M2SBAK1\x00"
        struct.pack_into("<I", header, 8, 1)
        version = self.firmware.encode()[:31]
        header[12:12 + len(version)] = version
        header[63] = self.kind
        body = bytearray(header)
        for ns, key, vtype, value in self.entries:
            body += bytes([len(ns)]) + ns.encode() + bytes([len(key)]) + key.encode()
            body += bytes([vtype]) + struct.pack("<I", len(value)) + value
        body += b"\x00"
        return bytes(body) + hashlib.sha256(body).digest()


def minimal(**kwargs: Any) -> BackupBuilder:
    """Kopia z jednym gniazdkiem: konto SUPLA, kontroler Matter, sieć Thread."""
    b = BackupBuilder(**kwargs)
    b.blob("supla", "guid", bytes(range(0xA0, 0xB0)))
    b.blob("supla", "authkey", bytes(range(0xC0, 0xD0)))
    b.text("supla", "suplaserver", "svr1.example.org")
    b.text("supla", "email", "test@example.org")
    for key, value in matter_kvs().items():
        b.blob("CHIP_KVS", key, value)
    b.blob("openthread", "OT0100", thread_dataset())
    b.blob("m2s", "devs", entry(10, 1, 1))
    b.blob("m2s", "devinfo", devinfo(10, 0xFFF1, 0x8000, "Test Vendor", "Test Plug", "1.0"))
    return b


def full() -> BackupBuilder:
    """Kopia z wszystkimi 19 rodzajami kanałów, kanałami odłączonymi, grupami, pilotami, regułami i powiadomieniami."""
    b = minimal()
    devs = [
        entry(10, 1, 1),            # 0 przekaźnik
        entry(10, 2, 2),            # 1 licznik tego gniazdka
        entry(20, 1, 3),            # 2 światło (biel)
        entry(21, 1, 4),            # 3 światło RGB
        entry(30, 1, 5),            # 4 temperatura i wilgotność
        entry(31, 1, 6),            # 5 temperatura
        entry(32, 1, 7),            # 6 CO2
        entry(32, 2, 8),            # 7 PM2.5
        entry(33, 1, 9),            # 8 zalanie
        entry(34, 1, 10),           # 9 ruch
        entry(35, 1, 11),           # 10 otwarcie
        entry(0, 0, 12),            # 11 grupa świateł (biel), grupa 1
        entry(0, 1, 13),            # 12 grupa świateł RGB, grupa 2
        entry(40, 1, 14),           # 13 roleta Matter
        entry(41, 1, 15, extra=2),  # 14 roleta na dwóch przekaźnikach (dół = endpoint 2)
        entry(0, 0, 16),            # 15 przełącznik wirtualny
        entry(0, 0, 17),            # 16 ściemniacz wirtualny
        entry(0, 0, 18),            # 17 żarówka wirtualna
        entry(0, 0, 19),            # 18 żarówka wirtualna RGB
        entry(50, 1, 1, flags=1),   # 19 przekaźnik odłączony
        entry(0, 1, 16, flags=1),   # 20 przełącznik wirtualny usunięty (wolny kanał)
    ]
    b.blob("m2s", "devs", b"".join(devs))
    b.blob("m2s", "groups", group(3, [(22, 1), (23, 1)]) + group(4, [(24, 1)]))
    b.blob("m2s", "loose", struct.pack("<QHxxxxxx", 25, 1))
    b.blob("m2s", "spare", struct.pack("<Q", 60))
    b.blob("m2s", "devinfo", b"".join(devinfo(n, 0xFFF1, 0x8000 + n, "Test Vendor", f"Test Device {n}", "1.0")
                                      for n in (10, 20, 21, 22, 30, 41)))
    b.blob("m2s", "devdac", struct.pack("<Q", 10) + bytes.fromhex("0123456789abcdef")
           + struct.pack("<Q", 50) + bytes.fromhex("fedcba9876543210"))
    b.text("m2s", "cn0", "Pralka")
    b.text("m2s", "cn1", "Pralka licznik")
    b.text("m2s", "cn2", "Salon")
    b.text("m2s", "cn11", "Kuchnia")
    b.u64("m2s", "vstate", 1 << 15)
    b.blob("m2s", "vl16", virtual_light(white=40, last_white=40))
    b.blob("m2s", "vl17", virtual_light(white=70, temperature=30))
    b.blob("m2s", "vl18", virtual_light(r=10, g=20, b=30, color=55, parts=2))
    b.blob("m2s", "rc14", relay_cover_state(30000, 32000, 40))
    b.blob("m2s", "remotes", remote(70, 1, [1, 2], {0: (0, 3), 3: (2, 4)}, "Pilot salon")
           + remote(71, 2, list(range(1, 10)), {0: (16, 4), 14: (17, 7)}, "Pokrętło"))
    b.blob("m2s", "rules", sensor_rule(8, 1, 0, 2) + sensor_rule(9, 1, 2, 1, cond=16, cond_state=1, window=1)
           + sensor_rule(9, 2, 2, 2, enabled=False))
    b.blob("m2s", "rwin", rule_window(22 * 60, 6 * 60, 0x1F))
    b.blob("m2s", "lrules", level_rule(1, 0x11, 2, 3, 500, 0, 2) + level_rule(4, 1, 1, 0, 2550, 15, 1, window=1))
    b.blob("m2s", "lwin", rule_window(8 * 60, 20 * 60))
    b.blob("m2s", "push", notify_config("a" * 30, "u" * 30, "telefon", events=0x0F))
    b.blob("m2s", "pushr", notify_rule(1, src=8, event=1, priority=1, text="Woda!")
           + notify_rule(2, node=70, event=3, text="Pilot")
           + notify_rule(3, src=1, event=1, what=0x11, level=200000, minutes=5))
    b.u64("m2s", "lastnode", 71)
    b.u64("m2s", "otaprov", 80)
    b.text("supla", "wifissid", "TestNet")
    b.text("supla", "wifipasswd", "tajnehaslo123")
    b.blob("nvs.net80211", "sta.ssid", b"TestNet")
    b.blob("phy", "cal_data", b"\x00" * 16)
    b.add("chip-counters", "rebooted", T_U32, b"\x01\x00\x00\x00")
    return b

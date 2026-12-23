# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zestaw firmware radia publikowany na stronie wgrywania i w wydaniach GitHub.

Jeden płaski katalog z obrazami, ``firmware.json`` (spis: wersja, commit, ESP-IDF, pliki z rozmiarem
i sumą SHA-256, numer bezpieczeństwa obrazów OTA pudełka) i ``SHA256SUMS``. Ten sam układ mają pliki
wydania (GitHub Releases nie ma katalogów) i katalog kanału na serwerze strony.

Polecenia (tylko biblioteka standardowa; na serwerze uruchamiać ``python3 -I``):

  assemble --ot DIR --box DIR --dist DIR --version V [--commit SHA] [--idf WERSJA] [--channel K]
      w kontenerze budowy: wybiera obrazy z wyników ``build-firmware.sh`` (ot_rcp) i
      ``radio-firmware/build-docker.sh`` (pudełka), sprawdza je i zapisuje spis oraz sumy,
  verify --dir DIR
      sprawdza zestaw (nazwy, rozmiary, sumy, nagłówki obrazów) - dane z sieci traktuje jak obce,
  verify-z2m --dir DIR [--tag vX.Y.Z]
      sprawdza oba obrazy OTA pudełka Zigbee z kluczami Zigbee2MQTT (poza zestawem strony): układ, projekt,
      końcówkę wersji (z tagiem: całą wersję), sumę wewnątrz obrazu i SHA256SUMS-z2m211,
  names --file firmware.json
      wypisuje nazwy plików ze spisu (po sprawdzeniu) - do pobierania plików wydania,
  field --file firmware.json --key KLUCZ
      wypisuje jedno pole tekstowe spisu (version, commit, idf, built),
  install --src DIR --root DIR --channel stable|edge
      sprawdza zestaw, dopisuje manifesty ESP Web Tools i podmienia katalog kanału (dowiązanie
      ``<root>/<kanał>`` zmieniane atomowo), potem ustawia ``<root>/current`` (wydanie, a bez niego
      wersja rozwojowa) i usuwa stare katalogi kanału.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import struct
import sys

SCHEMA = 1
MAX_FILE = 8 * 1024 * 1024
MAX_FILES = 40
CHIPS = {"esp32c5": "ESP32-C5", "esp32c6": "ESP32-C6", "esp32h2": "ESP32-H2"}
# Identyfikator układu w nagłówku obrazu ESP (esp_image_header_t.chip_id, bajty 12-13).
CHIP_ID = {"esp32c5": 0x17, "esp32c6": 0x0D, "esp32h2": 0x10}
# Bootloader w scalonym obrazie od adresu 0: C5 ma go pod 0x2000 (przed nim 0xFF), C6 i H2 pod 0.
BOOTLOADER_AT = {"esp32c5": 0x2000, "esp32c6": 0x0, "esp32h2": 0x0}
BOX_PROJECT = {"thread-br": "m2s_thread_br", "zigbee-ncp": "m2s_zigbee_ncp", "zigbee-rcp": "m2s_zigbee_rcp"}
KIND_TITLE = {
    "ot-rcp": "radio Thread (ot_rcp)",
    "ot-rcp-zigbee": "radio Zigbee (ot_rcp)",
    "thread-br": "pudełko radiowe Thread (router graniczny z Wi-Fi)",
    "zigbee-ncp": "pudełko Zigbee (koordynator na układzie, po Wi-Fi)",
    "zigbee-rcp": "pudełko radiowe Zigbee (radio 802.15.4 po Wi-Fi, wycofane)",
}
NAME_RES = [
    (re.compile(r"^ot_rcp-(esp32c5|esp32c6|esp32h2)-(uart|usb)\.bin$"), "ot-rcp", "full"),
    (re.compile(r"^m2s-(thread-br|zigbee-ncp|zigbee-rcp)-(esp32c5|esp32c6)\.bin$"), "box", "full"),
    (re.compile(r"^m2s-(thread-br|zigbee-ncp|zigbee-rcp)-(esp32c5|esp32c6)-ota\.bin$"), "box", "ota"),
    (re.compile(r"^partitions-(thread-br|zigbee-ncp|zigbee-rcp)-(esp32c5|esp32c6)\.csv$"), "box", "partitions"),
]
# Obrazy OTA z esp-zigbee-lib 2.1.1: układ i końcówka wersji nadawana w radio-firmware/build-docker.sh.
Z2M_FILES = {
    "m2s-zigbee-ncp-esp32c5-z2m211-5g-ota.bin": ("esp32c5", "-c5-z2m211-5g"),
    "m2s-zigbee-ncp-esp32c6-xiao-z2m211-ota.bin": ("esp32c6", "-xiao-z2m211"),
}
Z2M_SUMS = "SHA256SUMS-z2m211"
TEXT_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
CHANNELS = ("stable", "edge")
KEEP_PER_CHANNEL = 2


class Bad(Exception):
    pass


def classify(name):
    for rx, family, ftype in NAME_RES:
        m = rx.match(name)
        if not m:
            continue
        if family == "ot-rcp":
            return {"kind": "ot-rcp", "chip": m.group(1), "variant": m.group(2), "type": ftype}
        return {"kind": m.group(1), "chip": m.group(2), "type": ftype}
    return None


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def cstr(raw):
    return raw.split(b"\0", 1)[0].decode("utf-8", "replace")


def check_image_header(data, at, chip, what):
    if len(data) < at + 24 or data[at] != 0xE9:
        raise Bad("%s: brak nagłówka obrazu ESP pod adresem 0x%x" % (what, at))
    chip_id = struct.unpack_from("<H", data, at + 12)[0]
    if chip_id != CHIP_ID[chip]:
        raise Bad("%s: obraz dla innego układu (chip_id %d, oczekiwany %d)" % (what, chip_id, CHIP_ID[chip]))


def inspect(path, meta):
    """Sprawdza obraz według rodzaju i zwraca dodatkowe pola spisu (dla obrazów OTA pudełka)."""
    name = os.path.basename(path)
    with open(path, "rb") as f:
        data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise Bad("%s: plik większy niż %d B" % (name, MAX_FILE))
    if meta["type"] == "partitions":
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError:
            raise Bad("%s: tabela partycji nie jest tekstem ASCII" % name)
        if "ota_0" not in text:
            raise Bad("%s: tabela partycji bez ota_0" % name)
        return {}
    if meta["type"] == "full":
        check_image_header(data, BOOTLOADER_AT[meta["chip"]], meta["chip"], name)
        return {}
    # Obraz OTA pudełka: nagłówek aplikacji, esp_app_desc_t (32..287) i opis M2S z numerem bezpieczeństwa (288).
    check_image_header(data, 0, meta["chip"], name)
    if len(data) < 304 or struct.unpack_from("<I", data, 32)[0] != 0xABCD5432:
        raise Bad("%s: brak opisu aplikacji (esp_app_desc_t)" % name)
    project = cstr(data[80:112])
    if project != BOX_PROJECT[meta["kind"]]:
        raise Bad("%s: nazwa projektu %r, oczekiwana %r" % (name, project, BOX_PROJECT[meta["kind"]]))
    magic, secver = struct.unpack_from("<II", data, 288)
    if magic != 0x5653324D:
        raise Bad("%s: brak numeru bezpieczeństwa (opis M2SV)" % name)
    if not 0 < secver < 1 << 16:
        raise Bad("%s: niewiarygodny numer bezpieczeństwa %d" % (name, secver))
    return {"security_version": secver, "app_version": cstr(data[48:80]), "project": project}


# ---------------------------------------------------------------- assemble (w kontenerze budowy)
def assemble(args):
    os.makedirs(args.dist, exist_ok=True)
    if os.listdir(args.dist):
        raise Bad("katalog wyjściowy %s nie jest pusty" % args.dist)
    if not TEXT_RE.match(args.version):
        raise Bad("nieprawidłowa wersja %r" % args.version)
    if args.commit and not COMMIT_RE.match(args.commit):
        raise Bad("nieprawidłowy commit %r" % args.commit)
    picked = []
    for src in (args.ot, args.box):
        for name in sorted(os.listdir(src)):
            meta = classify(name)
            if meta and (src == args.ot) == (meta["kind"] == "ot-rcp"):
                picked.append((src, name, meta))
    kinds = {m["kind"] for _, _, m in picked}
    for need in ("ot-rcp", "thread-br", "zigbee-ncp", "zigbee-rcp"):
        if need not in kinds:
            raise Bad("brak obrazów rodzaju %s" % need)
    signed = False
    vt = os.path.join(args.box, "version.txt")
    if os.path.exists(vt):
        with open(vt, encoding="utf-8") as f:
            signed = f.read().strip().endswith(" signed")
    files = []
    for src, name, meta in picked:
        dst = os.path.join(args.dist, name)
        shutil.copyfile(os.path.join(src, name), dst)
        os.chmod(dst, 0o644)
        entry = {"name": name, **meta, "size": os.path.getsize(dst), "sha256": sha256_of(dst)}
        entry.update(inspect(dst, meta))
        if meta["type"] == "ota" and entry["app_version"] != args.version:
            raise Bad("%s: wersja w obrazie %r różni się od %r" % (name, entry["app_version"], args.version))
        files.append(entry)
    index = {
        "schema": SCHEMA,
        "project": "matter2supla-linux-device",
        "version": args.version,
        "commit": args.commit or "",
        "channel": args.channel,
        "built": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "idf": args.idf or "",
        "signed": signed,
        "files": files,
    }
    write_index(args.dist, index)
    verify_dir(args.dist)
    print("zestaw firmware %s: %d plików w %s" % (args.version, len(files), args.dist))


def write_index(d, index):
    with open(os.path.join(d, "firmware.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
        f.write("\n")
    with open(os.path.join(d, "SHA256SUMS"), "w", encoding="ascii") as f:
        for e in index["files"]:
            f.write("%s  %s\n" % (e["sha256"], e["name"]))
    for n in ("firmware.json", "SHA256SUMS"):
        os.chmod(os.path.join(d, n), 0o644)


# ---------------------------------------------------------------- verify (dane z sieci = obce)
def load_index(path):
    st = os.lstat(path)
    if not os.path.isfile(path) or os.path.islink(path) or st.st_size > 256 * 1024:
        raise Bad("firmware.json: brak, dowiązanie albo za duży plik")
    with open(path, encoding="utf-8") as f:
        try:
            index = json.load(f)
        except ValueError as e:
            raise Bad("firmware.json: niepoprawny JSON (%s)" % e)
    if not isinstance(index, dict) or index.get("schema") != SCHEMA:
        raise Bad("firmware.json: nieznany układ (schema)")
    for key, rx, required in (("version", TEXT_RE, True), ("commit", COMMIT_RE, False)):
        val = index.get(key)
        if not isinstance(val, str) or (val or required) and not rx.match(val):
            raise Bad("firmware.json: nieprawidłowe pole %s" % key)
    for key in ("idf", "built", "channel"):
        val = index.get(key, "")
        if not isinstance(val, str) or len(val) > 64 or not re.match(r"^[0-9A-Za-z._:+ -]*$", val):
            raise Bad("firmware.json: nieprawidłowe pole %s" % key)
    if not isinstance(index.get("signed", False), bool):
        raise Bad("firmware.json: nieprawidłowe pole signed")
    files = index.get("files")
    if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
        raise Bad("firmware.json: nieprawidłowa lista plików")
    seen = set()
    for e in files:
        if not isinstance(e, dict) or not isinstance(e.get("name"), str):
            raise Bad("firmware.json: nieprawidłowy wpis pliku")
        name = e["name"]
        meta = classify(name)
        if meta is None or name in seen:
            raise Bad("firmware.json: niedozwolona albo powtórzona nazwa pliku %r" % name)
        seen.add(name)
        for k, v in meta.items():
            if e.get(k) != v:
                raise Bad("firmware.json: pole %s pliku %s niezgodne z nazwą" % (k, name))
        if not isinstance(e.get("size"), int) or not 0 < e["size"] <= MAX_FILE:
            raise Bad("firmware.json: nieprawidłowy rozmiar %s" % name)
        if not isinstance(e.get("sha256"), str) or not SHA_RE.match(e["sha256"]):
            raise Bad("firmware.json: nieprawidłowa suma %s" % name)
    return index


def load_sums(d, name="SHA256SUMS"):
    sums = {}
    sp = os.path.join(d, name)
    if os.path.islink(sp) or not os.path.isfile(sp) or os.path.getsize(sp) > 64 * 1024:
        raise Bad("%s: brak albo za duży" % name)
    with open(sp, encoding="ascii", errors="replace") as f:
        for line in f:
            m = re.match(r"^([0-9a-f]{64}) [ *](?:\./)?(\S+)$", line.rstrip("\n"))
            if not m:
                raise Bad("%s: nieprawidłowy wiersz" % name)
            sums[m.group(2)] = m.group(1)
    return sums


def verify_z2m(d, tag=""):
    if set(os.listdir(d)) != set(Z2M_FILES) | {Z2M_SUMS}:
        raise Bad("%s: oczekiwane dokładnie dwa obrazy OTA i %s" % (d, Z2M_SUMS))
    sums = load_sums(d, Z2M_SUMS)
    if set(sums) != set(Z2M_FILES):
        raise Bad("%s wymienia inne pliki" % Z2M_SUMS)
    versions = []
    for name, (chip, suffix) in Z2M_FILES.items():
        p = os.path.join(d, name)
        if os.path.islink(p) or not os.path.isfile(p):
            raise Bad("brak pliku %s" % name)
        version = inspect(p, {"kind": "zigbee-ncp", "chip": chip, "type": "ota"})["app_version"]
        if sha256_of(p) != sums[name]:
            raise Bad("%s: suma SHA-256 niezgodna z %s" % (name, Z2M_SUMS))
        with open(p, "rb") as f:
            data = f.read()
        # Bajt 23 nagłówka: na końcu obrazu jest SHA-256 całej wcześniejszej treści.
        if data[23] != 1 or hashlib.sha256(data[:-32]).digest() != data[-32:]:
            raise Bad("%s: obraz ucięty albo zmieniony (suma wewnątrz obrazu)" % name)
        if not version.endswith(suffix) or tag and version != tag + suffix:
            raise Bad("%s: wersja %r, oczekiwana %s%s" % (name, version, tag or "*", suffix))
        versions.append(version)
    return versions


def verify_dir(d):
    index = load_index(os.path.join(d, "firmware.json"))
    sums = load_sums(d)
    names = {e["name"] for e in index["files"]}
    if set(sums) != names:
        raise Bad("SHA256SUMS i firmware.json wymieniają różne pliki")
    for e in index["files"]:
        p = os.path.join(d, e["name"])
        if os.path.islink(p) or not os.path.isfile(p):
            raise Bad("brak pliku %s" % e["name"])
        if os.path.getsize(p) != e["size"]:
            raise Bad("%s: rozmiar %d, w spisie %d" % (e["name"], os.path.getsize(p), e["size"]))
        digest = sha256_of(p)
        if digest != e["sha256"] or digest != sums[e["name"]]:
            raise Bad("%s: suma SHA-256 niezgodna ze spisem" % e["name"])
        extra = inspect(p, classify(e["name"]))
        for k, v in extra.items():
            if k in e and e[k] != v:
                raise Bad("%s: pole %s niezgodne z obrazem" % (e["name"], k))
        if e["type"] == "ota" and extra["app_version"] != index["version"]:
            raise Bad("%s: wersja w obrazie %r różni się od spisu" % (e["name"], extra["app_version"]))
        e.update(extra)
    return index


# ---------------------------------------------------------------- manifesty i instalacja kanału
def manifests(d, index, channel):
    def builds(kind, with_serial):
        out = []
        for e in sorted(index["files"], key=lambda x: (x["chip"], x.get("variant", ""))):
            if e["kind"] != kind or e["type"] != "full":
                continue
            b = {"chipFamily": CHIPS[e["chip"]]}
            if with_serial:
                b["serialType"] = "cdc" if e.get("variant") == "usb" else "uart"
            b["parts"] = [{"path": e["name"], "offset": 0}]
            out.append(b)
        return out

    idf = index.get("idf") or "?"
    plan = [
        ("ot-rcp", "ot-rcp", True, "ESP-IDF " + idf, False, 0),
        ("ot-rcp-zigbee", "ot-rcp", True, "ESP-IDF " + idf, False, 0),
        ("thread-br", "thread-br", False, index["version"], True, 15),
        ("zigbee-ncp", "zigbee-ncp", False, index["version"], True, 15),
        ("zigbee-rcp", "zigbee-rcp", False, index["version"], True, 15),
    ]
    label = {"stable": "wydanie", "edge": "wersja rozwojowa"}[channel]
    written = []
    for name, kind, serial, version, erase, improv in plan:
        b = builds(kind, serial)
        if not b:
            continue
        for prefix, prompt in (("manifest-", erase), ("dev-manifest-", True)):
            m = {
                "name": "Matter2Supla - " + KIND_TITLE[name] + ("" if prefix == "manifest-" else " [" + label + "]"),
                "version": version,
                "new_install_prompt_erase": prompt,
                "new_install_improv_wait_time": improv,
                "builds": b,
            }
            fn = prefix + name + ".json"
            with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
                f.write("\n")
            os.chmod(os.path.join(d, fn), 0o644)
            written.append(fn)
    return written


def atomic_symlink(target, link):
    tmp = link + ".new-%d" % os.getpid()
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


def install(args):
    if args.channel not in CHANNELS:
        raise Bad("nieznany kanał %r" % args.channel)
    root = os.path.abspath(args.root)
    rel = os.path.join(root, "releases")
    os.makedirs(rel, exist_ok=True)
    index = verify_dir(args.src)
    index["channel"] = args.channel
    write_index(args.src, index)
    verify_dir(args.src)
    manifests(args.src, index, args.channel)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    dirname = "%s-%s-%s" % (args.channel, re.sub(r"[^0-9A-Za-z.+-]", "_", index["version"]), stamp)
    dst = os.path.join(rel, dirname)
    shutil.copytree(args.src, dst)
    os.chmod(dst, 0o755)
    atomic_symlink(os.path.join("releases", dirname), os.path.join(root, args.channel))
    # Strona główna: wydanie, a dopóki żadne wydanie nie ma firmware - wersja rozwojowa.
    current = "stable" if os.path.isdir(os.path.join(root, "stable")) else "edge"
    atomic_symlink(current, os.path.join(root, "current"))
    keep = {os.path.basename(os.path.realpath(os.path.join(root, c))) for c in CHANNELS}
    mine = sorted(n for n in os.listdir(rel) if n.startswith(args.channel + "-"))
    for n in mine[:-KEEP_PER_CHANNEL]:
        if n not in keep:
            shutil.rmtree(os.path.join(rel, n), ignore_errors=True)
    print("kanał %s: %s (%s)" % (args.channel, index["version"], dirname))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("assemble")
    a.add_argument("--ot", required=True)
    a.add_argument("--box", required=True)
    a.add_argument("--dist", required=True)
    a.add_argument("--version", required=True)
    a.add_argument("--commit", default="")
    a.add_argument("--idf", default="")
    a.add_argument("--channel", default="edge")
    v = sub.add_parser("verify")
    v.add_argument("--dir", required=True)
    z = sub.add_parser("verify-z2m")
    z.add_argument("--dir", required=True)
    z.add_argument("--tag", default="")
    n = sub.add_parser("names")
    n.add_argument("--file", required=True)
    fl = sub.add_parser("field")
    fl.add_argument("--file", required=True)
    fl.add_argument("--key", required=True, choices=["version", "commit", "idf", "built"])
    i = sub.add_parser("install")
    i.add_argument("--src", required=True)
    i.add_argument("--root", required=True)
    i.add_argument("--channel", required=True)
    args = p.parse_args(argv)
    try:
        if args.cmd == "assemble":
            assemble(args)
        elif args.cmd == "verify":
            idx = verify_dir(args.dir)
            print("zestaw %s w porządku: %d plików" % (idx["version"], len(idx["files"])))
        elif args.cmd == "verify-z2m":
            print("obrazy z kluczami Zigbee2MQTT w porządku: %s" % ", ".join(verify_z2m(args.dir, args.tag)))
        elif args.cmd == "names":
            for e in load_index(args.file)["files"]:
                print(e["name"])
        elif args.cmd == "field":
            print(load_index(args.file).get(args.key, ""))
        elif args.cmd == "install":
            install(args)
    except (Bad, OSError) as e:
        print("firmware_tool: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

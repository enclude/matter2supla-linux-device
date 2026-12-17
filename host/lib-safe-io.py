# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wymiana plików między skryptami hosta (root) a katalogami łącznika (config/, data/matter, data/supla,
data/bridge, data/zigbee) bez podążania za dowiązaniami.

Uruchamiany przez host/lib-safe-io.sh (`m2s_io`) z prawami uid 1000 (setpriv, bez grup), z `python3 -I -S`.
Każda ścieżka jest otwierana element po elemencie od deskryptora katalogu bazowego (openat z O_NOFOLLOW),
więc dowiązanie podłożone w katalogu łącznika - także podmienione w trakcie działania - nie prowadzi
nigdzie poza ten katalog. Dane płyną wyłącznie przez standardowe wejście i wyjście (potoki skryptu):

    write <ścieżka> <prawa> [--sanitize]  wejście -> nowy plik tymczasowy (O_EXCL) -> renameat na miejsce;
                                           istniejący plik albo dowiązanie jest zastępowane, nie otwierane
    read <ścieżka> [limit]                 zwykły plik z jednym dowiązaniem twardym -> wyjście
    exists <ścieżka>                       kod 0 - zwykły plik, 3 - brak, 4 - coś innego
    rm <ścieżka>...                        usuwa pliki i dowiązania (brak nie jest błędem), katalogów nie
    rmtree <ścieżka>                       usuwa plik albo całe drzewo katalogu (bez wchodzenia w dowiązania)
    mkdir <ścieżka> <prawa>                katalog (z nadrzędnymi), prawa ustawiane przez deskryptor
    mv <źródło> <cel>                      renameat w obrębie katalogu bazowego
    pack <ścieżka>... [--exclude WZÓR]... [--rename Z=NA]...
                                           archiwum tar (bez kompresji) na wyjście: tylko zwykłe pliki
                                           z jednym dowiązaniem i katalogi; liczba pominiętych na stderr

Ścieżki są względne wobec katalogu bazowego (pierwszy argument), bez „..”, „.” i pustych elementów.
Katalog bazowy musi należeć do uruchamiającego (uid 1000) albo do roota. Kody: 0 - dobrze, 1 - błąd,
2 - złe wywołanie, 3 - brak pliku.
"""

from __future__ import annotations

import fnmatch
import os
import secrets
import stat
import sys
import tarfile
from typing import NoReturn

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
WRITE_LIMIT = 256 * 1024 * 1024
READ_LIMIT = 16 * 1024 * 1024
CHUNK = 1024 * 1024


class Missing(Exception):
    pass


def fail(message: str, code: int = 1) -> NoReturn:
    print(f"lib-safe-io: {message}", file=sys.stderr)
    sys.exit(code)


def split(rel: str) -> list[str]:
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") or "\0" in p for p in parts):
        fail(f"niedozwolona ścieżka: {rel!r}", 2)
    return parts


def open_base(path: str) -> int:
    try:
        fd = os.open(path, DIR_FLAGS)
    except OSError as err:
        fail(f"katalog bazowy {path}: {err.strerror}")
    owner = os.fstat(fd).st_uid
    if owner not in (os.geteuid(), 0):
        fail(f"katalog bazowy {path} należy do uid {owner}")
    return fd


def walk(base: int, parts: list[str], create: int | None = None) -> int:
    """Deskryptor katalogu nadrzędnego dla parts[-1]; z `create` brakujące katalogi są tworzone."""
    fd = os.dup(base)
    for name in parts[:-1]:
        if create is not None:
            try:
                os.mkdir(name, create, dir_fd=fd)
            except FileExistsError:
                pass
        try:
            nxt = os.open(name, DIR_FLAGS, dir_fd=fd)
        except FileNotFoundError:
            os.close(fd)
            raise Missing(name) from None
        except OSError as err:
            os.close(fd)
            fail(f"{name}: to nie jest katalog ({err.strerror})")
        os.close(fd)
        fd = nxt
    return fd


def open_regular(parent: int, name: str) -> tuple[int, os.stat_result]:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:
        raise Missing(name) from None
    except OSError as err:
        fail(f"{name}: nie można otworzyć ({err.strerror}; dowiązanie?)")
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        fail(f"{name}: to nie jest zwykły plik z jednym dowiązaniem")
    return fd, st


def sanitize(data: bytes) -> bytes:
    text = data.decode("utf-8", "replace")
    text = "".join(ch for ch in text if ch in "\n\t" or (ch.isprintable() and ch != "\x7f"))
    return text.encode("utf-8")


def op_write(base: int, rel: str, mode: str, *flags: str) -> None:
    parts = split(rel)
    parent = walk(base, parts)
    data = sys.stdin.buffer.read(WRITE_LIMIT + 1)
    if len(data) > WRITE_LIMIT:
        fail(f"{rel}: za dużo danych")
    if "--sanitize" in flags:
        data = sanitize(data)[-262144:]
    tmp = f".m2s-tmp-{secrets.token_hex(8)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=parent)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fchmod(fd, int(mode, 8) & 0o777)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.rename(tmp, parts[-1], src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp, dir_fd=parent)
        except OSError:
            pass
        raise


def op_read(base: int, rel: str, limit: str = str(READ_LIMIT)) -> None:
    parts = split(rel)
    fd, st = open_regular(walk(base, parts), parts[-1])
    if st.st_size > int(limit):
        fail(f"{rel}: plik większy niż {limit} B")
    left = int(limit) + 1
    while chunk := os.read(fd, min(CHUNK, left)):
        left -= len(chunk)
        if left <= 0:
            fail(f"{rel}: plik większy niż {limit} B")
        sys.stdout.buffer.write(chunk)
    sys.stdout.buffer.flush()


def op_exists(base: int, rel: str) -> None:
    parts = split(rel)
    try:
        st = os.stat(parts[-1], dir_fd=walk(base, parts), follow_symlinks=False)
    except FileNotFoundError:
        raise Missing(rel) from None
    sys.exit(0 if stat.S_ISREG(st.st_mode) else 4)


def op_rm(base: int, *rels: str) -> None:
    for rel in rels:
        parts = split(rel)
        try:
            os.unlink(parts[-1], dir_fd=walk(base, parts))
        except (FileNotFoundError, Missing):
            pass


def rmtree_at(parent: int, name: str) -> None:
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(name, dir_fd=parent)
        return
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        for entry in list(os.scandir(fd)):
            rmtree_at(fd, entry.name)
    finally:
        os.close(fd)
    os.rmdir(name, dir_fd=parent)


def op_rmtree(base: int, rel: str) -> None:
    parts = split(rel)
    try:
        rmtree_at(walk(base, parts), parts[-1])
    except Missing:
        pass


def op_mkdir(base: int, rel: str, mode: str) -> None:
    parts = split(rel) + ["."]
    fd = walk(base, parts, create=int(mode, 8) & 0o777)
    os.fchmod(fd, int(mode, 8) & 0o777)


def op_mv(base: int, src: str, dst: str) -> None:
    s, d = split(src), split(dst)
    os.rename(s[-1], d[-1], src_dir_fd=walk(base, s), dst_dir_fd=walk(base, d))


def op_pack(base: int, *args: str) -> None:
    tops, excludes, renames = [], [], {}
    it = iter(args)
    for arg in it:
        if arg == "--exclude":
            excludes.append(next(it))
        elif arg == "--rename":
            src, _, dst = next(it).partition("=")
            renames[src] = dst
        else:
            tops.append(arg)
    skipped = 0
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as tar:

        def info(name: str, st: os.stat_result) -> tarfile.TarInfo:
            item = tarfile.TarInfo(renames.get(name, name))
            item.mode, item.uid, item.gid, item.mtime = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid, int(st.st_mtime)
            return item

        def add(parent: int, entry: str, rel: str) -> None:
            nonlocal skipped
            if any(fnmatch.fnmatchcase(rel, pattern) for pattern in excludes):
                return
            try:
                st = os.stat(entry, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return
            if stat.S_ISDIR(st.st_mode):
                fd = os.open(entry, DIR_FLAGS, dir_fd=parent)
                try:
                    item = info(rel, os.fstat(fd))
                    item.type = tarfile.DIRTYPE
                    tar.addfile(item)
                    for name in sorted(e.name for e in os.scandir(fd)):
                        add(fd, name, f"{rel}/{name}")
                finally:
                    os.close(fd)
            elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                try:
                    fd, st = open_regular(parent, entry)
                except Missing:
                    return
                with os.fdopen(fd, "rb") as handle:
                    item = info(rel, st)
                    item.size = st.st_size
                    tar.addfile(item, handle)
            else:
                skipped += 1

        for top in tops:
            parts = split(top)
            try:
                add(walk(base, parts), parts[-1], top)
            except Missing:
                pass
    if skipped:
        print(f"SKIPPED {skipped}", file=sys.stderr)


OPS = {"write": op_write, "read": op_read, "exists": op_exists, "rm": op_rm, "rmtree": op_rmtree,
       "mkdir": op_mkdir, "mv": op_mv, "pack": op_pack}


def main() -> None:
    if len(sys.argv) < 3 or sys.argv[2] not in OPS:
        fail("użycie: lib-safe-io.py <katalog> <" + "|".join(OPS) + "> ...", 2)
    os.umask(0o077)
    base = open_base(sys.argv[1])
    try:
        OPS[sys.argv[2]](base, *sys.argv[3:])
    except Missing as err:
        print(f"lib-safe-io: brak: {err}", file=sys.stderr)
        sys.exit(3)
    except TypeError:
        fail("złe argumenty", 2)
    except OSError as err:
        fail(f"{err.strerror or err}")


if __name__ == "__main__":
    main()

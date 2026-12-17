# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wymiana plików między skryptami hosta (root) a katalogami łącznika (config/, data/matter, data/supla,
data/bridge, data/zigbee) bez podążania za dowiązaniami.

Uruchamiany przez host/lib-safe-io.sh (`m2s_io`) jako root, z `python3 -I -S`. Zanim dotknie czegokolwiek,
sam zrzuca uprawnienia (setgroups([]), setresgid/setresuid na uid/gid 1000, sprawdzenie, że się udało),
ustawia PR_SET_NO_NEW_PRIVS i PR_SET_DUMPABLE=0 (konto uid 1000 nie może go śledzić ptrace ani czytać
/proc/<pid>/fd), zakłada nową sesję (bez terminala sterującego) i zamyka deskryptory powyżej 2. Wejście
i wyjście to zawsze potoki skryptu, nigdy terminal roota. Uruchomiony bez roota (testy) działa z prawami
uruchamiającego; jako root, który nie może zrzucić uprawnień, odmawia pracy.

Każda ścieżka jest otwierana element po elemencie od deskryptora katalogu bazowego (openat z O_NOFOLLOW),
więc dowiązanie podłożone w katalogu łącznika - także podmienione w trakcie działania - nie prowadzi
nigdzie poza ten katalog:

    write <ścieżka> <prawa> [--sanitize]  wejście -> nowy plik tymczasowy (O_EXCL) -> renameat na miejsce;
                                           istniejący plik albo dowiązanie jest zastępowane, nie otwierane
    read <ścieżka> [limit]                 zwykły plik z jednym dowiązaniem twardym -> wyjście
    exists <ścieżka>                       kod 0 - zwykły plik, 3 - brak, 4 - coś innego
    rm <ścieżka>...                        usuwa pliki i dowiązania (brak nie jest błędem), katalogów nie
    rmtree <ścieżka>                       usuwa plik albo całe drzewo katalogu (bez wchodzenia w dowiązania);
                                           bez rekurencji, katalogi bez praw dostępu dostają u+rwx
    mkdir <ścieżka> <prawa>                katalog (z nadrzędnymi), prawa ustawiane przez deskryptor
    mv <źródło> <cel>                      renameat w obrębie katalogu bazowego
    pack <ścieżka>... [--exclude WZÓR]... [--rename Z=NA]...
                                           archiwum tar (bez kompresji) na wyjście: tylko zwykłe pliki
                                           z jednym dowiązaniem i katalogi o nazwach, które przyjmie
                                           odtworzenie (host/lib-archive.sh), w jego limitach (ścieżka,
                                           liczba, rozmiar); reszta jest pomijana i liczona („SKIPPED n”
                                           na stderr), bity setuid/setgid/sticky nie trafiają do archiwum

Ścieżki są względne wobec katalogu bazowego (pierwszy argument), bez „..”, „.” i pustych elementów.
Katalog bazowy musi należeć do uid 1000 albo do roota. Kody: 0 - dobrze, 1 - błąd, 2 - złe wywołanie,
3 - brak pliku.
"""

from __future__ import annotations

import fnmatch
import os
import secrets
import stat
import sys
import tarfile
import time
from typing import BinaryIO, NoReturn

BRIDGE_UID = 1000
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
WRITE_LIMIT = 256 * 1024 * 1024
READ_LIMIT = 16 * 1024 * 1024
CHUNK = 1024 * 1024
# Limity drzew łącznika (katalog bez praw, tysiące poziomów, miliony plików nie mogą zablokować kopii ani
# resetu). Pakowanie: trochę poniżej limitów kontroli archiwum przy odtworzeniu (host/lib-archive.sh: 200 000
# elementów, 4 GB, ścieżka 1024 B, element 255 B) - reszta archiwum (data/otbr, .env) pakowana przez roota
# musi się jeszcze zmieścić, a przekroczenie ma dać „kopię niepełną”, nie kopię, której nie da się odtworzyć.
PACK_MAX_DEPTH = 64
PACK_MAX_MEMBERS = 190_000
PACK_MAX_BYTES = 4 * 1024 * 1024 * 1024 - 256 * 1024 * 1024
PACK_MAX_PATH = 1024   # GNU tar przy rozpakowaniu w katalogu odtworzenia: „File name too long” przy ok. 4 KB
PACK_MAX_NAME = 255
RMTREE_MAX_ENTRIES = 5_000_000
TIME_LIMIT = float(os.environ.get("M2S_IO_TIME_LIMIT", "1200"))

PR_GET_DUMPABLE, PR_SET_DUMPABLE, PR_SET_NO_NEW_PRIVS, PR_GET_NO_NEW_PRIVS = 3, 4, 38, 39


class Missing(Exception):
    pass


def fail(message: str, code: int = 1) -> NoReturn:
    print(f"lib-safe-io: {message}", file=sys.stderr)
    sys.exit(code)


def isolate() -> None:
    """Nowa sesja, deskryptory 0-2, zrzucenie uprawnień, bez śledzenia - przed jakimkolwiek dostępem do plików."""
    os.closerange(3, 65536)
    try:
        os.setsid()
    except PermissionError:
        # lider grupy procesów (wywołanie wprost z powłoki): nowa sesja w procesie potomnym
        pid = os.fork()
        if pid:
            _, status = os.waitpid(pid, 0)
            os._exit(os.waitstatus_to_exitcode(status) & 0xFF)
        os.setsid()
    if os.geteuid() == 0 or os.getuid() == 0:
        try:
            os.setgroups([])
            os.setresgid(BRIDGE_UID, BRIDGE_UID, BRIDGE_UID)
            os.setresuid(BRIDGE_UID, BRIDGE_UID, BRIDGE_UID)
        except OSError as err:
            fail(f"nie można zrzucić uprawnień do uid {BRIDGE_UID} ({err.strerror}) - odmawiam pracy jako root")
        if (os.getresuid() != (BRIDGE_UID,) * 3 or os.getresgid() != (BRIDGE_UID,) * 3
                or set(os.getgroups()) - {BRIDGE_UID}):
            fail("uprawnienia nie zostały zrzucone - odmawiam pracy")
        try:
            os.setuid(0)
        except PermissionError:
            pass
        else:
            fail("po zrzuceniu uprawnień nadal można wrócić do roota - odmawiam pracy")
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl.restype = ctypes.c_int
        zero = ctypes.c_ulong(0)
        if (libc.prctl(PR_SET_NO_NEW_PRIVS, ctypes.c_ulong(1), zero, zero, zero) != 0
                or libc.prctl(PR_SET_DUMPABLE, ctypes.c_ulong(0), zero, zero, zero) != 0):
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
        if (libc.prctl(PR_GET_DUMPABLE, zero, zero, zero, zero) != 0
                or libc.prctl(PR_GET_NO_NEW_PRIVS, zero, zero, zero, zero) != 1):
            raise OSError(0, "prctl nie zadziałał")
    except (ImportError, OSError, AttributeError) as err:
        fail(f"nie można wyłączyć śledzenia procesu (prctl: {err}) - odmawiam pracy")


def split(rel: str) -> list[str]:
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") or "\0" in p for p in parts):
        fail(f"niedozwolona ścieżka: {rel!r}", 2)
    return parts


def archive_name_ok(name: str) -> bool:
    """Reguła nazw z host/lib-archive.sh (m2s_check_archive): drukowalne ASCII bez „\\”."""
    return all(" " <= ch <= "~" for ch in name) and "\\" not in name and name not in (".", "..")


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


def open_dir_writable(parent: int, name: str, st: os.stat_result) -> int:
    """Katalog do usuwania zawartości; własny katalog bez praw (np. 000) dostaje najpierw u+rwx.
    chmod po nazwie: proces ma prawa uid 1000, więc nawet podmiana na dowiązanie zmieni tylko jego pliki."""
    if st.st_uid == os.geteuid() and (st.st_mode & 0o700) != 0o700:
        os.chmod(name, stat.S_IMODE(st.st_mode) | 0o700, dir_fd=parent)
    return os.open(name, DIR_FLAGS, dir_fd=parent)


def rmtree_at(parent: int, name: str) -> int:
    """Usuwa drzewo bez rekurencji (głębokość bez znaczenia, jeden otwarty katalog naraz). Zwraca liczbę
    elementów, których nie dało się usunąć; nie przerywa przy pierwszym błędzie."""
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(name, dir_fd=parent)
        return 0
    deadline = time.monotonic() + TIME_LIMIT
    errors = seen = 0
    try:
        cur = open_dir_writable(parent, name, st)
    except OSError:
        return 1
    # Stos poziomów: (nazwa katalogu w nadrzędnym, lista podkatalogów do usunięcia).
    stack: list[tuple[str, list[str]]] = []

    def scan(fd: int) -> list[str]:
        nonlocal errors, seen
        subdirs = []
        with os.scandir(fd) as entries:
            for entry in entries:
                seen += 1
                try:
                    if entry.is_dir(follow_symlinks=False):
                        subdirs.append(entry.name)
                    else:
                        os.unlink(entry.name, dir_fd=fd)
                except FileNotFoundError:
                    pass
                except OSError:
                    errors += 1
        return subdirs

    stack.append((name, scan(cur)))
    while stack:
        if seen > RMTREE_MAX_ENTRIES or time.monotonic() > deadline:
            os.close(cur)
            fail(f"usuwanie przerwane: ponad {RMTREE_MAX_ENTRIES} elementów albo {TIME_LIMIT:.0f} s")
        here, todo = stack[-1]
        if todo:
            child = todo.pop()
            try:
                cst = os.stat(child, dir_fd=cur, follow_symlinks=False)
                if not stat.S_ISDIR(cst.st_mode):
                    os.unlink(child, dir_fd=cur)
                    continue
                nxt = open_dir_writable(cur, child, cst)
            except FileNotFoundError:
                continue
            except OSError:
                errors += 1
                continue
            os.close(cur)
            cur = nxt
            stack.append((child, scan(cur)))
            continue
        stack.pop()
        if not stack:
            os.close(cur)
            try:
                os.rmdir(here, dir_fd=parent)
            except OSError:
                errors += 1
            break
        up = os.open("..", DIR_FLAGS, dir_fd=cur)
        os.close(cur)
        cur = up
        try:
            os.rmdir(here, dir_fd=cur)
        except FileNotFoundError:
            pass
        except OSError:
            errors += 1
    return errors


def op_rmtree(base: int, rel: str) -> None:
    parts = split(rel)
    try:
        errors = rmtree_at(walk(base, parts), parts[-1])
    except Missing:
        return
    if errors:
        fail(f"{rel}: nie udało się usunąć {errors} elementów")


def op_mkdir(base: int, rel: str, mode: str) -> None:
    parts = split(rel) + ["."]
    fd = walk(base, parts, create=int(mode, 8) & 0o777)
    os.fchmod(fd, int(mode, 8) & 0o777)


def op_mv(base: int, src: str, dst: str) -> None:
    s, d = split(src), split(dst)
    os.rename(s[-1], d[-1], src_dir_fd=walk(base, s), dst_dir_fd=walk(base, d))


class Padded:
    """Plik do tarfile: dokładnie `size` bajtów - plik skrócony w trakcie pakowania jest dopełniany zerami
    (zamiast przerwania całej kopii), a dłuższy ucinany."""

    def __init__(self, handle: BinaryIO, size: int) -> None:
        self.handle, self.left, self.short = handle, size, False

    def read(self, n: int = -1) -> bytes:
        n = self.left if n < 0 else min(n, self.left)
        data = self.handle.read(n) if n else b""
        if len(data) < n:
            self.short = True
            data += bytes(n - len(data))
        self.left -= len(data)
        return data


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
    deadline = time.monotonic() + TIME_LIMIT
    skipped = members = total = 0
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as tar:

        def info(name: str, st: os.stat_result) -> tarfile.TarInfo:
            item = tarfile.TarInfo(renames.get(name, name))
            # Bez setuid, setgid i sticky (kontrola archiwum je odrzuca - łącznik mógłby tak zablokować każdą kopię).
            item.mode, item.uid, item.gid, item.mtime = st.st_mode & 0o777, st.st_uid, st.st_gid, int(st.st_mtime)
            return item

        def add_file(parent: int, entry: str, rel: str) -> None:
            nonlocal skipped, members, total
            try:
                fd, st = open_regular(parent, entry)
            except Missing:
                return
            if members >= PACK_MAX_MEMBERS or total + st.st_size > PACK_MAX_BYTES:
                os.close(fd)
                skipped += 1
                return
            with os.fdopen(fd, "rb") as handle:
                item = info(rel, st)
                item.size = st.st_size
                source = Padded(handle, st.st_size)
                tar.addfile(item, source)  # type: ignore[arg-type]
                if source.short:
                    print(f"lib-safe-io: {rel}: plik skrócony w trakcie pakowania", file=sys.stderr)
            members += 1
            total += st.st_size

        def pack_tree(parent: int, entry: str, rel: str) -> None:
            """Bez rekurencji: stos (deskryptor, ścieżka, pozostałe nazwy), najwyżej PACK_MAX_DEPTH poziomów."""
            nonlocal skipped, members
            stack: list[tuple[int, str, list[str]]] = []

            def enter(par: int, name: str, path: str) -> None:
                nonlocal skipped, members
                if len(stack) >= PACK_MAX_DEPTH or members >= PACK_MAX_MEMBERS:
                    skipped += 1
                    return
                try:
                    fd = os.open(name, DIR_FLAGS, dir_fd=par)
                    names = sorted(e.name for e in os.scandir(fd))
                except FileNotFoundError:
                    return
                except OSError:      # katalog bez praw odczytu albo podmieniony: pomijany, nie przerywa kopii
                    skipped += 1
                    return
                item = info(path, os.fstat(fd))
                item.type = tarfile.DIRTYPE
                tar.addfile(item)
                members += 1
                names.reverse()
                stack.append((fd, path, names))

            visit(parent, entry, rel, enter)
            while stack:
                if time.monotonic() > deadline:
                    fail(f"pakowanie przerwane po {TIME_LIMIT:.0f} s")
                fd, path, names = stack[-1]
                if not names:
                    os.close(fd)
                    stack.pop()
                    continue
                name = names.pop()
                visit(fd, name, f"{path}/{name}", enter)

        def visit(parent: int, entry: str, rel: str, enter) -> None:  # type: ignore[no-untyped-def]
            nonlocal skipped
            if any(fnmatch.fnmatchcase(rel, pattern) for pattern in excludes):
                return
            if not archive_name_ok(entry) or len(entry) > PACK_MAX_NAME or len(renames.get(rel, rel)) > PACK_MAX_PATH:
                skipped += 1
                return
            try:
                st = os.stat(entry, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return
            if stat.S_ISDIR(st.st_mode):
                enter(parent, entry, rel)
            elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                add_file(parent, entry, rel)
            else:
                skipped += 1

        for top in tops:
            parts = split(top)
            try:
                pack_tree(walk(base, parts), parts[-1], top)
            except Missing:
                pass
    if skipped:
        print(f"SKIPPED {skipped}", file=sys.stderr)


def op_selftest(base: int) -> None:
    """Stan procesu po isolate() (testy): uid, gid, grupy, dumpable, no_new_privs, sesja, deskryptory."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    zero = ctypes.c_ulong(0)
    import json

    print(json.dumps({"uid": os.getresuid(), "gid": os.getresgid(), "groups": sorted(os.getgroups()),
                      "dumpable": libc.prctl(PR_GET_DUMPABLE, zero, zero, zero, zero),
                      "nnp": libc.prctl(PR_GET_NO_NEW_PRIVS, zero, zero, zero, zero), "session": os.getsid(0) == os.getpid(),
                      "fds": sorted(int(n) for n in os.listdir("/proc/self/fd")),
                      "links": [os.readlink(f"/proc/self/fd/{fd}") for fd in (0, 1, 2)]}))


OPS = {"write": op_write, "read": op_read, "exists": op_exists, "rm": op_rm, "rmtree": op_rmtree,
       "mkdir": op_mkdir, "mv": op_mv, "pack": op_pack, "selftest": op_selftest}


def main() -> None:
    isolate()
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

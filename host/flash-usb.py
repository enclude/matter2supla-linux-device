# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wgranie z kreatora i zmiana roli Thread w jednej sesji z programatorem ESP."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import socket
import stat
import subprocess
import sys
import termios
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
radio = SimpleNamespace(**runpy.run_path(str(HERE / "lib-radio-box.py")))
fw = SimpleNamespace(**runpy.run_path(str(HERE.parent / "webflasher" / "firmware_tool.py")))
RELEASES = "https://github.com/enclude/matter2supla-linux-device/releases"
BACKUP_ROOTS = ("/var/backups", "/opt/matter2supla/backups-reconnect")
THREAD_CHIPS = {"esp32c5", "esp32c6"}
MIB = 1024 * 1024
FLASH_SIZES = {f"{mb}MB": mb * MIB for mb in (2, 4, 8, 16, 32)}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def image_name(chip, kind, native):
    if chip not in fw.CHIPS:
        raise ValueError("obsługiwane są tylko ESP32-C5, C6 i H2")
    if kind == "ot_rcp":
        return f"ot_rcp-{chip}-{'usb' if native else 'uart'}.bin"
    if kind not in ("zigbee-ncp", "thread-br") or chip == "esp32h2":
        raise ValueError("brak odpowiedniego obrazu dla tego układu i roli")
    if native:
        raise ValueError("obraz pudełka z wydania wymaga konsoli UART. Użyj mostka USB-UART "
                         "albo wariantu dla swojej płytki z konsolą USB Serial/JTAG")
    return f"m2s-{kind}-{chip}.bin"


def download(url, path, limit):
    subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--max-time", "180",
                    "--max-filesize", str(limit), "-o", str(path), url], check=True)


def get_image(directory, name):
    manifest = directory / "firmware.json"
    download(f"{RELEASES}/latest/download/firmware.json", manifest, 256 * 1024)
    index = fw.load_index(manifest)
    tag = index["version"]
    if (index.get("project") != "matter2supla-linux-device" or index.get("channel") != "stable"
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)):
        raise ValueError("spis nie pochodzi ze stabilnego wydania Matter2Supla")
    entry = next((e for e in index["files"] if e["name"] == name), None)
    if entry is None:
        raise ValueError(f"wydanie {tag} nie zawiera {name}")
    path = directory / name
    download(f"{RELEASES}/download/{tag}/{name}", path, entry["size"])
    if path.stat().st_size != entry["size"] or fw.sha256_of(path) != entry["sha256"]:
        raise ValueError("niezgodny rozmiar lub SHA-256 obrazu")
    fw.inspect(path, entry)
    return tag, path.read_bytes()


def check_port(port, identity, fd=None):
    if radio.usb_identity(port) != identity:
        raise ValueError("zmieniła się płytka lub port USB")
    key = radio.device_key(port)
    if not key or key[0] != "chr" or any(k == key for _, k in radio.configured_ports()):
        raise ValueError("port nieprawidłowy lub przypisany do instalacji")
    if fd is not None and os.fstat(fd).st_rdev != key[1]:
        raise ValueError("port zmienił się podczas pracy")
    radio.check_free(port)


def confirm_write(port, chip, size, blank, name, tag, web_fd=None):
    if web_fd is None:
        return input("Wpisz WGRYWAJ, aby kontynuować (Enter anuluje): ") == "WGRYWAJ"
    # Prywatne gniazdo lokalne od rodzica. Dane pochodzą z bieżącej sesji ROM.
    # Utrata połączenia, anulowanie i przekroczenie czasu zawsze oznaczają odmowę.
    with socket.socket(fileno=web_fd) as channel:
        if channel.family != socket.AF_UNIX or channel.type != socket.SOCK_SEQPACKET:
            raise ValueError("nieprawidłowy kanał potwierdzenia")
        channel.settimeout(310)
        channel.sendall(json.dumps(dict(port=port, chip=chip, size=size, blank=blank,
                                        image=name, version=tag)).encode())
        return channel.recv(16) == b"WGRYWAJ"


def program(tool, esp, port, identity, native, kind, web_fd=None):
    chip = esp.CHIP_NAME.lower().replace("-", "")
    name = image_name(chip, kind, native)
    if esp.secure_download_mode or esp.get_secure_boot_enabled() or esp.get_flash_encryption_enabled():
        raise ValueError("płytka ma aktywne zabezpieczenia pamięci lub rozruchu. Przerwano")
    esp = tool.run_stub(esp)
    tool.attach_flash(esp)
    size = tool.detect_flash_size(esp)
    if size not in ("2MB", "4MB", "8MB", "16MB", "32MB"):
        raise ValueError("nieobsługiwany rozmiar pamięci flash")
    mb = int(size[:-2])
    if mb < 4 and kind != "ot_rcp":
        raise ValueError("pudełko wymaga co najmniej 4 MB pamięci")
    # Porównanie całej pamięci ze skasowaną flash bez pobierania danych płytki.
    block = 1024 * 1024
    empty = hashlib.md5(b"\xff" * block, usedforsecurity=False).hexdigest()
    blank = all(esp.flash_md5sum(i * block, block) == empty for i in range(mb))
    print(f"{port}, {esp.CHIP_NAME}, {size}. " + ("Pamięć pusta." if blank else
          "Pamięć zawiera program lub dane. Nie potwierdzono rodzaju firmware."))
    tag, image = get_image(Path.cwd(), name)
    if len(image) > mb * block:
        raise ValueError("obraz nie mieści się w pamięci")
    print(f"Wgranie {name} ({tag}) skasuje całą pamięć płytki, w tym sieć i parowania.")
    if not confirm_write(port, esp.CHIP_NAME, size, blank, name, tag, web_fd):
        raise SystemExit(4)
    check_port(port, identity, esp._port.fileno())
    tool.write_flash(esp, [(0, image)], erase_all=True)
    tool.verify_flash(esp, [(0, image)])


@contextmanager
def backup_parent(path):
    parts = path.split("/")[1:]
    if (not any(path.startswith(root + "/") for root in BACKUP_ROOTS)
            or any(part in ("", ".", "..") for part in parts)):
        raise ValueError("nieprawidłowa ścieżka katalogu kopii flash")
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise ValueError("katalog nadrzędny kopii musi należeć do roota i być zapisywalny tylko przez roota")
        yield fd, parts[-1]
    finally:
        os.close(fd)


@contextmanager
def backup_directory(parent, name, create=False):
    if create:
        os.mkdir(name, 0o700, dir_fd=parent)
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("katalog kopii flash musi należeć do roota i mieć prawa 0700")
        if create:
            os.fsync(parent)
        yield fd
    finally:
        os.close(fd)


def save_private(directory, name, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb") as file:
        if file.write(data) != len(data):
            raise OSError("nie zapisano całego pliku kopii flash")
        file.flush()
        os.fsync(file.fileno())
    os.fsync(directory)


def read_private(directory, name, limit):
    # O_NONBLOCK pozwala bez czekania odrzucić m.in. podstawiony potok nazwany.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size > limit):
            raise ValueError("nieprawidłowy plik w katalogu kopii flash")
        data = file.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("rozmiar pliku kopii flash zmienił się przy odczycie")
        return data


def check_runtime_tree(directory, durable):
    def traversal_error(error):
        raise error

    for base, directories, files, current in os.fwalk(".", dir_fd=directory, onerror=traversal_error):
        for name in directories + files:
            info = os.stat(name, dir_fd=current, follow_symlinks=False)
            if info.st_uid != os.geteuid():
                raise ValueError("plik lub katalog esptool nie należy do roota")
            # Standardowe dowiązanie venv na 64-bitowym Linuksie prowadzi do własnego lib/.
            if (base == "." and name == "lib64" and stat.S_ISLNK(info.st_mode)
                    and os.readlink(name, dir_fd=current) == "lib"):
                continue
            if info.st_mode & 0o022:
                raise ValueError("plik lub katalog esptool jest zapisywalny przez grupę lub innych")
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("niedozwolony typ pliku w katalogu esptool")
            if durable:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=current)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        if durable:
            os.fsync(current)
    interpreter = os.stat("bin/python", dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(interpreter.st_mode) or not interpreter.st_mode & stat.S_IXUSR:
        raise ValueError("brak działającego interpretera w lokalnym środowisku esptool")


def require_migration_terminal():
    if os.geteuid() != 0 or not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        raise ValueError("kopia i odzyskiwanie flash wymagają terminala roota")


def migration_runtime(mode, path):
    require_migration_terminal()
    with backup_parent(path) as (parent, name):
        name += ".esptool"
        if mode == "--reserve-runtime":
            with backup_directory(parent, name, create=True):
                return
        try:
            with backup_directory(parent, name) as directory:
                seal = mode == "--seal-runtime"
                if not seal and read_private(directory, "runtime-ready", 2) != b"1\n":
                    raise ValueError("lokalne środowisko esptool nie zostało przygotowane do odzyskiwania")
                check_runtime_tree(directory, durable=seal)
                if seal:
                    save_private(directory, "runtime-ready", b"1\n")
        except FileNotFoundError:
            raise ValueError("brak kompletnego lokalnego środowiska esptool dla tej migracji") from None


def valid_geometry(chip, size):
    # esptool 5.2 obsługuje >16 MiB w stubie C5. Dla C6 nie ma takiej gwarancji.
    return chip in THREAD_CHIPS and size in FLASH_SIZES.values() and (chip != "esp32c6" or size <= 16 * MIB)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_backup(directory):
    try:
        state = json.loads(read_private(directory, "flash.json", 1024))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("uszkodzone metadane kopii flash") from None
    if (not isinstance(state, dict) or type(state.get("schema")) is not int or state["schema"] != 1
            or not isinstance(state.get("chip"), str) or type(state.get("size")) is not int
            or not valid_geometry(state["chip"], state["size"])
            or not isinstance(state.get("mac"), str) or not re.fullmatch(r"[a-f0-9]{12}", state["mac"])
            or not isinstance(state.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", state["sha256"])):
        raise ValueError("nieprawidłowe metadane kopii flash")
    data = read_private(directory, "flash.bin", state["size"])
    if len(data) != state["size"] or sha256(data) != state["sha256"]:
        raise ValueError("rozmiar lub SHA-256 kopii flash są niezgodne")
    return state, data


@contextmanager
def programmer_step(error):
    # Diagnostyka esptool może zawierać surowe ramki z danymi odczytanymi z flash.
    with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
        try:
            yield
        except Exception:
            raise ValueError(error) from None


def check_migration_port(port, identity, esp, mac):
    check_port(port, identity, esp._port.fileno())
    with programmer_step("utracono odczyt tożsamości układu"):
        current = bytes(esp.read_mac("BASE_MAC")).hex()
    if current != mac:
        raise ValueError("zmienił się bazowy MAC układu")


def prepare_migration(tool, esp, expected_mac=None, expected_chip=None, *, expected_eui64=None):
    chip = esp.CHIP_NAME.lower().replace("-", "")
    if chip not in THREAD_CHIPS or (expected_chip is not None and chip != expected_chip):
        raise ValueError("wymagany zgodny układ ESP32-C5 lub ESP32-C6")
    with programmer_step("nie można odczytać zabezpieczeń i MAC układu"):
        protected = (esp.secure_download_mode or esp.get_secure_boot_enabled()
                     or esp.get_flash_encryption_enabled())
        mac = None if protected else bytes(esp.read_mac("BASE_MAC")).hex()
        eui64 = None
        if not protected and expected_eui64 is not None:
            eui64 = bytes(esp.read_mac("EUI64")).hex()
    if protected:
        raise ValueError("układ ma aktywną ochronę pamięci, rozruchu lub trybu pobierania")
    if (not re.fullmatch(r"[a-f0-9]{12}", mac) or mac in ("0" * 12, "f" * 12)
            or (expected_mac is not None and mac != expected_mac)):
        raise ValueError("bazowy MAC układu jest niezgodny z oczekiwaną tożsamością")
    if expected_eui64 is not None and eui64 != expected_eui64:
        raise ValueError("sprzętowy EUI-64 układu jest inny niż adres odczytany przez Spinel")
    with programmer_step("nie można przygotować pamięci flash do odczytu"):
        esp = tool.run_stub(esp)
        tool.attach_flash(esp)
        size = FLASH_SIZES.get(tool.detect_flash_size(esp))
    if not valid_geometry(chip, size):
        raise ValueError("nieobsługiwany rozmiar pamięci flash tego układu")
    # esptool 5.2.0 przy kolejnej próbie otwiera ponownie urządzenie ze ścieżki.
    # Zapis ma pozostać na deskryptorze użytym do potwierdzenia tożsamości ESP.
    esp.WRITE_FLASH_ATTEMPTS = 1
    return esp, chip, mac, size


def confirm_migration(prompt, word):
    try:
        if input(prompt) == word:
            return
    except EOFError:
        pass
    raise SystemExit(4)


def change_thread_firmware(tool, esp, port, identity, kind, parent, name, expected_identity):
    if kind == "thread-br":
        esp, chip, mac, size = prepare_migration(tool, esp, expected_eui64=expected_identity)
    else:
        esp, chip, mac, size = prepare_migration(tool, esp, expected_mac=expected_identity)
    with programmer_step("brak fabrycznego EUI-64 układu"):
        eui64 = bytes(esp.read_mac("EUI64")).hex()
    if not re.fullmatch(r"[a-f0-9]{16}", eui64) or eui64 in ("0" * 16, "f" * 16):
        raise ValueError("nieprawidłowy fabryczny EUI-64 układu")
    if kind == "thread-br" and size < 4 * MIB:
        raise ValueError("pudełko Thread wymaga co najmniej 4 MB pamięci")
    target = image_name(chip, kind, False)
    tag, image = get_image(Path.cwd(), target)
    if len(image) > size:
        raise ValueError("obraz nie mieści się w pamięci")
    print(f"{port}, {esp.CHIP_NAME}, {size // MIB} MB. Kopia całej pamięci może zawierać dane sieci.")
    confirm_migration("Wpisz KOPIUJ, aby odczytać całą pamięć flash (Enter anuluje): ", "KOPIUJ")
    check_migration_port(port, identity, esp, mac)
    print("Odczytuję i sprawdzam całą pamięć flash. Może to potrwać kilka minut.", flush=True)
    with backup_directory(parent, name, create=True) as directory:
        with programmer_step("nie udało się odczytać całej pamięci flash"):
            data = tool.read_flash(esp, 0, size, no_progress=True)
        if len(data) != size:
            raise ValueError("odczyt pamięci flash jest niepełny")
        with programmer_step("kopia nie odpowiada zawartości pamięci flash"):
            tool.verify_flash(esp, [(0, data)])
        blank = data.count(b"\xff") == size
        state = dict(schema=1, chip=chip, mac=mac, eui64=eui64, size=size, sha256=sha256(data), blank=blank)
        save_private(directory, "flash.bin", data)
        save_private(directory, "flash.json", json.dumps(state).encode())
        del data
        load_backup(directory)
        print("Zapisano zweryfikowaną kopię flash. " + ("Pamięć pusta." if blank else
              "Pamięć zawiera program lub dane. Nie potwierdzono rodzaju firmware."))
        print(f"Wgranie {target} ({tag}) skasuje całą pamięć płytki, w tym sieć i parowania.")
        confirm_migration("Wpisz WGRYWAJ, aby kontynuować (Enter anuluje): ", "WGRYWAJ")
        check_migration_port(port, identity, esp, mac)
        # Znacznik trwały także po utracie zasilania w chwili kasowania lub zapisu.
        save_private(directory, "write-started", b"1\n")
        with programmer_step("błąd wgrania lub weryfikacji. Zachowano kopię do odzyskiwania"):
            tool.write_flash(esp, [(0, image)], erase_all=True)
            tool.verify_flash(esp, [(0, image)])


def restore_thread_firmware(tool, esp, port, identity, state, data):
    esp, _, mac, size = prepare_migration(tool, esp, state["mac"], state["chip"])
    if size != state["size"]:
        raise ValueError("rozmiar układu flash różni się od rozmiaru z kopii")
    print(f"{port}, {esp.CHIP_NAME}, {size // MIB} MB. Potwierdzono ten sam bazowy MAC i SHA-256 kopii.")
    print("Odzyskiwanie skasuje obecną zawartość flash i zapisze pełną kopię.")
    confirm_migration("Wpisz ODTWARZAJ, aby odzyskać zawartość flash (Enter anuluje): ", "ODTWARZAJ")
    check_migration_port(port, identity, esp, mac)
    print("Odtwarzam i sprawdzam całą pamięć flash.", flush=True)
    with programmer_step("błąd odtworzenia lub weryfikacji. Kopia flash jest nadal dostępna"):
        # Parametry „keep” esptool zachowują bajty nagłówka oryginalnego obrazu.
        tool.write_flash(esp, [(0, data)], erase_all=True)
        tool.verify_flash(esp, [(0, data)])


@contextmanager
def esp_session(tool, serial, port, identity):
    check_port(port, identity)
    tty = Path(port).resolve().name
    info = radio.usb_info(tty)
    if not info.get("vid") or info["vid"] == "303a":
        raise ValueError("zmiana roli wymaga zewnętrznego mostka USB-UART")
    class CheckedSerial(serial.Serial):
        def _reconfigure_port(self, force_update=False):
            # pySerial jest tu po open(), ale przed zmianą termios i linii modemu.
            if self.is_open:
                return super()._reconfigure_port(force_update)
            fcntl.ioctl(self.fd, termios.TIOCEXCL)
            try:
                check_port(port, identity, self.fd)
                if radio.usb_info(tty) != info:
                    raise ValueError("zmienił się mostek USB-UART")
                return super()._reconfigure_port(force_update)
            except BaseException:
                with suppress(OSError):
                    fcntl.ioctl(self.fd, termios.TIOCNXCL)
                raise

    stream = CheckedSerial(baudrate=115200, exclusive=True)
    stream.dtr = stream.rts = False
    stream.port = port
    with stream:
        try:
            with programmer_step("nie można połączyć się z programatorem ROM"):
                esp = tool.detect_chip(stream)
            try:
                yield esp
            finally:
                # Po awarii zapisu lub odmowie zachowaj przyczynę także wtedy, gdy reset się nie uda.
                active_error = sys.exc_info()[0] is not None
                try:
                    with programmer_step("nie udało się zresetować układu po programowaniu"):
                        tool.reset_chip(esp)
                except ValueError:
                    if not active_error:
                        raise
        finally:
            active_error = sys.exc_info()[0] is not None
            try:
                if stream.is_open:
                    fcntl.ioctl(stream.fileno(), termios.TIOCNXCL)
            except OSError:
                if not active_error:
                    raise


def migrate_terminal(tool, serial, port, kind, identity, extra):
    require_migration_terminal()
    mode, path, *options = extra
    if sys.prefix != path + ".esptool":
        raise ValueError("użyj lokalnego środowiska esptool przygotowanego dla tej migracji")
    expected_identity = None
    id_args = {"ot_rcp": ("--expect-box-fd", 12), "thread-br": ("--expect-rcp-fd", 16)}
    if mode == "--backup-dir" and kind in id_args:
        flag, length = id_args[kind]
        if options != [flag, "4"]:
            raise ValueError("brak oczekiwanej tożsamości układu ESP")
        with os.fdopen(4, "rb") as pipe:
            if not stat.S_ISFIFO(os.fstat(pipe.fileno()).st_mode):
                raise ValueError("oczekiwany identyfikator ESP musi pochodzić z potoku")
            value = pipe.read(length + 2)
        if len(value) != length + 1 or not re.fullmatch(rb"[a-f0-9]+\n", value):
            raise ValueError(f"oczekiwany identyfikator ESP musi zawierać {length} małych cyfr szesnastkowych")
        expected_identity = value[:-1].decode()
    elif options or (mode, kind) != ("--restore-dir", "restore"):
        raise ValueError("nieprawidłowe opcje zmiany roli Thread")
    old_umask = os.umask(0o077)
    try:
        with backup_parent(path) as (parent, name):
            if mode == "--backup-dir":
                try:
                    os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("katalog kopii flash już istnieje")
                state = data = None
            else:
                with backup_directory(parent, name) as directory:
                    if read_private(directory, "write-started", 2) != b"1\n":
                        raise ValueError("brak znacznika rozpoczętego wgrania")
                    state, data = load_backup(directory)
            with esp_session(tool, serial, port, identity) as esp:
                if mode == "--backup-dir":
                    change_thread_firmware(tool, esp, port, identity, kind, parent, name, expected_identity)
                else:
                    restore_thread_firmware(tool, esp, port, identity, state, data)
    finally:
        os.umask(old_umask)


def main():
    if len(sys.argv) == 3 and sys.argv[1] in ("--reserve-runtime", "--seal-runtime", "--check-runtime"):
        migration_runtime(*sys.argv[1:])
        return
    import esptool
    import serial

    port, kind, identity, *extra = sys.argv[1:]
    if len(extra) >= 2 and extra[0] in ("--backup-dir", "--restore-dir"):
        migrate_terminal(esptool, serial, port, kind, identity, extra)
        return
    web_fd = None
    if extra:
        if len(extra) != 2 or extra[0] != "--web-fd" or not extra[1].isdigit():
            raise ValueError("nieprawidłowe źródło potwierdzenia")
        web_fd = int(extra[1])
    if (web_fd is None and not sys.stdin.isatty()) or kind not in ("ot_rcp", "zigbee-ncp", "thread-br"):
        raise ValueError("wymagany terminal i poprawny rodzaj firmware")
    check_port(port, identity)
    native = radio.usb_info(Path(port).resolve().name)["vid"] == "303a"
    with serial.Serial(port, baudrate=115200, exclusive=True) as stream:
        check_port(port, identity, stream.fileno())
        fcntl.ioctl(stream.fileno(), termios.TIOCEXCL)
        try:
            esp = esptool.detect_chip(stream)
            try:
                program(esptool, esp, port, identity, native, kind, web_fd)
            finally:
                esptool.reset_chip(esp)
        finally:
            fcntl.ioctl(stream.fileno(), termios.TIOCNXCL)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Przerwano wgrywanie: {exc}", file=sys.stderr)
        sys.exit(1)

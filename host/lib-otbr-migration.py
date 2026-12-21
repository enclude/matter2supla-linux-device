# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Przenoszenie aktywnego datasetu Thread. Pracuje w projekcie Compose i przy blokadzie skryptu hosta."""

import os
import re
import select
import subprocess
import sys
import time
import unicodedata


MAX_DATASET_HEX = 508  # OT_OPERATIONAL_DATASET_MAX_LENGTH = 254 bajty
HEX = re.compile(rb"[0-9a-fA-F]+")
EUI64_HEX = re.compile(rb"[0-9a-fA-F]{16}")
OT_CTL = ("docker", "compose", "exec", "-T", "otbr", "ot-ctl")
NOT_FOUND = [b"Error 23: NotFound"]
ATTACHED = {b"child", b"router", b"leader"}
ROLES = ATTACHED | {b"disabled", b"detached"}
COMMAND_TIMEOUT = 8
POLL_INTERVAL = 2
STARTUP_TIMEOUT = 45
ATTACH_TIMEOUT = 90
REQUIRED_LENGTHS = {
    0: 3,  # Channel
    1: 2,  # PAN ID
    2: 8,  # Extended PAN ID
    4: 16,  # PSKc
    5: 16,  # Network Key
    7: 8,  # Mesh Local Prefix
    14: 8,  # Active Timestamp
}
REQUIRED_TYPES = REQUIRED_LENGTHS.keys() | {3, 12, 53}  # Network Name, Security Policy, Channel Mask


class MigrationError(Exception):
    """Komunikat bez treści datasetu, polecenia z sekretem i odpowiedzi OTBR."""


def parse_dataset(value: bytes) -> dict[int, bytes]:
    if len(value) > MAX_DATASET_HEX or len(value) % 2 or not HEX.fullmatch(value):
        raise MigrationError("dataset Thread musi być jedną linią TLV w zapisie szesnastkowym")
    data = bytes.fromhex(value.decode("ascii"))
    tlvs = {}
    offset = 0
    while offset < len(data):
        if len(data) - offset < 2:
            raise MigrationError("ucięty nagłówek TLV datasetu Thread")
        kind, length = data[offset:offset + 2]
        end = offset + 2 + length
        if end > len(data):
            raise MigrationError("ucięte pole TLV datasetu Thread")
        if kind in tlvs:
            raise MigrationError("powtórzone pole TLV datasetu Thread")
        tlvs[kind] = data[offset + 2:end]
        offset = end

    if not REQUIRED_TYPES <= tlvs.keys():
        raise MigrationError("brakuje wymaganych pól aktywnego datasetu Thread")
    if 51 in tlvs or 52 in tlvs:  # Pending Timestamp i Delay Timer
        raise MigrationError("dataset zawiera pola oczekującej zmiany Thread")
    if any(len(tlvs[kind]) != length for kind, length in REQUIRED_LENGTHS.items()):
        raise MigrationError("nieprawidłowa długość pola aktywnego datasetu Thread")

    channel = int.from_bytes(tlvs[0][1:], "big")
    if tlvs[0][0] != 0 or not 11 <= channel <= 26:
        raise MigrationError("dataset Thread ma kanał spoza zakresu 802.15.4 2,4 GHz")
    if tlvs[1] == b"\xff\xff" or tlvs[2] in (bytes(8), b"\xff" * 8) or tlvs[7][0] != 0xFD:
        raise MigrationError("dataset Thread ma nieprawidłowy identyfikator lub prefiks sieci")
    try:
        name = tlvs[3].decode("utf-8")
    except UnicodeError:
        raise MigrationError("dataset Thread ma nieprawidłową nazwę sieci") from None
    if not 1 <= len(tlvs[3]) <= 16 or any(unicodedata.category(char) == "Cc" for char in name):
        raise MigrationError("dataset Thread ma nieprawidłową nazwę sieci")
    if len(tlvs[12]) < 3:  # co najmniej czas rotacji i bajt flag Thread 1.1
        raise MigrationError("dataset Thread ma nieprawidłową politykę bezpieczeństwa")
    validate_channel_mask(tlvs[53], channel)
    return tlvs


def validate_channel_mask(data: bytes, channel: int) -> None:
    offset = 0
    page_zero = None
    while offset < len(data):
        if len(data) - offset < 2:
            raise MigrationError("ucięta maska kanałów datasetu Thread")
        page, length = data[offset:offset + 2]
        offset += 2
        if length == 0 or offset + length > len(data) or (page == 0 and (page_zero is not None or length != 4)):
            raise MigrationError("nieprawidłowa maska kanałów datasetu Thread")
        if page == 0:
            page_zero = int.from_bytes(data[offset:offset + length], "big")
        offset += length
    if page_zero is None:
        raise MigrationError("w masce kanałów datasetu Thread brakuje pasma 2,4 GHz")
    # Thread zapisuje kanał 0 w najbardziej znaczącym bicie maski.
    if not page_zero & (1 << (31 - channel)):
        raise MigrationError("w masce kanałów datasetu Thread brakuje aktywnego kanału")


def read_input(count: int) -> list[bytes]:
    limit = count * (MAX_DATASET_HEX + 2)  # LF albo CRLF
    data = sys.stdin.buffer.read(limit + 1)
    lines = data.removesuffix(b"\n").split(b"\n")
    if len(data) > limit or len(lines) != count:
        raise MigrationError(f"oczekiwana liczba wierszy z datasetem Thread na wejściu to {count}")
    return [line.removesuffix(b"\r") for line in lines]


def require_same(expected: dict[int, bytes], actual: bytes) -> None:
    if parse_dataset(actual) != expected:
        raise MigrationError("pełne aktywne datasety Thread różnią się")


def otctl(*args: str) -> list[bytes]:
    # ot-ctl może zwrócić kod 0 dla błędu CLI. Sprawdzamy także dokładne odpowiedzi.
    result = subprocess.run(
        [*OT_CTL, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT,
    )
    if result.returncode:
        raise MigrationError("brak odpowiedzi ot-ctl w kontenerze OTBR")
    return [line.strip().removeprefix(b"> ") for line in result.stdout.splitlines() if line.strip() != b">"]


def set_active_dataset(value: bytes) -> None:
    # W trybie interaktywnym ot-ctl kończy czytanie przy EOF. Zostawiamy
    # wejście otwarte do odpowiedzi CLI, a dopiero potem wysyłamy exit.
    with subprocess.Popen(OT_CTL, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as ctl:
        try:
            ctl.stdin.write(b"dataset set active " + value + b"\n")
            ctl.stdin.flush()
            deadline = time.monotonic() + COMMAND_TIMEOUT
            response = bytearray()
            while len(response) < 2048:
                timeout = max(0, deadline - time.monotonic())
                if not select.select([ctl.stdout], [], [], timeout)[0]:
                    break
                chunk = os.read(ctl.stdout.fileno(), 1024)
                if not chunk:
                    break
                response.extend(chunk)
                # Ostatnia linia może być jeszcze niepełna. Prompt "> "
                # może pojawić się na początku odpowiedzi lub po Done.
                lines = [line.rstrip(b"\r").removeprefix(b"> ") for line in response.split(b"\n")[:-1]]
                if any(line.startswith(b"Error ") for line in lines):
                    break
                if lines == [b"Done"]:
                    ctl.stdin.write(b"exit\n")
                    ctl.stdin.flush()
                    if ctl.wait(timeout=COMMAND_TIMEOUT) == 0:
                        return
                    break
        finally:
            if ctl.poll() is None:
                ctl.kill()
    raise MigrationError("ot-ctl nie potwierdził zapisu datasetu Thread")


def role() -> bytes:
    response = otctl("state")
    if len(response) != 2 or response[0] not in ROLES or response[1] != b"Done":
        raise MigrationError("OTBR nie zwrócił znanej roli Thread")
    return response[0]


def wait_role(roles: set[bytes], timeout: int, failure: str) -> bytes:
    deadline = time.monotonic() + timeout
    while True:
        try:
            current = role()
        except (MigrationError, subprocess.TimeoutExpired):
            current = None
        if current in roles:
            return current
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise MigrationError(failure)
        time.sleep(min(POLL_INTERVAL, remaining))


def read_eui64() -> bytes:
    wait_role(ROLES, STARTUP_TIMEOUT, "OTBR nie odpowiada po uruchomieniu")
    response = otctl("eui64")
    if len(response) != 2 or not EUI64_HEX.fullmatch(response[0]) or response[1] != b"Done":
        raise MigrationError("OTBR nie zwrócił fabrycznego EUI-64 radia")
    return response[0].lower()


def require_quiet_log() -> None:
    # OpenThread zapisuje wejście i wyjście CLI przy OT_LOG_LEVEL_DEBG (5).
    # Domyślne OT_LOG_LEVEL=5 obrazu oznacza syslog NOTICE, czyli poziom 3 OpenThread.
    response = otctl("log", "level")
    if len(response) != 2 or response[0] not in {b"0", b"1", b"2", b"3", b"4"} or response[1] != b"Done":
        raise MigrationError("OTBR musi mieć wyłączony poziom debug przed użyciem datasetu Thread")


def require_no_pending() -> None:
    response = otctl("dataset", "pending", "-x")
    if response == NOT_FOUND:
        return
    if len(response) == 2 and response[1] == b"Done" and HEX.fullmatch(response[0]):
        raise MigrationError("w OTBR oczekuje zmiana datasetu Thread")
    raise MigrationError("nie udało się sprawdzić oczekującej zmiany datasetu Thread")


def get_active() -> bytes | None:
    response = otctl("dataset", "active", "-x")
    if response == NOT_FOUND:
        return None
    if len(response) != 2 or response[1] != b"Done":
        raise MigrationError("nie udało się odczytać aktywnego datasetu OTBR")
    return response[0]


def read_attached() -> bytes:
    if role() not in ATTACHED:
        raise MigrationError("OTBR nie jest dołączony do sieci Thread")
    require_quiet_log()
    require_no_pending()
    active = get_active()
    if active is None:
        raise MigrationError("OTBR nie ma aktywnego datasetu Thread")
    parse_dataset(active)
    if role() not in ATTACHED:
        raise MigrationError("OTBR utracił połączenie z siecią Thread podczas odczytu")
    return active.lower()


def require_done(*args: str) -> None:
    if otctl(*args) != [b"Done"]:
        raise MigrationError(f"OTBR nie potwierdził polecenia {' '.join(args)}")


def apply(value: bytes, expected: dict[int, bytes]) -> None:
    wait_role(ROLES, STARTUP_TIMEOUT, "OTBR nie odpowiada po uruchomieniu")
    require_quiet_log()
    require_no_pending()
    previous = get_active()
    if previous is not None:
        require_same(expected, previous)
        if role() in ATTACHED:
            return

    require_done("thread", "stop")
    require_done("ifconfig", "down")
    require_quiet_log()
    set_active_dataset(value)
    # Nie uruchamiamy stosu dopóki sam zapis nie został potwierdzony pełnym odczytem.
    stored = get_active()
    if stored is None:
        raise MigrationError("OTBR nie zachował aktywnego datasetu Thread po zapisie")
    require_same(expected, stored)
    require_done("ifconfig", "up")
    require_done("thread", "start")
    wait_role(ATTACHED, ATTACH_TIMEOUT, "OTBR nie dołączył do sieci Thread")
    require_same(expected, read_attached())


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"validate", "read", "apply", "verify", "compare", "eui64"}:
        print("Użycie: lib-otbr-migration.py {validate|read|apply|verify|compare|eui64}", file=sys.stderr)
        return 2
    command = sys.argv[1]
    try:
        if command in {"read", "validate"} and sys.stdout.isatty():
            raise MigrationError("dane sieci Thread wymagają potoku lub prywatnego pliku")
        if command == "read":
            print(read_attached().decode("ascii"))
            return 0
        if command == "eui64":
            print(read_eui64().decode("ascii"))
            return 0
        values = read_input(2 if command == "compare" else 1)
        expected = parse_dataset(values[0])
        if command == "validate":
            print(values[0].decode("ascii").lower())
        elif command == "apply":
            apply(values[0].lower(), expected)
        elif command == "verify":
            wait_role(ATTACHED, ATTACH_TIMEOUT, "OTBR nie dołączył do sieci Thread")
            require_same(expected, read_attached())
        else:
            require_same(expected, values[1])
    except MigrationError as error:
        print(f"Migracja Thread: {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError):
        print("Migracja Thread: błąd wejścia, wyjścia lub przekroczony czas ot-ctl", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

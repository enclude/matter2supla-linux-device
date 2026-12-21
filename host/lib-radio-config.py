#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Odczyt i zmiana tras radia w .env przesłanym na stdin."""

import re
import sys
from dataclasses import dataclass


THREAD_PROFILE = "usb-thread"
ZIGBEE_FILES = {
    "usb": "docker-compose.zigbee-ncp-usb.yml",
    "wifi": "docker-compose.zigbee-ncp.yml",
}
PORTS = {
    "thread": ("RCP_DEVICE", "/dev/thread-rcp"),
    "zigbee": ("ZIGBEE_DEVICE", "/dev/zigbee"),
}
KEYS = {
    "COMPOSE_FILE", "COMPOSE_PATH_SEPARATOR", "COMPOSE_PROFILES",
    "INFRA_IF", "RCP_BAUDRATE", "RCP_DEVICE", "ZIGBEE_DEVICE",
}
ASSIGNMENT = re.compile(
    r"[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*(?:([=:])[ \t]*)?"
)
QUOTED = {
    quote: re.compile(rf"(?:\\[\s\S]|[^\\{quote}])*{quote}")
    for quote in ("'", '"')
}
COMMENT = re.compile(r"(?:^|[ \t]+)#")
DEVICE = re.compile(
    r"/dev/(?:[A-Za-z0-9][A-Za-z0-9._+@-]{0,254}"
    r"|serial/by-(?:id|path)/[A-Za-z0-9][A-Za-z0-9._+@:-]{0,254})"
)


class ConfigError(ValueError):
    """Komunikat przeznaczony dla operatora, bez wartości z .env."""


@dataclass(frozen=True)
class Value:
    text: str
    start: int
    end: int
    before_comment: bool = False


def parse_env(text: str) -> dict[str, Value]:
    values = {}
    offset = int(text.startswith("\ufeff"))
    while offset < len(text):
        line_end = text.find("\n", offset)
        if line_end == -1:
            line_end = len(text)
        line = text[offset:line_end].removesuffix("\r")
        if not line.strip(" \t") or line.lstrip(" \t").startswith("#"):
            offset = line_end + 1
            continue

        match = ASSIGNMENT.match(line)
        if not match:
            raise ConfigError("Nierozpoznana składnia .env.")
        key, delimiter = match.groups()
        start = offset + match.end()
        tail = line[match.end():]
        before_comment = False
        if not delimiter:
            if tail and not tail.startswith("#"):
                raise ConfigError("Nierozpoznana składnia .env.")
            if key in KEYS:
                raise ConfigError(f"Ustaw {key} jawnie w .env.")
            end = start
        elif tail[:1] in QUOTED:
            start += 1
            quoted = QUOTED[tail[0]].match(text, start)
            if not quoted:
                raise ConfigError("Niedomknięta wartość w .env.")
            end = quoted.end() - 1
            line_end = text.find("\n", quoted.end())
            if line_end == -1:
                line_end = len(text)
            suffix = text[quoted.end():line_end].removesuffix("\r").lstrip(" \t")
            if suffix and not suffix.startswith("#"):
                raise ConfigError("Nierozpoznana składnia .env po cudzysłowie.")
        else:
            comment = COMMENT.search(tail)
            value = tail[:comment.start()] if comment else tail
            end = start + len(value.rstrip(" \t"))
            before_comment = tail.startswith("#")

        if key in KEYS:
            if key in values:
                raise ConfigError(f"Powtórzony klucz {key} w .env.")
            if delimiter != "=" or any(char in text[start:end] for char in "\\\r\n"):
                raise ConfigError(f"Niejednoznaczna wartość {key} w .env.")
            values[key] = Value(text[start:end], start, end, before_comment)
        offset = line_end + 1
    return values


def env_get(values: dict[str, Value], key: str) -> str:
    value = values.get(key)
    return value.text if value else ""


def compose_files(values: dict[str, Value]) -> tuple[list[str], str]:
    separator = env_get(values, "COMPOSE_PATH_SEPARATOR") or ":"
    if separator not in (":", ";"):
        raise ConfigError("Nieobsługiwany COMPOSE_PATH_SEPARATOR w .env.")
    value = env_get(values, "COMPOSE_FILE")
    files = value.split(separator) if value else []
    normalized = [file.removeprefix("./") for file in files]
    for file in normalized:
        if not re.fullmatch(r"/?[A-Za-z0-9_.+@/-]+", file):
            raise ConfigError("Niejednoznaczny COMPOSE_FILE w .env.")
        if any(part in ("", ".", "..") for part in file.lstrip("/").split("/")):
            raise ConfigError("Niejednoznaczna ścieżka w COMPOSE_FILE.")
    if len(set(normalized)) != len(normalized):
        raise ConfigError("Powtórzony plik w COMPOSE_FILE.")
    return files, separator


def zigbee_mode(files: list[str]) -> str:
    modes = []
    for file in files:
        name = file.rsplit("/", 1)[-1]
        if not name.startswith("docker-compose.zigbee-"):
            continue
        mode = "other"
        for transport, filename in ZIGBEE_FILES.items():
            if file.removeprefix("./") == filename:
                mode = transport
        modes.append(mode)
    if len(modes) > 1:
        raise ConfigError("Więcej niż jeden dodatek Zigbee w COMPOSE_FILE.")
    return modes[0] if modes else "none"


def compose_profiles(values: dict[str, Value]) -> list[str]:
    value = env_get(values, "COMPOSE_PROFILES")
    profiles = value.split(",") if value else []
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", profile) for profile in profiles):
        raise ConfigError("Niejednoznaczny COMPOSE_PROFILES w .env.")
    if len(set(profiles)) != len(profiles):
        raise ConfigError("Powtórzony profil w COMPOSE_PROFILES.")
    return profiles


def checked_port(port: str, *, for_compose: bool = False) -> str:
    if not DEVICE.fullmatch(port) or ".." in port:
        raise ConfigError("Niepoprawna ścieżka portu USB.")
    if for_compose and ":" in port:
        raise ConfigError("Ścieżka portu w konfiguracji Compose nie może zawierać dwukropka.")
    return port


def edit_env(text: str, values: dict[str, Value], changes: dict[str, str]) -> str:
    edits = []
    missing = []
    for key, replacement in changes.items():
        value = values.get(key)
        if value is None:
            missing.append(f"{key}={replacement}")
        elif value.text != replacement:
            if value.before_comment:
                replacement += " "
            edits.append((value.start, value.end, replacement))
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    if missing:
        newline = "\r\n" if "\r\n" in text else "\n"
        if text.removeprefix("\ufeff") and not text.endswith("\n"):
            text += newline
        text += newline.join(missing) + newline
    return text


def read_args(args: list[str]) -> tuple[str, str, str]:
    if args == ["show"]:
        return "", "", ""
    if len(args) == 4 and args[0] == "set" and args[1] in PORTS and args[2] == "usb":
        return args[1], "usb", checked_port(args[3], for_compose=True)
    if len(args) == 3 and args[0] == "set" and args[1] in PORTS and args[2] == "wifi":
        return args[1], "wifi", ""
    raise ConfigError("Użycie: show | set <zigbee|thread> usb <port> | set <zigbee|thread> wifi.")


def main(args: list[str]) -> None:
    radio, transport, port = read_args(args)
    if radio and sys.stdout.isatty():
        raise ConfigError("Przekieruj zmieniony .env do prywatnego pliku lub potoku.")
    text = sys.stdin.buffer.read().decode("utf-8")
    if "\x00" in text or "\r" in text.replace("\r\n", ""):
        raise ConfigError("Niepoprawny znak w .env.")
    values = parse_env(text)
    files, separator = compose_files(values)
    profiles = compose_profiles(values)
    zigbee = zigbee_mode(files)
    thread = "unknown"
    if "COMPOSE_PROFILES" in values:
        thread = "usb" if THREAD_PROFILE in profiles else "wifi"

    if not radio:
        infra = env_get(values, "INFRA_IF")
        if infra and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}", infra):
            raise ConfigError("Niepoprawna nazwa interfejsu w INFRA_IF.")
        ports = {
            role: checked_port(env_get(values, key) or default)
            for role, (key, default) in PORTS.items()
        }
        print(f"thread={thread}\nzigbee={zigbee}\nthread_port={ports['thread']}\n"
              f"zigbee_port={ports['zigbee']}\ninfra={infra}")
        if env_get(values, "RCP_BAUDRATE") not in ("", "460800"):
            print("other_baud=1")
        return

    if radio == "zigbee":
        if zigbee not in ZIGBEE_FILES:
            raise ConfigError("Zmiana transportu wymaga dodatku Zigbee NCP.")
        old = ZIGBEE_FILES[zigbee]
        for index, file in enumerate(files):
            if file.removeprefix("./") == old:
                files[index] = file.removesuffix(old) + ZIGBEE_FILES[transport]
                break
        changes = {"COMPOSE_FILE": separator.join(files)}
    else:
        if thread == "unknown":
            raise ConfigError("Ustal tryb Thread w COMPOSE_PROFILES przed zmianą.")
        if transport == "wifi" and THREAD_PROFILE in profiles:
            profiles.remove(THREAD_PROFILE)
        if transport == "usb" and THREAD_PROFILE not in profiles:
            profiles.append(THREAD_PROFILE)
        changes = {"COMPOSE_PROFILES": ",".join(profiles)}
        if transport == "usb":
            changes["RCP_BAUDRATE"] = "460800"
    if transport == "usb":
        changes[PORTS[radio][0]] = port
    sys.stdout.buffer.write(edit_env(text, values, changes).encode("utf-8"))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    except (OSError, UnicodeError):
        print("Błąd odczytu lub zapisu .env.", file=sys.stderr)
        sys.exit(2)

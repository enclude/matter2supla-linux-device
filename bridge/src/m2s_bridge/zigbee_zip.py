# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Odczyt eksportu Zigbee2MQTT w pamięci, bez rozpakowywania na dysk."""

import io
import json
import stat
import zipfile
import zlib
from typing import Any

from .zigbee_model import ZigbeeError

MAX_Z2M_ZIP = 8 * 1024 * 1024
_MAX_FILE = 2 * 1024 * 1024
_BACKUP = "coordinator_backup.json"


def _text(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> str:
    if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ZigbeeError("użyj ZIP bez hasła z kompresją Deflate lub bez kompresji")
    if stat.S_ISLNK(entry.external_attr >> 16):
        raise ZigbeeError("plik kopii w ZIP jest dowiązaniem")
    if entry.file_size > _MAX_FILE:
        raise ZigbeeError("plik JSON lub YAML w ZIP przekracza 2 MiB")
    with archive.open(entry) as stream:
        raw = stream.read(_MAX_FILE + 1)
    if len(raw) != entry.file_size:
        raise ZigbeeError("nieprawidłowy rozmiar pliku w ZIP")
    return raw.decode("utf-8-sig")


def read_z2m_zip(raw: bytes) -> tuple[Any, str | None]:
    """Wybierz jedną kopię i nazwy z tego samego katalogu, także w starszych eksportach."""
    if len(raw) > MAX_Z2M_ZIP:
        raise ZigbeeError("ZIP przekracza 8 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 512:
                raise ZigbeeError("za dużo plików w ZIP (maksymalnie 512)")
            backups = [e for e in entries if e.filename.split("/")[-1] == _BACKUP]
            if len(backups) != 1:
                raise ZigbeeError("ZIP musi zawierać dokładnie jeden plik coordinator_backup.json")
            folder = backups[0].filename.removesuffix(_BACKUP)
            if folder.startswith("/") or ".." in folder.split("/") or "\\" in folder:
                raise ZigbeeError("nieprawidłowa ścieżka kopii w ZIP")
            text = _text(archive, backups[0])
            try:
                backup = json.loads(text)
            except (ValueError, RecursionError):
                raise ZigbeeError("nieprawidłowy JSON w coordinator_backup.json") from None
            for name in ("devices.yaml", "configuration.yaml"):
                matches = [e for e in entries if e.filename == folder + name]
                if len(matches) > 1:
                    raise ZigbeeError(f"powtórzony plik {name} w ZIP")
                if matches:
                    return backup, _text(archive, matches[0])
            return backup, None
    except (zipfile.BadZipFile, RuntimeError, EOFError, OSError, ValueError, zlib.error):
        raise ZigbeeError("nie można odczytać kopii ZIP - sprawdź archiwum i kodowanie UTF-8 plików") from None

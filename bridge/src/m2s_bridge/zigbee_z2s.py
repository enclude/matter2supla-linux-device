# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pliki potrzebne do powrotu do sieci sprzed importu Z2S."""

import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, BinaryIO, Callable

from . import zigbee_model as zm

STATE = "z2s-state.json"
PREFIX = "z2s-rollback-"
NETWORK_FILES = (zm.DB_NAME, f"{zm.DB_NAME}-wal", f"{zm.DB_NAME}-shm", f"{zm.DB_NAME}-journal",
                 zm.BACKUP_NAME, zm.SETUP_NAME, "takeover.json")


def _sync(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _private_file(path: Path, write: Callable[[BinaryIO], object]) -> None:
    fd, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as target:
            write(target)
            target.flush()
            os.fsync(target.fileno())
        tmp.replace(path)
        _sync(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path: Path, value: dict[str, Any]) -> None:
    data = (json.dumps(value, indent=2) + "\n").encode()
    _private_file(path, lambda target: target.write(data))


def _copy(source: Path, target: Path) -> bool:
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise zm.ZigbeeError(f"niepoprawny plik Zigbee: {source.name}")
        _private_file(target, lambda output: shutil.copyfileobj(handle, output))
    return True


def load_state(data_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((data_dir / STATE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise zm.ZigbeeError("nie można odczytać stanu importu Z2S") from None
    if (
        not isinstance(value, dict)
        or not re.fullmatch(PREFIX + r"[a-z0-9_]{8}", str(value.get("archive", "")))
        or not re.fullmatch(r"[a-f0-9]{12}", str(value.get("radio_id", "")))
        or not re.fullmatch(r"[a-f0-9]{64}", str(value.get("pin", "")))
        or not isinstance(value.get("at"), int)
        or value.get("phase") not in ("pending", "imported", "rolling_back")
        or not isinstance(value.get("had_network"), bool)
    ):
        raise zm.ZigbeeError("niepoprawny stan importu Z2S")
    return value


def stage(data_dir: Path, backup: dict[str, Any] | None) -> Path:
    """Wywołuj po zamknięciu bazy, kiedy SQLite zakończył zapisy."""
    data_dir.mkdir(parents=True, exist_ok=True)
    archive = Path(tempfile.mkdtemp(prefix=PREFIX, dir=data_dir))
    try:
        for name in NETWORK_FILES:
            if name != zm.BACKUP_NAME or backup is None:
                _copy(data_dir / name, archive / name)
        if backup is not None:
            write_json(archive / zm.BACKUP_NAME, backup)
    except BaseException:
        shutil.rmtree(archive, ignore_errors=True)
        raise
    return archive


def clear_network_files(data_dir: Path) -> None:
    for name in NETWORK_FILES:
        (data_dir / name).unlink(missing_ok=True)


def restore_network_files(data_dir: Path, archive: Path) -> None:
    for name in NETWORK_FILES:
        if not _copy(archive / name, data_dir / name):
            (data_dir / name).unlink(missing_ok=True)
    _sync(data_dir)


def forget(data_dir: Path, archive: Path) -> None:
    (data_dir / STATE).unlink()
    _sync(data_dir)
    shutil.rmtree(archive, ignore_errors=True)

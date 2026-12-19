# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacja bramki z panelu („Aktualizuj”) - strona łącznika.

Łącznik nie ma dostępu do Dockera ani do plików projektu, więc niczego nie aktualizuje sam. Zostawia
zlecenie w `config/update-request`, a host (jednostka systemd `m2s-update.path` z
`host/install-backup-timer.sh`, tylko przy `M2S_PANEL_UPDATE=1`) uruchamia `host/panel-update.sh`, który
wywołuje `host/update.sh --expect=X.Y.Z`: kopia stanu, nowe pliki i obrazy, sprawdzenie, a przy błędzie
wycofanie.

Zlecenie zawiera wyłącznie numer wersji, którą użytkownik potwierdził w panelu (najnowsze wydanie
odczytane przez łącznik z GitHuba). Host sam odczytuje najnowsze wydanie z oficjalnego repozytorium
i aktualizuje tylko wtedy, gdy to ta sama wersja i jest nowsza od zainstalowanej - żadnych adresów,
gałęzi ani opcji z łącznika.

Harmonogram działa niezależnie od zleceń ręcznych. Panel może zapisać rezygnację
w `config/auto-update.disabled`. Termin, źródło wydania i zasady aktualizacji ustala host.

Stan i historię prób zleconych z panelu host zapisuje w `config/update-status.json`, a koniec dziennika w `config/update.log`.
Te pliki leżą w katalogu, do którego piszą też inne kontenery (`supla`), więc są czytane jak dane z
zewnątrz: bez dowiązań, z limitem rozmiaru, każde pole sprawdzane. Plik przetrwa restart łącznika, który
sama aktualizacja powoduje - panel pokazuje postęp i wynik, gdy łącznik wróci.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

from . import maintenance as mt
from .version import is_newer, parse_version

REQUEST_NAME = "update-request"
STATUS_NAME = "update-status.json"
LOG_NAME = "update.log"
UNITS_KEY = "update"
UNITS_VERSION = 1
AUTO_UPDATE_KEY = "auto_update"
AUTO_UPDATE_DISABLED_NAME = "auto-update.disabled"

REQUEST_STALE_SEC = 120        # po tym czasie host nie podjął zlecenia (jednostka nie działa)
MIN_GAP_SEC = 15 * 60          # jak M2S_PANEL_UPDATE_GAP_MIN w host/panel-update.sh
RUNNING_MAX_SEC = 90 * 60      # „w toku” dłużej niż limit jednostki systemd (60 min) - nieaktualne
STATUS_MAX_BYTES = 64 * 1024
LOG_MAX_BYTES = 64 * 1024
HISTORY_MAX = 10
TEXT_MAX = 400

VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
STATES = ("running", "ok", "error", "rolled_back")
_BACKUP = re.compile(r"m2s-backup-\d{8}-\d{6}\.tar\.gz")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_TIME_MAX = 2**40


class UpdateError(ValueError):
    """Zlecenia nie da się przyjąć - komunikat dla panelu."""


def _read_limited(path: Path, limit: int) -> bytes | None:
    """Zwykły plik, bez dowiązań, najwyżej `limit` bajtów (dłuższy - koniec pliku)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size > limit:
            os.lseek(fd, info.st_size - limit, os.SEEK_SET)
        chunks, size = [], 0
        while size < limit:
            chunk = os.read(fd, min(65536, limit - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def _text(value: Any, limit: int = TEXT_MAX) -> str:
    return _CONTROL.sub("", value)[:limit] if isinstance(value, str) else ""


def _time(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value < _TIME_MAX:
        return value
    return None


def _version(value: Any) -> str | None:
    return value if isinstance(value, str) and VERSION.fullmatch(value) else None


def _entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("state") not in STATES:
        return None
    backup = raw.get("backup")
    return {
        "state": raw["state"],
        "from": _version(raw.get("from")),
        "to": _version(raw.get("to")),
        "requested": _time(raw.get("requested")),
        "started": _time(raw.get("started")),
        "finished": _time(raw.get("finished")),
        "phase": _text(raw.get("phase"), 160),
        "message": _text(raw.get("message")),
        "backup": backup if isinstance(backup, str) and _BACKUP.fullmatch(backup) else None,
    }


def read_status(config_dir: Path | None) -> dict[str, Any]:
    """Stan z `config/update-status.json` (host/panel-update.sh) - tylko sprawdzone pola."""
    empty: dict[str, Any] = {"last": None, "refused": None, "history": []}
    if config_dir is None:
        return empty
    data = _read_limited(config_dir / STATUS_NAME, STATUS_MAX_BYTES)
    if not data:
        return empty
    try:
        raw = json.loads(data.decode("utf-8", errors="replace"))
    except ValueError:
        return empty
    if not isinstance(raw, dict):
        return empty
    refused = raw.get("refused")
    history = raw.get("history") if isinstance(raw.get("history"), list) else []
    return {
        "last": _entry(raw.get("last")),
        "refused": {
            "time": _time(refused.get("time")),
            "requested": _time(refused.get("requested")),
            "target": _version(refused.get("target")),
            "message": _text(refused.get("message")),
        } if isinstance(refused, dict) and _time(refused.get("time")) else None,
        "history": [e for e in (_entry(item) for item in history[:HISTORY_MAX]) if e is not None],
    }


def read_log(config_dir: Path | None) -> str:
    """Koniec dziennika ostatniej aktualizacji (host zapisuje go już bez znaków sterujących)."""
    if config_dir is None:
        return ""
    data = _read_limited(config_dir / LOG_NAME, LOG_MAX_BYTES)
    if not data:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "".join(ch for ch in text if ch in "\n\t" or not _CONTROL.match(ch))


def _pending(config_dir: Path | None, now: float) -> tuple[bool, bool]:
    if config_dir is None:
        return False, False
    try:
        info = os.lstat(config_dir / REQUEST_NAME)
    except OSError:
        return False, False
    return True, now - info.st_mtime > REQUEST_STALE_SEC


def _auto_update_reason(support: int | None, password_set: bool) -> str | None:
    if support == 0:
        return "na hoście ustawiono M2S_AUTO_UPDATE=0 w pliku .env"
    if not support:
        return "host nie ma jeszcze obsługi automatycznych aktualizacji"
    if not password_set:
        return "zmiana ustawienia wymaga hasła panelu"
    return None


def _auto_update_enabled(config_dir: Path | None, support: int | None) -> bool:
    if config_dir is None or not support:
        return False
    try:
        (config_dir / AUTO_UPDATE_DISABLED_NAME).lstat()
    except FileNotFoundError:
        return True
    except OSError:
        pass  # gdy host nie może sprawdzić pliku, pomija aktualizację
    return False


def set_auto_update(config_dir: Path | None, enabled: Any, password_set: bool) -> None:
    """Zapisuje rezygnację z aktualizacji według harmonogramu hosta."""
    if config_dir is None:
        raise UpdateError("ustawienie wymaga katalogu konfiguracji na dysku")
    if not isinstance(enabled, bool):
        raise UpdateError("enabled musi mieć wartość true albo false")
    reason = _auto_update_reason(mt.host_units(config_dir).get(AUTO_UPDATE_KEY), password_set)
    if reason:
        raise UpdateError(reason)
    marker = config_dir / AUTO_UPDATE_DISABLED_NAME
    if enabled:
        marker.unlink(missing_ok=True)
        return
    fd, filename = tempfile.mkstemp(prefix=f".{marker.name}-", dir=config_dir)
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"1\n")
        temp.replace(marker)
    finally:
        temp.unlink(missing_ok=True)


def view(config_dir: Path | None, version: dict[str, Any], password_set: bool, now: float | None = None) -> dict[str, Any]:
    """Pole `gateway_update` w stanie panelu: czy przycisk działa (a jeśli nie - dlaczego), postęp, historia."""
    now = time.time() if now is None else now
    units = mt.host_units(config_dir)
    auto_support = units.get(AUTO_UPDATE_KEY)
    auto_reason = _auto_update_reason(auto_support, password_set)
    status = read_status(config_dir)
    pending, stale = _pending(config_dir, now)
    current, latest = version.get("current"), version.get("latest")
    last = status["last"]
    running = bool(last and last["state"] == "running" and last["started"] and now - last["started"] < RUNNING_MAX_SEC)
    result: dict[str, Any] = {
        "supported": units.get(UNITS_KEY, 0) >= UNITS_VERSION,
        # jednostki kopii są (nowe skrypty hosta), a aktualizacji z panelu nie: wyłączona (domyślnie, M2S_PANEL_UPDATE)
        "disabled": "backup" in units and units.get(UNITS_KEY) == 0,
        "auto_update": {
            "enabled": _auto_update_enabled(config_dir, auto_support),
            "can_change": auto_reason is None,
            "reason": auto_reason,
        },
        "release": parse_version(current) is not None,
        "current": current,
        "latest": latest,
        "available": is_newer(latest, current),
        "pending": pending,
        "stale": stale,
        "running": running,
        **status,
        "can_update": False,
        "reason": None,
        "retry_at": None,
    }
    retry_at = (last["started"] + MIN_GAP_SEC) if last and last["started"] else None
    if retry_at is not None and retry_at > now:
        result["retry_at"] = retry_at
    result["reason"] = _blocked(result, password_set, now)
    result["can_update"] = result["reason"] is None
    return result


def _blocked(info: dict[str, Any], password_set: bool, now: float) -> str | None:
    """Dlaczego przycisk „Aktualizuj” nie działa; None - działa."""
    if not password_set:
        return "aktualizacja z panelu wymaga hasła panelu"
    if not info["supported"]:
        if info["disabled"]:
            return "aktualizacja z panelu jest wyłączona na tym hoście"
        return "host nie ma jeszcze obsługi aktualizacji z panelu"
    if not info["release"]:
        return f"zainstalowana wersja ({info['current'] or '?'}) nie jest wydaniem - aktualizacja z panelu działa tylko między wydaniami"
    if not info["latest"]:
        return "nie sprawdzono jeszcze najnowszego wydania - użyj „Sprawdź teraz”"
    if not info["available"]:
        return "zainstalowana wersja jest aktualna"
    if info["pending"] and not info["stale"]:
        return "zlecenie czeka na host"
    if info["running"]:
        return "aktualizacja jest w toku"
    if info["retry_at"] and info["retry_at"] > now:
        minutes = max(1, round((info["retry_at"] - now) / 60))
        return f"kolejną próbę można zlecić za ok. {minutes} min"
    return None


def request_update(config_dir: Path | None, version: dict[str, Any], target: Any, password_set: bool) -> None:
    """Zlecenie dla hosta: aktualizacja do `target`, czyli najnowszego wydania pokazanego w panelu."""
    if config_dir is None:
        raise UpdateError("aktualizacja wymaga katalogu konfiguracji na dysku")
    if not isinstance(target, str) or not VERSION.fullmatch(target):
        raise UpdateError("niepoprawny numer wersji")
    info = view(config_dir, version, password_set)
    if info["reason"]:
        raise UpdateError(info["reason"])
    if target != info["latest"]:
        raise UpdateError(f"najnowsze wydanie to {info['latest']} - odśwież panel")
    lines = ["action=update", f"target={target}", f"requested={int(time.time())}"]
    request = config_dir / REQUEST_NAME
    request.unlink(missing_ok=True)   # przeterminowane zlecenie: zapis od nowa wyzwala hosta ponownie
    tmp = config_dir / (REQUEST_NAME + ".tmp")
    tmp.unlink(missing_ok=True)
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(request)

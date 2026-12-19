# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Import kopii bramki ESP (`.m2s`) z panelu - strona łącznika.

Ta sama droga co odtworzenie kopii z panelu (`maintenance.py`): łącznik nie ma dostępu do Dockera ani do
`data/`, więc niczego nie importuje sam. Plik wysłany z przeglądarki zapisuje w `config/esp-import-upload.m2s`
(0600), sprawdza go tymi samymi czystymi funkcjami co polecenie `m2s-bridge import-esp` (`esp_import.build_plan`)
i pokazuje podgląd bez sekretów. Dopiero po potwierdzeniu zostawia zlecenie `action=esp_import` w
`config/maintenance-request`; host (`host/maintenance.sh`, tylko przy `M2S_HOST_MAINTENANCE=1`) czyta plik przez
`host/lib-safe-io.py`, usuwa oryginał i uruchamia `host/import-esp.sh --yes`, który sprawdza wszystko jeszcze raz
(łącznik nie jest zaufany: jego kontrola służy tylko podglądowi i szybkiej odmowie).

Plik zawiera wszystkie sekrety bramki ESP, więc leży najkrócej, jak się da: host usuwa go przy każdym zleceniu
(także nieudanym), panel - przy anulowaniu, po `STAGED_TTL_SEC` bez potwierdzenia i przy starcie łącznika.
Nie trafia do kopii zapasowych (`host/backup.sh` go pomija), do listy kopii ani do raportów `/dev`.
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Any

from . import esp_import
from . import maintenance as mt
from .config import Config

UPLOAD_NAME = "esp-import-upload.m2s"
UPLOAD_PART = UPLOAD_NAME + ".part"
UPLOAD_MAX = esp_import.FILE_MAX   # tyle przyjmuje parse_backup; host czyta z tym samym limitem
STAGED_TTL_SEC = 30 * 60
UNITS_KEY = "esp_import"   # config/host-units: host/maintenance.sh obsługuje action=esp_import
UNITS_VERSION = 1
NETWORK_ONLY_VERSION = 2
ACTION = "esp_import"
ESP_OFF_FIELD = "esp_off"


class EspUploadError(mt.MaintenanceError):
    """Importu nie da się zlecić - komunikat dla panelu."""


def staged_path(config_dir: Path) -> Path:
    return config_dir / UPLOAD_NAME


def staged_info(config_dir: Path | None) -> os.stat_result | None:
    """Plik czekający na potwierdzenie (zwykły, bez dowiązań) albo None."""
    if config_dir is None:
        return None
    try:
        info = os.lstat(staged_path(config_dir))
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def read_staged(config_dir: Path) -> bytes:
    """Treść pliku czekającego na potwierdzenie: bez podążania za dowiązaniami, z limitem rozmiaru."""
    try:
        fd = os.open(staged_path(config_dir), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        raise EspUploadError("brak wysłanej kopii bramki ESP - wyślij plik jeszcze raz") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > UPLOAD_MAX:
            raise EspUploadError("wysłany plik nie jest kopią bramki ESP - wyślij go jeszcze raz")
        chunks, size = [], 0
        while size <= UPLOAD_MAX and (chunk := os.read(fd, 65536)):
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)   # dłuższy niż UPLOAD_MAX (dopisany po fstat) odrzuci parse_backup
    finally:
        os.close(fd)


def clear(config_dir: Path | None) -> None:
    if config_dir is not None:
        for name in (UPLOAD_NAME, UPLOAD_PART):
            (config_dir / name).unlink(missing_ok=True)


def expire(config_dir: Path | None, now: float | None = None) -> bool:
    """Usuwa plik niepotwierdzony dłużej niż STAGED_TTL_SEC (i porzucony plik częściowy). True - usunięto."""
    if config_dir is None:
        return False
    now = time.time() if now is None else now
    removed = False
    for name in (UPLOAD_NAME, UPLOAD_PART):
        try:
            info = os.lstat(config_dir / name)
        except OSError:
            continue
        if now - info.st_mtime > STAGED_TTL_SEC:
            (config_dir / name).unlink(missing_ok=True)
            removed = True
    return removed


def check_network_only(config_dir: Path, with_wifi: bool = False) -> None:
    if with_wifi:
        raise EspUploadError("import samej sieci Thread i urządzeń Matter nie obejmuje danych Wi-Fi")
    if mt.host_units(config_dir).get(UNITS_KEY, 0) < NETWORK_ONLY_VERSION:
        raise EspUploadError("ten tryb importu wymaga aktualizacji skryptów hosta i odświeżenia jednostek")


def plan_for(
    data: bytes, existing_devices_yaml: str | None, with_wifi: bool = False, network_only: bool = False,
) -> esp_import.ImportPlan:
    return esp_import.build_plan(
        data, existing_devices_yaml=existing_devices_yaml, include_wifi=with_wifi, network_only=network_only,
    )


def preview(plan: esp_import.ImportPlan) -> dict[str, Any]:
    """Podgląd dla panelu: wersja firmware, liczby, problemy i uwagi - bez sekretów. Problemy i uwagi z planu
    nie zawierają sekretów (patrz opis `esp_import`), mogą zawierać nazwy kanałów - jak wynik `--dry-run`."""
    return {
        "ok": plan.ok,
        "network_only": plan.network_only,
        "firmware": plan.firmware[:40],
        "known_firmware": esp_import.KNOWN_NETWORK_FIRMWARE if plan.network_only else esp_import.KNOWN_FIRMWARE,
        "problems": [p[:400] for p in plan.problems[:30]],
        "notes": [n[:400] for n in plan.notes[:30]],
        "stats": dict(plan.stats) if plan.ok else {},
    }


def preconditions(
    config: Config, matter_connected: bool, matter_nodes: int, password_set: bool, units: dict[str, int],
) -> list[dict[str, Any]]:
    """Warunki importu do pokazania w panelu (`ok`, opis). Host sprawdza je ponownie sam."""
    has_channels = bool(config.devices or config.no_channel or config.names)
    return [
        {"key": "password", "ok": password_set, "label": "hasło panelu ustawione"},
        {"key": "host", "ok": units.get(UNITS_KEY, 0) >= UNITS_VERSION,
         "label": "zlecenia dla hosta włączone (M2S_HOST_MAINTENANCE=1)"},
        {"key": "channels", "ok": not has_channels, "label": "świeża instalacja: brak kanałów i urządzeń w config/devices.yaml"},
        {"key": "matter", "ok": matter_connected and matter_nodes == 0,
         "label": "kontroler Matter działa i nie ma sparowanych urządzeń"
         + ("" if matter_connected else " (kontroler nie odpowiada)")},
    ]


def host_state(units: dict[str, int]) -> str:
    """`ok` - host obsługuje import; `disabled` - zlecenia dla hosta wyłączone; `outdated` - jednostki sprzed tej
    wersji (obsługują odtworzenie, ale nie import); `missing` - brak jednostek."""
    if units.get(UNITS_KEY, 0) >= UNITS_VERSION:
        return "ok"
    if "backup" in units and units.get("maintenance", 0) == 0:
        return "disabled"
    if units.get("maintenance", 0) >= mt.MAINTENANCE_UNITS_VERSION:
        return "outdated"
    return "missing"


def view(
    config_dir: Path | None, config: Config, matter_connected: bool, matter_nodes: int, password_set: bool,
    staged_preview: dict[str, Any] | None, now: float | None = None,
) -> dict[str, Any]:
    """Pole `esp_import` w stanie panelu."""
    now = time.time() if now is None else now
    units = mt.host_units(config_dir)
    request = mt.request_state(config_dir, now)
    result = request["result"] if request["result"] and request["result"].get("action") == ACTION else None
    info = staged_info(config_dir)
    conditions = preconditions(config, matter_connected, matter_nodes, password_set, units)
    running = bool(result and result.get("state") == "running" and mt.now_minus(result.get("started")) < 3600)
    return {
        "host": host_state(units),
        "network_only_supported": units.get(UNITS_KEY, 0) >= NETWORK_ONLY_VERSION,
        "upload_limit": UPLOAD_MAX,
        "staged": {
            "size": info.st_size,
            "uploaded": int(info.st_mtime),
            "expires": int(info.st_mtime + STAGED_TTL_SEC),
            "preview": staged_preview,
        } if info is not None else None,
        "conditions": conditions,
        "ready": all(c["ok"] for c in conditions),
        "pending": request["pending"] and not request["stale"],
        "busy": (request["pending"] and not request["stale"]) or bool(
            request["result"] and request["result"].get("state") == "running"
            and mt.now_minus(request["result"].get("started")) < 3600),
        "running": running,
        "result": result,
    }


def check_conditions(conditions: list[dict[str, Any]]) -> None:
    for c in conditions:
        if not c["ok"]:
            raise EspUploadError(f"import niemożliwy - niespełniony warunek: {c['label']}")


def request_import(config_dir: Path | None, with_wifi: bool, network_only: bool = False) -> None:
    """Zlecenie dla hosta. Plik musi już leżeć w config/; host sprawdza go od nowa."""
    if config_dir is None:
        raise EspUploadError("import wymaga katalogu konfiguracji na dysku")
    if staged_info(config_dir) is None:
        raise EspUploadError("brak wysłanej kopii bramki ESP - wyślij plik jeszcze raz")
    mt.check_ready(config_dir)
    fields = {"action": ACTION, "with_wifi": "1" if with_wifi else "0"}
    if network_only:
        check_network_only(config_dir, with_wifi)
        fields["network_only"] = "1"
    mt.write_request(config_dir, fields)

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Odtworzenie kopii i stan początkowy z panelu - strona łącznika.

Łącznik nie ma dostępu do Dockera ani do katalogu `data/`, więc niczego nie odtwarza sam. Zostawia
zlecenie w pliku `config/maintenance-request`, a host (jednostka systemd `m2s-maintenance.path`
z `host/install-backup-timer.sh`) uruchamia `host/maintenance.sh`, który zlecenie sprawdza i wykonuje
(`host/restore.sh`, `host/factory-reset.sh`, `host/import-esp.sh`). Wynik host zapisuje w `config/maintenance-result.json`;
panel pokazuje go, gdy łącznik wróci.

Plik zlecenia to wiersze `klucz=wartość` z ustalonej listy kluczy i wartości - bez ścieżek i poleceń.
Nazwa kopii musi pasować do wzorca nazw z `host/backup.sh`; host szuka jej wyłącznie w znanych
katalogach kopii i przed rozpakowaniem sprawdza archiwum jeszcze raz (`host/lib-archive.sh`).

Kopia wysłana z przeglądarki trafia do `config/restore-upload.tar.gz` (zapis strumieniowy z limitem
rozmiaru, sprawdzenie zawartości przed zleceniem). Host czyta ją z prawami uid 1000 do własnego katalogu
roboczego, usuwa oryginał, sprawdza i odtwarza tylko tę kopię, a sprawdzoną zapisuje w
`backups/m2s-upload-*.tar.gz` (root:1000, 0640) - patrz `host/lib-safe-io.sh`.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import re
import tarfile
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import GROUP_TYPES, NO_CHANNEL, VIRTUAL_TYPES, Config

REQUEST_NAME = "maintenance-request"
RESULT_NAME = "maintenance-result.json"
UPLOAD_NAME = "restore-upload.tar.gz"
UPLOAD_PART = UPLOAD_NAME + ".part"
HOST_UNITS_NAME = "host-units"
# Wersja obsługi zleceń po stronie hosta; panel pokazuje przyciski dopiero, gdy jednostki są zainstalowane.
MAINTENANCE_UNITS_VERSION = 1

BACKUP_NAME = re.compile(r"m2s-(backup|manual|reset|upload)-\d{8}-\d{6}\.tar\.gz")
BACKUP_DIRS = ("backups", "update")   # backups/ i backups-update/ (kopie sprzed aktualizacji i stanu początkowego)
REQUEST_STALE_SEC = 120
RESTORE_WORD = "ODTWÓRZ"
FACTORY_WORD = "RESET"

MAX_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024   # po rozpakowaniu
MAX_MEMBERS = 200_000
MAX_NAME_LEN = 1024
_PRINTABLE = re.compile(r"[\x20-\x5b\x5d-\x7e]+")   # ASCII bez znaków sterujących i bez „\”

# Co zostaje w config/ po stanie początkowym i nie jest podmieniane przy odtworzeniu (ustawienia tego hosta);
# host/restore.sh i host/factory-reset.sh mają tę samą listę. W config/ nie ma plików z repozytorium.
# Stan początkowy zostawia też zapisane kody parowania (pairing-codes.json) - odtworzenie bierze je z kopii.
CONFIG_KEEP = ("web-sessions.json", "web-password.json", HOST_UNITS_NAME)


class MaintenanceError(ValueError):
    """Zlecenia nie da się przyjąć - komunikat dla panelu."""


@dataclass
class ArchiveSummary:
    files: int = 0
    bytes: int = 0
    newest: int = 0
    parts: list[str] = field(default_factory=list)
    has_identity: bool = False

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


_PARTS = (
    ("config/devices.yaml", "kanały (devices.yaml)"),
    ("data/supla/guid_auth.yaml", "tożsamość SUPLA"),
    ("config/supla/account.json", "konto SUPLA"),
    ("data/matter/", "sieć Matter (parowania)"),
    ("data/otbr/", "sieć Thread"),
    ("data/zigbee/zigbee.db", "sieć Zigbee"),
    ("data/bridge/energy.db", "historia energii"),
    ("config/rules.json", "reguły"),
    ("config/remotes.json", "piloty"),
    ("config/radios.json", "pudełka radiowe"),
    ("config/midea.json", "klimatyzatory Midea i dane dostępu LAN"),
    ("config/pairing-codes.json", "kody parowania"),
    (".env", "ustawienia hosta (.env)"),
)


def check_member_name(name: str, is_file: bool) -> str | None:
    """Powód odrzucenia nazwy elementu archiwum albo None. Te same reguły co w host/lib-archive.sh."""
    if not name or len(name) > MAX_NAME_LEN:
        return "pusta albo za długa nazwa"
    if not _PRINTABLE.fullmatch(name):
        return f"niedozwolone znaki w nazwie: {name!r}"
    if name.startswith("/"):
        return f"ścieżka bezwzględna: {name}"
    parts = name.rstrip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        return f"niedozwolony element ścieżki: {name}"
    if any(len(part) > 255 for part in parts):
        return "za długi element ścieżki (najwyżej 255 znaków)"
    if name == ".env":
        return None if is_file else ".env nie jest plikiem"
    if parts[0] not in ("data", "config"):
        return f"element spoza data/, config/ i .env: {name}"
    return None


def check_archive(path: Path, max_total: int = MAX_TOTAL_BYTES, max_members: int = MAX_MEMBERS) -> ArchiveSummary:
    """Sprawdza kopię z host/backup.sh bez rozpakowywania: tylko zwykłe pliki i katalogi w data/, config/ i .env,
    bez ścieżek bezwzględnych i „..”, bez dowiązań, urządzeń i bitów setuid, z limitem rozmiaru i liczby plików."""
    summary = ArchiveSummary()
    found: set[str] = set()
    top: set[str] = set()
    try:
        with gzip.open(path, "rb") as stream, tarfile.open(fileobj=stream, mode="r|") as archive:
            for member in archive:
                if summary.files >= max_members:
                    raise MaintenanceError(f"za dużo elementów w archiwum (najwyżej {max_members})")
                summary.files += 1
                if not (member.isreg() or member.isdir()):
                    raise MaintenanceError(f"niedozwolony rodzaj elementu (dowiązanie, urządzenie): {member.name}")
                reason = check_member_name(member.name, member.isreg())
                if reason:
                    raise MaintenanceError(reason)
                if member.mode & 0o7000:
                    raise MaintenanceError(f"bity setuid/setgid/sticky: {member.name}")
                summary.bytes += max(0, member.size)
                if summary.bytes > max_total:
                    raise MaintenanceError(f"archiwum po rozpakowaniu przekracza {max_total // (1024 * 1024)} MB")
                summary.newest = max(summary.newest, int(member.mtime))
                name = member.name.rstrip("/")
                top.add(name.split("/")[0])
                if member.isreg():
                    found.add(name)
                    if name.startswith("data/matter/"):
                        found.add("data/matter/")
                    if name.startswith("data/otbr/"):
                        found.add("data/otbr/")
            # Do końca strumienia gzip: ucięty plik kończy się błędem, a nie cichym końcem listy.
            rest = 0
            while chunk := stream.read(1 << 20):
                rest += len(chunk)
                if rest > max_total:
                    raise MaintenanceError("nadmiarowe dane za końcem archiwum")
    except MaintenanceError:
        raise
    except (tarfile.TarError, EOFError, zlib.error, OSError, ValueError) as err:
        raise MaintenanceError(f"to nie jest poprawne archiwum .tar.gz: {err}") from None
    if not {"data", "config"} <= top:
        raise MaintenanceError("to nie wygląda na kopię bramki (brak katalogów data/ i config/)")
    summary.parts = [label for key, label in _PARTS if key in found]
    summary.has_identity = "data/supla/guid_auth.yaml" in found
    return summary


# --- zlecenia dla hosta -------------------------------------------------------------------------------


def host_units(config_dir: Path | None) -> dict[str, int]:
    """Plik config/host-units zapisany przez host/install-backup-timer.sh: wersje zainstalowanych jednostek."""
    result: dict[str, int] = {}
    if config_dir is None:
        return result
    try:
        lines = (config_dir / HOST_UNITS_NAME).read_text(encoding="utf-8").splitlines()
    except OSError:
        return result
    for line in lines[:20]:
        key, _, value = line.partition("=")
        if re.fullmatch(r"[a-z_]{1,32}", key.strip()) and value.strip().isdigit():
            result[key.strip()] = int(value.strip())
    return result


def read_result(config_dir: Path | None) -> dict[str, Any] | None:
    if config_dir is None:
        return None
    try:
        # errors="replace": host przycina opis do stałej liczby bajtów, także w połowie polskiej litery
        raw = json.loads((config_dir / RESULT_NAME).read_bytes().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("state") not in ("running", "ok", "error"):
        return None
    keep = ("action", "state", "message", "started", "finished", "archive", "backup")
    return {k: raw.get(k) for k in keep if isinstance(raw.get(k), (str, int, float))}


def request_state(config_dir: Path | None, now: float | None = None) -> dict[str, Any]:
    """Stan dla panelu: czy host obsługuje zlecenia, czy jakieś czeka, ostatni wynik."""
    now = time.time() if now is None else now
    units = host_units(config_dir)
    state: dict[str, Any] = {
        "supported": units.get("maintenance", 0) >= MAINTENANCE_UNITS_VERSION,
        # jednostki kopii są, a zleceń odtworzenia nie: wyłączone na hoście (domyślnie, M2S_HOST_MAINTENANCE)
        "disabled": "backup" in units and units.get("maintenance") == 0,
        "pending": False,
        "stale": False,
        "result": read_result(config_dir),
        "upload_waiting": False,
    }
    if config_dir is None:
        return state
    try:
        age = now - (config_dir / REQUEST_NAME).stat().st_mtime
        state["pending"], state["stale"] = True, age > REQUEST_STALE_SEC
    except OSError:
        pass
    state["upload_waiting"] = (config_dir / UPLOAD_NAME).exists()
    return state


def check_ready(config_dir: Path) -> None:
    """Czy host przyjmie teraz zlecenie (jednostki zainstalowane, nic nie czeka ani nie trwa)."""
    state = request_state(config_dir)
    if not state["supported"]:
        raise MaintenanceError("host nie obsługuje jeszcze zleceń z panelu - na hoście, w katalogu projektu: sudo ./host/install-backup-timer.sh")
    if state["pending"] and not state["stale"]:
        raise MaintenanceError("poprzednie zlecenie jeszcze czeka na wykonanie przez host")
    result = state["result"]
    if result and result.get("state") == "running" and now_minus(result.get("started")) < 3600:
        raise MaintenanceError("host wykonuje właśnie inne zlecenie")


def now_minus(moment: Any) -> float:
    return time.time() - moment if isinstance(moment, (int, float)) and not isinstance(moment, bool) else 1e9


def write_request(config_dir: Path, fields: dict[str, str]) -> None:
    """Zlecenie dla host/maintenance.sh: wiersze `klucz=wartość` z ustalonego alfabetu i czas zlecenia."""
    lines = [f"{k}={v}" for k, v in fields.items()] + [f"requested={int(time.time())}"]
    for line in lines:
        if not re.fullmatch(r"[a-z_]{1,32}=[A-Za-z0-9._-]{0,80}", line):   # obrona w głąb: nic spoza wzorca
            raise MaintenanceError("niedozwolona wartość w zleceniu")
    (config_dir / RESULT_NAME).unlink(missing_ok=True)
    request = config_dir / REQUEST_NAME
    request.unlink(missing_ok=True)   # przeterminowane zlecenie: zapis od nowa wyzwala hosta ponownie
    tmp = config_dir / (REQUEST_NAME + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(request)


def request_restore(config_dir: Path | None, source: str, archive: str, scope: str = "full") -> None:
    """Zlecenie odtworzenia: kopia z listy (`backups` / `update`) albo wysłana z przeglądarki (`upload`)."""
    if config_dir is None:
        raise MaintenanceError("odtworzenie wymaga katalogu konfiguracji na dysku")
    if scope not in ("full", "identity"):
        raise MaintenanceError("zakres odtworzenia: full albo identity")
    if source == "upload":
        if not (config_dir / UPLOAD_NAME).is_file():
            raise MaintenanceError("brak wysłanej kopii")
        archive = "upload"
    elif source in BACKUP_DIRS:
        if not BACKUP_NAME.fullmatch(archive):
            raise MaintenanceError("niepoprawna nazwa kopii")
    else:
        raise MaintenanceError("nieznane źródło kopii")
    check_ready(config_dir)
    write_request(config_dir, {"action": "restore", "source": source, "archive": archive, "scope": scope})


def request_factory(config_dir: Path | None, keep_identity: bool, keep_thread: bool) -> None:
    if config_dir is None:
        raise MaintenanceError("stan początkowy wymaga katalogu konfiguracji na dysku")
    check_ready(config_dir)
    write_request(config_dir, {
        "action": "factory",
        "keep_identity": "1" if keep_identity else "0",
        "keep_thread": "1" if keep_thread else "0",
    })


def clear_upload(config_dir: Path | None) -> None:
    if config_dir is not None:
        for name in (UPLOAD_NAME, UPLOAD_PART):
            (config_dir / name).unlink(missing_ok=True)


# --- stan początkowy z zachowaną tożsamością SUPLA ----------------------------------------------------


def factory_channels(config: Config) -> Config:
    """Konfiguracja po stanie początkowym z zachowaną tożsamością SUPLA.

    Urządzenie w SUPLA Cloud zostaje to samo, a serwer SUPLA pamięta jego kanały: zmiana typu albo
    brak kanału kończy się „Konfliktem kanałów”. Dlatego kanały nie znikają, tylko zostają jako wolne
    (`detached`, offline, z nazwą i historią w SUPLA) - nowe urządzenia podłącza się do nich przy
    parowaniu („Podłącz do odłączonego kanału”) albo dostają kolejne numery. Dawne numery węzłów
    są usuwane, bo nowa sieć Matter nadaje numery od początku i nie mogą wskazywać innych urządzeń.
    Grupy zostają bez świateł, kanały wirtualne jako wolne miejsca. Reszta (nazwy endpointów bez
    kanału, lista `no_channel`) znika.
    """
    devices = []
    for dev in config.devices:
        if dev.supla_channel == NO_CHANNEL:
            continue   # grupa jeszcze bez kanału
        if dev.type in GROUP_TYPES:
            devices.append(dataclasses.replace(dev, members=()))
        elif dev.type in VIRTUAL_TYPES:
            devices.append(dataclasses.replace(dev, detached=True, caption=dev.caption))
        else:
            devices.append(dataclasses.replace(
                dev, node_id=0, endpoint=0, endpoint_down=None, detached=True, former_node_id=None, former_endpoint=None,
            ))
    return dataclasses.replace(config, devices=tuple(devices), no_channel=(), names=())

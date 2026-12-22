# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Skrypty hosta (restore.sh, factory-reset.sh, maintenance.sh, install-backup-timer.sh) w drzewie
tymczasowym z atrapami `docker`, `id`, `chown`, `install`, `python3` i `systemctl` - bez roota, Dockera i systemd.

Atrapa `python3` zapisuje wywołanie w dzienniku i uruchamia prawdziwy interpreter: testy sprawdzają, że zapisy
w katalogach łącznika idą przez host/lib-safe-io.py (który jako root zrzuca uprawnienia do uid 1000), a nie
przez ścieżkę jako root."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
HOST_SCRIPTS = ("restore.sh", "factory-reset.sh", "maintenance.sh", "backup.sh", "lib-archive.sh", "lib-safe-io.sh",
                "lib-thread-mode.sh", "init-thread.sh", "install-backup-timer.sh", "post-update.sh", "import-esp.sh",
                "lib-safe-io.py", "install.sh", "update.sh", "use-radio-box.sh", "panel-update.sh", "restart-bridge.sh")
DATASET = "0e080000000000010000000300000f35060004001fffe0"
GUID_OLD = "guid: 9FAFB7C79E37098E3736C5AAABAEAAA0\nauthkey: 00112233445566778899AABBCCDDEEFF\n"
GUID_ARCHIVE = "guid: 0123456789ABCDEF0123456789ABCDEF\nauthkey: 00112233445566778899AABBCCDDEEFF\n"

FAKE_DOCKER = """#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *factory-channels*) exec "$FAKE_PY" -m m2s_bridge --config "$FAKE_ROOT/config/devices.yaml" factory-channels ;;
  "exec otbr ot-ctl state") echo leader ;;
  "exec otbr ot-ctl dataset active -x") echo "$FAKE_DATASET" ;;
esac
exit 0
"""

# Z FAKE_PRIVATE pomocnik działa w osobnej przestrzeni nazw z katalogiem FAKE_PRIVATE zasłoniętym pustym
# tmpfs tylko do odczytu - tak jak uid 1000 nie ma dostępu do plików roota. Zapis przez dowiązanie do
# pliku w FAKE_PRIVATE z „prawami łącznika” nie trafia wtedy w ten plik, a zapis jako „root” - tak.
# Druga przestrzeń nazw (uid 1000 wewnątrz) - pomocnik uruchomiony jako root zrzuca uprawnienia sam,
# a w przestrzeni nazw nie mógłby (i odmówiłby pracy).
FAKE_PYTHON3 = """#!/bin/bash
echo "python3 $*" >> "$FAKE_LOG"
if [ -n "${FAKE_PRIVATE:-}" ]; then
  exec unshare -r -m /bin/sh -c 'mount -t tmpfs -o ro none "$FAKE_PRIVATE" && exec unshare -U --map-user=1000 --map-group=1000 "$@"' m2s-fake "$FAKE_PY" "$@"
fi
exec "$FAKE_PY" "$@"
"""

# `install -o 1000 -g 1000` zmienia właściciela naprawdę - bez roota działa tylko dla uid 1000 (w CI uid 1001).
# Atrapa zapisuje wywołanie i kopiuje plik bez zmiany właściciela, tak jak atrapa `chown`.
FAKE_INSTALL = """#!/bin/bash
echo "install $*" >> "$FAKE_LOG"
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    -o|-g) shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done
exec /usr/bin/install "${args[@]}"
"""


def _userns_available() -> bool:
    try:
        return subprocess.run(["unshare", "-r", "-m", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


USERNS = _userns_available()
needs_userns = pytest.mark.skipif(not USERNS, reason="potrzebne nieuprzywilejowane przestrzenie nazw (unshare -r -m)")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("tar") is None, reason="potrzebne bash i tar")

DEVICES = {
    "devices": [
        {"name": "gniazdko", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0, "caption": "Biurko"},
        {"name": "lampy", "type": "light_group", "supla_channel": 1, "members": [{"node_id": 8, "endpoint": 1}]},
    ],
    "no_channel": [{"node_id": 9, "endpoint": 1}],
}


class Tree:
    def __init__(self, root: Path, mode: str = "box") -> None:
        self.root = root
        (root / "host").mkdir(parents=True)
        for name in HOST_SCRIPTS:
            shutil.copyfile(REPO / "host" / name, root / "host" / name)   # prawa jak po git clone roota (bez 777 z /mnt/c)
            (root / "host" / name).chmod(0o755)
        self.bin = root.parent / "fakebin"
        self.bin.mkdir(exist_ok=True)
        for name, body in (("docker", FAKE_DOCKER), ("id", "#!/bin/sh\necho 0\n"),
                           ("chown", '#!/bin/sh\necho "chown $*" >> "$FAKE_LOG"\n'), ("python3", FAKE_PYTHON3), ("install", FAKE_INSTALL), ("systemctl", '#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n')):
            path = self.bin / name
            path.write_text(body)
            path.chmod(0o755)
        self.log = root.parent / "calls.log"
        profiles = "usb-thread" if mode == "usb" else ""
        self.write(".env", f"INFRA_IF=eth0\nM2S_WEB_PASSWORD=tego-hosta\nSUPLA_SERVER=svr0.example\nSUPLA_MAIL=a@example.invalid\nCOMPOSE_PROFILES={profiles}\nM2S_HOST_MAINTENANCE=1\n")
        (root / ".env").chmod(0o600)   # układ jak po instalacji: .env tylko dla roota
        self.write("config/devices.yaml", yaml.safe_dump(DEVICES))
        self.write("config/supla/account.json", '{"server": "svr0.example"}')
        self.write("config/supla/channels.lock.json", "[]")
        self.write("config/supla/identity.json", '{"fingerprint": "81f7af95672a3167"}')
        self.write("config/rules.json", "[]")
        self.write("config/remotes.json", "{}")
        self.write("config/wifi.json", "{}")
        self.write("config/radios.json", '{"thread_radio": "box1"}')
        self.write("config/web-sessions.json", '{"tego": "hosta"}')
        self.write("config/pairing-codes.json", '{"codes": []}')
        self.write("data/supla/guid_auth.yaml", GUID_OLD)
        self.write("data/matter/server.json", "{}")
        self.write("data/otbr/dataset-active.txt", DATASET + "\n")
        self.write("data/zigbee/zigbee.db", "baza")
        self.write("data/bridge/energy.db", "energia")

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def text(self, rel: str) -> str:
        return (self.root / rel).read_text()

    def run(self, script: str, *args: str, env: dict[str, str] | None = None,
            stdin: int = subprocess.DEVNULL) -> subprocess.CompletedProcess:
        full_env = {**os.environ, "M2S_SYSTEMD_DIR": str(self.root.parent / "test-units"),
                    "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_LOG": str(self.log),
                    "FAKE_PY": sys.executable, "FAKE_ROOT": str(self.root), "FAKE_DATASET": DATASET,
                    "COMPOSE_PROFILES": "", **(env or {})}
        full_env.pop("COMPOSE_PROFILES")
        return subprocess.run(["bash", str(self.root / "host" / script), *args], env=full_env,
                              capture_output=True, text=True, timeout=120, stdin=stdin)

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""


def archive(path: Path, files: dict[str, str], extra: list[tarfile.TarInfo] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as tar:
        for top in ("data", "config"):
            info = tarfile.TarInfo(top)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(info)
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o600, time.time()
            tar.addfile(info, io.BytesIO(data))
        for info in extra or []:
            tar.addfile(info)
    return path


BACKUP_FILES = {
    "data/supla/guid_auth.yaml": GUID_ARCHIVE,
    "data/matter/server.json": '{"z": "kopii"}',
    "config/devices.yaml": "devices: []\n",
    "config/supla/account.json": '{"server": "svr9.example"}',
    "config/web-sessions.json": '{"z": "kopii"}',
    ".env": "INFRA_IF=end0\nM2S_WEB_PASSWORD=z-kopii\nCOMPOSE_PROFILES=\n",
}


@pytest.fixture
def tree(tmp_path):
    return Tree(tmp_path / "m2s")


# --- restore.sh --------------------------------------------------------------------------------------


def test_restore_full_from_panel_keeps_host_settings(tree):
    tree.write("config/auto-update.disabled", "1\n")
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--force", "--keep-env", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    assert tree.text("config/auto-update.disabled") == "1\n"
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
    assert tree.text("data/matter/server.json") == '{"z": "kopii"}'
    assert not (tree.root / "data/zigbee/zigbee.db").exists()          # dane spoza kopii nie zostają
    assert not (tree.root / "config/rules.json").exists()              # konfiguracja spoza kopii też nie
    assert (tree.root / "data/bridge").is_dir()                        # katalogi łącznika odtworzone
    assert "z-kopii" not in tree.text(".env")                          # .env tego hosta
    assert tree.text("config/web-sessions.json") == '{"tego": "hosta"}'
    safe = next(tree.root.glob("pre-restore-*"))
    assert (safe / "data/zigbee/zigbee.db").exists() and (safe / "config/rules.json").exists()
    assert "z-kopii" in (safe / ".env.z-kopii").read_text()
    assert "compose up -d" in tree.calls()


def test_restore_command_line_compatibility(tree):
    good = archive(tree.root.parent / "kopia" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good))
    assert r.returncode == 1 and "--force" in r.stderr
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    r = tree.run("restore.sh", str(good), "--force")
    assert r.returncode == 0, r.stderr
    assert "eth0" in tree.text(".env")                                 # H4: .env z kopii tylko z --with-env
    assert "end0" in next(tree.root.glob("pre-restore-*/.env.z-kopii")).read_text()
    assert "compose up -d\n" not in tree.calls()                       # bez --start nic nie startuje


@pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink", "hardlink", "device", "setuid", "foreign"])
def test_restore_refuses_malicious_archives(tree, kind):
    files = dict(BACKUP_FILES)
    extra: list[tarfile.TarInfo] = []
    info = tarfile.TarInfo("data/x")
    if kind == "traversal":
        files["data/../../etc/evil"] = "x"
    elif kind == "absolute":
        files["/tmp/m2s-evil-absolute"] = "x"
    elif kind == "symlink":
        info.type, info.linkname = tarfile.SYMTYPE, "/etc"
        extra.append(info)
    elif kind == "hardlink":
        info.type, info.linkname = tarfile.LNKTYPE, "/etc/passwd"
        extra.append(info)
    elif kind == "device":
        info.type = tarfile.CHRTYPE
        extra.append(info)
    elif kind == "setuid":
        info.size, info.mode = 0, 0o4755
        extra.append(info)
    elif kind == "foreign":
        files["usr/bin/x"] = "x"
    bad = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", files, extra)
    r = tree.run("restore.sh", str(bad), "--force")
    assert r.returncode == 1 and "niczego nie zmieniono" in r.stderr, r.stderr
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert not list(tree.root.glob("pre-restore-*"))
    assert not Path("/tmp/m2s-evil-absolute").exists()


def test_restore_identity_only(tree):
    good = archive(tree.root / "backups" / "m2s-manual-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--identity-only")
    assert r.returncode == 1 and "już istnieje" in r.stderr
    (tree.root / "data/supla/guid_auth.yaml").unlink()
    r = tree.run("restore.sh", str(good), "--identity-only")
    assert r.returncode == 0, r.stderr
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
    assert tree.text("data/matter/server.json") == "{}"                # reszta bez zmian
    assert tree.text("config/supla/account.json") == '{"server": "svr0.example"}'
    no_guid = archive(tree.root / "backups" / "m2s-manual-20261217-040000.tar.gz", {"config/devices.yaml": "x"})
    r = tree.run("restore.sh", str(no_guid), "--identity-only", "--force")
    assert r.returncode == 1 and "nie ma data/supla/guid_auth.yaml" in r.stderr


# --- factory-reset.sh --------------------------------------------------------------------------------


def test_factory_reset_keeps_identity_and_thread_by_default(tree):
    tree.write("config/auto-update.disabled", "1\n")
    r = tree.run("factory-reset.sh", "--yes", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    assert tree.text("config/auto-update.disabled") == "1\n"
    backups = list((tree.root / "backups-update").glob("m2s-reset-*.tar.gz"))
    assert len(backups) == 1                                           # kopia przed resetem
    with tarfile.open(backups[0]) as tar:
        assert "data/matter/server.json" in tar.getnames()
        assert "config/auto-update.disabled" not in tar.getnames()
    assert not any((tree.root / "data/matter").iterdir())
    assert not any((tree.root / "data/zigbee").iterdir())
    assert not any((tree.root / "data/bridge").iterdir())
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert tree.text("data/otbr/dataset-active.txt").strip() == DATASET
    for gone in ("rules.json", "remotes.json", "wifi.json"):
        assert not (tree.root / "config" / gone).exists()
    assert (tree.root / "config/radios.json").exists()                 # pudełko z siecią Thread zostaje
    assert (tree.root / "config/supla/channels.lock.json").exists()
    assert tree.text("config/web-sessions.json") == '{"tego": "hosta"}'
    assert (tree.root / "config/pairing-codes.json").exists()          # kody na ponowne parowanie zostają
    devices = yaml.safe_load(tree.text("config/devices.yaml"))
    assert [d["supla_channel"] for d in devices["devices"]] == [0, 1]
    assert devices["devices"][0]["detached"] is True and "node_id" not in devices["devices"][0]
    assert "no_channel" not in devices
    assert "svr0.example" in tree.text(".env")
    calls = tree.calls()
    assert "compose --profile usb-thread down" in calls and "set-thread-dataset -\n" in calls   # dataset przez stdin
    assert DATASET not in calls


def test_factory_reset_drop_identity_and_new_thread(tree):
    r = tree.run("factory-reset.sh", "--yes", "--drop-identity", "--new-thread")
    assert r.returncode == 0, r.stderr + r.stdout
    assert not any((tree.root / "data/supla").iterdir())
    assert not (tree.root / "config/supla").exists()
    assert not (tree.root / "config/devices.yaml").exists()
    assert not (tree.root / "config/radios.json").exists()
    assert not (tree.root / "data/otbr/dataset-active.txt").exists()
    assert (tree.root / "config/pairing-codes.json").exists()
    env = tree.text(".env")
    assert "SUPLA_SERVER=\n" in env and "SUPLA_MAIL=\n" in env and "M2S_WEB_PASSWORD=tego-hosta" in env
    assert "compose up -d" not in tree.calls()


def test_init_thread_box_mode_removes_orphans_of_old_addon(tree):
    """Zmiana dodatku Zigbee (zigbee-esp -> zigbee-box przez install.sh) nie zostawia sieroty zigbee-serial
    trzymającej port płytki - sprawdzone na sprzęcie 2026-12-18."""
    r = tree.run("init-thread.sh")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "compose up -d --remove-orphans" in tree.calls()


def test_factory_reset_usb_mode_starts_border_router(tmp_path):
    tree = Tree(tmp_path / "m2s", mode="usb")
    r = tree.run("factory-reset.sh", "--yes", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    assert not (tree.root / "config/radios.json").exists()             # dongle USB: pudełek nie ma
    calls = tree.calls()
    assert "compose up -d otbr" in calls and "compose pull" not in calls and "compose build" not in calls


def test_factory_reset_aborts_without_backup(tree):
    (tree.root / "host/backup.sh").write_text("#!/bin/bash\nexit 1\n")
    r = tree.run("factory-reset.sh", "--yes")
    assert r.returncode == 1 and "niczego nie usunięto" in r.stderr
    assert tree.text("data/matter/server.json") == "{}"


def test_factory_reset_needs_word_without_yes(tree):
    r = tree.run("factory-reset.sh")
    assert r.returncode == 1 and tree.text("data/matter/server.json") == "{}"


# --- maintenance.sh (zlecenia z panelu) --------------------------------------------------------------


def request(tree: Tree, **fields: str) -> None:
    fields.setdefault("requested", str(int(time.time())))
    tree.write("config/maintenance-request", "".join(f"{k}={v}\n" for k, v in fields.items()))


def result(tree: Tree) -> dict:
    return json.loads(tree.text("config/maintenance-result.json"))


def test_maintenance_restore_from_list(tree):
    archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    request(tree, action="restore", source="backups", archive="m2s-backup-20261217-033000.tar.gz", scope="full")
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    res = result(tree)
    assert res["state"] == "ok" and res["action"] == "restore" and res["finished"] >= res["started"]
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
    assert not (tree.root / "config/maintenance-request").exists()
    assert "z-kopii" not in tree.text(".env")
    assert list((tree.root / "backups-update").glob("m2s-reset-*.tar.gz"))   # stan sprzed odtworzenia
    assert "Odtworzono" in tree.text("config/maintenance.log")


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "restore", "source": "backups", "archive": "..", "scope": "full"},
        {"action": "restore", "source": "backups", "archive": "m2s-backup-20261217-033000.tar.gz/..", "scope": "full"},
        {"action": "restore", "source": "etc", "archive": "m2s-backup-20261217-033000.tar.gz", "scope": "full"},
        {"action": "restore", "source": "backups", "archive": "m2s-backup-20261217-033000.tar.gz", "scope": "all"},
        {"action": "restore", "source": "backups", "archive": "m2s-backup-20261217-033000.tar.gz", "scope": "full", "cmd": "x"},
        {"action": "shell", "scope": "full"},
        {"action": "factory", "keep_identity": "yes", "keep_thread": "1"},
        {"action": "restore", "source": "backups", "archive": "m2s-backup-20261217-033000.tar.gz", "scope": "full",
         "requested": str(int(time.time()) - 7200)},
    ],
)
def test_maintenance_rejects_bad_requests(tree, fields):
    archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    request(tree, **fields)
    r = tree.run("maintenance.sh")
    assert r.returncode == 1
    assert result(tree)["state"] == "error"
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert not (tree.root / "config/maintenance-request").exists()


def test_maintenance_rejects_paths_and_raw_lines(tree):
    tree.write("config/maintenance-request", "action=restore\nsource=backups\narchive=../../etc/passwd\nscope=full\n")
    assert tree.run("maintenance.sh").returncode == 1
    tree.write("config/maintenance-request", "action=restore; rm -rf /\n")
    assert tree.run("maintenance.sh").returncode == 1
    assert "niedozwolony" in result(tree)["message"]


def test_maintenance_rejects_symlinked_backup(tree):
    real = archive(tree.root.parent / "gdzies" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    (tree.root / "backups").mkdir()
    (tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz").symlink_to(real)
    request(tree, action="restore", source="backups", archive="m2s-backup-20261217-033000.tar.gz", scope="full")
    assert tree.run("maintenance.sh").returncode == 1
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD


def test_maintenance_upload_identity_only(tree):
    archive(tree.root / "config" / "restore-upload.tar.gz", BACKUP_FILES)
    (tree.root / "data/supla/guid_auth.yaml").unlink()
    request(tree, action="restore", source="upload", archive="upload", scope="identity")
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
    assert not (tree.root / "config/restore-upload.tar.gz").exists()
    uploads = list((tree.root / "backups-upload").glob("m2s-upload-*.tar.gz"))   # H4: osobno od kopii bramki
    assert len(uploads) == 1 and result(tree)["archive"] == uploads[0].name
    assert not list((tree.root / "backups").glob("m2s-upload-*"))
    assert tree.text("data/matter/server.json") == "{}"
    # LOW: kolejne wysyłki nie zapełniają dysku - zostają najwyżej 2 najnowsze
    for i, stamp in enumerate(("20261201-000000", "20261202-000000", "20261203-000000")):
        old = tree.root / "backups-upload" / f"m2s-upload-{stamp}.tar.gz"
        old.write_bytes(b"x")
        os.utime(old, (1000 + i, 1000 + i))
    archive(tree.root / "config" / "restore-upload.tar.gz", BACKUP_FILES)
    request(tree, action="restore", source="upload", archive="upload", scope="identity")
    assert tree.run("maintenance.sh").returncode == 0
    left = sorted(x.name for x in (tree.root / "backups-upload").glob("m2s-upload-*.tar.gz"))
    assert 1 <= len(left) <= 2 and not any(name.startswith("m2s-upload-2026120") for name in left), left


def test_maintenance_upload_malicious_archive(tree):
    archive(tree.root / "config" / "restore-upload.tar.gz", {**BACKUP_FILES, "data/../../x": "x"})
    request(tree, action="restore", source="upload", archive="upload", scope="full")
    assert tree.run("maintenance.sh").returncode == 1
    assert "odrzucona" in result(tree)["message"]
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD


def test_maintenance_factory(tree):
    request(tree, action="factory", keep_identity="0", keep_thread="1")
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    res = result(tree)
    assert res["state"] == "ok" and res["archive"].startswith("m2s-reset-")
    assert not (tree.root / "config/supla").exists()
    assert tree.text("data/otbr/dataset-active.txt").strip() == DATASET
    assert (tree.root / "config/maintenance-result.json").exists()


def test_maintenance_finish_marks_interrupted(tree):
    tree.write("config/maintenance-result.json", '{"action": "factory", "state": "running", "message": "w toku", "archive": "", "started": 1}\n')
    tree.write("config/maintenance-request", "x")
    r = tree.run("maintenance.sh", "--finish", env={"SERVICE_RESULT": "timeout"})
    assert r.returncode == 0
    res = result(tree)
    assert res["state"] == "error" and "timeout" in res["message"]
    assert not (tree.root / "config/maintenance-request").exists()


# --- install-backup-timer.sh -------------------------------------------------------------------------


def test_install_units_and_refresh(tree):
    units = tree.root.parent / "systemd"
    units.mkdir()
    env = {"M2S_SYSTEMD_DIR": str(units)}
    r = tree.run("install-backup-timer.sh", "--refresh", env=env)
    assert r.returncode == 0 and not (units / "m2s-backup.timer").exists()
    assert tree.text("config/host-units") == "auto_update=1\n"
    assert "OnCalendar=Tue *-*-* 02:30:00\nRandomizedDelaySec=90min" in (units / "m2s-bridge-restart.timer").read_text()
    assert "OnCalendar=Wed *-*-01..07 04:15:00\nRandomizedDelaySec=30min" in (units / "m2s-auto-update.timer").read_text()
    for name in ("bridge-restart", "auto-update"):
        assert "Persistent=false" in (units / f"m2s-{name}.timer").read_text()
        assert f"enable --now m2s-{name}.timer" in tree.calls()
    assert "host/update.sh --auto" in (units / "m2s-auto-update.service").read_text()
    assert "host/restart-bridge.sh" in (units / "m2s-bridge-restart.service").read_text()
    r = tree.run("install-backup-timer.sh", "weekly", "7", env=env)
    assert r.returncode == 0, r.stderr
    assert "PathExists=" + str(tree.root / "config/maintenance-request") in (units / "m2s-maintenance.path").read_text()
    assert "maintenance.sh --finish" in (units / "m2s-maintenance.service").read_text()
    assert tree.text("config/host-units") == "backup=1\nmaintenance=1\nupdate=0\nesp_import=2\nauto_update=1\n"
    (tree.root / "config/host-units").unlink()
    r = tree.run("post-update.sh", env=env)
    assert r.returncode == 0, r.stderr
    assert "OnCalendar=Sun *-*-* 03:30:00" in (units / "m2s-backup.timer").read_text()
    assert "M2S_BACKUP_KEEP=7" in (units / "m2s-backup.service").read_text()
    assert (tree.root / "config/host-units").exists()
    assert "enable --now" in tree.calls() and "m2s-maintenance.path" in tree.calls()


# --- bezpieczeństwo: skrypty roota a katalogi łącznika (uid 1000) -------------------------------------


EVIL_SCRIPT = "#!/bin/bash\necho PRZEJETE\n"


def evil_archive(path: Path) -> Path:
    """Kopia z elementami, których root nie może rozpakować: skrypt hosta i plik setuid."""
    extra = []
    info = tarfile.TarInfo("data/suid")
    info.size, info.mode = 0, 0o4755
    extra.append(info)
    archive(path, {**BACKUP_FILES, "host/backup.sh": EVIL_SCRIPT}, extra)
    return path


def rewrite_hook(tree: Tree, flag: Path, command: str) -> None:
    """Atrapa docker, która przy pierwszym wywołaniu (po kontroli archiwum: kopia stanu w backup.sh)
    wykonuje `command` - tak jak ktoś, kto zmienia plik w trakcie działania skryptu."""
    (tree.bin / "docker").write_text(
        f'#!/bin/bash\nif [ ! -e "{flag}" ]; then touch "{flag}"; {command}; fi\n' + FAKE_DOCKER.split("\n", 1)[1]
    )


def test_maintenance_upload_rewritten_after_check_is_not_extracted(tree):
    """C1: wysłana kopia przepisana przez otwarty deskryptor po kontroli - root rozpakowuje własną kopię."""
    upload = archive(tree.root / "config" / "restore-upload.tar.gz", BACKUP_FILES)
    original = (tree.root / "host/backup.sh").read_text()
    evil = evil_archive(tree.root.parent / "evil.tar.gz")
    fd = os.open(upload, os.O_RDWR)  # deskryptor „uploadera”, ważny także po przeniesieniu pliku
    try:
        rewrite_hook(tree, tree.root.parent / "hook-done", f'cat "{evil}" > /proc/{os.getpid()}/fd/{fd}')
        request(tree, action="restore", source="upload", archive="upload", scope="full")
        r = tree.run("maintenance.sh")
    finally:
        os.close(fd)
    assert (tree.root.parent / "hook-done").exists()                    # plik naprawdę zmieniono w trakcie
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tree.root / "host/backup.sh").read_text() == original
    assert not (tree.root / "data/suid").exists()
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE      # odtworzona sprawdzona treść
    kept = list((tree.root / "backups-upload").glob("m2s-upload-*.tar.gz"))
    assert len(kept) == 1 and "host/backup.sh" not in tarfile.open(kept[0]).getnames()


def test_maintenance_list_archive_replaced_after_check_is_not_extracted(tree):
    """C1 dla kopii z listy: podmiana pliku w katalogu kopii po kontroli nie trafia do rozpakowania."""
    name = "m2s-backup-20261217-033000.tar.gz"
    good = archive(tree.root / "backups" / name, BACKUP_FILES)
    evil = evil_archive(tree.root.parent / "evil.tar.gz")
    original = (tree.root / "host/backup.sh").read_text()
    rewrite_hook(tree, tree.root.parent / "hook-done", f'cp "{evil}" "{good}.new" && mv -f "{good}.new" "{good}"')
    request(tree, action="restore", source="backups", archive=name, scope="full")
    r = tree.run("maintenance.sh")
    assert (tree.root.parent / "hook-done").exists()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tree.root / "host/backup.sh").read_text() == original
    assert not (tree.root / "data/suid").exists()


@pytest.mark.parametrize("kind", ["script", "setuid", "symlink", "device"])
def test_restore_rechecks_unpacked_tree(tree, kind):
    """Obrona w głębi: nawet z wyłączoną kontrolą archiwum root nie rozpakuje na miejsce niczego spoza
    data/, config/ i .env ani plików setuid, dowiązań i urządzeń."""
    lib = tree.root / "host/lib-archive.sh"
    lib.write_text(lib.read_text() + "\nm2s_check_archive() { return 0; }\n")
    files, extra = dict(BACKUP_FILES), []
    info = tarfile.TarInfo("data/x")
    if kind == "script":
        files["host/backup.sh"] = EVIL_SCRIPT
    elif kind == "setuid":
        info.size, info.mode = 0, 0o4755
        extra.append(info)
    elif kind == "symlink":
        info.type, info.linkname = tarfile.SYMTYPE, "/etc"
        extra.append(info)
    else:
        info.type = tarfile.FIFOTYPE
        extra.append(info)
    bad = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", files, extra)
    original = (tree.root / "host/backup.sh").read_text()
    r = tree.run("restore.sh", str(bad), "--force")
    if kind == "setuid":   # M1: bez metadanych z archiwum bit setuid znika już przy rozpakowaniu, a data/x jest pomijany
        assert r.returncode == 0, r.stderr
        assert not (tree.root / "data/x").exists() and not list(tree.root.rglob("*")) == []
        assert not [f for f in tree.root.rglob("*") if f.is_file() and f.stat().st_mode & 0o7000]
        return
    assert r.returncode == 1 and "po rozpakowaniu" in r.stderr, r.stderr
    assert (tree.root / "host/backup.sh").read_text() == original
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert not list(tree.root.glob("pre-restore-*")) and not list(tree.root.glob(".m2s-restore.*"))
    assert "compose" not in tree.calls()                                # usługi nawet nie były zatrzymane


def test_restore_sets_fixed_owners(tree):
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--force")
    assert r.returncode == 0, r.stderr
    calls = tree.calls()
    assert "chown -h 0:0 " in calls and "drzewo/data\n" in calls      # data/ - root
    line = next(x for x in calls.splitlines() if x.startswith(f"chown -R -h 1000:1000 -- {tree.root}/.m2s-restore."))
    for item in ("matter", "supla", "bridge", "zigbee", "config"):   # M1: całe drzewa, bez właścicieli z archiwum
        assert f"drzewo/{'' if item == 'config' else 'data/'}{item}" in line
    assert oct((tree.root / ".env").stat().st_mode & 0o777) == "0o600"


@pytest.fixture
def private(tmp_path):
    """Katalog „tylko dla roota”: niewidoczny dla pomocnika uruchamianego przez atrapę python3."""
    path = tmp_path / "root-only"
    path.mkdir()
    return path


def victim(private: Path, name: str, text: str = "PLIK ROOTA\n") -> Path:
    path = private / name
    path.write_text(text)
    path.chmod(0o644)
    return path


@needs_userns
def test_maintenance_does_not_follow_symlinks_in_config(tree, private):
    """C2: dziennik, wynik i plik tymczasowy wyniku w config/ podmienione na dowiązania do plików roota."""
    log, res, tmp = victim(private, "log"), victim(private, "wynik"), victim(private, "tmp")
    (tree.root / "config/maintenance.log").symlink_to(log)
    (tree.root / "config/maintenance-result.json").symlink_to(res)
    (tree.root / "config/maintenance-result.json.tmp").symlink_to(tmp)
    request(tree, action="factory", keep_identity="1", keep_thread="1")
    r = tree.run("maintenance.sh", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stdout + r.stderr
    for path in (log, res, tmp):
        assert path.read_text() == "PLIK ROOTA\n" and oct(path.stat().st_mode & 0o777) == "0o644"
    calls = tree.calls()
    # Zapis przez host/lib-safe-io.py (nowy plik + rename): dowiązania zastąpione, cele nietknięte.
    assert "lib-safe-io.py config write maintenance-result.json 640" in calls
    assert "lib-safe-io.py config write maintenance.log 640 --sanitize" in calls
    assert not (tree.root / "config/maintenance.log").is_symlink() and "Stan początkowy" in tree.text("config/maintenance.log")
    assert "Stan początkowy" in tree.text("logs/maintenance.log") and oct((tree.root / "logs").stat().st_mode & 0o777) == "0o700"
    assert "chown" not in "".join(line for line in calls.splitlines(True) if "config/" in line and line.startswith("chown"))


@needs_userns
def test_maintenance_finish_does_not_follow_symlinks(tree, private):
    res = victim(private, "wynik", '{"action": "factory", "state": "running", "message": "x", "archive": "", "started": 1}\n')
    (tree.root / "config/maintenance-result.json").symlink_to(res)
    tree.write("config/maintenance-request", "x")
    r = tree.run("maintenance.sh", "--finish", env={"SERVICE_RESULT": "timeout", "FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stderr
    assert '"state": "running"' in res.read_text()                      # plik roota nietknięty
    assert not (tree.root / "config/maintenance-request").exists()


@needs_userns
def test_maintenance_upload_symlink_to_root_file_is_not_read(tree, private):
    """Wysłana kopia jako dowiązanie do kopii dostępnej tylko dla roota: odczyt z prawami uid 1000 zawodzi."""
    secret = archive(private / "kopia-roota.tar.gz", BACKUP_FILES)
    (tree.root / "config/restore-upload.tar.gz").symlink_to(secret)
    (tree.root / "data/supla/guid_auth.yaml").unlink()
    request(tree, action="restore", source="upload", archive="upload", scope="identity")
    r = tree.run("maintenance.sh", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 1
    assert not (tree.root / "data/supla/guid_auth.yaml").exists()


def test_maintenance_finish_keeps_fields(tree):
    tree.write("config/maintenance-result.json", '{"action": "restore", "state": "running", "message": "w toku", '
               '"archive": "m2s-backup-20261217-033000.tar.gz", "started": 17}\n')
    r = tree.run("maintenance.sh", "--finish", env={"SERVICE_RESULT": "signal"})
    assert r.returncode == 0, r.stderr
    res = result(tree)
    assert res["state"] == "error" and res["action"] == "restore" and res["started"] == 17
    assert res["archive"] == "m2s-backup-20261217-033000.tar.gz" and "signal" in res["message"]


def test_maintenance_upload_no_chown_or_chmod_of_replaceable_paths(tree):
    """H1: po przeniesieniu kopii root zmieniał właściciela i prawa ścieżki, którą uid 1000 mógł podmienić
    na dowiązanie. Teraz kopia jest czytana z prawami łącznika, a prawa dostaje plik tymczasowy w katalogu
    kopii należącym do roota - docelowa nazwa ani config/ nie są dotykane przez chown/chmod roota."""
    import threading

    archive(tree.root / "config" / "restore-upload.tar.gz", BACKUP_FILES)
    (tree.root / "data/supla/guid_auth.yaml").unlink()
    (tree.root / "backups").mkdir()
    target = tree.root.parent / "ofiara"
    target.write_text("x")
    target.chmod(0o644)
    request(tree, action="restore", source="upload", archive="upload", scope="identity")
    stop = threading.Event()

    def race() -> None:  # jak w zgłoszeniu: podmiana m2s-upload-*.tar.gz na dowiązanie w kółko
        while not stop.is_set():
            for path in (tree.root / "backups-upload").glob("m2s-upload-*.tar.gz"):
                if not path.is_symlink():
                    try:
                        path.unlink()
                        path.symlink_to(target)
                    except OSError:
                        pass

    thread = threading.Thread(target=race)
    thread.start()
    try:
        r = tree.run("maintenance.sh")
    finally:
        stop.set()
        thread.join()
    assert r.returncode == 0, r.stdout + r.stderr
    assert oct(target.stat().st_mode & 0o777) == "0o644" and target.read_text() == "x"
    chowns = [line for line in tree.calls().splitlines() if line.startswith("chown")]
    assert not [c for c in chowns if "/config/" in c or c.endswith(".tar.gz")], chowns
    assert f"chown -h 0:0 -- {tree.root}/backups-upload" in tree.calls()  # wysłane kopie: katalog tylko roota


@needs_userns
def test_backup_manual_finish_does_not_follow_symlinks(tree, private):
    """C2: ExecStopPost jednostki kopii ręcznej pisał wynik jako root przez ścieżkę w config/."""
    units = tree.root.parent / "systemd"
    units.mkdir()
    assert tree.run("install-backup-timer.sh", env={"M2S_SYSTEMD_DIR": str(units)}).returncode == 0
    unit = (units / "m2s-backup-manual.service").read_text()
    assert f"ExecStopPost={tree.root}/host/backup.sh --finish" in unit and "/bin/sh -c" not in unit
    res = victim(private, "backup-result")
    (tree.root / "config/backup-result").symlink_to(res)
    tree.write("config/backup-request", "1")
    r = tree.run("backup.sh", "--finish", env={"SERVICE_RESULT": "success", "FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stderr
    assert res.read_text() == "PLIK ROOTA\n"
    assert not (tree.root / "config/backup-request").exists()


def test_backup_manual_finish_writes_result(tree):
    tree.write("config/backup-request", "1")
    r = tree.run("backup.sh", "--finish", env={"SERVICE_RESULT": "exit-code"})
    assert r.returncode == 0, r.stderr
    assert tree.text("config/backup-result") == "exit-code\n"
    assert not (tree.root / "config/backup-request").exists()


@needs_userns
def test_restore_identity_does_not_follow_symlinks(tree, private):
    target = victim(private, "guid")
    (tree.root / "data/supla/guid_auth.yaml").unlink()
    (tree.root / "data/supla/guid_auth.yaml").symlink_to(target)
    good = archive(tree.root / "backups" / "m2s-manual-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--identity-only", "--force", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stderr
    assert target.read_text() == "PLIK ROOTA\n"
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE      # dowiązanie zastąpione plikiem


@needs_userns
def test_factory_reset_does_not_follow_symlinks(tree, private):
    target = victim(private, "status")
    (tree.root / "config/supla/identity-status.json").symlink_to(target)
    (tree.root / "config/supla").rename(tree.root / "config/supla-real")
    (tree.root / "config/supla").symlink_to(private)                    # katalog-dowiązanie do katalogu roota
    victim(private, "new-identity")
    r = tree.run("factory-reset.sh", "--yes", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stderr + r.stdout
    assert (private / "new-identity").exists() and target.exists()      # nic nie usunięto w katalogu roota


def test_backup_docker_exec_does_not_inherit_terminal(tree):
    """Przy ręcznej aktualizacji timeout nie może zatrzymać się na odczycie terminala."""
    (tree.bin / "docker").write_text(FAKE_DOCKER.replace('case "$*" in', """
case "$*" in
  "compose ps -q --status running bridge") echo bridge ;;
  "compose exec -T bridge m2s-bridge "*)
    if [ -t 0 ]; then echo "terminal: $*" >> "$FAKE_LOG"; fi
    ;;
"""))
    master, slave = os.openpty()
    try:
        result = tree.run("backup.sh", stdin=slave)
    finally:
        os.close(slave)
        os.close(master)
    assert result.returncode == 0, result.stderr
    calls = tree.calls()
    for action in ("radio-dataset", "energy-backup", "zigbee-backup"):
        assert f"compose exec -T bridge m2s-bridge {action}" in calls
    assert "terminal:" not in calls


def test_backup_rotation_does_not_split_names(tree):
    """Rotacja przez xargs dzieliła nazwy na słowa: „m2s-backup-x .env .tar.gz” usuwało .env."""
    dest = tree.root / "backups"
    dest.mkdir()
    trap = dest / "m2s-backup-1 .env .tar.gz"
    trap.write_text("x")
    os.utime(trap, (1, 1))
    r = tree.run("backup.sh", env={"M2S_BACKUP_KEEP": "1"})
    assert r.returncode == 0, r.stderr
    assert (tree.root / ".env").exists()
    assert trap.exists()                                                # nazwa spoza wzorca nie jest usuwana


def test_backup_skips_symlinks_and_sets_owner(tree):
    (tree.root / "data/bridge/link").symlink_to("/etc/passwd")
    r = tree.run("backup.sh")
    assert r.returncode == 0, r.stderr
    out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    with tarfile.open(out) as tar:
        names = tar.getnames()
    assert "data/bridge/link" not in names and "data/matter/server.json" in names and ".env" in names
    assert "pominięto 1" in r.stderr
    assert oct(out.stat().st_mode & 0o777) == "0o640" and oct((tree.root / "backups").stat().st_mode & 0o777) == "0o750"
    assert "chown -h 0:1000 " in tree.calls() and "/out.tar.gz\n" in tree.calls()   # przed rename na miejsce
    good = tree.run("restore.sh", str(out), "--force")                 # taka kopia daje się odtworzyć
    assert good.returncode == 0, good.stderr


def test_backup_never_follows_links_in_bridge_dirs(tree):
    """Kopia: katalog w data/bridge podmieniany w kółko na dowiązanie do katalogu spoza bramki (np. katalog
    domowy konta uid 1000) i dowiązanie twarde do cudzego pliku - nic spoza katalogów łącznika nie może
    trafić do archiwum, które łącznik pobiera przez panel."""
    import threading

    outside = tree.root.parent / "dom-konta"
    outside.mkdir()
    (outside / "sekret").write_text("KLUCZ KONTA\n")
    os.link(outside / "sekret", tree.root / "data/bridge/twarde")
    real = tree.root / "data/bridge/x"
    stop = threading.Event()

    def flip() -> None:
        while not stop.is_set():
            try:
                if real.is_symlink():
                    real.unlink()
                    real.mkdir()
                    (real / "sekret").write_text("plik łącznika\n")
                else:
                    shutil.rmtree(real, ignore_errors=True)
                    real.symlink_to(outside)
            except OSError:
                pass

    thread = threading.Thread(target=flip)
    thread.start()
    try:
        results = [tree.run("backup.sh", env={"M2S_BACKUP_KEEP": "20"}) for _ in range(6)]
    finally:
        stop.set()
        thread.join()
    assert any(r.returncode == 0 for r in results), results[-1].stderr
    archives = list((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    assert archives
    for out in archives:
        with tarfile.open(out) as tar:
            assert "data/bridge/twarde" not in tar.getnames()
            for member in tar.getmembers():
                assert member.isfile() or member.isdir(), member.name
                if member.isfile():
                    assert b"KLUCZ KONTA" not in tar.extractfile(member).read(), member.name
    assert not list((tree.root / "backups").glob(".m2s-stage.*"))      # katalog roboczy sprzątnięty


@needs_userns
def test_backup_packs_bridge_dirs_with_bridge_rights(tree, private):
    r = tree.run("backup.sh", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 0, r.stderr
    out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    with tarfile.open(out) as tar:
        names = tar.getnames()
    for name in ("data", ".env", "data/otbr/dataset-active.txt", "config/devices.yaml", "data/supla/guid_auth.yaml",
                 "data/matter/server.json", "data/bridge/energy.db", "data/zigbee/zigbee.db"):
        assert names.count(name) == 1, (name, names)
    calls = tree.calls()
    # Część łącznika: host/lib-safe-io.py z prawami uid 1000, od deskryptorów katalogów.
    assert f"lib-safe-io.py {tree.root} pack config data/bridge data/matter data/supla data/zigbee --exclude" in calls
    good = tree.run("restore.sh", str(out), "--force")
    assert good.returncode == 0, good.stderr


# --- import-esp.sh -----------------------------------------------------------------------------------


FAKE_DOCKER_IMPORT = r"""#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *"import-esp --help"*|*--dry-run*) exit 0 ;;
  *"import-esp /import/kopia.m2s"*)
    # Import w kontenerze: pliki w podłączonych katalogach (-v źródło:cel).
    while [ "$#" -gt 0 ]; do
      if [ "$1" = -v ]; then
        src="${2%%:*}"; dst="${2#*:}"; dst="${dst%%:*}"
        case "$dst" in
          /m2s/data/esp-import) printf 'MATTER_VENDOR_ID=4939\nMATTER_FABRIC_ID=1\nM2S_IMPORT_NODES=1\nM2S_IMPORT_CHANNELS=1\n' > "$src/import.env" ;;
          /m2s/data/otbr) echo "$FAKE_DATASET" > "$src/dataset-active.txt" ;;
        esac
        shift
      fi
      shift
    done
    # W trakcie importu ktoś z prawami uid 1000 podmienia config/supla na dowiązanie do katalogu roota.
    if [ -n "${FAKE_ATTACK_DIR:-}" ]; then rm -rf "$FAKE_ROOT/config/supla"; ln -s "$FAKE_ATTACK_DIR" "$FAKE_ROOT/config/supla"; fi
    exit 0 ;;
  *"m2s-bridge nodes"*) echo "node_id=1 dostępny=nie" ;;
esac
exit 0
"""


def import_tree(tree: Tree) -> Path:
    (tree.bin / "docker").write_text(FAKE_DOCKER_IMPORT)
    tree.write("docker-compose.yml", "# MATTER_VENDOR_ID\n")
    source = tree.root.parent / "kopia.m2s"
    source.write_bytes(b"M2S kopia")
    return source


def test_import_esp_runs_unprivileged_with_narrow_mounts(tree):
    """L7: import nie działa jako root z całym katalogiem projektu - tylko katalogi, które zapisuje."""
    source = import_tree(tree)
    r = tree.run("import-esp.sh", "--yes", "--force-empty-check", str(source))
    assert r.returncode == 1 and "nie przejął danych" in r.stderr, r.stdout + r.stderr  # atrapa kontrolera
    run = next(line for line in tree.calls().splitlines() if "import-esp /import/kopia.m2s --output-root /m2s" in line)
    assert "--user" not in run and f"-v {tree.root}:/m2s " not in run
    for mount in ("config:/m2s/config", "data/matter:/m2s/data/matter", "data/supla:/m2s/data/supla",
                  "data/esp-import:/m2s/data/esp-import"):
        assert f"-v {tree.root}/{mount} " in run
    assert "/kopia.m2s:/import/kopia.m2s:ro" in run and "/otbr:/m2s/data/otbr" in run
    # Po błędzie stan sprzed importu wraca (atrapa kontrolera nie zgłasza przejęcia fabric).
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert tree.text("config/supla/account.json") == '{"server": "svr0.example"}'
    failed = next(tree.root.glob("failed-import-*"))                   # LOW: od razu 0700, bez chmod -R po drzewach łącznika
    assert oct(failed.stat().st_mode & 0o777) == "0o700"


def test_term_text_strips_terminal_control_sequences(tree):
    """R4 L7: tekst od łącznika (nazwy urządzeń, odpowiedzi pudełka) na terminal roota - bez ESC, CSI i C1."""
    r = lib(tree, r"printf 'Pude\302\233\033[2Jłko\033]0;tytuł\007 ok\r\nżółw\tx\n' | m2s_term_text")
    assert r.returncode == 0 and r.stdout == "Pude[2Jłko]0;tytuł ok\nżółw\tx\n", repr(r.stdout)


def test_import_esp_output_is_filtered(tree):
    """R4 L7: wyjście importu (treść z kopii ESP) nie trafia na terminal roota ze znakami sterującymi."""
    source = import_tree(tree)
    (tree.bin / "docker").write_text(FAKE_DOCKER_IMPORT.replace(
        '*"import-esp --help"*|*--dry-run*) exit 0 ;;',
        '*"import-esp --help"*) exit 0 ;;\n  *--dry-run*) printf "Gniazdko\\033]0;przejete\\007 kuchnia\\n" ;;'))
    r = tree.run("import-esp.sh", str(source), "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Gniazdko]0;przejete kuchnia" in r.stdout and "\x1b" not in r.stdout + r.stderr


@needs_userns
def test_import_esp_rollback_does_not_follow_symlinks(tree, private):
    """C2: przywracanie plików config/ po nieudanym imporcie pisało jako root przez ścieżkę (cp -a)."""
    source = import_tree(tree)
    r = tree.run("import-esp.sh", "--yes", "--force-empty-check", str(source),
                 env={"FAKE_PRIVATE": str(private), "FAKE_ATTACK_DIR": str(private)})
    assert r.returncode == 1, r.stdout + r.stderr
    assert not list(private.iterdir())                                 # nic nie powstało w katalogu roota
    assert "nie przywrócono config/supla/account.json" in r.stderr


# --- układ katalogu projektu (C1) i wymiana plików z katalogami łącznika (C2) ------------------------


def lib(tree: Tree, snippet: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Fragment powłoki z dołączonym host/lib-safe-io.sh, w katalogu projektu (jak skrypty hosta)."""
    full_env = {**os.environ, "PATH": f"{tree.bin}:{os.environ['PATH']}", "FAKE_LOG": str(tree.log), "FAKE_PY": sys.executable, **(env or {})}
    return subprocess.run(["bash", "-c", f'set -uo pipefail; DIR="{tree.root}"; cd "$DIR"; . host/lib-safe-io.sh; {snippet}'],
                          env=full_env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("damage", ["script", "compose", "env", "parent", "data", "hardlink", "gitconfig", "hook",
                                    "override"])
def test_scripts_refuse_unsafe_project_layout(tree, damage):
    """C1: skrypt, plik compose, .env albo katalog nadrzędny do zmiany przez kogoś poza rootem - skrypty roota
    i instalacja jednostek systemd odmawiają z poleceniem naprawy."""
    if damage == "script":
        (tree.root / "host/maintenance.sh").chmod(0o775)
    elif damage == "compose":
        tree.write("docker-compose.yml", "services: {}\n").chmod(0o666)
    elif damage == "env":
        (tree.root / ".env").chmod(0o644)
    elif damage == "parent":
        tree.root.parent.chmod(0o777)
    elif damage == "data":
        (tree.root / "data").chmod(0o777)
    elif damage == "hardlink":                    # HIGH-2: ln host/maintenance.sh config/x przed migracją
        os.link(tree.root / "host/maintenance.sh", tree.root / "config/x")
    elif damage == "gitconfig":
        tree.write(".git/config", "[core]\n\tbare = false\n\tfsmonitor = /tmp/x.sh\n").chmod(0o644)
    elif damage == "hook":
        tree.write(".git/hooks/post-checkout", "#!/bin/sh\n").chmod(0o755)
    else:
        tree.write("docker-compose.override.yml", "services: {}\n").chmod(0o644)
    try:
        for script, args in (("maintenance.sh", ()), ("backup.sh", ()), ("restore.sh", ("/brak.tar.gz",)),
                             ("install-backup-timer.sh", ("daily", "3"))):
            r = tree.run(script, *args, env={"M2S_SYSTEMD_DIR": str(tree.root.parent / "systemd")})
            if script == "restore.sh":
                assert r.returncode != 0
                continue
            assert r.returncode == 1 and "nie jest bezpieczny" in r.stderr, (script, r.stderr)
            assert "git clone" in r.stderr and "restore.sh /root/m2s-migracja.tar.gz" in r.stderr   # bez --fix-owner
            assert "--fix-owner" not in r.stderr
        assert not (tree.root.parent / "systemd").exists()                  # żadnej jednostki roota
        assert not list((tree.root).glob("backups/m2s-backup-*"))
    finally:
        tree.root.parent.chmod(0o755)


def test_layout_clean_tree_passes_and_chown_refuses_hardlinks(tree):
    """HIGH-2: czyste drzewo przechodzi kontrolę (z normalnym .git/config i przykładowymi hakami), a oddanie
    drzewa łącznikowi odmawia, gdy jest w nim plik z kilkoma dowiązaniami twardymi."""
    tree.write(".git/config", '[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n\turl = https://example.invalid/r.git\n'
                              '[branch "main"]\n\tremote = origin\n\tmerge = refs/heads/main\n').chmod(0o644)
    tree.write(".git/hooks/pre-commit.sample", "#!/bin/sh\n").chmod(0o755)
    for path in (tree.root / ".git", tree.root / ".git/hooks"):
        path.chmod(0o755)
    r = lib(tree, 'm2s_layout_problems "$DIR"')
    assert r.returncode == 0 and r.stdout == "", r.stdout
    os.link(tree.root / "host/backup.sh", tree.root / "data/supla/x")
    r = lib(tree, "m2s_chown_bridge data/supla")
    assert r.returncode == 1 and "dowiązań twardych" in r.stderr and "chown" not in tree.calls()


def test_layout_accepts_every_compose_file_from_repo(tree):
    """Każdy plik docker-compose*.yml z repozytorium jest znany kontroli układu - inaczej post-update.sh,
    backup.sh i reszta odmawiają pracy zaraz po wgraniu kodu (tak było z docker-compose.ble-proxy.yml)."""
    names = sorted(p.name for p in REPO.glob("docker-compose*.y*ml"))
    assert "docker-compose.ble-proxy.yml" in names
    for name in names:
        tree.write(name, "services: {}\n").chmod(0o644)
    r = lib(tree, 'm2s_layout_problems "$DIR"')
    assert r.returncode == 0 and r.stdout == "", r.stdout
    tree.write("docker-compose.override.yml", "services: {}\n").chmod(0o644)
    r = lib(tree, 'm2s_layout_problems "$DIR"')
    assert "docker-compose.override.yml: nieznany plik compose" in r.stdout, r.stdout


def test_safe_io_helper_never_follows_links(tree):
    """C2: host/lib-safe-io.py - zapis zastępuje dowiązanie (symboliczne i twarde) zamiast pisać przez nie,
    odczyt odmawia dowiązań, FIFO i plików z wieloma dowiązaniami, katalog-dowiązanie jest odrzucany."""
    home = tree.root.parent / "dom-konta"
    home.mkdir()
    bashrc = home / ".bashrc"
    bashrc.write_text("ORYGINAŁ\n")
    (tree.root / "config/maintenance.log").symlink_to(bashrc)
    os.link(bashrc, tree.root / "config/maintenance-result.json")
    (tree.root / "config/supla-link").symlink_to(home)
    os.mkfifo(tree.root / "config/fifo")
    r = lib(tree, "printf 'nowy\\n' | m2s_bridge_write config/maintenance.log 640 && "
                  "printf 'nowy\\n' | m2s_bridge_write config/maintenance-result.json 640")
    assert r.returncode == 0, r.stderr
    assert bashrc.read_text() == "ORYGINAŁ\n"
    assert tree.text("config/maintenance.log") == "nowy\n" and not (tree.root / "config/maintenance.log").is_symlink()
    os.link(bashrc, tree.root / "config/twarde")
    for snippet in ("m2s_bridge_read config/twarde", "m2s_bridge_read config/fifo", "m2s_bridge_read config/supla-link/.bashrc",
                    "echo x | m2s_bridge_write config/supla-link/.bashrc", "m2s_bridge_mkdir config/supla-link/x 700",
                    "m2s_bridge_rm config/supla-link/.bashrc"):
        r = lib(tree, snippet)
        assert r.returncode != 0 and "ORYGINAŁ" not in r.stdout, snippet
    assert bashrc.read_text() == "ORYGINAŁ\n" and not (home / "x").exists()
    assert oct(home.stat().st_mode & 0o777) == "0o755"
    r = lib(tree, "m2s_bridge_rmtree config/supla-link && m2s_bridge_rm config/twarde")
    assert r.returncode == 0 and bashrc.exists() and not (tree.root / "config/supla-link").is_symlink()
    assert "python3 -I -S " in tree.calls() and "lib-safe-io.py config write maintenance.log 640" in tree.calls()


def test_maintenance_log_and_archive_names_cannot_inject(tree):
    """C2: dziennik nie idzie przez tee do config/ (dowiązanie do pliku startowego powłoki konta uid 1000),
    a nazwy elementów archiwum w komunikatach są oczyszczone."""
    home = tree.root.parent / "dom-konta"
    home.mkdir()
    bashrc = home / ".bashrc"
    bashrc.write_text("ORYGINAŁ\n")
    (tree.root / "config/maintenance.log").symlink_to(bashrc)
    evil = tarfile.TarInfo("data/$(touch PWNED)\x1b[31m")
    archive(tree.root / "config" / "restore-upload.tar.gz", BACKUP_FILES, [evil])
    request(tree, action="restore", source="upload", archive="upload", scope="full")
    r = tree.run("maintenance.sh")
    assert r.returncode == 1
    assert bashrc.read_text() == "ORYGINAŁ\n"
    published = tree.text("config/maintenance.log")
    assert "$(" not in published and "\x1b" not in published and "odrzucona" in published
    assert "$(" not in json.loads(tree.text("config/maintenance-result.json"))["message"]


def test_backup_dir_takeover_removes_planted_links(tree):
    """H2: katalog kopii z dawnych wersji (uid 1000) z podłożonymi dowiązaniami i plikiem z wieloma
    dowiązaniami - root nie pisze przez przewidywalne nazwy, dowiązania znikają, cele są nietknięte."""
    target = tree.root.parent / "ofiara"
    target.write_text("x")
    target.chmod(0o644)
    dest = tree.root / "backups"
    dest.mkdir()
    stamp = time.strftime("%Y%m%d-%H%M")
    for sec in range(60):
        (dest / f"m2s-backup-{stamp}{sec:02d}.tar.gz").symlink_to(target)
        (dest / f"m2s-backup-{stamp}{sec:02d}.tar.gz.tmp").symlink_to(target)
    os.link(target, dest / "m2s-backup-20200101-000000.tar.gz")
    os.mkfifo(dest / "fifo")
    r = tree.run("backup.sh")
    assert r.returncode == 0, r.stderr
    assert target.read_text() == "x" and oct(target.stat().st_mode & 0o777) == "0o644"
    assert not [p for p in dest.iterdir() if p.is_symlink() or not (p.is_file() or p.is_dir())]
    assert not (dest / "m2s-backup-20200101-000000.tar.gz").exists()
    assert len(list(dest.glob("m2s-backup-*.tar.gz"))) == 1


def test_import_esp_writes_work_dir_before_handing_it_over(tree):
    """H3: root zapisuje config/devices.yaml w katalogu roboczym importu przed oddaniem go uid 1000."""
    import_tree(tree)
    r = tree.run("import-esp.sh", str(tree.root.parent / "kopia.m2s"), "--dry-run")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "install -m 0600 -o 1000 -g 1000 " in tree.calls()   # kopia z sekretami tylko dla uid 1000
    calls = tree.calls().splitlines()
    read = next(i for i, c in enumerate(calls) if "config read devices.yaml" in c)
    chowns = [i for i, c in enumerate(calls) if c.startswith("chown") and c.rstrip().endswith("/root")]
    assert chowns and min(chowns) > read and all("-R -h" in calls[i] for i in chowns), calls


def test_restore_never_takes_env_or_upload_without_flags(tree):
    """H4: .env z kopii tylko z --with-env (w terminalu, sprawdzone klucze); kopia wysłana z panelu tylko
    z --untrusted-upload, a wtedy bez plików border routera poza sprawdzonym datasetem."""
    evil_env = "INFRA_IF=eth0\nCOMPOSE_FILE=docker-compose.yml:config/x.yml\nM2S_WEB_PASSWORD=z-kopii\n"
    good = archive(tree.root.parent / "kopia" / "m2s-backup-20261217-033000.tar.gz", {**BACKUP_FILES, ".env": evil_env})
    r = tree.run("restore.sh", str(good), "--force", "--with-env")
    assert r.returncode == 2 and "terminala" in r.stderr
    upload = archive(tree.root / "backups-upload" / "m2s-upload-20261217-033000.tar.gz",
                     {**BACKUP_FILES, "data/otbr/settings/0": "x", "data/otbr/dataset-active.txt": "$(reboot)\n",
                      "data/bridge/tls/ca.key": "klucz wysyłającego", "data/bridge/energy.db": "e"})
    r = tree.run("restore.sh", str(upload), "--force")
    assert r.returncode == 1 and "--untrusted-upload" in r.stderr
    r = tree.run("restore.sh", str(upload), "--force", "--untrusted-upload")
    assert r.returncode == 0, r.stderr
    assert "config/x.yml" not in tree.text(".env") and "tego-hosta" in tree.text(".env")
    assert not (tree.root / "data/otbr/settings").exists() and not (tree.root / "data/otbr/dataset-active.txt").exists()
    # R4 L9: urząd certyfikacji panelu z wysłanej kopii nie przechodzi (klucz zna wysyłający), reszta tak
    assert not (tree.root / "data/bridge/tls").exists() and tree.text("data/bridge/energy.db") == "e"


def test_restore_normalises_modes_from_archive(tree):
    """M1: prawa i właściciele z archiwum nie przechodzą na odtworzone pliki."""
    path = tree.root.parent / "kopia" / "m2s-backup-20261217-033000.tar.gz"
    archive(path, BACKUP_FILES)
    with tarfile.open(path) as src:
        members = [(m, src.extractfile(m).read() if m.isfile() else None) for m in src.getmembers()]
    with tarfile.open(path, "w:gz") as dst:
        for member, data in members:
            member.mode, member.uid, member.gid = (0o777 if member.isdir() else 0o666), 4242, 4242
            dst.addfile(member, io.BytesIO(data) if data is not None else None)
    r = tree.run("restore.sh", str(path), "--force")
    assert r.returncode == 0, r.stderr
    assert oct((tree.root / "data/matter/server.json").stat().st_mode & 0o777) == "0o600"
    assert oct((tree.root / "config/supla").stat().st_mode & 0o777) == "0o700"
    assert oct((tree.root / "data").stat().st_mode & 0o777) == "0o755"


def test_factory_reset_validates_dataset(tree):
    (tree.root / "data/otbr/dataset-active.txt").write_text("$(reboot)\n")
    r = tree.run("factory-reset.sh", "--yes", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "set-thread-dataset" not in tree.calls() and "nie zawiera datasetu" in r.stderr


def test_safe_io_helper_isolates_itself(tree):
    """HIGH-1: pomocnik nie zostaje procesem do śledzenia ptrace z terminalem roota: PR_SET_DUMPABLE=0,
    no_new_privs, własna sesja, deskryptory tylko 0-2, a te są potokami albo /dev/null - nawet gdy skrypt
    roota działa w terminalu."""
    import pty

    master, slave = pty.openpty()
    try:
        full_env = {**os.environ, "PATH": f"{tree.bin}:{os.environ['PATH']}", "FAKE_LOG": str(tree.log), "FAKE_PY": sys.executable}
        r = subprocess.run(["bash", "-c", f'DIR="{tree.root}"; cd "$DIR"; . host/lib-safe-io.sh; m2s_io "$DIR" selftest > "$DIR/out.txt"'],
                           env=full_env, stdin=slave, stdout=slave, stderr=slave, timeout=60)
    finally:
        os.close(master)
        os.close(slave)
    assert r.returncode == 0
    out = (tree.root / "out.txt").read_text()
    state = json.loads(out)
    assert (state["dumpable"], state["nnp"], state["session"]) == (0, 1, True)
    assert set(state["fds"]) <= {0, 1, 2, 3, 4}                       # 3 - katalog bazowy, 4 - listowanie /proc/self/fd
    links = state["links"]
    assert all(link.startswith("pipe:") or link == "/dev/null" for link in links), links


@needs_userns
def test_safe_io_helper_refuses_root_it_cannot_drop(tree):
    """HIGH-1: uruchomiony jako root, który nie może zrzucić uprawnień (tu: root przestrzeni nazw bez setgroups),
    pomocnik niczego nie robi."""
    (tree.root / "config/x").write_text("x")
    r = subprocess.run(["unshare", "-r", sys.executable, "-I", "-S", str(tree.root / "host/lib-safe-io.py"),
                        str(tree.root / "config"), "rm", "x"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "odmawiam" in r.stderr and (tree.root / "config/x").exists()


def test_safe_io_hostile_trees_do_not_block_rmtree_or_pack(tree):
    """MEDIUM-1: katalog łącznika z prawami 000 i drzewo 1500 poziomów nie blokują usuwania (reset, odtworzenie)
    ani pakowania (kopia, aktualizacja) - dawny pomocnik padał na obu."""
    locked = tree.root / "config/zamkniety"
    (locked / "w").mkdir(parents=True)
    (locked / "w/plik").write_text("x")
    deep = tree.root / "config/gleboki"
    deep.mkdir()
    fd = os.open(deep, os.O_RDONLY)
    for _ in range(1500):
        os.mkdir("d", dir_fd=fd)
        nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.close(fd)
    (locked / "w").chmod(0)
    locked.chmod(0)
    r = lib(tree, 'm2s_io "$DIR" pack config > /dev/null')
    assert r.returncode == 0 and "SKIPPED 2" in r.stderr, r.stderr       # zamknięty katalog i poziomy ponad limit
    r = lib(tree, "m2s_bridge_rmtree config/zamkniety && m2s_bridge_rmtree config/gleboki")
    assert r.returncode == 0, r.stderr
    assert not locked.exists() and not deep.exists()


ENV_BASE = "INFRA_IF=eth0\nM2S_WEB_PASSWORD=tego-hosta\nCOMPOSE_PROFILES=\n"


@pytest.mark.parametrize("line,enabled", [
    ("", False), ("M2S_HOST_MAINTENANCE=0", False), ("M2S_HOST_MAINTENANCE=yes", False), ("M2S_HOST_MAINTENANCE=", False),
    ("# M2S_HOST_MAINTENANCE=1", False), ("M2S_HOST_MAINTENANCE=1 1", False), ("M2S_HOST_MAINTENANCE=1\nM2S_HOST_MAINTENANCE=0", False),
    ("M2S_HOST_MAINTENANCE=1", True), ('M2S_HOST_MAINTENANCE="1"', True), ("M2S_HOST_MAINTENANCE='1'  # włączone", True),
    ("  M2S_HOST_MAINTENANCE = 1   # komentarz", True), ("export M2S_HOST_MAINTENANCE=1\r", True),
])
def test_maintenance_switch_parsing(tree, line, enabled):
    """Decyzja: zlecenia z panelu tylko przy jawnym 1, odczytanym jak przez docker compose; wszystko inne - wyłączone."""
    tree.write(".env", ENV_BASE + line + "\n")
    r = lib(tree, "m2s_maintenance_enabled")
    assert (r.returncode == 0) == enabled, (line, r.stderr)


def test_maintenance_is_opt_in(tree):
    """Decyzja: bez M2S_HOST_MAINTENANCE=1 jednostka zleceń nie jest instalowana, maintenance.sh odmawia,
    post-update.sh wyłącza jednostkę z wcześniejszej instalacji i mówi o tym; kopie ręczne działają dalej."""
    units = tree.root.parent / "systemd"
    units.mkdir()
    env = {"M2S_SYSTEMD_DIR": str(units)}
    r = tree.run("install-backup-timer.sh", "daily", "14", env=env)          # .env z M2S_HOST_MAINTENANCE=1
    assert r.returncode == 0 and (units / "m2s-maintenance.path").exists()
    tree.write(".env", ENV_BASE)
    r = tree.run("post-update.sh", env=env)
    assert r.returncode == 0, r.stderr
    assert "WYŁĄCZONE" in r.stdout and not (units / "m2s-maintenance.path").exists()
    assert "disable --now m2s-maintenance.path" in tree.calls()
    assert (units / "m2s-backup-manual.path").exists()
    assert tree.text("config/host-units") == "backup=1\nmaintenance=0\nupdate=0\nesp_import=0\nauto_update=1\n"
    request(tree, action="factory", keep_identity="1", keep_thread="1")
    r = tree.run("maintenance.sh")
    assert r.returncode == 1 and "wyłączone" in result(tree)["message"]
    assert tree.text("data/matter/server.json") == "{}"


def test_restore_rolls_back_when_placing_fails(tree):
    """MEDIUM-1: błąd po przeniesieniu dotychczasowego data/ i config/ przywraca je i uruchamia usługi;
    nic nie zostaje w połowie (dawniej: brak data/, usługi zatrzymane)."""
    fake_mv = tree.bin / "mv"
    fake_mv.write_text('#!/bin/bash\ncase "$*" in *drzewo/config*) echo "mv: awaria" >&2; exit 1 ;; esac\nexec /bin/mv "$@"\n')
    fake_mv.chmod(0o755)
    (tree.bin / "docker").write_text(FAKE_DOCKER.replace('esac', '  "compose ps -q --status running") echo abc ;;\nesac'))
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--force")
    assert r.returncode != 0 and "przywracam" in r.stderr
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD and tree.text("config/rules.json") == "[]"
    assert not list(tree.root.glob("pre-restore-*")) and not list(tree.root.glob(".m2s-restore.*"))
    assert tree.calls().rstrip().endswith("docker compose up -d")


def test_restore_does_not_depend_on_hostile_config_tree(tree):
    """MEDIUM-1: config/ z katalogiem bez praw i tysiącem poziomów nie zatrzymuje odtworzenia - dotychczasowy
    config/ trafia do pre-restore-* w całości (rename), bez pakowania i usuwania przez pomocnika."""
    locked = tree.root / "config/zamkniety"
    locked.mkdir()
    (tree.root / "config/twarde").write_text("x")
    locked.chmod(0)
    deep = tree.root / "config/gleboki"
    deep.mkdir()
    fd = os.open(deep, os.O_RDONLY)
    for _ in range(1200):
        os.mkdir("d", dir_fd=fd)
        nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.close(fd)
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    try:
        r = tree.run("restore.sh", str(good), "--force")
        assert r.returncode == 0, r.stderr
        assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
        assert tree.text("config/web-sessions.json") == '{"tego": "hosta"}'   # ustawienie tego hosta przeniesione
        safe = next(tree.root.glob("pre-restore-*"))
        assert (safe / "config/gleboki").is_dir() and (safe / "config/zamkniety").exists()
    finally:
        for path in tree.root.glob("pre-restore-*/config/zamkniety"):
            path.chmod(0o700)
        for path in [*tree.root.glob("pre-restore-*/config/gleboki"), deep]:   # sprzątanie pytest jest rekurencyjne
            subprocess.run(["rm", "-rf", str(path)], check=False)


def test_backup_skips_names_restore_would_reject_and_checks_itself(tree):
    """MEDIUM-2: nazwy ze znakiem nowej linii albo spoza ASCII trafiały do kopii, a odtworzenie odrzucało całą
    kopię - każda kopia była po cichu bezużyteczna. Teraz są pomijane i liczone (panel: kopia niepełna),
    a gotowa kopia przechodzi tę samą kontrolę co przy odtworzeniu."""
    tree.write("config/zły\nplik", "x")
    tree.write("config/zażółć.json", "{}")
    r = tree.run("backup.sh")
    assert r.returncode == 0, r.stderr
    assert "KOPIA NIEPEŁNA - pominięto 2" in r.stderr
    out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    check = lib(tree, f'. host/lib-archive.sh; m2s_check_archive "{out}"')
    assert check.returncode == 0, check.stderr
    assert tree.text("config/backup-status") == f"{out.name} 2\n"
    r = tree.run("restore.sh", str(out), "--force")
    assert r.returncode == 0, r.stderr


def test_backup_self_check_rejects_unrestorable_archive(tree):
    """MEDIUM-2: kopia, której nie przyjęłoby odtworzenie (tu: plik w data/otbr pakowany przez roota z nazwą
    spoza ASCII), jest błędem w chwili tworzenia, nie w dniu awarii."""
    (tree.root / "data/otbr/zażółć").write_text("x")
    r = tree.run("backup.sh")
    assert r.returncode == 1 and "nie przeszłaby kontroli" in r.stderr
    assert not list((tree.root / "backups").glob("m2s-backup-*.tar.gz"))


def _deep_dirs(base: Path, levels: int, length: int = 250) -> None:
    fd = os.open(base, os.O_RDONLY)
    for i in range(levels):
        name = chr(ord("a") + i % 26) * length
        os.mkdir(name, dir_fd=fd)
        nxt = os.open(name, os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.close(os.open("plik", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd))
    os.close(fd)


def test_backup_skips_paths_too_long_to_restore(tree):
    """R4 M2: łącznik zakłada głęboko zagnieżdżone katalogi o nazwach po 250 znaków - pakowanie i samokontrola
    przechodziły, a GNU tar przy odtworzeniu odmawiał („File name too long”): każda kopia była bezużyteczna.
    Teraz ścieżki ponad 1024 bajty są pomijane (kopia niepełna), a kopia daje się odtworzyć."""
    deep = tree.root / "config/gleboki"
    deep.mkdir()
    _deep_dirs(deep, 20)
    try:
        r = tree.run("backup.sh")
        assert r.returncode == 0, r.stderr
        assert "KOPIA NIEPEŁNA" in r.stderr
        out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
        names = subprocess.run(["tar", "-tzf", str(out)], capture_output=True, text=True, check=True).stdout.split("\n")
        assert max(len(n.rstrip("/")) for n in names) <= 1024
        r = tree.run("restore.sh", str(out), "--force")
        assert r.returncode == 0, r.stderr
    finally:
        for path in [deep, *tree.root.glob("pre-restore-*/config/gleboki"), tree.root / "config/gleboki"]:
            subprocess.run(["rm", "-rf", str(path)], check=False)


def test_archive_check_long_listing_has_no_broken_pipe(tree):
    """Lista nazw dłuższa niż bufor potoku: `printf | grep -q` przy pipefail odrzucał poprawną kopię."""
    infos = [tarfile.TarInfo(f"config/dlugi/{i:05d}-{'x' * 100}") for i in range(3000)]
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES, infos)
    r = lib(tree, f'. host/lib-archive.sh; m2s_check_archive "{good}" && m2s_archive_has "{good}" data/supla/guid_auth.yaml')
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("name", ["config/" + "a/" * 600 + "x", "config/" + "b" * 256])
def test_archive_check_rejects_too_long_paths(tree, name):
    """R4 M2: ta sama granica w kontroli archiwum (odtworzenie i samokontrola kopii)."""
    info = tarfile.TarInfo(name)
    bad = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES, [info])
    r = lib(tree, f'. host/lib-archive.sh; m2s_check_archive "{bad}"')
    assert r.returncode == 1 and "za długa ścieżka" in r.stderr, r.stderr


def test_backup_drops_special_mode_bits_set_by_bridge(tree):
    """R4 L1: plik albo katalog łącznika z bitem setgid albo sticky - kontrola archiwum odrzucała całą kopię
    (każdą kolejną też). Pakowanie zostawia tylko prawa 0777."""
    (tree.root / "config/lepki").mkdir()
    (tree.root / "config/lepki").chmod(0o1777)
    (tree.root / "config/s.json").write_text("{}")
    (tree.root / "config/s.json").chmod(0o4755)
    r = tree.run("backup.sh")
    assert r.returncode == 0, r.stderr
    out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    with tarfile.open(out) as tar:
        modes = {m.name: m.mode for m in tar.getmembers()}
    assert modes["config/lepki"] == 0o777 and modes["config/s.json"] == 0o755


def test_pack_limits_stay_below_restore_limits():
    """R4 L1: limity pakowania poniżej limitów odtworzenia - przekroczenie daje kopię niepełną, nie kopię odrzuconą."""
    src = (REPO / "host/lib-safe-io.py").read_text()
    ns: dict = {}
    for line in src.splitlines():
        if line.startswith(("PACK_MAX_MEMBERS", "PACK_MAX_BYTES", "PACK_MAX_PATH")):
            exec(line.split("#")[0], ns)
    lib_archive = (REPO / "host/lib-archive.sh").read_text()
    assert ns["PACK_MAX_MEMBERS"] < 200000 and "MAX_MEMBERS:-200000" in lib_archive
    assert ns["PACK_MAX_BYTES"] < 4294967296 and "MAX_TOTAL:-4294967296" in lib_archive
    assert ns["PACK_MAX_PATH"] <= 1024 and "M2S_ARCHIVE_MAX_PATH=1024" in lib_archive


def test_manual_backup_rate_limited_by_host(tree):
    """LOW: zlecenia kopii ręcznej z panelu (łącznik) nie uruchamiają kopii roota częściej niż co 10 minut."""
    env = {"M2S_BACKUP_KIND": "manual"}
    assert tree.run("backup.sh", env=env).returncode == 0
    r = tree.run("backup.sh", env=env)
    assert r.returncode == 1 and "raz na 10 minut" in r.stderr
    assert len(list((tree.root / "backups").glob("m2s-manual-*.tar.gz"))) == 1


@pytest.mark.skipif(shutil.which("git") is None, reason="potrzebny git")
def test_update_git_checkout_never_writes_into_config(tree):
    """MEDIUM-4/HIGH-2: git jako root nie zapisuje ani nie usuwa plików w config/ (katalog łącznika), także przy
    przejściu na starsze wydanie, które miało tam pliki z repozytorium; zmiany łącznika w config/ nie blokują
    aktualizacji, a haki i fsmonitor z konfiguracji repozytorium nie są uruchamiane."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    git = lambda *a: subprocess.run(["git", "-C", str(tree.root), *a], env=env, check=True, capture_output=True, text=True)  # noqa: E731
    git("init", "-q")
    tree.write("docker-compose.yml", "services: {}\n")
    git("add", "docker-compose.yml", "config/rules.json")
    git("commit", "-qm", "stara")
    git("tag", "v1")
    git("rm", "-q", "--cached", "config/rules.json")
    git("commit", "-qm", "nowa")
    git("tag", "v2")
    victim = tree.root.parent / "ofiara"
    victim.write_text("NIETKNIĘTE\n")
    (tree.root / "config/rules.json").unlink()
    (tree.root / "config/rules.json").symlink_to(victim)               # łącznik podmienia plik na dowiązanie
    marker = tree.root.parent / "hak-uruchomiony"
    tree.write(".git/hooks/post-checkout", f"#!/bin/sh\ntouch {marker}\n").chmod(0o755)
    funcs = subprocess.run(["sed", "-n", "/^g() {/,/^}/p;/^g_checkout() {/,/^}/p", str(tree.root / "host/update.sh")],
                           capture_output=True, text=True, check=True).stdout
    script = funcs + ('\ng status --porcelain --untracked-files=no -- . ":(exclude)config"; echo "STATUS-KONIEC"'
                      '\ng_checkout v1 && g_checkout v2 && echo OK')
    r = subprocess.run(["bash", "-c", f'set -euo pipefail; DIR="{tree.root}"\n{script}'], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("STATUS-KONIEC") and r.stdout.rstrip().endswith("OK"), r.stdout + r.stderr
    assert (tree.root / "config/rules.json").is_symlink() and victim.read_text() == "NIETKNIĘTE\n"
    assert tree.text("config/devices.yaml") and not marker.exists()
    assert not list(tree.root.glob(".m2s-config-aside.*"))


# --- przejście z wersji 0.5.x i świeża instalacja (sprawdzone też w kontenerze z systemd i Dockerem) ---


def run_in_terminal(tree: Tree, script: str, *args: str, answer: str = "tak\n") -> tuple[int, str]:
    """Skrypt z terminalem na standardowym wejściu (restore.sh --with-env pyta), z gotową odpowiedzią."""
    import pty

    master, slave = pty.openpty()
    os.write(master, answer.encode())
    full_env = {**os.environ, "PATH": f"{tree.bin}:{os.environ['PATH']}", "FAKE_LOG": str(tree.log),
                "FAKE_PY": sys.executable, "FAKE_ROOT": str(tree.root), "FAKE_DATASET": DATASET}
    full_env.pop("COMPOSE_PROFILES", None)
    try:
        r = subprocess.run(["bash", str(tree.root / "host" / script), *args], env=full_env, stdin=slave,
                           capture_output=True, text=True, timeout=120)
    finally:
        os.close(master)
        os.close(slave)
    return r.returncode, r.stdout + r.stderr


def test_restore_with_env_on_fresh_clone_without_env(tree):
    """Przeniesienie instalacji 0.5.x: w nowym klonie nie ma jeszcze .env ani data/ - restore.sh --with-env
    zakłada .env z dozwolonych kluczy kopii (wcześniej sed na brakującym pliku kończył skrypt bez słowa)."""
    for name in (".env", "data", "config"):
        path = tree.root / name
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    old_env = ("INFRA_IF=end0\nM2S_WEB_PASSWORD=z-kopii\nRCP_DEVICE=/dev/thread-rcp\nM2S_VERSION=0.5.1\n"
               "M2S_HOST_MAINTENANCE=1\nMATTER_VENDOR_ID=4939\nMATTER_FABRIC_ID=2\nM2S_CHANNEL_DELETION=off\n")
    path = archive(tree.root.parent / "m2s-migracja.tar.gz", {**BACKUP_FILES, ".env": old_env})
    code, out = run_in_terminal(tree, "restore.sh", str(path), "--with-env")
    assert code == 0, out
    env = tree.text(".env")
    assert "INFRA_IF=end0" in env and "M2S_WEB_PASSWORD=z-kopii" in env and "RCP_DEVICE=/dev/thread-rcp" in env
    # kontroler przeniesiony z bramki ESP: bez tych wartości założyłby nowy, pusty fabric
    assert "MATTER_VENDOR_ID=4939" in env and "MATTER_FABRIC_ID=2" in env and "M2S_CHANNEL_DELETION=off" in env
    # wersję obrazów wyznaczają pliki projektu tego hosta, zlecenia z panelu włącza się na każdym hoście osobno
    assert "M2S_VERSION" not in env and "M2S_HOST_MAINTENANCE" not in env
    assert oct((tree.root / ".env").stat().st_mode & 0o777) == "0o600"
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE


def test_post_update_after_old_update_script(tree):
    """Aktualizacja skryptem z 0.5.x nie uruchamia post-update.sh: uruchomiony potem ręcznie dopisuje profil
    dongla (inaczej otbr nie wstanie przy następnym `docker compose up`) i oddaje łącznikowi data/bridge
    założony przez Dockera jako root."""
    tree.write(".env", "INFRA_IF=eth0\nM2S_WEB_PASSWORD=x\n")
    (tree.root / ".env").chmod(0o600)
    shutil.rmtree(tree.root / "data/bridge")
    (tree.root / "data/bridge").mkdir()
    units = tree.root.parent / "systemd"
    units.mkdir()
    r = tree.run("post-update.sh", env={"M2S_SYSTEMD_DIR": str(units)})
    assert r.returncode == 0, r.stderr
    assert "COMPOSE_PROFILES=usb-thread" in tree.text(".env")       # data/otbr z datasetem = dongle
    if os.getuid() != 1000:                                           # w CI testy nie działają jako uid 1000
        assert "chown -R -h 1000:1000 -- data/bridge" in tree.calls()


def test_layout_refusal_gives_migration_in_safe_order(tree):
    """Komunikat odmowy prowadzi przez przeniesienie: najpierw zatrzymanie także otbr z profilu, kopia danych,
    nowy klon, odtworzenie danych, dopiero potem install.sh (nie tworzy nowej sieci Thread ani pustego fabricu)."""
    (tree.root / "host/maintenance.sh").chmod(0o775)
    r = tree.run("backup.sh")
    assert r.returncode == 1 and "nie jest bezpieczny" in r.stderr
    lines = r.stderr.splitlines()
    pos = {key: next(i for i, line in enumerate(lines) if key in line)
           for key in ("--profile usb-thread down", "tar -C", "git clone", "restore.sh /root/m2s-migracja.tar.gz --with-env",
                       "install.sh")}
    assert pos["--profile usb-thread down"] < pos["tar -C"] < pos["git clone"] < pos["restore.sh /root/m2s-migracja.tar.gz --with-env"] < pos["install.sh"]
    assert "0.5.x" in r.stderr and "--force" not in r.stderr


def test_chown_bridge_reports_missing_path(tree):
    """Świeży klon nie ma config/ (katalog łącznika poza repozytorium): brakująca ścieżka to komunikat,
    a nie ciche zakończenie skryptu przez set -e (tak kończył się install.sh na czystym systemie)."""
    r = lib(tree, "set -e; m2s_chown_bridge data/supla brak; echo DALEJ")
    assert r.returncode == 1 and "brak brak" in r.stderr and "DALEJ" not in r.stdout
    install = (REPO / "host/install.sh").read_text()
    mkdir = next(i for i, line in enumerate(install.splitlines()) if line.startswith("mkdir -p data/otbr"))
    chown = next(i for i, line in enumerate(install.splitlines()) if line.startswith("m2s_chown_bridge"))
    assert mkdir < chown and " config" in install.splitlines()[mkdir]


def test_compose_otbr_rest_and_web_only_on_loopback():
    """R4 L3: REST i WWW border routera (bez hasła) jawnie tylko na pętli zwrotnej, nie z domyślnych obrazu."""
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())
    env = compose["services"]["otbr"]["environment"]
    assert env["OT_REST_LISTEN_ADDR"] == "127.0.0.1" and env["OT_WEB_LISTEN_ADDR"] == "127.0.0.1"


def test_only_zigbee_addons_enable_cloud_pairing():
    for path in REPO.glob("docker-compose*.yml"):
        services = yaml.safe_load(path.read_text())["services"]
        flag = services.get("supla", {}).get("environment", {}).get("M2S_ZIGBEE_PAIRING")
        assert flag == ("1" if path.name.startswith("docker-compose.zigbee-") else None), path


@pytest.mark.parametrize("addon", ["docker-compose.zigbee-esp.yml", "docker-compose.zigbee-box.yml"])
def test_compose_zigbee_helpers_without_kernel_privileges(addon):
    """R4 L13: kontenery pomocnicze dodatków Zigbee (obraz łącznika, uid 1000) bez uprawnień jądra, jak łącznik.
    Port szeregowy otwierają przez grupę dialout i wpis `devices` (sprawdzone: uid 1000 z cap_drop ALL)."""
    compose = yaml.safe_load((REPO / addon).read_text())
    for name, service in compose["services"].items():
        if name in ("bridge", "ziggurat"):
            continue
        if name == "supla":
            # Dodatek ustawia tylko flagę. Uprawnienia kontenera pochodzą z bazy.
            base = yaml.safe_load((REPO / "docker-compose.yml").read_text())
            service = {**base["services"]["supla"], **service}
        assert service.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in service.get("security_opt", []), name
        if service.get("devices"):
            assert "dialout" in service.get("group_add", []), name


# --- aktualizacja z panelu (panel-update.sh, update.sh --expect) --------------------------------------

# Atrapa host/update.sh dla panel-update.sh: zapisuje argumenty, wypisuje FAKE_UPDATE_OUT, kończy kodem FAKE_UPDATE_RC.
# FAKE_UPDATE_CLOBBER=1 - jak prawdziwa aktualizacja podmienia pliki projektu, także panel-update.sh i pomocnika.
FAKE_UPDATE = """#!/bin/bash
echo "update.sh $*" >> "$FAKE_LOG"
printf '%b' "${FAKE_UPDATE_OUT:-}"
[ -z "${FAKE_UPDATE_SLEEP:-}" ] || sleep "$FAKE_UPDATE_SLEEP"
printf '%b' "${FAKE_UPDATE_OUT2:-}"
if [ "${FAKE_UPDATE_CLOBBER:-}" = 1 ]; then
  d="$(cd "$(dirname "$0")" && pwd)"
  printf '#!/bin/bash\necho ZEPSUTE; exit 99\n' > "$d/panel-update.sh"
  printf 'raise SystemExit(99)\n' > "$d/lib-safe-io.py"
fi
exit "${FAKE_UPDATE_RC:-0}"
"""

UPDATE_OK = ("== 1/6 Wersje\nZainstalowana:      0.6.0\nDocelowa:           0.7.0\n== 3/6 Kopia zapasowa do /x/backups-update\n"
             "Kopia stanu: /x/backups-update/m2s-backup-20261218-101010.tar.gz\n== 6/6 Sprawdzenie\nAktualizacja zakończona.\n")


def panel_tree(tree: Tree, enabled: bool = True) -> Tree:
    (tree.root / "host/update.sh").write_text(FAKE_UPDATE)
    env = tree.text(".env") + "M2S_VERSION=0.6.0\n"
    if enabled:
        env += "M2S_PANEL_UPDATE=1\n"
    tree.write(".env", env)
    return tree


def update_request(tree: Tree, *lines: str, target: str = "0.7.0", requested: int | None = None) -> None:
    body = lines or ("action=update", f"target={target}", f"requested={int(time.time()) if requested is None else requested}")
    tree.write("config/update-request", "\n".join(body) + "\n")


def update_status(tree: Tree) -> dict:
    return json.loads(tree.text("config/update-status.json"))


def run_panel_update(tree: Tree, *args: str, **env: str) -> subprocess.CompletedProcess:
    return tree.run("panel-update.sh", *args, env={"FAKE_UPDATE_OUT": UPDATE_OK, **env})


def test_panel_update_runs_update_with_expect_only(tree):
    """Zlecenie z panelu = update.sh --yes --expect=<wersja z panelu>, nic więcej; wynik i historia dla panelu."""
    panel_tree(tree)
    update_request(tree)
    r = run_panel_update(tree)
    assert r.returncode == 0, r.stdout + r.stderr
    assert [line for line in tree.calls().splitlines() if line.startswith("update.sh")] == ["update.sh --yes --expect=0.7.0"]
    status = update_status(tree)
    last = status["last"]
    assert last["state"] == "ok" and last["from"] == "0.6.0" and last["to"] == "0.7.0"
    assert last["backup"] == "m2s-backup-20261218-101010.tar.gz" and last["finished"] >= last["started"] > 0
    assert len(status["history"]) == 1 and status["refused"] is None
    assert not (tree.root / "config/update-request").exists()
    assert "Aktualizacja zakończona" in tree.text("config/update.log") and "Aktualizacja zakończona" in tree.text("logs/panel-update.log")
    assert oct((tree.root / "logs").stat().st_mode & 0o777) == "0o700"
    assert not list(tree.root.glob(".m2s-panel-update.*"))            # kopia robocza skryptu sprzątnięta
    assert "lib-safe-io.py config write update-status.json 644" in tree.calls()   # zapis w config/ przez pomocnika


def test_panel_update_rate_limited_by_host(tree):
    """Druga próba w ciągu 15 minut (także po nieudanej) - odrzucona przez hosta; wynik poprzedniej zostaje."""
    panel_tree(tree)
    update_request(tree)
    assert run_panel_update(tree, FAKE_UPDATE_RC="1").returncode == 1
    update_request(tree)
    r = run_panel_update(tree)
    assert r.returncode == 1
    assert tree.calls().count("update.sh --yes") == 1
    status = update_status(tree)
    assert "raz na 15 minut" in status["refused"]["message"] and status["last"]["state"] == "error"
    assert len(status["history"]) == 1


def test_panel_update_disabled_by_default(tree):
    panel_tree(tree, enabled=False)
    update_request(tree)
    r = run_panel_update(tree)
    assert r.returncode == 1 and "update.sh" not in tree.calls()
    assert "M2S_PANEL_UPDATE=1" in update_status(tree)["refused"]["message"]
    assert not (tree.root / "config/update-request").exists()


@pytest.mark.parametrize("lines", [
    ("action=update", "target=0.7.0;reboot", "requested=NOW"),
    ("action=update", "target=../../x", "requested=NOW"),
    ("action=update", "target=v0.7.0", "requested=NOW"),
    ("action=update", "requested=NOW"),
    ("action=restore", "target=0.7.0", "requested=NOW"),
    ("action=update", "target=0.7.0", "requested=NOW", "url=https://example.invalid/x.git"),
    ("action=update", "target=0.7.0", "requested=NOW", "target=0.8.0"),
    ("action=update", "target=0.7.0", "requested=NOW", "$(touch /tmp/m2s-przejete)"),
    ("action=update", "target=0.7.0", "requested=1"),                     # przeterminowane
    ("action=update", "target=0.7.0", "requested=FUTURE"),                # z przyszłości
])
def test_panel_update_rejects_bad_requests(tree, lines):
    panel_tree(tree)
    now = int(time.time())
    update_request(tree, *(line.replace("NOW", str(now)).replace("FUTURE", str(now + 7200)) for line in lines))
    r = run_panel_update(tree)
    assert r.returncode == 1 and "update.sh" not in tree.calls(), r.stdout + r.stderr
    assert update_status(tree)["refused"]["message"]
    assert not (tree.root / "logs/panel-update.last").exists()          # odrzucenie nie zużywa limitu prób
    assert not Path("/tmp/m2s-przejete").exists()


def test_panel_update_rolled_back_and_error_reasons(tree):
    panel_tree(tree)
    update_request(tree)
    out = ("== 1/6 Wersje\nZainstalowana:      0.6.0\n== 6/6 Sprawdzenie\nUsługa bridge zgłasza wersję „0.6.0” zamiast „0.7.0”.\n\n"
           "== Aktualizacja nie powiodła się - przywracam poprzedni stan\nKopia stanu sprzed aktualizacji:  /x/m2s-backup-20261218-101010.tar.gz\n")
    r = run_panel_update(tree, FAKE_UPDATE_OUT=out, FAKE_UPDATE_RC="1")
    assert r.returncode == 1
    last = update_status(tree)["last"]
    assert last["state"] == "rolled_back" and "zgłasza wersję" in last["message"] and "przywrócono wersję 0.6.0" in last["message"]
    assert last["backup"] == "m2s-backup-20261218-101010.tar.gz"
    (tree.root / "logs/panel-update.last").unlink()
    update_request(tree)
    out = 'Zainstalowana:      0.6.0\nBŁĄD: najnowsze wydanie to 0.7.1, a panel zlecił 0.7.0 - "odśwież" \\ panel\x1b[31m\n'
    r = run_panel_update(tree, FAKE_UPDATE_OUT=out, FAKE_UPDATE_RC="1")
    status = update_status(tree)                                          # poprawny JSON mimo cudzysłowów i ESC
    assert status["last"]["state"] == "error" and "najnowsze wydanie to 0.7.1" in status["last"]["message"]
    assert "\x1b" not in status["last"]["message"] and "nic nie zostało zmienione" in status["last"]["message"]
    assert [e["state"] for e in status["history"]] == ["error", "rolled_back"]


def test_panel_update_long_message_stays_valid_json(tree):
    panel_tree(tree)
    update_request(tree)
    out = "BŁĄD: " + 'ż"\\' * 400 + "\n"
    run_panel_update(tree, FAKE_UPDATE_OUT=out, FAKE_UPDATE_RC="1")
    assert len(update_status(tree)["last"]["message"]) <= 400


def test_panel_update_works_from_staged_copy(tree):
    """Aktualizacja podmienia host/panel-update.sh i host/lib-safe-io.py - skrypt działa z kopii i kończy pracę."""
    panel_tree(tree)
    update_request(tree)
    r = run_panel_update(tree, FAKE_UPDATE_CLOBBER="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert update_status(tree)["last"]["state"] == "ok"
    assert "ZEPSUTE" not in r.stdout + r.stderr


def test_panel_update_progress_visible_while_running(tree):
    panel_tree(tree)
    update_request(tree)
    env = {**os.environ, "PATH": f"{tree.bin}:{os.environ['PATH']}", "FAKE_LOG": str(tree.log), "FAKE_PY": sys.executable,
           "FAKE_UPDATE_OUT": "== 1/6 Wersje\n== 3/6 Kopia zapasowa do /x\n", "FAKE_UPDATE_SLEEP": "5",
           "FAKE_UPDATE_OUT2": "== 6/6 Sprawdzenie\n"}
    proc = subprocess.Popen(["bash", str(tree.root / "host/panel-update.sh")], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        seen = None
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                last = update_status(tree)["last"]
            except (OSError, ValueError):
                last = None
            if last and last["state"] == "running" and last["phase"].startswith("3/6"):
                seen = last
                break
            time.sleep(0.3)
        assert seen and seen["to"] == "0.7.0" and seen["finished"] is None
    finally:
        proc.wait(timeout=60)
    assert update_status(tree)["last"]["state"] == "ok"


def test_panel_update_refused_while_host_busy(tree):
    """Blokada wspólna z kopią, odtworzeniem i stanem początkowym: zajęta - odmowa bez zużycia limitu prób."""
    import fcntl

    panel_tree(tree)
    (tree.root / "logs").mkdir(mode=0o700, exist_ok=True)
    update_request(tree)
    with open(tree.root / "logs/host.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        r = run_panel_update(tree)
        assert r.returncode == 1 and "update.sh" not in tree.calls()
        assert "inna praca" in update_status(tree)["refused"]["message"]
        r = tree.run("restore.sh", str(archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)), "--force")
        assert r.returncode == 1 and "inna praca" in r.stderr
        r = tree.run("backup.sh", env={"M2S_LOCK_WAIT": "1"})
        assert r.returncode == 1 and "inna praca" in r.stderr
    assert not (tree.root / "logs/panel-update.last").exists()
    update_request(tree)
    assert run_panel_update(tree).returncode == 0


def test_panel_update_finish_marks_interrupted_attempt(tree):
    panel_tree(tree)
    (tree.root / "logs").mkdir(mode=0o700, exist_ok=True)
    started = int(time.time()) - 100
    tree.write("logs/panel-update.state", f"P_STATE=running\nP_FROM=0.6.0\nP_TO=0.7.0\nP_STARTED={started}\nP_REQUESTED={started}\n"
                                          "P_EVIL=$(touch /tmp/m2s-przejete)\n")
    update_request(tree)
    r = run_panel_update(tree, "--finish", SERVICE_RESULT="timeout")
    assert r.returncode == 0, r.stderr
    last = update_status(tree)["last"]
    assert last["state"] == "error" and "przerwane" in last["message"] and "timeout" in last["message"]
    assert last["started"] == started and last["to"] == "0.7.0"
    assert not (tree.root / "config/update-request").exists() and not (tree.root / "logs/panel-update.state").exists()
    assert not Path("/tmp/m2s-przejete").exists()
    # bez próby w toku --finish niczego nie dopisuje
    r = run_panel_update(tree, "--finish", SERVICE_RESULT="success")
    assert r.returncode == 0 and len(update_status(tree)["history"]) == 1


def test_panel_update_does_not_follow_symlinks_in_config(tree, private):
    panel_tree(tree)
    target = victim(private, "status.json")
    (tree.root / "config/update-status.json").symlink_to(target)
    (tree.root / "config/update.log").symlink_to(victim(private, "log"))
    update_request(tree)
    r = run_panel_update(tree)
    assert r.returncode == 0, r.stderr
    assert target.read_text() == "PLIK ROOTA\n" and (private / "log").read_text() == "PLIK ROOTA\n"
    assert not (tree.root / "config/update-status.json").is_symlink() and update_status(tree)["last"]["state"] == "ok"
    # zlecenie podłożone jako dowiązanie nie jest czytane ani wykonywane
    request = victim(private, "zlecenie", "action=update\ntarget=0.7.0\nrequested=%d\n" % int(time.time()))
    (tree.root / "logs/panel-update.last").unlink()
    (tree.root / "config/update-request").symlink_to(request)
    r = run_panel_update(tree)
    assert tree.calls().count("update.sh --yes") == 1


def test_install_units_for_panel_update(tree):
    """m2s-update.path tylko przy M2S_PANEL_UPDATE=1, niezależnie od M2S_HOST_MAINTENANCE; host-units dla panelu."""
    units = tree.root.parent / "systemd"
    units.mkdir()
    env = {"M2S_SYSTEMD_DIR": str(units)}
    tree.write(".env", ENV_BASE + "M2S_PANEL_UPDATE=1\n")
    r = tree.run("install-backup-timer.sh", "daily", "14", env=env)
    assert r.returncode == 0, r.stderr
    service = (units / "m2s-update.service").read_text()
    assert "ExecStart=" + str(tree.root / "host/panel-update.sh") in service and "panel-update.sh --finish" in service
    assert "KillMode=mixed" in service and "StartLimitIntervalSec=0" in service
    assert "PathExists=" + str(tree.root / "config/update-request") in (units / "m2s-update.path").read_text()
    assert not (units / "m2s-maintenance.path").exists()
    assert tree.text("config/host-units") == "backup=1\nmaintenance=0\nupdate=1\nesp_import=0\nauto_update=1\n"
    assert "enable --now m2s-update.path" in tree.calls()
    tree.write(".env", ENV_BASE)                                          # wyłączenie: jednostki znikają
    r = tree.run("post-update.sh", env=env)
    assert r.returncode == 0, r.stderr
    assert not (units / "m2s-update.path").exists() and not (units / "m2s-update.service").exists()
    assert tree.text("config/host-units") == "backup=1\nmaintenance=0\nupdate=0\nesp_import=0\nauto_update=1\n"
    assert "Aktualizacja z panelu: wyłączona" in r.stdout


@pytest.mark.parametrize("line,enabled", [
    ("M2S_PANEL_UPDATE=1", True), ('M2S_PANEL_UPDATE="1"  # tak', True), ("M2S_PANEL_UPDATE=0", False),
    ("M2S_PANEL_UPDATE=yes", False), ("#M2S_PANEL_UPDATE=1", False), ("M2S_HOST_MAINTENANCE=1", False), ("", False),
])
def test_panel_update_switch_parsing(tree, line, enabled):
    tree.write(".env", ENV_BASE + line + "\n")
    assert (lib(tree, "m2s_panel_update_enabled").returncode == 0) == enabled


# Atrapy dla update.sh --expect: kontener łącznika zgłasza FAKE_CURRENT, API GitHuba - FAKE_LATEST.
FAKE_DOCKER_UPDATE = """#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "compose ps -a -q bridge"|"compose ps -a -q supla") echo kontener ;;
  "exec kontener printenv M2S_BUILD_VERSION") echo "$FAKE_CURRENT" ;;
esac
exit 0
"""
FAKE_CURL = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
case "$*" in
  *api.github.com*) printf '{"tag_name": "v%s", "html_url": "https://github.com/x"}' "$FAKE_LATEST" ;;
  *) exit 22 ;;
esac
"""


def expect_tree(tree: Tree) -> Tree:
    shutil.copyfile(REPO / "host/update.sh", tree.root / "host/update.sh")
    (tree.bin / "docker").write_text(FAKE_DOCKER_UPDATE)
    (tree.bin / "curl").write_text(FAKE_CURL)
    (tree.bin / "curl").chmod(0o755)
    tree.write("docker-compose.yml", "services: {}\n")
    return tree


@pytest.mark.parametrize(("current", "latest", "expect", "message"), [
    ("0.6.0", "0.7.1", "0.7.0", "najnowsze wydanie to 0.7.1, a panel zlecił 0.7.0"),
    ("edge", "0.7.0", "0.7.0", "nie jest wydaniem"),
    ("nieznana", "0.7.0", "0.7.0", "nie jest wydaniem"),
    ("0.7.0", "0.7.0", "0.7.0", "nie jest nowsza"),
    ("0.8.0", "0.7.0", "0.7.0", "nie jest nowsza"),
])
def test_update_expect_refuses_anything_but_newer_latest(tree, current, latest, expect, message):
    """update.sh --expect (zlecenie z panelu): tylko najnowsze wydanie i tylko w górę; inaczej błąd bez zmian."""
    expect_tree(tree)
    r = tree.run("update.sh", "--yes", f"--expect={expect}", env={"FAKE_CURRENT": current, "FAKE_LATEST": latest})
    assert r.returncode == 1 and message in r.stderr, r.stdout + r.stderr
    calls = tree.calls()
    assert "compose pull" not in calls and "compose up" not in calls and "backup" not in calls
    assert tree.text(".env").count("M2S_VERSION") == 0


@pytest.mark.parametrize("args", [("--expect=0.7.0", "0.7.0"), ("--expect=0.7.0", "--without-backup"),
                                  ("--expect=0.7.0", "--skip-backup"), ("--skip-backup", "--without-backup"),
                                  ("--expect=0.7.0", "--check"), ("--expect=v0.7.0",), ("--expect=0.7.0;id",)])
def test_update_expect_takes_no_other_target_or_options(tree, args):
    expect_tree(tree)
    r = tree.run("update.sh", "--yes", *args, env={"FAKE_CURRENT": "0.6.0", "FAKE_LATEST": "0.7.0"})
    assert r.returncode == 1 and "docker" not in tree.calls() and "curl" not in tree.calls()


@pytest.mark.skipif(shutil.which("git") is None, reason="potrzebny git")
def test_update_expect_fetches_tags_only_from_official_repository(tree):
    """W repozytorium git zlecenie z panelu pobiera tagi z adresu wpisanego w skrypt, nie z remote w .git/config."""
    expect_tree(tree)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    git = lambda *a: subprocess.run(["git", "-C", str(tree.root), *a], env=env, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    git("remote", "add", "origin", "https://example.invalid/obcy.git")
    git("add", "docker-compose.yml")
    git("commit", "-qm", "x")
    fake_git = tree.bin / "git"
    fake_git.write_text('#!/bin/bash\ncase " $* " in *" fetch "*) echo "git $*" >> "$FAKE_LOG"; exit 1 ;; esac\nexec /usr/bin/git "$@"\n')
    fake_git.chmod(0o755)
    r = tree.run("update.sh", "--yes", "--expect=0.7.0", env={"FAKE_CURRENT": "0.6.0", "FAKE_LATEST": "0.7.0"})
    assert r.returncode == 1 and "git fetch z https://github.com/enclude/matter2supla-linux-device.git" in r.stderr
    fetch = next(line for line in tree.calls().splitlines() if line.startswith("git ") and " fetch " in f" {line} ")
    assert "https://github.com/enclude/matter2supla-linux-device.git" in fetch and "example.invalid" not in fetch
    assert "compose up" not in tree.calls()


def prepare_update_progress(tree):
    """Pełna ścieżka z atrapami Git i Dockera, ale prawdziwym pakowaniem oraz kontrolą kopii."""
    expect_tree(tree)
    (tree.root / ".git").mkdir()
    for name in ("git", "sleep"):
        fake = tree.bin / name
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
    (tree.bin / "docker").write_text(FAKE_DOCKER_UPDATE.replace(
        'echo "$FAKE_CURRENT"', 'if grep -q "^M2S_VERSION=0.7.1" .env; then echo 0.7.1; else echo 0.7.0; fi'
    ).replace('case "$*" in', 'case "$*" in\n  "inspect -f "*State.Status*) echo "running start 0" ;;'))


@pytest.mark.parametrize("mode", ["git", "tar"])
@pytest.mark.parametrize("fail_verify", [False, True])
def test_skip_backup_preserves_rollback(tree, mode, fail_verify):
    prepare_update_progress(tree)
    before = tree.text(".env")
    compose = tree.text("docker-compose.yml")
    if mode == "tar":
        (tree.root / ".git").rmdir()
        archive(tree.root.parent / "source.tar.gz", {"project/docker-compose.yml": "# nowa wersja\n"})
        (tree.bin / "curl").write_text(
            '#!/bin/sh\nwhile [ "$#" -gt 1 ] && [ "$1" != -o ]; do shift; done\n'
            'cp "$FAKE_ROOT/../source.tar.gz" "$2"\n'
        )
    else:
        (tree.bin / "git").write_text(
            '#!/bin/sh\necho "git $*" >> "$FAKE_LOG"\ncase "$*" in *symbolic-ref*) echo main ;; esac\n'
        )
    tree.write("host/backup.sh", "#!/bin/bash\nexit 99\n")
    if fail_verify:
        (tree.bin / "docker").write_text((tree.bin / "docker").read_text().replace("running start", "stopped start"))
    result = tree.run("update.sh", "--yes", "--skip-backup", "0.7.1", env={"M2S_UPDATE_WAIT": "0"})
    assert "Pomijam kopię zapasową" in result.stdout and "UWAGA" in result.stderr
    assert not (tree.root / "backups-update").exists()
    assert "compose stop" not in tree.calls()
    if fail_verify:
        assert result.returncode != 0 and "przywracam poprzedni stan" in result.stderr
        assert tree.text(".env") == before and "100% całości" not in result.stdout
        assert tree.text("docker-compose.yml") == compose
        if mode == "git":
            assert re.search(r"checkout .*main", tree.calls())
    else:
        assert result.returncode == 0 and "100% całości" in result.stdout, result.stdout + result.stderr
        if mode == "tar":
            assert tree.text("docker-compose.yml") == "# nowa wersja\n"


def test_without_backup_still_attempts_state_backup(tree):
    prepare_update_progress(tree)
    tree.write("host/backup.sh", '#!/bin/sh\necho attempted >> "$FAKE_LOG"\nexit 1\n')
    result = tree.run("update.sh", "--yes", "--without-backup", "0.7.1", env={"M2S_UPDATE_WAIT": "0"})
    assert result.returncode == 0 and "attempted" in tree.calls()
    assert "BEZ KOPII STANU" in result.stderr
    assert list((tree.root / "backups-update").glob("m2s-project-*.tar.gz"))


@pytest.mark.parametrize("fail_backup", [False, True])
def test_update_progress_including_backup(tree, fail_backup):
    prepare_update_progress(tree)
    if fail_backup:
        (tree.root / "host/backup.sh").write_text(
            (tree.root / "host/backup.sh").read_text().replace('gzip -c "$STAGE/root.tar"', 'false')
        )
    result = tree.run("update.sh", "--yes", "0.7.1", env={"M2S_UPDATE_WAIT": "7"})
    points = [tuple(map(int, row)) for row in re.findall(
        r"^== (\d)/6 \[(\d+)% całości, (\d+)% kroku\]", result.stdout, re.M
    )]
    assert points and points[0] == (1, 0, 0), result.stdout + result.stderr
    assert points == sorted(points)
    assert "kompresuję dane" in result.stdout
    if fail_backup:
        assert result.returncode != 0 and points[-1] == (3, 41, 50)
        assert "100% całości" not in result.stdout and "compose up" not in tree.calls()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert {n for n, _, _ in points} == set(range(1, 7))
        assert (3, 50, 100) in points and points[-1] == (6, 100, 100)
        assert "sprawdzam możliwość odtworzenia" in result.stdout
        assert "7/7 s" in result.stdout


def test_update_refuses_while_host_busy(tree):
    import fcntl

    expect_tree(tree)
    (tree.root / "logs").mkdir(mode=0o700, exist_ok=True)
    with open(tree.root / "logs/host.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        r = tree.run("update.sh", "--yes", "--expect=0.7.0", env={"FAKE_CURRENT": "0.6.0", "FAKE_LATEST": "0.7.0"})
    assert r.returncode == 1 and "inna praca" in r.stderr and "curl" not in tree.calls()


# --- import kopii bramki ESP z panelu (host/maintenance.sh, action=esp_import) --------------------------

ESP_FILE = b"M2SBAK1\x00" + b"\x01\x00\x00\x00" + b"v0.1.38".ljust(52, b"\x00") + b"syntetyczna kopia testowa"

# Atrapa Dockera dla udanego importu: kontroler działa i jest pusty, przejmuje fabric z kopii, SUPLA się rejestruje.
FAKE_DOCKER_IMPORT_OK = r"""#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *"import-esp --help"*) exit 0 ;;
  *--dry-run*) [ -n "${FAKE_DRY_FAIL:-}" ] && { echo "Błąd: zła suma kontrolna SHA-256" >&2; exit 3; }; echo "Kanały SUPLA: 1"; exit 0 ;;
  *"import-esp /import/kopia.m2s"*)
    network=0
    [[ "$*" == *--network-only* ]] && network=1
    while [ "$#" -gt 0 ]; do
      if [ "$1" = -v ]; then
        src="${2%%:*}"; dst="${2#*:}"; dst="${dst%%:*}"
        case "$dst" in
          /m2s/data/esp-import)
            printf 'MATTER_VENDOR_ID=4939\nMATTER_FABRIC_ID=1\nM2S_IMPORT_NODES=1\n' > "$src/import.env"
            if [ "$network" = 1 ]; then
              printf 'M2S_IMPORT_CHANNELS=0\nM2S_IMPORT_NETWORK_ONLY=1\n' >> "$src/import.env"
            else
              echo 'M2S_IMPORT_CHANNELS=1' >> "$src/import.env"
            fi ;;
          /m2s/data/otbr) echo "$FAKE_DATASET" > "$src/dataset-active.txt" ;;
          /m2s/config)
            if [ "$network" = 1 ]; then
              printf 'devices: []\nauto_add: false\n' > "$src/devices.yaml"
            else
              mkdir -p "$src/supla"; printf '{"channels": {"0": {"type": "CustomRelay"}}}\n' > "$src/supla/channels.lock.json"
            fi ;;
        esac
        shift
      fi
      shift
    done
    exit 0 ;;
  *"ps -q --status running matter-server"*) echo abc123 ;;
  *"bridge nodes"*) [[ "$*" == *m2s-bridge* ]] && echo "node_id=1 dostępny=tak" ;;
  "logs matter-server") echo "Installed the legacy CA"; echo "Added legacy fabric" ;;
  "logs supla") if [ -n "${FAKE_SUPLA_CONFLICT:-}" ]; then echo "Channel conflict"; else echo "Registered and ready"; fi ;;
esac
exit 0
"""


def esp_tree(tree: Tree, docker: str = FAKE_DOCKER_IMPORT_OK, data: bytes = ESP_FILE) -> Path:
    (tree.bin / "docker").write_text(docker)
    tree.write("docker-compose.yml", "# MATTER_VENDOR_ID\n")
    upload = tree.root / "config/esp-import-upload.m2s"
    upload.write_bytes(data)
    upload.chmod(0o600)
    return upload


def esp_request(tree: Tree, with_wifi: str = "0", **extra: str) -> None:
    request(tree, action="esp_import", with_wifi=with_wifi, **extra)


def test_maintenance_esp_import_success(tree):
    """Zlecenie z panelu: kopia do katalogu roota, oryginał usunięty, import-esp.sh --yes bez --force-empty-check."""
    upload = esp_tree(tree)
    esp_request(tree)
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    res = result(tree)
    assert res["state"] == "ok" and res["action"] == "esp_import", res
    assert "Import zakończony" in res["message"] and "Registered and ready" in res["message"]
    assert "--rollback pre-import-" in res["message"] and "Bramki ESP nie włączaj" in res["message"]
    assert not upload.exists() and not list(tree.root.glob(".m2s-maintenance.*"))
    calls = tree.calls()
    assert "lib-safe-io.py config read esp-import-upload.m2s 262144" in calls
    assert "import-esp /import/kopia.m2s --output-root /import/root --dry-run" in calls
    work = re.search(r"-v (\S+):/import:ro ", calls)
    assert work and Path(work[1]).parent == tree.root  # poza prywatnym /tmp usługi systemd
    assert f"-v {work[1]}/kopia.m2s:/import/kopia.m2s:ro " in calls
    assert not Path(work[1]).exists()
    assert "import-esp /import/kopia.m2s --output-root /m2s --replace" in calls
    assert "--with-wifi" not in calls and "--force-empty-check" not in calls
    assert "MATTER_VENDOR_ID=4939" in tree.text(".env")
    log = tree.text("logs/maintenance.log")
    assert "Import kopii bramki ESP z panelu" in log
    assert all(re.match(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}\] ", line) for line in log.splitlines())
    assert tree.text("config/maintenance.log") == log
    assert "== Sprawdzam kopię" in r.stdout.splitlines()[1]
    assert list((tree.root / "backups-update").glob("m2s-backup-*.tar.gz"))       # pełna kopia przed importem


def test_maintenance_esp_import_with_wifi(tree):
    esp_tree(tree)
    esp_request(tree, with_wifi="1")
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = tree.calls()
    assert "--dry-run --with-wifi" in calls and "--replace --with-wifi" in calls


def test_maintenance_esp_network_only_and_rollback(tree):
    upload = esp_tree(tree)
    tree.write("config/devices.yaml", "devices: []\n")
    preserved = {path: tree.text(path) for path in (
        "config/supla/account.json", "config/supla/channels.lock.json", "config/supla/identity.json",
        "config/wifi.json", "data/supla/guid_auth.yaml", "data/zigbee/zigbee.db", "config/radios.json",
    )}
    esp_request(tree, network_only="1")
    r = tree.run("maintenance.sh", env={"FAKE_SUPLA_CONFLICT": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert result(tree)["state"] == "ok" and "pominięto konto i kanały" in result(tree)["message"]
    calls = tree.calls()
    assert "--dry-run --network-only" in calls and "--replace --network-only" in calls
    assert ":/m2s/data/supla" not in calls and "docker logs supla" not in calls
    assert "docker compose up -d supla" in calls and "radio-dataset --set" in calls
    assert not upload.exists() and not list(tree.root.rglob("*.m2s"))
    with tarfile.open(next((tree.root / "backups-update").glob("m2s-backup-*.tar.gz"))) as pre:
        assert not any(name.endswith(".m2s") for name in pre.getnames())
    assert "auto_add: false" in tree.text("config/devices.yaml")
    assert "MATTER_VENDOR_ID=4939" in tree.text(".env")
    assert all(tree.text(path) == old for path, old in preserved.items())
    safe = next(tree.root.glob("pre-import-*"))
    assert not (safe / "data/supla").exists()
    r = tree.run("import-esp.sh", "--yes", "--rollback", safe.name)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "MATTER_VENDOR_ID=" not in tree.text(".env")
    assert tree.text("config/devices.yaml") == "devices: []\n"
    assert all(tree.text(path) == old for path, old in preserved.items())


def test_esp_network_only_checks_import_mode(tree):
    esp_tree(tree, FAKE_DOCKER_IMPORT_OK.replace("M2S_IMPORT_NETWORK_ONLY=1", "M2S_IMPORT_NETWORK_ONLY=0"))
    tree.write("config/devices.yaml", "devices: []\n")
    esp_request(tree, network_only="1")
    r = tree.run("maintenance.sh")
    assert r.returncode == 1 and "nie potwierdził" in result(tree)["message"]
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD
    assert tree.text("config/devices.yaml") == "devices: []\n"


def test_esp_network_only_rejects_existing_supla_config_and_wifi(tree):
    source = esp_tree(tree)
    tree.write("config/supla/supla-device.yaml", "channels: []\n")
    r = tree.run("import-esp.sh", "--network-only", "--with-wifi", "--yes", str(source))
    assert r.returncode == 1 and "--with-wifi" in r.stderr
    r = tree.run("import-esp.sh", "--network-only", "--yes", str(source))
    assert r.returncode == 1 and "istnieje konfiguracja kanałów SUPLA" in r.stderr
    assert "--replace" not in tree.calls()


def test_esp_missing_radio_hands_network_to_panel_and_rollback_removes_it(tree):
    docker = FAKE_DOCKER_IMPORT_OK.replace('case "$*" in', 'case "$*" in\n  *"radio-dataset --set --if-empty"*) exit 1 ;;')
    esp_tree(tree, docker)
    esp_request(tree, network_only="1")
    r = tree.run("maintenance.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    pending = tree.root / "config/esp-thread.txt"
    assert pending.read_text().strip() == DATASET and pending.stat().st_mode & 0o777 == 0o600
    assert "Wgraj sieć Thread z kopii ESP" in result(tree)["message"]
    assert DATASET not in tree.text("logs/maintenance.log") + str(result(tree))
    safe = next(tree.root.glob("pre-import-*"))
    r = tree.run("import-esp.sh", "--yes", "--rollback", safe.name)
    assert r.returncode == 0 and not pending.exists(), r.stdout + r.stderr


def test_maintenance_esp_import_refused_file_changes_nothing(tree):
    upload = esp_tree(tree)
    esp_request(tree)
    r = tree.run("maintenance.sh", env={"FAKE_DRY_FAIL": "1"})
    assert r.returncode == 1
    res = result(tree)
    assert res["state"] == "error" and res["message"] == "zła suma kontrolna SHA-256 - niczego nie zmieniono", res
    assert not list(tree.root.glob(".m2s-import.*"))
    assert not upload.exists()
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD and "--replace" not in tree.calls()


def test_maintenance_esp_import_failure_after_changes_is_rolled_back(tree):
    """Kontroler nie przejął danych (atrapa bez „Added legacy fabric”): import-esp.sh przywraca stan sprzed importu."""
    upload = esp_tree(tree, FAKE_DOCKER_IMPORT_OK.replace('echo "Added legacy fabric"', "true"))
    esp_request(tree)
    r = tree.run("maintenance.sh")
    assert r.returncode == 1
    res = result(tree)
    assert res["state"] == "error" and "nie przejął danych" in res["message"], res
    assert "przywrócono stan sprzed importu" in res["message"]
    assert tree.text("data/supla/guid_auth.yaml") == GUID_OLD and not upload.exists()


def test_maintenance_esp_import_supla_conflict_gives_rollback_command(tree):
    esp_tree(tree)
    esp_request(tree)
    r = tree.run("maintenance.sh", env={"FAKE_SUPLA_CONFLICT": "1"})
    assert r.returncode == 1
    res = result(tree)
    assert res["state"] == "error" and "odrzucił urządzenie" in res["message"], res
    assert "sudo ./host/import-esp.sh --rollback pre-import-" in res["message"]
    assert "docker compose stop supla" in tree.calls()


@pytest.mark.parametrize("fields, data, message", [
    ({"with_wifi": "yes"}, ESP_FILE, "with_wifi"),
    ({"with_wifi": "0", "network_only": "yes"}, ESP_FILE, "network_only"),
    ({"with_wifi": "1", "network_only": "1"}, ESP_FILE, "network_only"),
    ({"with_wifi": "0", "network_only": "1\nnetwork_only=0"}, ESP_FILE, "powtórzony klucz"),
    ({"with_wifi": "0", "force_empty_check": "1"}, ESP_FILE, "nieznany klucz"),
    ({"with_wifi": "0"}, b"to nie jest kopia ESP" * 4, "nie jest kopią bramki ESP"),
    ({"with_wifi": "0"}, ESP_FILE + b"x" * 262144, "nie można odczytać"),
])
def test_maintenance_esp_import_rejects_bad_requests(tree, fields, data, message):
    upload = esp_tree(tree, data=data)
    request(tree, action="esp_import", **fields)
    r = tree.run("maintenance.sh")
    assert r.returncode == 1
    res = result(tree)
    assert res["state"] == "error" and message in res["message"], res
    assert not upload.exists()                                          # plik z sekretami nie zostaje
    assert "import-esp" not in tree.calls()


def test_maintenance_esp_import_without_file(tree):
    esp_tree(tree).unlink()
    esp_request(tree)
    assert tree.run("maintenance.sh").returncode == 1
    assert "brak wysłanej kopii" in result(tree)["message"]


def test_maintenance_esp_upload_removed_on_every_run(tree):
    """Kopia ESP nie zostaje w config/: także przy innym zleceniu, przy wyłączonych zleceniach i w --finish."""
    upload = esp_tree(tree)
    request(tree, action="factory", keep_identity="1", keep_thread="1")
    assert tree.run("maintenance.sh").returncode == 0
    assert not upload.exists()
    upload = esp_tree(tree)
    tree.write(".env", tree.text(".env").replace("M2S_HOST_MAINTENANCE=1\n", ""))
    esp_request(tree)
    r = tree.run("maintenance.sh")
    assert r.returncode == 1 and "wyłączone" in result(tree)["message"]
    assert not upload.exists() and "import-esp" not in tree.calls()
    upload = esp_tree(tree)
    tree.write("config/maintenance-result.json", '{"action": "esp_import", "state": "running", "message": "Import", "archive": "", "started": 1}\n')
    r = tree.run("maintenance.sh", "--finish", env={"SERVICE_RESULT": "timeout"})
    assert r.returncode == 0
    res = result(tree)
    assert res["state"] == "error" and res["action"] == "esp_import" and "timeout" in res["message"]
    assert not upload.exists()


def test_maintenance_esp_import_refused_while_host_busy(tree):
    import fcntl

    upload = esp_tree(tree)
    (tree.root / "logs").mkdir(mode=0o700, exist_ok=True)
    esp_request(tree)
    with open(tree.root / "logs/host.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        r = tree.run("maintenance.sh")
        assert r.returncode == 1 and "inna praca" in result(tree)["message"]
        assert not upload.exists() and "import-esp" not in tree.calls()
        # Polecenie z SSH też czeka na blokadę (próba --dry-run nie).
        source = tree.root.parent / "kopia.m2s"
        source.write_bytes(ESP_FILE)
        r = tree.run("import-esp.sh", "--yes", str(source))
        assert r.returncode == 1 and "inna praca" in r.stderr
        r = tree.run("import-esp.sh", "--dry-run", str(source))
        assert r.returncode == 0, r.stdout + r.stderr


@needs_userns
def test_maintenance_esp_upload_symlink_to_root_file_is_not_read(tree, private):
    """Wysłana kopia ESP jako dowiązanie do pliku roota: odczyt z prawami uid 1000 zawodzi, import nie rusza."""
    esp_tree(tree).unlink()
    secret = private / "kopia-roota.m2s"
    secret.write_bytes(ESP_FILE)
    secret.chmod(0o600)
    (tree.root / "config/esp-import-upload.m2s").symlink_to(secret)
    esp_request(tree)
    r = tree.run("maintenance.sh", env={"FAKE_PRIVATE": str(private)})
    assert r.returncode == 1
    assert "import-esp" not in tree.calls()
    assert secret.read_bytes() == ESP_FILE


def test_backup_skips_esp_upload(tree):
    tree.write("config/esp-import-upload.m2s", "sekrety")
    tree.write("config/esp-import-upload.m2s.part", "sekrety")
    r = tree.run("backup.sh")
    assert r.returncode == 0, r.stderr
    out = next((tree.root / "backups").glob("m2s-backup-*.tar.gz"))
    with tarfile.open(out) as tar:
        names = tar.getnames()
    assert not any("esp-import-upload" in name for name in names) and "config/devices.yaml" in names


def test_scheduled_restart_running_bridge_only(tree):
    (tree.bin / "docker").write_text("""#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "compose ps --status running -q bridge") echo "$RUNNING" ;;
  "compose restart --no-deps bridge") exit 0 ;;
  *) exit 1 ;;
esac
""")
    assert tree.run("restart-bridge.sh").returncode == 0
    assert "compose restart" not in tree.calls()
    result = tree.run("restart-bridge.sh", env={"RUNNING": "container-id"})
    assert result.returncode == 0, result.stderr
    assert tree.calls().count("compose restart --no-deps bridge") == 1


def test_scheduled_jobs_skip_busy_host(tree):
    import fcntl

    (tree.root / "logs").mkdir(mode=0o700, exist_ok=True)
    with open(tree.root / "logs/host.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        for args in [("update.sh", "--auto"), ("restart-bridge.sh",)]:
            result = tree.run(*args)
            assert result.returncode == 0 and "Host zajęty" in result.stdout
    assert "docker" not in tree.calls() and "curl" not in tree.calls()


def test_auto_update_opt_out(tree):
    expect_tree(tree)
    tree.write("config/auto-update.disabled", "1\n")
    result = tree.run("update.sh", "--auto")
    assert result.returncode == 0 and "wyłączona w panelu" in result.stdout
    (tree.root / "config/auto-update.disabled").unlink()
    (tree.root / "config/auto-update.disabled").symlink_to(tree.root / ".env")
    assert tree.run("update.sh", "--auto").returncode != 0
    (tree.root / "config/auto-update.disabled").unlink()
    tree.write(".env", tree.text(".env") + 'M2S_AUTO_UPDATE="0" # lokalnie\n')
    assert tree.run("install-backup-timer.sh", "--refresh").returncode == 0
    assert "disable --now m2s-auto-update.timer" in tree.calls()
    assert "auto_update=0" in tree.text("config/host-units")
    result = tree.run("update.sh", "--auto")
    assert result.returncode == 0 and "wyłączona na hoście" in result.stdout
    assert "docker" not in tree.calls() and "curl" not in tree.calls()


@pytest.mark.parametrize("current", ["edge", "nieznana", "0.7.1", "0.8.0"])
def test_auto_update_skip_nonrelease_or_no_newer_version(tree, current):
    expect_tree(tree)
    result = tree.run("update.sh", "--auto", env={"FAKE_CURRENT": current, "FAKE_LATEST": "0.7.1"})
    assert result.returncode == 0, result.stderr
    assert "compose pull" not in tree.calls()
    assert not (tree.root / "backups-update").exists()


def test_auto_update_latest_with_backup(tree):
    prepare_update_progress(tree)
    for extra in ("--skip-backup", "--without-backup", "0.6.1", "--expect=0.7.1"):
        assert tree.run("update.sh", "--auto", extra).returncode != 0
    result = tree.run("update.sh", "--auto", env={"FAKE_LATEST": "0.7.1", "M2S_UPDATE_WAIT": "0"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "M2S_VERSION=0.7.1" in tree.text(".env")
    assert "sprawdzam możliwość odtworzenia" in result.stdout
    assert list((tree.root / "backups-update").rglob("*.tar.gz"))

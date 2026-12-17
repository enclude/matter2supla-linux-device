# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Skrypty hosta (restore.sh, factory-reset.sh, maintenance.sh, install-backup-timer.sh) w drzewie
tymczasowym z atrapami `docker`, `id`, `chown`, `setpriv` i `systemctl` - bez roota, Dockera i systemd.

Atrapa `setpriv` zapisuje wywołanie w dzienniku i uruchamia polecenie bez zmiany użytkownika: testy
sprawdzają, że zapisy w katalogach łącznika idą przez nią (z prawami uid 1000), a nie przez ścieżkę jako root."""

from __future__ import annotations

import io
import json
import os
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
                "lib-thread-mode.sh", "init-thread.sh", "install-backup-timer.sh", "post-update.sh", "import-esp.sh")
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

# Z FAKE_PRIVATE polecenie działa w osobnej przestrzeni nazw z katalogiem FAKE_PRIVATE zasłoniętym pustym
# tmpfs tylko do odczytu - tak jak uid 1000 nie ma dostępu do plików roota. Zapis przez dowiązanie do
# pliku w FAKE_PRIVATE z „prawami łącznika” nie trafia wtedy w ten plik, a zapis jako „root” - tak.
FAKE_SETPRIV = """#!/bin/bash
args="$*"
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift
echo "setpriv ${args%% -- *} :: $*" >> "$FAKE_LOG"
if [ -n "${FAKE_PRIVATE:-}" ]; then
  exec unshare -r -m /bin/sh -c 'mount -t tmpfs -o ro none "$FAKE_PRIVATE" && exec "$@"' m2s-fake "$@"
fi
exec "$@"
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
            shutil.copy(REPO / "host" / name, root / "host" / name)
        self.bin = root.parent / "fakebin"
        self.bin.mkdir(exist_ok=True)
        for name, body in (("docker", FAKE_DOCKER), ("id", "#!/bin/sh\necho 0\n"),
                           ("chown", '#!/bin/sh\necho "chown $*" >> "$FAKE_LOG"\n'), ("setpriv", FAKE_SETPRIV), ("systemctl", '#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n')):
            path = self.bin / name
            path.write_text(body)
            path.chmod(0o755)
        self.log = root.parent / "calls.log"
        profiles = "usb-thread" if mode == "usb" else ""
        self.write(".env", f"INFRA_IF=eth0\nM2S_WEB_PASSWORD=tego-hosta\nSUPLA_SERVER=svr0.example\nSUPLA_MAIL=a@example.invalid\nCOMPOSE_PROFILES={profiles}\n")
        self.write("config/devices.yaml", yaml.safe_dump(DEVICES))
        self.write("config/supla/account.json", '{"server": "svr0.example"}')
        self.write("config/supla/channels.lock.json", "[]")
        self.write("config/supla/identity.json", '{"fingerprint": "81f7af95672a3167"}')
        self.write("config/rules.json", "[]")
        self.write("config/remotes.json", "{}")
        self.write("config/wifi.json", "{}")
        self.write("config/radios.json", '{"thread_radio": "box1"}')
        self.write("config/web-sessions.json", '{"tego": "hosta"}')
        self.write("config/mosquitto/mosquitto.conf", "listener 1883\n")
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

    def run(self, script: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        full_env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_LOG": str(self.log),
                    "FAKE_PY": sys.executable, "FAKE_ROOT": str(self.root), "FAKE_DATASET": DATASET,
                    "COMPOSE_PROFILES": "", **(env or {})}
        full_env.pop("COMPOSE_PROFILES")
        return subprocess.run(["bash", str(self.root / "host" / script), *args], env=full_env,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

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
    good = archive(tree.root / "backups" / "m2s-backup-20261217-033000.tar.gz", BACKUP_FILES)
    r = tree.run("restore.sh", str(good), "--force", "--keep-env", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    assert tree.text("data/supla/guid_auth.yaml") == GUID_ARCHIVE
    assert tree.text("data/matter/server.json") == '{"z": "kopii"}'
    assert not (tree.root / "data/zigbee/zigbee.db").exists()          # dane spoza kopii nie zostają
    assert not (tree.root / "config/rules.json").exists()              # konfiguracja spoza kopii też nie
    assert (tree.root / "data/bridge").is_dir()                        # katalogi łącznika odtworzone
    assert "z-kopii" not in tree.text(".env")                          # .env tego hosta
    assert tree.text("config/web-sessions.json") == '{"tego": "hosta"}'
    assert tree.text("config/mosquitto/mosquitto.conf") == "listener 1883\n"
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
    assert "end0" in tree.text(".env")                                 # jak dotąd: .env z kopii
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
    r = tree.run("factory-reset.sh", "--yes", "--start")
    assert r.returncode == 0, r.stderr + r.stdout
    backups = list((tree.root / "backups-update").glob("m2s-reset-*.tar.gz"))
    assert len(backups) == 1                                           # kopia przed resetem
    with tarfile.open(backups[0]) as tar:
        assert "data/matter/server.json" in tar.getnames()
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
    devices = yaml.safe_load(tree.text("config/devices.yaml"))
    assert [d["supla_channel"] for d in devices["devices"]] == [0, 1]
    assert devices["devices"][0]["detached"] is True and "node_id" not in devices["devices"][0]
    assert "no_channel" not in devices
    assert "svr0.example" in tree.text(".env")
    calls = tree.calls()
    assert "compose --profile usb-thread down" in calls and "set-thread-dataset " + DATASET in calls


def test_factory_reset_drop_identity_and_new_thread(tree):
    r = tree.run("factory-reset.sh", "--yes", "--drop-identity", "--new-thread")
    assert r.returncode == 0, r.stderr + r.stdout
    assert not any((tree.root / "data/supla").iterdir())
    assert not (tree.root / "config/supla").exists()
    assert not (tree.root / "config/devices.yaml").exists()
    assert not (tree.root / "config/radios.json").exists()
    assert not (tree.root / "data/otbr/dataset-active.txt").exists()
    env = tree.text(".env")
    assert "SUPLA_SERVER=\n" in env and "SUPLA_MAIL=\n" in env and "M2S_WEB_PASSWORD=tego-hosta" in env
    assert "compose up -d" not in tree.calls()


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
    uploads = list((tree.root / "backups").glob("m2s-upload-*.tar.gz"))
    assert len(uploads) == 1 and result(tree)["archive"] == uploads[0].name
    assert tree.text("data/matter/server.json") == "{}"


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
    assert r.returncode == 0 and "pomijam" in r.stdout and not list(units.iterdir())
    r = tree.run("install-backup-timer.sh", "weekly", "7", env=env)
    assert r.returncode == 0, r.stderr
    assert "PathExists=" + str(tree.root / "config/maintenance-request") in (units / "m2s-maintenance.path").read_text()
    assert "maintenance.sh --finish" in (units / "m2s-maintenance.service").read_text()
    assert tree.text("config/host-units") == "backup=1\nmaintenance=1\n"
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
    kept = list((tree.root / "backups").glob("m2s-upload-*.tar.gz"))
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
    for item in ("matter", "supla", "bridge", "zigbee"):
        assert f"chown -h 1000:1000 {tree.root}/.m2s-restore." in calls and f"drzewo/data/{item}\n" in calls
    assert oct((tree.root / ".env").stat().st_mode & 0o777) == "0o600"


@pytest.fixture
def private(tmp_path):
    """Katalog „tylko dla roota”: niewidoczny dla poleceń uruchamianych przez atrapę setpriv."""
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
    assert ":: /bin/sh -c umask 027; exec tee" in calls                # dziennik pisze uid 1000
    assert "m2s-write " + "config/maintenance-result.json 640" in calls  # wynik też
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
            for path in (tree.root / "backups").glob("m2s-upload-*.tar.gz"):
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
    assert f"chown -h 0:1000 -- {tree.root}/backups" in tree.calls()     # katalog kopii należy do roota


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
    assert f"chown 0:1000 {out}.tmp" in tree.calls()
    good = tree.run("restore.sh", str(out), "--force")                 # taka kopia daje się odtworzyć
    assert good.returncode == 0, good.stderr


FAKE_TAR_SWAP = """#!/bin/bash
# Atrapa tar: przy pakowaniu listy z data/bridge/x podmienia raz katalog x na dowiązanie do katalogu roota -
# tak jak łącznik między zrobieniem listy (find) a otwarciem plików (tar).
if [ ! -e "$FAKE_SWAP_DONE" ] && [ -d "$FAKE_ROOT/data/bridge/x" ] && [[ " $* " == *" -T - "* ]]; then
  list="$(mktemp)"; cat > "$list"
  if tr '\\0' '\\n' < "$list" | grep -qx data/bridge/x/sekret; then
    rm -rf "$FAKE_ROOT/data/bridge/x"; ln -s "$FAKE_SWAP_TARGET" "$FAKE_ROOT/data/bridge/x"; : > "$FAKE_SWAP_DONE"
  fi
  exec "$FAKE_REAL_TAR" "$@" < "$list"
fi
exec "$FAKE_REAL_TAR" "$@"
"""


@needs_userns
def test_backup_does_not_read_root_files_through_swapped_directory(tree, private):
    """Kopia: katalog w data/bridge podmieniony na dowiązanie między listą plików a pakowaniem - plik roota
    nie może trafić do archiwum (łącznik pobiera kopie z panelu)."""
    victim(private, "sekret", "KLUCZ ROOTA\n")
    tree.write("data/bridge/x/sekret", "plik łącznika\n")
    fake_tar = tree.bin / "tar"
    fake_tar.write_text(FAKE_TAR_SWAP)
    fake_tar.chmod(0o755)
    done = tree.root.parent / "swap-done"
    r = tree.run("backup.sh", env={"FAKE_PRIVATE": str(private), "FAKE_REAL_TAR": shutil.which("tar"),
                                   "FAKE_SWAP_DONE": str(done), "FAKE_SWAP_TARGET": str(private)})
    assert done.exists(), r.stderr                                      # podmiana rzeczywiście nastąpiła
    for out in (tree.root / "backups").glob("m2s-backup-*"):
        with tarfile.open(out) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    assert b"KLUCZ ROOTA" not in tar.extractfile(member).read(), member.name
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
    assert ":: tar --null --no-recursion -T - --numeric-owner" in calls  # część łącznika z prawami uid 1000
    assert ":: find config data/bridge data/matter data/supla data/zigbee" in calls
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


@needs_userns
def test_import_esp_rollback_does_not_follow_symlinks(tree, private):
    """C2: przywracanie plików config/ po nieudanym imporcie pisało jako root przez ścieżkę (cp -a)."""
    source = import_tree(tree)
    r = tree.run("import-esp.sh", "--yes", "--force-empty-check", str(source),
                 env={"FAKE_PRIVATE": str(private), "FAKE_ATTACK_DIR": str(private)})
    assert r.returncode == 1, r.stdout + r.stderr
    assert not list(private.iterdir())                                 # nic nie powstało w katalogu roota
    assert "nie przywrócono config/supla/account.json" in r.stderr

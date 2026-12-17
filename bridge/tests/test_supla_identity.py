# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ochrona tożsamości SUPLA: entrypoint kontenera `supla` z atrapą supla-device i strona panelu."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import supla_identity
from conftest import PANEL_AUTH, PANEL_PASSWORD
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.web import create_app

ENTRYPOINT = Path(__file__).resolve().parents[2] / "supla-device" / "entrypoint.sh"
GUID_A = "9FAFB7C79E37098E3736C5AAABAEAAA0"
GUID_B = "0123456789ABCDEF0123456789ABCDEF"
AUTH = "00112233445566778899AABBCCDDEEFF"

FAKE_SUPLA = """#!/bin/sh
# atrapa supla-device-linux: tworzy tożsamość jak prawdziwy program, gdy pliku brak
echo start >> "$FAKE_LOG"
if [ ! -s "$SUPLA_STATE_DIR/guid_auth.yaml" ]; then
  printf 'guid: %s\\nauthkey: %s\\n' "$FAKE_GUID" "$FAKE_AUTH" > "$SUPLA_STATE_DIR/guid_auth.yaml"
fi
exec sleep 60
"""

pytestmark = pytest.mark.skipif(shutil.which("sh") is None or shutil.which("sha256sum") is None, reason="potrzebne sh i sha256sum")


def fp(guid: str) -> str:
    return hashlib.sha256(guid.encode()).hexdigest()[:16]


class Box:
    def __init__(self, root: Path) -> None:
        self.config = root / "config" / "supla"
        self.state = root / "data" / "supla"
        self.bin = root / "bin"
        for d in (self.config, self.state, self.bin):
            d.mkdir(parents=True)
        (self.config / "supla-device.yaml").write_text("name: test\n")
        fake = self.bin / "supla-device-linux"
        fake.write_text(FAKE_SUPLA)
        fake.chmod(0o755)
        self.log = root / "starts.log"
        self.out = root / "entrypoint.log"
        self.proc: subprocess.Popen | None = None

    def guid(self, guid: str = GUID_A, auth: str = AUTH) -> None:
        (self.state / "guid_auth.yaml").write_text(f"guid: {guid}\nauthkey: {auth}\n")

    def marker(self, guid: str = GUID_A) -> None:
        (self.config / "identity.json").write_text(json.dumps({"fingerprint": fp(guid), "since": 1}))

    def start(self, new_guid: str = GUID_B) -> None:
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "SUPLA_CONFIG": str(self.config / "supla-device.yaml"),
               "SUPLA_STATE_DIR": str(self.state), "FAKE_LOG": str(self.log), "FAKE_GUID": new_guid, "FAKE_AUTH": AUTH,
               "M2S_IDENTITY_RETRY_SEC": "1"}
        self.proc = subprocess.Popen(["sh", str(ENTRYPOINT)], env=env, stdout=self.out.open("w"), stderr=subprocess.STDOUT)

    def wait(self, check, timeout: float = 8.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.1)
        return check()

    def starts(self) -> int:
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def status(self) -> dict:
        try:
            return json.loads((self.config / "identity-status.json").read_text())
        except (OSError, ValueError):
            return {}

    def remembered(self) -> str | None:
        return supla_identity.remembered(self.config)

    def stop(self) -> str:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        return self.out.read_text()


@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    yield b
    b.stop()


def test_first_start_creates_and_remembers_identity(box):
    box.start(new_guid=GUID_B)
    assert box.wait(lambda: box.remembered() == fp(GUID_B))
    assert box.starts() == 1
    assert box.wait(lambda: box.status().get("state") == "ok")


def test_existing_identity_without_marker_is_adopted(box):
    """Dotychczasowe instalacje, odtworzenie starej kopii, import kopii z ESP."""
    box.guid(GUID_A)
    box.start()
    assert box.wait(lambda: box.starts() == 1)
    assert box.remembered() == fp(GUID_A)
    assert box.status()["state"] == "adopted"
    assert "guid: " + GUID_A in (box.state / "guid_auth.yaml").read_text()


def test_missing_identity_is_refused_until_restored(box):
    box.marker(GUID_A)
    box.start()
    assert box.wait(lambda: box.status().get("state") == "missing")
    time.sleep(1.5)
    assert box.starts() == 0 and not (box.state / "guid_auth.yaml").exists()
    # tożsamość wraca z kopii - start bez żadnej innej akcji
    box.guid(GUID_A)
    assert box.wait(lambda: box.starts() == 1)
    assert box.status()["state"] == "ok"
    out = box.stop()
    assert "ODMOWA STARTU" in out and fp(GUID_A) in out


def test_damaged_identity_is_refused_and_kept(box):
    box.marker(GUID_A)
    (box.state / "guid_auth.yaml").write_text("guid: zepsute\n")
    box.start()
    assert box.wait(lambda: box.status().get("state") == "damaged")
    assert box.starts() == 0
    assert (box.state / "guid_auth.yaml").read_text() == "guid: zepsute\n"


def test_conscious_new_identity_with_matching_request(box):
    box.marker(GUID_A)
    (box.config / "new-identity").write_text("ffffffffffffffff\n")   # zlecenie dla innej tożsamości - ignorowane
    box.start(new_guid=GUID_B)
    assert box.wait(lambda: box.status().get("state") == "missing")
    assert not (box.config / "new-identity").exists() and box.starts() == 0
    (box.config / "new-identity").write_text(fp(GUID_A) + "\n")
    assert box.wait(lambda: box.remembered() == fp(GUID_B))
    assert box.starts() == 1 and not (box.config / "new-identity").exists()
    assert "NOWA tożsamość" in box.stop()


def test_different_identity_from_backup_is_accepted_with_warning(box):
    box.marker(GUID_A)
    box.guid(GUID_B)
    box.start()
    assert box.wait(lambda: box.starts() == 1)
    status = box.status()
    assert status["state"] == "changed" and status["expected"] == fp(GUID_A) and status["fingerprint"] == fp(GUID_B)
    assert box.remembered() == fp(GUID_B)


def test_lowercase_and_quoted_guid_has_same_fingerprint(box):
    box.marker(GUID_A)
    (box.state / "guid_auth.yaml").write_text(f'guid: "{GUID_A.lower()}"\nauthkey: "{AUTH}"\n')
    box.start()
    assert box.wait(lambda: box.starts() == 1)
    assert box.status()["state"] == "ok"


# --- strona łącznika ------------------------------------------------------------------------------


def write_status(directory: Path, state: str, expected: str | None = None, fingerprint: str = "", when: float | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "identity-status.json").write_text(json.dumps(
        {"state": state, "fingerprint": fingerprint, "expected": expected or "", "message": "", "time": when or time.time()}))


def test_view_and_request(tmp_path):
    d = tmp_path / "supla"
    assert supla_identity.view(d)["state"] is None
    write_status(d, "ok", fp(GUID_A), fp(GUID_A))
    assert supla_identity.blocked_message(supla_identity.view(d)) is None
    with pytest.raises(supla_identity.IdentityError):
        supla_identity.request_new_identity(d)
    write_status(d, "missing", fp(GUID_A))
    info = supla_identity.view(d)
    assert info["blocked"] and "guid_auth.yaml" in supla_identity.blocked_message(info)
    assert supla_identity.request_new_identity(d) == fp(GUID_A)
    assert (d / "new-identity").read_text().strip() == fp(GUID_A)
    assert supla_identity.view(d)["request_pending"]
    (d / "identity-status.json").write_text("nie json")
    assert supla_identity.view(d)["state"] is None
    write_status(d, "changed", fp(GUID_A), fp(GUID_B), when=time.time() - 30 * 86400)
    assert supla_identity.view(d)["changed"] is False


async def test_panel_shows_block_and_requires_word(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla" / "supla-device.yaml", "s", "m")
    write_status(tmp_path / "supla", "missing", fp(GUID_A))
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        state = await (await client.get("/api/state")).json()
        assert state["supla_identity"]["blocked"] is True
        assert "wstrzymane" in state["supla_error"]
        r = await client.post("/api/supla/new-identity", json={"confirm": "tak"})
        assert r.status == 400 and not (tmp_path / "supla" / "new-identity").exists()
        r = await client.post("/api/supla/new-identity", json={"confirm": "nowa"})
        assert r.status == 200 and (tmp_path / "supla" / "new-identity").read_text().strip() == fp(GUID_A)
    finally:
        await client.close()

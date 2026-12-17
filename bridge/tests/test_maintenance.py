# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Odtworzenie i stan początkowy: sprawdzanie archiwów (także złośliwych), zlecenia dla hosta, kanały po resecie."""

from __future__ import annotations

import io
import os
import tarfile
import time
from pathlib import Path

import pytest

from m2s_bridge import maintenance as mt
from m2s_bridge.config import config_to_raw, load_config, parse_config, save_config
from m2s_bridge.maintenance import MaintenanceError, check_archive
from m2s_bridge.supla_config import check_lock, lock_entries


def make_tar(path: Path, members: list[tuple], mode: str = "w:gz") -> Path:
    """members: (nazwa, rodzaj, treść/cel, uprawnienia); rodzaj: file, dir, symlink, hardlink, fifo, chr."""
    with tarfile.open(path, mode) as tar:
        for item in members:
            name, kind = item[0], item[1]
            data = item[2] if len(item) > 2 else b""
            info = tarfile.TarInfo(name)
            info.mtime = 1797470000
            info.mode = item[3] if len(item) > 3 else (0o755 if kind == "dir" else 0o600)
            if kind == "file":
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
                continue
            info.type = {"dir": tarfile.DIRTYPE, "symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
                         "fifo": tarfile.FIFOTYPE, "chr": tarfile.CHRTYPE}[kind]
            if kind in ("symlink", "hardlink"):
                info.linkname = data
            tar.addfile(info)
    return path


GOOD = [
    ("data", "dir"), ("data/supla", "dir"), ("data/supla/guid_auth.yaml", "file", b"guid: X\n"),
    ("data/matter", "dir"), ("data/matter/server.json", "file", b"{}"),
    ("config", "dir"), ("config/devices.yaml", "file", b"devices: []\n"), (".env", "file", b"INFRA_IF=eth0\n"),
]


def test_good_archive_summary(tmp_path):
    summary = check_archive(make_tar(tmp_path / "k.tar.gz", GOOD))
    assert summary.files == len(GOOD) and summary.has_identity
    assert "tożsamość SUPLA" in summary.parts and "sieć Matter (parowania)" in summary.parts
    assert "ustawienia hosta (.env)" in summary.parts and summary.newest == 1797470000


@pytest.mark.parametrize(
    ("members", "message"),
    [
        ([("../etc/passwd", "file", b"x")], "niedozwolony element"),
        ([("data/../../etc/cron.d/x", "file", b"x")], "niedozwolony element"),
        ([("/etc/passwd", "file", b"x")], "bezwzględna"),
        ([("data/x", "symlink", "/etc")], "rodzaj elementu"),
        ([("data/x", "hardlink", "/etc/shadow")], "rodzaj elementu"),
        ([("data/fifo", "fifo")], "rodzaj elementu"),
        ([("data/null", "chr")], "rodzaj elementu"),
        ([("data/x", "file", b"x", 0o4755)], "setuid"),
        ([("etc/x", "file", b"x")], "spoza data/"),
        ([("./data/x", "file", b"x")], "niedozwolony element"),
        ([("data//x", "file", b"x")], "niedozwolony element"),
        ([("data/a\nb", "file", b"x")], "znaki"),
        ([("data/a\\b", "file", b"x")], "znaki"),
        ([(".env", "dir")], ".env"),
        ([("data/x", "file", b"x")], "data/ i config/"),     # brak config/
    ],
)
def test_malicious_or_foreign_archives_are_rejected(tmp_path, members, message):
    base = [("config", "dir"), ("data", "dir")] if message != "data/ i config/" else []
    with pytest.raises(MaintenanceError, match=message):
        check_archive(make_tar(tmp_path / "zly.tar.gz", base + members))


def test_not_gzip_and_truncated(tmp_path):
    (tmp_path / "a.tar.gz").write_bytes(b"to nie jest archiwum")
    with pytest.raises(MaintenanceError, match="poprawne archiwum"):
        check_archive(tmp_path / "a.tar.gz")
    good = make_tar(tmp_path / "b.tar.gz", GOOD).read_bytes()
    (tmp_path / "c.tar.gz").write_bytes(good[: len(good) // 2])
    with pytest.raises(MaintenanceError, match="poprawne archiwum"):
        check_archive(tmp_path / "c.tar.gz")
    plain = make_tar(tmp_path / "d.tar", GOOD, mode="w")
    with pytest.raises(MaintenanceError, match="poprawne archiwum"):
        check_archive(plain)


def test_size_and_member_limits(tmp_path):
    path = make_tar(tmp_path / "duzy.tar.gz", GOOD + [("data/big", "file", b"\0" * 5000)])
    with pytest.raises(MaintenanceError, match="przekracza"):
        check_archive(path, max_total=4000)
    with pytest.raises(MaintenanceError, match="za dużo"):
        check_archive(path, max_members=3)


def test_names_match_backup_script_pattern():
    assert mt.BACKUP_NAME.fullmatch("m2s-backup-20261217-033000.tar.gz")
    assert mt.BACKUP_NAME.fullmatch("m2s-reset-20261217-033000.tar.gz")
    for bad in ("../m2s-backup-20261217-033000.tar.gz", "m2s-backup-20261217-033000.tar.gz/../x",
                "m2s-project-20261217-033000.tar.gz", "m2s-backup-2026121-033000.tar.gz", "x.tar.gz"):
        assert not mt.BACKUP_NAME.fullmatch(bad)


# --- zlecenia ------------------------------------------------------------------------------------------


@pytest.fixture
def cfg(tmp_path):
    d = tmp_path / "config"
    d.mkdir()
    (d / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=1\n")
    return d


def read_request(d: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in (d / mt.REQUEST_NAME).read_text().splitlines())


def test_restore_request_protocol(cfg):
    assert mt.request_state(cfg)["supported"] is True
    mt.request_restore(cfg, "backups", "m2s-backup-20261217-033000.tar.gz")
    req = read_request(cfg)
    assert req["action"] == "restore" and req["source"] == "backups" and req["scope"] == "full"
    assert req["archive"] == "m2s-backup-20261217-033000.tar.gz" and req["requested"].isdigit()
    assert set(req) == {"action", "source", "archive", "scope", "requested"}
    assert mt.request_state(cfg)["pending"] is True
    with pytest.raises(MaintenanceError, match="czeka"):
        mt.request_factory(cfg, True, True)
    # host nie podjął zlecenia przez 2 minuty - można zlecić ponownie
    old = time.time() - 600
    os.utime(cfg / mt.REQUEST_NAME, (old, old))
    assert mt.request_state(cfg)["stale"] is True
    mt.request_factory(cfg, keep_identity=False, keep_thread=True)
    req = read_request(cfg)
    assert req["action"] == "factory" and req["keep_identity"] == "0" and req["keep_thread"] == "1"


@pytest.mark.parametrize(
    ("source", "archive", "scope"),
    [
        ("backups", "../../etc/passwd", "full"),
        ("backups", "m2s-backup-20261217-033000.tar.gz\naction=factory", "full"),
        ("/tmp", "m2s-backup-20261217-033000.tar.gz", "full"),
        ("backups", "m2s-backup-20261217-033000.tar.gz", "all; rm -rf /"),
        ("upload", "", "full"),   # brak wysłanego pliku
    ],
)
def test_request_cannot_carry_paths_or_commands(cfg, source, archive, scope):
    with pytest.raises(MaintenanceError):
        mt.request_restore(cfg, source, archive, scope)
    assert not (cfg / mt.REQUEST_NAME).exists()


def test_requests_need_host_units(tmp_path):
    d = tmp_path / "c"
    d.mkdir()
    assert mt.request_state(d)["supported"] is False
    with pytest.raises(MaintenanceError, match="install-backup-timer"):
        mt.request_factory(d, True, True)
    (d / mt.HOST_UNITS_NAME).write_text("backup=1\n")   # starsza instalacja: tylko kopia ręczna
    assert mt.host_units(d) == {"backup": 1}
    assert mt.request_state(d)["supported"] is False


def test_running_result_blocks_and_finished_result_is_shown(cfg):
    (cfg / mt.RESULT_NAME).write_text(f'{{"action": "factory", "state": "running", "started": {int(time.time())}}}')
    with pytest.raises(MaintenanceError, match="wykonuje"):
        mt.request_restore(cfg, "backups", "m2s-manual-20261217-033000.tar.gz")
    (cfg / mt.RESULT_NAME).write_text('{"action": "restore", "state": "ok", "message": "Odtworzono", "finished": 5, "extra": [1]}')
    assert mt.request_state(cfg)["result"] == {"action": "restore", "state": "ok", "message": "Odtworzono", "finished": 5}
    (cfg / mt.RESULT_NAME).write_text("zepsute")
    assert mt.request_state(cfg)["result"] is None


def test_upload_request(cfg):
    (cfg / mt.UPLOAD_NAME).write_bytes(b"x")
    mt.request_restore(cfg, "upload", "cokolwiek")
    assert read_request(cfg)["archive"] == "upload"
    mt.clear_upload(cfg)
    assert not (cfg / mt.UPLOAD_NAME).exists()


# --- kanały po stanie początkowym z zachowaną tożsamością -----------------------------------------------


DEVICES = {
    "devices": [
        {"name": "gniazdko", "node_id": 2, "endpoint": 1, "type": "onoff", "supla_channel": 0, "caption": "Biurko"},
        {"name": "gniazdko_licznik", "node_id": 2, "endpoint": 2, "type": "meter", "supla_channel": 1,
         "measurements": ["power"]},
        {"name": "lampy", "type": "light_group", "supla_channel": 2, "members": [{"node_id": 8, "endpoint": 1}]},
        {"name": "wirtualny", "type": "virtual_switch", "supla_channel": 3, "caption": "Tryb nocny"},
        {"name": "stary", "type": "onoff", "supla_channel": 4, "detached": True, "former_node_id": 5, "former_endpoint": 1},
        {"name": "roleta", "node_id": 6, "endpoint": 1, "endpoint_down": 2, "type": "cover_relays", "supla_channel": 5},
        {"name": "zb", "transport": "zigbee", "ieee": "00:11:22:33:44:55:66:77", "endpoint": 1, "type": "onoff", "supla_channel": 6},
        {"name": "pusta", "type": "light_group", "members": []},
    ],
    "no_channel": [{"node_id": 9, "endpoint": 1}],
    "names": [{"node_id": 9, "endpoint": 1, "caption": "Lampka"}],
}


def test_factory_channels_keep_channel_list_and_types(tmp_path):
    config = parse_config(DEVICES)
    locked = lock_entries(config)
    after = mt.factory_channels(config)
    check_lock(after, locked)   # bez „Konfliktu kanałów”: te same numery i typy
    assert [d.supla_channel for d in after.devices] == [0, 1, 2, 3, 4, 5, 6]
    assert all(not d.has_node for d in after.devices)
    assert all(d.former_node_id is None for d in after.devices)
    by_name = {d.name: d for d in after.devices}
    assert by_name["gniazdko"].caption == "Biurko" and by_name["gniazdko"].detached
    assert by_name["lampy"].members == () and not by_name["lampy"].detached
    assert by_name["wirtualny"].detached
    assert after.no_channel == () and after.names == ()
    # zapis i odczyt przechodzą walidację
    save_config(after, tmp_path / "devices.yaml")
    again = load_config(tmp_path / "devices.yaml")
    assert config_to_raw(again) == config_to_raw(after)


def test_factory_channels_command(tmp_path):
    from m2s_bridge import cli

    path = tmp_path / "devices.yaml"
    assert cli.main(["--config", str(path), "factory-channels"]) == 0   # brak pliku: nic do zmiany
    save_config(parse_config(DEVICES), path)
    assert cli.main(["--config", str(path), "factory-channels"]) == 0
    assert all(d.detached or d.type == "light_group" for d in load_config(path).devices)


# --- panel: trasy odtworzenia i stanu początkowego ------------------------------------------------------


async def panel(tmp_path, password="tajne", limit=mt.MAX_UPLOAD_BYTES, units=True, login=True):
    """Panel z hasłem (odtwarzanie i stan początkowy bez hasła są odrzucane); `login` - nagłówek Basic."""
    import base64

    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    if units:
        (config_dir / mt.HOST_UNITS_NAME).write_text("backup=1\nmaintenance=1\n")
    manager = Manager(parse_config({}), config_dir / "devices.yaml", config_dir / "supla" / "supla-device.yaml", "s", "m")
    backups, update = tmp_path / "backups", tmp_path / "backups-update"
    backups.mkdir(exist_ok=True)
    update.mkdir(exist_ok=True)
    headers = {"Authorization": "Basic " + base64.b64encode(f"a:{password}".encode()).decode()} if login else {}
    client = TestClient(TestServer(create_app(manager, password, backups, None, update, limit)), headers=headers)
    await client.start_server()
    return client, config_dir, backups, update


async def test_panel_upload_restore(tmp_path):
    client, config_dir, _, _ = await panel(tmp_path)
    good = make_tar(tmp_path / "k.tar.gz", GOOD).read_bytes()
    octet = {"Content-Type": "application/octet-stream"}
    try:
        r = await client.post("/api/maintenance/upload?scope=full", data=good, headers=octet)
        assert r.status == 400 and "ODTWÓRZ" in (await r.json())["error"]
        assert not (config_dir / mt.REQUEST_NAME).exists()
        r = await client.post("/api/maintenance/upload?scope=full&confirm=odtwórz", data=good, headers=octet)
        assert r.status == 200, await r.text()
        assert (await r.json())["summary"]["has_identity"] is True
        assert (config_dir / mt.UPLOAD_NAME).read_bytes() == good and not (config_dir / mt.UPLOAD_PART).exists()
        assert read_request(config_dir)["source"] == "upload"
        state = (await (await client.get("/api/state")).json())["maintenance"]
        assert state["supported"] and state["pending"] and state["upload_waiting"]
        # drugie zlecenie, dopóki host nie podjął pierwszego - odmowa, wysłany plik zostaje
        r = await client.post("/api/maintenance/upload?scope=identity", data=good, headers=octet)
        assert r.status == 400 and (config_dir / mt.UPLOAD_NAME).exists()
    finally:
        await client.close()


async def test_panel_upload_rejects_bad_files(tmp_path):
    client, config_dir, _, _ = await panel(tmp_path, limit=4096)
    octet = {"Content-Type": "application/octet-stream"}
    evil = make_tar(tmp_path / "zly.tar.gz", [("config", "dir"), ("data", "dir"), ("data/x", "symlink", "/etc")]).read_bytes()
    big = make_tar(tmp_path / "duzy.tar.gz", GOOD + [("data/big", "file", os.urandom(20000))]).read_bytes()
    no_identity = make_tar(tmp_path / "bez.tar.gz", [("config", "dir"), ("data", "dir")]).read_bytes()
    try:
        for data, query, message in (
            (evil, "scope=full&confirm=ODTWÓRZ", "rodzaj elementu"),
            (big, "scope=full&confirm=ODTWÓRZ", "za duży"),
            (no_identity, "scope=identity", "tożsamości"),
            (b"", "scope=identity", "pusty"),
            (b"x", "scope=wszystko", "zakres"),
        ):
            r = await client.post(f"/api/maintenance/upload?{query}", data=data, headers=octet)
            assert r.status == 400 and message in (await r.json())["error"], (message, await r.text())
            assert not (config_dir / mt.UPLOAD_PART).exists() and not (config_dir / mt.UPLOAD_NAME).exists()
            assert not (config_dir / mt.REQUEST_NAME).exists()
        r = await client.post("/api/maintenance/upload?scope=identity", data=b"x", headers={"Content-Type": "text/plain"})
        assert r.status == 415
    finally:
        await client.close()


async def test_panel_without_host_units_shows_command(tmp_path):
    client, config_dir, _, _ = await panel(tmp_path, units=False)
    try:
        state = (await (await client.get("/api/state")).json())["maintenance"]
        assert state["supported"] is False
        r = await client.post("/api/maintenance/factory", json={"confirm": "RESET"})
        assert r.status == 400 and "install-backup-timer" in (await r.json())["error"]
        r = await client.post("/api/maintenance/upload?scope=identity", data=b"x", headers={"Content-Type": "application/octet-stream"})
        assert r.status == 400 and not (config_dir / mt.UPLOAD_PART).exists()
    finally:
        await client.close()


async def test_panel_restore_from_list_and_factory(tmp_path):
    client, config_dir, backups, update = await panel(tmp_path)
    make_tar(update / "m2s-reset-20261217-120000.tar.gz", GOOD)
    make_tar(backups / "m2s-backup-20261217-033000.tar.gz", GOOD)
    try:
        state = await (await client.get("/api/state")).json()
        names = {(b["source"], b["name"], b.get("kind")) for b in state["backups"]}
        assert ("update", "m2s-reset-20261217-120000.tar.gz", "reset") in names
        assert ("backups", "m2s-backup-20261217-033000.tar.gz", None) in names
        r = await client.get("/api/backups/m2s-reset-20261217-120000.tar.gz?source=update")
        assert r.status == 200
        assert (await client.get("/api/backups/m2s-reset-20261217-120000.tar.gz")).status == 404
        r = await client.post("/api/maintenance/restore", json={"source": "update", "name": "m2s-reset-20261217-120000.tar.gz"})
        assert r.status == 400
        for bad in ({"source": "/etc", "name": "m2s-backup-20261217-033000.tar.gz"},
                    {"source": "backups", "name": "../config/devices.yaml"},
                    {"source": "backups", "name": "m2s-backup-20990101-000000.tar.gz"}):
            r = await client.post("/api/maintenance/restore", json={**bad, "confirm": "ODTWÓRZ"})
            assert r.status == 400
        r = await client.post("/api/maintenance/restore",
                              json={"source": "update", "name": "m2s-reset-20261217-120000.tar.gz", "confirm": "ODTWÓRZ"})
        assert r.status == 200, await r.text()
        assert read_request(config_dir)["archive"] == "m2s-reset-20261217-120000.tar.gz"
        (config_dir / mt.REQUEST_NAME).unlink()
        assert (await client.post("/api/maintenance/factory", json={"confirm": "reset?"})).status == 400
        r = await client.post("/api/maintenance/factory", json={"confirm": "reset", "keep_identity": False})
        assert r.status == 200
        req = read_request(config_dir)
        assert req["keep_identity"] == "0" and req["keep_thread"] == "1"
    finally:
        await client.close()


async def test_panel_maintenance_requires_login(tmp_path):
    client, config_dir, _, _ = await panel(tmp_path, login=False)
    try:
        for path in ("/api/maintenance/factory", "/api/maintenance/restore"):
            assert (await client.post(path, json={"confirm": "RESET"})).status == 401
        r = await client.post("/api/maintenance/upload?scope=identity", data=b"x", headers={"Content-Type": "application/octet-stream"})
        assert r.status == 401 and not (config_dir / mt.UPLOAD_PART).exists()
    finally:
        await client.close()

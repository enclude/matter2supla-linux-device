# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacja bramki z panelu - strona łącznika: kiedy przycisk działa, format zlecenia dla hosta
(bez adresów i opcji), odczyt stanu zapisanego przez host (także wrogiego), trasy panelu z logowaniem."""

from __future__ import annotations

import base64
import json
import os
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import gateway_update as gu
from m2s_bridge import maintenance as mt
from m2s_bridge.config import parse_config
from m2s_bridge.manager import Manager
from m2s_bridge.web import create_app

VERSION = {"current": "0.6.0", "latest": "0.7.0", "update_available": True}
UNITS_ON = "backup=1\nmaintenance=0\nupdate=1\n"


def config(tmp_path, units: str | None = UNITS_ON):
    path = tmp_path / "config"
    path.mkdir(parents=True, exist_ok=True)
    if units is not None:
        (path / mt.HOST_UNITS_NAME).write_text(units)
    return path


def read_request(config_dir):
    return dict(line.split("=", 1) for line in (config_dir / gu.REQUEST_NAME).read_text().splitlines())


def write_status(config_dir, **fields):
    (config_dir / gu.STATUS_NAME).write_text(json.dumps({"version": 1, "last": None, "refused": None, "history": [], **fields}))


def entry(state="ok", started=None, **extra):
    now = int(time.time())
    return {"state": state, "from": "0.6.0", "to": "0.7.0", "requested": now - 100, "started": started or now - 90,
            "finished": None if state == "running" else now - 10, "phase": "", "message": "", "backup": None, **extra}


# --- kiedy przycisk działa ---------------------------------------------------------------------------


def test_view_ready_and_request_format(tmp_path):
    cfg = config(tmp_path)
    info = gu.view(cfg, VERSION, password_set=True)
    assert info["can_update"] and info["reason"] is None and info["supported"] and info["release"]
    gu.request_update(cfg, VERSION, "0.7.0", password_set=True)
    req = read_request(cfg)
    # wyłącznie te trzy klucze: żadnego adresu, gałęzi ani opcji dla host/update.sh
    assert set(req) == {"action", "target", "requested"}
    assert req["action"] == "update" and req["target"] == "0.7.0" and abs(int(req["requested"]) - time.time()) < 5
    info = gu.view(cfg, VERSION, password_set=True)
    assert info["pending"] and not info["can_update"] and info["reason"] == "zlecenie czeka na host"
    with pytest.raises(gu.UpdateError, match="czeka"):
        gu.request_update(cfg, VERSION, "0.7.0", password_set=True)


@pytest.mark.parametrize(("units", "version", "password", "reason"), [
    (UNITS_ON, VERSION, False, "hasła"),
    ("backup=1\nmaintenance=1\nupdate=0\n", VERSION, True, "wyłączona"),
    ("backup=1\nmaintenance=1\n", VERSION, True, "nie ma jeszcze obsługi"),          # host sprzed tej wersji
    (None, VERSION, True, "nie ma jeszcze obsługi"),
    (UNITS_ON, {**VERSION, "current": "edge"}, True, "nie jest wydaniem"),
    (UNITS_ON, {**VERSION, "current": "dev"}, True, "nie jest wydaniem"),
    (UNITS_ON, {**VERSION, "latest": None}, True, "Sprawdź teraz"),
    (UNITS_ON, {**VERSION, "latest": "0.6.0"}, True, "aktualna"),
    (UNITS_ON, {**VERSION, "latest": "0.5.9"}, True, "aktualna"),                   # bez cofania
])
def test_view_blocked_reasons(tmp_path, units, version, password, reason):
    cfg = config(tmp_path, units)
    info = gu.view(cfg, version, password_set=password)
    assert not info["can_update"] and reason in info["reason"]
    with pytest.raises(gu.UpdateError, match=reason.replace("„", ".").replace("”", ".")):
        gu.request_update(cfg, version, version.get("latest") or "0.7.0", password_set=password)
    assert not (cfg / gu.REQUEST_NAME).exists()


@pytest.mark.parametrize("target", ["0.7.1", "0.5.0", "v0.7.0", "0.7.0;reboot", "../0.7.0", "0.7", "", None, 7,
                                    "https://example.invalid/x.tar.gz", "0.7.0\nurl=x"])
def test_request_only_for_the_shown_latest_release(tmp_path, target):
    cfg = config(tmp_path)
    with pytest.raises(gu.UpdateError):
        gu.request_update(cfg, VERSION, target, password_set=True)
    assert not (cfg / gu.REQUEST_NAME).exists()


def test_rate_limit_and_running(tmp_path):
    cfg = config(tmp_path)
    write_status(cfg, last=entry("running", phase="3/6 Kopia zapasowa"))
    info = gu.view(cfg, VERSION, password_set=True)
    assert info["running"] and info["reason"] == "aktualizacja jest w toku"
    # nieudana próba sprzed 5 minut - kolejna dopiero po 15 minutach od jej startu
    write_status(cfg, last=entry("rolled_back", started=int(time.time()) - 300, message="zła wersja"))
    info = gu.view(cfg, VERSION, password_set=True)
    assert not info["can_update"] and "za ok. 10 min" in info["reason"]
    write_status(cfg, last=entry("rolled_back", started=int(time.time()) - 16 * 60))
    assert gu.view(cfg, VERSION, password_set=True)["can_update"]
    # „w toku” starsze niż limit jednostki systemd nie blokuje na zawsze
    write_status(cfg, last=entry("running", started=int(time.time()) - 3 * 3600))
    assert gu.view(cfg, VERSION, password_set=True)["can_update"]


def test_stale_request_can_be_repeated(tmp_path):
    cfg = config(tmp_path)
    (cfg / gu.REQUEST_NAME).write_text("action=update\ntarget=0.7.0\nrequested=1\n")
    old = time.time() - 600
    os.utime(cfg / gu.REQUEST_NAME, (old, old))
    info = gu.view(cfg, VERSION, password_set=True)
    assert info["pending"] and info["stale"] and info["can_update"]
    gu.request_update(cfg, VERSION, "0.7.0", password_set=True)
    assert int(read_request(cfg)["requested"]) > 1


# --- stan zapisany przez host: dane z zewnątrz -------------------------------------------------------


def test_status_parsing_and_history(tmp_path):
    cfg = config(tmp_path)
    ok = entry("ok", backup="m2s-backup-20261218-101010.tar.gz")
    write_status(cfg, last=ok, history=[ok, entry("error", message="brak sieci")],
                 refused={"time": int(time.time()), "requested": 1, "target": "0.7.0", "message": "raz na 15 minut"})
    status = gu.read_status(cfg)
    assert status["last"]["state"] == "ok" and status["last"]["backup"] == "m2s-backup-20261218-101010.tar.gz"
    assert [e["state"] for e in status["history"]] == ["ok", "error"]
    assert status["refused"]["message"] == "raz na 15 minut"


@pytest.mark.parametrize("content", [
    b"", b"{", b"[]", b"null", b'"x"', b"\xff\xfe\x00", b'{"last": 5, "history": "x", "refused": []}',
    json.dumps({"last": {"state": "hacked"}}).encode(),
    json.dumps({"last": {"state": "ok", "from": "<img src=x onerror=alert(1)>", "to": ["0.7.0"], "started": "1",
                         "finished": True, "message": "a\x1b[31mb\u202ec" + "x" * 5000, "backup": "../../etc/shadow"}}).encode(),
    json.dumps({"history": [{"state": "ok"}] * 5000}).encode(),
    b"{" + b" " * (gu.STATUS_MAX_BYTES + 10) + b"}",
])
def test_hostile_status_file(tmp_path, content):
    cfg = config(tmp_path)
    (cfg / gu.STATUS_NAME).write_bytes(content)
    status = gu.read_status(cfg)
    info = gu.view(cfg, VERSION, password_set=True)
    json.dumps(info)   # zawsze da się wysłać do panelu
    last = status["last"]
    if last is not None:
        assert last["state"] in gu.STATES and last["from"] is None and last["to"] is None
        assert last["started"] is None and last["finished"] is None and last["backup"] is None
        assert len(last["message"]) <= gu.TEXT_MAX and "\x1b" not in last["message"]
    assert len(status["history"]) <= gu.HISTORY_MAX


def test_status_and_log_symlinks_are_not_followed(tmp_path):
    cfg = config(tmp_path)
    secret = tmp_path / "sekret.json"
    secret.write_text(json.dumps({"last": entry("ok")}))
    (cfg / gu.STATUS_NAME).symlink_to(secret)
    (cfg / gu.LOG_NAME).symlink_to(secret)
    assert gu.read_status(cfg)["last"] is None and gu.read_log(cfg) == ""
    (cfg / gu.STATUS_NAME).unlink()
    os.mkfifo(cfg / gu.STATUS_NAME)   # FIFO nie blokuje panelu
    assert gu.read_status(cfg)["last"] is None


def test_log_tail_without_control_characters(tmp_path):
    cfg = config(tmp_path)
    (cfg / gu.LOG_NAME).write_bytes(b"x" * (gu.LOG_MAX_BYTES + 100) + b"\n== 3/6 Kopia\x1b[2J\nkoniec\n")
    text = gu.read_log(cfg)
    assert len(text.encode()) <= gu.LOG_MAX_BYTES and text.endswith("koniec\n") and "\x1b" not in text


# --- panel ------------------------------------------------------------------------------------------


async def panel(tmp_path, password="tajne", login=True, units=UNITS_ON, current="0.6.0", latest="0.7.0"):
    cfg = config(tmp_path, units)
    manager = Manager(parse_config({}), cfg / "devices.yaml", cfg / "supla" / "supla-device.yaml", "s", "m")
    manager.updates.current, manager.updates.latest = current, latest
    headers = {"Authorization": "Basic " + base64.b64encode(f"a:{password}".encode()).decode()} if login and password else {}
    client = TestClient(TestServer(create_app(manager, password)), headers=headers)
    await client.start_server()
    return client, cfg, manager


async def test_panel_start_writes_request(tmp_path):
    client, cfg, _ = await panel(tmp_path)
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert state["can_update"] and state["latest"] == "0.7.0" and state["current"] == "0.6.0"
        r = await client.post("/api/update/start", json={"target": "0.7.1"})
        assert r.status == 400 and "najnowsze wydanie to 0.7.0" in (await r.json())["error"]
        r = await client.post("/api/update/start", json={"target": "0.7.0", "url": "https://example.invalid", "ref": "main"})
        assert r.status == 200, await r.text()
        assert read_request(cfg)["target"] == "0.7.0" and set(read_request(cfg)) == {"action", "target", "requested"}
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert state["pending"] and not state["can_update"]
        assert (await client.post("/api/update/start", json={"target": "0.7.0"})).status == 400
    finally:
        await client.close()


async def test_panel_start_needs_login_password_and_same_origin(tmp_path):
    client, cfg, _ = await panel(tmp_path, login=False)
    try:
        assert (await client.post("/api/update/start", json={"target": "0.7.0"})).status == 401
    finally:
        await client.close()
    client, cfg, _ = await panel(tmp_path, password=None)   # panel bez hasła - tylko podgląd
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert not state["can_update"] and "hasła" in state["reason"]
        assert (await client.post("/api/update/start", json={"target": "0.7.0"})).status == 403
        assert (await client.post("/api/update/check", json={})).status == 403
    finally:
        await client.close()
    client, cfg, _ = await panel(tmp_path)
    try:
        r = await client.post("/api/update/start", json={"target": "0.7.0"}, headers={"Origin": "https://obca.example"})
        assert r.status == 403
        r = await client.post("/api/update/start", data="target=0.7.0", headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r.status == 415
        assert not (cfg / gu.REQUEST_NAME).exists()
    finally:
        await client.close()


async def test_panel_gating_disabled_host_and_edge_install(tmp_path):
    client, cfg, _ = await panel(tmp_path, units="backup=1\nmaintenance=0\nupdate=0\n")
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert state["disabled"] and not state["supported"] and "wyłączona" in state["reason"]
        r = await client.post("/api/update/start", json={"target": "0.7.0"})
        assert r.status == 400 and not (cfg / gu.REQUEST_NAME).exists()
    finally:
        await client.close()
    client, cfg, _ = await panel(tmp_path / "edge", current="edge")
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert not state["release"] and "nie jest wydaniem" in state["reason"]
        assert (await client.post("/api/update/start", json={"target": "0.7.0"})).status == 400
    finally:
        await client.close()


async def test_panel_automatic_update_opt_out_is_independent_of_manual_update(tmp_path):
    units = "backup=1\nmaintenance=0\nupdate=0\nauto_update=1\n"
    client, cfg, _ = await panel(tmp_path, units=units)
    marker = cfg / gu.AUTO_UPDATE_DISABLED_NAME
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert not state["can_update"] and state["auto_update"] == {"enabled": True, "can_change": True, "reason": None}
        assert (await client.post("/api/update/automatic", json={"enabled": "false"})).status == 400
        assert (await client.post("/api/update/automatic", json={"enabled": False},
                                  headers={"Origin": "https://obca.example"})).status == 403
        assert not marker.exists()
        assert (await client.post("/api/update/automatic", json={"enabled": False})).status == 200
        assert marker.read_bytes() == b"1\n"
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert not state["auto_update"]["enabled"] and state["auto_update"]["can_change"]
        assert (await client.post("/api/update/automatic", json={"enabled": True})).status == 200
        assert not marker.exists() and not (cfg / gu.REQUEST_NAME).exists()
    finally:
        await client.close()


@pytest.mark.parametrize(("units", "password", "login", "reason", "status"), [
    (UNITS_ON, "tajne", True, "nie ma jeszcze obsługi", 400),
    (UNITS_ON + "auto_update=0\n", "tajne", True, "M2S_AUTO_UPDATE=0", 400),
    (UNITS_ON + "auto_update=1\n", None, False, "wymaga hasła", 403),
    (UNITS_ON + "auto_update=1\n", "tajne", False, None, 401),
])
async def test_panel_automatic_update_gating(tmp_path, units, password, login, reason, status):
    client, cfg, _ = await panel(tmp_path, password=password, login=login, units=units)
    try:
        if reason:
            view = (await (await client.get("/api/state")).json())["gateway_update"]["auto_update"]
            assert not view["can_change"] and reason in view["reason"]
        assert (await client.post("/api/update/automatic", json={"enabled": False})).status == status
        assert not (cfg / gu.AUTO_UPDATE_DISABLED_NAME).exists()
    finally:
        await client.close()


async def test_panel_check_now_rate_limited(tmp_path):
    client, cfg, manager = await panel(tmp_path, latest=None)
    calls = []

    async def fake_check():
        calls.append(1)
        manager.updates.latest = "0.7.0"
        return True

    manager.updates.check = fake_check
    try:
        r = await client.post("/api/update/check", json={})
        assert r.status == 200 and (await r.json())["version"]["latest"] == "0.7.0"
        r = await client.post("/api/update/check", json={})
        assert r.status == 400 and "minutę" in (await r.json())["error"] and len(calls) == 1
    finally:
        await client.close()


async def test_panel_status_and_log_after_bridge_restart(tmp_path):
    """Plik stanu pisze host - nowy proces łącznika (po restarcie w trakcie aktualizacji) pokazuje wynik."""
    client, cfg, _ = await panel(tmp_path, current="0.7.0", latest="0.7.0")
    write_status(cfg, last=entry("ok", backup="m2s-backup-20261218-101010.tar.gz"), history=[entry("ok")])
    (cfg / gu.LOG_NAME).write_text("== 6/6 Sprawdzenie\nAktualizacja zakończona.\n")
    try:
        state = (await (await client.get("/api/state")).json())["gateway_update"]
        assert state["last"]["state"] == "ok" and state["reason"] == "zainstalowana wersja jest aktualna"
        log = await (await client.get("/api/update/log")).json()
        assert "Aktualizacja zakończona" in log["text"]
    finally:
        await client.close()

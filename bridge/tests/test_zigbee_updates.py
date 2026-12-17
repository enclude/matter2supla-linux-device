# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacje firmware Zigbee (zigbee_updates.py): ustawienia, sprawdzanie, zlecenie, postęp, przerwanie,
ponowne próby, restart w trakcie i API panelu - z atrapą biblioteki (bez zigpy)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from m2s_bridge import zigbee_updates as zu
from m2s_bridge.config import parse_config, zigbee_key
from m2s_bridge.manager import Manager
from m2s_bridge.web import create_app
from m2s_bridge.zigbee_updates import Offer, ZigbeeUpdateError, ZigbeeUpdateService

from conftest import PANEL_AUTH, PANEL_PASSWORD
from zigbee_fakes import BULB_IEEE, CONTACT_IEEE, PLUG_IEEE

BULB = zigbee_key(BULB_IEEE)
PLUG = zigbee_key(PLUG_IEEE)
SENSOR = zigbee_key(CONTACT_IEEE)
NEW = Offer(version=0x21116780, source="z2m", source_label="indeks Zigbee2MQTT", manufacturer_id=0x1277,
            image_type=0x0134, size=300_000, release_notes="poprawki", community=True)


class FakeOtaBackend:
    """Atrapa zigbee_ota.ZigpyOtaBackend: urządzenia, wynik sprawdzania i scenariusz przesyłania."""

    def __init__(self) -> None:
        self.rows = {
            BULB: {"node_id": BULB, "manufacturer": "Synthetic", "model": "Bulb WS", "supported": True, "available": True,
                   "battery_powered": False, "version": 0x21116770, "manufacturer_code": 0x1277, "image_type": 0x0134},
            PLUG: {"node_id": PLUG, "manufacturer": "Synthetic", "model": "Plug Z1", "supported": False, "available": True,
                   "battery_powered": False, "version": None},
            SENSOR: {"node_id": SENSOR, "manufacturer": "Synthetic", "model": "Door Z", "supported": True,
                     "available": True, "battery_powered": True, "version": 5},
        }
        self.offer: Offer | None = NEW
        self.notes = ["producent 0x1277, typ obrazu 0x0134"]
        self.checks: list[tuple[int, list[str], bool]] = []
        self.installs: list[tuple[int, int]] = []
        self.script: list[Any] = []          # kolejne próby: wyjątek albo liczba (zainstalowana wersja)
        self.gate: asyncio.Event | None = None
        self.local: dict[int, Offer] = {}
        self.removed: list[int] = []

    def devices(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values()]

    async def check(self, node_id: int, sources: list[str], ask: bool) -> tuple[Offer | None, list[str]]:
        self.checks.append((node_id, list(sources), ask))
        return (self.offer if sources else None), list(self.notes)

    async def install(self, node_id: int, offer: Offer, progress: Any) -> int | None:
        self.installs.append((node_id, offer.version))
        step = self.script.pop(0) if self.script else offer.version
        total = offer.size or 1000
        progress(0, total)
        progress(total // 2, total)
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(step, BaseException):
            raise step
        progress(total, total)
        return step

    def read_local(self, node_id: int, data: bytes, file_name: str | None) -> Offer:
        if not data.startswith(b"\x1e\xf1\xee\x0b"):
            raise ZigbeeUpdateError("to nie jest plik OTA Zigbee")
        offer = Offer(version=0x21116790, source="local", source_label="plik lokalny", manufacturer_id=0x1277,
                      image_type=0x0134, size=len(data), local=True, sha256="ab" * 32, file_name=file_name)
        self.local[node_id] = offer
        return offer

    def local_offer(self, node_id: int) -> Offer | None:
        return self.local.get(node_id)

    def remove_local(self, node_id: int) -> None:
        self.removed.append(node_id)
        self.local.pop(node_id, None)


async def no_sleep(_s: float) -> None:
    await asyncio.sleep(0)


def make(backend: FakeOtaBackend | None = None, path=None, running=True) -> tuple[ZigbeeUpdateService, FakeOtaBackend]:
    backend = backend or FakeOtaBackend()
    state = {"running": running}
    svc = ZigbeeUpdateService(backend, lambda: state["running"], path, sleep=no_sleep)
    svc.retry_pause = 0
    svc.network_wait = 4
    svc.state = state  # type: ignore[attr-defined]
    return svc, backend


async def wait_idle(svc: ZigbeeUpdateService) -> None:
    async with asyncio.timeout(2):
        while svc.job is not None:
            await asyncio.sleep(0.01)


# --- ustawienia -------------------------------------------------------------------------------------


def test_settings_default_off_and_persisted(tmp_path):
    path = tmp_path / zu.FILE_NAME
    svc, _ = make(path=path)
    assert svc.settings.enabled is False and svc.settings.sources == ["vendors"]
    svc.set_settings({"enabled": True, "sources": ["z2m", "vendors"]})
    assert json.loads(path.read_text())["settings"] == {"enabled": True, "sources": ["vendors", "z2m"]}
    again, _ = make(path=path)
    assert again.settings.enabled is True and again.settings.sources == ["vendors", "z2m"]
    for bad in ({"enabled": "tak"}, {"sources": "z2m"}, {"sources": ["http://zly"]}, []):
        with pytest.raises(ValueError):
            svc.set_settings(bad)


# --- sprawdzanie ------------------------------------------------------------------------------------


async def test_check_disabled_reads_only_version():
    svc, backend = make()
    assert await svc.check(BULB) is None
    assert backend.checks == [(BULB, [], True)]   # bez źródeł: tylko Image Notify i wersja urządzenia
    assert "wyłączone" in svc.checks[BULB].notes[0]


async def test_check_finds_update_and_none():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["vendors", "z2m"]})
    offer = await svc.check(BULB)
    assert offer is NEW and backend.checks[-1] == (BULB, ["vendors", "z2m"], True)
    row = next(r for r in svc.view()["devices"] if r["node_id"] == str(BULB))
    assert row["offer"]["version_string"] == "0x21116780" and row["offer"]["community"] is True
    assert row["version"] == "0x21116770" and row["kind"] == "zigbee"
    backend.offer = None
    assert await svc.check(BULB) is None
    assert svc.view()["devices"][0]["offer"] is None


async def test_check_unsupported_battery_and_network_down():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["vendors"]})
    with pytest.raises(ZigbeeUpdateError, match="nie obsługuje"):
        await svc.check(PLUG)
    await svc.check(SENSOR)
    assert backend.checks[-1][2] is False   # na baterii: bez Image Notify (śpi), tylko zapamiętane zapytanie
    rows = {r["node_id"]: r for r in svc.view()["devices"]}
    assert rows[str(PLUG)]["supported"] is False and rows[str(SENSOR)]["battery_powered"] is True
    svc.state["running"] = False  # type: ignore[attr-defined]
    with pytest.raises(ZigbeeUpdateError, match="nie działa"):
        await svc.check(BULB)
    assert svc.view()["devices"] == []


async def test_check_all_reports_once_per_version(tmp_path):
    svc, backend = make(path=tmp_path / zu.FILE_NAME)
    svc.set_settings({"enabled": True, "sources": ["vendors"]})
    events: list[Any] = []
    svc.listeners.append(lambda e, d: events.append((e, d)))
    found = await svc.check_all()
    assert [n for n, _ in found] == [BULB, SENSOR]
    assert events == [("available", [(svc.label(BULB), "0x21116780"), (svc.label(SENSOR), "0x21116780")])]
    await svc.check_all()
    assert len(events) == 1


async def test_periodic_check_only_when_enabled():
    svc, backend = make()
    calls = []

    async def sleep(seconds: float) -> None:
        calls.append(seconds)
        if len(calls) > 3:
            raise asyncio.CancelledError
        await asyncio.sleep(0)

    svc._sleep = sleep
    with pytest.raises(asyncio.CancelledError):
        await svc.run(first_delay=1, interval=2)
    assert backend.checks == []           # domyślnie wyłączone: żadnego zapytania
    svc.set_settings({"enabled": True, "sources": ["vendors"]})
    svc.periodic = lambda: False          # update_check: false
    calls.clear()
    with pytest.raises(asyncio.CancelledError):
        await svc.run(first_delay=1, interval=2)
    assert backend.checks == []
    svc.periodic = lambda: True
    calls.clear()
    with pytest.raises(asyncio.CancelledError):
        await svc.run(first_delay=1, interval=2)
    assert backend.checks and all(ask is False for _n, _s, ask in backend.checks)


# --- aktualizacja -----------------------------------------------------------------------------------


async def test_install_progress_and_success(tmp_path):
    svc, backend = make(path=tmp_path / zu.FILE_NAME)
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    await svc.check(BULB)
    backend.gate = asyncio.Event()
    events: list[Any] = []
    svc.listeners.append(lambda e, d: events.append((e, d)))
    ticks = iter(range(1000, 2000, 5))
    svc._clock = lambda: float(next(ticks))
    job = await svc.start(BULB)
    await asyncio.sleep(0.05)
    assert job.progress == 50.0 and job.sent == 150_000 and job.speed and job.eta is not None
    assert svc.view()["job"]["node_id"] == str(BULB)
    with pytest.raises(ZigbeeUpdateError, match="naraz"):
        await svc.start(SENSOR)
    backend.gate.set()
    await wait_idle(svc)
    result = svc.history[-1]
    assert result.ok and "0x21116780" in result.message and events[-1] == ("result", result)
    assert backend.installs == [(BULB, NEW.version)]


async def test_retry_after_interrupted_transfer_then_failure():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.script = [ZigbeeUpdateError("urządzenie przestało pobierać przy 40%", retry=True),
                      ZigbeeUpdateError("urządzenie przerwało aktualizację", retry=True),
                      ZigbeeUpdateError("urządzenie odrzuciło plik jako nieprawidłowy")]
    await svc.start(BULB)
    await wait_idle(svc)
    assert len(backend.installs) == 3
    assert svc.history[-1].ok is False and "nieprawidłowy" in svc.history[-1].message


async def test_no_retry_for_refusal_and_unconfirmed_version():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.script = [ZigbeeUpdateError("urządzenie nie przyjęło pliku")]
    await svc.start(BULB)
    await wait_idle(svc)
    assert len(backend.installs) == 1 and not svc.history[-1].ok
    backend.script = [ZigbeeUpdateError("plik przesłany, ale nowej wersji nie udało się odczytać", after_transfer=True)]
    await svc.start(BULB)
    await wait_idle(svc)
    assert len(backend.installs) == 2 and "sprawdź wersję później" in svc.history[-1].message
    backend.script = [None]
    await svc.start(BULB)
    await wait_idle(svc)
    assert svc.history[-1].ok and "jeszcze nie odczytano" in svc.history[-1].message
    backend.script = [0x21116770]
    await svc.start(BULB)
    await wait_idle(svc)
    assert not svc.history[-1].ok and "zgłasza wersję 0x21116770" in svc.history[-1].message


async def test_cancel_during_transfer():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.gate = asyncio.Event()
    await svc.start(BULB)
    await asyncio.sleep(0.02)
    svc.cancel()
    await wait_idle(svc)
    assert svc.history[-1].ok is False and "przerwana w panelu" in svc.history[-1].message
    with pytest.raises(ZigbeeUpdateError, match="nie ma bieżącej"):
        svc.cancel()


async def test_cancel_refused_after_whole_file_sent():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    await svc.start(BULB)
    job = svc.job
    svc._progress(job, 300_000, 300_000)
    with pytest.raises(ZigbeeUpdateError, match="nie da się przerwać"):
        svc.cancel()
    await wait_idle(svc)


async def test_start_refusals():
    svc, backend = make()
    with pytest.raises(ZigbeeUpdateError, match="nie mają nowszej"):
        await svc.start(BULB)                # sprawdzanie wyłączone - brak oferty
    backend.rows[BULB]["available"] = False
    with pytest.raises(ZigbeeUpdateError, match="niedostępne"):
        await svc.start(BULB, local=True)
    backend.rows[BULB]["available"] = True
    with pytest.raises(ZigbeeUpdateError, match="nie ma wgranego"):
        await svc.start(BULB, local=True)
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.offer = Offer(version=0x21116770, source="z2m", source_label="x")
    with pytest.raises(ZigbeeUpdateError, match="ma już wersję"):
        await svc.start(BULB)               # ta sama wersja: łącznik nie wysyła ponownie
    assert backend.installs == []


async def test_network_down_mid_update_waits_then_fails():
    svc, backend = make()
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.script = [ZigbeeUpdateError("nie udało się dostarczyć wiadomości", retry=True)]
    backend.gate = asyncio.Event()
    await svc.start(BULB)
    await asyncio.sleep(0.02)
    svc.state["running"] = False  # type: ignore[attr-defined]
    backend.gate.set()
    await wait_idle(svc)
    assert "nie wróciła" in svc.history[-1].message and len(backend.installs) == 1


async def test_bridge_restart_mid_update_lands_in_history(tmp_path):
    path = tmp_path / zu.FILE_NAME
    svc, backend = make(path=path)
    svc.set_settings({"enabled": True, "sources": ["z2m"]})
    backend.gate = asyncio.Event()
    await svc.start(BULB)
    await asyncio.sleep(0.02)
    await svc.stop()                       # zatrzymanie łącznika: zlecenie zostaje w pliku
    assert json.loads(path.read_text())["job"]["node_id"] == BULB
    again, _ = make(path=path)
    assert again.job is None
    assert again.history[-1].ok is False and "uruchomił się ponownie" in again.history[-1].message
    assert json.loads(path.read_text())["job"] is None


async def test_local_file_upload_and_install():
    svc, backend = make()
    with pytest.raises(ZigbeeUpdateError, match="nie jest plikiem|to nie jest"):
        svc.upload(BULB, b"zle dane")
    offer = svc.upload(BULB, b"\x1e\xf1\xee\x0b" + b"\0" * 100, "fw.ota")
    row = next(r for r in svc.view()["devices"] if r["node_id"] == str(BULB))
    assert row["local"]["version_string"] == "0x21116790" and row["local"]["file_name"] == "fw.ota"
    await svc.start(BULB, local=True)
    await wait_idle(svc)
    assert backend.installs == [(BULB, offer.version)] and svc.history[-1].ok
    assert backend.removed == [BULB]       # po udanej aktualizacji plik właściciela znika


# --- panel ------------------------------------------------------------------------------------------


class FakeZigbee:
    """Usługa Zigbee dla Managera: tylko to, czego używają aktualizacje i widok stanu."""

    enabled = True
    running = True
    gateway = None

    def status(self) -> dict[str, Any]:
        return {"enabled": True, "state": "running"}

    def _devices(self) -> list[Any]:
        return []


def manager_with_zigbee(tmp_path) -> tuple[Manager, FakeOtaBackend]:
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m", data_dir=tmp_path)
    manager.attach_zigbee(FakeZigbee())
    backend = FakeOtaBackend()
    manager.zigbee_updates.backend = backend
    manager.zigbee_updates._sleep = no_sleep
    return manager, backend


async def test_api_flow_and_merge_with_matter(tmp_path):
    manager, backend = manager_with_zigbee(tmp_path)
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        data = await (await client.get("/api/device-updates")).json()
        assert data["zigbee"]["enabled"] is False and [o["id"] for o in data["zigbee"]["source_options"]] == ["vendors", "zigpy", "z2m"]
        assert {d["kind"] for d in data["devices"]} == {"zigbee"}
        r = await client.post("/api/device-updates/zigbee", json={"enabled": True, "sources": ["z2m"]})
        assert r.status == 200 and (await r.json())["zigbee"]["sources"] == ["z2m"]
        assert (await client.post("/api/device-updates/zigbee", json={"sources": ["inne"]})).status == 400
        r = await client.post("/api/device-updates/check", json={"node_id": str(BULB)})
        assert r.status == 200
        assert next(d for d in (await r.json())["devices"] if d["node_id"] == str(BULB))["offer"]["version"] == NEW.version
        state = await (await client.get("/api/state")).json()
        assert state["device_updates"]["available_count"] == 1
        assert (await client.post(f"/api/device-updates/{BULB}/start", json={})).status == 400
        backend.gate = asyncio.Event()
        r = await client.post(f"/api/device-updates/{BULB}/start", json={"confirm": True})
        assert r.status == 200 and (await r.json())["zigbee"]["job"]["target_string"] == "0x21116780"
        r = await client.post("/api/device-updates/cancel", json={})
        assert r.status == 200
        await wait_idle(manager.zigbee_updates)
        data = await (await client.get("/api/device-updates")).json()
        assert data["history"][0]["kind"] == "zigbee" and "przerwana" in data["history"][0]["message"]
        assert (await client.post("/api/device-updates/cancel", json={})).status == 400
    finally:
        await client.close()


async def test_api_file_upload_rules(tmp_path):
    manager, backend = manager_with_zigbee(tmp_path)
    client = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)), headers=PANEL_AUTH)
    await client.start_server()
    try:
        url = f"/api/device-updates/{BULB}/file"
        ota = b"\x1e\xf1\xee\x0b" + b"\0" * 200
        # tylko jako application/octet-stream
        assert (await client.post(url, data=ota, headers={"Content-Type": "text/plain"})).status == 415
        big = b"\0" * (5 * 1024 * 1024 + 1)
        r = await client.post(url, data=big, headers={"Content-Type": "application/octet-stream"})
        assert r.status == 400 and "za duży" in (await r.json())["error"]
        r = await client.post(url, data=b"zle", headers={"Content-Type": "application/octet-stream"})
        assert r.status == 400
        r = await client.post(url, data=ota, headers={"Content-Type": "application/octet-stream", "X-File-Name": "moj%20plik.ota"})
        body = await r.json()
        assert r.status == 200 and body["file"]["file_name"] == "moj plik.ota"
        r = await client.post(f"/api/device-updates/{BULB}/file-remove", json={})
        assert r.status == 200 and backend.removed == [BULB]
        r = await client.post("/api/device-updates/12/file", data=ota, headers={"Content-Type": "application/octet-stream"})
        assert r.status == 400 and "tylko dla urządzeń Zigbee" in (await r.json())["error"]
    finally:
        await client.close()


async def test_api_read_only_and_login(tmp_path):
    manager, backend = manager_with_zigbee(tmp_path)
    readonly = TestClient(TestServer(create_app(manager, None)))
    await readonly.start_server()
    try:
        assert (await readonly.get("/api/device-updates")).status == 200   # podgląd
        for path, payload in (("/api/device-updates/zigbee", {"enabled": True}),
                              ("/api/device-updates/check", {"node_id": str(BULB)}),
                              (f"/api/device-updates/{BULB}/start", {"confirm": True}),
                              ("/api/device-updates/cancel", {})):
            assert (await readonly.post(path, json=payload)).status == 403
        r = await readonly.post(f"/api/device-updates/{BULB}/file", data=b"\x1e\xf1\xee\x0b" + b"\0" * 80,
                                headers={"Content-Type": "application/octet-stream"})
        assert r.status == 403
        assert backend.checks == [] and backend.local == {} and manager.zigbee_updates.settings.enabled is False
    finally:
        await readonly.close()
    locked = TestClient(TestServer(create_app(manager, PANEL_PASSWORD)))
    await locked.start_server()
    try:
        assert (await locked.get("/api/device-updates")).status == 401
        assert (await locked.post("/api/device-updates/zigbee", json={"enabled": True})).status == 401
    finally:
        await locked.close()


def test_manager_without_zigbee_has_no_zigbee_section(tmp_path):
    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "s.yaml", "s", "m")
    assert manager.device_updates_view()["zigbee"] is None

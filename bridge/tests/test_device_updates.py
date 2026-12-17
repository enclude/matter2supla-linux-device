# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacje urządzeń Matter: sprawdzanie, zlecenie i automat śledzenia z atrapą kontrolera."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from m2s_bridge import device_updates as du
from m2s_bridge.device_updates import DeviceUpdateError, DeviceUpdateService, Job, MatterBackend, advance, parse_offer
from m2s_bridge.matter_client import MatterError

OFFER = {
    "vid": 4476, "pid": 36867, "software_version": 16846080, "software_version_string": "1.1.0",
    "min_applicable_software_version": 0, "max_applicable_software_version": 16846079,
    "release_notes_url": "https://example.invalid/notes", "update_source": "main-net-dcl",
}


def bulb(available: bool = True, version: int = 16842752, text: str = "1.0.28", state: int | None = 1, **extra: Any) -> dict[str, Any]:
    attributes: dict[str, Any] = {"0/40/1": "IKEA of Sweden", "0/40/3": "KAJPLATS", "0/40/9": version, "0/40/10": text}
    if state is not None:
        attributes["0/42/2"] = state
        attributes["0/42/3"] = None
    attributes.update(extra)
    return {"available": available, "attributes": attributes}


class FakeClient:
    def __init__(self, offer: Any = OFFER) -> None:
        self.offer = offer
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_update: MatterError | None = None

    async def command(self, command: str, *, timeout: float | None = None, **args: Any) -> Any:
        self.calls.append((command, args))
        if command == "check_node_update":
            return self.offer
        if command == "update_node":
            if self.fail_update:
                raise self.fail_update
            return self.offer
        raise AssertionError(command)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def service(nodes: dict[int, dict[str, Any]], client: FakeClient | None = None, path=None, clock=None, connected=True):
    client = client or FakeClient()
    state = {"connected": connected}

    async def no_sleep(_s: float) -> None:
        return None

    svc = DeviceUpdateService(MatterBackend(lambda: client), lambda: nodes, lambda: state["connected"], path,
                              clock=clock or Clock(), sleep=no_sleep)
    svc.label = lambda n: f"Żarówka {n}"
    return svc, client, state


def test_parse_offer_filters_old_versions_and_unsafe_urls():
    offer = parse_offer(OFFER, 16842752)
    assert offer is not None and offer.version_string == "1.1.0" and offer.source == "main-net-dcl"
    assert offer.release_notes_url == "https://example.invalid/notes"
    assert parse_offer(OFFER, 16846080) is None          # ta sama wersja
    assert parse_offer(None, 1) is None
    assert parse_offer({"software_version": "x"}, 1) is None
    assert parse_offer({**OFFER, "release_notes_url": "javascript:alert(1)"}, 1).release_notes_url is None
    assert parse_offer({"software_version": 5}, None).version_string == "5"


def test_check_uses_controller_command_and_stores_offer():
    svc, client, _ = service({3: bulb()})
    offer = asyncio.run(svc.check(3))
    assert offer.version == 16846080
    assert client.calls == [("check_node_update", {"node_id": 3})]
    view = svc.view()
    assert view["available_count"] == 1
    assert view["devices"][0]["offer"]["version_string"] == "1.1.0"
    assert view["devices"][0]["version"] == "1.0.28"


def test_check_refuses_device_without_requestor():
    svc, client, _ = service({3: bulb(state=None)})
    with pytest.raises(DeviceUpdateError, match="OTA Requestor"):
        asyncio.run(svc.check(3))
    assert client.calls == []
    assert svc.view()["devices"][0]["supported"] is False


def test_check_error_is_remembered():
    class Failing(FakeClient):
        async def command(self, command, *, timeout=None, **args):
            raise MatterError(10, "DCL unreachable")

    svc, _, _ = service({3: bulb()}, Failing())
    with pytest.raises(DeviceUpdateError, match="DCL unreachable"):
        asyncio.run(svc.check(3))
    assert "DCL unreachable" in svc.view()["devices"][0]["check_error"]


def test_check_all_notifies_once_per_version(tmp_path):
    nodes = {3: bulb(), 4: bulb(available=False), 5: bulb(state=None)}
    svc, client, _ = service(nodes, path=tmp_path / du.FILE_NAME)
    events: list[tuple[str, Any]] = []
    svc.listeners.append(lambda e, d: events.append((e, d)))
    found = asyncio.run(svc.check_all())
    assert [n for n, _ in found] == [3]            # niedostępne i bez OTA pominięte
    assert events == [("available", [("Żarówka 3", "1.1.0")])]
    asyncio.run(svc.check_all())
    assert len(events) == 1                         # ta sama wersja - bez drugiego powiadomienia
    # po restarcie łącznika zgłoszona wersja jest pamiętana
    svc2, _, _ = service(nodes, path=tmp_path / du.FILE_NAME)
    svc2.listeners.append(lambda e, d: events.append((e, d)))
    asyncio.run(svc2.check_all())
    assert len(events) == 1


def test_start_sends_update_node_with_target_version(tmp_path):
    svc, client, _ = service({3: bulb()}, path=tmp_path / du.FILE_NAME)
    job = asyncio.run(svc.start(3))
    assert client.calls[-1] == ("update_node", {"node_id": 3, "software_version": 16846080})
    assert job.from_string == "1.0.28" and job.target_string == "1.1.0"
    saved = json.loads((tmp_path / du.FILE_NAME).read_text())
    assert saved["job"]["node_id"] == 3
    with pytest.raises(DeviceUpdateError, match="naraz tylko jedna"):
        asyncio.run(svc.start(3))


def test_only_one_update_at_a_time_across_devices():
    svc, client, _ = service({3: bulb(), 4: bulb()})
    asyncio.run(svc.start(3))
    with pytest.raises(DeviceUpdateError, match="naraz tylko jedna"):
        asyncio.run(svc.start(4))
    assert [c for c, _ in client.calls].count("update_node") == 1


def test_start_refuses_when_other_device_downloads():
    svc, client, _ = service({3: bulb(), 4: bulb(state=4)})
    with pytest.raises(DeviceUpdateError, match="inne urządzenie"):
        asyncio.run(svc.start(3))
    assert not any(c == "update_node" for c, _ in client.calls)


@pytest.mark.parametrize(
    ("nodes", "connected", "message"),
    [
        ({3: bulb(available=False)}, True, "niedostępne"),
        ({3: bulb(state=4)}, True, "już się aktualizuje"),
        ({}, True, "nie ma takiego"),
        ({3: bulb()}, False, "brak połączenia"),
    ],
)
def test_start_refusals(nodes, connected, message):
    svc, client, _ = service(nodes, connected=connected)
    with pytest.raises(DeviceUpdateError, match=message):
        asyncio.run(svc.start(3))
    assert not any(c == "update_node" for c, _ in client.calls)


def test_start_without_offer_and_controller_refusal():
    svc, _, _ = service({3: bulb()}, FakeClient(offer=None))
    with pytest.raises(DeviceUpdateError, match="nie ma nowszej wersji"):
        asyncio.run(svc.start(3))
    client = FakeClient()
    client.fail_update = MatterError(11, "already running this or a newer version")
    svc, _, _ = service({3: bulb()}, client)
    with pytest.raises(DeviceUpdateError, match="odrzucił aktualizację"):
        asyncio.run(svc.start(3))
    assert svc.job is None


def make_job(**kw: Any) -> Job:
    base = dict(node_id=3, label="Żarówka", target_version=20, target_string="2.0", started=0.0,
                from_version=10, from_string="1.0")
    base.update(kw)
    return Job(**base)


def test_advance_full_success_path():
    job = make_job()
    assert advance(job, bulb(version=10, state=1), True, 10) is None
    assert job.phase.startswith("zlecona")
    assert advance(job, bulb(version=10, state=2), True, 20) is None
    assert advance(job, bulb(version=10, state=4, **{"0/42/3": 42}), True, 30) is None
    assert job.phase == "pobiera plik" and job.progress == 42
    assert advance(job, bulb(version=10, state=5), True, 300) is None
    assert advance(job, bulb(available=False, version=10, state=5), True, 310) is None   # restart po wgraniu
    assert "uruchamia się ponownie" in job.phase
    result = advance(job, bulb(version=20, text="2.0", state=1), True, 400)
    assert result.ok and result.to_string == "2.0" and result.from_string == "1.0"


def test_advance_device_never_starts():
    job = make_job()
    assert advance(job, bulb(version=10), True, du.START_TIMEOUT_SEC - 1) is None
    result = advance(job, bulb(version=10), True, du.START_TIMEOUT_SEC + 1)
    assert not result.ok and "nie zaczęło" in result.message


def test_advance_aborted_download_returns_to_idle():
    job = make_job()
    advance(job, bulb(version=10, state=4), True, 10)
    assert advance(job, bulb(version=10, state=1), True, 20) is None      # krótka przerwa jest dozwolona
    assert advance(job, bulb(version=10, state=4), True, 60) is None      # zaczęło ponownie samo
    assert job.idle_since is None
    advance(job, bulb(version=10, state=1), True, 100)
    result = advance(job, bulb(version=10, state=1), True, 100 + du.IDLE_AFTER_ACTIVITY_SEC + 1)
    assert not result.ok and "przerwało" in result.message and "1.0.28" in result.message


def test_advance_unavailable_too_long():
    job = make_job()
    assert advance(job, bulb(available=False, version=10), True, 10) is None
    assert advance(job, bulb(available=False, version=10), True, 10 + du.UNAVAILABLE_LIMIT_SEC - 1) is None
    result = advance(job, bulb(available=False, version=10), True, 10 + du.UNAVAILABLE_LIMIT_SEC + 1)
    assert not result.ok and "niedostępne" in result.message


def test_advance_controller_restart_mid_update():
    job = make_job()
    advance(job, bulb(version=10, state=4), True, 10)
    assert advance(job, None, False, 20) is None                          # brak połączenia: czekamy
    assert "kontrolerem" in job.phase
    # po powrocie urządzenie zgłasza bezczynność - przerwane pobieranie
    assert advance(job, bulb(version=10, state=1), True, 40) is None
    result = advance(job, bulb(version=10, state=1), True, 40 + du.IDLE_AFTER_ACTIVITY_SEC + 1)
    assert not result.ok
    # a jeśli zdążyło wgrać - sukces po nowej wersji
    job = make_job()
    advance(job, bulb(version=10, state=5), True, 10)
    advance(job, None, False, 20)
    assert advance(job, bulb(version=20, state=1), True, 90).ok


def test_advance_node_removed_and_total_limit():
    assert "zniknęło" in advance(make_job(), None, True, 5).message
    job = make_job()
    advance(job, bulb(version=10, state=4), True, 10)
    assert "godzin" in advance(job, bulb(version=10, state=4), True, du.TOTAL_LIMIT_SEC + 1).message


def test_tick_finishes_job_and_emits_result(tmp_path):
    nodes = {3: bulb()}
    clock = Clock()
    svc, _, _ = service(nodes, path=tmp_path / du.FILE_NAME, clock=clock)
    events: list[tuple[str, Any]] = []
    svc.listeners.append(lambda e, d: events.append((e, d)))
    asyncio.run(svc.start(3))
    nodes[3] = bulb(state=4, **{"0/42/3": 10})
    svc.tick()
    assert svc.view()["job"]["progress"] == 10
    nodes[3] = bulb(version=16846080, text="1.1.0")
    clock.now += 600
    svc.tick()
    assert svc.job is None
    assert events[-1][0] == "result" and events[-1][1].ok
    view = svc.view()
    assert view["history"][0]["to_string"] == "1.1.0"
    assert view["devices"][0]["offer"] is None         # stare sprawdzenie zapomniane po aktualizacji
    saved = json.loads((tmp_path / du.FILE_NAME).read_text())
    assert saved["job"] is None and saved["history"][0]["ok"] is True


def test_job_survives_bridge_restart(tmp_path):
    nodes = {3: bulb()}
    svc, _, _ = service(nodes, path=tmp_path / du.FILE_NAME)
    asyncio.run(svc.start(3))
    again, _, _ = service(nodes, path=tmp_path / du.FILE_NAME)
    assert again.job is not None and again.job.target_version == 16846080
    again.forget()
    assert again.job is None and "przerwane" in again.history[-1].message


def test_corrupt_state_file_does_not_stop_service(tmp_path):
    path = tmp_path / du.FILE_NAME
    path.write_text("{nie json")
    svc, _, _ = service({3: bulb()}, path=path)
    assert svc.error and svc.job is None


def test_eligible_filter_hides_other_transports():
    svc, _, _ = service({3: bulb(), (1 << 64) + 5: bulb()})
    svc.eligible = lambda n: n < (1 << 64)
    assert [d["node_id"] for d in svc.view()["devices"]] == ["3"]

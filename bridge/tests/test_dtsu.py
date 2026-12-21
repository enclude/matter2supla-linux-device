# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import asyncio
import gzip
import json
import stat
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m2s_bridge import dtsu

IP = "192.168.254.140"


def payload():
    row = {
        "em_Type": "DTSU666CT", "em_Status": "OK", "em_RdTime": "23:59:58",
        "em_Queries": "7", "em_TotErr": "3", "em_Freq": "50.0", "em_Pt": "-705.25",
        "em_ImpEp": "183.75", "em_ExpEp": "24.5", "em_CT": "60",
        "em_ImpEq": "914.5", "em_ExpEq": "102.2",
    }
    for i, phase in enumerate("abc", start=1):
        row.update({f"em_U{phase}": str(220 + i), f"em_I{phase}": i,
                    f"em_P{phase}": -i * 100, f"em_PF{phase}": -i / 10})
    return {"data": {"tblDTSU": [row]}, "info": {"private": "ignored"}}


@pytest.mark.parametrize("order", dtsu.ORDERS)
def test_parser_preserves_phase_sets_and_meter_totals(order):
    sample = dtsu.parse_reading(payload(), order)
    for letter, phase in zip(order, sample.phases, strict=True):
        i = "ABC".index(letter) + 1
        assert phase == dtsu.Phase(letter, 220 + i, i, -i * 100, -i / 10)
    assert sample.model == "DTSU666CT"
    assert sample.frequency == 50
    assert sample.power == -705.25
    assert sample.import_kwh == 183.75
    assert sample.export_kwh == 24.5
    message = json.loads(sample.payload())
    assert len(message) == 13 and message["frequency"] == 50.0
    assert json.loads(sample.payload(energy_on_l3=True)) == {
        **message, "import_kwh": 183.75, "export_kwh": 24.5,
    }
    for number, phase in enumerate(sample.phases, 1):
        assert message[f"voltage_{number}"] == phase.voltage
        assert message[f"current_{number}"] == phase.current
        assert message[f"power_active_{number}"] == phase.power
        assert message[f"power_factor_{number}"] == phase.power_factor


@pytest.mark.parametrize(("key", "value"), [
    ("em_Ua", None), ("em_Ib", ""), ("em_Ub", "NaN"), ("em_PFb", "-1.01"),
    ("em_Ua", "655.351"), ("em_Ic", 655.351), ("em_Ub", "-0.01"), ("em_Ib", -0.01),
    ("em_Freq", "50 Hz"), ("em_Pt", "1e309"), ("em_Pa", True), ("em_ImpEp", "-0.5"),
    ("em_ExpEp", "NaN"), ("em_ExpEp", None), ("em_ExpEp", -0.5), ("em_ImpEp", 10**12 + 1),
    ("em_RdTime", "25:00:00"), ("em_Status", "BUSY"), ("em_Type", "inny"),
    ("em_Queries", "-1"), ("em_TotErr", "1.5"),
])
def test_parser_rejects_unusable_rows(key, value):
    data = payload()
    data["data"]["tblDTSU"][0][key] = value
    with pytest.raises(dtsu.DtsuError):
        dtsu.parse_reading(data)


def test_parser_accepts_supla_voltage_and_current_limits():
    data = payload()
    data["data"]["tblDTSU"][0].update(em_Ua="655.35", em_Ia=655.35, em_Ub="0", em_Ib=0)
    sample = dtsu.parse_reading(data)
    assert sample.phases[0].voltage == sample.phases[0].current == 655.35
    assert sample.phases[1].voltage == sample.phases[1].current == 0


@pytest.mark.parametrize("table", [[], [{}, {}], "row", [None]])
def test_parser_requires_one_row(table):
    with pytest.raises(dtsu.DtsuError):
        dtsu.parse_reading({"data": {"tblDTSU": table}})


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "169.254.1.2", "100.64.1.1", "172.32.0.1", "192.0.2.1",
    "localhost", "http://192.168.254.1", "192.168.254.1:8080", "::ffff:192.168.254.1", True,
])
def test_endpoint_requires_rfc1918_literal(ip):
    with pytest.raises(dtsu.DtsuError):
        dtsu.Endpoint(ip)


@pytest.mark.parametrize("path", [
    "", "/\r\nAuthorization: test", "//192.168.254.1", "http://192.168.254.1/public",
    "/public?query=1", "/public#fragment", "/foo/../public",
])
def test_endpoint_requires_plain_absolute_path(path):
    with pytest.raises(dtsu.DtsuError):
        dtsu.Endpoint(IP, path)


class FakeResponse:
    def __init__(self, chunks, *, status=200, headers=None, length=None):
        self.chunks = chunks
        self.status = status
        self.headers = headers or {}
        self.content_length = length
        self.content = self
        self.read_started = False

    async def iter_chunked(self, size):
        self.read_started = True
        for chunk in self.chunks:
            assert len(chunk) <= size
            yield chunk


def fake_http(monkeypatch, response, local_ip="127.0.0.1"):
    requests = []

    @asynccontextmanager
    async def get(url, **options):
        requests.append((url, options))
        yield response

    @asynccontextmanager
    async def client(**options):
        assert options["trust_env"] is False
        assert options["auto_decompress"] is False
        assert options["timeout"].total == dtsu.HTTP_TIMEOUT_SEC
        assert isinstance(options["cookie_jar"], dtsu.aiohttp.DummyCookieJar)
        yield SimpleNamespace(get=get)

    adapter = SimpleNamespace(ips=[SimpleNamespace(ip=local_ip)])
    monkeypatch.setattr(dtsu.ifaddr, "get_adapters", lambda: [adapter])
    monkeypatch.setattr(dtsu.aiohttp, "ClientSession", client)
    return requests


async def test_http_reads_json_without_redirects_or_proxy(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8080")
    monkeypatch.setenv("NO_PROXY", "")
    data = json.dumps(payload()).encode()
    requests = fake_http(monkeypatch, FakeResponse([data[:12], data[12:]]))
    sample = await dtsu.fetch(dtsu.Endpoint(IP, "/meter/public", "ACB"))
    assert sample.phases[1].letter == "C"
    assert requests == [(f"http://{IP}/meter/public", {
        "allow_redirects": False, "headers": {"Accept-Encoding": "identity"},
    })]


@pytest.mark.parametrize(("response", "message"), [
    (FakeResponse([], status=302, headers={"Location": "http://127.0.0.1/"}), "302"),
    (FakeResponse([], length=dtsu.MAX_BYTES + 1), "64 KiB"),
    (FakeResponse([b"x" * 8192] * 8 + [b"x"]), "64 KiB"),
    (FakeResponse([b'{"data":NaN}']), "JSON"),
])
async def test_http_rejects_unsuitable_response(monkeypatch, response, message):
    requests = fake_http(monkeypatch, response)
    with pytest.raises(dtsu.DtsuError, match=message):
        await dtsu.fetch(dtsu.Endpoint(IP))
    assert len(requests) == 1


async def test_http_rejects_gzip_before_reading_body(monkeypatch):
    compressed = gzip.compress(b"x" * (dtsu.MAX_BYTES + 1))
    response = FakeResponse([compressed], headers={"Content-Encoding": "gzip"}, length=len(compressed))
    fake_http(monkeypatch, response)
    with pytest.raises(dtsu.DtsuError, match="kompresją"):
        await dtsu.fetch(dtsu.Endpoint(IP))
    assert not response.read_started


async def test_http_rejects_bridge_address_before_opening_connection(monkeypatch):
    requests = fake_http(monkeypatch, FakeResponse([]), local_ip=IP)
    with pytest.raises(dtsu.DtsuError, match="adres bramki"):
        await dtsu.fetch(dtsu.Endpoint(IP))
    assert requests == []


async def test_settings_preview_save_and_reload(tmp_path, monkeypatch):
    calls = []

    async def changed():
        calls.append(service.reading())

    async def fetch(endpoint):
        if endpoint.path == "/broken":
            raise dtsu.DtsuError("Brak odpowiedzi")
        return dtsu.parse_reading(payload(), endpoint.order)

    monkeypatch.setattr(dtsu, "fetch", fetch)
    path = tmp_path / dtsu.FILE_NAME
    service = dtsu.DtsuService(path, changed)
    assert service.view()["enabled"] is False
    assert service.view()["id"] == dtsu.SOURCE_ID
    with pytest.raises(dtsu.DtsuError, match="Włącz obsługę"):
        await service.check(IP)

    await service.settings(True)
    prior = path.read_bytes()
    preview = await service.check(IP, order="ACB")
    assert preview["reading"]["phases"][1]["letter"] == "C"
    assert path.read_bytes() == prior
    assert service.view()["configured"] is False
    await service.save(IP, order="ACB")
    assert service.reading() is None
    assert service.view()["reading"]["model"] == "DTSU666CT"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    saved = path.read_bytes()
    with pytest.raises(dtsu.DtsuError, match="Brak odpowiedzi"):
        await service.save(IP, path="/broken")
    assert path.read_bytes() == saved
    assert service.source_revision == 1
    await service.save(IP, order="BAC")
    assert service.source_revision == 1
    await service.save(IP, "/alternate", "BAC")
    assert service.source_revision == 2
    restarted = dtsu.DtsuService(path, changed)
    assert restarted.source_revision == 2
    assert restarted.view()["enabled"] is True
    assert restarted.view()["configured"] is True
    assert restarted.view()["id"] == dtsu.SOURCE_ID
    assert restarted.view()["path"] == "/alternate"
    assert restarted.view()["order"] == "BAC"
    assert restarted.reading() is None
    assert calls == [None] * 4


def test_energy_publication_requires_explicit_boolean_in_saved_settings(tmp_path):
    settings = tmp_path / dtsu.FILE_NAME
    old = {"enabled": True, "endpoint": {"ip": IP, "order": "ACB"}, "source_revision": 9}
    settings.write_text(json.dumps(old))
    state = dtsu.DtsuService(settings, AsyncMock()).view()
    assert state["enabled"] and not state["energy_on_l3"]
    settings.write_text(json.dumps({**old, "energy_on_l3": "false"}))
    state = dtsu.DtsuService(settings, AsyncMock()).view()
    assert not state["enabled"] and not state["energy_on_l3"] and state["error"]


async def test_energy_outside_short_channel_range_preserves_local_reading(tmp_path, monkeypatch):
    sample = replace(dtsu.parse_reading(payload()), import_kwh=42_949_672.95999)
    monkeypatch.setattr(dtsu, "fetch", AsyncMock(return_value=sample))
    service = dtsu.DtsuService(tmp_path / dtsu.FILE_NAME, AsyncMock())
    await service.settings(True)
    await service.save(IP, energy_on_l3=True)
    assert json.loads(sample.payload(energy_on_l3=True))["import_kwh"] == sample.import_kwh
    sample = replace(sample, read_time="00:00:02", import_kwh=42_949_672.96)
    dtsu.fetch.return_value = sample
    assert service._live.accept(sample)
    assert service.reading() == sample and service.view()["online"]
    assert "zakres SUPLA" in service.view()["error"]
    assert sample.payload(energy_on_l3=True) == sample.payload()
    await service.save(IP, energy_on_l3=False)
    assert not service.view()["error"]
    with pytest.raises(dtsu.DtsuError, match="zakres SUPLA"):
        await service.save(IP, energy_on_l3=True)
    assert not service.energy_on_l3


async def test_freshness_ignores_queries_and_expires_then_recovers(tmp_path, monkeypatch):
    samples = asyncio.Queue()
    polled = asyncio.Queue()
    value = dtsu.parse_reading(payload())

    async def changed():
        samples.put_nowait(service.reading())

    async def fetch(_):
        polled.put_nowait(value)
        return value

    monkeypatch.setattr(dtsu, "fetch", fetch)
    monkeypatch.setattr(dtsu, "POLL_SEC", 0.005)
    monkeypatch.setattr(dtsu, "EXPIRE_SEC", 0.06)
    service = dtsu.DtsuService(tmp_path / dtsu.FILE_NAME, changed)
    await service.settings(True)
    await service.save(IP)
    assert samples.get_nowait() is None
    assert samples.get_nowait() is None
    assert polled.get_nowait() == value

    task = asyncio.create_task(service.run())
    try:
        value = replace(value, queries=26, total_errors=5)
        assert await asyncio.wait_for(polled.get(), 1) == value
        await asyncio.sleep(0)
        assert samples.empty()
        assert service.view()["error_increase"] == 2
        assert service.view()["queries"] == 26

        value = replace(value, read_time="00:00:01", queries=2, total_errors=0)
        assert await asyncio.wait_for(samples.get(), 1) == value
        first_seen = service.view()["last_seen"]
        assert first_seen is not None
        value = replace(value, queries=42)
        assert await asyncio.wait_for(samples.get(), 1) is None
        assert service.reading() is None
        assert not service.view()["online"]
        assert service.view()["last_seen"] == first_seen
        assert service.view()["error_increase"] == 2

        value = replace(value, read_time="00:00:02")
        assert await asyncio.wait_for(samples.get(), 1) == value
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def test_disabling_cancels_pending_preview(tmp_path, monkeypatch):
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def changed():
        pass

    async def fetch(_):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    monkeypatch.setattr(dtsu, "fetch", fetch)
    service = dtsu.DtsuService(tmp_path / dtsu.FILE_NAME, changed)
    await service.settings(True)
    check = asyncio.create_task(service.check(IP))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        await service.settings(False)
        with pytest.raises(dtsu.DtsuError, match="Włącz obsługę"):
            await asyncio.wait_for(check, 1)
        assert stopped.is_set()
    finally:
        if not check.done():
            check.cancel()
            with suppress(asyncio.CancelledError):
                await check


async def test_disabling_discards_late_poll_and_serializes_http(tmp_path, monkeypatch):
    polled = asyncio.Event()
    cancelled = asyncio.Event()
    sample = dtsu.parse_reading(payload())
    attempts = 0

    async def changed():
        assert service.reading() is None

    async def fetch(_):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return sample
        polled.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            return replace(sample, read_time="00:00:01")

    monkeypatch.setattr(dtsu, "fetch", fetch)
    service = dtsu.DtsuService(tmp_path / dtsu.FILE_NAME, changed)
    await service.settings(True)
    await service.save(IP)
    task = asyncio.create_task(service.run())
    check = None
    try:
        await asyncio.wait_for(polled.wait(), 1)
        check = asyncio.create_task(service.check(IP))
        await asyncio.sleep(0)
        assert attempts == 2
        await service.settings(False)
        await asyncio.wait_for(cancelled.wait(), 1)
        with pytest.raises(dtsu.DtsuError, match="Włącz obsługę"):
            await asyncio.wait_for(check, 1)
        assert attempts == 2
        assert service.reading() is None
        assert service.view()["reading"] is None
        assert service.view()["configured"] is True
    finally:
        task.cancel()
        if check is not None and not check.done():
            check.cancel()
        with suppress(asyncio.CancelledError):
            await task

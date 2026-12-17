# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""zigbee_ota.py z prawdziwą biblioteką zigpy: dostawcy plików z indeksem na lokalnym serwerze HTTP,
bezpieczne pobieranie (HTTPS, przekierowania, limity), pamięć podręczna, plik właściciela i przesyłanie
(atrapa urządzenia zigpy z `update_firmware`). Bez zigpy test jest pomijany."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

pytest.importorskip("zigpy")

import zigpy.ota.manager  # noqa: E402
from zigpy.ota.image import ElementTagId, FieldControl, HeaderString, OTAImage, OTAImageHeader, SubElement  # noqa: E402
from zigpy.zcl import foundation  # noqa: E402
from zigpy.zcl.clusters.general import Ota  # noqa: E402

from m2s_bridge import zigbee_ota as zo  # noqa: E402
from m2s_bridge.config import zigbee_key  # noqa: E402
from m2s_bridge.zigbee_updates import Offer, ZigbeeUpdateError  # noqa: E402

from zigbee_fakes import BULB_IEEE  # noqa: E402

MANUF, IMAGE_TYPE, CURRENT, NEWER = 0x1277, 0x0134, 0x21116770, 0x21116780
NODE = zigbee_key(BULB_IEEE)


def ota_bytes(version: int = NEWER, manufacturer: int = MANUF, image_type: int = IMAGE_TYPE, payload: int = 1000,
              destination: Any = None) -> bytes:
    control = FieldControl(0)
    extra: dict[str, Any] = {}
    length = 56
    if destination is not None:
        control = FieldControl.DEVICE_SPECIFIC_FILE_PRESENT
        extra["upgrade_file_destination"] = destination
        length += 8
    sub = SubElement(tag_id=ElementTagId.UPGRADE_IMAGE, data=b"\xaa" * payload)
    header = OTAImageHeader(upgrade_file_id=OTAImageHeader.MAGIC_VALUE, header_version=0x0100, header_length=length,
                            field_control=control, manufacturer_id=manufacturer, image_type=image_type,
                            file_version=version, stack_version=2, header_string=HeaderString("Synthetic OTA"),
                            image_size=length + 6 + payload, **extra)
    return OTAImage(header=header, subelements=[sub]).serialize()


def query(version: int = CURRENT, manufacturer: int = MANUF, image_type: int = IMAGE_TYPE) -> Any:
    return Ota.QueryNextImageCommand(field_control=Ota.QueryNextImageCommand.FieldControl(0),
                                     manufacturer_code=manufacturer, image_type=image_type,
                                     current_file_version=version)


class FakeOtaCluster:
    ImageNotifyCommand = Ota.ImageNotifyCommand

    def __init__(self, device: "FakeZigpyDevice") -> None:
        self.device = device
        self.notified = 0

    async def image_notify(self, **kwargs: Any) -> None:
        self.notified += 1
        if self.device.answers:
            self.device.last_query = query(self.device.version)

    def get(self, attr: int, default: Any = None) -> Any:
        return self.device.version if attr == 0x0002 and self.device.last_query else default


class FakeEp:
    def __init__(self, out: dict[int, Any]) -> None:
        self.in_clusters: dict[int, Any] = {}
        self.out_clusters = out


class FakeZigpyDevice:
    """Urządzenie zigpy: zapytanie Query Next Image i scenariusz `update_firmware`."""

    def __init__(self, with_ota: bool = True) -> None:
        self.model, self.manufacturer, self.manufacturer_id = "ZBEK-X", "Synthetic", MANUF
        self.version = CURRENT
        self.answers = True
        self.last_query: Any = None
        self.endpoints = {1: FakeEp({0x19: FakeOtaCluster(self)} if with_ota else {})}
        self.result: Any = foundation.Status.SUCCESS
        self.stop_at: float | None = None
        self.raise_after: BaseException | None = None
        self.images: list[Any] = []

    def get_last_ota_query_cmd(self) -> Any:
        return self.last_query

    async def update_firmware(self, image: Any, progress_callback: Any = None, force: bool = False) -> Any:
        assert force is False
        self.images.append(image)
        data = image.firmware.serialize()
        total = len(data)
        sent = 0
        while sent < total:
            sent = min(total, sent + 50)
            if self.stop_at is not None and sent / total >= self.stop_at:
                return self.result
            progress_callback(sent, total, 100 * sent / total)
            await asyncio.sleep(0)
        if self.raise_after is not None:
            raise self.raise_after
        if self.result == foundation.Status.SUCCESS:
            self.version = image.firmware.header.file_version
            self.last_query = query(self.version)
        return self.result


class FakeZha:
    def __init__(self, zdev: FakeZigpyDevice, mains: bool = True) -> None:
        self.ieee, self.device, self.is_mains_powered = BULB_IEEE, zdev, mains
        self.available, self.manufacturer, self.model = True, zdev.manufacturer, zdev.model


class FakeService:
    def __init__(self, devices: list[FakeZha]) -> None:
        self.gateway = type("Gw", (), {"application_controller": object()})()
        self.devices = devices

    def _devices(self) -> list[FakeZha]:
        return self.devices

    def _down(self, ieee: str) -> bool:
        return False


class IndexServer:
    """Indeks Koenkk (format z2m) i pliki na lokalnym serwerze HTTP."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.index: list[dict[str, Any]] = []
        self.hits: list[str] = []
        app = web.Application()
        app.router.add_get("/index.json", self._index)
        app.router.add_get("/files/{name}", self._file)
        app.router.add_get("/redirect", self._redirect)
        app.router.add_get("/loop", self._loop)
        app.router.add_get("/big", self._big)
        self.server = TestServer(app, host="127.0.0.1")

    async def _index(self, request: web.Request) -> web.Response:
        self.hits.append("index")
        return web.json_response(self.index)

    async def _file(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        self.hits.append(name)
        if name not in self.files:
            raise web.HTTPNotFound()
        return web.Response(body=self.files[name], content_type="application/octet-stream")

    async def _redirect(self, request: web.Request) -> web.Response:
        raise web.HTTPFound(request.query["to"])

    async def _loop(self, request: web.Request) -> web.Response:
        raise web.HTTPFound("/loop")

    async def _big(self, request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse()   # bez Content-Length (chunked)
        await response.prepare(request)
        for _ in range(64):
            await response.write(b"\0" * 65536)
        return response

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.server.port}{path}"

    def add(self, data: bytes, name: str = "fw.ota", **overrides: Any) -> None:
        from zigpy.ota.image import parse_ota_image

        header = parse_ota_image(data)[0].header
        self.files[name] = data
        entry = {"fileVersion": int(header.file_version), "fileSize": len(data), "manufacturerCode": int(header.manufacturer_id),
                 "imageType": int(header.image_type), "sha512": hashlib.sha512(data).hexdigest(),
                 "url": self.url(f"/files/{name}"), "releaseNotes": "Poprawki stabilności"}
        entry.update(overrides)
        self.index.append(entry)


@pytest.fixture
async def index_server():
    server = IndexServer()
    await server.server.start_server()
    try:
        yield server
    finally:
        await server.server.close()


def backend_for(server: IndexServer, tmp_path, zdev: FakeZigpyDevice | None = None, mains: bool = True):
    zdev = zdev or FakeZigpyDevice()
    fetcher = zo.SafeFetcher(allow_http_hosts=frozenset({"127.0.0.1"}))
    backend = zo.ZigpyOtaBackend(FakeService([FakeZha(zdev, mains)]), tmp_path / "zigbee-ota", fetcher,
                                 provider_urls={"z2m": server.url("/index.json")})
    backend.ask_wait = 0.5
    return backend, zdev


# --- pobieranie ---------------------------------------------------------------------------------------


async def test_fetcher_rejects_plain_http_and_bad_redirects(index_server):
    strict = zo.SafeFetcher()
    with pytest.raises(zo.FetchError, match="tylko https"):
        await strict.get(index_server.url("/index.json"), limit=1000, timeout=5)
    fetcher = zo.SafeFetcher(allow_http_hosts=frozenset({"127.0.0.1"}))
    index_server.files["a"] = b"ok"
    assert await fetcher.get(index_server.url("/redirect?to=/files/a"), limit=100, timeout=5) == b"ok"
    with pytest.raises(zo.FetchError, match="tylko https"):   # przekierowanie na http innego hosta
        await fetcher.get(index_server.url("/redirect?to=http://example.invalid/x"), limit=100, timeout=5)
    with pytest.raises(zo.FetchError, match="przekierowań"):
        await fetcher.get(index_server.url("/loop"), limit=100, timeout=5)
    with pytest.raises(zo.FetchError, match="HTTP 404"):
        await fetcher.get(index_server.url("/files/brak"), limit=100, timeout=5)


async def test_fetcher_size_limits(index_server):
    fetcher = zo.SafeFetcher(allow_http_hosts=frozenset({"127.0.0.1"}))
    index_server.files["b"] = b"x" * 5000
    with pytest.raises(zo.FetchError, match="za duży"):          # Content-Length
        await fetcher.get(index_server.url("/files/b"), limit=4000, timeout=5)
    with pytest.raises(zo.FetchError, match="za duży"):          # bez Content-Length, liczone w trakcie
        await fetcher.get(index_server.url("/big"), limit=1024 * 1024, timeout=10)


# --- sprawdzanie ----------------------------------------------------------------------------------------


async def test_check_finds_update_from_community_index(index_server, tmp_path):
    index_server.add(ota_bytes())
    backend, zdev = backend_for(index_server, tmp_path)
    offer, notes = await backend.check(NODE, ["z2m"], ask=True)
    assert zdev.endpoints[1].out_clusters[0x19].notified == 1   # Image Notify -> świeże zapytanie urządzenia
    assert offer is not None and offer.version == NEWER and offer.source == "z2m" and offer.community is True
    assert offer.source_label == "indeks Zigbee2MQTT" and offer.release_notes == "Poprawki stabilności"
    assert offer.manufacturer_id == MANUF and offer.image_type == IMAGE_TYPE and offer.size == len(ota_bytes())
    assert notes[0] == "producent 0x1277, typ obrazu 0x0134"
    # plik niezaufanego dostawcy pobrany już przy sprawdzaniu (zigpy porównuje nagłówek) i zapisany na dysk
    cached = list((tmp_path / "zigbee-ota" / "cache").iterdir())
    assert len(cached) == 1 and stat.S_IMODE(cached[0].stat().st_mode) == 0o600
    rows = backend.devices()
    assert rows[0]["supported"] and rows[0]["version"] == CURRENT and rows[0]["image_type"] == IMAGE_TYPE


async def test_check_none_other_manufacturer_and_older(index_server, tmp_path):
    index_server.add(ota_bytes(manufacturer=0x117C), name="ikea.ota")
    index_server.add(ota_bytes(version=CURRENT - 1), name="old.ota")
    backend, zdev = backend_for(index_server, tmp_path)
    zdev.last_query = query()                  # zapytanie zapamiętane wcześniej (baza zigpy)
    offer, notes = await backend.check(NODE, ["z2m"], ask=False)
    assert offer is None and any("nie nowsza" in n for n in notes)
    assert zdev.endpoints[1].out_clusters[0x19].notified == 0


async def test_check_drops_image_with_wrong_checksum(index_server, tmp_path):
    index_server.add(ota_bytes(), sha512="00" * 64)
    backend, _ = backend_for(index_server, tmp_path)
    offer, notes = await backend.check(NODE, ["z2m"], ask=True)
    assert offer is None and any("nie ma pliku" in n for n in notes)


async def test_check_header_mismatch_in_file_is_dropped(index_server, tmp_path):
    # indeks twierdzi, że plik jest dla tego urządzenia, a w nagłówku jest inny typ obrazu
    data = ota_bytes(image_type=0x9999)
    index_server.add(data, imageType=IMAGE_TYPE)
    backend, _ = backend_for(index_server, tmp_path)
    offer, notes = await backend.check(NODE, ["z2m"], ask=True)
    assert offer is None and any("typ obrazu 0x9999" in n for n in notes)


async def test_check_vendor_sources_skip_unknown_manufacturer(index_server, tmp_path):
    backend, _ = backend_for(index_server, tmp_path)
    offer, notes = await backend.check(NODE, ["vendors"], ask=True)
    assert offer is None and any("żadne z wybranych źródeł" in n for n in notes)
    assert index_server.hits == []            # IKEA, Ledvance, Sonoff - inni producenci, nikt nie był pytany


async def test_check_index_error_is_reported(index_server, tmp_path):
    backend, _ = backend_for(index_server, tmp_path)
    backend.provider_urls["z2m"] = index_server.url("/files/brak.json")
    offer, notes = await backend.check(NODE, ["z2m"], ask=True)
    assert offer is None and any(n.startswith("indeks Zigbee2MQTT: HTTP 404") for n in notes)


async def test_check_device_without_query_or_ota(index_server, tmp_path):
    backend, zdev = backend_for(index_server, tmp_path)
    zdev.answers = False
    with pytest.raises(ZigbeeUpdateError, match="nie zgłosiło"):
        await backend.check(NODE, ["z2m"], ask=True)
    backend2, _ = backend_for(index_server, tmp_path, FakeZigpyDevice(with_ota=False))
    assert backend2.devices()[0]["supported"] is False
    with pytest.raises(ZigbeeUpdateError, match="nie obsługuje"):
        await backend2.check(NODE, ["z2m"], ask=True)


# --- przesyłanie -----------------------------------------------------------------------------------------


async def test_install_success_with_progress(index_server, tmp_path):
    index_server.add(ota_bytes())
    backend, zdev = backend_for(index_server, tmp_path)
    offer, _ = await backend.check(NODE, ["z2m"], ask=True)
    seen: list[tuple[int, int]] = []
    installed = await backend.install(NODE, offer, lambda s, t: seen.append((s, t)))
    assert installed == NEWER and seen[-1][0] == seen[-1][1] and len(seen) > 10
    assert zigpy.ota.manager.MAX_TIME_WITHOUT_PROGRESS >= zo.STALL_SEC


@pytest.mark.parametrize("result, stop_at, retry, text", [
    (foundation.Status.TIMEOUT, 0.4, True, "przestało pobierać przy"),
    (foundation.Status.TIMEOUT, 0.0, True, "nie zaczęło pobierać"),
    (foundation.Status.ABORT, 0.5, True, "przerwało"),
    (foundation.Status.INVALID_IMAGE, None, False, "nieprawidłowy"),
    (foundation.Status.NO_IMAGE_AVAILABLE, 0.0, False, "nie przyjęło"),
])
async def test_install_failures(index_server, tmp_path, result, stop_at, retry, text):
    index_server.add(ota_bytes())
    backend, zdev = backend_for(index_server, tmp_path)
    offer, _ = await backend.check(NODE, ["z2m"], ask=True)
    zdev.result, zdev.stop_at = result, stop_at
    with pytest.raises(ZigbeeUpdateError, match=text) as caught:
        await backend.install(NODE, offer, lambda s, t: None)
    assert caught.value.retry is retry and caught.value.after_transfer is False


async def test_install_error_after_whole_file(index_server, tmp_path):
    index_server.add(ota_bytes())
    backend, zdev = backend_for(index_server, tmp_path)
    offer, _ = await backend.check(NODE, ["z2m"], ask=True)
    zdev.raise_after = TimeoutError()
    with pytest.raises(ZigbeeUpdateError) as caught:
        await backend.install(NODE, offer, lambda s, t: None)
    assert caught.value.after_transfer is True


async def test_install_needs_fresh_check(index_server, tmp_path):
    backend, _ = backend_for(index_server, tmp_path)
    stale = Offer(version=NEWER, source="z2m", source_label="x")
    with pytest.raises(ZigbeeUpdateError, match="nieaktualny"):
        await backend.install(NODE, stale, lambda s, t: None)


async def test_cached_image_reused_without_download(index_server, tmp_path):
    index_server.add(ota_bytes())
    backend, _ = backend_for(index_server, tmp_path)
    await backend.check(NODE, ["z2m"], ask=True)
    other, _ = backend_for(index_server, tmp_path)   # nowy menedżer (np. po restarcie sieci)
    index_server.hits.clear()
    offer, _ = await other.check(NODE, ["z2m"], ask=True)
    assert offer is not None and index_server.hits == ["index"]


def test_cache_prune_by_size_and_age(tmp_path, monkeypatch):
    cache = zo.ImageCache(tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(zo, "CACHE_MAX_BYTES", 2500)
    for i in range(4):
        path = tmp_path / "cache" / f"{i}.ota"
        path.write_bytes(b"x" * 1000)
        os.utime(path, (1_000_000 + i, 1_000_000 + i) if i == 0 else None)
    old = tmp_path / "cache" / "0.ota"
    os.utime(old, (0, 0))   # starszy niż 30 dni
    cache.prune()
    left = sorted(p.name for p in (tmp_path / "cache").iterdir())
    assert "0.ota" not in left and len(left) == 2


# --- plik właściciela -----------------------------------------------------------------------------------


async def test_local_file_validation(index_server, tmp_path):
    backend, zdev = backend_for(index_server, tmp_path)
    zdev.last_query = query()
    with pytest.raises(ZigbeeUpdateError, match="nie jest plikiem OTA|to nie jest plik OTA"):
        backend.read_local(NODE, b"\x1e\xf1\xee\x0b" + b"\x01" * 100, "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="za mały"):
        backend.read_local(NODE, b"abc", "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="za duży"):
        backend.read_local(NODE, b"\0" * (zo.IMAGE_MAX_BYTES + 1), "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="producenta 0x117c"):
        backend.read_local(NODE, ota_bytes(manufacturer=0x117C), "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="typ obrazu 0x0135"):
        backend.read_local(NODE, ota_bytes(image_type=0x0135), "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="nie jest nowsza"):
        backend.read_local(NODE, ota_bytes(version=CURRENT), "x.ota")
    from zigpy.types import EUI64
    with pytest.raises(ZigbeeUpdateError, match="innego egzemplarza"):
        backend.read_local(NODE, ota_bytes(destination=EUI64.convert("01:02:03:04:05:06:07:08")), "x.ota")
    assert backend.local_offer(NODE) is None
    offer = backend.read_local(NODE, ota_bytes(), "fw../../x.ota")
    assert offer.local and offer.version == NEWER and offer.header_string == "Synthetic OTA" and offer.file_name == "fw.._.._x.ota"
    path = tmp_path / "zigbee-ota" / "local" / (BULB_IEEE.replace(":", "") + ".ota")
    assert path.exists() and stat.S_IMODE(path.stat().st_mode) == 0o600
    again = backend.local_offer(NODE)
    assert again is not None and again.sha256 == offer.sha256 and again.file_name == offer.file_name
    installed = await backend.install(NODE, again, lambda s, t: None)
    assert installed == NEWER and zdev.images[-1].metadata.source == "plik lokalny"
    backend.remove_local(NODE)
    assert backend.local_offer(NODE) is None and not path.exists()


async def test_local_file_needs_device_query(index_server, tmp_path):
    backend, zdev = backend_for(index_server, tmp_path)
    with pytest.raises(ZigbeeUpdateError, match="nie zgłosiło jeszcze kodu producenta"):
        backend.read_local(NODE, ota_bytes(), "x.ota")


async def test_local_file_changed_after_confirmation(index_server, tmp_path):
    backend, zdev = backend_for(index_server, tmp_path)
    zdev.last_query = query()
    offer = backend.read_local(NODE, ota_bytes(), "x.ota")
    backend.read_local(NODE, ota_bytes(version=NEWER + 1), "x.ota")
    with pytest.raises(ZigbeeUpdateError, match="zmienił się"):
        await backend.install(NODE, offer, lambda s, t: None)

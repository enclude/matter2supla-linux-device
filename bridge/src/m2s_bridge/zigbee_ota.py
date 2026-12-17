# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Aktualizacje Zigbee na bibliotece `zigpy` (wersje sprawdzone: zigpy 2.5.2, zha 2.5.2).

Co daje `zigpy` (zigpy/ota/):
- dostawcy plików (`providers.py`): `ikea` (serwer IKEA, własny certyfikat główny), `ledvance`, `sonoff`,
  `zigpy_ota` (indeks zigpy-ota na GitHubie, dostawca „zaufany” - plik pobierany dopiero przy instalacji),
  `z2m` (indeks Koenkk/zigbee-OTA, sha512 i rozmiar z indeksu), `z2m_local`, `zigpy_local`, `zigpy_remote`,
  `advanced` (katalog plików); `salus`, `thirdreality`, `inovelli` to dziś puste zaślepki,
- dopasowanie pliku do urządzenia (`OtaImageWithMetadata.check_compatibility` / `check_version`):
  kod producenta i typ obrazu z zapytania urządzenia (Query Next Image), zakres wersji sprzętu, nazwy
  producenta i modelu z indeksu; pliki z dostawców niezaufanych są pobierane już przy sprawdzaniu, żeby
  porównać też nagłówek pliku; pliki o tej samej wersji i różnej treści są odrzucane (`_remove_colliding_images`),
- przesyłanie (`manager.py`, `Device.update_firmware`): odpowiedzi na prośby o bloki (najwyżej 50 B,
  mniej dla kilku producentów), czekanie na pierwszy blok do 180 s, potem do `MAX_TIME_WITHOUT_PROGRESS`
  bez postępu, na końcu do 60 s na potwierdzenie; po sukcesie odczyt nowej wersji i ponowne rozpoznanie.

Czego `zigpy` nie robi, a robi łącznik: limitów rozmiaru i przekierowań przy pobieraniu (zigpy czyta
odpowiedź w całości i idzie za każdym przekierowaniem), wyłącznie HTTPS, zapisu pobranych plików na dysk
i wyboru dostawców bez restartu sieci. Dlatego dostawcy są tu podklasami tych z `zigpy` z własnym
pobieraniem indeksu (`_SafeIndex`), a menedżer OTA (`M2sOta`) - podklasą `zigpy.ota.OTA` z własnym
pobieraniem pliku. Menedżer OTA aplikacji zigpy zostaje wyłączony (`ota.enabled: false` w zigbee.py),
więc ani zigpy, ani zha same nie pytają internetu i nie rozgłaszają Image Notify.

Encja aktualizacji `zha` (`zha/application/platforms/update.py`) to cienka nakładka na to samo
`Device.update_firmware` z listą obrazów z `check_cluster_for_ota` aplikacji; nie ma przerwania ani
wyboru dostawców, więc łącznik woła `update_firmware` sam (ta sama droga przesyłania).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import hashlib
import json
import logging
import os
import ssl
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp
import zigpy.ota
import zigpy.ota.manager
import zigpy.ota.providers as zp
from zigpy.ota import OtaImageWithMetadata
from zigpy.ota.image import parse_ota_image

from .config import ieee_of, is_zigbee, zigbee_key
from .zigbee_updates import SOURCES, Offer, ZigbeeUpdateError, version_hex

log = logging.getLogger(__name__)

USER_AGENT = "matter2supla"
OTA_CLUSTER = 0x0019
INDEX_MAX_BYTES = 8 * 1024 * 1024        # indeks Koenkk ma dziś ok. 0,7 MB
INDEX_MAX_ITEMS = 20000
IMAGE_MAX_BYTES = 5 * 1024 * 1024        # największy plik w indeksie Koenkk ma ok. 2,1 MB
LOCAL_MIN_BYTES = 64
MAX_REDIRECTS = 5
CONNECT_TIMEOUT_SEC = 15.0
INDEX_TIMEOUT_SEC = 60.0
IMAGE_TIMEOUT_SEC = 180.0
INDEX_TTL = datetime.timedelta(hours=1)  # „Sprawdź” częściej nie pobiera indeksu ponownie
CACHE_MAX_BYTES = 64 * 1024 * 1024
CACHE_MAX_AGE_SEC = 30 * 86400
ASK_WAIT_SEC = 12.0                      # po Image Notify urządzenie odpowiada zapytaniem zwykle w 1-5 s
STALL_SEC = 60                           # zigpy: 30 s bez postępu; pudełko Wi-Fi miewa dłuższe przerwy
NOTES_MAX = 2000

# Dostawcy dla źródeł z ustawień (zigbee_updates.SOURCES) i ich nazwy w panelu.
PROVIDERS: dict[str, tuple[tuple[str, type[zp.BaseOtaProvider]], ...]] = {
    "vendors": (("ikea", zp.Tradfri), ("ledvance", zp.Ledvance), ("sonoff", zp.Sonoff)),
    "zigpy": (("zigpy_ota", zp.ZigpyOtaProvider),),
    "z2m": (("z2m", zp.RemoteZ2MProvider),),
}
PROVIDER_LABELS = {"ikea": "IKEA", "ledvance": "Ledvance", "sonoff": "Sonoff", "zigpy_ota": "indeks zigpy-ota",
                   "z2m": "indeks Zigbee2MQTT"}


class FetchError(Exception):
    pass


def _describe(err: BaseException) -> str:
    if isinstance(err, (TimeoutError, asyncio.TimeoutError)):
        return "przekroczony czas"
    if isinstance(err, aiohttp.ClientConnectorError):
        return "brak połączenia"
    if isinstance(err, aiohttp.ClientError):
        return f"błąd połączenia ({type(err).__name__})"
    text = str(err).splitlines()[0] if str(err) else type(err).__name__
    return text[:200]


class SafeFetcher:
    """Pobieranie z internetu: tylko HTTPS (także po przekierowaniu), limit rozmiaru i czasu, bez ciasteczek."""

    def __init__(self, allow_http_hosts: frozenset[str] = frozenset()) -> None:
        self.allow_http_hosts = allow_http_hosts   # tylko testy (serwer na 127.0.0.1)
        self.requests: list[str] = []

    def _check_url(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname:
            return
        if parts.scheme == "http" and parts.hostname in self.allow_http_hosts:
            return
        raise FetchError(f"odrzucony adres (tylko https): {url[:120]}")

    async def get(self, url: str, *, limit: int, timeout: float, ssl_ctx: ssl.SSLContext | None = None) -> bytes:
        self._check_url(url)
        client_timeout = aiohttp.ClientTimeout(total=timeout, connect=CONNECT_TIMEOUT_SEC, sock_read=30)
        async with aiohttp.ClientSession(timeout=client_timeout, headers={"User-Agent": USER_AGENT},
                                         cookie_jar=aiohttp.DummyCookieJar()) as session:
            current = url
            for _hop in range(MAX_REDIRECTS + 1):
                self._check_url(current)
                self.requests.append(current)
                use_ssl: Any = (ssl_ctx or True) if urlsplit(current).scheme == "https" else False
                async with session.get(current, allow_redirects=False, ssl=use_ssl) as rsp:
                    if rsp.status in (301, 302, 303, 307, 308):
                        location = rsp.headers.get("Location")
                        if not location:
                            raise FetchError(f"przekierowanie bez adresu (HTTP {rsp.status})")
                        current = urljoin(current, location)
                        continue
                    if rsp.status != 200:
                        raise FetchError(f"HTTP {rsp.status}")
                    if rsp.content_length is not None and rsp.content_length > limit:
                        raise FetchError(f"plik za duży ({rsp.content_length} B, limit {limit} B)")
                    data = bytearray()
                    async for chunk in rsp.content.iter_chunked(65536):
                        data += chunk
                        if len(data) > limit:
                            raise FetchError(f"plik za duży (ponad {limit} B)")
                    return bytes(data)
            raise FetchError("za dużo przekierowań")


class _Response:
    """Odpowiedź dla `_load_index` dostawców zigpy (tylko to, czego używają: json, read, text)."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self.status = 200

    async def json(self, content_type: Any = None, **_: Any) -> Any:
        return json.loads(self._data)

    async def read(self) -> bytes:
        return self._data

    async def text(self, **_: Any) -> str:
        return self._data.decode("utf-8")


class _Get:
    def __init__(self, session: "SafeSession", url: str, ssl_ctx: Any) -> None:
        self._session, self._url, self._ssl = session, url, ssl_ctx

    async def __aenter__(self) -> _Response:
        ctx = self._ssl if isinstance(self._ssl, ssl.SSLContext) else None
        return _Response(await self._session.fetcher.get(self._url, limit=INDEX_MAX_BYTES, timeout=INDEX_TIMEOUT_SEC,
                                                         ssl_ctx=ctx))

    async def __aexit__(self, *exc: Any) -> None:
        return None


class SafeSession:
    """Zastępuje `aiohttp.ClientSession` w `_load_index` dostawców zigpy."""

    def __init__(self, fetcher: SafeFetcher) -> None:
        self.fetcher = fetcher

    def get(self, url: str, ssl: Any = None, **_: Any) -> _Get:
        return _Get(self, str(url), ssl)


class _SafeIndex:
    """Domieszka dla dostawców zigpy: indeks przez SafeFetcher, zapamiętany błąd i liczba plików."""

    INDEX_EXPIRATION_TIME = INDEX_TTL
    m2s_fetcher: SafeFetcher
    m2s_key: str = ""
    m2s_error: str | None = None
    m2s_count: int | None = None
    m2s_loaded: float | None = None

    async def load_index(self) -> list[Any] | None:
        now = datetime.datetime.now(datetime.UTC)
        if now - self._index_last_updated < self.INDEX_EXPIRATION_TIME:  # type: ignore[attr-defined]
            return None
        try:
            items = []
            async for meta in self._load_index(SafeSession(self.m2s_fetcher)):  # type: ignore[attr-defined]
                items.append(meta)
                if len(items) > INDEX_MAX_ITEMS:
                    raise FetchError(f"indeks ma ponad {INDEX_MAX_ITEMS} pozycji")
            self.m2s_error, self.m2s_count, self.m2s_loaded = None, len(items), time.time()
            return items
        except Exception as err:
            self.m2s_error = _describe(err)
            log.info("aktualizacje Zigbee: %s - indeks: %s", PROVIDER_LABELS.get(self.m2s_key, self.m2s_key),
                     self.m2s_error)
            raise
        finally:
            self._index_last_updated = now  # type: ignore[attr-defined]


_SAFE_CLASSES: dict[type, type] = {}


def make_provider(key: str, cls: type[zp.BaseOtaProvider], fetcher: SafeFetcher, url: str | None = None) -> Any:
    safe = _SAFE_CLASSES.get(cls)
    if safe is None:
        safe = _SAFE_CLASSES[cls] = type(f"M2s{cls.__name__}", (_SafeIndex, cls), {})
    provider = safe(url=url) if url else safe()
    provider.m2s_fetcher = fetcher
    provider.m2s_key = key
    return provider


class ImageCache:
    """Pobrane pliki firmware na dysku (katalog danych łącznika): limit łączny i wiek."""

    def __init__(self, directory: Path | None) -> None:
        self.directory = directory

    @staticmethod
    def _key(meta: Any) -> str:
        raw = f"{getattr(meta, 'url', '')}|{meta.checksum}|{meta.file_size}|{meta.file_version}"
        return hashlib.sha256(raw.encode()).hexdigest()[:40]

    def get(self, meta: Any) -> bytes | None:
        if self.directory is None:
            return None
        path = self.directory / (self._key(meta) + ".ota")
        try:
            data = path.read_bytes()
            os.utime(path)
            return data
        except OSError:
            return None

    def put(self, meta: Any, data: bytes) -> None:
        if self.directory is None:
            return
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / (self._key(meta) + ".ota")
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.chmod(tmp, 0o600)
            tmp.replace(path)
            self.prune()
        except OSError as err:
            log.warning("aktualizacje Zigbee: zapis pliku w pamięci podręcznej: %s", err)

    def prune(self) -> None:
        if self.directory is None or not self.directory.is_dir():
            return
        now = time.time()
        files = []
        for path in self.directory.iterdir():
            try:
                st = path.lstat()
            except OSError:
                continue
            if not path.is_file() or path.is_symlink():
                continue
            if now - st.st_mtime > CACHE_MAX_AGE_SEC:
                path.unlink(missing_ok=True)
                continue
            files.append((st.st_mtime, st.st_size, path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= CACHE_MAX_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= size


class M2sOta(zigpy.ota.OTA):
    """Menedżer OTA zigpy z dostawcami wybranymi w panelu i bezpiecznym pobieraniem plików."""

    def __init__(self, application: Any, providers: list[Any], fetcher: SafeFetcher, cache: ImageCache) -> None:
        super().__init__({"enabled": False}, application)
        self.fetcher = fetcher
        self.cache = cache
        for provider in providers:
            self.register_provider(provider)

    @property
    def providers(self) -> list[Any]:
        return list(self._providers)

    async def _fetch_image(self, image: OtaImageWithMetadata) -> OtaImageWithMetadata:
        meta = image.metadata
        data = self.cache.get(meta)
        if data is not None:
            try:
                await meta._validate(data)
            except ValueError:
                data = None
        if data is None:
            url = getattr(meta, "url", None)
            if not url:
                raise FetchError("plik bez adresu")
            data = await self.fetcher.get(url, limit=IMAGE_MAX_BYTES, timeout=IMAGE_TIMEOUT_SEC,
                                          ssl_ctx=getattr(meta, "ssl_ctx", None))
            await meta._validate(data)   # rozmiar i suma kontrolna z indeksu (gdy są)
            self.cache.put(meta, data)
        firmware, _rest = parse_ota_image(data)
        return image.replace(firmware=firmware)

    def provider_of(self, meta: Any) -> Any:
        for provider, images in self._image_cache.items():
            if meta in images:
                return provider
        return None


def header_problem(image: OtaImageWithMetadata, cmd: Any) -> str | None:
    """Nagłówek pobranego pliku a zapytanie urządzenia i wpis w indeksie.

    zigpy przy zgodności bierze kod producenta i typ obrazu z indeksu, gdy je podaje (`_manufacturer_id`,
    `_image_type`), a urządzeniu wysyła wartości z nagłówka pliku - rozbieżność indeksu i pliku łącznik
    odrzuca sam."""
    firmware = image.firmware
    if firmware is None:
        return None
    header = firmware.header
    if int(header.manufacturer_id) != int(cmd.manufacturer_code):
        return f"plik jest dla producenta 0x{int(header.manufacturer_id):04x}, urządzenie ma 0x{int(cmd.manufacturer_code):04x}"
    if int(header.image_type) != int(cmd.image_type):
        return f"plik ma typ obrazu 0x{int(header.image_type):04x}, urządzenie 0x{int(cmd.image_type):04x}"
    if int(header.file_version) != int(image.metadata.file_version):
        return (f"wersja w pliku ({version_hex(int(header.file_version))}) różni się od wersji w indeksie "
                f"({version_hex(int(image.metadata.file_version))})")
    return None


def _status_name(status: Any) -> str:
    return str(getattr(status, "name", status))


class ZigpyOtaBackend:
    """Urządzenia, sprawdzanie i przesyłanie dla zigbee_updates.ZigbeeUpdateService."""

    def __init__(self, service: Any, data_dir: Path | None, fetcher: SafeFetcher | None = None,
                 provider_urls: dict[str, str] | None = None) -> None:
        self.service = service   # zigbee.ZigbeeService
        self.data_dir = data_dir
        self.fetcher = fetcher or SafeFetcher()
        self.provider_urls = dict(provider_urls or {})
        self.cache = ImageCache(data_dir / "cache" if data_dir else None)
        self._ota: tuple[int, tuple[str, ...], M2sOta] | None = None
        self._offers: dict[int, OtaImageWithMetadata] = {}
        self._local: dict[int, tuple[float, Offer | None]] = {}
        self.ask_wait = ASK_WAIT_SEC

    # --- zigpy --------------------------------------------------------------

    def _app(self) -> Any:
        gateway = getattr(self.service, "gateway", None)
        if gateway is None:
            raise ZigbeeUpdateError("sieć Zigbee nie działa")
        return gateway.application_controller

    def _manager(self, sources: list[str]) -> M2sOta:
        app = self._app()
        key = (id(app), tuple(sources))
        if self._ota is None or self._ota[:2] != key:
            providers = [make_provider(name, cls, self.fetcher, self.provider_urls.get(name))
                         for source in sources for name, cls in PROVIDERS.get(source, ())]
            self._ota = (key[0], key[1], M2sOta(app, providers, self.fetcher, self.cache))
            self._offers.clear()
        return self._ota[2]

    def _zha(self, node_id: int) -> Any:
        if not is_zigbee(node_id):
            raise ZigbeeUpdateError("to nie jest urządzenie Zigbee")
        ieee = ieee_of(node_id)
        for device in self.service._devices():
            if str(device.ieee) == ieee:
                return device
        raise ZigbeeUpdateError("urządzenie Zigbee nie jest w sieci")

    @staticmethod
    def _ota_client(zdev: Any) -> Any:
        for ep_id, ep in getattr(zdev, "endpoints", {}).items():
            if ep_id == 0:
                continue
            cluster = getattr(ep, "out_clusters", {}).get(OTA_CLUSTER)
            if cluster is not None:
                return cluster
        return None

    @staticmethod
    def _query(zdev: Any) -> Any:
        getter = getattr(zdev, "get_last_ota_query_cmd", None)
        return getter() if callable(getter) else None

    @staticmethod
    def _int(value: Any) -> int | None:
        try:
            return None if value is None or isinstance(value, bool) else int(value)
        except (TypeError, ValueError):
            return None

    def _installed(self, zdev: Any) -> int | None:
        cmd = self._query(zdev)
        if cmd is not None:
            return self._int(cmd.current_file_version)
        cluster = self._ota_client(zdev)
        if cluster is not None:
            with contextlib.suppress(Exception):
                return self._int(cluster.get(0x0002))   # current_file_version
        return None

    def devices(self) -> list[dict[str, Any]]:
        result = []
        for device in self.service._devices():
            zdev = getattr(device, "device", None)
            if zdev is None:
                continue
            cmd = self._query(zdev)
            sw_build = None
            for ep_id, ep in getattr(zdev, "endpoints", {}).items():
                basic = getattr(ep, "in_clusters", {}).get(0x0000) if ep_id else None
                if basic is not None:
                    with contextlib.suppress(Exception):
                        value = basic.get(0x4000)
                        sw_build = str(value)[:40] if value not in (None, "") else None
                    break
            ieee = str(device.ieee)
            result.append({
                "node_id": zigbee_key(ieee),
                "manufacturer": getattr(device, "manufacturer", None),
                "model": getattr(device, "model", None),
                "supported": self._ota_client(zdev) is not None,
                "available": bool(getattr(device, "available", False)) and not self.service._down(ieee),
                "battery_powered": getattr(device, "is_mains_powered", True) is False,
                "version": self._installed(zdev),
                "manufacturer_code": self._int(cmd.manufacturer_code) if cmd is not None else
                self._int(getattr(zdev, "manufacturer_id", None)),
                "image_type": self._int(cmd.image_type) if cmd is not None else None,
                "sw_build": sw_build,
            })
        return result

    # --- sprawdzanie --------------------------------------------------------

    async def _ask(self, zdev: Any) -> None:
        """Image Notify do urządzenia: odpowiada zapytaniem Query Next Image z bieżącą wersją
        (zigpy odpowiada mu „brak obrazu” i zapamiętuje zapytanie)."""
        cluster = self._ota_client(zdev)
        if cluster is None:
            return
        before = self._query(zdev)
        try:
            async with asyncio.timeout(10):
                await cluster.image_notify(payload_type=cluster.ImageNotifyCommand.PayloadType.QueryJitter,
                                           query_jitter=100)
        except Exception as err:  # noqa: BLE001 - urządzenie może nie odbierać (uśpione)
            log.info("aktualizacje Zigbee: Image Notify: %s", _describe(err))
            return
        deadline = time.monotonic() + self.ask_wait
        while time.monotonic() < deadline:
            if self._query(zdev) is not before:
                return
            await asyncio.sleep(0.25)

    async def check(self, node_id: int, sources: list[str], ask: bool) -> tuple[Offer | None, list[str]]:
        device = self._zha(node_id)
        zdev = device.device
        if self._ota_client(zdev) is None:
            raise ZigbeeUpdateError("urządzenie nie obsługuje aktualizacji (nie ma klastra OTA)")
        if ask:
            await self._ask(zdev)
        cmd = self._query(zdev)
        if cmd is None:
            raise ZigbeeUpdateError("urządzenie nie zgłosiło jeszcze swojej wersji (Query Next Image) - zasilane "
                                    "z sieci odpowiada zwykle od razu, na baterii trzeba je obudzić przyciskiem "
                                    "i sprawdzić ponownie")
        notes = [f"producent 0x{int(cmd.manufacturer_code):04x}, typ obrazu 0x{int(cmd.image_type):04x}"]
        if not sources:
            return None, notes
        ota = self._manager(sources)
        compatible = [p for p in ota.providers if p.compatible_with_device(zdev)]
        if not compatible:
            notes.append("żadne z wybranych źródeł nie obsługuje tego producenta")
            return None, notes
        result = await ota.get_ota_images(zdev, cmd)
        for provider in compatible:
            label = PROVIDER_LABELS.get(provider.m2s_key, provider.m2s_key)
            if provider.m2s_error:
                notes.append(f"{label}: {provider.m2s_error}")
        upgrades = []
        for image in result.upgrades:
            problem = header_problem(image, cmd)
            if problem:
                notes.append(f"pominięto plik {version_hex(image.version)}: {problem}")
            else:
                upgrades.append(image)
        if not upgrades:
            self._offers.pop(node_id, None)
            if result.downgrades:
                newest = result.downgrades[0]
                notes.append(f"najnowsza wersja w źródłach: {version_hex(newest.version)} - nie nowsza od zainstalowanej")
            else:
                notes.append("w wybranych źródłach nie ma pliku dla tego urządzenia")
            return None, notes
        best = upgrades[0]
        self._offers[node_id] = best
        return self._offer(ota, best), notes

    def _offer(self, ota: M2sOta, image: OtaImageWithMetadata) -> Offer:
        meta = image.metadata
        provider = ota.provider_of(meta)
        key = getattr(provider, "m2s_key", "")
        source = next((s for s, items in PROVIDERS.items() if any(n == key for n, _ in items)), "")
        notes = meta.release_notes or meta.changelog
        url = meta.release_url if isinstance(meta.release_url, str) and meta.release_url.startswith("https://") else None
        return Offer(
            version=int(image.version),
            source=source,
            source_label=PROVIDER_LABELS.get(key, SOURCES.get(source, ("?",))[0]),
            manufacturer_id=self._int(image._manufacturer_id),
            image_type=self._int(image._image_type),
            size=self._int(meta.file_size) or (len(image.firmware.serialize()) if image.firmware else None),
            release_notes=str(notes)[:NOTES_MAX] if notes else None,
            release_url=url[:1000] if url else None,
            community=SOURCES.get(source, ("", "", False))[2],
        )

    # --- plik właściciela ---------------------------------------------------

    def _local_path(self, node_id: int) -> Path:
        if self.data_dir is None:
            raise ZigbeeUpdateError("brak katalogu danych łącznika (M2S_DATA_DIR)")
        return self.data_dir / "local" / (ieee_of(node_id).replace(":", "") + ".ota")

    def _parse_local(self, node_id: int, data: bytes, zdev: Any, strict: bool) -> tuple[Any, Offer]:
        if len(data) > IMAGE_MAX_BYTES:
            raise ZigbeeUpdateError(f"plik za duży (ponad {IMAGE_MAX_BYTES // (1024 * 1024)} MB)")
        if len(data) < LOCAL_MIN_BYTES:
            raise ZigbeeUpdateError("plik za mały - to nie jest plik OTA Zigbee")
        try:
            firmware, _rest = parse_ota_image(data)
            header = firmware.header
            manufacturer, image_type, version = int(header.manufacturer_id), int(header.image_type), int(header.file_version)
        except Exception as err:  # noqa: BLE001 - dowolny błąd parsera = zły plik
            raise ZigbeeUpdateError(f"to nie jest plik OTA Zigbee (nagłówek: {_describe(err)})") from err
        cmd = self._query(zdev)
        if strict:
            if cmd is None:
                raise ZigbeeUpdateError("urządzenie nie zgłosiło jeszcze kodu producenta i typu obrazu - kliknij "
                                        "„Sprawdź” (urządzenie na baterii: obudź je) i wgraj plik ponownie")
            if manufacturer != int(cmd.manufacturer_code):
                raise ZigbeeUpdateError(f"plik jest dla producenta 0x{manufacturer:04x}, a urządzenie ma "
                                        f"0x{int(cmd.manufacturer_code):04x}")
            if image_type != int(cmd.image_type):
                raise ZigbeeUpdateError(f"plik ma typ obrazu 0x{image_type:04x}, a urządzenie 0x{int(cmd.image_type):04x}")
            hw = getattr(cmd, "hardware_version", None)
            low, high = header.minimum_hardware_version, header.maximum_hardware_version
            if hw is not None and ((low is not None and hw < low) or (high is not None and hw > high)):
                raise ZigbeeUpdateError(f"plik nie pasuje do wersji sprzętu urządzenia ({int(hw)})")
            if version <= int(cmd.current_file_version):
                raise ZigbeeUpdateError(f"wersja w pliku ({version_hex(version)}) nie jest nowsza od zainstalowanej "
                                        f"({version_hex(int(cmd.current_file_version))})")
        destination = header.upgrade_file_destination
        if destination is not None and str(destination).lower() != ieee_of(node_id):
            raise ZigbeeUpdateError("plik jest przeznaczony dla innego egzemplarza urządzenia (inny adres IEEE)")
        raw = bytes(header.header_string).split(b"\x00", 1)[0]
        text = "".join(c if c.isprintable() else "?" for c in raw.decode("utf-8", "replace")).strip()
        offer = Offer(
            version=version, source="local", source_label="plik lokalny", manufacturer_id=manufacturer,
            image_type=image_type, size=len(data), local=True, header_string=text[:32] or None,
            sha256=hashlib.sha256(data).hexdigest(),
        )
        return firmware, offer

    def read_local(self, node_id: int, data: bytes, file_name: str | None) -> Offer:
        zdev = self._zha(node_id).device
        if self._ota_client(zdev) is None:
            raise ZigbeeUpdateError("urządzenie nie obsługuje aktualizacji (nie ma klastra OTA)")
        _firmware, offer = self._parse_local(node_id, data, zdev, strict=True)
        path = self._local_path(node_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        tmp.replace(path)
        name = (file_name or "").replace("/", "_").replace("\\", "_").strip()[:80] or None
        if name:
            path.with_suffix(".name").write_text(name, encoding="utf-8")
        else:
            path.with_suffix(".name").unlink(missing_ok=True)
        offer.file_name = name
        self._local.pop(node_id, None)
        return offer

    def local_offer(self, node_id: int) -> Offer | None:
        try:
            path = self._local_path(node_id)
            mtime = path.stat().st_mtime
        except (OSError, ZigbeeUpdateError):
            self._local.pop(node_id, None)
            return None
        cached = self._local.get(node_id)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        offer: Offer | None
        try:
            zdev = self._zha(node_id).device
            _fw, offer = self._parse_local(node_id, path.read_bytes(), zdev, strict=False)
            with contextlib.suppress(OSError):
                offer.file_name = path.with_suffix(".name").read_text(encoding="utf-8")[:80] or None
        except (OSError, ZigbeeUpdateError):
            offer = None
        self._local[node_id] = (mtime, offer)
        return offer

    def remove_local(self, node_id: int) -> None:
        path = self._local_path(node_id)
        path.unlink(missing_ok=True)
        path.with_suffix(".name").unlink(missing_ok=True)
        self._local.pop(node_id, None)

    # --- aktualizacja -------------------------------------------------------

    async def _image_for(self, node_id: int, offer: Offer, zdev: Any) -> OtaImageWithMetadata:
        if offer.local:
            path = self._local_path(node_id)
            try:
                data = path.read_bytes()
            except OSError as err:
                raise ZigbeeUpdateError("nie ma wgranego pliku dla tego urządzenia") from err
            firmware, parsed = self._parse_local(node_id, data, zdev, strict=True)
            if parsed.version != offer.version or parsed.sha256 != offer.sha256:
                raise ZigbeeUpdateError("plik zmienił się od potwierdzenia - sprawdź go ponownie")
            meta = zp.LocalOtaImageMetadata(
                path=path, file_version=parsed.version, manufacturer_id=parsed.manufacturer_id,
                image_type=parsed.image_type, checksum="sha256:" + parsed.sha256, file_size=len(data),
                source="plik lokalny",
            )
            return OtaImageWithMetadata(metadata=meta, firmware=firmware)
        image = self._offers.get(node_id)
        if image is None or image.version != offer.version:
            raise ZigbeeUpdateError("wynik sprawdzania jest nieaktualny - kliknij „Sprawdź” i spróbuj ponownie")
        if image.firmware is None:
            assert self._ota is not None
            try:
                image = await self._ota[2]._fetch_image(image)
            except Exception as err:  # noqa: BLE001
                raise ZigbeeUpdateError(f"nie udało się pobrać pliku: {_describe(err)}", retry=True) from err
            self._offers[node_id] = image
        return image

    async def install(self, node_id: int, offer: Offer, progress: Callable[[int, int], None]) -> int | None:
        from zigpy.exceptions import DeliveryError

        device = self._zha(node_id)
        zdev = device.device
        image = await self._image_for(node_id, offer, zdev)
        cmd = self._query(zdev)
        if cmd is None:
            raise ZigbeeUpdateError("urządzenie nie zgłosiło swojej wersji - kliknij „Sprawdź”")
        if not (image.check_compatibility(zdev, cmd) and image.check_version(cmd.current_file_version)):
            raise ZigbeeUpdateError("plik nie pasuje do ostatniego zapytania urządzenia (inna wersja, producent "
                                    "albo typ obrazu) - kliknij „Sprawdź”")
        problem = header_problem(image, cmd)
        if problem:
            raise ZigbeeUpdateError(f"plik odrzucony: {problem}")
        # Pojedyncza przerwa w łączu (pudełko Zigbee w Wi-Fi) nie może kończyć przesyłania: urządzenie
        # ponawia prośbę o blok, a zigpy czeka tyle bez postępu (domyślnie 30 s).
        if zigpy.ota.manager.MAX_TIME_WITHOUT_PROGRESS < STALL_SEC:
            zigpy.ota.manager.MAX_TIME_WITHOUT_PROGRESS = STALL_SEC
        state = {"sent": 0, "total": 0}

        def callback(current: int, total: int, _percent: float) -> None:
            state["sent"], state["total"] = current, total
            progress(current, total)

        transferred = lambda: state["total"] and state["sent"] >= state["total"]  # noqa: E731
        try:
            status = await zdev.update_firmware(image, progress_callback=callback)
        except DeliveryError as err:
            if transferred():
                raise ZigbeeUpdateError("plik przesłany, ale urządzenie nie odpowiedziało po wgraniu",
                                        after_transfer=True) from err
            raise ZigbeeUpdateError(f"nie udało się dostarczyć wiadomości do urządzenia ({_describe(err)})",
                                    retry=True) from err
        except (TimeoutError, asyncio.TimeoutError) as err:
            if transferred():
                raise ZigbeeUpdateError("plik przesłany, ale nowej wersji nie udało się odczytać (urządzenie może "
                                        "się jeszcze uruchamiać)", after_transfer=True) from err
            raise ZigbeeUpdateError("urządzenie nie odpowiada", retry=True) from err
        except ZigbeeUpdateError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            if transferred():
                raise ZigbeeUpdateError(f"plik przesłany, ale po wgraniu wystąpił błąd: {_describe(err)}",
                                        after_transfer=True) from err
            raise ZigbeeUpdateError(f"błąd przesyłania: {_describe(err)}", retry=True) from err
        if status is None:
            raise ZigbeeUpdateError("urządzenie już się aktualizuje (zigpy: OTA w toku)")
        name = _status_name(status)
        percent = int(100 * state["sent"] / state["total"]) if state["total"] else None
        if name == "SUCCESS":
            self._offers.pop(node_id, None)
            return self._installed(zdev)
        if name == "TIMEOUT":
            if percent is None:
                raise ZigbeeUpdateError("urządzenie nie zaczęło pobierać pliku" +
                                        (" (na baterii: obudź je tuż przed aktualizacją)" if not device.is_mains_powered else ""),
                                        retry=True)
            if percent < 100:
                raise ZigbeeUpdateError(f"urządzenie przestało pobierać przy {percent}%", retry=True)
            raise ZigbeeUpdateError("cały plik wysłany, ale urządzenie nie potwierdziło aktualizacji")
        if name == "NO_IMAGE_AVAILABLE":
            raise ZigbeeUpdateError("urządzenie nie przyjęło pliku: ma już tę albo nowszą wersję albo potrzebuje "
                                    "innego obrazu")
        if name == "ABORT":
            raise ZigbeeUpdateError("urządzenie przerwało aktualizację", retry=percent is not None and percent < 100)
        if name == "INVALID_IMAGE":
            raise ZigbeeUpdateError("urządzenie odrzuciło plik jako nieprawidłowy (np. zły podpis albo suma "
                                    "kontrolna) - zostaje przy dotychczasowej wersji")
        if name == "FAILURE":
            raise ZigbeeUpdateError("nie dostarczono wiadomości albo urządzenie zgłosiło błąd", retry=True)
        code = int(status) if isinstance(status, int) else 0
        raise ZigbeeUpdateError(f"aktualizacja zakończona statusem {name} (0x{code:02X})")


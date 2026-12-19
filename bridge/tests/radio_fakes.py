# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Atrapa pudełka radiowego: serwer HTTPS mówiący kontraktem z radio-firmware/README.md (API 2)
oraz rekordy mDNS takie, jakie podaje MdnsDiscovery - bez prawdziwego multicastu.

TLS jak w firmware: certyfikat samopodpisany z kluczem ECDSA P-256 (tu jednorazowy, tworzony przez
`openssl` na czas testów - `certificate()`), TLS 1.2, odcisk SHA-256 DER w `GET /api/status`
(`cert_sha256`), TXT `api=2`, `proto=https`, `port`. Reset fabryczny (`factory_reset`) daje nowy certyfikat.

Zachowanie jak firmware: 503 `busy` także na `GET /api/status`, ścisłe typy pól `POST /api/thread/form`,
413 `body_too_large` ponad 1023 B, błędy serwera HTTP jako JSON (404 `not_found`, 405
`method_not_allowed`), pole `claim_pending` (atrapa starszego firmware: `legacy`), sprawdzanie `Host`
(421 `bad_host`) i `Origin` (tylko `https://`, 403 `bad_origin`), 409 `has_network` przy przejęciu
pudełka z siecią Thread, `unclaim` kasujące sieć, 500 `storage_failed` przy zatwierdzaniu przejęcia,
po OTA restart (uptime od zera) i obraz czekający na potwierdzenie zapytaniem z tokenem.
Uproszczenie: jedno przejęcie wstępne naraz (firmware: do 4, po jednym na klienta - adres IPv4 albo
sieć /64 IPv6) i 429 `rate_limited` przy przejęciu tylko na żądanie (`claim_rate_limited`).

Pudełko Zigbee (`FakeBox(kind="zigbee-rcp")`): TXT `sp`/`link` zamiast roli i sieci Thread, obiekt `rcp`
w `GET /api/status`; strumień Spinel przez TLS z pierwszą linią `M2S-SPINEL 1 <token>` - `FakeSpinel`
(echo bajtów, jak main/rcp.c: jeden klient naraz, nowy zastępuje poprzedniego).

Pudełko Zigbee z koordynatorem (`FakeBox(kind="zigbee-ncp")`): TXT `zp`/`link`/`net`, obiekt `zigbee` w `GET
/api/status`; łącze to `FakeSpinel(box, prefix=b"M2S-ZNCP", session=...)` - ta sama obsługa TLS i tokenu
(main/zncp.c), a po `OK` sesję prowadzi podana funkcja (np. most do atrapy z zncp_fakes.py)."""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import hashlib
import json
import re
import secrets
import shutil
import ssl
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
from aiohttp.web_exceptions import HTTPMethodNotAllowed, HTTPNotFound

from m2s_bridge import radios

BOX_ID = "a1b2c3d4e5f6"
OTHER_ID = "0a0b0c0d0e0f"
MAX_BODY = 1023  # najwięcej bajtów treści PUT /api/thread/dataset i POST /api/thread/form

_CERT_DIR: Path | None = None
_CERTS: dict[str, tuple[str, str, str]] = {}


def certificate(name: str = "box", cn: str = "m2s-radio-d4e5f6") -> tuple[str, str, str]:
    """Jednorazowy certyfikat samopodpisany ECDSA P-256 jak z pudełka: (plik certyfikatu, plik klucza,
    odcisk SHA-256 DER). Tworzony przez `openssl` w katalogu tymczasowym, usuwanym po testach; ten
    sam `name` daje ten sam certyfikat w jednym przebiegu testów."""
    global _CERT_DIR
    if name in _CERTS:
        return _CERTS[name]
    if shutil.which("openssl") is None:
        import pytest

        pytest.skip("brak polecenia openssl - atrapa pudełka potrzebuje certyfikatu TLS")
    if _CERT_DIR is None:
        _CERT_DIR = Path(tempfile.mkdtemp(prefix="m2s-test-cert-"))
        atexit.register(shutil.rmtree, _CERT_DIR, True)
    crt, key = _CERT_DIR / f"{name}.crt", _CERT_DIR / f"{name}.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", str(key), "-out", str(crt), "-days", "2", "-subj", f"/O=Matter2Supla/CN={cn}",
         "-addext", f"subjectAltName=DNS:{cn}.local"],
        check=True, capture_output=True,
    )
    der = ssl.PEM_cert_to_DER_cert(crt.read_text())
    _CERTS[name] = (str(crt), str(key), hashlib.sha256(der).hexdigest())
    return _CERTS[name]


def server_context(name: str) -> ssl.SSLContext:
    """Kontekst serwera jak esp_https_server w firmware: TLS 1.2 (TLS 1.3 wyłączone), bez biletów sesji."""
    crt, key, _ = certificate(name)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(crt, key)
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_TICKET
    return context


def dataset_hex(channel: int = 15, name: str = "OpenThread-1234", xp: str = "1122334455667788",
                pan: int = 0x1234, key: bytes = b"\x00" * 16, complete: bool = True) -> str:
    """Dataset TLV jak z `ot-ctl dataset active -x` (z kluczem - tylko w testach)."""
    tlvs = [
        (14, b"\x00\x00\x00\x00\x00\x01\x00\x00"),            # znacznik czasu
        (0, b"\x00" + channel.to_bytes(2, "big")),            # kanał
        (53, b"\x00\x04\x00\x1f\xff\xe0"),                    # maska kanałów
        (2, bytes.fromhex(xp)),                               # rozszerzony PAN ID
        (7, bytes.fromhex("fd00db8000000000")),               # mesh-local
        (3, name.encode()),                                   # nazwa
        (1, pan.to_bytes(2, "big")),                          # PAN ID
        (4, b"\x11" * 16),                                    # PSKc
        (12, b"\x02\xa0\xf7\xf8"),                            # polityka bezpieczeństwa
    ]
    if complete:
        tlvs.append((5, key))                                 # klucz sieci
    return b"".join(bytes([t, len(v)]) + v for t, v in tlvs).hex()


def ota_image(chip_id: int = 0x0D, project: str = "m2s_thread_br", version: str = "v0.7.0") -> bytes:
    header = bytearray(1024)
    header[0] = 0xE9
    struct.pack_into("<H", header, 12, chip_id)
    struct.pack_into("<I", header, 32, 0xABCD5432)
    header[48:48 + len(version)] = version.encode()
    header[80:80 + len(project)] = project.encode()
    return bytes(header)


class FakeBox:
    """Stan pudełka: okno przejęcia, przejęcie wstępne, dataset, rola. Logika jak m2s_claim.c."""

    def __init__(self, box_id: str = BOX_ID, chip: str = "esp32c6", cert: str = "box", kind: str = "thread-br"):
        self.id, self.chip, self.kind = box_id, chip, kind
        self.spinel: "FakeSpinel | None" = None  # pudełko Zigbee: strumień Spinel albo łącze M2S-ZNCP
        self.zigbee_net = False          # pudełko z koordynatorem: sieć Zigbee działa
        self.cert = cert                 # nazwa certyfikatu (certificate()); inna nazwa = inny certyfikat
        self.window_open = True
        self.claimed_hash: bytes | None = None
        self.pending: tuple[bytes, float] | None = None
        self.dataset: str | None = None
        self.role = "disabled"
        self.attach_after = 0            # ile odczytów stanu do dołączenia po zmianie datasetu
        self._attach_countdown = 0
        self.busy_left = 0               # ile kolejnych odpowiedzi 503 busy (ścieżki z tokenem)
        self.status_busy_left = 0        # ile kolejnych odpowiedzi 503 busy na GET /api/status
        self.legacy = False              # starsze firmware: bez pola claim_pending
        self.confirm_fails = False       # GET /api/claim z tokenem nie zatwierdza (np. zgubiona odpowiedź)
        self.ota_received: bytes | None = None
        self.antenna = None
        self.antenna_busy = 0
        self.antenna_mismatch = False
        self.antenna_save = True
        self.rebooted = 0
        self.requests: list[tuple[str, str, str | None]] = []
        self.peers: list[tuple[str, int]] = []  # adres i port klienta każdego zapytania (połączenia)
        self.omr_prefix = "fd12:3456:789a:1::/64"
        self.reported_cert: str | None = None  # inna wartość cert_sha256 w GET /api/status (atrapa pośrednika)
        self.claim_rate_limited = False  # POST /api/claim -> 429 rate_limited
        self.storage_fail_left = 0       # ile zatwierdzeń przejęcia kończy się 500 storage_failed
        self.uptime_s = 3600
        self.ota_pending_verify = False
        self.ota_reject: str | None = None  # POST /api/ota -> 400 z tym kodem (np. version_too_old)
        self.host_names: set[str] = set()  # dodatkowe dozwolone wartości Host (bez portu)
        self.host_ports: set[int] = set()  # dodatkowe dozwolone porty w Host (atrapa pośrednika TCP)
        self.server: TestServer | None = None

    # --- przejęcie ---

    @staticmethod
    def _hash(token: str) -> bytes:
        return hashlib.sha256(token.encode()).digest()

    def _expire(self) -> None:
        if self.pending and time.monotonic() >= self.pending[1]:
            self.pending = None

    def is_claimed(self) -> bool:
        self._expire()
        return self.claimed_hash is not None or self.pending is not None

    def check(self, request: web.Request) -> str:
        """ok | denied | unclaimed (jak m2s_claim_check)."""
        self._expire()
        header = request.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else None
        presented = self._hash(token) if token and len(token) == 64 else None
        if self.claimed_hash is not None:
            return "ok" if presented == self.claimed_hash else "denied"
        if self.pending is not None:
            if presented == self.pending[0] and not self.confirm_fails:
                if self.storage_fail_left > 0:  # zapis skrótu w NVS nieudany: nadal bez właściciela
                    self.storage_fail_left -= 1
                    return "storage_failed"
                self.claimed_hash, self.pending, self.window_open = self.pending[0], None, False
                return "ok"
            return "denied"
        return "unclaimed"

    def unclaim(self) -> None:
        """`unclaim yes` w konsoli: kasuje token i sieć Thread, restart z otwartym oknem."""
        self.claimed_hash, self.pending, self.window_open = None, None, True
        self.dataset, self.role = None, "disabled"

    def claim_pending(self) -> bool:
        self._expire()
        return self.claimed_hash is None and self.pending is not None

    def _claim_fields(self) -> dict[str, Any]:
        return {} if self.legacy else {"claim_pending": self.claim_pending()}

    # --- HTTP ---

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._json_errors, self._log])
        app.add_routes([
            web.get("/api/status", self.h_status),
            web.get("/api/claim", self.h_claim_get),
            web.post("/api/claim", self.h_claim_post),
            web.get("/api/thread/dataset", self.h_dataset_get),
            web.put("/api/thread/dataset", self.h_dataset_put),
            web.post("/api/thread/form", self.h_form),
            web.get("/api/thread/diagnostics", self.h_diag),
            web.post("/api/ota", self.h_ota),
            web.post("/api/reboot", self.h_reboot),
            web.post("/api/antenna", self.h_antenna),
            web.post("/api/antenna/confirm", self.h_antenna_confirm),
        ])
        return app

    @web.middleware
    async def _json_errors(self, request: web.Request, handler: Any) -> web.StreamResponse:
        """Błędy serwera HTTP pudełka jako JSON (`{"error": "not_found"}` / `"method_not_allowed"`)."""
        try:
            return await handler(request)
        except HTTPMethodNotAllowed:
            return self.error(405, "method_not_allowed")
        except HTTPNotFound:
            return self.error(404, "not_found")

    def _host_ok(self, value: str, with_port: bool = True) -> bool:
        """Host jak w firmware: adres połączenia (tu 127.0.0.1) albo nazwa m2s-radio-xxxxxx(.local),
        port - jeśli jest - równy portowi HTTPS."""
        match = re.fullmatch(r"(\[[^\]]*\]|[^:\[\]]+)(?::(\d+))?", value)
        if match is None:
            return False
        host, port = match.group(1), match.group(2)
        if port is not None and (not with_port or (int(port) != self.port and int(port) not in self.host_ports)):
            return False
        names = {"127.0.0.1", f"m2s-radio-{self.id[6:]}", f"m2s-radio-{self.id[6:]}.local", *self.host_names}
        return host.lower().rstrip(".") in names

    @web.middleware
    async def _log(self, request: web.Request, handler: Any) -> web.StreamResponse:
        self.requests.append((request.method, request.path, request.headers.get("Authorization")))
        peer = request.transport.get_extra_info("peername") if request.transport else None
        self.peers.append((str(peer[0]), int(peer[1])) if peer else ("?", 0))
        if not self._host_ok(request.headers.get("Host", "")):
            return self.error(421, "bad_host")
        origin = request.headers.get("Origin")
        if origin is not None and not (origin.startswith("https://") and self._host_ok(origin[8:])):
            return self.error(403, "bad_origin")
        if request.path == "/api/status" and self.status_busy_left > 0:
            self.status_busy_left -= 1
            return self.error(503, "busy")
        if self.busy_left > 0 and request.path != "/api/status":
            self.busy_left -= 1
            return self.error(503, "busy")
        return await handler(request)

    @staticmethod
    def error(status: int, code: str) -> web.Response:
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return web.json_response({"error": code}, status=status, headers=headers)

    def auth(self, request: web.Request) -> web.Response | None:
        result = self.check(request)
        if result == "ok":
            return None
        if result == "storage_failed":
            return self.error(500, "storage_failed")
        return self.error(403, "unclaimed") if result == "unclaimed" else self.error(401, "unauthorized")

    @property
    def fingerprint(self) -> str:
        return certificate(self.cert)[2]

    async def start(self, port: int | None = None) -> None:
        self.server = TestServer(self.app(), host="127.0.0.1", port=port)
        await self.server.start_server(ssl=server_context(self.cert))

    async def factory_reset(self, cert: str = "reset") -> None:
        """Reset fabryczny: NVS skasowany - bez właściciela i sieci, nowy klucz i certyfikat TLS."""
        port = self.port
        await self.stop()
        self.unclaim()
        self.cert = cert
        await self.start(port=port)

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.close()
            self.server = None

    @property
    def port(self) -> int:
        assert self.server is not None and self.server.port is not None
        return self.server.port

    def record(self, port: int | None = None, **txt: str) -> dict[str, Any]:
        """Rekord mDNS w postaci, w jakiej MdnsDiscovery podaje go usłudze."""
        props = {
            b"txtvers": b"1", b"kind": self.kind.encode(), b"fw": b"v0.6.0-12-gabc1234", b"chip": self.chip.encode(),
            b"id": self.id.encode(), b"api": b"2", b"proto": b"https", b"port": str(port or self.port).encode(),
            b"claimed": b"1" if self.is_claimed() else b"0", b"role": self.role.encode(),
        }
        if self.kind == "zigbee-rcp":
            del props[b"role"]
            props[b"sp"] = str(self.spinel.port if self.spinel else 6638).encode()
            props[b"link"] = b"1" if self.spinel and self.spinel.writer else b"0"
        elif self.kind == "zigbee-ncp":
            del props[b"role"]
            props[b"zp"] = str(self.spinel.port if self.spinel else 6639).encode()
            props[b"link"] = b"1" if self.spinel and self.spinel.writer else b"0"
            props[b"net"] = b"1" if self.zigbee_net else b"0"
        props.update({k.encode(): v.encode() for k, v in txt.items()})
        return {"name": f"Matter2Supla Radio {self.id[6:]}.{radios.SERVICE_TYPE}",
                "server": f"m2s-radio-{self.id[6:]}.local.", "port": port or self.port,
                "addresses": ["127.0.0.1"], "properties": props}

    def _thread(self) -> dict[str, Any]:
        info = radios.parse_dataset(self.dataset) if self.dataset else None
        if self._attach_countdown > 0:
            self._attach_countdown -= 1
            if self._attach_countdown == 0 and self.dataset:
                self.role = "leader"
        thread: dict[str, Any] = {"role": self.role, "has_dataset": info is not None, "br_started": True,
                                  "rloc16": 1024, "partition_id": 1, "leader_router_id": 1, "neighbors": 1,
                                  "children": 1, "routers": 1, "omr_prefix": self.omr_prefix if info else ""}
        if info:
            thread.update(channel=info.channel, panid=info.pan_id, ext_panid=info.ext_panid,
                          network_name=info.network_name)
        return thread

    def _rcp(self) -> dict[str, Any]:
        sp = self.spinel
        return {"port": sp.port if sp else 6638, "listening": sp is not None, "connected": bool(sp and sp.writer),
                "client": "127.0.0.1" if sp and sp.writer else "", "connected_s": 5 if sp and sp.writer else 0,
                "sessions": sp.sessions if sp else 0, "rejected": sp.rejected if sp else 0, "overflows": 0,
                "resets": sp.sessions if sp else 0, "rx_bytes": 0, "tx_bytes": 0, "tx_dropped": 0, "last_end": ""}

    def _zncp(self) -> dict[str, Any]:
        sp = self.spinel
        z = {"port": sp.port if sp else 6639, "listening": sp is not None, "connected": bool(sp and sp.writer),
             "client": "127.0.0.1" if sp and sp.writer else "", "link": "tls" if sp and sp.writer else "",
             "connected_s": 5 if sp and sp.writer else 0, "sessions": sp.sessions if sp else 0,
             "rejected": sp.rejected if sp else 0, "events": 3, "events_lost": 0, "event_buffer": 65536,
             "aps_rx": 10, "aps_tx": 4, "send_failed": 0, "last_end": "",
             "network": "up" if self.zigbee_net else "none", "permit_s": 0}
        if self.zigbee_net:
            z.update(channel=12, panid=0x1A62, ext_panid="dddddddddddddddd", neighbors=1, children=0)
        return z

    async def h_status(self, request: web.Request) -> web.Response:
        radio = ({"rcp": self._rcp()} if self.kind == "zigbee-rcp" else {"zigbee": self._zncp()}
                 if self.kind == "zigbee-ncp" else {"thread": self._thread()})
        return web.json_response({
            "api": 2, "kind": self.kind, "fw": "v0.6.0-12-gabc1234", "chip": self.chip, "id": self.id,
            "hostname": f"m2s-radio-{self.id[6:]}", "uptime_s": self.uptime_s, "reset_reason": "poweron",
            "claimed": self.is_claimed(), **self._claim_fields(),
            "cert_sha256": self.reported_cert or self.fingerprint,
            "claim_window_s": 600 if self.window_open and not self.is_claimed() else 0,
            "wifi": {"configured": True, "connected": True, "rssi": -58, "ip": "127.0.0.1", "channel": 6},
            **({"antenna": self.antenna} if self.antenna else {}),
            **radio, "heap": {"free": 120000, "min_free": 90000},
            "ota": {"running": "ota_0", "pending_verify": self.ota_pending_verify},
        })

    async def h_claim_get(self, request: web.Request) -> web.Response:
        token_valid = None
        if "Authorization" in request.headers:
            result = self.check(request)
            if result == "storage_failed":
                return self.error(500, "storage_failed")
            token_valid = result == "ok"
            if token_valid:
                self.ota_pending_verify = False  # zapytanie z tokenem potwierdza nowy obraz
        return web.json_response({"claimed": self.is_claimed(), **self._claim_fields(),
                                  "claim_window_s": 600 if self.window_open else 0, "token_valid": token_valid})

    async def h_claim_post(self, request: web.Request) -> web.Response:
        self._expire()
        if self.claimed_hash is not None:
            return self.error(409, "already_claimed")
        if self.dataset or (self.kind == "zigbee-ncp" and self.zigbee_net):
            return self.error(409, "has_network")
        if self.claim_rate_limited:
            return self.error(429, "rate_limited")
        if not self.window_open:
            return self.error(403, "claim_window_closed")
        if self.pending is not None:
            return self.error(409, "claim_pending")
        token = secrets.token_hex(32)
        self.pending = (self._hash(token), time.monotonic() + 60)
        return web.json_response({"token": token, "confirm_within_s": 60})

    async def h_dataset_get(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        if not self.dataset:
            return self.error(404, "no_dataset")
        return web.json_response({"active_tlvs": self.dataset})

    def _apply(self, dataset: str) -> bool:
        changed = dataset != self.dataset
        self.dataset = dataset
        if changed:
            self.role = "detached"
            self._attach_countdown = max(1, self.attach_after)
        return changed

    async def h_dataset_put(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        if len(await request.read()) > MAX_BODY:
            return self.error(413, "body_too_large")
        try:
            data = await request.json()
            value = data["active_tlvs"]
        except (ValueError, KeyError, TypeError):
            return self.error(400, "invalid_json")
        try:
            info = radios.parse_dataset(value)
        except radios.RadioError:
            return self.error(400, "invalid_hex")
        if not info.complete:
            return self.error(400, "incomplete_dataset")
        changed = self._apply(value.lower())
        return web.json_response({"changed": changed, "role": self.role})

    async def h_form(self, request: web.Request) -> web.Response:
        """Ścisłe typy jak w firmware: kanał tylko liczba całkowita 11-26, nazwa tylko tekst 1-16 bajtów
        UTF-8, replace tylko true/false; brak pola albo null = wartość domyślna."""
        if (denied := self.auth(request)) is not None:
            return denied
        raw = await request.read()
        if len(raw) > MAX_BODY:
            return self.error(413, "body_too_large")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return self.error(400, "invalid_json")
        if not isinstance(data, dict):
            return self.error(400, "invalid_json")
        channel, name, replace = data.get("channel"), data.get("network_name"), data.get("replace")
        if channel is not None and (isinstance(channel, bool) or not isinstance(channel, int) or not 11 <= channel <= 26):
            return self.error(400, "invalid_channel")
        if name is not None and (not isinstance(name, str) or not 1 <= len(name.encode("utf-8")) <= 16):
            return self.error(400, "invalid_network_name")
        if replace is not None and not isinstance(replace, bool):
            return self.error(400, "invalid_replace")
        if self.dataset and replace is not True:
            return self.error(409, "dataset_exists")
        dataset = dataset_hex(channel=channel or 15, name=name or "OpenThread-beef",
                              xp=secrets.token_hex(8), key=secrets.token_bytes(16))
        self._apply(dataset)
        return web.json_response({"active_tlvs": dataset, "role": self.role})

    async def h_diag(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        return web.json_response(diagnostics_sample())

    async def h_ota(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        if request.content_type != "application/octet-stream" or request.content_length is None:
            return self.error(400, "receive_failed")
        if self.ota_reject:
            await request.read()
            return self.error(400, self.ota_reject)
        self.ota_received = await request.read()
        self.uptime_s, self.ota_pending_verify = 0, True  # restart z nowym obrazem
        return web.json_response({"version": "v0.7.0", "rebooting": True})

    async def h_antenna(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        payload = await request.json()
        trial = payload["trial_id"]
        assert type(trial) is int and 1 <= trial <= 0x7fffffff
        self.status_busy_left = self.antenna_busy
        self.antenna = {"active": payload["active"], "pending": True, "remaining_s": 27,
                        "trial_id": 1 + trial % 0x7fffffff if self.antenna_mismatch else trial}
        return web.json_response({"ok": True})

    async def h_antenna_confirm(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        if await request.json() != {"trial_id": self.antenna["trial_id"]}:
            return self.error(409, "antenna_trial_mismatch")
        if self.antenna_save:
            self.antenna.update(pending=False, remaining_s=0, trial_id=0)
        return web.json_response({"ok": True})

    async def h_reboot(self, request: web.Request) -> web.Response:
        if (denied := self.auth(request)) is not None:
            return denied
        self.rebooted += 1
        return web.json_response({"rebooting": True})


def diagnostics_sample() -> dict[str, Any]:
    """Przykład z README (`GET /api/thread/diagnostics`) z wypełnionymi adresami."""
    return {
        "self": {"role": "leader", "rloc16": 1024, "ext_addr": "0a0b0c0d0e0f1011", "partition_id": 1,
                 "leader_router_id": 1, "router_id": 1, "channel": 15},
        "neighbors": [{"ext_addr": "2222222222222222", "rloc16": 2048, "is_child": False, "rx_on_when_idle": True,
                       "full_thread_device": True, "avg_rssi": -60, "last_rssi": -61, "link_quality_in": 3,
                       "link_margin": 40, "age_s": 5, "frame_error_rate": 0, "message_error_rate": 0, "version": 5}],
        "children": [{"ext_addr": "3333333333333333", "rloc16": 1025, "child_id": 1, "timeout_s": 240, "age_s": 10,
                      "rx_on_when_idle": False, "full_thread_device": False, "avg_rssi": -70, "last_rssi": -71,
                      "link_quality_in": 2, "supervision_interval_s": 0, "queued_messages": 0, "version": 5}],
        "routers": [{"router_id": 1, "rloc16": 1024, "ext_addr": "0a0b0c0d0e0f1011", "next_hop": 63, "path_cost": 0,
                     "link_quality_in": 0, "link_quality_out": 0, "age_s": 0, "link_established": False},
                    {"router_id": 2, "rloc16": 2048, "ext_addr": "2222222222222222", "next_hop": 2, "path_cost": 1,
                     "link_quality_in": 3, "link_quality_out": 2, "age_s": 5, "link_established": True}],
        "mac_counters": {"tx_total": 100, "tx_retry": 3, "tx_direct_max_retry_expiry": 0, "tx_err_cca": 1,
                         "rx_total": 200, "rx_err_fcs": 2, "rx_err_other": 0},
        "mle_counters": {"detached_role": 0, "child_role": 0, "router_role": 0, "leader_role": 1,
                         "attach_attempts": 0, "partition_id_changes": 0, "parent_changes": 0},
        "uptime_s": 3600,
    }


class FakeOtbr:
    """REST ot-br-posix: `GET /node/dataset/active` (text/plain = hex, 204 = brak datasetu)."""

    def __init__(self, dataset: str | None):
        self.dataset = dataset
        self.server: TestServer | None = None

    async def handler(self, request: web.Request) -> web.Response:
        if self.dataset is None:
            return web.Response(status=204)
        if request.headers.get("Accept") != "text/plain":
            return web.json_response({"networkName": "?"})
        return web.Response(text=self.dataset.upper(), content_type="text/plain")

    async def start(self) -> str:
        app = web.Application()
        app.add_routes([web.get("/node/dataset/active", self.handler)])
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        return f"http://127.0.0.1:{self.server.port}"

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.close()


class TlsRelay:
    """Pośrednik w sieci lokalnej, który kończy TLS własnym certyfikatem i przekazuje zapytania HTTP do
    prawdziwego pudełka (atak z przeglądu bezpieczeństwa: przy dowodzie tokenu przez `GET /api/prove`
    taki pośrednik przekazywał wyzwanie pudełku i dostawał potem token). Zapisuje, co dostał."""

    def __init__(self, box: FakeBox, cert: str = "attacker"):
        self.box, self.cert = box, cert
        self.requests: list[tuple[str, str, str | None]] = []
        self.server: TestServer | None = None

    async def handler(self, request: web.Request) -> web.Response:
        import aiohttp

        self.requests.append((request.method, request.path_qs, request.headers.get("Authorization")))
        headers = {k: v for k, v in request.headers.items() if k in ("Authorization", "Content-Type", "Accept")}
        async with aiohttp.ClientSession() as session:
            async with session.request(request.method, f"https://127.0.0.1:{self.box.port}{request.path_qs}",
                                       headers=headers, data=await request.read(), ssl=False) as response:
                return web.Response(status=response.status, body=await response.read(),
                                    content_type=response.content_type)

    async def start(self) -> None:
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.handler)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server(ssl=server_context(self.cert))

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.close()

    @property
    def port(self) -> int:
        assert self.server is not None and self.server.port is not None
        return self.server.port

    def record(self) -> dict[str, Any]:
        """Ogłoszenie mDNS z id prawdziwego pudełka i adresem pośrednika."""
        return self.box.record(port=self.port)


class TcpRelay:
    """Pośrednik przekazujący surowe bajty TCP do pudełka (bez kończenia TLS). Certyfikat się zgadza, bo
    sesja TLS kończy się w pudełku - pośrednik widzi tylko szyfrogram (`captured`)."""

    def __init__(self, box: FakeBox):
        self.box = box
        self.captured = bytearray()
        self.server: Any = None
        self.port = 0
        self._writers: list[Any] = []

    async def _pipe(self, reader: Any, writer: Any, capture: bool) -> None:
        try:
            while data := await reader.read(65536):
                if capture:
                    self.captured += data
                writer.write(data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()

    async def _client(self, reader: Any, writer: Any) -> None:
        import asyncio

        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.box.port)
        self._writers += [writer, up_writer]
        await asyncio.gather(self._pipe(reader, up_writer, True), self._pipe(up_reader, writer, False))

    async def start(self) -> None:
        import asyncio

        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
        for writer in self._writers:
            writer.close()

    def record(self) -> dict[str, Any]:
        return self.box.record(port=self.port)


class FakeSpinel:
    """Strumień Spinel pudełka Zigbee (main/rcp.c): TLS z certyfikatem pudełka, pierwsza linia z tokenem
    właściciela, odpowiedź `OK <wersja>` albo `ERR <kod>`, potem echo bajtów (atrapa radia)."""

    def __init__(self, box: FakeBox, prefix: bytes = b"M2S-SPINEL", session: Any = None):
        self.box = box
        self.prefix = prefix
        self.session = session          # async (reader, writer) po `OK`; None = echo bajtów
        self.server: Any = None
        self.writer: Any = None
        self.sessions = 0
        self.rejected = 0
        self.hellos: list[bytes] = []
        self.received = b""

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0, ssl=server_context(self.box.cert))
        self.box.spinel = self

    async def stop(self) -> None:
        if self.writer is not None:
            self.writer.close()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    @property
    def port(self) -> int:
        return self.server.sockets[0].getsockname()[1]

    async def _client(self, reader: Any, writer: Any) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            writer.close()
            return
        if not line:  # klient rozłączył się bez pierwszej linii (np. po złym certyfikacie)
            writer.close()
            return
        self.hellos.append(line)
        match = re.fullmatch(re.escape(self.prefix) + rb" 1 ([0-9a-f]{64})\r?\n", line)
        error = None
        if match is None:
            error = "bad_request"
        elif self.box.claimed_hash is None:
            error = "unclaimed"
        elif self.box._hash(match.group(1).decode()) != self.box.claimed_hash:
            error = "unauthorized"
        if error:
            self.rejected += 1
            writer.write(f"ERR {error}\n".encode())
            with contextlib.suppress(ConnectionError, OSError):
                await writer.drain()
            writer.close()
            return
        if self.writer is not None:
            self.writer.close()  # nowy klient zastępuje poprzedniego
        self.writer = writer
        self.sessions += 1
        writer.write(b"OK v0.6.0-zb\n")
        try:
            if self.session is not None:
                await self.session(reader, writer)
                return
            while data := await reader.read(4096):
                self.received += data
                writer.write(data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            if self.writer is writer:
                self.writer = None
            writer.close()

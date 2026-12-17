# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Atrapa pudełka radiowego: serwer HTTP mówiący kontraktem z radio-firmware/README.md (API 1)
oraz rekordy mDNS takie, jakie podaje MdnsDiscovery - bez prawdziwego multicastu.

Zachowanie jak firmware po zmianach z 2026-12-17: 503 `busy` także na `GET /api/status`, ścisłe typy
pól `POST /api/thread/form`, 413 `body_too_large` ponad 1023 B, błędy serwera HTTP jako JSON
(404 `not_found`, 405 `method_not_allowed`), pole `claim_pending` (atrapa starszego firmware: `legacy`),
dowód tokenu `GET /api/prove` (TXT `prove=1`, `"prove": true`; bez niego: `prove_supported = False`),
sprawdzanie `Host` (421 `bad_host`) i `Origin` (403 `bad_origin`), 409 `has_network` przy przejęciu
pudełka z siecią Thread, `unclaim` kasujące sieć, 500 `storage_failed` przy zatwierdzaniu przejęcia,
po OTA restart (uptime od zera) i obraz czekający na potwierdzenie zapytaniem z tokenem.
Uproszczenie: jedno przejęcie wstępne naraz (firmware: do 4, po jednym na adres klienta) i 429
`rate_limited` przy przejęciu tylko na żądanie (`claim_rate_limited`)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import struct
import time
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
from aiohttp.web_exceptions import HTTPMethodNotAllowed, HTTPNotFound

from m2s_bridge import radios

BOX_ID = "a1b2c3d4e5f6"
OTHER_ID = "0a0b0c0d0e0f"
MAX_BODY = 1023  # najwięcej bajtów treści PUT /api/thread/dataset i POST /api/thread/form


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

    def __init__(self, box_id: str = BOX_ID, chip: str = "esp32c6"):
        self.id, self.chip = box_id, chip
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
        self.rebooted = 0
        self.requests: list[tuple[str, str, str | None]] = []
        self.omr_prefix = "fd12:3456:789a:1::/64"
        self.prove_supported = True      # firmware z GET /api/prove
        self.prove_tokens = 10.0         # kubełek limitu dowodów (10, jeden żeton co 0,5 s)
        self.prove_at = time.monotonic()
        self.claim_rate_limited = False  # POST /api/claim -> 429 rate_limited
        self.storage_fail_left = 0       # ile zatwierdzeń przejęcia kończy się 500 storage_failed
        self.uptime_s = 3600
        self.ota_pending_verify = False
        self.host_names: set[str] = set()  # dodatkowe dozwolone wartości Host (bez portu)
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
            web.get("/api/prove", self.h_prove),
            web.get("/api/claim", self.h_claim_get),
            web.post("/api/claim", self.h_claim_post),
            web.get("/api/thread/dataset", self.h_dataset_get),
            web.put("/api/thread/dataset", self.h_dataset_put),
            web.post("/api/thread/form", self.h_form),
            web.get("/api/thread/diagnostics", self.h_diag),
            web.post("/api/ota", self.h_ota),
            web.post("/api/reboot", self.h_reboot),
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
        port - jeśli jest - równy portowi API."""
        match = re.fullmatch(r"(\[[^\]]*\]|[^:\[\]]+)(?::(\d+))?", value)
        if match is None:
            return False
        host, port = match.group(1), match.group(2)
        if port is not None and (not with_port or int(port) != self.port):
            return False
        names = {"127.0.0.1", f"m2s-radio-{self.id[6:]}", f"m2s-radio-{self.id[6:]}.local", *self.host_names}
        return host.lower().rstrip(".") in names

    @web.middleware
    async def _log(self, request: web.Request, handler: Any) -> web.StreamResponse:
        self.requests.append((request.method, request.path, request.headers.get("Authorization")))
        if not self._host_ok(request.headers.get("Host", "")):
            return self.error(421, "bad_host")
        origin = request.headers.get("Origin")
        if origin is not None and not (origin.startswith("http://") and self._host_ok(origin[7:])):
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

    def proof(self, nonce: str) -> str:
        """HMAC-SHA256(SHA-256(token) - czyli zapisany skrót, `m2s-prove-v1\\n<id>\\n<nonce>`)."""
        assert self.claimed_hash is not None
        return hmac.new(self.claimed_hash, f"m2s-prove-v1\n{self.id}\n{nonce}".encode(), hashlib.sha256).hexdigest()

    async def start(self, port: int | None = None) -> None:
        self.server = TestServer(self.app(), host="127.0.0.1", port=port)
        await self.server.start_server()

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
            b"txtvers": b"1", b"kind": b"thread-br", b"fw": b"v0.6.0-12-gabc1234", b"chip": self.chip.encode(),
            b"id": self.id.encode(), b"api": b"1", b"port": str(port or self.port).encode(),
            b"claimed": b"1" if self.is_claimed() else b"0", b"role": self.role.encode(),
        }
        if self.prove_supported:
            props[b"prove"] = b"1"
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

    async def h_status(self, request: web.Request) -> web.Response:
        return web.json_response({
            "api": 1, "kind": "thread-br", "fw": "v0.6.0-12-gabc1234", "chip": self.chip, "id": self.id,
            "hostname": f"m2s-radio-{self.id[6:]}", "uptime_s": self.uptime_s, "reset_reason": "poweron",
            "claimed": self.is_claimed(), **self._claim_fields(),
            **({"prove": True} if self.prove_supported else {}),
            "claim_window_s": 600 if self.window_open and not self.is_claimed() else 0,
            "wifi": {"configured": True, "connected": True, "rssi": -58, "ip": "127.0.0.1"},
            "thread": self._thread(), "heap": {"free": 120000, "min_free": 90000},
            "ota": {"running": "ota_0", "pending_verify": self.ota_pending_verify},
        })

    async def h_prove(self, request: web.Request) -> web.Response:
        if not self.prove_supported:
            return self.error(404, "not_found")  # starszy firmware
        nonce = request.query.get("nonce", "")
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){16,32}", nonce):
            return self.error(400, "invalid_nonce")
        now = time.monotonic()
        self.prove_tokens = min(10.0, self.prove_tokens + (now - self.prove_at) / 0.5)
        self.prove_at = now
        if self.prove_tokens < 1:
            return self.error(429, "rate_limited")
        self.prove_tokens -= 1
        self._expire()
        if self.claimed_hash is None:  # także w czasie przejęcia wstępnego
            return self.error(403, "unclaimed")
        return web.json_response({"id": self.id, "nonce": nonce.lower(), "proof": self.proof(nonce.lower())})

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
        if self.dataset:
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
        self.ota_received = await request.read()
        self.uptime_s, self.ota_pending_verify = 0, True  # restart z nowym obrazem
        return web.json_response({"version": "v0.7.0", "rebooting": True})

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

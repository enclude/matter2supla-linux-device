# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełko radiowe Zigbee jako gniazdo TCP dla serwera Ziggurat (`m2s-bridge radio-link`).

Pudełko Zigbee (`radio-firmware/`, rodzaj `zigbee-rcp`) wystawia strumień Spinel/HDLC swojego radia
802.15.4 przez TLS (port z TXT `sp`, domyślnie 6638). Ten program nasłuchuje na 127.0.0.1 i dla każdego
połączenia serwera Ziggurat:
1. czyta `radios.json` (wybór `zigbee_radio`, adres, port, token, przypięty odcisk certyfikatu) - za każdym
   razem od nowa, więc zmiana radia albo adresu pudełka w panelu działa bez restartu,
2. łączy się z pudełkiem przez TLS i sprawdza odcisk SHA-256 certyfikatu (postać DER) zaraz po
   uzgodnieniu - przy niezgodności nic nie jest wysyłane (tak samo jak `BoxClient` w `radios.py`),
3. wysyła pierwszą linię `M2S-SPINEL 1 <token>` i czeka na `OK <wersja>` (albo `ERR <kod>`),
4. przekazuje bajty w obie strony; koniec jednej strony kończy drugą (Ziggurat łączy się ponownie
   i sam ustawia radio od nowa - nie ma ono stanu sieci).

Gdy pudełko nie odpowiada, połączenie serwera Ziggurat jest zamykane dopiero po rosnącej przerwie
(1-30 s), żeby jego ponowienia nie zalewały pudełka uzgodnieniami TLS.

Model zaufania: program działa jako ten sam użytkownik co łącznik (uid 1000), z `config/` tylko do
odczytu, i nie ma żadnych uprawnień ponad to, co łącznik już ma - token i odcisk są w pliku łącznika.
Nasłuch domyślnie tylko na 127.0.0.1 (strumień jest za tym gniazdem niezaszyfrowany i bez hasła).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import re
import socket
import ssl
import time
from pathlib import Path
from typing import Any

from .serial_tcp import parse_listen

log = logging.getLogger(__name__)

PROTOCOL_LINE = "M2S-SPINEL 1 {token}\n"
CONNECT_TIMEOUT_SEC = 10.0
HELLO_TIMEOUT_SEC = 10.0
BACKOFF_SEC = (1.0, 30.0)
WATCH_SEC = 5.0
CHUNK = 4096
MAX_LINE = 128
TOKEN_RE = re.compile(r"[0-9a-f]{64}")
FP_RE = re.compile(r"[0-9a-f]{64}")
DEFAULT_SPINEL_PORT = 6638
DEFAULT_ZNCP_PORT = 6639
KIND_RCP = "zigbee-rcp"
KIND_ZNCP = "zigbee-ncp"

ERRORS = {
    "unauthorized": "pudełko odrzuciło token (zresetowane albo przejęte przez inną bramkę) - przejmij je ponownie w panelu",
    "unclaimed": "pudełko nie ma właściciela (zresetowane) - przejmij je ponownie w panelu",
    "bad_request": "pudełko nie zrozumiało pierwszej linii (niezgodna wersja firmware?)",
    "storage_failed": "pudełko nie odczytało tokenu z pamięci - spróbuj ponownie",
}


class LinkError(Exception):
    """Błąd połączenia z pudełkiem (treść po polsku, bez tokenu)."""


@dataclasses.dataclass(frozen=True)
class Target:
    box_id: str
    name: str
    address: str
    port: int
    token: str = dataclasses.field(repr=False)
    pin: str


def load_target(path: Path, kind: str = KIND_RCP) -> Target:
    """Pudełko wybrane jako radio Zigbee z `radios.json` (zapisuje go łącznik).

    `kind`: `zigbee-rcp` (strumień Spinel dla serwera Ziggurat, port `spinel_port`) albo `zigbee-ncp`
    (koordynator na układzie, protokół M2S-ZNCP, port `zncp_port`)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LinkError(f"brak {path} - przejmij pudełko Zigbee w panelu (zakładka Radia)") from None
    except (OSError, ValueError) as err:
        raise LinkError(f"nie można odczytać {path.name}: {type(err).__name__}") from None
    box_id = data.get("zigbee_radio") if isinstance(data, dict) else None
    if not box_id:
        raise LinkError("żadne pudełko nie jest radiem Zigbee - wybierz je w panelu („Użyj jako radio Zigbee”)")
    item = next((r for r in data.get("radios", []) if isinstance(r, dict) and r.get("id") == box_id), None)
    if item is None:
        raise LinkError("pudełko wybrane jako radio Zigbee nie jest przejęte")
    token, pin = str(item.get("token", "")), str(item.get("cert_sha256", ""))
    address = str(item.get("address", ""))
    try:
        if kind == KIND_ZNCP:
            port = int(item.get("zncp_port") or DEFAULT_ZNCP_PORT)
        else:
            port = int(item.get("spinel_port") or DEFAULT_SPINEL_PORT)
    except (TypeError, ValueError):
        port = 0
    if item.get("kind") != kind:
        raise LinkError(f"pudełko wybrane jako radio Zigbee nie jest rodzaju {kind}")
    if not TOKEN_RE.fullmatch(token) or not FP_RE.fullmatch(pin) or not item.get("confirmed", True):
        raise LinkError("pudełko nie jest w pełni przejęte (brak tokenu albo przypiętego certyfikatu)")
    if not address or not 0 < port < 65536:
        raise LinkError("nie znam adresu pudełka - czy jest widoczne w sieci?")
    return Target(str(box_id), str(item.get("name") or box_id), address, port, token, pin)


def _tls_context() -> ssl.SSLContext:
    # Certyfikat pudełka jest samopodpisany: zamiast urzędu i nazwy - przypięty odcisk (sprawdzany niżej).
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _tune(writer: asyncio.StreamWriter, keepalive: bool) -> None:
    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    with contextlib.suppress(OSError):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if keepalive:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for name, value in (("TCP_KEEPIDLE", 15), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
                if hasattr(socket, name):
                    sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)


async def connect_box(target: Target, timeout: float = CONNECT_TIMEOUT_SEC, line: str = PROTOCOL_LINE
                      ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str]:
    """TLS z przypiętym certyfikatem, pierwsza linia z tokenem (`line`, `{token}` w środku). Zwraca strumienie
    i wersję firmware."""
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(target.address, target.port, ssl=_tls_context(), server_hostname=None),
            timeout)
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as err:
        raise LinkError(f"brak połączenia z pudełkiem {target.address}:{target.port} ({type(err).__name__})") from None
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True) or b""
        got = hashlib.sha256(der).hexdigest()
        if got != target.pin:
            raise LinkError(f"pod adresem {target.address} odpowiada inny certyfikat (odcisk {got[:16]}…) niż "
                            "przypięty przy przejęciu - nic nie zostało wysłane")
        _tune(writer, keepalive=True)
        writer.write(line.format(token=target.token).encode("ascii"))
        await writer.drain()
        try:
            line = await asyncio.wait_for(reader.readuntil(b"\n"), HELLO_TIMEOUT_SEC)
        except asyncio.LimitOverrunError:
            raise LinkError("pudełko odpowiedziało w nieznanym formacie") from None
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError, ssl.SSLError) as err:
            raise LinkError(f"pudełko nie odpowiedziało na pierwszą linię ({type(err).__name__})") from None
        text = line[:MAX_LINE].decode("ascii", errors="replace").strip()
        if text.startswith("OK"):
            return reader, writer, text[2:].strip()
        code = text[4:].strip() if text.startswith("ERR ") else ""
        raise LinkError(ERRORS.get(code, f"pudełko odrzuciło połączenie ({text[:40] or 'bez odpowiedzi'})"))
    except BaseException:
        writer.close()
        raise


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(ConnectionError, OSError, ssl.SSLError, asyncio.IncompleteReadError):
        while data := await reader.read(CHUNK):
            writer.write(data)
            await writer.drain()


class BoxLink:
    """Jeden klient (serwer Ziggurat) naraz; nowy zastępuje poprzedniego."""

    def __init__(self, radios_path: Path, watch_sec: float = WATCH_SEC, backoff: tuple[float, float] = BACKOFF_SEC):
        self.radios_path = radios_path
        self.watch_sec = watch_sec
        self.backoff = backoff
        self.failures = 0
        self.sessions = 0
        self._current: asyncio.Task[Any] | None = None

    def _delay(self) -> float:
        return min(self.backoff[0] * (2 ** max(self.failures - 1, 0)), self.backoff[1])

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        old, self._current = self._current, asyncio.current_task()
        if old is not None and not old.done():
            log.info("nowy klient zastępuje poprzedniego")
            old.cancel()
        _tune(writer, keepalive=False)
        box_writer: asyncio.StreamWriter | None = None
        try:
            try:
                target = await asyncio.to_thread(load_target, self.radios_path)
                box_reader, box_writer, version = await connect_box(target)
            except LinkError as err:
                self.failures += 1
                delay = self._delay()
                log.warning("radio Zigbee: %s - ponowienie za %.0f s", err, delay)
                await asyncio.sleep(delay)
                return
            self.failures = 0
            self.sessions += 1
            started = time.monotonic()
            log.info("radio Zigbee: połączono z %s (%s:%d, firmware %s)", target.name, target.address, target.port,
                     version or "?")
            tasks = [asyncio.ensure_future(_pipe(reader, box_writer)),
                     asyncio.ensure_future(_pipe(box_reader, writer)),
                     asyncio.ensure_future(self._watch(target))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            why = ("serwer Ziggurat się rozłączył" if tasks[0] in done else
                   "pudełko się rozłączyło" if tasks[1] in done else "zmiana radia albo adresu w panelu")
            log.info("radio Zigbee: koniec sesji po %.0f s - %s", time.monotonic() - started, why)
        finally:
            for w in (box_writer, writer):
                if w is not None:
                    w.close()
            if self._current is asyncio.current_task():
                self._current = None

    async def _watch(self, target: Target) -> None:
        """Kończy sesję, gdy w `radios.json` zmieni się radio Zigbee, adres, port, token albo odcisk."""
        while True:
            await asyncio.sleep(self.watch_sec)
            try:
                now = await asyncio.to_thread(load_target, self.radios_path)
            except LinkError:
                return
            if now != target:
                return


async def serve(radios_path: Path, host: str, port: int) -> int:
    link = BoxLink(radios_path)
    server = await asyncio.start_server(link.handle, host, port)
    log.info("radio Zigbee przez pudełko: nasłuch na %s:%d, pudełko z %s", host, port, radios_path)
    async with server:
        await server.serve_forever()
    return 0


def main(radios: str, listen: str) -> int:
    host, port = parse_listen(listen)
    if host not in ("127.0.0.1", "::1", "localhost") and not os.environ.get("M2S_RADIO_LINK_ANY_HOST"):
        log.error("nasłuch tylko na 127.0.0.1 - strumień radia za tym gniazdem jest bez hasła")
        return 1
    return asyncio.run(serve(Path(radios), host, port))

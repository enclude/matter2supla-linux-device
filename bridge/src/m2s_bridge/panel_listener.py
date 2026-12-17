# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Gniazdo panelu: HTTPS i HTTP na jednym porcie.

Pierwszy bajt połączenia rozstrzyga: 0x16 (początek uzgadniania TLS) - HTTPS; inaczej zwykły HTTP.
Zwykły HTTP z pętli zwrotnej (tunel SSH, skrypty na hoście, pośrednik na tym samym hoście) jest
obsługiwany jak dawniej, a z sieci dostaje przekierowanie 307 na https:// pod tym samym adresem -
zakładki i stare odnośniki `http://<bramka>:8099` dalej działają, a hasło nie idzie otwartym tekstem.
Bez gotowego certyfikatu (HTTPS wyłączone albo błąd) wszystko idzie po HTTP.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import re
import socket
from typing import Any, Callable

from .tls import PanelTls

log = logging.getLogger(__name__)

SNIFF_TIMEOUT = 15.0        # czas na pierwszy bajt (przeglądarki otwierają połączenia na zapas)
REDIRECT_TIMEOUT = 10.0
HANDSHAKE_TIMEOUT = 15.0
MAX_PENDING = 64            # połączenia czekające na pierwszy bajt albo na przekierowanie
MAX_HEAD = 8192
_HOST_RE = re.compile(r"[A-Za-z0-9.\-:\[\]%]{1,262}")


def _is_loopback(address: str) -> bool:
    import ipaddress
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or bool(getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback)


def redirect_response(head: bytes, host_ok: Callable[[str], bool]) -> bytes:
    """Odpowiedź na zwykły HTTP z sieci: 307 na https:// (ten sam host i port, ta sama ścieżka).
    307, nie 301: przeglądarka nie zapamięta przekierowania, gdy HTTPS zostanie wyłączone."""
    text = head.decode("latin-1", "replace")
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    target = parts[1] if len(parts) == 3 and parts[1].startswith("/") else "/"
    target = "".join(c for c in target if 0x21 <= ord(c) < 0x7F) or "/"
    if target.startswith("//"):
        target = "/"
    host = ""
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "host":
            host = value.strip()
            break
    if not host or not _HOST_RE.fullmatch(host) or not host_ok(host):
        body = b'{"error": "nieznana nazwa hosta - dopisz ja do M2S_WEB_HOSTS"}'
        return (b"HTTP/1.1 421 Misdirected Request\r\nContent-Type: application/json\r\n"
                b"Content-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body))
    location = f"https://{host}{target}"
    body = f'<a href="{location}">{location}</a>\n'.encode()
    return (f"HTTP/1.1 307 Temporary Redirect\r\nLocation: {location}\r\nCache-Control: no-store\r\n"
            f"Content-Type: text/html\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body


class PanelListener:
    """Własna pętla accept zamiast `web.TCPSite`: połączenie trafia do serwera aiohttp z TLS albo bez."""

    def __init__(self, factory: Callable[[], asyncio.Protocol], tls: PanelTls | None,
                 host_ok: Callable[[str], bool]) -> None:
        self.factory = factory
        self.tls = tls
        self.host_ok = host_ok
        self.plain_allowed: Callable[[str], bool] = _is_loopback   # zwykły HTTP bez przekierowania
        self._sockets: list[socket.socket] = []
        self._tasks: set[asyncio.Task[Any]] = set()
        self._pending = 0

    @property
    def ports(self) -> list[int]:
        return [s.getsockname()[1] for s in self._sockets]

    async def start(self, host: str, port: int) -> None:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
        seen = set()
        for family, kind, proto, _, address in infos:
            if (family, address) in seen:
                continue
            seen.add((family, address))
            sock = socket.socket(family, kind, proto)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind(address)
                sock.listen(128)
                sock.setblocking(False)
            except OSError as err:
                sock.close()
                if err.errno == errno.EADDRNOTAVAIL and len(infos) > 1:   # np. ::1 bez IPv6
                    continue
                raise
            self._sockets.append(sock)
        if not self._sockets:
            raise OSError(f"nie można otworzyć portu {port} na {host}")
        for sock in self._sockets:
            self._spawn(self._accept_loop(sock))

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        for sock in self._sockets:
            sock.close()
        self._sockets = []

    async def _accept_loop(self, lsock: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                conn, address = await loop.sock_accept(lsock)
            except asyncio.CancelledError:
                raise
            except OSError as err:   # np. EMFILE - chwila przerwy zamiast pętli bez końca
                log.warning("panel: błąd przyjęcia połączenia: %s", err)
                await asyncio.sleep(0.5)
                continue
            if self._pending >= MAX_PENDING:
                conn.close()
                continue
            self._spawn(self._dispatch(conn, address))

    async def _peek(self, conn: socket.socket) -> bytes:
        loop = asyncio.get_running_loop()
        fd = conn.fileno()
        while True:
            try:
                return conn.recv(1, socket.MSG_PEEK)
            except (BlockingIOError, InterruptedError):
                pass
            ready = loop.create_future()
            loop.add_reader(fd, lambda: ready.done() or ready.set_result(None))
            try:
                await ready
            finally:
                loop.remove_reader(fd)

    async def _dispatch(self, conn: socket.socket, address: Any) -> None:
        loop = asyncio.get_running_loop()
        conn.setblocking(False)
        remote = address[0] if isinstance(address, tuple) else ""
        self._pending += 1
        try:
            try:
                first = await asyncio.wait_for(self._peek(conn), SNIFF_TIMEOUT)
            except (asyncio.TimeoutError, OSError):
                conn.close()
                return
            if not first:
                conn.close()
                return
            context = self.tls.context if self.tls is not None else None
            if context is not None and first == b"\x16":
                mode = "tls"
            elif context is None or self.plain_allowed(remote):
                mode = "plain"
            else:
                await self._redirect(conn)
                return
        finally:
            self._pending -= 1
        try:
            if mode == "tls":
                await loop.connect_accepted_socket(self.factory, conn, ssl=context,
                                                   ssl_handshake_timeout=HANDSHAKE_TIMEOUT)
            else:
                await loop.connect_accepted_socket(self.factory, conn)
        except (OSError, asyncio.TimeoutError, ConnectionError) as err:
            # Najczęściej przeglądarka bez zaufania do certyfikatu przerywa uzgadnianie - to nie błąd bramki.
            log.debug("panel: połączenie %s z %s przerwane: %s", mode, remote, err)
            conn.close()

    async def _redirect(self, conn: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        head = b""
        try:
            async with asyncio.timeout(REDIRECT_TIMEOUT):
                while b"\r\n\r\n" not in head and len(head) < MAX_HEAD:
                    chunk = await loop.sock_recv(conn, MAX_HEAD)
                    if not chunk:
                        break
                    head += chunk
                if head:
                    await loop.sock_sendall(conn, redirect_response(head[:MAX_HEAD], self.host_ok))
        except (asyncio.TimeoutError, OSError):
            pass
        finally:
            conn.close()

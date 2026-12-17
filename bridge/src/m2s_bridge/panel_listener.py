# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Gniazdo panelu: HTTPS i HTTP na jednym porcie.

Pierwszy bajt połączenia rozstrzyga: 0x16 (początek uzgadniania TLS) - HTTPS; inaczej zwykły HTTP.
Zwykły HTTP z pętli zwrotnej (tunel SSH, skrypty na hoście, pośrednik na tym samym hoście) jest
obsługiwany jak dawniej, a z sieci dostaje przekierowanie 307 na https:// pod tym samym adresem -
zakładki i stare odnośniki `http://<bramka>:8099` dalej działają, a hasło nie idzie otwartym tekstem.
Bez gotowego certyfikatu (HTTPS wyłączone albo błąd) wszystko idzie po HTTP.

Limity połączeń (bez logowania każdy w sieci może otworzyć połączenie, więc muszą działać przed nim):
na jeden adres IPv4 (dla IPv6 na sieć /64) najwyżej MAX_PENDING_PER_ADDRESS połączeń czekających na
pierwszy bajt i MAX_PER_ADDRESS w ogóle; wszystkie adresy z sieci razem - MAX_PENDING i MAX_ACTIVE.
Pętla zwrotna ma osobną pulę, więc klienci z sieci nie zablokują panelu na samym hoście. Połączenie,
które w HEAD_TIMEOUT od przyjęcia (z uzgadnianiem TLS) nie dostarczyło pełnego nagłówka pierwszego
żądania, jest zamykane; dalsze żądania i bezczynność między nimi pilnuje aiohttp (keepalive_timeout).
Długie żądania (WebSocket, wysyłanie kopii) nie są ograniczane - liczy się tylko pierwszy nagłówek.
"""

from __future__ import annotations

import asyncio
import errno
import ipaddress
import logging
import re
import socket
from typing import Any, Callable

from .tls import PanelTls

log = logging.getLogger(__name__)

SNIFF_TIMEOUT = 5.0         # czas na pierwszy bajt (przeglądarki otwierają połączenia na zapas)
REDIRECT_TIMEOUT = 10.0
HANDSHAKE_TIMEOUT = 10.0
HEAD_TIMEOUT = 20.0         # od przyjęcia do pełnego nagłówka pierwszego żądania (z uzgadnianiem TLS)
KEEPALIVE_TIMEOUT = 75.0    # bezczynność między żądaniami (dla AppRunner; domyślne aiohttp to ok. godziny)
MAX_PENDING = 64            # z sieci razem: czekające na pierwszy bajt albo na przekierowanie
MAX_ACTIVE = 256            # z sieci razem: wszystkie połączenia (czekające i przekazane do aiohttp)
MAX_PENDING_PER_ADDRESS = 8
MAX_PER_ADDRESS = 32
MAX_PENDING_LOCAL = 64      # pętla zwrotna (osobna pula)
MAX_ACTIVE_LOCAL = 256
MAX_HEAD = 8192
_HOST_RE = re.compile(r"[A-Za-z0-9.\-:\[\]%]{1,262}")


def address_key(address: str | None) -> str:
    """Klucz limitów: adres IPv4, a dla IPv6 cała sieć /64 (jeden host ma ich zwykle tysiące)."""
    try:
        ip = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return address or "?"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


def _is_loopback(address: str) -> bool:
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


class _Slot:
    """Jedno połączenie w limitach: zwalniane dokładnie raz (zamknięcie albo odmowa)."""

    __slots__ = ("listener", "key", "local", "pending", "released")

    def __init__(self, listener: "PanelListener", key: str, local: bool) -> None:
        self.listener, self.key, self.local = listener, key, local
        self.pending = True
        self.released = False

    def handed_off(self) -> None:
        if self.pending and not self.released:
            self.pending = False
            self.listener._count(self, pending=-1)

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        if self.pending:
            self.listener._count(self, pending=-1)
        self.listener._count(self, active=-1)


class _HeadWatch(asyncio.Protocol):
    """Pośrednik przed protokołem aiohttp: zamyka połączenie bez pełnego nagłówka pierwszego żądania
    w terminie i zwalnia miejsce w limitach po zamknięciu. Wszystko inne przekazuje bez zmian."""

    def __init__(self, inner: asyncio.Protocol, slot: _Slot, deadline: float) -> None:
        self.inner, self.slot, self.deadline = inner, slot, deadline
        self.head_done = False
        self._tail = b""
        self._timer: asyncio.TimerHandle | None = None
        self.transport: asyncio.BaseTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport
        loop = asyncio.get_running_loop()
        self._timer = loop.call_at(max(self.deadline, loop.time()), self._expire)
        self.inner.connection_made(transport)

    def _expire(self) -> None:
        self._timer = None
        if not self.head_done and self.transport is not None:
            log.debug("panel: połączenie bez nagłówka żądania w %.0f s - zamknięte", HEAD_TIMEOUT)
            self.transport.abort()

    def data_received(self, data: bytes) -> None:
        if not self.head_done:
            window = self._tail + data
            if b"\r\n\r\n" in window:
                self.head_done = True
                self._tail = b""
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
            else:
                self._tail = window[-3:]
        self.inner.data_received(data)

    def eof_received(self) -> bool | None:
        return self.inner.eof_received()

    def pause_writing(self) -> None:
        self.inner.pause_writing()

    def resume_writing(self) -> None:
        self.inner.resume_writing()

    def connection_lost(self, exc: Exception | None) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self.slot.release()
        self.inner.connection_lost(exc)


class PanelListener:
    """Własna pętla accept zamiast `web.TCPSite`: połączenie trafia do serwera aiohttp z TLS albo bez."""

    def __init__(self, factory: Callable[[], asyncio.Protocol], tls: PanelTls | None,
                 host_ok: Callable[[str], bool]) -> None:
        self.factory = factory
        self.tls = tls
        self.host_ok = host_ok
        self.plain_allowed: Callable[[str], bool] = _is_loopback   # zwykły HTTP bez przekierowania
        self.is_local: Callable[[str], bool] = _is_loopback        # osobna pula limitów
        self._sockets: list[socket.socket] = []
        self._tasks: set[asyncio.Task[Any]] = set()
        self._pending = 0
        # [czekające, wszystkie] - razem dla sieci, razem dla pętli zwrotnej i na każdy adres z sieci
        self._totals = {False: [0, 0], True: [0, 0]}
        self._by_key: dict[str, list[int]] = {}

    @property
    def ports(self) -> list[int]:
        return [s.getsockname()[1] for s in self._sockets]

    def _admit(self, remote: str) -> _Slot | None:
        local = self.is_local(remote)
        key = "local" if local else address_key(remote)
        pending, active = self._totals[local]
        if local:
            if pending >= MAX_PENDING_LOCAL or active >= MAX_ACTIVE_LOCAL:
                return None
        else:
            per = self._by_key.get(key, (0, 0))
            if (pending >= MAX_PENDING or active >= MAX_ACTIVE
                    or per[0] >= MAX_PENDING_PER_ADDRESS or per[1] >= MAX_PER_ADDRESS):
                return None
        slot = _Slot(self, key, local)
        self._count(slot, pending=1, active=1)
        return slot

    def _count(self, slot: _Slot, *, pending: int = 0, active: int = 0) -> None:
        totals = self._totals[slot.local]
        totals[0] += pending
        totals[1] += active
        self._pending = self._totals[False][0] + self._totals[True][0]
        if slot.local:
            return
        per = self._by_key.setdefault(slot.key, [0, 0])
        per[0] += pending
        per[1] += active
        if per[1] <= 0:
            del self._by_key[slot.key]

    def stats(self) -> dict[str, Any]:
        """Liczniki (dla testów i diagnostyki)."""
        return {"lan": tuple(self._totals[False]), "local": tuple(self._totals[True]),
                "addresses": {k: tuple(v) for k, v in self._by_key.items()}}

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
            remote = address[0] if isinstance(address, tuple) else ""
            slot = self._admit(remote)
            if slot is None:
                conn.close()
                continue
            self._spawn(self._dispatch(conn, remote, slot))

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

    async def _dispatch(self, conn: socket.socket, remote: str, slot: _Slot) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + HEAD_TIMEOUT
        handed = False
        try:
            conn.setblocking(False)
            try:
                first = await asyncio.wait_for(self._peek(conn), SNIFF_TIMEOUT)
            except (asyncio.TimeoutError, OSError):
                return
            if not first:
                return
            context = self.tls.context if self.tls is not None else None
            if context is not None and first == b"\x16":
                mode = "tls"
            elif context is None or self.plain_allowed(remote):
                mode = "plain"
            else:
                await self._redirect(conn)
                return
            slot.handed_off()
            factory = lambda: _HeadWatch(self.factory(), slot, deadline)   # noqa: E731
            try:
                if mode == "tls":
                    await loop.connect_accepted_socket(factory, conn, ssl=context,
                                                       ssl_handshake_timeout=HANDSHAKE_TIMEOUT)
                else:
                    await loop.connect_accepted_socket(factory, conn)
                handed = True   # od teraz miejsce zwalnia _HeadWatch.connection_lost
            except (OSError, asyncio.TimeoutError, ConnectionError) as err:
                # Najczęściej przeglądarka bez zaufania do certyfikatu przerywa uzgadnianie - to nie błąd bramki.
                log.debug("panel: połączenie %s z %s przerwane: %s", mode, remote, err)
        finally:
            if not handed:
                conn.close()
                slot.release()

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

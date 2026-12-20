# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""HTTPS panelu: lokalny urząd certyfikacji, certyfikat serwera, odnawianie, gniazdo HTTP/HTTPS."""

from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import os
import ssl
import stat

import aiohttp
import pytest
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from m2s_bridge import tls as tlsmod
from m2s_bridge.panel_listener import PanelListener, redirect_response
from m2s_bridge.tls import LocalCA, PanelTls, TlsError, TlsSettings
from m2s_bridge.web import create_app, host_allowed

from conftest import PANEL_PASSWORD

NOW = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def make_ca(tmp_path, names=("bramka", "bramka.local", "localhost"), addresses=("127.0.0.1", "::1", "192.168.1.20"),
            clock=None, extra=()):
    state = {"names": list(names), "addresses": [ipaddress.ip_address(a) for a in addresses]}
    ca = LocalCA(tmp_path / "tls", extra, names=lambda: list(state["names"]),
                 addresses=lambda: list(state["addresses"]), clock=clock or Clock())
    return ca, state


def load(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def sans(cert):
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return set(san.get_values_for_type(x509.DNSName)) | {str(a) for a in san.get_values_for_type(x509.IPAddress)}


def test_ca_has_name_constraints_pathlen_and_private_key_mode(tmp_path):
    ca, _ = make_ca(tmp_path, extra=["panel.example.pl"])
    assert ca.ensure_ca() is True
    cert = load(tmp_path / "tls" / "ca.crt")
    basic = cert.extensions.get_extension_for_class(x509.BasicConstraints)
    assert basic.critical and basic.value.ca and basic.value.path_length == 0
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage)
    assert usage.critical and usage.value.key_cert_sign and not usage.value.digital_signature
    nc = cert.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical
    permitted = nc.value.permitted_subtrees
    dns = {s.value for s in permitted if isinstance(s, x509.DNSName)}
    nets = {str(s.value) for s in permitted if isinstance(s, x509.IPAddress)}
    assert {"localhost", "local", "home.arpa", "internal", "lan", "bramka"} <= dns
    assert "bramka.local" not in dns   # obejmuje ją "local"
    assert {"192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "127.0.0.0/8", "fc00::/7", "::1/128"} <= nets
    assert not any(n.startswith("0.0.0.0") or n == "::/0" for n in nets)
    assert isinstance(cert.public_key(), ec.EllipticCurvePublicKey) and cert.public_key().curve.name == "secp256r1"
    assert cert.not_valid_after_utc - cert.not_valid_before_utc > dt.timedelta(days=3600)
    assert stat.S_IMODE(os.stat(tmp_path / "tls" / "ca.key").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tmp_path / "tls").st_mode) == 0o700
    # drugi start: ten sam urząd
    again, _ = make_ca(tmp_path)
    assert again.ensure_ca() is False and again.ca_fingerprint == ca.ca_fingerprint
    assert len(ca.ca_fingerprint.split(":")) == 32


def test_server_certificate_sans_validity_and_exclusions(tmp_path):
    ca, state = make_ca(tmp_path)
    ca.ensure_ca()
    state["addresses"].append(ipaddress.ip_address("203.0.113.7"))   # adres publiczny - poza ograniczeniami
    state["names"].append("bramka.example.com")                      # nazwa spoza ograniczeń (dodana po urzędzie)
    assert ca.ensure_server() == "brak certyfikatu serwera"
    cert = load(tmp_path / "tls" / "server.crt")
    assert sans(cert) == {"bramka", "bramka.local", "localhost", "127.0.0.1", "::1", "192.168.1.20"}
    assert set(ca.excluded) == {"203.0.113.7", "bramka.example.com"}
    assert cert.not_valid_after_utc - NOW == dt.timedelta(days=tlsmod.SERVER_VALID_DAYS)
    assert tlsmod.SERVER_VALID_DAYS <= 398
    assert not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert stat.S_IMODE(os.stat(tmp_path / "tls" / "server.key").st_mode) == 0o600
    assert ca.ensure_server() is None   # nic się nie zmieniło


def test_renewal_on_expiry_new_address_and_clock_jump(tmp_path):
    clock = Clock()
    ca, state = make_ca(tmp_path, clock=clock)
    ca.ensure_ca()
    ca.ensure_server()
    first = load(tmp_path / "tls" / "server.crt").serial_number
    clock.now = NOW + dt.timedelta(days=50)
    assert ca.ensure_server() is None
    clock.now = NOW + dt.timedelta(days=tlsmod.SERVER_VALID_DAYS - tlsmod.RENEW_BEFORE_DAYS + 1)
    assert ca.ensure_server() == "certyfikat wkrótce wygasa"
    second = load(tmp_path / "tls" / "server.crt").serial_number
    assert second != first
    state["addresses"].append(ipaddress.ip_address("10.1.2.3"))
    assert ca.ensure_server().startswith("nowe nazwy lub adresy: 10.1.2.3")
    # adres, który zniknął, nie wymusza nowego certyfikatu (bez zbędnej rotacji)
    state["addresses"].remove(ipaddress.ip_address("192.168.1.20"))
    assert ca.ensure_server() is None
    clock.now = NOW - dt.timedelta(days=5)   # zegar cofnięty (np. start przed synchronizacją czasu)
    assert ca.ensure_server() == "certyfikat jeszcze nieważny (zmiana zegara)"


def test_unsynchronised_clock_postpones_creation(tmp_path):
    ca, _ = make_ca(tmp_path, clock=Clock(dt.datetime(1970, 1, 2, tzinfo=dt.timezone.utc)))
    with pytest.raises(TlsError, match="zegar"):
        ca.ensure_ca()
    panel = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca)
    assert panel.refresh() is False and panel.context is None and "zegar" in panel.error
    assert panel.info()["active"] is False


def test_broken_ca_is_replaced_and_kept_aside(tmp_path):
    ca, _ = make_ca(tmp_path)
    ca.ensure_ca()
    old = ca.ca_fingerprint
    (tmp_path / "tls" / "ca.key").write_text("uszkodzony")
    fresh, _ = make_ca(tmp_path)
    assert fresh.ensure_ca() is True and fresh.ca_fingerprint != old
    assert any(p.name.startswith("ca.key.broken-") for p in (tmp_path / "tls").iterdir())


def test_server_cert_from_another_ca_is_reissued(tmp_path):
    ca, _ = make_ca(tmp_path)
    ca.ensure_ca()
    ca.ensure_server()
    for name in ("ca.crt", "ca.key"):
        (tmp_path / "tls" / name).unlink()
    other, _ = make_ca(tmp_path)
    other.ensure_ca()
    assert other.server_reason() == "certyfikat wystawił inny urząd"


def test_settings_from_env(tmp_path):
    assert TlsSettings.from_env({}, tmp_path).mode == "local-ca"
    assert TlsSettings.from_env({"M2S_DATA_DIR": "/data"}).directory == tlsmod.Path("/data/tls")
    assert TlsSettings.from_env({"M2S_WEB_TLS": "off"}).mode == "off"
    files = TlsSettings.from_env({"M2S_WEB_TLS_CERT": "/c/f.pem", "M2S_WEB_TLS_KEY": "/c/k.pem"})
    assert files.mode == "files" and str(files.cert_file) == "/c/f.pem"
    with pytest.raises(TlsError):
        TlsSettings.from_env({"M2S_WEB_TLS_CERT": "/c/f.pem"})
    with pytest.raises(TlsError):
        TlsSettings.from_env({"M2S_WEB_TLS": "moze"})


def _issue(ca_key, ca_cert, name):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))
            .not_valid_after(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


async def _serve_hello(tmp_path, cert_pem, key_pem):
    """Serwer TLS na 127.0.0.1 z danym certyfikatem (do sprawdzenia ograniczeń nazw przez OpenSSL)."""
    (tmp_path / "c.pem").write_bytes(cert_pem)
    (tmp_path / "k.pem").write_bytes(key_pem)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=context)
    return server, server.sockets[0].getsockname()[1]


async def test_name_constraints_enforced_by_openssl(tmp_path):
    """Certyfikat dla obcej nazwy podpisany kluczem urzędu - klient z urzędem jako zaufanym go odrzuca.
    To sprawdza OpenSSL; zachowanie Chrome i Androida opisuje dokumentacja (bez testu na telefonie)."""
    ca, _ = make_ca(tmp_path, clock=lambda: dt.datetime.now(dt.timezone.utc))
    ca.ensure_ca()
    for name, ok in (("evil.example.com", False), ("bramka.local", True)):
        key, cert = _issue(ca._ca_key, ca.ca_cert, name)
        server, port = await _serve_hello(
            tmp_path, cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()))
        client = ssl.create_default_context(cadata=ca.ca_pem.decode())
        try:
            if ok:
                _, writer = await asyncio.open_connection("127.0.0.1", port, ssl=client, server_hostname=name)
                writer.close()
            else:
                with pytest.raises(ssl.SSLCertVerificationError, match="(?i)name constraint|permitted"):
                    await asyncio.open_connection("127.0.0.1", port, ssl=client, server_hostname=name)
        finally:
            server.close()
            await server.wait_closed()


# --- gniazdo panelu ------------------------------------------------------


async def _listener(tmp_path, app, *, tls_on=True, plain_ok=None):
    ca, _ = make_ca(tmp_path, clock=lambda: dt.datetime.now(dt.timezone.utc))
    panel = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca) if tls_on else None
    if panel is not None:
        assert panel.refresh() is True
    runner = web.AppRunner(app)
    await runner.setup()
    names = {"localhost", "bramka", "bramka.local"}
    listener = PanelListener(runner.server, panel, lambda h: host_allowed(h, names))
    if plain_ok is not None:
        listener.plain_allowed = plain_ok
    await listener.start("127.0.0.1", 0)
    return runner, listener, panel, listener.ports[0]


async def _close(runner, listener):
    await listener.close()
    await runner.cleanup()


def _hello_app():
    async def hello(request):
        return web.json_response({"secure": request.secure, "scheme": request.scheme})
    app = web.Application()
    app.router.add_get("/{tail:.*}", hello)
    return app


async def test_https_handshake_with_generated_ca_and_plain_http_on_loopback(tmp_path):
    runner, listener, panel, port = await _listener(tmp_path, _hello_app())
    client_ctx = ssl.create_default_context(cadata=panel.ca.ca_pem.decode())
    try:
        async with aiohttp.ClientSession() as http:
            for host in ("localhost", "127.0.0.1"):
                async with http.get(f"https://{host}:{port}/x", ssl=client_ctx) as r:
                    assert (await r.json()) == {"secure": True, "scheme": "https"}
            # zła nazwa (spoza certyfikatu) - odrzucona przez klienta
            with pytest.raises(aiohttp.ClientConnectorCertificateError):
                async with http.get(f"https://127.0.0.1:{port}/", ssl=client_ctx,
                                    server_hostname="obca.example.com"):
                    pass
            # bez urzędu jako zaufanego: certyfikat nieznany
            with pytest.raises(aiohttp.ClientConnectorCertificateError):
                async with http.get(f"https://localhost:{port}/", ssl=ssl.create_default_context()):
                    pass
            # zwykły HTTP z pętli zwrotnej: obsłużony jak dawniej (tunel SSH, skrypty)
            async with http.get(f"http://127.0.0.1:{port}/y") as r:
                assert (await r.json()) == {"secure": False, "scheme": "http"}
    finally:
        await _close(runner, listener)


async def test_plain_http_from_network_is_redirected(tmp_path):
    runner, listener, panel, port = await _listener(tmp_path, _hello_app(), plain_ok=lambda remote: False)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/api/state?x=1", allow_redirects=False) as r:
                assert r.status == 307 and r.headers["Location"] == f"https://127.0.0.1:{port}/api/state?x=1"
                assert r.headers["Cache-Control"] == "no-store"
            async with http.get(f"http://127.0.0.1:{port}/", headers={"Host": "rebind.attacker.test"},
                                allow_redirects=False) as r:
                assert r.status == 421
    finally:
        await _close(runner, listener)


async def test_http_only_when_tls_disabled(tmp_path):
    runner, listener, panel, port = await _listener(tmp_path, _hello_app(), tls_on=False, plain_ok=lambda r: False)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/") as r:
                assert (await r.json())["scheme"] == "http"
    finally:
        await _close(runner, listener)


async def test_certificate_swapped_without_restart(tmp_path):
    runner, listener, panel, port = await _listener(tmp_path, _hello_app())
    client_ctx = ssl.create_default_context(cadata=panel.ca.ca_pem.decode())

    async def peer_cert():
        _, writer = await asyncio.open_connection("127.0.0.1", port, ssl=client_ctx, server_hostname="localhost")
        der = writer.get_extra_info("ssl_object").getpeercert(True)
        writer.close()
        return der

    try:
        first = await peer_cert()
        (tmp_path / "tls" / "server.crt").unlink()
        assert panel.refresh() is True
        assert await peer_cert() != first
    finally:
        await _close(runner, listener)


def test_redirect_response_sanitises_target():
    ok = lambda host: host_allowed(host, {"bramka.local"})
    assert b"Location: https://bramka.local:8099/\r\n" in redirect_response(
        b"GET //evil.example/x HTTP/1.1\r\nHost: bramka.local:8099\r\n\r\n", ok)
    assert b"Location: https://192.168.1.5:8099/a?b=c\r\n" in redirect_response(
        b"GET /a?b=c HTTP/1.1\r\nHost: 192.168.1.5:8099\r\n\r\n", ok)
    assert redirect_response(b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n", ok).startswith(b"HTTP/1.1 421")
    assert redirect_response(b"GET / HTTP/1.1\r\n\r\n", ok).startswith(b"HTTP/1.1 421")
    assert redirect_response(b"GET / HTTP/1.1\r\nHost: a b\r\n\r\n", ok).startswith(b"HTTP/1.1 421")


# --- panel po HTTPS: ciasteczko, pobranie urzędu, stan ----------------------


async def test_panel_over_https_secure_cookie_and_ca_download(tmp_path):
    from test_web import make
    manager, test_client = await make(tmp_path)
    await test_client.close()
    ca, _ = make_ca(tmp_path, clock=lambda: dt.datetime.now(dt.timezone.utc))
    panel = PanelTls(TlsSettings(mode="local-ca", directory=tmp_path / "tls"), ca)
    panel.refresh()
    app = create_app(manager, PANEL_PASSWORD, tls=panel)
    runner, listener, _, port = await _listener(tmp_path / "x", app, tls_on=False)
    listener.tls = panel   # ten sam urząd co w aplikacji
    client_ctx = ssl.create_default_context(cadata=ca.ca_pem.decode())
    base = f"https://localhost:{port}"
    try:
        async with aiohttp.ClientSession() as http:
            # urząd do pobrania bez logowania
            async with http.get(f"{base}/api/tls/ca.crt", ssl=client_ctx) as r:
                assert r.status == 200 and r.content_type == "application/x-x509-ca-cert"
                assert x509.load_der_x509_certificate(await r.read()).subject == ca.ca_cert.subject
            async with http.get(f"{base}/api/tls/ca.pem", ssl=client_ctx) as r:
                assert (await r.read()) == ca.ca_pem
            async with http.get(f"{base}/login", ssl=client_ctx) as r:
                assert "/api/tls/ca.crt" in await r.text()
            async with http.get(f"{base}/api/state", ssl=client_ctx) as r:
                assert r.status == 401
            async with http.get(f"{base}/api/dev/overview", ssl=client_ctx) as r:
                assert r.status == 401
            async with http.post(f"{base}/login", data={"password": PANEL_PASSWORD}, ssl=client_ctx,
                                 allow_redirects=False) as r:
                assert r.status == 303
                cookie = r.headers["Set-Cookie"]
                assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
            async with http.get(f"{base}/api/state", ssl=client_ctx) as r:
                tls_state = (await r.json())["tls"]
                assert tls_state["secure"] is True and tls_state["mode"] == "local-ca"
                assert tls_state["ca_fingerprint"] == ca.ca_fingerprint
                assert "localhost" in tls_state["server"]["names"]
            async with http.get(f"{base}/api/dev/overview", ssl=client_ctx) as r:
                assert (await r.json())["tls"] == tls_state
            async with http.get(f"{base}/dev", ssl=client_ctx) as r:
                html = await r.text()
                assert 'id="tls-section"' in html and "/api/tls/ca.crt" in html and "/api/tls/ca.pem" in html
            async with http.get(f"{base}/", ssl=client_ctx) as r:
                html = await r.text()
                assert 'id="tls-section"' not in html and "/dev#tls-section" in html
        # po HTTP (pętla zwrotna) ciasteczko bez Secure
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/login", data={"password": PANEL_PASSWORD},
                                 allow_redirects=False) as r:
                assert r.status == 303 and "Secure" not in r.headers["Set-Cookie"]
    finally:
        await _close(runner, listener)


async def test_ca_download_absent_without_local_ca(tmp_path):
    from test_web import make
    manager, client = await make(tmp_path)
    try:
        r = await client.get("/api/tls/ca.crt")
        assert r.status == 404
        state = await (await client.get("/api/state")).json()
        assert state["tls"] == {"mode": "off", "active": False, "secure": False}
    finally:
        await client.close()

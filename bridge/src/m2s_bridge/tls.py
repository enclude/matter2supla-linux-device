# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""HTTPS panelu: certyfikat z plików operatora albo z lokalnego urzędu certyfikacji bramki.

Kolejność źródeł certyfikatu:

1. Pliki operatora (`M2S_WEB_TLS_CERT`, `M2S_WEB_TLS_KEY`), np. z Let's Encrypt (DNS-01) dla nazwy w
   domenie właściciela wskazującej na adres w LAN. Łącznik tylko je czyta (i wczytuje ponownie po zmianie).
2. Domyślnie: lokalny urząd certyfikacji (CA) tworzony przy pierwszym starcie. CA ma ograniczenia nazw
   (Name Constraints): podpisuje tylko certyfikaty dla adresów prywatnych i nazw lokalnych, więc jego
   klucz nie pozwala podszyć się pod banki czy pocztę w telefonie, który zaufał temu urzędowi.
   CA wystawia krótko ważny certyfikat serwera z nazwami i adresami tej maszyny i odnawia go sam.

`M2S_WEB_TLS=off` wyłącza HTTPS (panel jak dawniej, tylko HTTP).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import logging
import os
import secrets
import socket
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

log = logging.getLogger(__name__)

CA_VALID_DAYS = 3650           # urząd: 10 lat - instalowany raz w telefonie
SERVER_VALID_DAYS = 90         # serwer: przeglądarki odrzucają certyfikaty ważne dłużej niż 398 dni
RENEW_BEFORE_DAYS = 30         # odnowienie, gdy zostało mniej
BACKDATE = dt.timedelta(hours=1)   # różnica zegarów telefonu i bramki
MAX_SANS = 40
# Zegar przed tą datą = niezsynchronizowany (Raspberry Pi nie ma zegara z baterią): certyfikat wystawiony
# z takim czasem byłby od razu przeterminowany albo jeszcze nieważny.
CLOCK_SANE_AFTER = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

# Ograniczenia nazw urzędu (permitted subtrees). Nazwa DNS obejmuje siebie i wszystkie poddomeny
# (RFC 5280, 4.2.1.10): "local" = każda nazwa *.local (mDNS), "home.arpa" (RFC 8375), "internal"
# (zarezerwowana przez ICANN do użytku prywatnego), "lan" (powszechna w routerach, niedelegowana).
PERMITTED_DNS_BASE = ("localhost", "local", "home.arpa", "internal", "lan")
PERMITTED_NETS = (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
    "100.64.0.0/10",   # CGNAT, także sieci VPN typu Tailscale
    "fc00::/7", "fe80::/10", "::1/128",
)
# Interfejsy pomijane przy zbieraniu adresów: Thread (adresy zmieniają się z siecią), mosty Dockera.
SKIP_IF_PREFIXES = ("wpan", "docker", "br-", "veth", "lo", "virbr", "tun", "tap")

CA_CERT = "ca.crt"
CA_KEY = "ca.key"
SERVER_CERT = "server.crt"
SERVER_KEY = "server.key"


class TlsError(Exception):
    pass


def _crypto() -> Any:
    """Import leniwy: bez HTTPS łącznik nie potrzebuje `cryptography`."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    return x509, hashes, serialization, ec, ExtendedKeyUsageOID, NameOID


def fingerprint(der: bytes) -> str:
    """Odcisk SHA-256 w postaci AA:BB:... (tak pokazują go przeglądarki i Android)."""
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _write_private(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Zapis atomowy bez podążania za dowiązaniem; plik od razu z docelowymi prawami."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_regular(path: Path, limit: int = 256 * 1024) -> bytes:
    """Odczyt zwykłego pliku (bez dowiązań) z limitem - katalog należy do łącznika, nie ufamy mu ślepo."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise TlsError(f"{path.name}: plik za duży")
    return data


def _valid_dns(name: str) -> bool:
    name = name.rstrip(".").lower()
    if not name or len(name) > 253 or "*" in name:
        return False
    try:
        ipaddress.ip_address(name)
        return False
    except ValueError:
        pass
    return all(0 < len(label) <= 63 and all(c.isalnum() or c == "-" for c in label)
               and not label.startswith("-") and not label.endswith("-") for label in name.split("."))


def dns_permitted(name: str, permitted: Iterable[str]) -> bool:
    name = name.rstrip(".").lower()
    return any(name == base or name.endswith("." + base) for base in permitted)


def ip_permitted(address: ipaddress._BaseAddress, nets: Iterable[str] = PERMITTED_NETS) -> bool:
    return any(address in ipaddress.ip_network(net) for net in nets
               if ipaddress.ip_network(net).version == address.version)


def host_names(extra: Iterable[str] = ()) -> list[str]:
    """Nazwy tej maszyny: nazwa hosta (krótka i pełna), <nazwa>.local, localhost i dodatkowe."""
    names: list[str] = ["localhost"]
    for name in (socket.gethostname(), socket.getfqdn()):
        name = (name or "").strip().lower().rstrip(".")
        if name and name != "localhost":
            names += [name, name.split(".")[0], name.split(".")[0] + ".local"]
    names += [n.strip().lower().rstrip(".") for n in extra if n and n.strip()]
    seen: list[str] = []
    for name in names:
        if _valid_dns(name) and name not in seen and not name.startswith("localhost."):
            seen.append(name)
    return seen


def host_addresses() -> list[ipaddress._BaseAddress]:
    """Adresy IP interfejsów (sieć hosta - kontener ma `network_mode: host`) plus pętla zwrotna.
    Pomijane: Thread, Docker, adresy IPv6 link-local (przeglądarki nie obsługują w adresie strefy)."""
    found: list[ipaddress._BaseAddress] = [ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")]
    try:
        import ifaddr
        adapters = ifaddr.get_adapters()
    except Exception as err:   # biblioteka jest zależnością zeroconf; bez niej tylko pętla zwrotna i nazwy
        log.warning("https: nie można odczytać adresów interfejsów (%s)", err)
        return found
    for adapter in adapters:
        if adapter.nice_name.startswith(SKIP_IF_PREFIXES):
            continue
        for entry in adapter.ips:
            raw = entry.ip[0] if isinstance(entry.ip, tuple) else entry.ip
            try:
                address = ipaddress.ip_address(str(raw).split("%")[0])
            except ValueError:
                continue
            if address.is_link_local and address.version == 6:
                continue
            if address not in found:
                found.append(address)
    return found


@dataclass
class TlsSettings:
    mode: str = "local-ca"          # local-ca | files | off
    directory: Path | None = None   # katalog urzędu i certyfikatu serwera (local-ca)
    cert_file: Path | None = None   # files
    key_file: Path | None = None
    extra_names: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, fallback_dir: Path | None = None) -> "TlsSettings":
        env = dict(os.environ if env is None else env)
        switch = env.get("M2S_WEB_TLS", "").strip().lower()
        extra = [n for n in env.get("M2S_WEB_HOSTS", "").split(",") if n.strip()]
        if switch in ("off", "0", "no", "false", "nie", "http"):
            return cls(mode="off", extra_names=extra)
        if switch not in ("", "on", "1", "yes", "true", "tak", "auto"):
            raise TlsError(f"M2S_WEB_TLS={switch}: dozwolone on albo off")
        cert, key = env.get("M2S_WEB_TLS_CERT", "").strip(), env.get("M2S_WEB_TLS_KEY", "").strip()
        if cert or key:
            if not (cert and key):
                raise TlsError("M2S_WEB_TLS_CERT i M2S_WEB_TLS_KEY trzeba podać razem")
            return cls(mode="files", cert_file=Path(cert), key_file=Path(key), extra_names=extra)
        data_dir = env.get("M2S_DATA_DIR", "").strip()
        directory = Path(data_dir) / "tls" if data_dir else (fallback_dir / "tls" if fallback_dir else None)
        if directory is None:
            raise TlsError("HTTPS z lokalnym urzędem wymaga katalogu danych (M2S_DATA_DIR)")
        return cls(mode="local-ca", directory=directory, extra_names=extra)


class LocalCA:
    """Urząd certyfikacji bramki i certyfikat serwera panelu (ECDSA P-256)."""

    def __init__(self, directory: Path, extra_names: Iterable[str] = (),
                 names: Callable[[], list[str]] | None = None,
                 addresses: Callable[[], list[Any]] | None = None,
                 clock: Callable[[], dt.datetime] = _now) -> None:
        self.directory = directory
        self.extra_names = [n.strip().lower().rstrip(".") for n in extra_names if n.strip()]
        self._names = names or (lambda: host_names(self.extra_names))
        self._addresses = addresses or host_addresses
        self._clock = clock
        self.ca_cert: Any = None
        self._ca_key: Any = None
        self.excluded: list[str] = []   # nazwy, których urząd nie może podpisać (poza ograniczeniami)

    # --- urząd -------------------------------------------------------------

    def _clock_ok(self) -> dt.datetime:
        now = self._clock()
        if now < CLOCK_SANE_AFTER:
            raise TlsError(f"zegar systemu wskazuje {now:%Y-%m-%d} - czekam na synchronizację czasu")
        return now

    def ensure_ca(self) -> bool:
        """Wczytuje urząd albo tworzy nowy. True = utworzony teraz."""
        x509, hashes, serialization, ec, _, _ = _crypto()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        cert_path, key_path = self.directory / CA_CERT, self.directory / CA_KEY
        if cert_path.exists() or key_path.exists():
            try:
                cert = x509.load_pem_x509_certificate(_read_regular(cert_path))
                key = serialization.load_pem_private_key(_read_regular(key_path), password=None)
                if cert.public_key().public_numbers() != key.public_key().public_numbers():
                    raise TlsError("klucz urzędu nie pasuje do certyfikatu")
                basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
                if not basic.ca:
                    raise TlsError("certyfikat urzędu nie jest certyfikatem CA")
                if cert.not_valid_after_utc <= self._clock() + dt.timedelta(days=SERVER_VALID_DAYS):
                    raise TlsError("urząd wygasa - potrzebny nowy")
                self.ca_cert, self._ca_key = cert, key
                return False
            except (OSError, ValueError, TlsError, x509.ExtensionNotFound) as err:
                stamp = self._clock().strftime("%Y%m%d%H%M%S")
                log.error("https: urząd certyfikacji w %s jest nieużywalny (%s) - tworzę nowy; telefony z "
                          "zainstalowanym starym urzędem trzeba skonfigurować ponownie", self.directory, err)
                for path in (cert_path, key_path):
                    if path.exists() and not path.is_symlink():
                        path.replace(path.with_name(f"{path.name}.broken-{stamp}"))
                    elif path.is_symlink():
                        path.unlink()
        self._create_ca()
        return True

    def permitted_dns(self) -> list[str]:
        """Nazwy dopuszczone przez urząd. Nazwy hosta i M2S_WEB_HOSTS są dopisywane tylko przy tworzeniu
        urzędu - po jego utworzeniu liczy się to, co jest w certyfikacie (`ca_permitted_dns`)."""
        out = list(PERMITTED_DNS_BASE)
        for name in self._names():
            if not dns_permitted(name, out):
                out.append(name)
        return out

    def _create_ca(self) -> None:
        x509, hashes, serialization, ec, eku, oid = _crypto()
        now = self._clock_ok()
        key = ec.generate_private_key(ec.SECP256R1())
        host = (socket.gethostname() or "bramka").split(".")[0][:40]
        subject = x509.Name([
            x509.NameAttribute(oid.ORGANIZATION_NAME, "Matter2Supla"),
            x509.NameAttribute(oid.COMMON_NAME, f"Matter2Supla - urząd bramki {host} {secrets.token_hex(3)}"),
        ])
        permitted = [x509.DNSName(n) for n in self.permitted_dns()]
        permitted += [x509.IPAddress(ipaddress.ip_network(net)) for net in PERMITTED_NETS]
        ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - BACKDATE)
            .not_valid_after(now + dt.timedelta(days=CA_VALID_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([eku.SERVER_AUTH]), critical=False)
            .add_extension(ski, critical=False)
            .sign(key, hashes.SHA256())
        )
        _write_private(self.directory / CA_KEY, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        _write_private(self.directory / CA_CERT, cert.public_bytes(serialization.Encoding.PEM), 0o644)
        self.ca_cert, self._ca_key = cert, key
        log.warning("https: utworzono urząd certyfikacji bramki, odcisk SHA-256 %s", self.ca_fingerprint)

    @property
    def ca_der(self) -> bytes:
        _, _, serialization, _, _, _ = _crypto()
        return self.ca_cert.public_bytes(serialization.Encoding.DER)

    @property
    def ca_pem(self) -> bytes:
        _, _, serialization, _, _, _ = _crypto()
        return self.ca_cert.public_bytes(serialization.Encoding.PEM)

    @property
    def ca_fingerprint(self) -> str:
        return fingerprint(self.ca_der)

    def ca_permitted(self) -> tuple[list[str], list[str]]:
        """Ograniczenia nazw z certyfikatu urzędu: (nazwy DNS, sieci IP)."""
        x509 = _crypto()[0]
        try:
            nc = self.ca_cert.extensions.get_extension_for_class(x509.NameConstraints).value
        except x509.ExtensionNotFound:
            return [], []
        subtrees = nc.permitted_subtrees or []
        return ([s.value for s in subtrees if isinstance(s, x509.DNSName)],
                [str(s.value) for s in subtrees if isinstance(s, x509.IPAddress)])

    # --- certyfikat serwera -----------------------------------------------

    def wanted(self) -> tuple[list[str], list[Any]]:
        """Nazwy i adresy dla certyfikatu serwera - tylko te, które urząd może podpisać."""
        dns_ok, nets_ok = self.ca_permitted()
        names, addresses, excluded = [], [], []
        for name in self._names():
            (names if dns_permitted(name, dns_ok) else excluded).append(name)
        for address in self._addresses():
            (addresses if ip_permitted(address, nets_ok) else excluded).append(address)
        self.excluded = [str(item) for item in excluded]
        total = len(names) + len(addresses)
        if total > MAX_SANS:   # nazwy mają pierwszeństwo przed adresami
            addresses = addresses[: max(0, MAX_SANS - len(names))]
            names = names[:MAX_SANS]
        return names, addresses

    def _load_server(self) -> Any:
        x509 = _crypto()[0]
        try:
            return x509.load_pem_x509_certificate(_read_regular(self.directory / SERVER_CERT))
        except (OSError, ValueError, TlsError):
            return None

    def server_reason(self) -> str | None:
        """Powód wystawienia nowego certyfikatu serwera albo None (aktualny jest dobry)."""
        x509, _, serialization, _, _, _ = _crypto()
        cert = self._load_server()
        if cert is None:
            return "brak certyfikatu serwera"
        try:
            key = serialization.load_pem_private_key(_read_regular(self.directory / SERVER_KEY), password=None)
            if cert.public_key().public_numbers() != key.public_key().public_numbers():
                return "klucz serwera nie pasuje do certyfikatu"
        except (OSError, ValueError, TlsError):
            return "brak klucza serwera"
        if cert.issuer != self.ca_cert.subject:
            return "certyfikat wystawił inny urząd"
        try:
            cert.verify_directly_issued_by(self.ca_cert)
        except Exception:
            return "certyfikat wystawił inny urząd"
        now = self._clock()
        if cert.not_valid_before_utc > now:
            return "certyfikat jeszcze nieważny (zmiana zegara)"
        if cert.not_valid_after_utc - now < dt.timedelta(days=RENEW_BEFORE_DAYS):
            return "certyfikat wkrótce wygasa"
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            return "certyfikat bez nazw"
        have = {n.lower() for n in san.get_values_for_type(x509.DNSName)} | {
            str(a) for a in san.get_values_for_type(x509.IPAddress)}
        names, addresses = self.wanted()
        missing = [n for n in names if n not in have] + [str(a) for a in addresses if str(a) not in have]
        if missing:
            return "nowe nazwy lub adresy: " + ", ".join(missing[:6])
        return None

    def ensure_server(self) -> str | None:
        """Wystawia certyfikat serwera, gdy trzeba. Zwraca powód wystawienia albo None."""
        reason = self.server_reason()
        if reason is None:
            return None
        x509, hashes, serialization, ec, eku, oid = _crypto()
        now = self._clock_ok()
        names, addresses = self.wanted()
        key = ec.generate_private_key(ec.SECP256R1())
        sans = [x509.DNSName(n) for n in names] + [x509.IPAddress(a) for a in addresses]
        common = names[0] if names else "localhost"
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(oid.COMMON_NAME, common)]))
            .issuer_name(self.ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - BACKDATE)
            .not_valid_after(now + dt.timedelta(days=SERVER_VALID_DAYS))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([eku.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.ca_cert.public_key()), critical=False)
            .sign(self._ca_key, hashes.SHA256())
        )
        _write_private(self.directory / SERVER_KEY, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        # Łańcuch: certyfikat serwera i urząd (przeglądarka i tak musi mieć urząd u siebie).
        _write_private(self.directory / SERVER_CERT, cert.public_bytes(serialization.Encoding.PEM) + self.ca_pem, 0o644)
        log.info("https: nowy certyfikat panelu (%s), ważny do %s, nazwy: %s", reason,
                 cert.not_valid_after_utc.strftime("%Y-%m-%d"), ", ".join(names + [str(a) for a in addresses]))
        if self.excluded:
            log.warning("https: urząd bramki nie może podpisać: %s (poza ograniczeniami nazw urzędu - patrz "
                        "dokumentacja „Panel WWW”, HTTPS)", ", ".join(self.excluded))
        return reason

    def server_info(self) -> dict[str, Any]:
        x509 = _crypto()[0]
        cert = self._load_server()
        if cert is None:
            return {}
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            names = [*san.get_values_for_type(x509.DNSName), *map(str, san.get_values_for_type(x509.IPAddress))]
        except x509.ExtensionNotFound:
            names = []
        return {"not_after": int(cert.not_valid_after_utc.timestamp()), "names": names}


def _server_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    return context


class PanelTls:
    """Stan HTTPS panelu: kontekst SSL (podmieniany certyfikat bez restartu), informacje dla panelu."""

    def __init__(self, settings: TlsSettings, ca: LocalCA | None = None) -> None:
        self.settings = settings
        self.ca = ca
        if settings.mode == "local-ca" and ca is None:
            assert settings.directory is not None
            self.ca = LocalCA(settings.directory, settings.extra_names)
        self.context: ssl.SSLContext | None = None
        self.error: str | None = None
        self._files_stamp: tuple[float, float] | None = None

    @property
    def enabled(self) -> bool:
        return self.settings.mode != "off"

    def refresh(self) -> bool:
        """Przygotowuje albo odnawia certyfikat; zwraca True, gdy kontekst się zmienił. Błąd nie przerywa
        pracy panelu: zostaje poprzedni kontekst (albo sam HTTP, jeśli HTTPS jeszcze nie ruszył)."""
        if not self.enabled:
            return False
        try:
            changed = self._refresh()
            self.error = None
            return changed
        except Exception as err:   # zła ścieżka, uszkodzony plik, zegar, brak biblioteki
            message = str(err) or type(err).__name__
            if message != self.error:
                log.error("https: %s%s", message, "" if self.context else " - panel działa tylko po HTTP")
            self.error = message
            return False

    def _refresh(self) -> bool:
        if self.settings.mode == "files":
            cert, key = self.settings.cert_file, self.settings.key_file
            assert cert is not None and key is not None
            stamp = (cert.stat().st_mtime, key.stat().st_mtime)
            if self.context is not None and stamp == self._files_stamp:
                return False
            return self._load(cert, key, stamp)
        assert self.ca is not None
        self.ca.ensure_ca()
        reason = self.ca.ensure_server()
        if self.context is not None and reason is None:
            return False
        directory = self.ca.directory
        return self._load(directory / SERVER_CERT, directory / SERVER_KEY, None)

    def _load(self, cert: Path, key: Path, stamp: tuple[float, float] | None) -> bool:
        context = self.context or _server_context()
        try:
            context.load_cert_chain(str(cert), str(key))   # nowe połączenia dostają nowy certyfikat
        except ssl.SSLError as err:
            raise TlsError(f"nie można wczytać certyfikatu {cert} / klucza {key}: {err}") from None
        self.context = context
        self._files_stamp = stamp
        return True

    def info(self) -> dict[str, Any]:
        data: dict[str, Any] = {"mode": self.settings.mode, "active": self.context is not None}
        if self.error:
            data["error"] = self.error
        if self.settings.mode == "local-ca" and self.ca is not None and self.ca.ca_cert is not None:
            try:
                data["ca_fingerprint"] = self.ca.ca_fingerprint
                data["ca_not_after"] = int(self.ca.ca_cert.not_valid_after_utc.timestamp())
                data["server"] = self.ca.server_info()
                data["excluded"] = self.ca.excluded
                dns, nets = self.ca.ca_permitted()
                data["permitted"] = {"dns": dns, "ip": nets}
            except Exception as err:   # informacja dla panelu nie może zepsuć /api/state
                data["error"] = str(err)
        return data

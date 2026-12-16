# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Odcisk egzemplarza urządzenia Matter - rozpoznanie urządzenia sparowanego ponownie.

Po resecie fabrycznym i ponownym parowaniu urządzenie dostaje nowy numer węzła, ale fizycznie jest
tym samym egzemplarzem. Każdy egzemplarz ma własny certyfikat atestacji (DAC), którego reset nie
zmienia. Kontroler pobiera go poleceniem CertificateChainRequest (klaster Operational Credentials
0x003E, endpoint 0, `certificateType` 1 = DAC); polecenie nie wymaga trybu parowania. Odpowiedź
CertificateChainResponse ma pole `certificate` (DER), które matterjs-server oddaje jako base64.

Zapisujemy tylko odcisk: pierwsze 8 bajtów SHA-256 certyfikatu (16 znaków szesnastkowych), tak samo
jak wersja ESP (`m2s/devdac`). Samego certyfikatu nigdzie nie zapisujemy.

BasicInformation UniqueID (0/40/18) nie nadaje się do tego: specyfikacja pozwala na jego zmianę przy
resecie fabrycznym. Numeru seryjnego (0/40/15) urządzenia IKEA w ogóle nie podają.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .matter_client import MatterConnectionError, MatterError

log = logging.getLogger(__name__)

FILE_NAME = "fingerprints.json"
OPERATIONAL_CREDENTIALS_CLUSTER = 0x003E
CERTIFICATE_CHAIN_REQUEST = "certificateChainRequest"
DAC_CERTIFICATE = 1
MIN_CERTIFICATE_LEN = 64  # certyfikat X.509 w DER ma kilkaset bajtów; krótsza odpowiedź to nie certyfikat
FINGERPRINT_BYTES = 8
_FINGERPRINT = re.compile(r"^[0-9a-f]{16}$")


def fingerprint_of(certificate: bytes) -> str:
    """Odcisk certyfikatu: pierwsze 8 bajtów SHA-256 jako tekst szesnastkowy."""
    return hashlib.sha256(certificate).digest()[:FINGERPRINT_BYTES].hex()


def certificate_from_response(result: Any) -> bytes | None:
    """Certyfikat DER z odpowiedzi kontrolera albo None.

    matterjs-server oddaje pola odpowiedzi po nazwach (`certificate`); na wszelki wypadek
    przyjmujemy też numer pola (`0`), jak w zapisie opartym na znacznikach TLV.
    """
    if not isinstance(result, dict):
        return None
    value = result.get("certificate", result.get("0"))
    if not isinstance(value, str):
        return None
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if len(data) >= MIN_CERTIFICATE_LEN else None


async def fetch_fingerprint(client: Any, node_id: int) -> str | None:
    """Pobiera DAC węzła i zwraca jego odcisk; None, gdy się nie udało (urządzenie niedostępne, inny format)."""
    try:
        result = await client.device_command(
            node_id, 0, OPERATIONAL_CREDENTIALS_CLUSTER, CERTIFICATE_CHAIN_REQUEST, {"certificateType": DAC_CERTIFICATE}
        )
    except (MatterError, MatterConnectionError) as err:
        log.info("węzeł %d: nie odczytano certyfikatu urządzenia: %s", node_id, err)
        return None
    certificate = certificate_from_response(result)
    if certificate is None:
        log.warning("węzeł %d: odpowiedź bez certyfikatu urządzenia - rozpoznanie po ponownym parowaniu niedostępne", node_id)
        return None
    return fingerprint_of(certificate)


class FingerprintStore:
    """Odciski węzłów w pliku `config/fingerprints.json` (w kopii zapasowej razem z `config/`).

    Bez pliku (testy) - tylko w pamięci. Uszkodzony plik nie zatrzymuje łącznika: rozpoznanie
    po prostu nie działa, dopóki odciski nie zostaną odczytane na nowo.
    """

    def __init__(self, path: Path | None = None):
        self._path = path
        self._nodes: dict[int, str] = {}
        self.error: str | None = None
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            nodes = data.get("nodes", {}) if isinstance(data, dict) else {}
            self._nodes = {
                int(node): fp for node, fp in nodes.items() if isinstance(fp, str) and _FINGERPRINT.match(fp)
            }
        except (OSError, ValueError, TypeError, AttributeError) as err:
            self.error = f"nie można odczytać {self._path.name}: {err}"
            log.error("odciski urządzeń: %s", self.error)

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            text = json.dumps({"nodes": {str(n): fp for n, fp in sorted(self._nodes.items())}}, indent=2) + "\n"
            tmp.write_text(text, encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self._path)
            self.error = None
        except OSError as err:
            self.error = f"nie można zapisać {self._path.name}: {err.strerror or err}"
            log.error("odciski urządzeń: %s", self.error)

    def get(self, node_id: int) -> str | None:
        return self._nodes.get(node_id)

    def has(self, node_id: int) -> bool:
        return node_id in self._nodes

    def nodes(self) -> dict[int, str]:
        return dict(self._nodes)

    def set(self, node_id: int, fingerprint: str) -> None:
        if not _FINGERPRINT.match(fingerprint) or self._nodes.get(node_id) == fingerprint:
            return
        self._nodes[node_id] = fingerprint
        self._save()

    def forget(self, node_id: int) -> None:
        if self._nodes.pop(node_id, None) is not None:
            self._save()

    def same_device(self, node_id: int) -> list[int]:
        """Inne węzły z tym samym odciskiem co `node_id` (to samo urządzenie sparowane wcześniej), od najnowszego."""
        fingerprint = self._nodes.get(node_id)
        if fingerprint is None:
            return []
        return sorted((n for n, fp in self._nodes.items() if fp == fingerprint and n != node_id), reverse=True)

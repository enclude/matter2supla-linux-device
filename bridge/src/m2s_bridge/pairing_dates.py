# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Daty sparowania urządzeń Zigbee w `config/paired.json` (w kopii zapasowej razem z `config/`).

Sieć Zigbee nie pamięta, kiedy urządzenie dołączyło, więc zapisuje to bramka przy parowaniu z panelu. Dla
urządzeń Matter datę podaje kontroler (`date_commissioned`). Urządzenia sparowane wcześniej albo przejęte
z inną siecią nie mają daty.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

FILE_NAME = "paired.json"


class PairingDates:
    """Bez pliku (testy) - tylko w pamięci. Uszkodzony plik nie zatrzymuje łącznika."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._nodes: dict[int, str] = {}
        if path is None or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self._nodes = {int(n): d for n, d in data.get("nodes", {}).items() if isinstance(d, str) and len(d) <= 40}
        except (OSError, ValueError, TypeError, AttributeError) as err:
            log.error("daty parowania: nie można odczytać %s: %s", path.name, err)

    def get(self, node_id: int) -> str | None:
        return self._nodes.get(node_id)

    def set_now(self, node_id: int) -> None:
        self._nodes[node_id] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        self._save()

    def forget(self, node_id: int) -> None:
        if self._nodes.pop(node_id, None) is not None:
            self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            text = json.dumps({"nodes": {str(n): d for n, d in sorted(self._nodes.items())}}, indent=2) + "\n"
            tmp.write_text(text, encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self._path)
        except OSError as err:
            log.error("daty parowania: nie można zapisać %s: %s", self._path.name, err.strerror or err)

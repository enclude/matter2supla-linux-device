# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import io
import json
import zipfile
from unittest.mock import AsyncMock

import pytest

from m2s_bridge.zigbee_zip import read_z2m_zip
from test_web import make
from test_zigbee_model import BACKUP

ROUTER_IEEE = "001122334455aabb"
ROUTER = {"type": "Router", "ieeeAddr": "0X" + ROUTER_IEEE.upper(),
          "modelId": "model\u2028urządzenia", "endpoints": {"1": {}}}


def archive_with(*files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data/coordinator_backup.json", json.dumps(BACKUP))
        for path, data in files:
            archive.writestr(path, data)
    return buffer.getvalue()


def test_z2m_zip_reads_only_device_addresses_and_types_from_backup_folder():
    rows = [
        ROUTER,
        {"type": "EndDevice", "ieeeAddr": "0x" + ROUTER_IEEE},
        {"type": "EndDevice", "ieeeAddr": "001122334455aabc"},
        {"type": "Unknown", "ieeeAddr": "001122334455aabd"},
        {"type": "Coordinator", "ieeeAddr": "001122334455aabe"},
        {"type": "Group", "ieeeAddr": "001122334455aabf"},
        {"type": "Router", "ieeeAddr": "001122334455aabg"},
        {"type": "Router", "ieeeAddr": 3},
        {"type": {}, "ieeeAddr": "001122334455aac0"},
        [],
    ]
    names = "devices: {}\n"
    database = "\r\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\r\n\r\n"
    raw = archive_with(("database.db", "uszkodzona"), ("data/database.db", database),
                       ("data/devices.yaml", names), ("data/configuration.yaml", "devices: devices.yaml"))
    assert read_z2m_zip(raw) == (BACKUP, names, {
        ROUTER_IEEE: "Router", "001122334455aabc": "EndDevice", "001122334455aabd": "Unknown",
    })


@pytest.mark.parametrize("files", [
    (),
    (("database.db", json.dumps(ROUTER)),),
    (("data/database.db", json.dumps(ROUTER) + "\n{"),),
    (("data/database.db", b"\xff"),),
    (("data/database.db", b" " * (2 * 1024 * 1024 + 1)),),
], ids=["missing", "other-folder", "bad-json", "bad-utf8", "too-large"])
def test_z2m_zip_database_absence_or_error_keeps_other_files(files):
    names = "devices: {}\n"
    assert read_z2m_zip(archive_with(*files, ("data/configuration.yaml", names))) == (BACKUP, names, None)


def test_z2m_zip_ignores_duplicate_database():
    with pytest.warns(UserWarning, match="Duplicate name"):
        raw = archive_with(("data/database.db", json.dumps(ROUTER)), ("data/database.db", ""))
    assert read_z2m_zip(raw) == (BACKUP, None, None)


@pytest.mark.parametrize("database,expected", [
    (json.dumps(ROUTER), {ROUTER_IEEE: "Router"}),
    ("{", None),
], ids=["valid", "corrupt"])
async def test_z2m_zip_upload_forwards_device_hints_to_service(tmp_path, monkeypatch, database, expected):
    manager, client = await make(tmp_path)
    service = AsyncMock()
    service.setup_takeover.return_value = {"channel": 15}
    monkeypatch.setattr(manager, "_zigbee_service", lambda: service)
    try:
        response = await client.post("/api/zigbee/setup/zip", data=archive_with(("data/database.db", database)),
                                     headers={"Content-Type": "application/zip"})
        assert response.status == 200
        assert await response.json() == {"ok": True, "summary": {"channel": 15, "names": 0}}
        service.setup_takeover.assert_awaited_once_with(BACKUP, devices=expected)
    finally:
        await client.close()

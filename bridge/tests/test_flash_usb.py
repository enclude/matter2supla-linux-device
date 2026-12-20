# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Przygotowanie obrazu i decyzja o zapisie. Bez portów, sieci, instalacji pakietów i roota."""
import hashlib
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def flash():
    return SimpleNamespace(**runpy.run_path(str(Path(__file__).parents[2] / "host/flash-usb.py")))


def test_image_selection(flash):
    assert flash.image_name("esp32c5", "zigbee-ncp", False) == "m2s-zigbee-ncp-esp32c5.bin"
    assert flash.image_name("esp32c6", "thread-br", False) == "m2s-thread-br-esp32c6.bin"
    assert flash.image_name("esp32c6", "ot_rcp", True) == "ot_rcp-esp32c6-usb.bin"
    assert flash.image_name("esp32h2", "ot_rcp", False) == "ot_rcp-esp32h2-uart.bin"
    for args in (("esp32s3", "ot_rcp", False), ("esp32h2", "thread-br", False),
                 ("esp32c6", "zigbee-ncp", True), ("esp32c5", "zigbee-rcp", False)):
        with pytest.raises(ValueError):
            flash.image_name(*args)


@pytest.mark.parametrize("problem", ["none", "sha", "chip", "name", "tag"])
def test_only_verified_release(flash, tmp_path, monkeypatch, problem):
    name = "m2s-zigbee-ncp-esp32c6.bin"
    data = bytes([0xE9]) + bytes(11) + bytes([23 if problem == "chip" else 13]) + bytes(11)
    entry = dict(flash.fw.classify(name), name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest())
    if problem == "name":
        entry["name"] = "../bad"
    index = dict(project="matter2supla-linux-device", channel="stable", commit="", schema=1, files=[entry],
                 version="edge" if problem == "tag" else "v1.2.3")

    def get(url, path, limit):
        if path.name == "firmware.json":
            path.write_text(json.dumps(index))
        else:
            assert url.endswith("/download/v1.2.3/" + name)
            path.write_bytes(bytes(len(data)) if problem == "sha" else data)

    monkeypatch.setitem(flash.get_image.__globals__, "download", get)
    if problem == "none":
        assert flash.get_image(tmp_path, name) == ("v1.2.3", data)
    else:
        with pytest.raises((ValueError, flash.fw.Bad)):
            flash.get_image(tmp_path, name)


@pytest.mark.parametrize("case", ["empty", "programmed", "cancel", "replaced", "protected", "busy"])
def test_program_requires_consent_and_same_free_port(flash, monkeypatch, capsys, case):
    esp = Mock(CHIP_NAME="ESP32-C5", secure_download_mode=False)
    esp.get_secure_boot_enabled.return_value = case == "protected"
    esp.get_flash_encryption_enabled.return_value = False
    empty = hashlib.md5(bytes([255]) * 1048576, usedforsecurity=False).hexdigest()
    esp.flash_md5sum.side_effect = [empty] * 3 + ["0" * 32 if case == "programmed" else empty]
    tool = Mock()
    tool.run_stub.return_value = esp
    tool.detect_flash_size.return_value = "4MB"
    monkeypatch.setitem(flash.program.__globals__, "get_image", lambda *_: ("v1.2.3", b"image"))
    monkeypatch.setattr("builtins.input", lambda _: "" if case == "cancel" else "WGRYWAJ")
    monkeypatch.setattr(flash.radio, "usb_identity", lambda _: "other" if case == "replaced" else "id")
    monkeypatch.setattr(flash.radio, "device_key", lambda _: ("chr", 1))
    monkeypatch.setattr(flash.radio, "configured_ports", lambda: [])
    monkeypatch.setattr(flash.radio, "check_free", Mock(side_effect=OSError if case == "busy" else None))
    monkeypatch.setitem(flash.program.__globals__, "os", SimpleNamespace(fstat=lambda _: SimpleNamespace(st_rdev=1)))
    args = (tool, esp, "port", "id", False, "zigbee-ncp")
    if case in ("empty", "programmed"):
        flash.program(*args)
        assert ("Pamięć pusta" in capsys.readouterr().out) == (case == "empty")
        tool.write_flash.assert_called_once_with(esp, [(0, b"image")], erase_all=True)
        tool.verify_flash.assert_called_once_with(esp, [(0, b"image")])
    else:
        with pytest.raises({"cancel": SystemExit, "busy": OSError}.get(case, ValueError)):
            flash.program(*args)
        tool.write_flash.assert_not_called()

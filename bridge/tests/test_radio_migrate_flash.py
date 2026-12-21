# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Kopia i odzyskiwanie flash Thread w katalogu testowym, z atrapą programatora."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


PORT = "/dev/ttyUSB0"
IDENTITY = "a" * 64
MAC = bytes.fromhex("020000000001")
EUI64 = MAC[:3] + b"\xff\xfe" + MAC[3:]
IMAGE = b"firmware testowy"


@pytest.fixture
def radio_flash(tmp_path, monkeypatch):
    flash = SimpleNamespace(**runpy.run_path(str(Path(__file__).parents[2] / "host/flash-usb.py")))
    scope = flash.change_thread_firmware.__globals__
    esp = Mock(CHIP_NAME="ESP32-C6", secure_download_mode=False)
    esp.get_secure_boot_enabled.return_value = False
    esp.get_flash_encryption_enabled.return_value = False
    esp.read_mac.side_effect = lambda kind: tuple(EUI64 if kind == "EUI64" else MAC)
    tool = Mock()
    tool.run_stub.return_value = esp
    tool.detect_flash_size.return_value = "4MB"
    original = b"\x01" * (4 * flash.MIB)
    tool.read_flash.return_value = original
    check = Mock()
    monkeypatch.setitem(scope, "get_image", lambda *_: ("v1.2.3", IMAGE))
    monkeypatch.setitem(scope, "check_port", check)
    monkeypatch.setattr("builtins.input", Mock(side_effect=["KOPIUJ", "WGRYWAJ"]))
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield SimpleNamespace(flash=flash, esp=esp, tool=tool, fd=fd, path=tmp_path / "flash",
                              original=original, check=check)
    finally:
        os.close(fd)


def migrate(radio_flash):
    env = radio_flash
    env.flash.change_thread_firmware(env.tool, env.esp, PORT, IDENTITY, "ot_rcp", env.fd, "flash", MAC.hex())


def restore(radio_flash, state, data):
    env = radio_flash
    env.flash.restore_thread_firmware(env.tool, env.esp, PORT, IDENTITY, state, data)


def test_backup_is_verified_and_private_before_erasure(radio_flash, capsys):
    env = radio_flash

    def write(esp, image, *, erase_all):
        assert esp is env.esp and image == [(0, IMAGE)] and erase_all
        assert esp.WRITE_FLASH_ATTEMPTS == 1
        assert stat.S_IMODE(env.path.stat().st_mode) == 0o700
        assert {file.name: stat.S_IMODE(file.stat().st_mode) for file in env.path.iterdir()} == {
            "flash.bin": 0o600, "flash.json": 0o600, "write-started": 0o600,
        }
        meta = json.loads((env.path / "flash.json").read_text())
        assert meta == dict(schema=1, chip="esp32c6", mac=MAC.hex(), sha256=env.flash.sha256(env.original),
                            size=len(env.original), blank=False, eui64=EUI64.hex())
        assert (env.path / "flash.bin").read_bytes() == env.original
        env.tool.verify_flash.assert_called_once_with(esp, [(0, env.original)])

    env.tool.write_flash.side_effect = write
    migrate(env)
    env.tool.write_flash.assert_called_once()
    assert env.check.call_count == 2
    assert env.tool.verify_flash.call_args.args == (env.esp, [(0, IMAGE)])
    assert MAC.hex() not in capsys.readouterr().out


@pytest.mark.parametrize("case", ["secure-download", "secure-boot", "encrypted", "other-mac", "short-read",
                                 "unverified", "cancel-copy", "cancel-write", "eof", "disconnected", "busy",
                                 "collision", "symlink"])
def test_backup_failures_leave_flash_untouched(radio_flash, monkeypatch, capsys, case):
    env = radio_flash
    expected = ValueError
    if case == "secure-download":
        env.esp.secure_download_mode = True
    elif case == "secure-boot":
        env.esp.get_secure_boot_enabled.return_value = True
    elif case == "encrypted":
        env.esp.get_flash_encryption_enabled.return_value = True
    elif case == "other-mac":
        env.esp.read_mac.side_effect = lambda _: (2, 0, 0, 0, 0, 2)
    elif case == "short-read":
        env.tool.read_flash.return_value = b""
    elif case == "unverified":
        def verify(*_):
            print("prywatna ramka z atrapy")
            raise RuntimeError("prywatna ramka z atrapy")

        env.tool.verify_flash.side_effect = verify
    elif case in ("cancel-copy", "cancel-write"):
        monkeypatch.setattr("builtins.input", Mock(side_effect=["" if case == "cancel-copy" else "KOPIUJ", ""]))
        expected = SystemExit
    elif case == "eof":
        monkeypatch.setattr("builtins.input", Mock(side_effect=["KOPIUJ", EOFError]))
        expected = SystemExit
    elif case == "disconnected":
        env.esp.read_mac.side_effect = [tuple(MAC), tuple(EUI64), tuple(MAC), RuntimeError("USB disconnected")]
    elif case == "busy":
        env.check.side_effect = [None, OSError("zajęty port")]
        expected = OSError
    elif case in ("collision", "symlink"):
        if case == "collision":
            env.path.mkdir()
        else:
            env.path.symlink_to(env.path.parent, target_is_directory=True)
        expected = FileExistsError
    with pytest.raises(expected) as exc:
        migrate(env)
    if expected is SystemExit:
        assert exc.value.code == 4
    assert "prywatna ramka" not in str(exc.value)
    assert "prywatna ramka" not in capsys.readouterr().out
    assert not (env.path / "write-started").exists()
    env.tool.write_flash.assert_not_called()
    if case in ("secure-download", "secure-boot", "encrypted", "other-mac", "cancel-copy"):
        env.tool.read_flash.assert_not_called()
    if case in ("secure-download", "secure-boot", "encrypted"):
        env.tool.run_stub.assert_not_called()


@pytest.mark.parametrize("same_radio", [True, False])
def test_thread_br_migration_checks_full_spinel_eui64(radio_flash, same_radio):
    env = radio_flash
    expected = EUI64 if same_radio else EUI64[:3] + b"\x00\x00" + EUI64[5:]

    def attempt():
        env.flash.change_thread_firmware(env.tool, env.esp, PORT, IDENTITY, "thread-br",
                                         env.fd, "flash", expected.hex())

    if same_radio:
        attempt()
        env.tool.write_flash.assert_called_once_with(env.esp, [(0, IMAGE)], erase_all=True)
    else:
        with pytest.raises(ValueError, match="EUI-64"):
            attempt()
        env.tool.run_stub.assert_not_called()
        assert not env.path.exists()


def test_spinel_identity_requires_matching_transaction(radio_flash):
    radio = radio_flash.flash.radio
    port = Mock()
    port.read.side_effect = [
        radio.hdlc(b"\x80\x06\x00\x72") +
        radio.hdlc(b"\x81\x06\x08" + EUI64) +
        radio.hdlc(b"\x82\x06\x02" + EUI64) +
        radio.hdlc(b"\x82\x06\x08" + EUI64[:-1]),
        radio.hdlc(b"\x82\x06\x08" + EUI64),
    ]
    assert radio.spinel_hardware_address(port) == EUI64
    port.write.assert_called_once_with(radio.hdlc(b"\x82\x02\x08"))
    assert port.read.call_count == 2


@pytest.mark.parametrize("case", ["damaged", "size", "mac", "symlink", "links", "unsafe", "cancel", "success"])
def test_restore_requires_intact_copy_and_same_flash(radio_flash, monkeypatch, case):
    env = radio_flash
    migrate(env)
    env.tool.reset_mock()
    assert (env.path / "write-started").read_bytes() == b"1\n"
    binary = env.path / "flash.bin"
    expected = ValueError
    if case == "damaged":
        with binary.open("r+b") as output:
            output.write(b"\x02")
    elif case == "size":
        env.tool.detect_flash_size.return_value = "8MB"
    elif case == "mac":
        env.esp.read_mac.side_effect = lambda _: (2, 0, 0, 0, 0, 2)
    elif case == "symlink":
        moved = binary.rename(binary.with_suffix(".old"))
        binary.symlink_to(moved)
        expected = OSError
    elif case == "links":
        binary.hardlink_to(binary.rename(binary.with_suffix(".old")))
    elif case == "unsafe":
        binary.chmod(0o644)
    elif case == "cancel":
        expected = SystemExit
    input_mock = Mock(return_value="" if case == "cancel" else "ODTWARZAJ")
    monkeypatch.setattr("builtins.input", input_mock)

    def attempt():
        with env.flash.backup_directory(env.fd, "flash") as directory:
            state, data = env.flash.load_backup(directory)
        restore(env, state, data)

    if case == "success":
        attempt()
        input_mock.assert_called_once()
        env.tool.write_flash.assert_called_once_with(env.esp, [(0, env.original)], erase_all=True)
        env.tool.verify_flash.assert_called_once_with(env.esp, [(0, env.original)])
    else:
        with pytest.raises(expected) as exc:
            attempt()
        if expected is SystemExit:
            assert exc.value.code == 4
        else:
            input_mock.assert_not_called()
        env.tool.write_flash.assert_not_called()


def test_backup_location_excludes_symlinks_and_writable_ancestors(radio_flash, monkeypatch):
    env = radio_flash
    tmp_path = env.path.parent
    root = tmp_path / "var" / "backups"
    root.mkdir(parents=True)
    (root / "link").symlink_to(tmp_path, target_is_directory=True)
    unsafe = root / "unsafe"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    fake_os = Mock(wraps=os)
    fake_os.open.side_effect = lambda path, *args, **kwargs: os.open(
        tmp_path if path == "/" else path, *args, **kwargs
    )
    monkeypatch.setitem(env.flash.backup_parent.__wrapped__.__globals__, "os", fake_os)
    for path in ("/var/backups/flash", "/var/backups/../flash", "/var/backups/link/flash",
                 "/var/backups/unsafe/flash", "/tmp/flash"):
        if path == "/var/backups/flash":
            with env.flash.backup_parent(path) as (parent, name):
                assert name == "flash" and os.fstat(parent).st_ino == root.stat().st_ino
        else:
            with pytest.raises((OSError, ValueError)), env.flash.backup_parent(path):
                pytest.fail("zaakceptowano niezaufaną ścieżkę")


@pytest.mark.parametrize("case", ["missing", "incomplete", "outside-link", "writable", "ready"])
def test_recovery_uses_the_prepared_private_esptool_runtime(radio_flash, monkeypatch, case):
    env = radio_flash
    scope = env.flash.migration_runtime.__globals__

    @contextmanager
    def fake_parent(path):
        assert path == str(env.path)
        yield env.fd, env.path.name

    monkeypatch.setitem(scope, "backup_parent", fake_parent)
    monkeypatch.setitem(scope, "require_migration_terminal", lambda: None)
    runtime = env.path.with_suffix(".esptool")
    if case != "missing":
        env.flash.migration_runtime("--reserve-runtime", str(env.path))
        assert stat.S_IMODE(runtime.stat().st_mode) == 0o700
        bin_path = runtime / "bin"
        bin_path.mkdir()
        interpreter = bin_path / "python"
        interpreter.write_bytes(IMAGE)
        interpreter.chmod(0o700)
        (runtime / "lib").mkdir()
        (runtime / "lib64").symlink_to("lib", target_is_directory=True)
    if case in ("missing", "incomplete"):
        with pytest.raises(ValueError, match="brak kompletnego lokalnego środowiska esptool"):
            env.flash.migration_runtime("--check-runtime", str(env.path))
        return
    env.flash.migration_runtime("--seal-runtime", str(env.path))
    if case == "outside-link":
        interpreter.unlink()
        interpreter.symlink_to("/usr/bin/python3")
    elif case == "writable":
        interpreter.chmod(0o720)
    if case == "ready":
        env.flash.migration_runtime("--check-runtime", str(env.path))
    else:
        with pytest.raises(ValueError, match="plik w katalogu esptool|zapisywalny"):
            env.flash.migration_runtime("--check-runtime", str(env.path))

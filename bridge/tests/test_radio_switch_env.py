# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import os
import pty
import subprocess
import sys
from pathlib import Path

import pytest


HELPER = Path(__file__).resolve().parents[2] / "host" / "lib-radio-config.py"
COMMAND = [sys.executable, "-I", "-S", str(HELPER)]
SECRET = b"fikcyjne-haslo-testowe"
BASE = b"docker-compose.yml"
WIFI = b"docker-compose.zigbee-ncp.yml"
USB = b"docker-compose.zigbee-ncp-usb.yml"


def configure(content, *args, stdout=subprocess.PIPE):
    return subprocess.run(
        [*COMMAND, *args], input=content, stdout=stdout, stderr=subprocess.PIPE, timeout=5,
    )


def test_show_defaults_and_does_not_emit_env():
    result = configure(b"PASSWORD=" + SECRET + b"\n", "show")
    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == (
        b"thread=unknown\nzigbee=none\nthread_port=/dev/thread-rcp\n"
        b"zigbee_port=/dev/zigbee\ninfra=\n"
    )


def test_show_reads_simple_dotenv_syntax():
    result = configure(
        b"\xef\xbb\xbf# konfiguracja\r\n"
        b" export COMPOSE_FILE = '" + BASE + b":./" + USB + b"' # test\r\n"
        b'COMPOSE_PROFILES="debug,usb-thread"\r\n'
        b"RCP_DEVICE=/dev/ttyACM4 # komentarz\r\n"
        b"ZIGBEE_DEVICE='/dev/serial/by-path/pci-0000:00:14.0-usb-0:4:1.0-port0'\r\n"
        b'INFRA_IF = "ens18"\r\n'
        b"PASSWORD=" + SECRET,
        "show",
    )
    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == (
        b"thread=usb\nzigbee=usb\nthread_port=/dev/ttyACM4\n"
        b"zigbee_port=/dev/serial/by-path/pci-0000:00:14.0-usb-0:4:1.0-port0\ninfra=ens18\n"
    )


@pytest.mark.parametrize("separator, setting", [(b":", b""), (b";", b"COMPOSE_PATH_SEPARATOR=';'\r\n")])
def test_zigbee_switches_only_the_ncp_file_and_its_usb_port(separator, setting):
    before = (
        setting
        + b"export COMPOSE_FILE = '" + BASE + separator + b"./" + WIFI
        + separator + b"docker-compose.bluetooth.yml' # zachowaj\r\n"
        b"SECRET = '" + SECRET + b"\r\nCOMPOSE_FILE=to-jest-wartosc-sekretu'\r\n"
        b"COMPOSE_PROFILES=usb-thread,tools\r\n"
        b"RCP_DEVICE=/dev/ttyACM5\r\n"
        b"RCP_BAUDRATE=115200\r\n"
        b'ZIGBEE_DEVICE = "/dev/zigbee" # staly port'
    )
    usb = configure(before, "set", "zigbee", "usb", "/dev/serial/by-id/port-testowy")
    assert usb.returncode == 0
    expected = before.replace(WIFI, USB).replace(b'"/dev/zigbee"', b'"/dev/serial/by-id/port-testowy"')
    assert usb.stdout == expected

    wifi = configure(usb.stdout, "set", "zigbee", "wifi")
    assert wifi.returncode == 0
    assert wifi.stdout == expected.replace(USB, WIFI)


def test_thread_switches_only_its_profile_and_usb_settings():
    before = (
        b"COMPOSE_FILE=" + BASE + b":./" + USB + b"\n"
        b"export COMPOSE_PROFILES='tools,usb-thread,debug' # profile\n"
        b"RCP_DEVICE=/dev/thread-rcp\n"
        b"RCP_BAUDRATE = '115200'\n"
        b"ZIGBEE_DEVICE=/dev/ttyACM1\n"
        b"SECRET=" + SECRET + b"\n"
    )
    wifi = configure(before, "set", "thread", "wifi")
    assert wifi.returncode == 0
    assert wifi.stdout == before.replace(b"tools,usb-thread,debug", b"tools,debug")

    usb = configure(wifi.stdout, "set", "thread", "usb", "/dev/ttyACM2")
    assert usb.returncode == 0
    assert usb.stdout == (
        wifi.stdout.replace(b"tools,debug", b"tools,debug,usb-thread")
        .replace(b"/dev/thread-rcp", b"/dev/ttyACM2")
        .replace(b"115200", b"460800")
    )
    repeated = configure(usb.stdout, "set", "thread", "usb", "/dev/ttyACM2")
    assert repeated.returncode == 0
    assert repeated.stdout == usb.stdout


def test_thread_appends_required_settings_using_existing_line_ending():
    before = b"COMPOSE_PROFILES= # puste\r\nINFRA_IF=end0"
    result = configure(before, "set", "thread", "usb", "/dev/serial/by-path/port-testowy")
    assert result.returncode == 0
    assert result.stdout == (
        b"COMPOSE_PROFILES= usb-thread # puste\r\nINFRA_IF=end0\r\n"
        b"RCP_BAUDRATE=460800\r\nRCP_DEVICE=/dev/serial/by-path/port-testowy\r\n"
    )


@pytest.mark.parametrize("file", [
    b"docker-compose.zigbee-usb.yml",
    b"./docker-compose.zigbee-esp.yml",
    b"docker-compose.zigbee-box.yml",
    b"wariant/docker-compose.zigbee-ncp.yml",
])
def test_other_zigbee_transport_is_reported_without_rewriting_it(file):
    before = b"COMPOSE_FILE=" + BASE + b":" + file + b"\nM2S_ZIGBEE_RADIO=ezsp\n"
    shown = configure(before, "show")
    assert shown.returncode == 0
    assert b"\nzigbee=other\n" in shown.stdout
    result = configure(before, "set", "zigbee", "usb", "/dev/ttyUSB2")
    assert result.returncode != 0
    assert result.stdout == b""


@pytest.mark.parametrize("content,args", [
    (b"COMPOSE_PROFILES=usb-thread\nexport COMPOSE_PROFILES=tools", ("show",)),
    (b"COMPOSE_PROFILES=usb-thread,usb-thread", ("show",)),
    (b"COMPOSE_PROFILES=${PROFILE_DEFAULT}", ("show",)),
    (b"COMPOSE_PROFILES", ("show",)),
    (b"COMPOSE_PROFILES='usb-thread' extra", ("show",)),
    (b"COMPOSE_PROFILES='usb-thread", ("show",)),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb")),
    (b"COMPOSE_PROFILES=", ("set", "thread", "wifi", "/dev/ttyACM1")),
    (b"INFRA_IF=end0", ("set", "thread", "usb", "/dev/ttyACM1")),
    (b"COMPOSE_PATH_SEPARATOR=/\nCOMPOSE_FILE=" + BASE + b":" + USB, ("show",)),
    (b"COMPOSE_FILE=" + BASE + b":" + WIFI + b":" + USB, ("show",)),
    (b"COMPOSE_FILE=" + BASE + b":" + WIFI + b":./" + WIFI, ("show",)),
    (b"COMPOSE_FILE=" + BASE + b":../" + WIFI, ("show",)),
    (b"INFRA_IF='eth0\nzigbee=usb'", ("show",)),
    (b"RCP_DEVICE='/dev/ttyACM1:/dev/inny'", ("show",)),
    (b"RCP_DEVICE=/dev/../etc/passwd", ("show",)),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb", "/dev/ttyACM1\nINFRA_IF=x")),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb", "/dev/ttyACM1:/dev/ttyACM2")),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb", "/dev/serial/by-path/port:1.0")),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb", "/dev/ttyACM1=")),
    (b"COMPOSE_PROFILES=", ("set", "thread", "usb", "/tmp/port")),
])
def test_ambiguous_or_unsafe_input_is_refused_without_secret(content, args):
    result = configure(b"PASSWORD=" + SECRET + b"\n" + content + b"\n", *args)
    assert result.returncode != 0
    assert result.stdout == b""
    assert SECRET not in result.stderr


def test_set_refuses_to_print_env_on_terminal():
    primary, terminal = pty.openpty()
    try:
        result = configure(
            b"PASSWORD=" + SECRET + b"\nCOMPOSE_PROFILES=usb-thread\n",
            "set", "thread", "wifi", stdout=terminal,
        )
        assert result.returncode != 0
        assert SECRET not in result.stderr
        os.set_blocking(primary, False)
        with pytest.raises(BlockingIOError):
            os.read(primary, 65536)
    finally:
        os.close(primary)
        os.close(terminal)

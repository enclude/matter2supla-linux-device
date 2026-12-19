# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sprawdza obraz SUPLA z lokalnym Mosquitto i atrapą serwera SRPC."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from pathlib import Path
import queue
import re
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from paho.mqtt import client as mqtt

REQUEST_TOPIC = "m2s/bridge/zigbee/pair/request"
RESULT_TOPIC = "m2s/bridge/zigbee/pair/result"
IDENTIFY_TOPIC = "m2s/bridge/subdevice/identify"
CONFIG = """name: SUPLA test
state_files_path: /test/state
security_level: 2
supla:
  server: 127.0.0.1
  mail: test@example.invalid
mqtt:
  host: 127.0.0.1
  port: 1883
  use_ssl: false
channels:
"""
CHANNEL = """\
- type: BinaryParsed
  name: test
  channel_number: {number}
  state: state
  source:
    type: MQTT
    state_topic: test/state/{number}
  parser:
    type: Json
    refresh_time_ms: 1000
"""
RELAY = """\
- type: CustomRelay
  name: relay
  channel_number: 0
  state: state
  turn_on_payload: "ON"
  turn_off_payload: "OFF"
  source: {type: MQTT, state_topic: test/state/0}
  parser: {type: Json, refresh_time_ms: 1000}
  output: {type: MQTT, control_topic: test/set/0, qos: 2}
  payload: {type: Simple}
"""
METER = """\
- type: MatterMeter
  name: meter
  channel_number: 14
  phase_1: [{voltage: voltage}]
  source: {type: MQTT, state_topic: test/state/14}
  parser: {type: Json, refresh_time_ms: 1000}
"""
SUBDEVICE_NAME = "Żarówka testowa"
LONG_VERSION = "1" * 19 + "ą"
# Więcej szczegółów niż mieści kolejka SRPC. Dwa kanały dzielą id 255.
SUBDEVICE_IDS = {0: 0, 1: 255, 2: 255, **{n: n for n in range(3, 15)}}


def config(enabled: bool) -> str:
    if not enabled:
        return CONFIG + RELAY
    channels = RELAY + "".join(CHANNEL.format(number=n) for n in range(1, 14)) + METER
    groups = (
        "m2s:\n"
        # Kanał 1 to czujnik binarny. Dopiero drugi wpis wskazuje licznik.
        "  meter_links: [{relay: 0, meter: 1}, {relay: 0, meter: 14}]\n"
        "  channel_deletion: true\n"
        "  subdevices:\n"
        f"  - id: 255\n    name: {SUBDEVICE_NAME}\n"
        f"    software_version: '{LONG_VERSION}'\n    channels: [1, 2]\n"
        "    identify: true\n    identify_channel: 2\n"
    )
    for number in range(3, 15):
        groups += f"  - id: {number}\n    name: Grupa {number}\n    channels: [{number}]\n"
    return CONFIG + channels + groups


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True)


@contextmanager
def container(*args: str):
    name = "m2s-pairing-test-" + uuid.uuid4().hex[:8]
    docker("run", "-d", "--name", name, *args)
    try:
        yield name
    except Exception:
        print(docker("logs", name), file=sys.stderr)
        raise
    finally:
        docker("rm", "-f", name)


def read_exact(connection: socket.socket, length: int) -> bytes:
    data = b""
    while len(data) < length:
        chunk = connection.recv(length - len(data))
        if not chunk:
            raise EOFError("Serwer testowy utracił połączenie z supla-device")
        data += chunk
    return data


def receive(connection: socket.socket, call: int) -> tuple[int, bytes]:
    while True:
        tag, version, _, code, size = struct.unpack(
            "<5sBIII", read_exact(connection, 18)
        )
        assert tag == b"SUPLA"
        data = read_exact(connection, size)
        assert read_exact(connection, 5) == tag
        if code == call:
            return version, data


def send(connection: socket.socket, number: int, call: int, data: bytes) -> None:
    header = struct.pack("<5sBIII", b"SUPLA", 27, number, call, len(data))
    connection.sendall(header + data + b"SUPLA")


def pairing_request(connection: socket.socket, number: int, authorized: int = 1) -> None:
    data = struct.pack("<iiiBII", number, -1, 9200, authorized, 0, 0)
    send(connection, number, 460, data)


def pairing_response(
    connection: socket.socket, number: int, pairing: int | None = None, overall: int = 1
) -> None:
    _, data = receive(connection, 470)
    receiver, channel, command, result, size = struct.unpack_from("<iiiiI", data)
    assert (receiver, channel, command, result) == (number, -1, 9200, overall)
    assert len(data) == 20 + size
    if pairing is not None:
        elapsed, maximum, status, name_size = struct.unpack_from("<HHBB", data, 20)
        assert (status, maximum, name_size) == (pairing, 300, 0)
        assert elapsed <= maximum


@contextmanager
def mqtt_peer():
    events: queue.Queue[mqtt.MQTTMessage] = queue.Queue()
    subscribed = threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, *args: c.subscribe(
        [(REQUEST_TOPIC, 0), (IDENTIFY_TOPIC, 1)]
    )
    client.on_subscribe = lambda *args: subscribed.set()
    client.on_message = lambda _, __, message: events.put(message)
    deadline = time.monotonic() + 5
    while True:
        try:
            client.connect("127.0.0.1", 1883)
        except ConnectionRefusedError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
        else:
            break
    client.loop_start()
    try:
        assert subscribed.wait(5), "Brak potwierdzenia subskrypcji u brokera testowego"
        yield client, events
    finally:
        client.disconnect()
        client.loop_stop()


def check_meter_link(connection: socket.socket, enabled: bool) -> None:
    # Pusta konfiguracja POWERSWITCH z serwera. Urządzenie odsyła
    # TChannelConfig_PowerSwitch z polami DefaultRelatedMeter*.
    send(connection, 100, 682, struct.pack("<BiBH", 0, 130, 0, 0))
    send(connection, 101, 683, bytes([0]))
    _, payload = receive(connection, 681)
    assert struct.unpack_from("<BiBH", payload) == (0, 130, 0, 42)
    assert struct.unpack_from("<IIBB", payload, 8) == (0, 0, int(enabled), 14 if enabled else 0)
    send(connection, 102, 691, bytes([1, 0, 0]))


def exercise_pairing(
    connection: socket.socket,
    client: mqtt.Client,
    events: queue.Queue[mqtt.MQTTMessage],
    enabled: bool,
) -> None:
    version, registration = receive(connection, 76)
    # Flags po Email, AuthKey, GUID, Name, SoftVer i ServerName w pakiecie G.
    flags, channel_count, channels = registration_channels(registration)
    assert version == 27 and bool(flags & 0x0200) == enabled
    assert flags & 0x3000 == (0x3000 if enabled else 0)
    assert channel_count == len(channels)
    assert {number: subdevice for number, (subdevice, _) in channels.items()} == (
        SUBDEVICE_IDS if enabled else {0: 0}
    )
    assert {number for number, (_, flags) in channels.items() if flags & 0x8000} == (
        {1, 2} if enabled else set()
    )
    send(connection, 1, 71, struct.pack("<iBBBH", 3, 60, 27, 1, 0))
    if enabled:
        check_details(connection)
    check_meter_link(connection, enabled)
    pairing_request(connection, 2, authorized=0)
    pairing_response(connection, 2, overall=104)
    assert events.empty()
    if not enabled:
        pairing_request(connection, 3)
        pairing_response(connection, 3, overall=102)
        assert events.empty()
        return

    def send_reply(status: str) -> str:
        message = events.get(timeout=2)
        assert not message.retain and message.qos == 0
        pairing_id = message.payload.decode()
        assert re.fullmatch("[0-9a-f]{16}", pairing_id)
        client.publish(RESULT_TOPIC, f"{pairing_id} {status}")
        return pairing_id

    pairing_request(connection, 3)
    send_reply("busy")
    pairing_response(connection, 3, pairing=7)
    pairing_request(connection, 4)
    send_reply("unavailable")
    pairing_response(connection, 4, pairing=6)
    pairing_request(connection, 5)
    pairing_id = send_reply("started")
    pairing_response(connection, 5, pairing=0)
    pairing_request(connection, 6)
    pairing_response(connection, 6, pairing=1)
    assert events.empty()
    client.publish(RESULT_TOPIC, f"{pairing_id} success")
    pairing_response(connection, 5, pairing=3)
    ack = events.get(timeout=2)
    assert ack.payload == f"{pairing_id} received".encode()
    assert not ack.retain and ack.qos == 0
    pairing_request(connection, 7)
    pairing_id = send_reply("started")
    pairing_response(connection, 7, pairing=0)
    client.publish(RESULT_TOPIC, f"{pairing_id} timeout")
    pairing_response(connection, 7, pairing=2)
    pairing_request(connection, 8)
    client.publish(RESULT_TOPIC, f"{pairing_id} started")
    assert not events.get(timeout=2).retain
    pairing_response(connection, 8, pairing=6)
    # Broker ustawia flagę retain dopiero przy odtworzeniu zapamiętanej wiadomości.
    client.subscribe(REQUEST_TOPIC)
    try:
        message = events.get(timeout=0.5)
    except queue.Empty:
        pass
    else:
        raise AssertionError(f"Broker zapamiętał polecenie: {message.retain}")

    def request_identify(number: int, channel: int, result: int, **fields: int) -> None:
        request = struct.pack(
            "<iiiBII", number, channel, 9310, fields.get("authorized", 1),
            fields.get("data_type", 0), 0,
        )
        send(connection, number, 460, request)
        _, response = receive(connection, 470)
        assert struct.unpack("<iiiiI", response) == (number, channel, 9310, result, 0)

    request_identify(9, 0, 102)
    request_identify(10, 3, 102)
    request_identify(11, 1, 104, authorized=0)
    request_identify(12, 1, 0, data_type=1)
    for number, channel in ((13, 1), (14, 2)):
        request_identify(number, channel, 2)
        message = events.get(timeout=2)
        assert message.topic == IDENTIFY_TOPIC
        assert message.payload == b"2" and not message.retain and message.qos == 0
    client.subscribe(IDENTIFY_TOPIC, qos=1)
    try:
        message = events.get(timeout=0.5)
    except queue.Empty:
        pass
    else:
        raise AssertionError(f"Nieoczekiwane polecenie Identify: {message.retain}")


def registration_channels(
    registration: bytes,
) -> tuple[int, int, dict[int, tuple[int, int]]]:
    # TDS_SuplaRegisterDeviceHeader i następujące po nim TDS_SuplaDeviceChannel_E.
    flags_offset = 256 + 16 + 16 + 201 + 21 + 65
    flags, _, _, count = struct.unpack_from("<IHHB", registration, flags_offset)
    channel = struct.Struct("<BiiiQBI8sBB")
    channels = {}
    for number, _, _, _, flags_ch, _, _, _, _, group in channel.iter_unpack(
        registration[flags_offset + 9:]
    ):
        channels[number] = (group, flags_ch)
    return flags, count, channels


def check_details(connection: socket.socket) -> None:
    expected = {
        255: (SUBDEVICE_NAME, "1" * 19),
        **{number: (f"Grupa {number}", "") for number in range(3, 15)},
    }
    for _ in range(len(expected)):
        _, payload = receive(connection, 1260)
        subdevice, raw_name, raw_version, product, serial = struct.unpack(
            "<B201s21s51s51s", payload
        )
        assert product == bytes(51) and serial == bytes(51)
        name, version = (raw.rstrip(b"\0").decode() for raw in (raw_name, raw_version))
        assert (name, version) == expected.pop(subdevice)


def run_fixture(enabled: bool) -> None:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/test/cert.pem", "/test/key.pem")
    with socket.create_server(("127.0.0.1", 2016)) as server, mqtt_peer() as (client, events):
        server.settimeout(15)
        Path("/test/fixture-ready").touch()
        with tls.wrap_socket(server.accept()[0], server_side=True) as connection:
            connection.settimeout(8)
            exercise_pairing(connection, client, events, enabled)


def run_in_docker(image: str) -> None:
    with tempfile.TemporaryDirectory(prefix="m2s-pairing-test-") as directory:
        work = Path(directory)
        work.chmod(0o755)
        (work / "state").mkdir()
        (work / "state").chmod(0o777)
        (work / "mosquitto.conf").write_text(
            "listener 1883 127.0.0.1\nallow_anonymous true\n"
        )
        subprocess.run(
            ["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509",
             "-days", "1", "-subj", "/CN=localhost",
             "-keyout", work / "key.pem", "-out", work / "cert.pem"],
            check=True,
            capture_output=True,
        )
        paho = Path(mqtt.__file__).resolve().parents[1]
        script = Path(__file__).resolve()
        with container(
            "--network", "none", "-v", f"{work}:/test",
            "-v", f"{script}:/fixture.py:ro", "-v", f"{paho}:/python/paho:ro",
            "-e", "PYTHONPATH=/python", "python:3.13-alpine", "sleep", "120",
        ) as fixture, container(
            "--network", f"container:{fixture}",
            "-v", f"{work}/mosquitto.conf:/tmp/test.conf:ro",
            "eclipse-mosquitto:2", "mosquitto", "-c", "/tmp/test.conf",
        ):
            for enabled in (False, True):
                (work / "config.yaml").write_text(config(enabled), encoding="utf-8")
                ready = work / "fixture-ready"
                ready.unlink(missing_ok=True)
                server = subprocess.Popen(
                    ["docker", "exec", fixture, "python", "/fixture.py",
                     "--fixture", str(int(enabled))]
                )
                try:
                    deadline = time.monotonic() + 10
                    while not ready.exists() and server.poll() is None:
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Atrapa SRPC nie uruchomiła się")
                        time.sleep(0.05)
                    assert server.poll() is None, "Atrapa SRPC zakończyła pracę"
                    with container(
                        "--network", f"container:{fixture}",
                        "--entrypoint", "supla-device-linux",
                        "-v", f"{work}:/test",
                        "-e", "M2S_SUPLA_CONFIG=/test/config.yaml",
                        "-e", f"M2S_ZIGBEE_PAIRING={int(enabled)}",
                        image, "-c", "/test/config.yaml",
                    ):
                        assert server.wait(timeout=30) == 0, "Test SRPC nieudany"
                finally:
                    if server.poll() is None:
                        server.terminate()
                        server.wait(timeout=5)

        (work / "config.yaml").write_text(
            config(True).replace("channels: [1, 2]", "channels: [1, 1]"),
            encoding="utf-8",
        )
        refused = subprocess.run(
            ["docker", "run", "--rm", "--network", "none",
             "--entrypoint", "supla-device-linux", "-v", f"{work}:/test",
             "-e", "M2S_SUPLA_CONFIG=/test/config.yaml",
             image, "-c", "/test/config.yaml"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert "invalid m2s.subdevices: invalid, missing or duplicate channel" in (
            refused.stdout + refused.stderr
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", default="matter2supla-sd-pairing-test")
    parser.add_argument("--fixture", choices=("0", "1"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture is not None:
        run_fixture(args.fixture == "1")
    else:
        run_in_docker(args.image)
        print("Powiązanie licznika, parowanie Zigbee, podurządzenia SUPLA i Identify przez MQTT / SRPC OK")


if __name__ == "__main__":
    main()

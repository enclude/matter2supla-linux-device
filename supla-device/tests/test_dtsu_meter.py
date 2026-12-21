# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sprawdza trójfazowy licznik DTSU przez MQTT i SRPC w izolacji."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import tempfile
import time

from paho.mqtt import client as mqtt

from test_midea_ac import channel_value, mqtt_peer, publish, wait_marker
from test_zigbee_pairing import CONFIG, container, docker, receive, send

TOPIC = "m2s/dtsu/state"
DTSU = f"""\
- type: DtsuMeter
  name: licznik testowy
  channel_number: 14
  source: {{type: MQTT, state_topic: {TOPIC}, expiration_time_sec: 15}}
"""
FIRST = """\
- type: VirtualRelay
  name: pierwszy
  channel_number: 3
"""
LAST = """\
- type: VirtualRelay
  name: ostatni
  channel_number: 21
"""
OPTIONS = "m2s:\n  channel_deletion: true\n"
SAMPLE = {
    "frequency": 50.25,
    "voltage_1": 231.5,
    "voltage_2": 228.75,
    "voltage_3": 229.25,
    "current_1": 4.125,
    "current_2": 2.25,
    "current_3": 85.5,
    "power_active_1": 900.5,
    "power_active_2": -380.75,
    "power_active_3": 13_500,
    "power_factor_1": 0.875,
    "power_factor_2": -0.75,
    "power_factor_3": 0.625,
}
ENERGY = dict(SAMPLE, import_kwh=123456.78901, export_kwh=52.321)
TICKS = (12_345_678_901, 5_232_100)
REGISTERED_CHANNEL = struct.Struct("<BiiiQBI8sBB")
MEASUREMENT = struct.Struct("<H3H3H9i6h")
EXTENDED_HEADER = struct.Struct("<14Q2HB3i3s3i")


def registration(connection: socket.socket) -> dict:
    _, payload = receive(connection, 76)
    flags_offset = 256 + 16 + 16 + 201 + 21 + 65
    flags, _, _, count = struct.unpack_from("<IHHB", payload, flags_offset)
    channels = {
        row[0]: row[1:]
        for row in REGISTERED_CHANNEL.iter_unpack(payload[flags_offset + 9:])
    }
    assert flags & 0x1000 and count == len(channels)
    return channels


def check_meter(connection: socket.socket, *, online: bool, power: int = 90_050_000,
                energy: tuple[int, int] | None = None) -> None:
    value = channel_value(connection, 14, not online)
    imported, exported = energy or (0, 0)
    assert struct.unpack_from("<BI", value) == (7 if online else 0, imported // 1000)
    while True:
        _, payload = receive(connection, 105)
        channel, kind, size = struct.unpack_from("<BBI", payload)
        if channel == 14:
            break
    assert kind == 14 and len(payload) == size + 6
    fields = EXTENDED_HEADER.unpack_from(payload, 6)
    assert fields[:6] == (0, 0, imported, 0, 0, exported)
    assert fields[6:14] == (0,) * 8  # Energia bierna i bilans wektorowy pozostają puste.
    measurements, period, count = fields[-3:]
    assert period == 5
    if not online:
        assert (measurements, count) == (0, 0)
        return
    assert (measurements, count) == (0x134B if energy is not None else 0x104B, 1)
    values = MEASUREMENT.unpack_from(payload, 6 + EXTENDED_HEADER.size)
    assert values[:7] == (5025, 23150, 22875, 22925, 412, 225, 8550)
    assert values[7:10] == (power, -38_075_000, 1_350_000_000)
    assert values[16:19] == (875, -750, 625)


def no_value(connection: socket.socket, seconds: float) -> None:
    connection.settimeout(seconds)
    try:
        _, payload = receive(connection, 103)
    except TimeoutError:
        pass
    else:
        raise AssertionError(f"Nieoczekiwany stan kanału: {payload.hex()}")
    finally:
        connection.settimeout(20)


def exercise(connection: socket.socket, client: mqtt.Client, subscribed) -> dict:
    channels = registration(connection)
    assert set(channels) == {3, 14, 21}
    kind, _, default, flags, offline, _, _, _, _ = channels[14]
    assert (kind, default, offline) == (5000, 310, 1)
    assert not flags & 0xE2000  # Trzy fazy, bez zdalnego zerowania liczników.
    send(connection, 1, 71, struct.pack("<iBBBH", 3, 120, 27, 1, 0))
    # Próba trwa dłużej niż domyślny limit bez odpowiedzi serwera.
    send(connection, 2, 220, bytes([120, 6, 120]))
    check_meter(connection, online=False)
    no_value(connection, 1.0)  # Zachowany komunikat przy starcie nie wystarcza.
    publish(client, TOPIC, "", retain=True)

    def state(sample: dict, online: bool = True, power: int = 90_050_000,
              energy: tuple[int, int] | None = None) -> None:
        publish(client, TOPIC, json.dumps(sample))
        check_meter(connection, online=online, power=power, energy=energy)

    state(SAMPLE)
    state(dict(SAMPLE, online=True, power_active_1=800), power=80_000_000)
    state(ENERGY, energy=TICKS)
    state(dict(ENERGY, export_kwh=52.321009), energy=(TICKS[0], TICKS[1] + 1))
    state(SAMPLE)  # Wyłączenie wysyłania kWh bez utraty pomiarów faz.
    state(dict(SAMPLE, import_kwh=0, export_kwh=0), energy=(0, 0))
    state(dict(SAMPLE, import_kwh=42949672.95999, export_kwh=10**12),
          energy=(4_294_967_295_999, 10**17))
    state({"online": False}, online=False)
    state(SAMPLE)

    for fields in ({"import_kwh": 1}, {"export_kwh": 2},
                   {"import_kwh": False, "export_kwh": 2}, {"import_kwh": 1, "export_kwh": "2"},
                   {"import_kwh": -0.01, "export_kwh": 1}, {"import_kwh": 1, "export_kwh": -1},
                   {"import_kwh": 42949672.96, "export_kwh": 1}, {"import_kwh": 1, "export_kwh": 10**12 + 1}):
        state(ENERGY, energy=TICKS)
        state({**SAMPLE, **fields}, online=False)

    bad = {key: value for key, value in SAMPLE.items() if key != "voltage_2"}
    state(ENERGY, energy=TICKS)
    state(bad, online=False)
    state(SAMPLE)
    state(dict(SAMPLE, power_factor_1=-1.01), online=False)
    state(ENERGY, energy=TICKS)

    time.sleep(8)
    state(ENERGY, energy=TICKS)  # Identyczne liczby z nowej próbki przedłużają ważność.
    no_value(connection, 8)
    check_meter(connection, online=False)
    state(ENERGY, energy=TICKS)

    subscribed.clear()
    Path("/test/stop-broker").touch()
    check_meter(connection, online=False)
    Path("/test/start-broker").touch()
    assert subscribed.wait(5)
    no_value(connection, 7)  # Stary stan ma jeszcze mniej niż 15 s.
    state(ENERGY, energy=TICKS)
    return channels


def run_fixture() -> None:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/test/cert.pem", "/test/key.pem")
    with socket.create_server(("127.0.0.1", 2016)) as server, mqtt_peer() as peer:
        client, _, subscribed = peer
        publish(client, TOPIC, json.dumps(SAMPLE), retain=True)
        server.settimeout(15)
        Path("/test/fixture-ready").touch()
        with tls.wrap_socket(server.accept()[0], server_side=True) as connection:
            connection.settimeout(20)
            before = exercise(connection, client, subscribed)

        Path("/test/meter-checked").touch()
        with tls.wrap_socket(server.accept()[0], server_side=True) as connection:
            connection.settimeout(10)
            after = registration(connection)
            assert after == {number: before[number] for number in (3, 21)}


def run_in_docker(image: str) -> None:
    with tempfile.TemporaryDirectory(prefix="m2s-dtsu-test-") as directory:
        work = Path(directory)
        work.chmod(0o755)
        (work / "state").mkdir()
        (work / "state").chmod(0o777)
        (work / "config.yaml").write_text(CONFIG + FIRST + DTSU + LAST + OPTIONS)
        (work / "removed.yaml").write_text(CONFIG + FIRST + LAST + OPTIONS)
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
        tests = Path(__file__).resolve().parent
        with container(
            "--network", "none", "-v", f"{work}:/test",
            "-v", f"{tests}:/tests:ro", "-v", f"{paho}:/python/paho:ro",
            "-e", "PYTHONPATH=/python", "python:3.13-alpine", "sleep", "120",
        ) as fixture, container(
            "--network", f"container:{fixture}",
            "-v", f"{work}/mosquitto.conf:/tmp/test.conf:ro",
            "eclipse-mosquitto:2", "mosquitto", "-c", "/tmp/test.conf",
        ) as broker:
            server = subprocess.Popen(
                ["docker", "exec", fixture, "python", "/tests/test_dtsu_meter.py", "--fixture"]
            )
            supla_args = (
                "--network", f"container:{fixture}",
                "--entrypoint", "supla-device-linux",
                "-v", f"{work}:/test",
            )
            try:
                wait_marker(work / "fixture-ready", server, 12)
                with container(
                    *supla_args, "-e", "M2S_SUPLA_CONFIG=/test/config.yaml",
                    image, "-c", "/test/config.yaml",
                ):
                    wait_marker(work / "stop-broker", server, 45)
                    stop_time = time.monotonic()
                    docker("stop", "-t", "1", broker)
                    wait_marker(work / "start-broker", server, 4)
                    docker("start", broker)
                    assert time.monotonic() - stop_time < 5
                    wait_marker(work / "meter-checked", server, 25)

                with container(
                    *supla_args, "-e", "M2S_SUPLA_CONFIG=/test/removed.yaml",
                    image, "-c", "/test/removed.yaml",
                ):
                    assert server.wait(timeout=15) == 0, "Test DTSU przez SRPC nieudany"
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", default="m2s-supla-dtsu:integration-test")
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture:
        run_fixture()
    else:
        run_in_docker(args.image)
        print("Trójfazowy licznik DTSU przez MQTT i SRPC OK")


if __name__ == "__main__":
    main()

# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sprawdza termostat i termometr Midea przez MQTT i SRPC w izolacji."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from pathlib import Path
import queue
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time

from paho.mqtt import client as mqtt

from test_zigbee_pairing import CONFIG, container, docker, receive, send

THERMOSTAT = "test/midea/hvac/state"
THERMOMETER = "test/midea/temperature/state"
COMMAND = "test/midea/hvac/set"
OTHER_STATE = "test/midea/other/state"
OTHER_COMMAND = "test/midea/other/set"
CHANNELS = f"""\
- type: MideaThermometer
  name: temperatura testowa
  channel_number: 0
  state_topic: {THERMOMETER}
  expiration_time_sec: 3
- type: MideaThermostat
  name: klimatyzator testowy
  channel_number: 1
  state_topic: {THERMOSTAT}
  set_topic: {COMMAND}
  expiration_time_sec: 15
  thermometer_channel: 0
- type: MideaThermostat
  name: klimatyzator bez termometru
  channel_number: 2
  state_topic: {OTHER_STATE}
  set_topic: {OTHER_COMMAND}
"""
HEAT = 1
COOL = 2
WEEKLY = 16
FAN = 64
VALUE = struct.Struct("<BBhhH")


@contextmanager
def mqtt_peer():
    messages: queue.Queue[mqtt.MQTTMessage] = queue.Queue()
    subscribed = threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, *args: c.subscribe([(COMMAND, 0), (OTHER_COMMAND, 0)])
    client.on_subscribe = lambda *args: subscribed.set()
    client.on_message = lambda _, __, message: messages.put(message)
    deadline = time.monotonic() + 8
    while True:
        try:
            client.connect("127.0.0.1", 1883)
            break
        except ConnectionRefusedError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
    client.loop_start()
    try:
        assert subscribed.wait(5)
        yield client, messages, subscribed
    finally:
        client.disconnect()
        client.loop_stop()


def publish(client: mqtt.Client, topic: str, payload: str, retain: bool = False) -> None:
    result = client.publish(topic, payload, qos=1, retain=retain)
    result.wait_for_publish(timeout=3)
    assert result.is_published()


def channel_value(connection: socket.socket, channel: int, offline: bool) -> bytes:
    while True:
        _, payload = receive(connection, 103)
        number, offline_flag, _, value = struct.unpack("<BBI8s", payload)
        if number == channel:
            assert offline_flag == int(offline), (number, offline_flag, value.hex())
            return value


def assert_no_commands(messages: queue.Queue[mqtt.MQTTMessage]) -> None:
    try:
        message = messages.get(timeout=0.25)
    except queue.Empty:
        return
    raise AssertionError(f"Nieoczekiwane polecenie MQTT: {message.payload!r}")


def assert_no_value(connection: socket.socket) -> None:
    connection.settimeout(0.4)
    try:
        _, payload = receive(connection, 103)
    except TimeoutError:
        pass
    else:
        raise AssertionError(f"Stan zmienił się przed potwierdzeniem: {payload.hex()}")
    finally:
        connection.settimeout(10)


def check_config(connection: socket.socket, number: int, thermometer: int) -> None:
    send(connection, 50, 682, struct.pack("<BiBH", number, 422, 0, 0))
    send(connection, 55, 682, struct.pack("<BiBH", number, 422, 2, 0))
    send(connection, 51, 683, bytes([number]))
    configs = {}
    for i in range(2):
        _, payload = receive(connection, 681)
        received, function, config_type, size = struct.unpack_from("<BiBH", payload)
        assert (received, function) == (number, 422)
        assert len(payload) == size + 8
        configs[config_type] = payload
        send(connection, 60 + i, 691, bytes([1, config_type, number]))
    assert set(configs) == {0, 2}
    schedule = configs[2][8:]
    assert len(schedule) == 356 and schedule[20:] == bytes(336)
    assert [mode for mode, _, _ in struct.iter_unpack("<Bhh", schedule[:20])] == [2, 3, 4, 2]
    send(connection, 62, 682, configs[2])
    config = configs[0][8:]
    assert struct.unpack_from("<iii", config) == (thermometer, number, number)
    assert struct.unpack_from("<I", config, len(config) - 52)[0] == 0x30C00
    assert struct.unpack_from("<hh", config, len(config) - 48 + 20) == (1600, 3000)
    assert struct.unpack_from("<hh", config, len(config) - 48 + 32) == (0, 1400)
    # SUPLA Server odtwarza nieużywane odwołania z JSON null jako numer
    # własny, również gdy odpowiednia flaga IsSet wynosi 0.
    echo = bytearray(configs[0])
    links = len(echo) - 52 - 48 + 8
    for offset in range(links, links + 12, 4):
        assert echo[offset] == 0
        echo[offset + 1] = number
    send(connection, 53, 682, bytes(echo))
    # Inne wersje serwera mogą zerować również pola zarezerwowane.
    echo[-53] = 1
    send(connection, 54, 682, bytes(echo))
    connection.settimeout(0.7)
    try:
        receive(connection, 681)
    except TimeoutError:
        pass
    else:
        raise AssertionError("Termostat zapętlił wymianę konfiguracji po odpowiedzi serwera")
    finally:
        connection.settimeout(10)


def weekly_config(connection: socket.socket, quarter_pair: int, *, invalid=False, heat=2100) -> None:
    data = struct.pack("<BhhBhh", 2, heat, 0, 3, 0, 2350) + bytes(10) + bytes([quarter_pair]) * 336
    send(connection, 71, 682, struct.pack("<BiBH", 1, 422, 2, len(data)) + data)
    _, payload = receive(connection, 692)
    assert tuple(payload) == (2 if invalid else 1, 2, 1), payload


def exercise(
    connection: socket.socket,
    client: mqtt.Client,
    messages: queue.Queue[mqtt.MQTTMessage],
    subscribed: threading.Event,
) -> None:
    _, registration = receive(connection, 76)
    header = 256 + 16 + 16 + 201 + 21 + 65 + 9
    channel = struct.Struct("<BiiiQBI8sBB")
    channels = {
        fields[0]: (fields[1], fields[2], fields[3], fields[4], fields[5])
        for fields in channel.iter_unpack(registration[header:])
    }
    assert set(channels) == {0, 1, 2}
    assert channels[0][0] == 3034
    for number in (1, 2):
        kind, functions, default, flags, offline = channels[number]
        assert (kind, functions, default, offline) == (6100, 0x40000, 422, 1)
        assert flags & 0x10000000 and not flags & 0x01000000  # Program tygodniowy bez timera.
        assert flags & 0x08000000  # Konfiguracja zgłaszana do SUPLA.
    assert channels[0][-1] == 1
    send(connection, 1, 71, struct.pack("<iBBBH", 3, 60, 27, 1, 0))
    check_config(connection, 1, 0)
    check_config(connection, 2, 2)

    command_id = 100

    def command(
        mode: int, expected: str | None, *, heat: int = 0, cool: int = 0,
        flags: int = 0, duration: int = 0, number: int = 1,
    ) -> None:
        nonlocal command_id
        command_id += 1
        data = struct.pack("<iBI", command_id, number, duration)
        send(connection, command_id, 110, data + VALUE.pack(0, mode, heat, cool, flags))
        _, result = receive(connection, 120)
        assert struct.unpack("<BiB", result) == (number, command_id, expected is not None)
        if expected is not None:
            message = messages.get(timeout=3)
            assert message.payload.decode() == expected
            assert message.topic == (COMMAND if number == 1 else OTHER_COMMAND)
            assert not message.retain and message.qos == 0
        else:
            assert_no_commands(messages)

    def state(text: str, mode: int, heat: int, cool: int, flags: int) -> None:
        publish(client, THERMOSTAT, f"1 {text}")
        actual = VALUE.unpack(channel_value(connection, 1, False))
        assert actual == (mode != 1, mode, heat, cool, flags), actual

    command(1, None)  # Stan retain sprzed uruchomienia został pominięty.
    publish(client, OTHER_STATE, "1 COOL 2300")
    assert VALUE.unpack(channel_value(connection, 2, False)) == (1, 3, 0, 2300, COOL)
    command(1, "OFF", number=2)
    state("OFF 2200", 1, 2200, 2200, HEAT | COOL)
    publish(client, THERMOMETER, "1 2250")
    assert struct.unpack("<d", channel_value(connection, 0, False))[0] == 22.5
    publish(client, THERMOMETER, "-1")
    channel_value(connection, 0, True)
    for raw, expected in ((-5000, -50.0), (8000, 80.0)):
        publish(client, THERMOMETER, f"1 {raw}")
        assert struct.unpack("<d", channel_value(connection, 0, False))[0] == expected
    publish(client, THERMOMETER, "1 8001")
    channel_value(connection, 0, True)
    publish(client, THERMOMETER, "1 2250")
    assert struct.unpack("<d", channel_value(connection, 0, False))[0] == 22.5
    channel_value(connection, 0, True)  # Brak następnej próbki przed wygaśnięciem.

    command(0, None, cool=2350, flags=COOL)
    command(0, None, cool=2300, flags=HEAT | COOL)
    command(0, None, heat=2100, flags=HEAT | COOL)
    command(8, "ON")
    assert_no_value(connection)
    state("COOL 2350", 3, 0, 2350, COOL)
    command(0, "TEMP 2450", cool=2360, flags=COOL)
    command(0, "TEMP 2250", cool=2340, flags=COOL)
    state("COOL 2950", 3, 0, 2950, COOL)
    command(3, "COOL 3000", cool=2960, flags=COOL)
    state("HEAT 1650", 2, 1650, 0, HEAT)
    command(0, "TEMP 1600", heat=1640, flags=HEAT)
    state("COOL 2350", 3, 0, 2350, COOL)
    command(3, None, cool=3100, flags=COOL)
    command(3, "COOL")
    command(3, None, cool=2400, flags=COOL, duration=10)
    command(2, "HEAT 2100", heat=2100, flags=HEAT)
    assert_no_value(connection)
    state("HEAT 2100", 2, 2100, 0, HEAT)
    command(0, "TEMP 2200", heat=2110, flags=HEAT)
    command(0, "TEMP 2000", heat=2090, flags=HEAT)
    command(0, "TEMP 2150", heat=2150, flags=HEAT)
    command(10, "HEAT 2100")
    command(0, None, flags=HEAT | COOL)
    command(0, None, cool=3100, flags=HEAT | COOL)
    command(0, None, heat=100, cool=2400, flags=HEAT | COOL)
    command(0, None, cool=2350, flags=COOL)
    command(0, "TEMP 2200", heat=2200, cool=2500, flags=HEAT | COOL)
    command(0, "COOL 2350", cool=2350, flags=HEAT | COOL)
    assert_no_value(connection)
    state("COOL 2350", 3, 0, 2350, COOL)
    command(0, "TEMP 2450", cool=2450, flags=HEAT | COOL)
    command(0, "HEAT 2200", heat=2200, flags=HEAT | COOL)
    state("HEAT 2200", 2, 2200, 0, HEAT)
    command(1, "OFF")
    state("OFF 2200", 1, 2200, 2200, HEAT | COOL)
    command(10, "HEAT 2200")
    state("HEAT 2200", 2, 2200, 0, HEAT)
    command(4, "AUTO 2250", heat=2100, cool=2400, flags=HEAT | COOL)
    state("AUTO 2250", 4, 2250, 2250, HEAT | COOL)
    command(0, "TEMP 2350", heat=2250, cool=2260, flags=HEAT | COOL)
    command(4, "AUTO 2150", heat=2240, cool=2240, flags=HEAT | COOL)
    command(4, "AUTO 2300", heat=2300, flags=HEAT)
    # Sam zapis nie uruchamia programu. Niedozwolone kwadranse/temperatury
    # nie mogą nadpisać ostatniego poprawnego planu.
    weekly_config(connection, 0x22)
    weekly_config(connection, 0x25, invalid=True)
    weekly_config(connection, 0x31, invalid=True)
    weekly_config(connection, 0x11, invalid=True, heat=0)
    assert_no_commands(messages)
    command(9, "COOL 2350")
    # Włączono program. Przed potwierdzeniem z AC zmienia się tylko flaga.
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 4, 2250, 2250, HEAT | COOL | WEEKLY)
    state("COOL 2350", 3, 0, 2350, COOL | WEEKLY)
    weekly_config(connection, 0x22)
    weekly_config(connection, 0x11)
    assert messages.get(timeout=3).payload == b"HEAT 2100"
    state("HEAT 2100", 2, 2100, 0, HEAT | WEEKLY)
    time.sleep(1.2)
    assert_no_commands(messages)
    command(10, "AUTO 2250")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 2, 2100, 0, HEAT)
    state("AUTO 2250", 4, 2250, 2250, HEAT | COOL)
    weekly_config(connection, 0x00)
    assert_no_commands(messages)
    command(9, "OFF")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 4, 2250, 2250, HEAT | COOL | WEEKLY)
    state("OFF 2250", 1, 2250, 2250, HEAT | COOL | WEEKLY)
    command(6, "FAN")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (0, 1, 2250, 2250, HEAT | COOL)
    state("FAN 2200", 6, 0, 0, FAN)
    command(0, None, heat=2250, flags=HEAT)
    command(7, "DRY")
    state("DRY 2200", 7, 0, 0, 0)
    command(1, "OFF")
    state("OFF 2200", 1, 2200, 2200, HEAT | COOL)
    state("HEAT 800", 2, 800, 0, HEAT)
    state("AUTO 3500", 4, 3500, 3500, HEAT | COOL)
    state("COOL 3150", 3, 0, 3150, COOL)
    command(3, None, cool=3150, flags=COOL)
    command(1, "OFF")
    state("OFF 3150", 1, 3150, 3150, HEAT | COOL)
    command(8, "ON")
    state("COOL 2333", 3, 0, 2333, COOL)
    command(0, "TEMP 2350", cool=2340, flags=COOL)
    publish(client, THERMOSTAT, "1 COOL 3501")
    channel_value(connection, 1, True)
    command(8, None)
    state("OFF 2200", 1, 2200, 2200, HEAT | COOL)
    publish(client, THERMOSTAT, "1 AUTO 2250 trailing")
    channel_value(connection, 1, True)
    command(8, None)
    state("HEAT 2100", 2, 2100, 0, HEAT)
    publish(client, THERMOSTAT, "-1")
    channel_value(connection, 1, True)
    command(8, None)
    state("COOL 2350", 3, 0, 2350, COOL)

    subscribed.clear()
    Path("/test/stop-broker").touch()
    channel_value(connection, 1, True)
    command(1, None)
    Path("/test/start-broker").touch()
    assert subscribed.wait(8), "Testowy klient MQTT nie połączył się ponownie"
    # Biblioteka MQTT-C ponawia połączenie najwcześniej po 5 s; odczekaj,
    # by sprawdzić, czy wróciło stare wskazanie sprzed zerwania.
    time.sleep(5)
    command(1, None)
    assert_no_commands(messages)
    state("COOL 2350", 3, 0, 2350, COOL)
    command(1, "OFF")

    subscribed.clear()
    client.subscribe([(COMMAND, 0), (OTHER_COMMAND, 0)])
    assert subscribed.wait(3)
    assert_no_commands(messages)  # Przy odtworzeniu broker ustawia flagę retain.

    connection.settimeout(18)
    channel_value(connection, 1, True)  # Brak świeżego odczytu klimatyzatora.
    command(8, None)
    command(9, None)

    state("HEAT 2150", 2, 2150, 0, HEAT)
    weekly_config(connection, 0x22)
    command(9, "COOL 2350")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 2, 2150, 0, HEAT | WEEKLY)
    state("COOL 2350", 3, 0, 2350, COOL | WEEKLY)
    time.sleep(1.3)  # SDK utrwala konfigurację z opóźnieniem.
    assert_no_commands(messages)
    Path("/test/restart-device").touch()


def after_restart(connection: socket.socket, client: mqtt.Client, messages: queue.Queue) -> None:
    receive(connection, 76)
    send(connection, 1, 71, struct.pack("<iBBBH", 3, 60, 27, 1, 0))
    # Nawet aktywny program czeka na aktualny odczyt. Nie uzupełniamy go z serwera.
    time.sleep(1.2)
    assert_no_commands(messages)
    publish(client, THERMOSTAT, "1 OFF 2200")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (0, 1, 2200, 2200, HEAT | COOL | WEEKLY)
    message = messages.get(timeout=3)
    assert message.topic == COMMAND and message.payload == b"COOL 2350"
    publish(client, THERMOSTAT, "1 COOL 2350")
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 3, 0, 2350, COOL | WEEKLY)
    # Powrót do ręcznej nastawy sprzed włączenia programu.
    send(connection, 101, 110, struct.pack("<iBI", 101, 1, 0) + VALUE.pack(0, 10, 0, 0, 0))
    _, result = receive(connection, 120)
    assert struct.unpack("<BiB", result) == (1, 101, 1)
    assert messages.get(timeout=3).payload == b"HEAT 2150"
    assert VALUE.unpack(channel_value(connection, 1, False)) == (1, 3, 0, 2350, COOL)
    assert_no_commands(messages)


def run_fixture() -> None:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/test/cert.pem", "/test/key.pem")
    with socket.create_server(("127.0.0.1", 2016)) as server, mqtt_peer() as peer:
        client, _, _ = peer
        publish(client, THERMOSTAT, "1 HEAT 2600", retain=True)
        publish(client, THERMOMETER, "1 1900", retain=True)
        server.settimeout(15)
        Path("/test/fixture-ready").touch()
        with tls.wrap_socket(server.accept()[0], server_side=True) as connection:
            connection.settimeout(10)
            exercise(connection, *peer)
        with tls.wrap_socket(server.accept()[0], server_side=True) as connection:
            connection.settimeout(10)
            after_restart(connection, client, peer[1])


def wait_marker(path: Path, process: subprocess.Popen, timeout: int) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        if process.poll() is not None:
            raise RuntimeError(f"Atrapa zakończyła pracę przed {path.name}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Brak znacznika {path.name}")
        time.sleep(0.05)


def run_in_docker(image: str) -> None:
    with tempfile.TemporaryDirectory(prefix="m2s-midea-test-") as directory:
        work = Path(directory)
        work.chmod(0o755)
        (work / "state").mkdir(mode=0o777)
        (work / "state").chmod(0o777)
        (work / "config.yaml").write_text(CONFIG + CHANNELS, encoding="utf-8")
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
                ["docker", "exec", fixture, "python", "/tests/test_midea_ac.py", "--fixture"]
            )
            try:
                wait_marker(work / "fixture-ready", server, 12)
                device_args = (
                    "--network", f"container:{fixture}",
                    "--entrypoint", "supla-device-linux",
                    "-v", f"{work}:/test",
                    "-e", "M2S_SUPLA_CONFIG=/test/config.yaml",
                    image, "-c", "/test/config.yaml",
                )
                with container(*device_args):
                    wait_marker(work / "stop-broker", server, 60)
                    docker("stop", "-t", "1", broker)
                    wait_marker(work / "start-broker", server, 13)
                    docker("start", broker)
                    wait_marker(work / "restart-device", server, 45)
                with container(*device_args):
                    assert server.wait(timeout=24) == 0, "Test Midea przez SRPC po restarcie nieudany"
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", default="m2s-supla-midea:test")
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture:
        run_fixture()
    else:
        run_in_docker(args.image)
        print("Termostat i termometr Midea przez MQTT / SRPC OK")


if __name__ == "__main__":
    main()

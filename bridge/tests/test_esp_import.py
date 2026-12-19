# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Import kopii bramki ESP (.m2s): odczyt pliku, odwzorowanie rekordów, plan i zapis „wszystko albo nic”."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

import esp_backup_builder as eb
from m2s_bridge import cli, esp_import, notify, remotes, rules
from m2s_bridge.config import load_config, parse_config
from m2s_bridge.supla_config import check_lock, lock_entries, write_supla_config

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def plan_of(builder: eb.BackupBuilder, **kwargs) -> esp_import.ImportPlan:
    return esp_import.build_plan(builder.build(), now=NOW, **kwargs)


def file_json(plan: esp_import.ImportPlan, path: str):
    f = plan.file(path)
    assert f is not None, path
    return json.loads(f.content)


# ---- plik ------------------------------------------------------------------------------------------------------------------


def test_parse_minimal_backup():
    backup = esp_import.parse_backup(eb.minimal().build())
    assert backup.firmware == "v0.1.38"
    assert backup.kind == 0
    assert backup.blob("supla", "guid") == bytes(range(0xA0, 0xB0))
    assert backup.text("supla", "suplaserver") == "svr1.example.org"


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: b"XXXXXXXX" + d[8:], "sygnatura"),
        (lambda d: d[:-1] + bytes([d[-1] ^ 1]), "suma kontrolna"),
        (lambda d: d[:200], "suma kontrolna"),
        (lambda d: d[:50], "za krótki"),
        (lambda d: d[:8] + struct.pack("<I", 2) + d[12:], "format"),
        (lambda d: d + b"\x00" * (300 * 1024), "za duży"),
    ],
)
def test_corrupted_files_are_refused(mutate, message):
    plan = esp_import.build_plan(mutate(eb.minimal().build()))
    assert not plan.ok
    assert message in plan.problems[0]
    assert plan.files == []


def _rehash(body: bytes) -> bytes:
    return body + hashlib.sha256(body).digest()


def test_structure_errors_with_valid_hash():
    data = eb.minimal().build()[:-32]
    # dane za znacznikiem końca
    with pytest.raises(esp_import.EspImportError, match="za znacznikiem"):
        esp_import.parse_backup(_rehash(data + b"\x01"))
    # liczba o złej długości
    bad = bytearray(64)
    bad[:8] = b"M2SBAK1\x00"
    struct.pack_into("<I", bad, 8, 1)
    entry = bytes([3]) + b"m2s" + bytes([3]) + b"key" + bytes([0x04]) + struct.pack("<I", 2) + b"\x00\x00"
    with pytest.raises(esp_import.EspImportError, match="typ albo zła długość"):
        esp_import.parse_backup(_rehash(bytes(bad) + entry + b"\x00"))
    # brak wpisów
    with pytest.raises(esp_import.EspImportError, match="żadnych wpisów"):
        esp_import.parse_backup(_rehash(bytes(bad) + b"\x00"))
    # brak znacznika końca
    with pytest.raises(esp_import.EspImportError, match="znacznika końca"):
        valid = bytes([3]) + b"m2s" + bytes([3]) + b"key" + bytes([0x42]) + struct.pack("<I", 2) + b"ab"
        esp_import.parse_backup(_rehash(bytes(bad) + valid))


def test_tlv_decoder_limits():
    """L3: głębokie zagnieżdżenie, ucięte liczby i długości dają TlvError, nie RecursionError ani struct.error."""
    for raw in (b"\x15" * 5000, b"\x0a\x00", b"\x0b\x00\x00", b"\x0d\x01", b"\x11", b"\x15"):
        with pytest.raises(esp_import.TlvError):
            esp_import.decode_tlv(raw)
    many = b"\x16" + b"\x14" * (esp_import.TLV_MAX_ITEMS + 1) + b"\x18"
    with pytest.raises(esp_import.TlvError, match="za dużo"):
        esp_import.decode_tlv(many)
    assert esp_import.decode_tlv(b"\x15\x15\x18\x18") == [(None, [])]


@pytest.mark.parametrize("key, value", [
    ("f/1/r", b"\x0a\x00"),            # ucięta liczba float w certyfikacie głównym
    ("f/1/m", b"\x15" * 5000),          # zagnieżdżenie TLV bez końca
    ("f/1/n", b"\x15" * 5000),
    ("f/1/k/0", b"\x0b\x00"),
    ("f/1/n", b"\x15\x36\x06" + b"\x0d\xff" + b"\x18\x18"),
])
def test_corrupt_matter_entries_give_plan_problem(key, value):
    """Kopia z poprawną sumą kontrolną, ale niespójnymi danymi fabric: problem planu, nie wyjątek."""
    builder = eb.full()
    builder.blob("CHIP_KVS", key, value)
    plan = plan_of(builder)
    assert not plan.ok and plan.problems and plan.files == []


def test_fuzz_truncations_and_bit_flips_only_give_import_problems():
    """Ucięcia, przekłamane bity i bajty (z przeliczoną sumą SHA-256, żeby dotrzeć za kontrolę pliku) dają
    plan z problemami albo poprawny plan - nigdy wyjątek."""
    import random

    body = eb.full().build()[:-32]
    rng = random.Random(20261217)
    for i in range(600):
        data = bytearray(body)
        if i % 3 == 0:
            data = data[:rng.randrange(1, len(data))]
        elif i % 3 == 1:
            for _ in range(rng.randrange(1, 6)):
                pos = rng.randrange(len(data))
                data[pos] ^= 1 << rng.randrange(8)
        else:
            data[rng.randrange(esp_import.HEADER, len(data))] = rng.randrange(256)
        plan = esp_import.build_plan(_rehash(bytes(data)), now=NOW, include_wifi=True)
        assert isinstance(plan, esp_import.ImportPlan)
        assert plan.ok or plan.problems


def test_newer_firmware_is_refused_dev_build_is_noted():
    plan = plan_of(eb.minimal(firmware="v0.1.39"))
    assert not plan.ok and "nowszego" in plan.problems[0]
    assert not plan_of(eb.minimal(firmware="0.2.0")).ok
    assert plan_of(eb.minimal(firmware="v0.1.30")).ok
    dev = plan_of(eb.minimal(firmware="a1b2c3-dirty"))
    assert dev.ok and any("rozwojowa" in n for n in dev.notes)
    assert esp_import.version_tuple("v0.1.38-3-gabc") == (0, 1, 38)


def test_reset_file_kind_is_accepted_with_note():
    plan = plan_of(eb.minimal(kind=1))
    assert plan.ok and any("fabrycznych" in n for n in plan.notes)


# ---- Matter, Thread ---------------------------------------------------------------------------------------------------------


def test_kvs_key_hashing():
    # Klucze od 16 znaków: 15 znaków hex SHA-1 (KeyValueStoreManagerImpl.cpp na ESP32), krótsze bez zmian.
    assert esp_import.kvs_key("f/1/n") == "f/1/n"
    assert esp_import.kvs_key("x" * 15) == "x" * 15
    assert esp_import.kvs_key("ExampleOpCredsCAKey0") == hashlib.sha1(b"ExampleOpCredsCAKey0").hexdigest()[:15]
    assert len(esp_import.kvs_key("x" * 16)) == 15


def test_compressed_fabric_id_spec_vector():
    # Wektor ze specyfikacji Matter (4.3.2.2); ten sam wynik daje GlobalFabricId.compute z matter.js w obrazie matterjs-server.
    key = bytes.fromhex(
        "044a9f42b1ca4840d37292bbc7f6a7e11e22200c976fc900dbc98a7a383a641cb8"
        "254a2e56d4e295a847943b4e3897c4a773e930277b4d9fbede8a052686bfacfa"
    )
    assert esp_import.compressed_fabric_id(key, 0x2906C908D115D362) == 0x87E1B004E235A130


def test_tlv_decoder_reads_certificate_subject():
    noc = eb.matter_cert([eb.tlv_uint(17, 0x1234567890), eb.tlv_uint(21, 7)], b"\x04" + b"\x01" * 64)
    assert esp_import.cert_subject(noc) == {17: 0x1234567890, 21: 7}
    assert esp_import.cert_public_key(noc) == b"\x04" + b"\x01" * 64
    with pytest.raises(esp_import.TlvError):
        esp_import.decode_tlv(noc[:-3])


def test_matter_identity_and_chip_json():
    plan = plan_of(eb.minimal())
    assert plan.ok, plan.problems
    chip = file_json(plan, "data/matter/chip.json")["sdk-config"]
    # Pełne nazwy kluczy odtworzone ze skrótów, wpisy fabric bez zmian, sesja pominięta.
    assert set(chip) == {"ExampleOpCredsCAKey0", "ExampleOpCredsICAKey0", "ExampleCARootCert0", "ExampleCAIntermediateCert0",
                         "f/1/r", "f/1/n", "f/1/i", "f/1/m", "f/1/k/0", "g/fidx"}
    assert base64.b64decode(chip["ExampleOpCredsCAKey0"]) == eb.ROOT_PUB + eb.ROOT_PRIV
    assert plan.env["MATTER_VENDOR_ID"] == "4891" and plan.env["MATTER_FABRIC_ID"] == "1"
    cfid = esp_import.compressed_fabric_id(eb.ROOT_PUB, 1)
    nodes = file_json(plan, f"data/matter/{cfid}.json")
    assert nodes["last_node_id"] == 10
    node = nodes["nodes"]["10"]
    assert node["node_id"] == 10 and node["available"] is False
    assert node["attributes"] == {"0/40/1": "Test Vendor", "0/40/2": 0xFFF1, "0/40/3": "Test Plug", "0/40/4": 0x8000,
                                  "0/40/10": "1.0"}
    assert plan.file("data/matter/chip.json").mode == 0o600


def test_other_vendor_and_fabric_go_to_env():
    b = eb.minimal()
    for key, value in eb.matter_kvs(vendor_id=0xFFF1, fabric_id=5, fabric_index=2).items():
        b.blob("CHIP_KVS", key, value)
    for key in ("f/1/r", "f/1/n", "f/1/i", "f/1/m", "f/1/k/0"):
        b.remove("CHIP_KVS", key)
    plan = plan_of(b)
    assert plan.ok, plan.problems
    assert plan.env["MATTER_VENDOR_ID"] == str(0xFFF1) and plan.env["MATTER_FABRIC_ID"] == "5"
    assert "f/2/n" in file_json(plan, "data/matter/chip.json")["sdk-config"]


@pytest.mark.parametrize("missing", ["f/1/n", "f/1/m", "f/1/k/0"])
def test_missing_fabric_parts_refuse(missing):
    plan = plan_of(eb.minimal().remove("CHIP_KVS", missing))
    assert not plan.ok and any(missing in p for p in plan.problems)


def test_missing_ca_or_wrong_root_refuses():
    plan = plan_of(eb.minimal().remove("CHIP_KVS", eb.kvs_key("ExampleOpCredsCAKey0")))
    assert not plan.ok and any("CA" in p for p in plan.problems)
    b = eb.minimal().blob("CHIP_KVS", eb.kvs_key("ExampleOpCredsCAKey0"), b"\x04" + b"\x77" * 64 + b"\x11" * 32)
    assert not plan_of(b).ok


def test_dataset_extraction():
    plan = plan_of(eb.minimal())
    assert plan.file("data/otbr/dataset-active.txt").content.decode().strip() == eb.thread_dataset().hex()
    assert plan.file("data/otbr/dataset-active.txt").owner is None
    text = plan.text()
    assert "„Test-Siec”, kanał 15, PAN ID 0x1234" in text
    assert "5a5a5a5a" not in text  # klucz sieci nie trafia do podsumowania
    ds = esp_import.parse_dataset(eb.thread_dataset())
    assert (ds.name, ds.channel, ds.pan_id) == ("Test-Siec", 15, 0x1234)


def test_dataset_without_network_key_is_refused():
    raw = b"".join(bytes([t, len(v)]) + v for t, v in ((14, b"\x00" * 8), (0, b"\x00\x00\x0f"), (1, b"\x12\x34"),
                                                         (2, b"\x11" * 8), (3, b"x"), (7, b"\xfd" + b"\x00" * 7)))
    plan = plan_of(eb.minimal().blob("openthread", "OT0100", raw))
    assert not plan.ok and any("klucz sieci" in p for p in plan.problems)
    assert not plan_of(eb.minimal().remove("openthread", "OT0100")).ok


# ---- SUPLA ------------------------------------------------------------------------------------------------------------------


def test_supla_identity_and_account():
    plan = plan_of(eb.minimal())
    guid_file = plan.file("data/supla/guid_auth.yaml")
    assert guid_file.mode == 0o600 and guid_file.secret
    data = yaml.safe_load(guid_file.content)
    assert data == {"guid": bytes(range(0xA0, 0xB0)).hex().upper(), "authkey": bytes(range(0xC0, 0xD0)).hex().upper()}
    assert file_json(plan, "config/supla/account.json") == {"server": "svr1.example.org", "mail": "test@example.org"}
    text = plan.text()
    assert "t***@example.org" in text and "test@example.org" not in text
    assert data["guid"] not in text and data["authkey"] not in text


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda b: b.remove("supla", "guid"), "GUID"),
        (lambda b: b.blob("supla", "authkey", b"\x00" * 16), "puste"),
        (lambda b: b.text("supla", "suplaserver", "https://x"), "serwera"),
        (lambda b: b.remove("supla", "email"), "e-mail"),
        (lambda b: b.remove("m2s", "devs"), "kanałów"),
        (lambda b: b.blob("m2s", "devs", eb.entry(10, 1, 20)), "nieznany rodzaj"),
        (lambda b: b.blob("m2s", "devs", b"\x00" * 15), "zła długość"),
    ],
)
def test_refusals(change, message):
    builder = eb.minimal()
    change(builder)
    plan = plan_of(builder)
    assert not plan.ok
    assert any(message in p for p in plan.problems), plan.problems
    assert plan.files == []


# ---- pełna kopia: odwzorowanie ---------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def full_plan() -> esp_import.ImportPlan:
    plan = plan_of(eb.full(), include_wifi=True)
    assert plan.ok, plan.problems
    return plan


def test_full_backup_channels(full_plan):
    config = parse_config(yaml.safe_load(full_plan.file("config/devices.yaml").content))
    devices = sorted(config.devices, key=lambda d: d.supla_channel)
    assert [d.supla_channel for d in devices] == list(range(21))
    assert [d.type for d in devices] == [
        "onoff", "meter", "light_cct", "light_rgb", "climate", "thermo", "co2", "pm25", "leak", "motion", "contact",
        "light_group", "light_rgb_group", "cover", "cover_relays", "virtual_switch", "virtual_dimmer", "virtual_cct",
        "virtual_rgb", "onoff", "virtual_switch",
    ]
    assert config.auto_add is False
    plug, meter = devices[0], devices[1]
    assert (plug.node_id, plug.endpoint, plug.caption) == (10, 1, "Pralka")
    assert meter.caption == "Pralka - licznik" and meter.measurements == ("voltage", "current", "power", "energy")
    assert devices[2].caption == "Salon" and devices[3].caption == "Matter 21 światło RGB"
    assert devices[11].members == ((22, 1), (23, 1)) and devices[11].caption == "Kuchnia"
    assert devices[12].members == ((24, 1),)
    assert devices[14].endpoint_down == 2
    assert devices[15].caption == "Przełącznik wirtualny 1"
    detached = devices[19]
    assert detached.detached and (detached.former_node_id, detached.former_endpoint) == (50, 1) and not detached.has_node
    assert devices[20].detached and devices[20].type == "virtual_switch"
    assert config.no_channel == ((25, 1),)
    names = [d.name for d in devices]
    assert len(set(names)) == len(names)
    assert "test_device_10_10" in names and "wirtualny_1" in names and "grupa_1" in names


def test_full_backup_supla_types_match_esp(full_plan):
    locked = file_json(full_plan, "config/supla/channels.lock.json")["channels"]
    expected = [esp_import.EXPECTED_SUPLA[k] for k in range(1, 20)] + ["CustomRelay", "CustomRelay"]
    assert [locked[str(i)]["type"] for i in range(21)] == expected
    supla = yaml.safe_load(full_plan.file("config/supla/supla-device.yaml").content)
    assert supla["supla"] == {"server": "svr1.example.org", "mail": "test@example.org", "proto": 28}
    assert len(supla["channels"]) == 21


def test_full_backup_nodes(full_plan):
    cfid = esp_import.compressed_fabric_id(eb.ROOT_PUB, 1)
    nodes = file_json(full_plan, f"data/matter/{cfid}.json")
    # Kanały (bez odłączonego węzła 50), członkowie grup, żarówka bez kanału, węzeł bez kanału i piloty; bez dostawcy OTA.
    assert sorted(int(n) for n in nodes["nodes"]) == [10, 20, 21, 22, 23, 24, 25, 30, 31, 32, 33, 34, 35, 40, 41, 60, 70, 71]
    assert nodes["last_node_id"] == 71
    assert all(n["attributes"] for n in nodes["nodes"].values())
    assert nodes["nodes"]["31"]["attributes"] == {"0/40/3": ""}
    assert full_plan.env["M2S_IMPORT_NODES"] == "18"
    assert any("80" in n and "dostawca" in n for n in full_plan.notes)
    assert any("50" in n for n in full_plan.notes)


def test_full_backup_states(full_plan):
    vs = file_json(full_plan, "config/virtual-state.json")["channels"]
    assert vs["wirtualny_1"] == {"on": True}
    assert vs["wirtualny_2"] == {"on": True, "brightness": 40}
    assert vs["wirtualny_3"] == {"on": True, "brightness": 70, "temperature": 30}
    assert vs["wirtualny_4"] == {"on": True, "brightness": 55, "temperature": 0, "mode": "color", "rgb": [10, 20, 30]}
    assert "wirtualny_5" not in vs
    assert full_plan.file("data/supla/m2s_relay_cover_14.txt").content == b"1 30000 32000 40\n"
    assert file_json(full_plan, "config/fingerprints.json") == {"nodes": {"10": "0123456789abcdef", "50": "fedcba9876543210"}}


def test_full_backup_remotes_rules_notify(full_plan):
    rem = file_json(full_plan, "config/remotes.json")
    parsed = [remotes.parse_remote(r) for r in rem["remotes"]]
    assert parsed[0].layout == "dual" and parsed[0].name == "Pilot salon"
    assert {k: (b.target, b.action) for k, b in parsed[0].bindings.items()} == {"I:short": (0, "toggle"), "O:short": (2, "brighter")}
    assert {k: (b.target, b.action) for k, b in parsed[1].bindings.items()} == {"1:right": (16, "brighter"), "3:hold": (17, "warmer")}
    data = file_json(full_plan, "config/rules.json")
    sensor = [rules.parse_sensor_rule(r) for r in data["rules"]]
    assert [(r.source, r.event, r.target, r.action, r.enabled) for r in sensor] == [
        (8, "on", 0, "off", True), (9, "on", 2, "on", True), (9, "off", 2, "off", False)]
    assert sensor[1].condition.as_dict() == {"channel": 15, "state": 1}
    assert sensor[1].window.as_dict() == {"from": 1320, "to": 360, "days": 0x1F}
    level = [rules.parse_level_rule(r) for r in data["level_rules"]]
    assert [(r.source, r.measure, r.direction, r.level, r.minutes, r.target, r.action) for r in level] == [
        (1, "power", "below", 5.0, 3, 0, "off"), (4, "temperature", "above", 25.5, 0, 15, "on")]
    assert level[1].window.as_dict() == {"from": 480, "to": 1200, "days": 0x7F}
    settings = notify.parse_settings(file_json(full_plan, "config/notify.json"))
    assert settings.events["offline"] and settings.events["battery"] and settings.events["update"]
    assert [(r.type, r.priority) for r in settings.rules] == [("sensor", 1), ("remote", 0), ("level", 0)]
    assert settings.rules[1].gesture == "O:short" and settings.rules[1].node_id == 70
    assert settings.rules[2].level == 2000.0 and settings.rules[2].minutes == 5
    pushover = full_plan.file("config/pushover.json")
    assert pushover.mode == 0o600 and json.loads(pushover.content) == {"token": "a" * 30, "user": "u" * 30, "device": "telefon"}
    assert any("awarii" in n for n in full_plan.notes)


def test_wifi_only_on_request(full_plan):
    assert json.loads(full_plan.file("config/wifi.json").content) == {"ssid": "TestNet", "password": "tajnehaslo123"}
    plan = plan_of(eb.full())
    assert plan.file("config/wifi.json") is None
    assert any("--with-wifi" in n for n in plan.notes)


def test_summary_has_no_secrets(full_plan):
    text = full_plan.text()
    for secret in ("a" * 30, "u" * 30, "tajnehaslo123", "5a5a5a5a", bytes(range(0xA0, 0xB0)).hex().upper(),
                   base64.b64encode(eb.ROOT_PRIV).decode()[:12]):
        assert secret not in text
    assert "Kanały SUPLA: 21" in text


def test_group_kind_mismatch_and_missing_group_refuse():
    b = eb.minimal().blob("m2s", "devs", eb.entry(0, 0, 12)).blob("m2s", "groups", eb.group(4, [(1, 1)]))
    assert any("rodzaj" in p for p in plan_of(b).problems)
    b = eb.minimal().blob("m2s", "devs", eb.entry(0, 3, 12))
    assert any("nie istnieje" in p for p in plan_of(b).problems)


def test_too_many_virtual_channels_refuse():
    b = eb.minimal().blob("m2s", "devs", b"".join(eb.entry(0, i, 16) for i in range(17)))
    assert any("wirtualnych" in p for p in plan_of(b).problems)


def test_rule_with_unknown_action_refuses_and_dead_rules_are_skipped():
    b = eb.full().blob("m2s", "rules", eb.sensor_rule(8, 1, 0, 42))
    assert any("akcja" in p for p in plan_of(b).problems)
    b = eb.full().blob("m2s", "rules", eb.sensor_rule(8, 1, 60, 1))
    plan = plan_of(b)
    assert plan.ok and plan.file("config/rules.json") is not None
    assert any("kanał 60 nie istnieje" in n for n in plan.notes)


def test_rule_loop_from_esp_is_imported_disabled():
    """L4: pętla reguł z kopii ESP nie blokuje importu - reguła zamykająca pętlę przychodzi wyłączona."""
    b = eb.full().blob("m2s", "rules", eb.sensor_rule(8, 1, 0, 2) + eb.sensor_rule(0, 1, 8, 1))
    plan = plan_of(b)
    assert plan.ok, plan.problems
    data = file_json(plan, "config/rules.json")
    assert [(r["source"], r["target"], r["enabled"]) for r in data["rules"]] == [(8, 0, True), (0, 8, False)]
    assert any("pętlę" in n for n in plan.notes)


def test_existing_devices_yaml_settings_are_kept_but_devices_refuse():
    fresh = "web:\n  host: 0.0.0.0\n  port: 8099\nupdate_check: false\n"
    plan = plan_of(eb.minimal(), existing_devices_yaml=fresh)
    config = parse_config(yaml.safe_load(plan.file("config/devices.yaml").content))
    assert config.web.host == "0.0.0.0" and config.update_check is False and config.auto_add is False
    used = "devices:\n- {name: a, node_id: 1, endpoint: 1, type: onoff, supla_channel: 0}\n"
    assert any("świeżej instalacji" in p for p in plan_of(eb.minimal(), existing_devices_yaml=used).problems)


# ---- zapis i odczyt przez łącznik -------------------------------------------------------------------------------------------


def test_round_trip_files_load_in_bridge(tmp_path, full_plan):
    esp_import.write_plan(full_plan, tmp_path)
    config = load_config(tmp_path / "config/devices.yaml")
    locked = json.loads((tmp_path / "config/supla/channels.lock.json").read_text())["channels"]
    check_lock(config, locked)
    assert lock_entries(config) == locked
    # Ponowne wygenerowanie przez łącznik daje ten sam plik supla-device (bez konfliktu blokady kanałów).
    out = tmp_path / "regen/supla-device.yaml"
    (tmp_path / "regen").mkdir()
    (tmp_path / "regen/channels.lock.json").write_text(json.dumps({"channels": locked}))
    write_supla_config(config, out, "svr1.example.org", "test@example.org")
    assert yaml.safe_load(out.read_text()) == yaml.safe_load((tmp_path / "config/supla/supla-device.yaml").read_text())
    assert remotes.RemoteStore(tmp_path / "config/remotes.json").load()[0]
    sensor_rules, level_rules = rules.RuleStore(tmp_path / "config/rules.json").load()
    assert len(sensor_rules) == 3 and len(level_rules) == 2
    assert notify.load_account(tmp_path / "config/pushover.json").configured
    assert (tmp_path / "data/supla/guid_auth.yaml").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "config/supla").stat().st_mode & 0o777 == 0o700
    assert not list(tmp_path.rglob("*.m2s-import"))


def test_write_refuses_existing_files_and_writes_nothing(tmp_path, full_plan):
    (tmp_path / "data/matter").mkdir(parents=True)
    (tmp_path / "data/matter/chip.json").write_text("{}")
    with pytest.raises(esp_import.EspImportError, match="chip.json"):
        esp_import.write_plan(full_plan, tmp_path)
    assert not (tmp_path / "config").exists()
    esp_import.write_plan(full_plan, tmp_path, replace=True)
    assert json.loads((tmp_path / "data/matter/chip.json").read_text())["sdk-config"]


def test_write_refuses_bad_plan(tmp_path):
    plan = plan_of(eb.minimal().remove("supla", "guid"))
    with pytest.raises(esp_import.EspImportError):
        esp_import.write_plan(plan, tmp_path)
    assert list(tmp_path.iterdir()) == []


# ---- wiersz poleceń ---------------------------------------------------------------------------------------------------------


def test_cli_dry_run_and_import(tmp_path, capsys):
    source = tmp_path / "kopia.m2s"
    source.write_bytes(eb.full().build())
    root = tmp_path / "m2s"
    root.mkdir()
    assert cli.main(["import-esp", str(source), "--output-root", str(root), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Kanały SUPLA: 21" in out and "a" * 30 not in out
    assert list(root.iterdir()) == []
    assert cli.main(["import-esp", str(source), "--output-root", str(root)]) == 0
    assert (root / "data/esp-import/import.env").read_text().startswith("MATTER_VENDOR_ID=4891\n")
    assert (root / "data/esp-import/summary.txt").exists()
    assert not (root / "config/wifi.json").exists()


def test_cli_refuses_controller_with_data(tmp_path, capsys):
    source = tmp_path / "kopia.m2s"
    source.write_bytes(eb.minimal().build())
    root = tmp_path / "m2s"
    (root / "data/matter/logs").mkdir(parents=True)
    assert cli.main(["import-esp", str(source), "--output-root", str(root)]) == 0  # sam katalog dziennika nie przeszkadza
    root2 = tmp_path / "m2s2"
    (root2 / "data/matter").mkdir(parents=True)
    (root2 / "data/matter/storage.json").write_text("{}")
    assert cli.main(["import-esp", str(source), "--output-root", str(root2)]) == 3
    assert "kontroler Matter ma już dane" in capsys.readouterr().err


def test_cli_refuses_bad_file(tmp_path, capsys):
    source = tmp_path / "kopia.m2s"
    source.write_bytes(b"nic")
    assert cli.main(["import-esp", str(source), "--output-root", str(tmp_path), "--dry-run"]) == 3
    assert "IMPORT NIEMOŻLIWY" in capsys.readouterr().out


def test_programming_errors_are_not_hidden_as_data_errors(monkeypatch, caplog):
    """Błąd w kodzie (AttributeError) nie jest zamieniany na „niespójne dane”; błąd danych zostawia ślad stosu."""
    def bug(*args, **kwargs):
        raise AttributeError("błąd programu")

    monkeypatch.setattr(esp_import, "_build_plan", bug)
    with pytest.raises(AttributeError):
        esp_import.build_plan(b"x")

    def data_error(*args, **kwargs):
        raise ValueError("sekret" + "-z-kopii")   # treść błędu z danych kopii

    monkeypatch.setattr(esp_import, "_build_plan", data_error)
    with caplog.at_level("WARNING"):
        plan = esp_import.build_plan(b"x")
    assert plan.problems and "niespójne dane" in plan.problems[0]
    assert "data_error" in caplog.text and "sekret-z-kopii" not in caplog.text


def test_network_only_keeps_fabric_thread_and_all_active_nodes(full_plan):
    plan = plan_of(eb.full(), network_only=True, existing_devices_yaml="update_check: false\n")
    assert plan.ok and plan.network_only
    assert not full_plan.network_only
    cfid = esp_import.compressed_fabric_id(eb.ROOT_PUB, 1)
    common = {"data/matter/chip.json", f"data/matter/{cfid}.json", "data/otbr/dataset-active.txt"}
    assert {f.path for f in plan.files} == common | {"config/devices.yaml", "data/esp-import/import.env"}
    for path in common:
        assert plan.file(path) == full_plan.file(path)
    config = parse_config(yaml.safe_load(plan.file("config/devices.yaml").content))
    assert not config.devices and not config.no_channel and not config.names
    assert not config.auto_add and not config.update_check
    assert plan.env["M2S_IMPORT_NETWORK_ONLY"] == "1"
    assert plan.env["M2S_IMPORT_CHANNELS"] == "0" and plan.env["M2S_IMPORT_NODES"] == "18"
    assert plan.stats["nodes_without_channel"] == plan.stats["nodes"] == 18
    assert plan.stats["network_only"] and not plan.stats["channels"] and not plan.stats["kinds"]
    for field in ("supla_mail", "supla_server", "groups", "rules", "remotes", "wifi", "pushover"):
        assert not plan.stats[field]
    for private in ("Pralka", "Pilot salon", "example.org", "TestNet", "tajnehaslo123"):
        assert private not in plan.text() and private not in repr(plan.stats)
        assert not any(private.encode() in f.content for f in plan.files)


def test_network_only_skips_unsupported_supla_config_and_unknown_channel_kind():
    b = eb.minimal()
    b.entries = [e for e in b.entries if e[0] != "supla"]
    b.blob("m2s", "devs", eb.entry(15, 1, 200) + eb.entry(16, 1, 200, flags=1))
    b.blob("m2s", "rules", b"broken")
    assert not plan_of(b).ok
    plan = plan_of(b, network_only=True)
    assert plan.ok, plan.problems
    cfid = esp_import.compressed_fabric_id(eb.ROOT_PUB, 1)
    assert set(file_json(plan, f"data/matter/{cfid}.json")["nodes"]) == {"15"}


def test_network_only_no_channels_and_remote_without_actions():
    b = eb.minimal(kind=1).remove("m2s", "devs")
    b.blob("m2s", "remotes", eb.remote(42, 1, [1, 2], {0: (2, 1)}, "Pilot"))
    plan = plan_of(b, network_only=True)
    assert plan.ok and any("fabrycznych" in n for n in plan.notes)
    cfid = esp_import.compressed_fabric_id(eb.ROOT_PUB, 1)
    assert set(file_json(plan, f"data/matter/{cfid}.json")["nodes"]) == {"42"}
    assert not plan.file("config/remotes.json")


def test_network_only_still_checks_backup_and_fresh_installation():
    used = "devices:\n- {name: a, node_id: 1, endpoint: 1, type: onoff, supla_channel: 0}\n"
    for plan in (
        plan_of(eb.minimal(), network_only=True, existing_devices_yaml=used),
        plan_of(eb.full(), network_only=True, include_wifi=True),
        plan_of(eb.minimal().remove("openthread", "OT0100"), network_only=True),
        plan_of(eb.minimal().remove("CHIP_KVS", "f/1/r"), network_only=True),
        plan_of(eb.full().remove("m2s", "groups"), network_only=True),
        plan_of(eb.minimal(firmware="v0.1.41"), network_only=True),
        esp_import.build_plan(b"broken", network_only=True),
    ):
        assert plan.network_only and not plan.ok and not plan.files


@pytest.mark.parametrize("version", ["v0.1.39", "0.1.40"])
def test_network_only_ignores_retired_supla_channels(version):
    backup = eb.minimal(firmware=version)
    backup.blob("m2s", "devs", eb.entry(12, 1, 0) + eb.entry(0, 1, 0, flags=3))
    backup.blob("m2s", "chret", bytes(24)).blob("m2s", "chst", bytes(40))
    plan = plan_of(backup, network_only=True)
    assert plan.ok and plan.stats["nodes"] == 1 and plan.stats["channels"] == 0
    full = plan_of(backup)
    assert not full.ok and not full.files and "Tylko sieć Thread" in full.problems[0]

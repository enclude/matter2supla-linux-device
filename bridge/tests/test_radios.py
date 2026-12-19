# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełka radiowe: przejęcie, przypięty certyfikat TLS, klient API, przełączanie radia Thread, trasa
IPv6, mapa - z atrapą pudełka (radio_fakes.py, prawdziwy serwer HTTPS z jednorazowym certyfikatem).
Nic z tego nie było sprawdzane z prawdziwym pudełkiem."""

import asyncio
import json
import logging
import os
import stat

import pytest

from m2s_bridge import host_net, logs, radios, thread_map
from conftest import PANEL_AUTH, PANEL_PASSWORD

from radio_fakes import (BOX_ID, OTHER_ID, FakeBox, FakeOtbr, TcpRelay, TlsRelay, dataset_hex, diagnostics_sample,
                         ota_image)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(radios, "BUSY_DELAY_SEC", 0.01)
    monkeypatch.setattr(radios, "ATTACH_POLL_SEC", 0.01)
    monkeypatch.setattr(radios, "OTA_POLL_SEC", 0.01)
    monkeypatch.setattr(radios, "ANTENNA_SETTLE_SEC", 0.01)
    monkeypatch.setattr(radios, "ANTENNA_POLL_SEC", 0.01)


@pytest.fixture
async def box():
    fake = FakeBox()
    await fake.start()
    yield fake
    await fake.stop()


def service(tmp_path, **kwargs):
    kwargs.setdefault("otbr_url", "")
    kwargs.setdefault("infra_if", "eth0")
    return radios.RadioService(radios.RadioStore(tmp_path / "radios.json"), discovery_factory=None, **kwargs)


async def adopted(tmp_path, box, **kwargs):
    svc = service(tmp_path, **kwargs)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await svc.adopt(BOX_ID)
    return svc


# --- dataset i rekordy mDNS ---

def test_parse_dataset():
    info = radios.parse_dataset(dataset_hex(channel=20, name="Dom", xp="00112233aabbccdd", pan=0xBEEF))
    assert (info.channel, info.pan_id, info.ext_panid, info.network_name, info.complete) == (
        20, 0xBEEF, "00112233aabbccdd", "Dom", True)
    assert not radios.parse_dataset(dataset_hex(complete=False)).complete
    assert "kanał 20" in radios.describe_dataset(info)
    for bad in ("xyz", "0e08", "0e", "00" * 300):
        with pytest.raises(radios.RadioError):
            radios.parse_dataset(bad)


def test_parse_box_record():
    rec = FakeBox().record(port=8080, net="Dom", xp="1122334455667788", ch="15")
    rec["addresses"] = ["fe80::1%eth0", "192.0.2.10"]
    advert = radios.parse_box_record(rec)
    assert advert.id == BOX_ID and advert.kind == "thread-br" and advert.api == 2 and advert.port == 8080
    assert advert.https
    assert advert.addresses[0] == "192.0.2.10"  # IPv4 najpierw
    assert advert.instance == "Matter2Supla Radio d4e5f6"
    assert (advert.network_name, advert.ext_panid, advert.channel) == ("Dom", "1122334455667788", 15)
    rec["properties"][b"id"] = b"nie-mac"
    assert radios.parse_box_record(rec) is None
    # bez TXT `port` i bez portu SRV: 443
    old = {"name": "x", "addresses": ["192.0.2.1"], "properties": {b"id": BOX_ID.encode(), b"api": b"1"}}
    advert = radios.parse_box_record(old)
    assert advert.port == 443 and not advert.https


def test_parse_meshcop_record():
    rec = {"name": "Apple TV._meshcop._udp.local.", "addresses": ["192.0.2.5"],
           "properties": {b"nn": b"MyHome", b"xp": bytes.fromhex("0011223344556677"), b"vn": b"Apple Inc.",
                          b"mn": b"AppleTV", b"tv": b"1.3.0"}}
    br = radios.parse_meshcop_record(rec)
    assert (br.instance, br.network_name, br.ext_panid, br.vendor) == ("Apple TV", "MyHome", "0011223344556677", "Apple Inc.")
    rec["properties"][b"xp"] = b"AABBCCDDEEFF0011"  # część implementacji wpisuje tekst
    assert radios.parse_meshcop_record(rec).ext_panid == "aabbccddeeff0011"


def test_meshcop_view_marks_same_network(tmp_path):
    svc = service(tmp_path)
    box = FakeBox()
    svc.on_record(radios.SERVICE_TYPE, box.record(port=80)["name"], box.record(port=80))
    svc.on_record(radios.MESHCOP_TYPE, "Nest._meshcop._udp.local.",
                  {"name": "Nest._meshcop._udp.local.", "properties": {b"nn": b"NEST-PAN", b"xp": bytes(8)}})
    view = svc.view()
    assert view["border_routers"][0]["name"] == "Nest" and not view["border_routers"][0]["same_network"]
    svc.on_record(radios.MESHCOP_TYPE, "Nest._meshcop._udp.local.", None)
    assert svc.view()["border_routers"] == []


def test_unsupported_kind_listed(tmp_path):
    svc = service(tmp_path)
    rec = FakeBox(box_id=OTHER_ID).record(port=80, kind="zigbee-coord")
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    item = svc.view()["boxes"][0]
    assert not item["supported"] and "nieobsługiwany w tej wersji" in item["notes"][0]


async def test_unsupported_kind_adopt_refused(tmp_path):
    svc = service(tmp_path)
    rec = FakeBox(box_id=OTHER_ID).record(port=80, kind="zigbee-coord")
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    with pytest.raises(radios.RadioError, match="nieobsługiwane w tej wersji"):
        await svc.adopt(OTHER_ID)
    rec = FakeBox().record(port=80, api="3")
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    with pytest.raises(radios.RadioError, match="nowsze API"):
        await svc.adopt(BOX_ID)


# --- przejęcie ---

async def test_adopt_and_token_never_leaks(tmp_path, box, caplog):
    caplog.set_level(logging.DEBUG)
    svc = await adopted(tmp_path, box)
    path = tmp_path / "radios.json"
    token = json.loads(path.read_text())["radios"][0]["token"]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert svc.store.radios[BOX_ID].confirmed and box.claimed_hash is not None
    assert token not in json.dumps(svc.view()) and token not in repr(svc.store.radios[BOX_ID])
    assert token not in caplog.text
    assert token not in logs.clean(f"token={token[:40]} {token}")
    # stan i przejęcie bez tokenu, potwierdzenie zapytaniem z tokenem po zapisaniu tokenu i odcisku
    assert box.requests == [("GET", "/api/status", None), ("POST", "/api/claim", None),
                            ("GET", "/api/claim", f"Bearer {token}")]
    assert svc.store.radios[BOX_ID].cert_sha256 == box.fingerprint
    assert json.loads(path.read_text())["radios"][0]["cert_sha256"] == box.fingerprint
    assert svc.view()["boxes"][0]["cert_sha256"] == radios.fingerprint_pretty(box.fingerprint)
    assert svc.view()["boxes"][0]["cert_pinned"]
    # ponowne przejęcie tego samego pudełka nie pyta o nowy token
    assert "już przejęte" in await svc.adopt(BOX_ID)
    # po restarcie łącznika pudełko jest znane po id
    again = service(tmp_path)
    assert again.store.radios[BOX_ID].token == token


async def test_adopt_already_claimed_explains_reset(tmp_path, box):
    other = await adopted(tmp_path / "a", box)
    assert other.store.radios
    svc = service(tmp_path / "b")
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    with pytest.raises(radios.RadioError, match="unclaim"):
        await svc.adopt(BOX_ID)
    assert not svc.store.radios


async def test_adopt_window_closed(tmp_path, box):
    box.window_open = False
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    with pytest.raises(radios.RadioError, match="zasilanie"):
        await svc.adopt(BOX_ID)


async def test_adopt_not_confirmed_forgets_token(tmp_path, box):
    box.confirm_fails = True
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    with pytest.raises(radios.RadioError, match="nie potwierdziło"):
        await svc.adopt(BOX_ID)
    assert BOX_ID not in svc.store.radios
    assert json.loads((tmp_path / "radios.json").read_text())["radios"] == []


async def test_token_rejected_and_reset_events(tmp_path, box):
    svc = await adopted(tmp_path, box)
    events = []
    svc.listeners.append(lambda event, info: events.append((event, info["id"])))
    box.unclaim()
    await svc.poll_once()
    assert svc.problems[BOX_ID] == "reset" and events == [("reset", BOX_ID)]
    assert svc.view()["boxes"][0]["problem"] == "reset"
    # ponowne przejęcie
    await svc.adopt(BOX_ID)
    assert BOX_ID not in svc.problems
    # inny właściciel: pudełko przejęte przez kogoś innego po resecie
    box.unclaim()
    box.claimed_hash = box._hash("f" * 64)
    await svc.poll_once()
    assert svc.problems[BOX_ID] == "token_rejected"


async def test_401_during_pending_claim_is_reset_not_rejection(tmp_path, box):
    """Pudełko zresetowane, ktoś je właśnie przejmuje (claim_pending): to nie stałe odrzucenie tokenu."""
    svc = await adopted(tmp_path, box)
    events = []
    svc.listeners.append(lambda event, info: events.append(event))
    box.unclaim()
    await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).claim()  # cudze przejęcie wstępne
    state = await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).claim_state()
    assert state["claimed"] is True and state["claim_pending"] is True
    assert await svc.check_token(BOX_ID) is False
    assert svc.problems[BOX_ID] == "reset" and events == ["reset"]
    # cudze przejęcie zatwierdzone: claim_pending znika i dopiero wtedy token jest odrzucony na stałe
    box.claimed_hash, box.pending = box.pending[0], None
    await svc.poll_once()
    assert svc.problems[BOX_ID] == "token_rejected" and events == ["reset", "token_rejected"]


async def test_401_with_legacy_firmware_without_claim_pending(tmp_path, box):
    svc = await adopted(tmp_path, box)
    box.legacy = True
    box.unclaim()
    await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).claim()
    assert "claim_pending" not in await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).claim_state()
    await svc.check_token(BOX_ID)
    assert svc.problems[BOX_ID] == "token_rejected"  # brak pola = false: zachowanie jak dotąd


async def test_diagnostics_401_during_pending_claim(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.store.thread_radio = BOX_ID
    box.unclaim()
    await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).claim()
    assert await svc.refresh_diagnostics(BOX_ID) is None
    assert svc.problems[BOX_ID] == "reset"
    box.unclaim()
    box.window_open = False
    await svc.refresh_diagnostics(BOX_ID)  # 403 unclaimed
    assert svc.problems[BOX_ID] == "reset"
    box.claimed_hash = box._hash("f" * 64)
    await svc.refresh_diagnostics(BOX_ID)
    assert svc.problems[BOX_ID] == "token_rejected"


async def test_status_busy_is_not_missing(tmp_path, box):
    svc = await adopted(tmp_path, box)
    events = []
    svc.listeners.append(lambda event, info: events.append(event))
    before = await svc.refresh_status(BOX_ID, now=svc._started_at + 1)
    assert before["claim_pending"] is False
    box.status_busy_left = 100
    assert await svc.refresh_status(BOX_ID, now=svc._started_at + 5000) is None
    assert BOX_ID not in svc.problems and events == []
    assert svc.status[BOX_ID] == before  # ostatni stan zostaje (busy nie znaczy „brak sieci”)
    assert "zajęte" in svc.status_error[BOX_ID]
    # zniknięte pudełko, które odpowiada busy, jest z powrotem w sieci
    svc.problems[BOX_ID] = "missing"
    await svc.refresh_status(BOX_ID, now=svc._started_at + 6000)
    assert BOX_ID not in svc.problems


async def test_fake_box_mirrors_firmware_http_contract(tmp_path, box):
    """Atrapa jak firmware: ścisłe pola form, limit treści, błędy serwera HTTP jako JSON - i polskie
    komunikaty łącznika dla nowych kodów."""
    import aiohttp

    svc = await adopted(tmp_path, box)
    client = svc.client(BOX_ID)
    for payload, code in (({"channel": "15"}, "invalid_channel"), ({"channel": 15.5}, "invalid_channel"),
                          ({"channel": 0}, "invalid_channel"), ({"channel": True}, "invalid_channel"),
                          ({"network_name": ""}, "invalid_network_name"), ({"network_name": 5}, "invalid_network_name"),
                          ({"network_name": "ż" * 9}, "invalid_network_name"), ({"replace": "yes"}, "invalid_replace"),
                          ([1], "invalid_json")):
        with pytest.raises(radios.BoxApiError) as err:
            await client.request("POST", "/api/thread/form", auth=True, payload=payload, retries=0)
        assert (err.value.code, err.value.status) == (code, 400), payload
        assert "pudełko zwróciło błąd" not in str(err.value)  # każdy kod ma polski komunikat
    assert "bajtów UTF-8" in radios.ERRORS["invalid_network_name"]
    tlvs = await client.request("POST", "/api/thread/form", auth=True,
                                payload={"network_name": "ż" * 8, "channel": None, "replace": False}, retries=0)
    assert radios.parse_dataset(tlvs["active_tlvs"]).network_name == "ż" * 8 and tlvs["role"] == "detached"
    with pytest.raises(radios.BoxApiError) as err:
        await client.request("POST", "/api/thread/form", auth=True, payload={"replace": False}, retries=0)
    assert err.value.code == "dataset_exists"
    with pytest.raises(radios.BoxApiError) as err:
        await client.request("PUT", "/api/thread/dataset", auth=True, payload={"active_tlvs": "00" * 600}, retries=0)
    assert (err.value.code, err.value.status) == ("body_too_large", 413) and str(err.value) == radios.ERRORS["body_too_large"]
    with pytest.raises(radios.BoxApiError) as err:
        await client.request("GET", "/api/thread/form", auth=True)
    assert (err.value.code, err.value.status) == ("method_not_allowed", 405)
    assert str(err.value) == radios.ERRORS["method_not_allowed"]
    with pytest.raises(radios.BoxApiError) as err:
        await client.request("GET", "/api/nie-ma")
    assert (err.value.code, err.value.status) == ("not_found", 404)
    async with aiohttp.ClientSession() as session:
        async with session.get(f"https://127.0.0.1:{box.port}/api/thread/form", ssl=False) as response:
            assert response.content_type == "application/json"
    # nazwa za długa w bajtach (9 x „ż” = 18 B) odrzucona już w łączniku, przed zapytaniem
    box.dataset = None
    svc.set_controller_dataset = Controller()
    with pytest.raises(radios.RadioError, match="bajtów"):
        await svc.prepare_thread(BOX_ID, "new", network_name="ż" * 9, force=True)


async def test_missing_box_event_and_back(tmp_path, box):
    svc = await adopted(tmp_path, box)
    events = []
    svc.listeners.append(lambda event, info: events.append(event))
    port = box.port
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], None)   # wyłączone: znika też z mDNS
    await box.stop()
    await svc.refresh_status(BOX_ID, now=svc._started_at + 10)
    assert BOX_ID not in svc.problems  # krótka przerwa nie jest alarmem
    await svc.refresh_status(BOX_ID, now=svc._started_at + 1000)
    assert svc.problems[BOX_ID] == "missing" and events == ["missing"]
    assert not svc.view()["boxes"][0]["reachable"]
    # pudełko wraca pod nowym adresem (port): przyjęty, bo odpowiada pod nim przypięty certyfikat
    await box.start()
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    assert svc.store.radios[BOX_ID].port == port  # samo ogłoszenie niczego nie zmienia
    await svc.refresh_status(BOX_ID)
    assert svc.store.radios[BOX_ID].port == box.port and BOX_ID not in svc.moved
    assert radios.RadioStore(tmp_path / "radios.json").radios[BOX_ID].port == box.port
    assert events == ["missing", "back"]


async def test_box_in_mdns_without_https_points_at_serial_console(tmp_path, box):
    """Pudełko po błędzie zapisu certyfikatu TLS działa dalej (mDNS), ale wyłącza API HTTPS: panel nie mówi wtedy
    „zniknęło z sieci”, tylko wskazuje polecenie status w konsoli szeregowej."""
    svc = await adopted(tmp_path, box)
    events = []
    svc.listeners.append(lambda event, info: events.append(event))
    await box.stop()                                                  # ogłoszenie mDNS zostaje
    await svc.refresh_status(BOX_ID, now=svc._started_at + 1000)
    assert svc.problems[BOX_ID] == "no_https" and events == ["no_https"]
    view = svc.view()["boxes"][0]
    assert view["seen_mdns"] and "konsoli szeregowej" in view["error"] and "status" in view["error"]
    await box.start()
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await svc.refresh_status(BOX_ID)
    assert BOX_ID not in svc.problems and events == ["no_https", "back"]
    # nieprzejęte pudełko bez HTTPS: przejęcie mówi to samo
    (tmp_path / "inny").mkdir()
    other = service(tmp_path / "inny")
    other.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await box.stop()
    with pytest.raises(radios.BoxUnreachable, match="konsoli szeregowej"):
        await other.adopt(BOX_ID)


async def test_ota_rejections_have_polish_messages(tmp_path, box):
    """Nowe kody OTA pudełka (anty-rollback, tryb podpisu) dają zrozumiały komunikat, nie ogólny błąd."""
    svc = await adopted(tmp_path, box)
    for code, phrase in (("version_too_old", "anty-rollback"), ("no_security_version", "numeru bezpieczeństwa"),
                         ("signature_mode_mismatch", "przez USB"), ("image_invalid", "podpis")):
        box.ota_reject = code
        with pytest.raises(radios.BoxApiError) as err:
            await svc.ota(BOX_ID, ota_image())
        assert err.value.code == code and phrase in str(err.value), code
        assert "pudełko zwróciło błąd" not in str(err.value)
    assert box.ota_received is None


async def test_mdns_removed_keeps_last_address(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], None)
    assert svc.address_of(BOX_ID) == ("127.0.0.1", box.port)
    assert not svc.view()["boxes"][0]["seen_mdns"]


async def test_release_forgets_token(tmp_path, box):
    svc = await adopted(tmp_path, box)
    text = await svc.release(BOX_ID)
    assert "unclaim" in text and BOX_ID not in svc.store.radios
    with pytest.raises(radios.RadioError):
        await svc.reboot(BOX_ID)


async def test_corrupt_store_is_not_overwritten(tmp_path):
    path = tmp_path / "radios.json"
    path.write_text('{"radios": [{"id": "zzz", "token": "SEKRET"}]}')
    store = radios.RadioStore(path)
    assert store.error and "SEKRET" not in store.error
    with pytest.raises(radios.RadioError):
        store.put(radios.StoredRadio(id=BOX_ID, token="a" * 64))
    assert "SEKRET" in path.read_text()


# --- klient API ---

async def test_busy_is_retried(tmp_path, box):
    svc = await adopted(tmp_path, box)
    box.busy_left = 2
    assert (await svc.client(BOX_ID).diagnostics())["self"]["role"] == "leader"
    box.busy_left = 10
    with pytest.raises(radios.BoxApiError) as err:
        await svc.client(BOX_ID).diagnostics()
    assert err.value.code == "busy" and "zajęte" in str(err.value)


async def test_unreachable(tmp_path):
    client = radios.BoxClient("127.0.0.1", 9, pin="0" * 64, timeout=1)
    with pytest.raises(radios.BoxUnreachable):
        await client.status()


async def test_errors_mapped(tmp_path, box):
    svc = await adopted(tmp_path, box)
    client = svc.client(BOX_ID)
    assert await client.dataset() is None  # no_dataset
    with pytest.raises(radios.BoxApiError, match="niepełny"):
        await client.set_dataset(dataset_hex(complete=False))
    await client.form(channel=15)
    with pytest.raises(radios.BoxApiError) as err:
        await client.form()
    assert err.value.code == "dataset_exists"
    with pytest.raises(radios.BoxApiError) as err:
        await radios.BoxClient("127.0.0.1", box.port, "0" * 64, pin=box.fingerprint).diagnostics()
    assert err.value.code == "unauthorized" and err.value.status == 401
    box.unclaim()
    with pytest.raises(radios.BoxApiError) as err:
        await client.diagnostics()
    assert err.value.code == "unclaimed" and err.value.status == 403


async def test_ota_and_reboot(tmp_path, box):
    svc = await adopted(tmp_path, box)
    image = ota_image()
    assert "v0.7.0" in await svc.ota(BOX_ID, image)
    assert box.ota_received == image
    with pytest.raises(radios.RadioError, match="esp32c5"):
        await svc.ota(BOX_ID, ota_image(chip_id=0x17))
    with pytest.raises(radios.RadioError, match="nie jest firmware pudełka"):
        await svc.ota(BOX_ID, ota_image(project="ot_rcp"))
    with pytest.raises(radios.RadioError, match="obrazem aplikacji"):
        await svc.ota(BOX_ID, b"\x00" * 1024)
    await svc.reboot(BOX_ID)
    assert box.rebooted == 1


# --- radio Thread ---

class Controller:
    def __init__(self):
        self.datasets = []

    async def __call__(self, dataset):
        self.datasets.append(dataset)


async def test_esp_network_needs_consent_and_stays_private(tmp_path, box):
    from m2s_bridge import cli

    svc = await adopted(tmp_path, box)
    svc.set_controller_dataset = Controller()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "new", channel=20))
    previous = box.dataset
    imported = dataset_hex(channel=15)
    path = tmp_path / "esp-thread.txt"
    path.write_text(imported + "\n")
    path.chmod(0o600)
    assert svc.view()["esp_network"]["channel"] == 15
    assert imported not in json.dumps(svc.view())
    with pytest.raises(radios.RadioError, match="inną sieć"):
        await cli._radio_dataset_set(str(tmp_path / "devices.yaml"), "", imported, if_empty=True)
    with pytest.raises(radios.ConfirmRequired):
        await svc.prepare_thread(BOX_ID, "esp")
    assert box.dataset == previous and path.exists()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "esp", force=True))
    assert svc.job["done"], svc.job
    assert box.dataset == imported and svc.set_controller_dataset.datasets[-1] == imported
    assert not path.exists() and svc.view()["esp_network"] is None
    assert imported not in json.dumps(svc.view())
    assert svc.view()["saved_network"]["channel"] == 15


async def test_esp_network_rejects_bad_file_and_survives_failure(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.set_controller_dataset = Controller()
    source = tmp_path / "source"
    source.write_text(dataset_hex())
    path = tmp_path / "esp-thread.txt"
    path.symlink_to(source)
    assert svc.view()["esp_network"] is None
    path.unlink()
    path.write_text(dataset_hex(complete=False))
    with pytest.raises(radios.RadioError, match="brak sieci"):
        await svc.prepare_thread(BOX_ID, "esp")
    path.write_text(dataset_hex())
    plan = await svc.prepare_thread(BOX_ID, "esp")

    async def unavailable(dataset):
        raise radios.RadioError("kontroler niedostępny")

    svc.set_controller_dataset = unavailable
    await svc.start_switch(plan)
    assert svc.job["error"] and path.exists()
    svc.set_controller_dataset = Controller()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "esp"))
    assert svc.job["done"] and not path.exists() and svc.store.thread_radio == BOX_ID


async def test_new_network_on_box(tmp_path, box):
    svc = await adopted(tmp_path, box)
    ctrl = Controller()
    svc.set_controller_dataset = ctrl
    svc.thread_node_count = lambda: 2
    with pytest.raises(radios.ConfirmRequired, match="sparowane urządzenia Thread"):
        await svc.prepare_thread(BOX_ID, "new")
    plan = await svc.prepare_thread(BOX_ID, "new", channel=20, network_name="Dom", force=True)
    await svc.start_switch(plan)
    assert svc.job["done"] and not svc.job["error"], svc.job
    assert ctrl.datasets == [box.dataset] and svc.store.thread_radio == BOX_ID
    assert radios.parse_dataset(box.dataset).channel == 20
    assert box.dataset not in json.dumps(svc.view())  # dataset (z kluczem) nie trafia do panelu
    assert await svc.thread_dataset() == box.dataset
    with pytest.raises(radios.RadioError, match="ma już sieć"):
        await svc.prepare_thread(BOX_ID, "new", force=True)


async def test_move_network_from_otbr(tmp_path, box):
    source = dataset_hex(name="OpenThread-usb", xp="aabbccddeeff0011")
    otbr = FakeOtbr(source)
    url = await otbr.start()
    try:
        svc = await adopted(tmp_path, box, otbr_url=url)
        ctrl = Controller()
        svc.set_controller_dataset = ctrl
        svc.thread_node_count = lambda: 5  # przeniesienie nie wymaga potwierdzenia mimo urządzeń
        box.attach_after = 3
        plan = await svc.prepare_thread(BOX_ID, "move")
        await svc.start_switch(plan)
        assert svc.job["done"], svc.job
        # kolejność: PUT datasetu, potem odczyty stanu aż do dołączenia, dopiero potem kontroler
        methods = [(m, p) for m, p, _ in box.requests]
        put = methods.index(("PUT", "/api/thread/dataset"))
        assert methods[put + 1:].count(("GET", "/api/status")) >= 3
        assert box.dataset == source.lower() and ctrl.datasets == [source.lower()]
        assert box.role == "leader"
        # druga sieć na pudełku: potwierdzenie przed zastąpieniem
        otbr.dataset = dataset_hex(name="Inna", xp="0102030405060708")
        with pytest.raises(radios.ConfirmRequired, match="inną sieć"):
            await svc.prepare_thread(BOX_ID, "move")
        otbr.dataset = None
        with pytest.raises(radios.RadioError, match="nie ma sieci"):
            await svc.prepare_thread(BOX_ID, "move")
    finally:
        await otbr.stop()


async def test_restore_and_attach_timeout(tmp_path, box, monkeypatch):
    svc = await adopted(tmp_path, box)
    ctrl = Controller()
    svc.set_controller_dataset = ctrl
    with pytest.raises(radios.RadioError, match="wklej"):
        await svc.prepare_thread(BOX_ID, "restore")
    with pytest.raises(radios.RadioError, match="niepełny"):
        await svc.prepare_thread(BOX_ID, "restore", dataset=dataset_hex(complete=False))
    monkeypatch.setattr(radios, "ATTACH_TIMEOUT_SEC", 0.2)
    box.attach_after = 10 ** 6
    plan = await svc.prepare_thread(BOX_ID, "restore", dataset=dataset_hex())
    await svc.start_switch(plan)
    assert "nie dołączyło" in svc.job["error"] and ctrl.datasets == [] and svc.store.thread_radio is None


async def test_use_box_network(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.set_controller_dataset = Controller()
    with pytest.raises(radios.RadioError, match="nie ma jeszcze sieci"):
        await svc.prepare_thread(BOX_ID, "box")
    box.dataset, box.role = dataset_hex(), "leader"
    plan = await svc.prepare_thread(BOX_ID, "box")
    await svc.start_switch(plan)
    assert svc.job["done"] and svc.store.thread_radio == BOX_ID


# --- trasa IPv6 ---

def _route_line(dest, plen, gateway, metric, flags, device):
    def hexaddr(text):
        import ipaddress
        return ipaddress.IPv6Address(text).packed.hex()
    return (f"{hexaddr(dest)} {plen:02x} {'0' * 32} 00 {hexaddr(gateway)} {metric:08x} "
            f"00000001 00000000 {flags:08x} {device:>8}")


ROUTES_OK = "\n".join([
    _route_line("fd12:3456:789a:1::", 64, "fe80::1234", 1024, 0x00040003, "eth0"),
    _route_line("::", 0, "fe80::1", 1024, 0x00450003, "eth0"),
    _route_line("fe80::", 64, "::", 256, 0x00000001, "eth0"),
    _route_line("::", 0, "::", 0xFFFFFFFF, 0x00200200, "lo"),
])
ROUTES_DEFAULT_ONLY = "\n".join(ROUTES_OK.splitlines()[1:])


def sysctl(tmp_path, **values):
    for name, value in values.items():
        (tmp_path / "eth0").mkdir(parents=True, exist_ok=True)
        (tmp_path / "eth0" / name).write_text(f"{value}\n")
    return tmp_path


def test_parse_ipv6_route():
    routes = host_net.parse_ipv6_route(ROUTES_OK)
    assert [str(r.network) for r in routes] == ["fd12:3456:789a:1::/64", "::/0", "fe80::/64"]
    assert str(routes[0].gateway) == "fe80::1234" and routes[2].gateway is None


def test_route_ok(tmp_path):
    result = host_net.diagnose("fd12:3456:789a:1::/64", "eth0", ROUTES_OK, sysctl(tmp_path, accept_ra=0))
    assert result["level"] == "ok" and result["route"]["gateway"] == "fe80::1234" and result["fix"] == []


def test_route_missing_nm(tmp_path):
    result = host_net.diagnose("fd12:3456:789a:1::/64", "eth0", ROUTES_DEFAULT_ONLY, sysctl(tmp_path, accept_ra=0))
    assert result["level"] == "bad" and "fe80::1" in result["message"]
    assert result["fix"][0].startswith("NetworkManager")


def test_route_missing_kernel_plen(tmp_path):
    base = sysctl(tmp_path, accept_ra=2, accept_ra_rt_info_max_plen=0)
    result = host_net.diagnose("fd12:3456:789a:1::/64", "eth0", "", base)
    assert result["level"] == "bad" and result["fix"] == [host_net.FIX_KERNEL]
    assert result["sysctl"]["accept_ra"] == "2"


def test_route_other_interface_and_unknown(tmp_path):
    text = _route_line("fd12:3456:789a:1::", 64, "fe80::1234", 1024, 0x00040003, "wlan0")
    assert host_net.diagnose("fd12:3456:789a:1::/64", "eth0", text, tmp_path)["level"] == "warn"
    assert host_net.diagnose(None, "eth0", text, tmp_path)["level"] == "unknown"
    assert host_net.diagnose("bzdura", "eth0", text, tmp_path)["level"] == "unknown"


async def test_route_check_uses_box_omr(tmp_path, box):
    svc = await adopted(tmp_path, box, route_text=lambda: ROUTES_OK)
    box.dataset, box.role = dataset_hex(), "leader"
    svc.store.thread_radio = BOX_ID
    await svc.refresh_status(BOX_ID)
    assert svc.route_check()["level"] == "ok"
    assert svc.view()["route"]["omr_prefix"] == box.omr_prefix


# --- mapa sieci Thread ---

def test_map_from_box_diagnostics():
    br = thread_map.parse_box_diagnostics(diagnostics_sample(), "Radio kuchnia", "pudełko radiowe")
    assert br["ext_address"] == "0A0B0C0D0E0F1011" and br["role"] == "leader" and br["source"] == "box"
    assert {n["ext"] for n in br["neighbors"]} == {"2222222222222222", "3333333333333333"}
    child = next(n for n in br["neighbors"] if n["child"])
    assert child["rssi"] == -70 and child["lqi"] == 2
    assert br["routes"] == [{"ext": "2222222222222222", "rloc16": 2048, "lqi_in": 3, "lqi_out": 2, "age": 5}]
    assert thread_map.parse_box_diagnostics({"self": {}}) is None


async def test_map_service_prefers_box(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.store.thread_radio = BOX_ID
    maps = thread_map.ThreadMapService(otbr_url="")
    maps.box_provider = svc.border_router_diagnostics
    br = await maps.border_router()
    assert br["label"] == "Matter2Supla Radio d4e5f6" and br["neighbors"]
    graph = thread_map.build({}, {}, br)
    ids = {n["id"] for n in graph["nodes"]}
    assert thread_map.BORDER_ROUTER_ID in ids and len(graph["links"]) >= 2


# --- panel ---

async def make_web(tmp_path, password=PANEL_PASSWORD):
    from aiohttp.test_utils import TestClient, TestServer

    from m2s_bridge.config import parse_config
    from m2s_bridge.manager import Manager
    from m2s_bridge.web import create_app

    from conftest import make_node
    from test_manager import FakeClient, FakeMqtt

    manager = Manager(parse_config({}), tmp_path / "devices.yaml", tmp_path / "supla.yaml", "s", "m")
    manager.mqtt = FakeMqtt()
    manager.matter_client = FakeClient(result=None)
    await manager.core.matter_connected(manager.matter_client, [make_node(on=False)])
    manager.radios.otbr_url = None
    headers = PANEL_AUTH if password == PANEL_PASSWORD else None
    client = TestClient(TestServer(create_app(manager, password)), headers=headers)
    await client.start_server()
    return manager, client


async def test_web_routes(tmp_path, box):
    manager, client = await make_web(tmp_path)
    try:
        manager.radios.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        await manager.radios.poll_once()  # odczyt stanu - panel pokazuje odcisk certyfikatu przed przejęciem
        view = await (await client.get("/api/radios")).json()
        assert view["boxes"][0]["id"] == BOX_ID and not view["boxes"][0]["ours"]
        shown = view["boxes"][0]["cert_sha256"]
        assert shown == radios.fingerprint_pretty(box.fingerprint) and not view["boxes"][0]["cert_pinned"]
        state = await (await client.get("/api/state")).json()
        assert state["radios"]["api_version"] == radios.API_VERSION == 2

        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": "AB" * 32})
        assert r.status == 400 and "inny certyfikat" in (await r.json())["error"]
        assert not box.is_claimed()
        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": shown})
        assert r.status == 200, await r.text()
        assert manager.radios.store.radios[BOX_ID].cert_sha256 == box.fingerprint
        token = manager.radios.store.radios[BOX_ID].token
        for path in ("/api/radios", "/api/state"):
            assert token not in await (await client.get(path)).text()

        # OTA: tylko application/octet-stream, tylko pod adresem pudełka
        r = await client.post(f"/api/radios/{BOX_ID}/ota", data=ota_image(),
                              headers={"Content-Type": "application/octet-stream"})
        assert r.status == 200 and box.ota_received
        r = await client.post("/api/channel", data=b"x", headers={"Content-Type": "application/octet-stream"})
        assert r.status == 415
        r = await client.post("/api/radios/nie-id/adopt", json={})
        assert r.status == 400

        # nowa sieć przy sparowanych urządzeniach Thread: 409 z prośbą o potwierdzenie
        manager.radios.thread_node_count = lambda: 1
        r = await client.post(f"/api/radios/{BOX_ID}/thread", json={"mode": "new"})
        assert r.status == 409 and (await r.json())["confirm"] is True
        r = await client.post(f"/api/radios/{BOX_ID}/thread", json={"mode": "new", "channel": "x"})
        assert r.status == 400
        r = await client.post(f"/api/radios/{BOX_ID}/thread", json={"mode": "new", "channel": 21, "force": True})
        assert r.status == 200
        await manager.radios._job_task
        assert manager.radios.job["done"], manager.radios.job
        assert manager.matter_client.calls[-1][0] == "set_thread_dataset"
        assert box.dataset not in await (await client.get("/api/radios")).text()

        r = await client.get(f"/api/radios/{BOX_ID}/diagnostics")
        assert r.status == 200 and (await r.json())["self"]["role"] == "leader"
        r = await client.post(f"/api/radios/{BOX_ID}/reboot", json={})
        assert r.status == 200 and box.rebooted == 1
        r = await client.post(f"/api/radios/{BOX_ID}/release", json={})
        assert r.status == 200 and BOX_ID not in manager.radios.store.radios
    finally:
        await client.close()


async def test_thread_node_count(tmp_path):
    from conftest import make_node

    manager, client = await make_web(tmp_path)
    try:
        assert manager.thread_node_count() == 0  # gniazdko z make_node nie ma atrybutów Thread
        node = make_node(on=False)
        node["node_id"] = 5
        node["attributes"][thread_map.COMMISSIONING_FEATURES] = 2
        await manager.core.matter_connected(manager.matter_client, [node])
        assert manager.thread_node_count() == 1
    finally:
        await client.close()


async def test_real_zeroconf_discovery(tmp_path):
    """Prawdziwy python-zeroconf: ogłoszenie usługi i jej wykrycie przez MdnsDiscovery na tym komputerze.
    Pomijany, gdy multicast nie działa (np. w ograniczonym kontenerze)."""
    zeroconf = pytest.importorskip("zeroconf")
    import socket

    from zeroconf.asyncio import AsyncZeroconf

    svc = service(tmp_path)
    discovery = radios.MdnsDiscovery(svc.on_record)
    zc = None
    name = f"Matter2Supla Radio e2e{os.getpid() % 1000:03d}.{radios.SERVICE_TYPE}"
    info = zeroconf.ServiceInfo(
        radios.SERVICE_TYPE, name, addresses=[socket.inet_aton("127.0.0.1")], port=8099,
        properties={"id": "0123456789ab", "kind": "thread-br", "api": "2", "proto": "https", "claimed": "0",
                    "fw": "v0.0.0-test"},
        server="m2s-radio-e2e.local.",
    )
    try:
        try:
            await discovery.start()
            zc = AsyncZeroconf()
            await zc.async_register_service(info)
        except OSError as err:
            pytest.skip(f"multicast niedostępny: {err}")
        for _ in range(75):
            if "0123456789ab" in svc.boxes:
                break
            await asyncio.sleep(0.2)
        else:
            pytest.skip("usługa mDNS nie wróciła w 15 s (multicast w tym środowisku nie działa)")
        advert = svc.boxes["0123456789ab"]
        assert advert.port == 8099 and advert.fw == "v0.0.0-test" and "127.0.0.1" in advert.addresses
        await zc.async_unregister_service(info)
        for _ in range(25):
            if name not in svc._box_names:
                break
            await asyncio.sleep(0.2)
        assert name not in svc._box_names
    finally:
        if zc is not None:
            await zc.async_close()
        await discovery.stop()


# --- przypięty certyfikat TLS, adresy z mDNS, limity ogłoszeń ---

async def test_fake_box_tls_host_and_origin(box):
    """Atrapa jak firmware: HTTPS z certyfikatem pudełka, Host i Origin (tylko https://); odcisk z
    uzgodnienia TLS (probe_certificate) = odcisk zgłaszany w GET /api/status."""
    import aiohttp

    assert await radios.probe_certificate("127.0.0.1", box.port) == box.fingerprint
    url = f"https://127.0.0.1:{box.port}"
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{url}/api/prove", ssl=False) as r:
            assert (r.status, (await r.json())["error"]) == (404, "not_found")   # dowodu tokenu już nie ma
        async with session.get(f"{url}/api/status", headers={"Host": "zly.example"}, ssl=False) as r:
            assert (r.status, (await r.json())["error"]) == (421, "bad_host")
        async with session.get(f"{url}/api/status", headers={"Host": "127.0.0.1:1"}, ssl=False) as r:
            assert r.status == 421
        async with session.get(f"{url}/api/status", headers={"Host": f"m2s-radio-{BOX_ID[6:]}.local."}, ssl=False) as r:
            assert r.status == 200
        for origin in ("https://zly.example", "null", f"http://127.0.0.1:{box.port}"):
            async with session.post(f"{url}/api/claim", headers={"Origin": origin}, ssl=False) as r:
                assert (r.status, (await r.json())["error"]) == (403, "bad_origin"), origin
        # zwykłe HTTP pod portem HTTPS nie działa
        with pytest.raises(aiohttp.ClientError):
            async with session.get(f"http://127.0.0.1:{box.port}/api/status") as r:
                await r.read()
    status = await radios.BoxClient("127.0.0.1", box.port, pin=box.fingerprint).status()
    assert status["api"] == 2 and status["cert_sha256"] == box.fingerprint
    # odcisk w postaci z konsoli pudełka (wielkie litery z dwukropkami) też jest przyjmowany
    pretty = radios.fingerprint_pretty(box.fingerprint)
    assert len(pretty) == 95 and radios.normalize_fingerprint(pretty) == box.fingerprint
    assert (await radios.BoxClient("127.0.0.1", box.port, pin=pretty).status())["id"] == BOX_ID
    for bad in ("", "ab" * 31, "zz" * 32, None):
        with pytest.raises(radios.RadioError, match="odcisku"):
            radios.BoxClient("127.0.0.1", box.port, pin=bad)


async def test_wrong_certificate_gets_nothing(box):
    """Klient z przypiętym odciskiem: inny certyfikat pod tym samym adresem - CertificateMismatch, a serwer
    nie dostaje żadnego zapytania (aiohttp sprawdza odcisk przed wysłaniem), więc i tokenu."""
    impostor = FakeBox(cert="attacker")
    await impostor.start()
    try:
        client = radios.BoxClient("127.0.0.1", impostor.port, "a" * 64, pin=box.fingerprint)
        for call in (client.status, client.diagnostics, client.reboot):
            with pytest.raises(radios.CertificateMismatch, match="nic nie zostało wysłane"):
                await call()
        assert impostor.requests == []
    finally:
        await impostor.stop()


async def test_keepalive_single_connection(tmp_path, box):
    """Działający łącznik (run -> start_http): odczyty stanu i zapytania z tokenem idą jednym utrzymywanym
    połączeniem z pudełkiem; operacje bez ponowień - osobnym."""
    svc = service(tmp_path)
    await svc.start_http()
    try:
        svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        await svc.adopt(BOX_ID)
        box.peers.clear()
        for _ in range(3):
            await svc.poll_once()
        await svc.refresh_diagnostics(BOX_ID)
        assert len(box.peers) == 7 and len(set(box.peers)) == 1, box.peers
        await svc.reboot(BOX_ID)                                       # retries=0: własne połączenie
        assert box.peers[-1] != box.peers[0]
    finally:
        await svc.close()


async def test_spoofed_advert_never_gets_token(tmp_path, box):
    """Ogłoszenie mDNS z id naszego pudełka i innym adresem: urządzenie z innym certyfikatem nie dostaje
    ani jednego zapytania (więc i tokenu), adres zostaje, panel pokazuje ostrzeżenie."""
    svc = await adopted(tmp_path, box)
    impostor = FakeBox(cert="attacker")
    await impostor.start()
    try:
        svc.on_record(radios.SERVICE_TYPE, impostor.record()["name"], impostor.record())
        assert svc.address_of(BOX_ID) == ("127.0.0.1", box.port)
        await svc.poll_once()
        await svc.check_token(BOX_ID)
        await svc.client(BOX_ID).diagnostics()
        assert svc.moved[BOX_ID]["state"] == "unverified", svc.moved
        assert svc.store.radios[BOX_ID].port == box.port
        assert radios.RadioStore(tmp_path / "radios.json").radios[BOX_ID].port == box.port
        assert impostor.requests == []
        view = svc.view()["boxes"][0]
        assert view["address_change"]["state"] == "unverified" and view["reachable"]
        assert BOX_ID not in svc.problems
        # prawdziwe pudełko nie odpowiada pod starym adresem: próba adresu z mDNS - nadal bez tokenu
        port = box.port
        await box.stop()
        await svc.refresh_status(BOX_ID, now=svc._started_at + 10)
        assert svc.store.radios[BOX_ID].port == port and impostor.requests == []
        await box.start(port=port)
    finally:
        await impostor.stop()
    # pudełko znów ogłasza znany adres - kandydat znika
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    assert BOX_ID not in svc.moved


async def test_relay_attack_from_review_fails(tmp_path, box):
    """Atak z przeglądu: pośrednik ogłasza id pudełka pod swoim adresem i przekazuje zapytania prawdziwemu
    pudełku. Przy dowodzie tokenu przekazywał wyzwanie i przejmował adres, a potem dostawał token. Teraz:
    pośrednik kończący TLS własnym certyfikatem nie dostaje żadnego zapytania; pośrednik przekazujący
    surowe TCP ma ten sam certyfikat, ale pudełko odrzuca nagłówek Host z jego adresem (421), więc adres
    zostaje. Nawet gdyby Host przeszedł, pośrednik widzi tylko szyfrogram - tokenu w nim nie ma."""
    svc = await adopted(tmp_path, box)
    token = svc.store.radios[BOX_ID].token
    relay = TlsRelay(box)
    await relay.start()
    try:
        svc.on_record(radios.SERVICE_TYPE, relay.record()["name"], relay.record())
        await svc.poll_once()
        await svc.refresh_diagnostics(BOX_ID)
        assert svc.store.radios[BOX_ID].port == box.port and svc.moved[BOX_ID]["state"] == "unverified"
        assert relay.requests == []
    finally:
        await relay.stop()
    raw = TcpRelay(box)
    await raw.start()
    try:
        svc.on_record(radios.SERVICE_TYPE, raw.record()["name"], raw.record())
        await svc.poll_once()
        assert svc.store.radios[BOX_ID].port == box.port and svc.moved[BOX_ID]["state"] == "unverified"
        assert "nagłówek Host" in svc.moved[BOX_ID]["error"] and token.encode() not in raw.captured
        box.host_ports.add(raw.port)                                     # Host przechodzi: adres przyjęty
        await svc._check_moved(BOX_ID, 0, force=True)
        assert svc.store.radios[BOX_ID].port == raw.port
        box.requests.clear()
        assert (await svc.client(BOX_ID).diagnostics())["self"]["role"] == "leader"
        assert ("GET", "/api/thread/diagnostics", f"Bearer {token}") in box.requests
        assert raw.captured and token.encode() not in raw.captured and b"Bearer" not in raw.captured
    finally:
        await raw.stop()


async def test_relay_during_adoption_detected(tmp_path, box):
    """Pośrednik kończący TLS w chwili przejęcia, który przekazuje odpowiedź pudełka bez zmian: odcisk
    zgłaszany przez pudełko nie zgadza się z certyfikatem połączenia - przejęcie przerwane, bez POST."""
    relay = TlsRelay(box)
    await relay.start()
    try:
        svc = service(tmp_path)
        svc.on_record(radios.SERVICE_TYPE, relay.record()["name"], relay.record())
        with pytest.raises(radios.RadioError, match="pośrednik"):
            await svc.adopt(BOX_ID)
        assert [r[:2] for r in relay.requests] == [("GET", "/api/status")]
        assert not box.is_claimed() and BOX_ID not in svc.store.radios
    finally:
        await relay.stop()


async def test_factory_reset_new_certificate(tmp_path, box):
    """Reset fabryczny pudełka = nowy certyfikat: bramka nie wysyła tokenu, panel pokazuje „pudełko
    zresetowane - przejmij ponownie”, ponowne przejęcie przypina nowy certyfikat."""
    svc = await adopted(tmp_path, box)
    old = box.fingerprint
    events = []
    svc.listeners.append(lambda event, info: events.append((event, info["text"])))
    await box.factory_reset()
    assert box.fingerprint != old
    box.requests.clear()
    await svc.poll_once()
    assert svc.problems[BOX_ID] == "cert_changed"
    assert events == [("cert_changed", radios.EVENT_TEXT["cert_changed"])]
    assert "reset pudełka ALBO podszycie" in radios.EVENT_TEXT["cert_changed"]   # R4 M3: nie tylko reset
    assert box.requests == []                                          # żadne zapytanie, więc i token
    assert await svc.check_token(BOX_ID) is False and box.requests == []
    assert "ALBO inne urządzenie" in radios.CERT_CHANGED_HELP
    # R4 M3: panel nie podpowiada nowego odcisku; przejęcie wymaga odcisku przepisanego z konsoli pudełka
    view = svc.view()["boxes"][0]
    assert view["repin_required"] is True and view["cert_sha256"] == radios.fingerprint_pretty(old)
    with pytest.raises(radios.RadioError, match="konsoli szeregowej"):
        await svc.adopt(BOX_ID, box.fingerprint)                       # odcisk podpowiedziany z sieci nie wystarcza
    with pytest.raises(radios.RadioError, match="nie zgadza się"):
        await svc.adopt(BOX_ID, None, old[:16])
    with pytest.raises(radios.RadioError, match="za krótki"):
        await svc.adopt(BOX_ID, None, box.fingerprint[:10])
    assert not box.is_claimed()
    text = await svc.adopt(BOX_ID, None, radios.fingerprint_pretty(box.fingerprint)[:23])   # 16 znaków z dwukropkami
    assert "przejęte" in text and radios.fingerprint_pretty(box.fingerprint) in text
    assert svc.store.radios[BOX_ID].cert_sha256 == box.fingerprint and BOX_ID not in svc.problems
    stored = radios.RadioStore(tmp_path / "radios.json")
    assert stored.radios[BOX_ID].cert_sha256 == box.fingerprint and stored.radios[BOX_ID].console_verified
    assert stored.previous_pins[BOX_ID] == box.fingerprint


async def test_released_box_with_new_certificate_needs_console_fingerprint(tmp_path, box):
    """R4 M3: jedyne wyjście z `cert_changed` było „Zwolnij” + „Przejmij” - zaufanie przy pierwszym kontakcie pod
    adresem z mDNS, a potem tryb `saved` wysyłał klucz sieci Thread być może obcemu urządzeniu. Odcisk sprzed
    zwolnienia zostaje: inny certyfikat pod tym identyfikatorem wymaga odcisku z konsoli, a wgranie sieci -
    takiego potwierdzenia."""
    svc = await adopted(tmp_path, box)
    svc.set_controller_dataset = Controller()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "new", channel=20))
    assert svc.job["done"], svc.job
    old = box.fingerprint
    await svc.release(BOX_ID)
    await box.factory_reset()                                          # albo podszywające się urządzenie
    svc = service(tmp_path)                                            # także po restarcie łącznika
    svc.set_controller_dataset = Controller()
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await svc.poll_once()
    view = svc.view()["boxes"][0]
    assert view["repin_required"] is True and view["cert_sha256"] is None   # nowego odcisku nie podpowiadamy
    with pytest.raises(radios.RadioError, match="konsoli szeregowej"):
        await svc.adopt(BOX_ID, box.fingerprint)
    assert not box.is_claimed()
    # Wpis sprzed tej zmiany (przejęte bez potwierdzenia mimo innego certyfikatu): bez klucza sieci.
    await svc.adopt(BOX_ID, None, box.fingerprint)
    svc.store.previous_pins[BOX_ID] = old
    svc.store.radios[BOX_ID].console_verified = False
    with pytest.raises(radios.RadioError, match="nie wyśle mu klucza"):
        await svc.prepare_thread(BOX_ID, "saved")
    svc.store.radios[BOX_ID].console_verified = True
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "saved"))
    assert svc.job["done"], svc.job


async def test_same_certificate_after_release_needs_no_typing(tmp_path, box):
    svc = await adopted(tmp_path, box)
    await svc.release(BOX_ID)
    box.unclaim()
    svc.seen_certs.clear()
    await svc.poll_once()
    assert svc.view()["boxes"][0]["repin_required"] is False
    assert "przejęte" in await svc.adopt(BOX_ID, box.fingerprint)


async def test_old_http_firmware_refused(tmp_path, box):
    """Pudełko ze starszym firmware (HTTP, API 1): bez przejęcia i bez zapytań, prośba o aktualizację."""
    svc = service(tmp_path)
    rec = box.record(api="1")
    del rec["properties"][b"proto"]
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    with pytest.raises(radios.RadioError, match="zaktualizuj firmware pudełka przez stronę wgrywania"):
        await svc.adopt(BOX_ID)
    await svc.poll_once()
    assert box.requests == [] and "stronę wgrywania" in svc.status_error[BOX_ID]
    assert any("stronę wgrywania" in n for n in svc.view()["boxes"][0]["notes"])
    rec = box.record()
    del rec["properties"][b"proto"]                                    # API 2 bez HTTPS też nie
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    with pytest.raises(radios.RadioError, match="stronę wgrywania"):
        await svc.adopt(BOX_ID)
    assert box.requests == []


async def test_stored_box_without_certificate_gets_no_token(tmp_path, box):
    """Wpis z `radios.json` sprzed HTTPS (bez odcisku): token nigdy nie wychodzi, problem `legacy`;
    pudełko z tym samym właścicielem trzeba zwolnić (unclaim yes) i przejąć ponownie."""
    token = "c" * 64
    (tmp_path / "radios.json").write_text(json.dumps({"version": 1, "radios": [
        {"id": BOX_ID, "token": token, "address": "127.0.0.1", "port": box.port, "prove": True}]}))
    box.claimed_hash = box._hash(token)
    svc = service(tmp_path)
    assert svc.store.radios[BOX_ID].cert_sha256 == ""
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    await svc.poll_once()
    assert svc.problems[BOX_ID] == "legacy"
    with pytest.raises(radios.RadioError, match="przejmij je ponownie"):
        svc.client(BOX_ID)
    with pytest.raises(radios.RadioError, match="unclaim yes"):
        await svc.adopt(BOX_ID)                                        # pudełko nadal ma starego właściciela
    assert all(auth is None for _, _, auth in box.requests)
    box.unclaim()
    await svc.adopt(BOX_ID)
    assert svc.store.radios[BOX_ID].cert_sha256 == box.fingerprint and BOX_ID not in svc.problems

async def test_adopt_error_codes(tmp_path, box):
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    box.dataset = dataset_hex()
    with pytest.raises(radios.RadioError, match="unclaim yes") as err:
        await svc.adopt(BOX_ID)
    assert "skasuje sieć Thread" in str(err.value)
    box.dataset = None
    box.claim_rate_limited = True
    with pytest.raises(radios.RadioError, match="zbyt częste"):
        await svc.adopt(BOX_ID)
    box.claim_rate_limited = False
    box.storage_fail_left = 2                                          # ponowione w 60 s przejęcia
    assert "przejęte" in await svc.adopt(BOX_ID)
    assert svc.store.radios[BOX_ID].confirmed and box.claimed_hash is not None
    for code in ("has_network", "rate_limited", "storage_failed", "bad_host", "bad_origin"):
        assert code in radios.ERRORS
    assert "unclaim yes" in radios.RESET_HELP and "kasuje też sieć Thread" in radios.RESET_HELP


async def test_adopt_storage_failed_gives_up(tmp_path, box):
    box.storage_fail_left = 10
    svc = service(tmp_path)
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    with pytest.raises(radios.RadioError, match="niepotwierdzone"):
        await svc.adopt(BOX_ID)
    assert BOX_ID not in svc.store.radios and box.claimed_hash is None


async def test_release_warns_about_erase_and_saved_network_is_reused(tmp_path, box):
    """Zwolnienie kasuje sieć pudełka; bramka trzyma kopię datasetu (0600) i po ponownym przejęciu wgrywa ją."""
    svc = await adopted(tmp_path, box)
    svc.set_controller_dataset = Controller()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "new", channel=20))
    assert svc.job["done"], svc.job
    formed = box.dataset
    path = tmp_path / "radios.json"
    assert json.loads(path.read_text())["thread_dataset"] == formed and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert formed not in json.dumps(svc.view()) and svc.view()["saved_network"]["channel"] == 20
    text = await svc.release(BOX_ID)
    assert "unclaim yes" in text and "kasuje sieć Thread" in text
    box.unclaim()                                                      # unclaim yes w konsoli: sieć skasowana
    assert box.dataset is None
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    assert "Wgraj sieć z kopii bramki" in await svc.adopt(BOX_ID)
    svc.set_controller_dataset = Controller()
    await svc.start_switch(await svc.prepare_thread(BOX_ID, "saved"))
    assert svc.job["done"], svc.job
    assert box.dataset == formed and svc.set_controller_dataset.datasets == [formed]
    assert radios.RadioStore(path).thread_dataset == formed


async def test_ota_confirmed_after_reboot(tmp_path, box):
    """Po OTA, gdy pudełko wróci, jedno zapytanie z tokenem potwierdza nowy obraz."""
    svc = await adopted(tmp_path, box)
    token = svc.store.radios[BOX_ID].token
    await svc.ota(BOX_ID, ota_image())
    assert box.ota_pending_verify
    box.requests.clear()
    await asyncio.wait_for(asyncio.gather(*svc._tasks), 5)
    assert not box.ota_pending_verify
    assert ("GET", "/api/claim", f"Bearer {token}") in box.requests


def test_advert_limits_and_expiry(tmp_path):
    svc = service(tmp_path)
    svc.store.put(radios.StoredRadio(id=BOX_ID, token="a" * 64, address="192.0.2.1"))
    rec = FakeBox().record(port=80)
    svc.on_record(radios.SERVICE_TYPE, rec["name"], rec, now=1000.0)
    for i in range(200):
        fake = FakeBox(box_id=f"{i:012x}")
        rec = fake.record(port=80, fw="x" * 500, net="n" * 500)
        rec["addresses"] = [f"192.0.2.{i % 250}"] * 50
        svc.on_record(radios.SERVICE_TYPE, rec["name"], rec, now=1000.0 + i)
        svc.on_record(radios.MESHCOP_TYPE, f"BR {i}._meshcop._udp.local.",
                      {"name": f"BR {i}._meshcop._udp.local.", "addresses": [], "properties": {b"nn": b"y" * 500}},
                      now=1000.0 + i)
    assert len(svc.boxes) <= radios.MAX_BOXES and len(svc._box_names) <= radios.MAX_BOXES
    assert len(svc.border_routers) <= radios.MAX_BORDER_ROUTERS
    assert BOX_ID in svc.boxes                                         # przejęte nie wypada
    assert f"{199:012x}" in svc.boxes                                  # najnowsze są
    sample = svc.boxes[f"{199:012x}"]
    assert len(sample.fw) <= radios.MAX_TEXT and len(sample.addresses) <= radios.MAX_ADDRESSES
    assert all(len(br.network_name or "") <= radios.MAX_TEXT for br in svc.border_routers.values())
    for name in list(svc._box_names):
        svc.on_record(radios.SERVICE_TYPE, name, None)
    svc.expire_adverts(now=1200.0 + radios.ADVERT_TTL_SEC)
    assert list(svc.boxes) == [BOX_ID] and not svc.border_routers


async def test_web_no_confirm_address_route(tmp_path, box):
    """Ręczne potwierdzanie adresu zniknęło razem z dowodem tokenu - adres zmienia się sam, gdy
    certyfikat się zgadza."""
    manager, client = await make_web(tmp_path)
    try:
        manager.radios.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        # odcisk certyfikatu jest obowiązkowy (bez niego przejęcie przypięłoby dowolny certyfikat)
        assert (await client.post(f"/api/radios/{BOX_ID}/adopt", json={})).status == 400 and not box.is_claimed()
        shown = radios.fingerprint_pretty(box.fingerprint)
        assert (await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": shown})).status == 200
        r = await client.post(f"/api/radios/{BOX_ID}/confirm-address", json={})
        assert r.status in (404, 405)
        await box.stop()
        await box.start()
        manager.radios.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        await manager.radios.poll_once()
        assert manager.radios.store.radios[BOX_ID].port == box.port
        assert (await (await client.get("/api/radios")).json())["boxes"][0]["address_change"] is None
    finally:
        await client.close()


async def test_web_readopt_with_console_fingerprint(tmp_path, box):
    """R4 M3: API przyjmuje odcisk przepisany z konsoli zamiast podpowiedzianego; stary przypięty odcisk nie działa."""
    manager, client = await make_web(tmp_path)
    try:
        manager.radios.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        shown = radios.fingerprint_pretty(box.fingerprint)
        assert (await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": shown})).status == 200
        await box.factory_reset()
        await manager.radios.poll_once()
        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={"cert_sha256": shown})   # dawny przycisk
        assert r.status == 400 and "konsoli" in (await r.json())["error"] and not box.is_claimed()
        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={"console_fingerprint": box.fingerprint[:16]})
        assert r.status == 200, await r.text()
        assert manager.radios.store.radios[BOX_ID].console_verified
    finally:
        await client.close()


def test_advert_addresses_filtered(monkeypatch):
    """R4 L6: ogłoszenie mDNS nie wskaże pętli zwrotnej (usługi hosta bez hasła), multicastu ani adresu 0.0.0.0."""
    monkeypatch.setattr(radios, "ALLOW_LOOPBACK_ADDRESSES", False)
    got = radios._sorted_addresses(["127.0.0.1", "::1", "224.0.0.251", "0.0.0.0", "::", "::ffff:127.0.0.1", "zly",
                                    "fe80::1%wlan0", "192.168.1.30"])
    assert got == ["192.168.1.30", "fe80::1%wlan0"]


async def test_adopted_box_name_and_kind_not_taken_from_advert(tmp_path, box):
    """R4 L5: po przejęciu nazwa, rodzaj i układ z ogłoszenia mDNS (może je nadać każdy) nie zastępują zapisanych."""
    svc = await adopted(tmp_path, box)
    await svc.poll_once()
    name = svc.name_of(BOX_ID)
    fake = box.record(kind="zigbee-rcp", chip="esp32h2")
    fake["name"] = f"Obce pudełko.{radios.SERVICE_TYPE}"
    svc.on_record(radios.SERVICE_TYPE, fake["name"], fake)
    view = svc.view()["boxes"][0]
    assert svc.name_of(BOX_ID) == name and view["name"] == name
    assert view["kind"] == "thread-br" and view["chip"] == "esp32c6"


async def test_owned_boxes_polled_first_and_unadopted_probed_concurrently(tmp_path, box, monkeypatch):
    """R4 L6: przejęte pudełka są obsługiwane przed nieprzejętymi; nieprzejęte sprawdzane równolegle (z limitem)."""
    svc = await adopted(tmp_path, box)
    order, running, peak = [], [0], [0]

    async def fake_refresh(box_id, now=None):
        order.append(box_id)
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        await asyncio.sleep(0.02)
        running[0] -= 1
        return None

    monkeypatch.setattr(svc, "refresh_status", fake_refresh)
    for i in range(10):
        rec = box.record()
        rec["name"] = f"Inne {i}.{radios.SERVICE_TYPE}"
        rec["properties"][b"id"] = f"{i:012x}".encode()
        svc.on_record(radios.SERVICE_TYPE, rec["name"], rec)
    await svc.poll_once()
    assert order[0] == BOX_ID and len(order) == 11
    assert 1 < peak[0] <= radios.PROBE_PARALLEL


async def test_mdns_resolve_tasks_capped(monkeypatch):
    """R4 L6: zalew ogłoszeń nie tworzy dowolnie wielu zadań rozwiązywania naraz."""
    discovery = radios.MdnsDiscovery(lambda *args: None)
    gate = asyncio.Event()

    async def slow_resolve(service_type, name):
        await gate.wait()

    monkeypatch.setattr(discovery, "_resolve", slow_resolve)
    for i in range(200):
        discovery._on_change(None, radios.SERVICE_TYPE, f"x{i}.{radios.SERVICE_TYPE}", object())
    assert len(discovery._tasks) == radios.MdnsDiscovery.MAX_RESOLVING
    gate.set()
    await asyncio.sleep(0.01)
    assert not discovery._tasks


async def test_web_antenna_only_on_pinned_box(tmp_path, box):
    manager, client = await make_web(tmp_path)
    svc = manager.radios
    path = f"/api/radios/{BOX_ID}/antenna"
    box.antenna = {"active": "internal", "pending": False, "remaining_s": 0, "trial_id": 0}
    try:
        svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        await svc.poll_once()
        assert svc.view()["boxes"][0]["antenna"] is None
        assert (await client.post(path, json={"active": "external"})).status == 400
        await svc.adopt(BOX_ID)
        for bad in (None, "EXTERNAL", 1, []):
            assert (await client.post(path, json={"active": bad})).status == 400
        box.requests.clear()
        box.antenna_busy = 1  # pierwsze GET po zmianie zgłasza busy
        r = await client.post(path, json={"active": "external", "trial_id": 0})
        assert r.status == 200 and (await r.json())["ok"]
        expected = {"active": "external", "pending": False, "remaining_s": 0}
        assert (await (await client.get("/api/radios")).json())["boxes"][0]["antenna"] == expected
        assert "trial_id" not in json.dumps(svc.view())
        token = svc.store.radios[BOX_ID].token
        assert [p for _, p, _ in box.requests] == [
            "/api/status", "/api/antenna", "/api/status", "/api/status", "/api/antenna/confirm", "/api/status",
        ]
        assert all(auth == f"Bearer {token}" for method, _, auth in box.requests if method == "POST")
        assert not svc.busy
    finally:
        await client.close()


async def test_antenna_rejects_unsupported_busy_and_unpinned(tmp_path, box):
    svc = await adopted(tmp_path, box)
    with pytest.raises(radios.RadioError, match="brak obsługi anteny"):
        await svc.set_antenna(BOX_ID, "external")
    box.antenna = {"active": "internal", "pending": False, "remaining_s": 0, "trial_id": 0}
    box.chip = "esp32c5"
    with pytest.raises(radios.RadioError, match="brak obsługi anteny"):
        await svc.set_antenna(BOX_ID, "external")
    box.chip = "esp32c6"
    svc.busy[BOX_ID] = "OTA"
    with pytest.raises(radios.RadioError, match="trwa operacja"):
        await svc.set_antenna(BOX_ID, "external")
    assert svc.busy.pop(BOX_ID) == "OTA"
    svc.store.radios[BOX_ID].cert_sha256 = "12" * 32
    with pytest.raises(radios.CertificateMismatch):
        await svc.set_antenna(BOX_ID, "external")
    assert not svc.busy and not any("antenna" in p for _, p, _ in box.requests)


@pytest.mark.parametrize("failure", ["mismatch", "timeout", "unsaved"])
async def test_antenna_does_not_confirm_wrong_trial_or_report_unsaved_switch(tmp_path, box, monkeypatch, failure):
    box.antenna = {"active": "internal", "pending": False, "remaining_s": 0, "trial_id": 0}
    svc = await adopted(tmp_path, box)
    if failure == "timeout":
        monkeypatch.setattr(radios, "ANTENNA_TIMEOUT_SEC", 0.2)
        box.antenna_busy = 999
    box.antenna_mismatch = failure == "mismatch"
    box.antenna_save = failure != "unsaved"
    with pytest.raises(radios.RadioError, match={"mismatch": "wygasła", "timeout": "30 s", "unsaved": "trwałej"}[failure]):
        await svc.set_antenna(BOX_ID, "external")
    assert not svc.busy
    assert any(p == "/api/antenna/confirm" for _, p, _ in box.requests) == (failure == "unsaved")
    assert "trial_id" not in json.dumps(svc.view())

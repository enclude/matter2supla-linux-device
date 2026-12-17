# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pudełka radiowe: przejęcie, klient API, przełączanie radia Thread, trasa IPv6, mapa - z atrapą
pudełka (radio_fakes.py). Nic z tego nie było sprawdzane z prawdziwym pudełkiem."""

import asyncio
import json
import logging
import os
import stat

import pytest

from m2s_bridge import host_net, logs, radios, thread_map

from radio_fakes import BOX_ID, OTHER_ID, FakeBox, FakeOtbr, dataset_hex, diagnostics_sample, ota_image


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(radios, "BUSY_DELAY_SEC", 0.01)
    monkeypatch.setattr(radios, "ATTACH_POLL_SEC", 0.01)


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
    assert advert.id == BOX_ID and advert.kind == "thread-br" and advert.api == 1 and advert.port == 8080
    assert advert.addresses[0] == "192.0.2.10"  # IPv4 najpierw
    assert advert.instance == "Matter2Supla Radio d4e5f6"
    assert (advert.network_name, advert.ext_panid, advert.channel) == ("Dom", "1122334455667788", 15)
    rec["properties"][b"id"] = b"nie-mac"
    assert radios.parse_box_record(rec) is None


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
    rec = FakeBox().record(port=80, api="2")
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
    # potwierdzenie było zapytaniem z tokenem, po zapisaniu tokenu
    assert box.requests[-1][:2] == ("GET", "/api/claim") and box.requests[-1][2] == f"Bearer {token}"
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
    await radios.BoxClient("127.0.0.1", box.port).claim()  # cudze przejęcie wstępne
    state = await radios.BoxClient("127.0.0.1", box.port).claim_state()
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
    await radios.BoxClient("127.0.0.1", box.port).claim()
    assert "claim_pending" not in await radios.BoxClient("127.0.0.1", box.port).claim_state()
    await svc.check_token(BOX_ID)
    assert svc.problems[BOX_ID] == "token_rejected"  # brak pola = false: zachowanie jak dotąd


async def test_diagnostics_401_during_pending_claim(tmp_path, box):
    svc = await adopted(tmp_path, box)
    svc.store.thread_radio = BOX_ID
    box.unclaim()
    await radios.BoxClient("127.0.0.1", box.port).claim()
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
        async with session.get(f"http://127.0.0.1:{box.port}/api/thread/form") as response:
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
    await box.stop()
    await svc.refresh_status(BOX_ID, now=svc._started_at + 10)
    assert BOX_ID not in svc.problems  # krótka przerwa nie jest alarmem
    await svc.refresh_status(BOX_ID, now=svc._started_at + 1000)
    assert svc.problems[BOX_ID] == "missing" and events == ["missing"]
    assert not svc.view()["boxes"][0]["reachable"]
    # pudełko wraca pod nowym adresem (port) - zapamiętane po id
    await box.start()
    svc.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
    assert svc.store.radios[BOX_ID].port == box.port
    await svc.refresh_status(BOX_ID)
    assert events == ["missing", "back"]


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
    client = radios.BoxClient("127.0.0.1", 9, timeout=1)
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
        await radios.BoxClient("127.0.0.1", box.port, "0" * 64).diagnostics()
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

async def make_web(tmp_path, password=None):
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
    client = TestClient(TestServer(create_app(manager, password)))
    await client.start_server()
    return manager, client


async def test_web_routes(tmp_path, box):
    manager, client = await make_web(tmp_path)
    try:
        manager.radios.on_record(radios.SERVICE_TYPE, box.record()["name"], box.record())
        view = await (await client.get("/api/radios")).json()
        assert view["boxes"][0]["id"] == BOX_ID and not view["boxes"][0]["ours"]
        state = await (await client.get("/api/state")).json()
        assert state["radios"]["api_version"] == radios.API_VERSION

        r = await client.post(f"/api/radios/{BOX_ID}/adopt", json={})
        assert r.status == 200, await r.text()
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
        properties={"id": "0123456789ab", "kind": "thread-br", "api": "1", "claimed": "0", "fw": "v0.0.0-test"},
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

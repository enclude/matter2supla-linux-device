# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Dostępność urządzeń Zigbee (zigbee.py): sprawdzanie zasilanych z sieci, nieudana komenda, powrót po
ponownym dołączeniu z odczytem stanu, urządzenia na baterii, rozłożenie pytań w czasie, grupy.

Zegar jest podmieniony (`service.clock`), takty wywołujemy ręcznie (`keepalive_round`); urządzenia są
syntetyczne (zigbee_fakes.py)."""

import asyncio
import json
import time

import pytest

from m2s_bridge import zigbee as zb
from m2s_bridge.config import parse_config, zigbee_key
from m2s_bridge.core import BridgeCore
from m2s_bridge.topics import state_topic
from m2s_bridge.zigbee_model import ZigbeeError, ZigbeeSettings

from zigbee_fakes import (
    BULB2_IEEE,
    BULB_IEEE,
    CONTACT_IEEE,
    MOTION_IEEE,
    PLUG_IEEE,
    FakeGateway,
    bulb_snapshot,
    contact_snapshot,
    factory_for,
    plug_snapshot,
    sleepy_motion_snapshot,
)

T0 = 1_700_000_000.0  # last_seen urządzeń w atrapach
SETTINGS = ZigbeeSettings(radio="znp", path="/dev/zigbee")
RADIO_CHECK_SETTINGS = ZigbeeSettings(radio="znp", path="/dev/zigbee", ping_sec=60, ping_failures=2)
PLUG_STATE = "m2s/zigbee/0011223344556601/1/onoff/state"
PLUG_SET = "m2s/zigbee/0011223344556601/1/onoff/set"
PLUG_DEVICE = {"name": "plug_zb", "transport": "zigbee", "ieee": PLUG_IEEE, "endpoint": 1, "type": "onoff", "supla_channel": 0}


class Recorder:
    def __init__(self):
        self.published = []

    async def __call__(self, topic, payload, retain):
        self.published.append((topic, payload))

    def values(self, topic):
        return [p for t, p in self.published if t == topic]

    def last(self, topic):
        values = self.values(topic)
        return values[-1] if values else None


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def no_background_ticks(monkeypatch):
    monkeypatch.setattr(zb, "KEEPALIVE_TICK_SEC", 3600.0)  # takty tylko ręcznie


@pytest.fixture
def data_dir(tmp_path):
    (tmp_path / "setup.json").write_text(json.dumps({"mode": "new", "channel": 20}))
    return tmp_path


async def start(data_dir, snapshots, devices=(PLUG_DEVICE,), settings=SETTINGS):
    recorder = Recorder()
    core = BridgeCore(parse_config({"devices": list(devices)}), recorder)
    gateway = FakeGateway(snapshots)
    service = zb.ZigbeeService(settings, core, data_dir, factory_for(gateway))
    clock = Clock(T0 + 5)
    service.clock = clock
    service.ping_spacing = 0.0
    service.refresh_delay = 0.0
    task = asyncio.create_task(service.run())
    async with asyncio.timeout(2):
        while service.state != "running":
            await asyncio.sleep(0.01)
    return core, recorder, gateway, service, clock, task


async def settle():
    await asyncio.sleep(0.15)  # pytania w osobnych zadaniach + publikacja po 50 ms


async def stop(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def tick(service, clock, at):
    clock.now = at
    started = service.keepalive_round()
    if started:
        await settle()
    return started


async def test_unplugged_mains_device_goes_offline_after_four_missed_pings(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    plug = gateway.devices[PLUG_IEEE]
    basic = plug.cluster(1, 0)
    assert '"state": 1' in recorder.last(PLUG_STATE)
    start_at = clock.now
    assert await tick(service, clock, start_at + 179) == []  # po starcie najpierw cisza `ping_sec`
    assert [ieee for ieee, _ in await tick(service, clock, start_at + 180)] == [PLUG_IEEE]
    assert basic.reads == [[0]]  # ZCLVersion z klastra Basic
    assert service._health[PLUG_IEEE].failures == 0
    plug.last_seen = clock.now  # odpowiedź odświeża last_seen w zigpy

    plug.unplug()
    unplugged_at = clock.now
    for failures, offset in enumerate((180, 270, 360, 450), start=1):
        assert await tick(service, clock, unplugged_at + offset - 1) == []
        assert [ieee for ieee, _ in await tick(service, clock, unplugged_at + offset)] == [PLUG_IEEE]
        assert service._health[PLUG_IEEE].failures == failures
        if failures < 4:
            assert recorder.last(PLUG_STATE) == '{"state": 1}'
    offline_at = clock.now
    assert recorder.last(PLUG_STATE) == '{"state": -1}'
    assert service.status()["availability"]["offline"] == [PLUG_IEEE]
    assert service.device_info(zigbee_key(PLUG_IEEE))["available"] is False
    assert await tick(service, clock, offline_at + 59) == []
    assert [ieee for ieee, _ in await tick(service, clock, offline_at + 60)] == [PLUG_IEEE]
    # komenda do niedostępnego urządzenia jest odrzucona od razu (i panel dostaje błąd)
    assert not await core.send_command(core.devices[0], "On")
    await stop(task)


async def test_offline_probes_back_off_and_stop_retrying_until_return(data_dir, monkeypatch):
    _, _, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    plug = gateway.devices[PLUG_IEEE]
    cluster = plug.cluster(1, 0)
    read = cluster.read_attributes
    attempts = []

    async def record(*args, **kwargs):
        attempts.append(kwargs.get("retries"))
        return await read(*args, **kwargs)

    monkeypatch.setattr(cluster, "read_attributes", record)
    plug.unplug()
    now = clock.now
    for delay in (180, 90, 90, 90, 60, 120, 240, 300, 300):
        now += delay
        assert await tick(service, clock, now - 1) == []
        assert await tick(service, clock, now) == [(PLUG_IEEE, 0)]
    assert attempts == [None] * 4 + [0] * 5
    service._alive(PLUG_IEEE, refresh=False)
    await settle()
    assert not service._health[PLUG_IEEE].offline
    assert service._health[PLUG_IEEE].failures == 0
    assert await tick(service, clock, now + 180) == [(PLUG_IEEE, 0)]
    assert attempts[-1] is None
    await stop(task)


async def test_silent_but_answering_device_stays_available(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    for index in range(1, 6):
        await tick(service, clock, T0 + 5 + 180 * index)
        gateway.devices[PLUG_IEEE].last_seen = clock.now
    assert len(gateway.devices[PLUG_IEEE].cluster(1, 0).reads) == 5
    assert all(p != '{"state": -1}' for p in recorder.values(PLUG_STATE))
    await stop(task)


async def test_device_that_reports_is_never_pinged(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot()])
    for second in range(30, 600, 30):
        gateway.devices[PLUG_IEEE].last_seen = T0 + second  # np. raporty mocy gniazdka
        assert await tick(service, clock, T0 + second + 20) == []
    await stop(task)


async def test_devices_overview_includes_radio_transmission_for_each_device(data_dir):
    core, recorder, gateway, service, clock, task = await start(
        data_dir, [plug_snapshot(), contact_snapshot()])
    overview = {item["ieee"]: item for item in service.devices_overview()}
    assert overview[PLUG_IEEE]["transmission"] is None
    stats = {"failed": 3}
    gateway.application_controller.device_transmission = {PLUG_IEEE: stats}
    overview = {item["ieee"]: item for item in service.devices_overview()}
    assert overview[PLUG_IEEE]["transmission"] == stats
    assert overview[CONTACT_IEEE]["transmission"] is None
    await stop(task)


async def test_failed_commands_start_pings_but_device_needs_four_misses_to_go_offline(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=False)])
    plug = gateway.devices[PLUG_IEEE]
    plug.unplug()
    for failures in range(1, 5):
        assert not await core.send_command(core.devices[0], "On")
        await settle()
        assert plug.cluster(1, 0).reads == [[0]] * failures  # pytanie bez czekania na takt
        assert service._health[PLUG_IEEE].failures == failures
        if failures < 4:
            assert recorder.last(PLUG_STATE) == '{"state": 0}'
    assert recorder.last(PLUG_STATE) == '{"state": -1}'
    assert "brak odpowiedzi" in service.status()["tx_failures"][0]["error"]
    await stop(task)


async def test_failed_command_during_radio_link_break_does_not_mark_device(data_dir):
    """Pudełko z koordynatorem w trakcie ponownego połączenia: brak odpowiedzi urządzenia się nie liczy."""
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=False)])
    app = gateway.application_controller
    link = {"ok": False}

    async def radio_link_ok():
        return link["ok"]

    app.radio_link_ok = radio_link_ok
    plug = gateway.devices[PLUG_IEEE]
    plug.unplug()
    assert not await core.send_command(core.devices[0], "On")
    await settle()
    assert plug.cluster(1, 0).reads == [[0]]
    assert service._health[PLUG_IEEE].failures == 0
    assert recorder.last(PLUG_STATE) == '{"state": 0}'  # bez „offline”
    link["ok"] = True  # łącze wróciło - teraz brak odpowiedzi to już urządzenie
    assert not await core.send_command(core.devices[0], "On")
    await settle()
    assert service._health[PLUG_IEEE].failures == 1
    assert recorder.last(PLUG_STATE) == '{"state": 0}'
    await stop(task)


async def test_failed_command_with_answering_device_keeps_it_available(data_dir):
    # np. chwilowe zakłócenie: komenda nie doszła, ale urządzenie odpowiada na pytanie
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=False)])
    plug = gateway.devices[PLUG_IEEE]
    plug.cluster(1, 6).fail = RuntimeError("MAC_CHANNEL_ACCESS_FAILURE")
    await core.handle_mqtt(PLUG_SET, b"ON")
    await settle()
    assert plug.cluster(1, 0).reads == [[0]]
    assert recorder.last(PLUG_STATE) == '{"state": 0}'  # faktyczny stan, nie przewidywany
    # odmowa urządzenia (odpowiedź z błędem) to też znak życia - bez sprawdzania
    plug.cluster(1, 6).fail = None
    plug.cluster(1, 6).status = "UNSUP_CLUSTER_COMMAND"
    with pytest.raises(ZigbeeError):
        await service.device_command(zigbee_key(PLUG_IEEE), 1, 6, "On")
    await settle()
    assert plug.cluster(1, 0).reads == [[0]]
    await stop(task)


async def test_failed_write_or_read_also_counts(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    gateway.devices[PLUG_IEEE].unplug()
    with pytest.raises(ZigbeeError):
        await service.write_attribute(zigbee_key(PLUG_IEEE), "1/6/16387", 1)
    await settle()
    assert service._health[PLUG_IEEE].failures == 1
    assert recorder.last(PLUG_STATE) == '{"state": 1}'
    await stop(task)


async def test_rejoin_after_power_return_reads_true_state(data_dir, caplog):
    # Scenariusz z próby na sprzęcie: żarówka krótko bez prądu (łącznik nie zdążył uznać jej za niedostępną),
    # po powrocie zasilania StartUpOnOff ją zgasił, a zigpy zapisał tylko „Device ... joined the network”.
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    onoff = gateway.devices[PLUG_IEEE].cluster(1, 6)
    assert '"state": 1' in recorder.last(PLUG_STATE)
    onoff.device[0] = 0  # stan w samym urządzeniu, pamięć zigpy nadal mówi „włączone”
    with caplog.at_level("INFO", logger="m2s_bridge.zigbee"):
        gateway.application_controller.handle_join(nwk=0x2B3C, ieee=PLUG_IEEE, parent_nwk=None)
        await settle()
    assert gateway.application_controller.joins == [(0x2B3C, PLUG_IEEE, True)]  # zigpy dalej robi swoje
    assert onoff.reads == [[0]]
    assert recorder.last(PLUG_STATE) == '{"state": 0}'
    assert "stan odczytany po ponownym dołączeniu" in caplog.text
    # samo ustalanie adresu (handle_rejoin=False) to nie powrót urządzenia
    gateway.application_controller.handle_join(nwk=0x2B3C, ieee=PLUG_IEEE, parent_nwk=None, handle_rejoin=False)
    await settle()
    assert onoff.reads == [[0]]
    await stop(task)


async def test_offline_device_returns_with_fresh_state_on_announce(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    plug = gateway.devices[PLUG_IEEE]
    plug.unplug()
    for offset in (180, 270, 360, 450):
        await tick(service, clock, T0 + 5 + offset)
    assert recorder.last(PLUG_STATE) == '{"state": -1}'
    published = len(recorder.published)
    plug.plug_in()
    plug.cluster(1, 6).device[0] = 0  # po powrocie zasilania zgaszone
    gateway.application_controller.frame(PLUG_IEEE, profile=0, cluster=zb.ZDO_DEVICE_ANNCE)
    await settle()
    after = [p for t, p in recorder.published[published:] if t == PLUG_STATE]
    assert after == ['{"state": 0}']  # od razu prawdziwy stan, bez chwilowego „włączone” z pamięci
    assert service.status()["availability"]["offline"] == []
    await stop(task)


async def test_any_frame_brings_offline_device_back(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    plug = gateway.devices[PLUG_IEEE]
    plug.unplug()
    for offset in (180, 270, 360, 450):
        await tick(service, clock, T0 + 5 + offset)
    assert recorder.last(PLUG_STATE) == '{"state": -1}'
    plug.plug_in()
    gateway.application_controller.frame(PLUG_IEEE)  # zwykły raport
    await settle()
    assert recorder.last(PLUG_STATE) == '{"state": 1}'
    # ramki urządzeń w dobrym stanie nie kosztują nic (bez odczytów)
    reads = len(plug.cluster(1, 6).reads)
    gateway.application_controller.frame(PLUG_IEEE)
    await settle()
    assert len(plug.cluster(1, 6).reads) == reads
    await stop(task)


async def test_battery_device_is_never_pinged(data_dir):
    devices = [{"name": "drzwi", "transport": "zigbee", "ieee": CONTACT_IEEE, "endpoint": 1, "type": "contact", "supla_channel": 0}]
    core, recorder, gateway, service, clock, task = await start(data_dir, [contact_snapshot()], devices)
    sensor = gateway.devices[CONTACT_IEEE]
    sensor.unplug()
    for hour in range(1, 6):
        assert await tick(service, clock, T0 + 3600 * hour) == []
    assert all(not c.reads for c in sensor.clusters())
    assert service.snapshot(zigbee_key(CONTACT_IEEE))["available"] is True  # o baterii decyduje czas zha
    await stop(task)


async def test_pings_are_staggered_capped_and_oldest_first(data_dir):
    snapshots = []
    for index in range(8):
        snapshot = plug_snapshot()
        snapshot["ieee"] = f"00:11:22:33:44:55:77:{index:02x}"
        snapshot["last_seen"] = T0 - index  # ostatni najdłużej milczy
        snapshots.append(snapshot)
    core, recorder, gateway, service, clock, task = await start(data_dir, snapshots, devices=())
    clock.now = T0 + 200
    service._started_at = 0.0  # łącznik działa od dawna - liczy się tylko last_seen
    service.ping_spacing = 1.0
    started = service.keepalive_round()
    assert [delay for _, delay in started] == [0.0, 1.0, 2.0, 3.0, 4.0]  # najwyżej 5 na takt, co sekundę
    assert [ieee[-2:] for ieee, _ in started] == ["07", "06", "05", "04", "03"]
    assert len(service.keepalive_round()) == 3  # pozostałe w następnym takcie, trwające pytania pominięte
    assert service.keepalive_round() == []
    assert service.ping_interval(10) == 180 and service.ping_interval(200) == 200  # 1 s na urządzenie
    await stop(task)


async def test_at_most_two_pings_in_flight(data_dir):
    snapshots = []
    for index in range(5):
        snapshot = plug_snapshot()
        snapshot["ieee"] = f"00:11:22:33:44:55:77:{index:02x}"
        snapshots.append(snapshot)
    core, recorder, gateway, service, clock, task = await start(data_dir, snapshots, devices=())
    gate = asyncio.Event()
    in_flight, peak = 0, 0

    async def slow_read(attributes, allow_cache=False, **kwargs):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await gate.wait()
        in_flight -= 1
        return {}, {}

    for device in gateway.devices.values():
        device.cluster(1, 0).read_attributes = slow_read
    clock.now += 180
    assert len(service.keepalive_round()) == 5
    await asyncio.sleep(0.05)
    assert peak == zb.PING_CONCURRENCY == 2
    gate.set()
    await settle()
    assert in_flight == 0 and peak == 2
    await stop(task)


async def test_ping_disabled_keeps_library_behaviour(data_dir):
    settings = ZigbeeSettings(radio="znp", path="/dev/zigbee", ping_sec=0)
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot()], settings=settings)
    plug = gateway.devices[PLUG_IEEE]
    plug.unplug()
    assert await tick(service, clock, T0 + 3600) == []
    assert not await core.send_command(core.devices[0], "On")
    await settle()
    assert plug.cluster(1, 0).reads == []
    assert '"state": 1' in recorder.last(PLUG_STATE)
    assert service.status()["availability"]["ping_interval_sec"] is None
    await stop(task)


async def test_group_stays_available_while_one_light_answers(data_dir):
    group = {
        "name": "salon", "type": "light_group", "supla_channel": 0,
        "members": [{"ieee": BULB_IEEE, "endpoint": 1}, {"ieee": BULB2_IEEE, "endpoint": 1}],
    }
    core, recorder, gateway, service, clock, task = await start(
        data_dir, [bulb_snapshot(BULB_IEEE), bulb_snapshot(BULB2_IEEE)], devices=(group,),
    )
    topic = state_topic("m2s", core.devices[0])
    assert not recorder.last(topic).startswith("-1")
    gateway.devices[BULB_IEEE].unplug()
    start_at = clock.now
    for offset in (180, 270, 360, 450):
        await tick(service, clock, start_at + offset)
    assert service.status()["availability"]["offline"] == [BULB_IEEE]
    assert not recorder.last(topic).startswith("-1")  # druga żarówka odpowiada - grupa dostępna
    assert await core.send_command(core.devices[0], "Off")
    assert gateway.devices[BULB2_IEEE].cluster(1, 6).calls == [("off", {})]
    assert gateway.devices[BULB_IEEE].cluster(1, 6).calls == []  # niedostępna nie dostaje komendy
    gateway.devices[BULB2_IEEE].unplug()
    start_at = clock.now
    for offset in (180, 270, 360, 450):
        await tick(service, clock, start_at + offset)
    assert recorder.last(topic).startswith("-1")
    await stop(task)


async def test_listeners_removed_on_shutdown(data_dir):
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot()])
    app = gateway.application_controller
    assert len(app.radio_listeners) == 1 and "handle_join" in app.__dict__
    await stop(task)
    assert app.radio_listeners == [] and "handle_join" not in app.__dict__


async def test_frames_from_unknown_addresses_do_not_grow_health_table(data_dir):
    """R4 L11: ogłoszenia (Device_annce) z dowolnych adresów nie tworzą wpisów; wpisy usuniętych urządzeń znikają."""
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    for i in range(500):
        service._on_frame(f"aa:bb:cc:dd:ee:{i // 256:02x}:{i % 256:02x}:01", 0, zb.ZDO_DEVICE_ANNCE)
    assert set(service._health) <= {PLUG_IEEE}
    service._health["00:00:00:00:00:00:00:99"] = zb._Health()   # np. po usunięciu urządzenia
    await tick(service, clock, clock.now + 1)
    assert "00:00:00:00:00:00:00:99" not in service._health
    service._on_frame(PLUG_IEEE, 0, zb.ZDO_DEVICE_ANNCE)          # znane urządzenie - jak dotąd
    assert PLUG_IEEE in service._health
    await stop(task)


async def test_radio_that_stopped_transmitting_is_reconnected(data_dir, monkeypatch):
    """Radio „działa”, ale nic nie wysyła ani nie odbiera (płytka ot_rcp zresetowana pod serwerem Ziggurat):
    wszystkie urządzenia zasilane z sieci niedostępne i żadnej ramki od RADIO_STALL_SEC - łącznik łączy się
    z radiem od nowa, ponawia coraz rzadziej, a panel dostaje ostrzeżenie do pierwszej ramki."""
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, recorder, gateway, service, clock, task = await start(
        data_dir, [plug_snapshot(on=True)], settings=RADIO_CHECK_SETTINGS)
    started = clock.now
    gateway.application_controller.radio_alive = False   # samo radio też nie odpowiada
    gateway.devices[PLUG_IEEE].unplug()
    await tick(service, clock, started + 60)
    await tick(service, clock, started + 90)
    assert service._health[PLUG_IEEE].offline
    assert service.radio_stalled(started + zb.RADIO_STALL_SEC - 1) is None   # jeszcze za krótko
    await tick(service, clock, started + zb.RADIO_STALL_SEC)
    async with asyncio.timeout(2):
        while not gateway.stopped or service.state != "running":
            await asyncio.sleep(0.01)
    assert service.radio_stalls == 1 and service.restarts == 1
    warning = service.status()["radio_restart"]
    assert warning["attempt"] == 1 and not warning["recovered"] and "ponowne połączenie z radiem" in warning["message"]
    assert "nie odpowiada na pytanie" in warning["message"]
    # Po ponownym połączeniu radio dalej milczy: kolejna próba dopiero po RADIO_RETRY_MIN_SEC, potem dwa razy rzadziej.
    restarted = clock.now
    for at in (restarted + 60, restarted + 90, restarted + zb.RADIO_RETRY_MIN_SEC - 1):
        await tick(service, clock, at)
    assert service.restarts == 1
    assert service.radio_check(restarted + zb.RADIO_RETRY_MIN_SEC) is True
    assert service._radio_next == restarted + zb.RADIO_RETRY_MIN_SEC + 2 * zb.RADIO_RETRY_MIN_SEC
    async with asyncio.timeout(2):
        while service.restarts < 2 or service.state != "running":
            await asyncio.sleep(0.01)
    # Ramka od urządzenia: radio odbiera - koniec ostrzeżenia i licznika prób.
    gateway.application_controller.frame(PLUG_IEEE)
    assert service.radio_stalls == 0 and service.status()["radio_restart"]["recovered"] is True
    await stop(task)


async def test_radio_is_not_reconnected_while_some_device_answers_or_network_is_open(data_dir, monkeypatch):
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, recorder, gateway, service, clock, task = await start(
        data_dir, [plug_snapshot(on=True), bulb_snapshot(BULB_IEEE)], settings=RADIO_CHECK_SETTINGS)
    started = clock.now
    gateway.devices[PLUG_IEEE].unplug()
    for at in (60, 90, 120, zb.RADIO_STALL_SEC, zb.RADIO_STALL_SEC + 60):
        await tick(service, clock, started + at)
        gateway.devices[BULB_IEEE].last_seen = clock.now   # żarówka odpowiada na pytania
    assert service._health[PLUG_IEEE].offline and not service._health[BULB_IEEE].offline
    assert service.radio_stalled(clock.now + 3600) is None and service.restarts == 0
    gateway.devices[BULB_IEEE].unplug()
    for at in (zb.RADIO_STALL_SEC + 120, zb.RADIO_STALL_SEC + 150):
        await tick(service, clock, started + at)
    assert service.radio_stalled(clock.now) is not None
    service.permit_until = time.monotonic() + 60   # parowanie w toku: nie przerywamy
    assert service.radio_check(clock.now) is False and service.restarts == 0
    await stop(task)


async def test_silent_devices_with_answering_radio_are_not_a_radio_failure(data_dir, monkeypatch):
    """Jedyne urządzenie zasilane z sieci wyjęte z prądu: wszystko milczy, ale radio odpowiada na pytanie -
    łącznik nie łączy się z radiem od nowa i nie pokazuje ostrzeżenia „Radio Zigbee nie nadaje”."""
    monkeypatch.setattr(zb, "RETRY_MIN_SEC", 0.01)
    core, recorder, gateway, service, clock, task = await start(
        data_dir, [plug_snapshot(on=True)], settings=RADIO_CHECK_SETTINGS)
    started = clock.now
    gateway.devices[PLUG_IEEE].unplug()
    for at in (60, 90, zb.RADIO_STALL_SEC):
        await tick(service, clock, started + at)
    async with asyncio.timeout(2):
        while service.radio_probe is None:
            await asyncio.sleep(0.01)
    assert gateway.application_controller.watchdog_feeds >= 1
    assert service.restarts == 0 and not gateway.stopped and service.radio_restart is None
    status = service.status()
    assert "radio odpowiada" in status["radio_probe"]["message"]
    # Następne sprawdzenie dopiero po RADIO_RETRY_MIN_SEC.
    assert service.radio_check(clock.now + 60) is False
    await stop(task)


def test_restart_hint_follows_mode(monkeypatch):
    monkeypatch.setenv("M2S_ZIGBEE_SERVICES", "zigbee-serial  ziggurat")
    service = zb.ZigbeeService(ZigbeeSettings(radio="ziggurat", path="ws://127.0.0.1:9999"), core=None)
    assert service.restart_hint() == "docker compose restart zigbee-serial ziggurat bridge"
    monkeypatch.delenv("M2S_ZIGBEE_SERVICES")
    service = zb.ZigbeeService(ZigbeeSettings(radio="znp", path="/dev/zigbee"), core=None)
    assert service.restart_hint() == "docker compose restart bridge"
    service = zb.ZigbeeService(ZigbeeSettings(radio="m2s-ncp", path="box:///config/radios.json"), core=None)
    assert "pudełko" in service.restart_hint()


async def test_long_pairing_window_is_renewed_and_can_be_closed(data_dir, monkeypatch):
    """Okno parowania dłuższe niż jedno otwarcie w Zigbee (254 s): łącznik otwiera sieć ponownie przed końcem;
    zamknięcie z panelu przerywa przedłużanie."""
    monkeypatch.setattr(zb, "PERMIT_STEP_SEC", 1)
    monkeypatch.setattr(zb, "PERMIT_RENEW_BEFORE_SEC", 0)
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    app = gateway.application_controller
    await service.permit(3)
    assert app.permits == [1] and 2 <= service.status()["permit_left"] <= 3
    await asyncio.sleep(1.3)
    assert app.permits == [1, 1]
    await service.permit(0)
    assert app.permits[-1] == 0 and service.status()["permit_left"] == 0
    await asyncio.sleep(1.2)
    assert app.permits[-1] == 0   # przedłużanie zatrzymane
    assert zb.PERMIT_DEFAULT_SEC == 300
    await stop(task)


async def test_pairing_window_renewed_once_not_every_second(data_dir, monkeypatch):
    """Okno 300 s = otwarcie 254 s + jedno przedłużenie na resztę. Łącznik przedłużał potem co sekundę
    (zostało 25 s, 24 s, ...), bo końcówka okna była krótsza niż zapas przed końcem otwarcia."""
    monkeypatch.setattr(zb, "PERMIT_STEP_SEC", 3)
    monkeypatch.setattr(zb, "PERMIT_RENEW_BEFORE_SEC", 2)
    core, recorder, gateway, service, clock, task = await start(data_dir, [plug_snapshot(on=True)])
    app = gateway.application_controller
    await service.permit(4)
    await asyncio.sleep(3.6)
    assert app.permits == [3, 3]  # jedno przedłużenie, sięga końca okna
    assert service._permit_task is None or service._permit_task.done()
    await stop(task)


async def test_identify_on_join_failure_is_logged_not_unhandled(caplog):
    """Mignięcie po sparowaniu do uśpionego pilota kończyło się „Task exception was never retrieved”."""
    import gc
    import logging

    zb_exceptions = pytest.importorskip("zigpy.exceptions")

    class Gw:
        def __init__(self):
            self.loop = asyncio.get_running_loop()

        def async_create_task(self, target, name=None, eager_start=False):
            return self.loop.create_task(target, name=name)

    async def fails():
        raise zb_exceptions.DeliveryError("pudełko Zigbee: nadanie nieudane")

    gw = Gw()
    zb.quiet_identify_on_join(gw)
    unhandled = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: unhandled.append(ctx))
    with caplog.at_level(logging.INFO, logger="m2s_bridge.zigbee"):
        task = gw.async_create_task(fails(), name="(0x0AA1,TRADFRI on/off switch) trigger_effect identify")
        await asyncio.sleep(0.01)
        assert task.done()
        del task
        gc.collect()
        await asyncio.sleep(0)
    assert not unhandled
    assert "mignięcie po sparowaniu ((0x0AA1,TRADFRI on/off switch)) nie doszło" in caplog.text


def test_retry_cap_short_for_network_box():
    """Po dłuższej przerwie Wi-Fi pudełka łącznik czekał do 120 s na kolejną próbę."""
    box = zb.ZigbeeService(ZigbeeSettings(radio="m2s-ncp", path="box:///config/radios.json"), core=None)
    usb = zb.ZigbeeService(ZigbeeSettings(radio="znp", path="/dev/zigbee"), core=None)
    assert box.retry_max_sec() <= 15
    assert usb.retry_max_sec() == zb.RETRY_MAX_SEC


class _RemoteZdo:
    """ZDO pilota: śpi przez pierwsze `asleep` zapytań, potem odpowiada i trzyma tablicę powiązań."""

    def __init__(self, ieee, coordinator, asleep=2):
        from zigpy.zdo.types import Binding, MultiAddress

        self.asleep = asleep
        self.calls = []
        self.table = [Binding(SrcAddress=ieee, SrcEndpoint=1, ClusterId=6,
                              DstAddress=MultiAddress(addrmode=3, ieee=coordinator, endpoint=1))]

    async def request(self, command, *args):
        from zigpy.zdo.types import Binding, ZDOCmd

        self.calls.append(command)
        if self.asleep:
            self.asleep -= 1
            await asyncio.sleep(10)
        if command == ZDOCmd.Mgmt_Bind_req:
            return [0, len(self.table), args[0], self.table[args[0]:]]
        src, ep, cluster, dst = args
        entry = Binding(SrcAddress=src, SrcEndpoint=ep, ClusterId=cluster, DstAddress=dst)
        if command == ZDOCmd.Bind_req:
            self.table.append(entry)
        else:
            self.table = [e for e in self.table if e.serialize() != entry.serialize()]
        return [0]


async def test_remote_bound_to_coordinator_group(monkeypatch):
    """Pilot IKEA: przyciski na grupę 0 nie dochodzą (stos jej nie przyjmuje) - klastry OnOff i LevelControl
    wiązane z grupą 0x0385, koordynator w tej grupie, zdublowane powiązanie unicast usunięte."""
    types = pytest.importorskip("zigpy.types")
    from types import SimpleNamespace

    monkeypatch.setattr(zb, "REMOTE_BIND_TRY_SEC", 0.05)
    coordinator, remote = types.EUI64.convert("00:12:4b:00:00:00:00:01"), types.EUI64.convert("00:12:4b:00:00:00:00:02")
    groups = []

    async def add_to_group(group, name=None):
        groups.append(group)

    app = SimpleNamespace(_device=SimpleNamespace(add_to_group=add_to_group),
                          state=SimpleNamespace(node_info=SimpleNamespace(ieee=coordinator)))
    zdo = _RemoteZdo(remote, coordinator)
    zdev = SimpleNamespace(ieee=remote, zdo=zdo, endpoints={
        0: SimpleNamespace(), 1: SimpleNamespace(in_clusters={0: None, 1: None}, out_clusters={3: None, 6: None, 8: None})})
    assert zb.is_controller(zdev)
    service = zb.ZigbeeService(ZigbeeSettings(radio="m2s-ncp", path="box:///config/radios.json"), core=None)
    service.gateway = SimpleNamespace(application_controller=app)
    lines = await service.bind_remote(zdev)
    assert groups == [zb.REMOTE_GROUP]
    targets = {(int(e.ClusterId), int(e.DstAddress.addrmode)) for e in zdo.table}
    assert targets == {(6, 1), (8, 1)}  # obie na grupę, unicast do koordynatora usunięty
    assert any("klaster 0x0006 -> grupa 0x0385: ok" in line for line in lines)
    assert any("usunięte powiązanie" in line for line in lines)
    # Pilot, który nie budzi się wcale: czytelna informacja zamiast wyjątku.
    monkeypatch.setattr(zb, "REMOTE_BIND_WINDOW_SEC", 0.3)
    zdev.zdo = _RemoteZdo(remote, coordinator, asleep=1000)
    lines = await service.bind_remote(zdev)
    assert any("brak odpowiedzi" in line for line in lines)


def test_bind_results_shown_at_info(caplog):
    import logging

    zb.show_bind_results()
    logger = logging.getLogger("zha.zigbee.cluster_config")
    with caplog.at_level(logging.INFO):
        logger.debug("[%s] Failed to bind cluster %s: %s", "aa", "on_off", "timeout")
        logger.debug("[%s] Failed to read attributes %s from cluster %s: %s", "aa", [], "basic", "x")
    assert "Failed to bind cluster on_off" in caplog.text and "Failed to read" not in caplog.text
    assert all(r.levelname == "INFO" for r in caplog.records if "bind" in r.getMessage())


# --- czujnik IAS, który zasnął w trakcie rozpoznania -------------------------------------------------

MOTION_DEVICE = {"name": "pir", "transport": "zigbee", "ieee": MOTION_IEEE, "endpoint": 1, "type": "motion", "supla_channel": 0}
MOTION_STATE = "m2s/zigbee/0011223344556606/1/motion/state"


async def test_sleepy_ias_sensor_is_read_when_it_wakes_up(data_dir):
    snapshot = sleepy_motion_snapshot()
    snapshot["model"] = "Motion Z"  # model spoza tabeli: rodzaj wyłącznie z odczytu
    core, recorder, gateway, service, clock, task = await start(data_dir, [snapshot], [MOTION_DEVICE])
    ready = []

    async def on_ready(node_id, joined_now):
        ready.append((node_id, joined_now))

    service.on_ready = on_ready
    device = gateway.devices[MOTION_IEEE]
    zone, power = device.cluster(1, 0x0500), device.cluster(1, 0x0001)
    zone.device.update({1: 0x000D, 2: 1})
    power.device[0x21] = 150
    await settle()
    assert zone.reads == []  # śpiącego czujnika nie pytamy

    zone.read_fail = TimeoutError()
    gateway.application_controller.frame(MOTION_IEEE)
    gateway.application_controller.frame(MOTION_IEEE)  # kolejne ramki w tej samej chwili bez drugiego pytania
    await settle()
    assert zone.reads == [[1, 2]] and ready == []

    zone.read_fail = None
    clock.now += zb.PING_TIMEOUT_SEC + zb.IAS_READ_GAP_SEC
    gateway.application_controller.frame(MOTION_IEEE)
    await settle()
    assert len(zone.reads) == 2 and power.reads == [[0x21]]
    assert json.loads(recorder.last(MOTION_STATE)) == {"state": 1}
    assert ready == [(zigbee_key(MOTION_IEEE), False)]

    clock.now += 3600
    gateway.application_controller.frame(MOTION_IEEE)
    await settle()
    assert len(zone.reads) == 2  # typ znany - bez dalszych pytań
    await stop(task)


async def test_ms01_reports_motion_even_when_reads_fail(data_dir):
    _core, recorder, gateway, _service, _clock, task = await start(data_dir, [sleepy_motion_snapshot()], [MOTION_DEVICE])
    zone = gateway.devices[MOTION_IEEE].cluster(1, 0x0500)
    zone.read_fail = TimeoutError()
    for status in (1, 0):
        gateway.application_controller.frame(MOTION_IEEE, cluster=0x0500)
        zone.update_attribute(2, status)  # zha zapisuje tak powiadomienie o zmianie stanu strefy
        await settle()
        assert json.loads(recorder.last(MOTION_STATE)) == {"state": status}
    await stop(task)


async def test_recognised_ias_sensor_is_not_asked(data_dir):
    _core, _recorder, gateway, _service, _clock, task = await start(data_dir, [contact_snapshot()])
    gateway.application_controller.frame(CONTACT_IEEE)
    await settle()
    assert gateway.devices[CONTACT_IEEE].cluster(1, 0x0500).reads == []
    await stop(task)

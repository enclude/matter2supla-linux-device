# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Spina łącznik z prawdziwym brokerem MQTT i matter-server; pilnuje ponownych połączeń."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re

import aiomqtt

from . import energy
from .manager import Manager, ManagerError
from .supla_config import ChannelConflictError, load_lock
from .matter_client import MatterClient, MatterConnectionError, MatterError
from .topics import bridge_status_topic
from .web import start_web

log = logging.getLogger(__name__)

MAX_BACKOFF_SEC = 30.0
# Kontroler jest na tym samym hoście i wraca po kilku sekundach (kopia zapasowa, aktualizacja),
# więc pytamy często - dłuższa przerwa to tylko dłużej niedostępne kanały.
MATTER_MAX_BACKOFF_SEC = 4.0


async def _matter_loop(manager: Manager) -> None:
    core = manager.core
    backoff = 1.0
    while True:
        client = MatterClient(manager.config.matter.url)
        try:
            info = await client.connect()
            nodes = await client.start_listening()
            log.info(
                "połączono z matter-server (%s, schemat %s), węzłów: %d",
                info.get("sdk_version"),
                info.get("schema_version"),
                len(nodes),
            )
            manager.server_info = info
            manager.matter_client = client
            await manager.sync_wifi(client)  # sieć Wi-Fi dla urządzeń Matter over Wi-Fi, przed parowaniem
            await core.matter_connected(client, nodes)
            await manager.auto_add()
            # Po starcie z samego YAML dopiero tutaj znamy opis urządzenia i klaster Identify.
            manager.regenerate_supla()
            backoff = 1.0
            while True:
                event, data = await client.next_event()
                new_attribute = await core.handle_event(event, data)
                if event == "node_event":
                    manager.remotes.matter_event(data)  # naciśnięcia pilotów (klaster Switch)
                elif event in ("node_added", "node_updated"):
                    await manager.auto_add()
                elif new_attribute or event == "node_removed":
                    # Opis po imporcie może uzupełniać się stopniowo. Pojedynczy raport
                    # wystarczy do sterowania, ale nie powinien decydować o trwałym typie kanału.
                    await manager.refresh_runtime()
                elif event == "server_info_updated" and isinstance(data, dict):
                    manager.server_info = data
        except (MatterConnectionError, MatterError) as err:
            log.warning("matter-server: %s - ponowna próba za %.0f s", err, backoff)
        finally:
            manager.matter_client = None
            await client.close()
            await core.matter_disconnected()
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, MATTER_MAX_BACKOFF_SEC)


# Stały temat sterowania urządzeniem, niezależny od prefiksu kanałów.
IDENTIFY_REQUEST = "m2s/bridge/subdevice/identify"
PAIR_REQUEST = "m2s/bridge/zigbee/pair/request"
PAIR_RESULT = "m2s/bridge/zigbee/pair/result"


def _local_broker(manager: Manager) -> bool:
    mqtt = manager.config.mqtt
    return mqtt.host == "127.0.0.1" and mqtt.port == 1883


def _local_zigbee(manager: Manager) -> bool:
    return manager.zigbee is not None and manager.zigbee.enabled and _local_broker(manager)


async def _identify_subdevice(manager: Manager, number: int) -> None:
    """Numer jest lokalnym numerem kanału wybranym przez rozszerzenie SUPLA."""
    try:
        lock = load_lock(manager.supla_output) if manager.supla_output else None
        if not lock or number in lock.held:
            return
        entry = lock.channels.get(number, {})
        if not entry.get("subdevice_id") or entry.get("identify") is not True:
            return
        for dev in manager.config.devices:
            if dev.supla_channel == number and dev.has_node and dev.name == entry.get("name"):
                await manager.identify(dev.name)
                return
    except (ChannelConflictError, ManagerError) as err:
        log.warning("SUPLA: identyfikacja kanału %d niedostępna: %s", number, err)


async def _pair_zigbee(mqtt: aiomqtt.Client, manager: Manager, request_id: str) -> None:
    async def reply(status: str) -> None:
        await mqtt.publish(PAIR_RESULT, f"{request_id} {status}", qos=0, retain=False)

    await manager.cloud_zigbee_join(request_id, reply)


async def _mqtt_loop(mqtt: aiomqtt.Client, manager: Manager, tasks: asyncio.TaskGroup) -> None:
    async for message in mqtt.messages:
        if str(message.topic) == IDENTIFY_REQUEST:
            payload = message.payload
            if (not message.retain and _local_broker(manager) and isinstance(payload, (bytes, bytearray))
                    and re.fullmatch(rb"0|[1-9][0-9]{0,2}", payload)):
                tasks.create_task(_identify_subdevice(manager, int(payload)))
            continue
        if str(message.topic) == PAIR_REQUEST:
            payload = message.payload
            if message.retain or not _local_zigbee(manager) or not isinstance(payload, (bytes, bytearray)):
                continue
            if re.fullmatch(rb"[0-9a-f]{16}", payload):
                tasks.create_task(_pair_zigbee(mqtt, manager, payload.decode("ascii")))
            elif re.fullmatch(rb"[0-9a-f]{16} received", payload):
                manager.cloud_zigbee_received(payload[:16].decode("ascii"))
            continue
        # Komenda Matter może trwać kilka sekund - nie blokujemy odbioru kolejnych.
        tasks.create_task(
            manager.core.handle_mqtt(str(message.topic), message.payload, bool(message.retain))
        )


async def _heartbeat_loop(manager: Manager) -> None:
    while True:
        await asyncio.sleep(manager.config.heartbeat_sec)
        await manager.subscribe_commands()
        await manager.core.publish_all()


async def _energy_loop(manager: Manager) -> None:
    """Historia liczników energii: odczyt co kilka sekund, zapis na dysk rzadko (energy.FLUSH_SEC)."""
    store = manager.energy
    while True:
        await asyncio.sleep(energy.SAMPLE_SEC)
        try:
            manager.record_energy()
            if store.due():
                await asyncio.to_thread(store.flush)
        except Exception:  # historia nie może zatrzymać łącznika
            log.exception("energia: błąd zapisu historii")


SUPLA_STATUS_SEC = 3.0


async def _supla_status_loop(manager: Manager) -> None:
    """Stan rejestracji i raport konfliktu kanałów od supla-device (usunięcie kanału w SUPLA Cloud)."""
    while True:
        await asyncio.sleep(SUPLA_STATUS_SEC)
        try:
            await manager.check_supla_status()
        except Exception:  # błąd odczytu nie może zatrzymać łącznika
            log.exception("supla: błąd odczytu stanu rejestracji")


AUTOMATION_TICK_SEC = 0.1


async def _automation_loop(manager: Manager) -> None:
    """Akcje lokalne zależne od czasu: przytrzymanie przycisku pilota, reguły (progi, ponowienia, wyłączenie po czasie)."""
    while True:
        await asyncio.sleep(AUTOMATION_TICK_SEC)
        try:
            manager.automation_tick()
        except Exception:  # błąd jednej reguły nie może zatrzymać łącznika
            log.exception("akcje lokalne: błąd")


async def _session(manager: Manager) -> None:
    config = manager.config
    status_topic = bridge_status_topic(config.mqtt.topic_prefix)
    async with aiomqtt.Client(
        hostname=config.mqtt.host,
        port=config.mqtt.port,
        username=config.mqtt.username,
        password=config.mqtt.password,
        identifier="m2s-bridge",
        will=aiomqtt.Will(status_topic, "offline", qos=1, retain=True),
    ) as mqtt:
        log.info("połączono z brokerem MQTT %s:%d", config.mqtt.host, config.mqtt.port)
        manager.mqtt = mqtt
        try:
            if _local_broker(manager):
                await mqtt.subscribe(IDENTIFY_REQUEST, qos=0)
            if _local_zigbee(manager):
                await mqtt.subscribe(PAIR_REQUEST, qos=0)
            await mqtt.publish(status_topic, "online", qos=1, retain=True)
            await manager.core.publish_all()  # do czasu połączenia z Matter wszystko jest „niedostępne”
            await manager.subscribe_commands(new_session=True)
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(_matter_loop(manager))
                tasks.create_task(_mqtt_loop(mqtt, manager, tasks))
                tasks.create_task(_heartbeat_loop(manager))
        finally:
            # Czyste zamknięcie nie wyzwala LWT, więc stan „offline” publikujemy sami.
            with contextlib.suppress(Exception):
                async with asyncio.timeout(5):
                    await manager.core.matter_disconnected()
                    await manager.core.publish_offline()  # także kanały wirtualne i urządzenia Zigbee
                    await mqtt.publish(status_topic, "offline", qos=1, retain=True)
            manager.mqtt = None


async def run(manager: Manager, web_password: str | None = None) -> None:
    manager.regenerate_supla()
    web_runner = await start_web(manager, web_password) if manager.config.web.enabled else None
    # Informacja o nowszym wydaniu dla panelu; do wyłączenia przez `update_check: false`.
    update_task = asyncio.create_task(manager.updates.run()) if manager.config.update_check else None
    # Aktualizacje urządzeń: śledzenie zleconej aktualizacji zawsze, codzienne sprawdzanie (tylko informacja)
    # z tym samym wyłącznikiem `update_check`.
    device_update_tasks = [asyncio.create_task(manager.device_updates.run_tracker())]
    if manager.config.update_check:
        device_update_tasks.append(asyncio.create_task(manager.device_updates.run()))
    # Zigbee: codzienne sprawdzanie tylko przy włączonym w panelu sprawdzaniu (domyślnie wyłączone) i `update_check`.
    if manager.zigbee_updates is not None:
        device_update_tasks.append(asyncio.create_task(manager.zigbee_updates.run()))
    # Odciski certyfikatów urządzeń sparowanych wcześniej - do rozpoznania ich po ponownym parowaniu.
    fingerprint_task = asyncio.create_task(manager.collect_fingerprints())
    energy_task = asyncio.create_task(_energy_loop(manager))
    # Odczyty i sterowanie z panelu mają działać również bez Matter i brokera.
    midea_task = asyncio.create_task(manager.midea.run())
    dtsu_task = asyncio.create_task(manager.dtsu.run())
    # Sieć Zigbee działa niezależnie od brokera i kontrolera Matter; błędy radia ponawia sama (zigbee.py).
    zigbee_task = asyncio.create_task(manager.zigbee.run()) if manager.zigbee is not None else None
    # Pudełka radiowe w sieci (mDNS i odczyt stanu); błędy mDNS ponawia samo (radios.py).
    radios_task = asyncio.create_task(manager.radios.run())
    # Akcje lokalne (piloty, reguły) działają także bez brokera MQTT i bez SUPLA Cloud.
    automation_task = asyncio.create_task(_automation_loop(manager))
    supla_status_task = asyncio.create_task(_supla_status_loop(manager))
    notify_task = asyncio.create_task(manager.notify.run())  # wysyłka powiadomień Pushover (tylko gdy skonfigurowane)
    manager.notify.started(manager.updates.current)
    backoff = 1.0
    try:
        while True:
            try:
                await _session(manager)
            except* aiomqtt.MqttError as group:
                log.warning("MQTT: %s - ponowna próba za %.0f s", group.exceptions[0], backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SEC)
    finally:
        if update_task is not None:
            update_task.cancel()
        fingerprint_task.cancel()
        for task in device_update_tasks:
            task.cancel()
        energy_task.cancel()
        automation_task.cancel()
        supla_status_task.cancel()
        notify_task.cancel()
        dtsu_task.cancel()
        midea_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await dtsu_task
        with contextlib.suppress(asyncio.CancelledError):
            await midea_task
        radios_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await radios_task  # zamyka gniazda mDNS
        if manager.zigbee_updates is not None:
            with contextlib.suppress(Exception):
                await manager.zigbee_updates.stop()   # przesyłanie pliku kończy się przed zatrzymaniem radia
        if zigbee_task is not None:
            zigbee_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await zigbee_task  # zatrzymanie radia zapisuje bazę sieci Zigbee
        try:
            manager.energy.close()  # niezapisane kubełki trafiają na dysk przy zatrzymaniu
        except Exception as err:
            log.warning("energia: zapis przy zatrzymaniu nie powiódł się: %s", err)
        if web_runner is not None:
            await web_runner.cleanup()

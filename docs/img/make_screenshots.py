# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Zrzuty ekranu panelu do dokumentacji - panel uruchomiony na przykładowych danych.

Nie łączy się z niczym: prawdziwa aplikacja WWW łącznika dostaje atrapę z gotowym stanem.
Użycie (z katalogu repozytorium, w środowisku z zainstalowanym łącznikiem i Playwright):

    python docs/img/make_screenshots.py [ścieżka-do-chromium] [--only energia,mapa]

`--only` robi tylko wybrane zrzuty (nazwy plików bez przedrostka „panel-” i rozszerzenia,
np. `energia`, `energia-miesiac`, `mapa`) - pozostałe pliki zostają bez zmian.
"""

from __future__ import annotations

import asyncio
import copy
import math
import os
import random
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web
from playwright.async_api import async_playwright

from m2s_bridge import host_net, thread_map
from m2s_bridge import zigbee_model
from m2s_bridge.dtsu import Phase, Reading
from m2s_bridge.energy import EnergyStore
from m2s_bridge.web import create_app

# Przykładowy dziennik kontrolera dla zakładki „Logi” (zmyślone adresy i identyfikatory).
MATTER_LOG = """\
2026-11-26 20:26:22.027 NOTICE Discovery Initiating discovery of node with discriminator 1234
2026-11-26 20:26:24.222 INFO ControllerCommissioner Establish PASE to device VP: 4476+36866
2026-11-26 20:26:28.967 INFO BleChannel Peripheral AA:BB:CC:00:11:22: ATT_MTU still unknown, using the minimum BTP segment size of 20 bytes
2026-11-26 20:26:38.359 INFO PaseClient Paired successfully » ble://AA:BB:CC:00:11:22 3↔3
2026-11-26 20:26:38.374 INFO ControllerCommissioner Start commissioning of node @1:8 into fabric 1
2026-11-26 20:26:38.379 INFO ControllerCommissioner Executing commissioning step 0.1: GetInitialData
2026-11-26 20:26:48.700 INFO ControllerCommissioner Executing commissioning step 7.1: GeneralCommissioning.ArmFailsafe
2026-11-26 20:26:54.445 INFO ControllerCommissioner Executing commissioning step 8.1: GeneralCommissioning.ConfigureRegulatoryInformation
2026-11-26 20:26:59.423 INFO ControllerCommissioner Executing commissioning step 10.1: OperationalCredentials.DeviceAttestation
2026-11-26 20:27:24.552 INFO ControllerCommissioner Device attestation successfully verified with 1 accepted finding(s)
2026-11-26 20:27:24.560 INFO ControllerCommissioner Executing commissioning step 11.1: OperationalCredentials.Certificates
2026-11-26 20:27:45.862 INFO ControllerCommissioner Executing commissioning step 16.3: NetworkCommissioning.Thread
2026-11-26 20:28:12.157 WARN ControllerCommissioner Commissioning channel dropped while configuring the operational network - assuming device is non-concurrent, proceeding to CASE
2026-11-26 20:28:12.158 INFO ControllerCommissioner Executing commissioning step 18.1: Reconnect
2026-11-26 20:28:34.528 INFO ControllerCommissioner Executing commissioning step 20.1: GeneralCommissioning.Complete
2026-11-26 20:28:34.787 NOTICE CommissioningClient Commissioned peer12 as @1:8
"""

OUT = Path(__file__).parent
PORT = 18099
PASSWORD = "przykladowe-haslo"

NOW = time.time()
COMMON = {"transport": "matter", "vendor": "IKEA of Sweden", "last_seen": NOW, "can_identify": True, "groups": []}
PLUG = {**COMMON, "product": "GRILLPLATS Plug", "firmware": "1.4.6"}
BULB_E27 = {**COMMON, "product": "KAJPLATS E27 WS globe 1521lm", "firmware": "1.1.0"}
SENSOR = {**COMMON, "can_identify": False}
ALPSTUGA = {**SENSOR, "product": "ALPSTUGA air quality monitor", "firmware": "1.0.15"}
BULB_GU10 = {**COMMON, "product": "KAJPLATS GU10 WS 575lm", "firmware": "1.1.0"}

DRIVER_ID = str((1 << 64) + 0x00124B000000A05)
STATE = {
    "mqtt_connected": True,
    "matter_connected": True,
    "server": {"version": "matter.js/0.16", "thread_dataset_set": True, "bluetooth": True},
    "wifi": {"ssid": "<sieć-wi-fi>", "password_set": True, "controller_set": True,
             "controller_ssid": "<sieć-wi-fi>", "synced": True, "error": None},
    "auto_add": True,
    "virtual": {"count": 0, "limit": 16},
    "gateway_update": {"current": "0.9.0", "latest": "0.9.1", "available": True,
                       "supported": True, "can_update": True, "release": True,
                       "auto_update": {"enabled": True, "can_change": True, "reason": None}},
    "version": {
        "current": "0.9.0",
        "revision": "4f1c2d7a9b3e5f60718293a4b5c6d7e8f9012345",
        "latest": "0.9.1",
        "update_available": True,
        "url": "https://github.com/enclude/matter2supla-linux-device/releases/tag/v0.9.1",
    },
    "supla": {"server": "svrXX.supla.org", "mail": "<e-mail-konta>"},
    "supla_error": None,
    "devices": [
        {"name": "grillplats_plug_2", "caption": "Gniazdko - biurko", "node_id": "2", "endpoint": 1,
         "type": "onoff", "supla_channel": 0, "state": "on", "caption_linked": False,
         "subdevice_id": 1, "subdevice_channels": [0, 2], **PLUG},
        {"name": "kajplats_e27_3", "caption": "Lampa - salon", "node_id": "3", "endpoint": 1,
         "type": "light_cct", "supla_channel": 1, "state": "on", "caption_linked": False,
         "brightness": 65, "temperature": 30, **BULB_E27},
        {"name": "grillplats_plug_2_meter", "caption": "Gniazdko - biurko - licznik", "node_id": "2",
         "endpoint": 2, "type": "meter", "supla_channel": 2, "state": "measuring", "caption_linked": True,
         "subdevice_id": 1, "subdevice_channels": [0, 2],
         "meter": {"voltage": 236.8, "current": 0.104, "power": 14.6, "energy": 1.273},
         "can_command": False, **{**PLUG, "can_identify": False}},
        {"name": "grupa_1", "caption": "Żyrandol - jadalnia", "node_id": "0", "endpoint": 0,
         "type": "light_group", "supla_channel": 3, "state": "on", "caption_linked": False,
         "brightness": 80, "temperature": 45, "members_available": 2, "can_identify": True,
         "vendor": None, "product": None, "firmware": None, "last_seen": NOW, "groups": [],
         "members": [
             {"node_id": "5", "endpoint": 1, "device": {
                 "name": "kajplats_gu10_ws_575lm_5", "caption": "KAJPLATS GU10 WS 575lm", "node_id": "5", "endpoint": 1,
                 "type": "light_cct", "supla_channel": -1, "state": "on", "caption_linked": False,
                 "brightness": 80, "temperature": 45, **{**BULB_GU10, "groups": ["Żyrandol - jadalnia"]}}},
             {"node_id": "6", "endpoint": 1, "device": {
                 "name": "kajplats_gu10_ws_575lm_6", "caption": "KAJPLATS GU10 WS 575lm", "node_id": "6", "endpoint": 1,
                 "type": "light_cct", "supla_channel": -1, "state": "on", "caption_linked": False,
                 "brightness": 80, "temperature": 45, **{**BULB_GU10, "groups": ["Żyrandol - jadalnia"]}}},
         ]},
        {"name": "grillplats_plug_7", "caption": "Gniazdko - choinka", "node_id": "7", "endpoint": 1,
         "type": "onoff", "supla_channel": 4, "state": "unavailable", "caption_linked": False,
         **{**PLUG, "last_seen": NOW - 3 * 3600, "can_identify": False}},
        {"name": "kajplats_e27_cws_globe_1055lm_14", "caption": "Lampa - sypialnia", "node_id": "14", "endpoint": 1,
         "type": "light_rgb", "supla_channel": 5, "state": "on", "caption_linked": False,
         "can_group": True, "subdevice_id": 2, "subdevice_channels": [5],
         "brightness": 70, "temperature": 40, "mode": "color", "color": "#ff5a1e", "startup": "previous",
         "paired_at": "2026-12-05T17:20:00+01:00",
         **{**COMMON, "product": "KAJPLATS E27 CWS globe 1055lm", "firmware": "1.2.0"}},
        {"name": "klippbok_water_leak_sensor_15_leak", "caption": "Czujnik zalania - łazienka", "node_id": "15",
         "endpoint": 1, "type": "leak", "supla_channel": 6, "state": "measuring",
         "caption_linked": False, "sensor": {"state": 0, "battery": 100}, "can_command": False,
         **{**SENSOR, "product": "KLIPPBOK water leak sensor", "firmware": "1.0.11"}},
        {"name": "timmerflotte_temp_hmd_sensor_16_climate", "caption": "Temperatura - garaż", "node_id": "16",
         "endpoint": 1, "type": "climate", "supla_channel": 7, "state": "measuring",
         "caption_linked": False, "sensor": {"temperature": 22.8, "humidity": 34.1, "battery": 100}, "can_command": False,
         **{**SENSOR, "product": "TIMMERFLOTTE temp/hmd sensor", "firmware": "1.0.21"}},
        {"name": "alpstuga_air_quality_monitor_17_climate", "caption": "Powietrze - salon - temperatura i wilgotność",
         "node_id": "17", "endpoint": 1, "type": "climate", "supla_channel": 8, "state": "measuring",
         "caption_linked": False, "sensor": {"temperature": 21.7, "humidity": 32.0}, "can_command": False, **ALPSTUGA},
        {"name": "alpstuga_air_quality_monitor_17_co2", "caption": "Powietrze - salon - CO2", "node_id": "17",
         "endpoint": 1, "type": "co2", "supla_channel": 9, "state": "measuring",
         "caption_linked": False, "sensor": {"value": 391.0}, "can_command": False, **ALPSTUGA},
        {"name": "alpstuga_air_quality_monitor_17_pm25", "caption": "Powietrze - salon - PM2.5", "node_id": "17",
         "endpoint": 1, "type": "pm25", "supla_channel": 10, "state": "measuring",
         "caption_linked": False, "sensor": {"value": 5.0}, "can_command": False, **ALPSTUGA},
        {"name": "plug_z1_zb000a01", "caption": "Lampka - balkon", "node_id": str((1 << 64) + 0x00124B000000A01),
         "transport": "zigbee", "ieee": "00:01:24:b0:00:00:0a:01", "endpoint": 1, "type": "onoff", "supla_channel": 11,
         "state": "off", "caption_linked": False, "vendor": "Przykładowy producent", "product": "Gniazdko Zigbee",
         "paired_at": "2026-12-20T18:05:00+01:00", "firmware": None, "last_seen": NOW, "can_identify": True, "groups": []},
        {"name": "door_z_zb000a02_contact", "caption": "Okno - kuchnia", "node_id": str((1 << 64) + 0x00124B000000A02),
         "transport": "zigbee", "ieee": "00:01:24:b0:00:00:0a:02", "endpoint": 1, "type": "contact", "supla_channel": 12,
         "state": "measuring", "caption_linked": False, "sensor": {"state": 1, "battery": 87}, "can_command": False,
         "vendor": "Przykładowy producent", "product": "Czujnik otwarcia Zigbee", "firmware": None, "last_seen": NOW,
         "can_identify": False, "groups": []},
    ],
    "lights": [
        {"node_id": DRIVER_ID, "endpoint": 1, "kind": "light_dimmer_group", "label": "Oświetlenie półek", "product": "TRADFRI Driver 10W",
         "available": True, "supla_channel": None, "compatible_groups": ["light_dimmer_group"]},
        {"node_id": "21", "endpoint": 1, "kind": "light_group", "label": "Lampa - gabinet", "product": "KAJPLATS E27 WS globe 1521lm",
         "available": True, "supla_channel": None, "compatible_groups": ["light_group", "light_dimmer_group"]},
        {"node_id": "14", "endpoint": 1, "kind": "light_rgb_group", "label": "Lampa - sypialnia", "product": "KAJPLATS E27 CWS globe 1055lm", "available": True,
         "supla_channel": 5, "compatible_groups": ["light_group", "light_rgb_group", "light_dimmer_group"]},
        {"node_id": "3", "endpoint": 1, "kind": "light_group", "label": "Lampa - salon", "product": "KAJPLATS E27 WS globe 1521lm", "available": True, "supla_channel": 1},
        {"node_id": "5", "endpoint": 1, "kind": "light_group", "label": "KAJPLATS GU10 WS 575lm", "available": True, "supla_channel": None},
        {"node_id": "6", "endpoint": 1, "kind": "light_group", "label": "KAJPLATS GU10 WS 575lm", "available": True, "supla_channel": None},
    ],
    "candidates": [
        {"node_id": "21", "transport": "matter", "available": True, "supported": True, "endpoint": 1, "type": "light_cct",
         "control": {**BULB_E27, "name": "lampa_21", "caption": "Lampa - gabinet", "node_id": "21", "endpoint": 1,
                     "type": "light_cct", "supla_channel": -1, "state": "on", "brightness": 70, "temperature": 42}},
        {"node_id": "22", "transport": "matter", "available": True, "supported": True, "endpoint": 1, "type": "onoff",
         "with_meter": True, "control": {**PLUG, "name": "gniazdko_22", "caption": "Gniazdko - kuchnia", "node_id": "22", "endpoint": 1,
                     "type": "onoff", "supla_channel": -1, "state": "off"}},
        {"node_id": "22", "transport": "matter", "available": True, "supported": True, "endpoint": 2, "type": "meter",
         "caption": "Gniazdko - kuchnia", "vendor": "IKEA of Sweden", "product": "GRILLPLATS Plug", "control": None},
        {"node_id": DRIVER_ID, "transport": "zigbee", "available": True, "supported": True, "endpoint": 1,
         "type": "light_dimmer", "control": {**COMMON, "transport": "zigbee", "name": "oswietlenie_polek",
         "caption": "Oświetlenie półek", "node_id": DRIVER_ID, "endpoint": 1, "product": "TRADFRI Driver 10W",
         "type": "light_dimmer", "supla_channel": -1, "state": "on", "brightness": 65}},
        {"node_id": "4", "transport": "matter", "available": False, "vendor": "IKEA of Sweden", "product": "TIMMERFLOTTE",
         "endpoint": None, "supported": False, "awaiting_details": True,
         "reason": "Offline - bramka nie odczytała jeszcze funkcji", "control": None},
        {"node_id": str((1 << 64) + 0x00124B000000A04), "transport": "zigbee", "ieee": "00:01:24:b0:00:00:0a:04",
         "available": True, "vendor": "Przykładowy producent", "product": "Pilot Zigbee", "endpoint": None, "remote": True,
         "supported": False, "reason": "pilot - przypisz przyciski w sekcji Piloty", "control": None, "can_remove": True},
    ],
    "commission": {"running": False, "message": None, "error": None},
    "zigbee": {
        "enabled": True, "state": "running", "error": None, "radio": "ziggurat", "path": "ws://127.0.0.1:9999",
        "default_channel": None, "preferred_channels": [15, 20, 25, 11], "setup": {"mode": "takeover", "channel": 20},
        "permit_left": 0, "busy": None, "backup_at": NOW - 3600, "backup_error": None, "topology_at": NOW - 60,
        "network": {"channel": 20, "pan_id": "0x1a62", "extended_pan_id": "dd:dd:dd:dd:dd:dd:dd:dd",
                    "coordinator_ieee": "00:01:24:b0:00:00:0a:00"},
        "devices": 3,
        "joining": [
            {"ieee": "00:01:24:b0:00:00:0a:03", "model": "Żarówka Zigbee", "manufacturer": "Przykładowy producent",
             "status": "interview", "at": NOW - 5},
            {"ieee": "00:01:24:b0:00:00:0a:01", "model": "Gniazdko Zigbee", "manufacturer": "Przykładowy producent",
             "status": "ready", "at": NOW - 300},
        ],
        "join": {"target": "channel", "name": "", "messages": [
            {"ieee": "00:01:24:b0:00:00:0a:01", "message": "Dołączyło urządzenie Zigbee 00:01:24:b0:00:00:0a:01."}]},
        "energy": {"at": NOW - 120, "channels": {str(c): v for c, v in zip(range(11, 27), (
            180, 160, 150, 120, 40, 90, 140, 170, 120, 35, 60, 150, 140, 80, 45, 70))}, "best": [20, 15, 25, 22]},
        "tx_failures": [{"at": NOW - 900, "what": "00:01:24:b0:00:00:0a:01 on",
                         "error": "MAC_CHANNEL_ACCESS_FAILURE - kanał radiowy zakłócony (nadajnik nie dostał wolnego kanału); rozważ zmianę kanału Zigbee"}],
    },
    "radios": {
        "discovery": {"state": "running", "error": None},
        "thread_radio": "a1b2c3d4e5f6",
        "store_error": None,
        "job": None,
        "api_version": 1,
        "otbr_network": None,
        "boxes": [
            {"id": "a1b2c3d4e5f6", "name": "Matter2Supla Radio d4e5f6", "kind": "thread-br", "supported": True,
             "chip": "esp32c6", "fw": "v0.6.0", "api": 1, "address": "<adres-radia-thread>", "seen_mdns": True,
             "seen_at": NOW - 20, "reachable": True, "error": None, "claimed": True, "claim_window_s": 0, "ours": True,
             "thread_radio": True, "problem": None, "busy": None, "role": "leader", "network_name": "<sieć-thread>",
             "ext_panid": "dead00beef00cafe", "channel": 15, "has_dataset": True, "omr_prefix": "fd5e:1a2b:3c4d:1::/64",
             "neighbors": 4, "children": 2, "routers": 3, "wifi_rssi": -57, "uptime_s": 4 * 86400 + 3 * 3600,
             "reset_reason": "poweron", "heap_min_free": 81200, "ota_pending_verify": False, "notes": [],
             "counters": {"tx_total": 18342, "tx_retry": 611, "tx_direct_max_retry_expiry": 3, "tx_err_cca": 12,
                          "rx_total": 40211, "rx_err_fcs": 88, "rx_err_other": 0, "detached_role": 0,
                          "partition_id_changes": 0, "parent_changes": 0, "at": NOW - 60}},
            {"id": "0a0b0c112233", "name": "Matter2Supla Radio 112233", "kind": "zigbee-ncp", "supported": True,
             "zncp": {"network": "none", "connected": False},
             "chip": "esp32c5", "fw": "v0.6.0", "api": 1, "address": "<adres-radia-zigbee>", "seen_mdns": True,
             "seen_at": NOW - 5, "reachable": True, "error": None, "claimed": False, "claim_window_s": 720, "ours": False,
             "thread_radio": False, "problem": None, "busy": None, "role": "disabled", "network_name": None,
             "ext_panid": None, "channel": None, "has_dataset": False, "omr_prefix": None, "neighbors": 0,
             "children": 0, "routers": 0, "wifi_rssi": -66, "uptime_s": 180, "reset_reason": "poweron",
             "heap_min_free": 90100, "ota_pending_verify": False, "notes": [], "counters": None},
        ],
        "border_routers": [
            {"name": "Matter2Supla Radio d4e5f6", "network_name": "<sieć-thread>", "ext_panid": "dead00beef00cafe",
             "vendor": "Matter2Supla", "model": "m2s-radio", "thread_version": "1.4.0", "box": True, "same_network": True},
            {"name": "Salon", "network_name": "<inna-sieć>", "ext_panid": "1122334455667788", "vendor": "Apple Inc.",
             "model": "AppleTV", "thread_version": "1.3.0", "box": False, "same_network": False},
        ],
        "route": {
            "level": "bad", "omr_prefix": "fd5e:1a2b:3c4d:1::/64", "interface": "eth0",
            "route": {"network": "::/0", "gateway": "fe80::1", "device": "eth0", "metric": 1024},
            "sysctl": {"accept_ra": "0", "accept_ra_rt_info_max_plen": "0", "forwarding": "0"},
            "message": "Host nie ma trasy do sieci Thread fd5e:1a2b:3c4d:1::/64 za pudełkiem. Pakiety do sieci Thread "
                       "pójdą bramą domyślną (fe80::1), która najpewniej jej nie zna. Kontroler Matter nie dotrze do "
                       "urządzeń Thread. Host musi przyjmować z komunikatów Router Advertisement opcję trasy (RIO).",
            "fix": [host_net.FIX_NM, host_net.FIX_NETWORKD, host_net.FIX_KERNEL],
        },
    },
}

BACKUPS = [
    {"name": "m2s-manual-20261126-204500.tar.gz", "size": 48310, "time": 1795722300, "manual": True,
     "kind": "manual", "expires": 1795722300 + 3 * 86400, "source": "backups"},
    {"name": "m2s-backup-20261126-033000.tar.gz", "size": 48211, "time": 1795660200, "source": "backups"},
    {"name": "m2s-backup-20261125-033000.tar.gz", "size": 47903, "time": 1795573800, "source": "backups"},
    {"name": "m2s-reset-20261124-141500.tar.gz", "size": 47650, "time": 1795526100, "kind": "reset", "source": "update"},
]
MAINTENANCE = {"supported": True, "pending": False, "stale": False, "upload_waiting": False,
               "upload_limit": 512 * 1024 * 1024,
               "result": {"action": "restore", "state": "ok", "message": "Odtworzono z m2s-backup-20261125-033000.tar.gz",
                          "archive": "m2s-backup-20261125-033000.tar.gz", "started": 1795600000, "finished": 1795600140}}
IDENTITY_OK = {"state": "ok", "blocked": False, "changed": False, "fingerprint": "81f7af95672a3167",
               "expected": "81f7af95672a3167", "time": NOW - 86400, "request_pending": False}
IDENTITY_BLOCKED = {**IDENTITY_OK, "state": "missing", "blocked": True, "fingerprint": None}

DEVICE_UPDATES = {
    "enabled": True,
    "available_count": 1,
    "check_all_running": False,
    "last_check_all": NOW - 5 * 3600,
    "error": None,
    "job": None,
    "devices": [
        {"node_id": "2", "label": "Gniazdko - biurko", "vendor": "IKEA of Sweden", "product": "GRILLPLATS plug",
         "version": "1.4.6", "version_number": 66560, "available": True, "supported": True, "battery": None,
         "state": None, "progress": None, "checking": False, "checked": NOW - 5 * 3600, "offer": None, "check_error": None},
        {"node_id": "3", "label": "Lampa - salon", "vendor": "IKEA of Sweden", "product": "KAJPLATS E27 WS globe 1521lm",
         "version": "1.1.0", "version_number": 16842752, "available": True, "supported": True, "battery": None,
         "state": None, "progress": None, "checking": False, "checked": NOW - 5 * 3600,
         "offer": {"version": 16908288, "version_string": "1.2.0", "source": "main-net-dcl",
                   "release_notes_url": "https://www.ikea.com/"}, "check_error": None},
        {"node_id": "8", "label": "Czujnik - łazienka", "vendor": "IKEA of Sweden", "product": "TIMMERFLOTTE",
         "version": "1.0.12", "version_number": 65548, "available": True, "supported": True, "battery": 64,
         "state": None, "progress": None, "checking": False, "checked": NOW - 5 * 3600, "offer": None, "check_error": None},
    ],
    "history": [
        {"node_id": "9", "label": "Lampa - korytarz", "ok": True, "message": "zaktualizowano do wersji 1.2.0",
         "finished": NOW - 2 * 86400, "from_string": "1.1.0", "to_string": "1.2.0"},
    ],
}


METER_CHANNEL, METER_CAPTION = 2, "Gniazdko - biurko - licznik"


def desk_power(t: float) -> float:
    """Zmyślony pobór gniazdka przy biurku: noc ok. 2 W, wieczorem komputer, w dni robocze praca od 8 do 17."""
    local = time.localtime(t)
    hour = local.tm_hour + local.tm_min / 60
    workday = local.tm_wday < 5
    if workday and 8 <= hour < 17:
        base = 85 + 40 * math.sin(hour * 1.7)
    elif 18 <= hour < 23:
        base = 60 if local.tm_yday % 3 else 140
    else:
        base = 2.0
    return max(0.0, base + random.uniform(-4, 4) + (180 if workday and 12 <= hour < 12.4 else 0))


def energy_store() -> EnergyStore:
    """Historia z 40 dni: próbka co minutę, licznik urządzenia wyzerowany w połowie (zanik zasilania)."""
    random.seed(7)
    clock = [NOW - 40 * 86400]
    store = EnergyStore(None, clock=lambda: clock[0])
    kwh = 0.8
    while clock[0] < NOW:
        clock[0] += 60
        if abs(clock[0] - (NOW - 20 * 86400)) < 30:
            kwh = 0.0  # reset licznika
        if NOW - 6 * 86400 < clock[0] < NOW - 6 * 86400 + 5 * 3600:
            continue  # gniazdko niedostępne przez 5 godzin
        power = desk_power(clock[0])
        kwh += power * 60 / 3_600_000
        store.sample(METER_CHANNEL, "2/2", {"power": round(power, 1), "voltage": 236.0, "current": power / 236,
                                            "energy": round(kwh, 4)})
    store.flush()
    return store


def map_nodes() -> dict[int, dict]:
    """Zmyślona sieć Thread: border router w środku, gniazdka i żarówki jako routery, czujniki na baterii."""
    def node(node_id, role, neighbors, available=True):
        ext = f"{node_id:016X}"
        return {"node_id": node_id, "available": available, "attributes": {
            "0/49/65532": 2, "0/53/1": role, "0/53/0": 16, "0/53/7": neighbors, "0/53/8": [],
            "0/51/0": [{"4": __import__("base64").b64encode(bytes.fromhex(ext)).decode(), "7": 4}]}}

    def nb(other, lqi, rssi, child=False, rx_on=True):
        ext = 0xBB00000000000001 if other == "br" else other
        rloc = {"br": 0x5400, 2: 0x0800, 3: 0x1000, 5: 0x2C00, 6: 0x3000, 14: 0x4000, 15: 0x0801, 16: 0x1001, 17: 0x1002, 7: 0x0C00}[other]
        return {"0": ext, "1": 12, "2": rloc, "5": lqi, "6": rssi, "7": rssi, "10": rx_on, "11": rx_on, "13": child}

    return {
        2: node(2, 5, [nb("br", 3, -52), nb(3, 3, -61), nb(5, 2, -74), nb(6, 2, -77), nb(14, 3, -66),
                       nb(15, 3, -58, child=True, rx_on=False)]),
        3: node(3, 5, [nb("br", 3, -49), nb(2, 3, -60), nb(5, 3, -63), nb(6, 3, -65), nb(14, 2, -79),
                       nb(16, 2, -81, child=True, rx_on=False), nb(17, 3, -55, child=True)]),
        5: node(5, 5, [nb("br", 2, -76), nb(2, 2, -73), nb(3, 3, -62), nb(6, 3, -41), nb(14, 1, -90)]),
        6: node(6, 5, [nb("br", 2, -78), nb(2, 3, -70), nb(3, 3, -64), nb(5, 3, -40)]),
        14: node(14, 5, [nb("br", 1, -88), nb(2, 3, -65), nb(3, 2, -80), nb(5, 1, -91)]),
        15: node(15, 2, [nb(2, 3, -57)]),
        16: node(16, 2, [nb(3, 2, -82)]),
        17: node(17, 3, [nb(3, 3, -54)]),
        7: node(7, 5, [], available=False),
    }


class DemoMqtt:
    async def publish(self, *args, **kwargs):
        return None


class DemoClient:
    """Kontroler na niby dla prawdziwego managera z zakładki „Akcje” (polecenia tylko zapisywane)."""

    async def device_command(self, *args, **kwargs):
        return None

    async def command(self, name, timeout=None, **args):
        return None


ACTION_DEVICES = [
    {"name": "zalanie", "caption": "Zalanie - łazienka", "node_id": 21, "endpoint": 1, "type": "leak", "supla_channel": 0},
    {"name": "ruch", "caption": "Ruch - korytarz", "node_id": 22, "endpoint": 1, "type": "motion", "supla_channel": 1},
    {"name": "korytarz", "caption": "Światło - korytarz", "node_id": 23, "endpoint": 1, "type": "light_cct", "supla_channel": 2},
    {"name": "pralka", "caption": "Pralka", "node_id": 24, "endpoint": 1, "type": "onoff", "supla_channel": 3},
    {"name": "pralka_licznik", "caption": "Pralka - licznik", "node_id": 24, "endpoint": 2, "type": "meter", "supla_channel": 4,
     "measurements": ["power", "voltage", "current", "energy"]},
    {"name": "tryb_nocny", "caption": "Tryb nocny", "type": "virtual_switch", "supla_channel": 5},
    {"name": "salon", "caption": "Salon", "node_id": 25, "endpoint": 1, "type": "light_cct", "supla_channel": 6},
]


async def actions_demo() -> tuple[object, Path]:
    """Prawdziwy manager z przykładowymi pilotami, regułami i powiadomieniami (katalog tymczasowy, bez sieci)."""
    from m2s_bridge.config import parse_config
    from m2s_bridge.manager import Manager

    folder = Path(tempfile.mkdtemp())
    names = [{"ieee": "00:11:22:33:44:55:66:77", "endpoint": 1, "caption": "Pilot - korytarz"}]
    demo = Manager(parse_config({"devices": ACTION_DEVICES, "names": names}), folder / "devices.yaml", folder / "supla" / "s.yaml", "s", "m")
    demo.matter_client = DemoClient()
    demo.mqtt = DemoMqtt()
    bilresa = {"0/40/3": "BILRESA", "0/47/12": 134}
    for ep in (1, 2):
        bilresa[f"{ep}/29/1"] = [3, 29, 59]
        bilresa[f"{ep}/59/0"] = 2
    await demo.core.matter_connected(demo.matter_client, [
        {"node_id": 21, "available": True, "attributes": {"1/69/0": False, "1/29/0": [{"0": 67, "1": 1}]}},
        {"node_id": 22, "available": True, "attributes": {"1/1030/0": 0}},
        {"node_id": 23, "available": True, "attributes": {"1/6/0": False, "1/8/0": 120, "1/768/7": 300}},
        {"node_id": 24, "available": True, "attributes": {"1/6/0": True, "2/144/8": 3_200}},
        {"node_id": 25, "available": True, "attributes": {"1/6/0": True, "1/8/0": 200, "1/768/7": 370}},
        {"node_id": 26, "available": True, "attributes": bilresa},
    ])
    from m2s_bridge.config import zigbee_key
    pilot = zigbee_key("00:11:22:33:44:55:66:77")
    demo.core.nodes[pilot] = {"node_id": pilot, "available": True, "attributes": {"0/40/3": "TRADFRI on/off switch"}}
    demo.remotes.sync(demo.core.nodes)
    demo.remotes.zigbee_event(pilot, {"endpoint_id": 1, "cluster_id": 6, "command": "on"})
    demo.remote_call("rename", 26, "Pilot - salon")
    demo.remote_call("set_bindings", 26, {
        "I:short": {"target": 6, "action": "on"}, "O:short": {"target": 6, "action": "off"},
        "I:hold": {"target": 6, "action": "brighter"}, "O:hold": {"target": 6, "action": "dimmer"},
        "O:double": {"target": 5, "action": "toggle"},
    })
    demo.rule_call("save_rule", {"source": 1, "event": "on", "target": 2, "action": "level", "value": 15, "auto_off": 120,
                                 "condition": {"channel": 5, "state": 1}, "window": {"from": "22:00", "to": "6:30"}})
    demo.rule_call("save_rule", {"source": 0, "event": "on", "target": 3, "action": "off"})
    demo.rule_call("save_level_rule", {"source": 4, "measure": "power", "direction": "below", "level": 5, "minutes": 3,
                                       "target": 5, "action": "off"})
    demo.notify_call("set_account", "a" * 26 + "Q7xP", "u" * 26 + "k2Lm", "telefon")
    demo.notify_call("update_settings", {"quiet": {"from": "22:00", "to": "7:00", "days": 127}})
    demo.notify_call("save_rule", {"type": "level", "source": 4, "measure": "power", "direction": "below", "level": 5, "minutes": 3,
                                   "text": "Pralka skończyła pranie"})
    demo.notify_call("save_rule", {"type": "remote", "node_id": 26, "gesture": "I:double", "priority": 1, "text": "Dzwonek do salonu"})
    demo.notify.status.update(sent=12, last_http=200, last_time=NOW - 3600)
    for kind, text in (("pilot", "Pilot - salon, I krótko -> kanał 6 (Salon): włącz"),
                       ("reguła", "Ruch - korytarz: wykryto ruch -> kanał 2 (Światło - korytarz): ustaw jasność 15%"),
                       ("reguła", "Pralka - licznik: moc czynna poniżej 5,0 W przez 3 min -> kanał 5 (Tryb nocny): wyłącz")):
        demo.action_log.add(kind, text, True)
    return demo, folder


class FakeManager:
    def __init__(self) -> None:
        self.state = copy.deepcopy(STATE)
        self.config_path = None  # atrapa nie ma katalogu konfiguracji
        self.energy = energy_store()
        self.demo = None  # prawdziwy manager zakładki „Akcje” (actions_demo)

    def actions_view(self) -> dict:
        return self.demo.actions_view()

    def zigbee_devices_view(self) -> dict:
        devices = [
            {"name": d["caption"], "node_id": d["node_id"], "ieee": "<adres-gniazdka>" if d["type"] == "onoff" else "<adres-czujnika>",
             "model": d["product"], "initialized": True, "paired_at": d.get("paired_at"),
             "available": True, "last_seen": NOW - 12, "channels": [d], "groups": [], "lqi": 176,
             "power_source": "Mains" if d["type"] == "onoff" else "Battery",
             "logical_type": "Router" if d["type"] == "onoff" else "EndDevice"}
            for d in self.state["devices"] if d.get("transport") == "zigbee"
        ]
        for pilot in self.state["candidates"]:
            if pilot.get("remote"):
                devices.append({"name": pilot["product"], "node_id": pilot["node_id"], "ieee": "<adres-pilota>", "remote": True, "initialized": True,
                                "logical_type": "EndDevice", "power_source": "Battery", "available": True,
                                "last_seen": NOW - 120, "channels": [], "groups": [], "no_channel_reason": "pilot"})
        for device in devices:
            device.update(endpoints=[1], pending=[])
        return {"running": True, "devices": devices}

    def device_updates_view(self) -> dict:
        return copy.deepcopy(DEVICE_UPDATES)

    def snapshot(self) -> dict:
        return copy.deepcopy(self.state)

    def energy_meters(self) -> dict:
        meter = next(d for d in self.state["devices"] if d["type"] == "meter")
        return {"meters": [{"channel": METER_CHANNEL, "name": meter["name"], "caption": METER_CAPTION, "detached": False,
                            "available": True, "values": meter["meter"], **self.energy.summary(METER_CHANNEL)}],
                "persistent": True, "storage_error": None, "raw_keep_days": 10, "hourly_keep_days": 731}

    def energy_view(self, channel: int, view: str, anchor: str | None) -> dict:
        data = self.energy.view(channel, view, anchor)
        data["caption"], data["persistent"] = METER_CAPTION, True
        return data

    async def thread_map_view(self, refresh: bool = False) -> dict:
        labels = {int(d["node_id"]): {"label": d["caption"], "detail": d.get("product") or ""}
                  for d in self.state["devices"] if d["supla_channel"] >= 0 and d["type"] != "meter"
                  and d["type"] not in ("light_group",)}
        labels[5] = {"label": "grupa Żyrandol - jadalnia, światło 1", "detail": "KAJPLATS GU10 WS 575lm"}
        labels[6] = {"label": "grupa Żyrandol - jadalnia, światło 2", "detail": "KAJPLATS GU10 WS 575lm"}
        labels[17] = {"label": "Powietrze - salon", "detail": "ALPSTUGA air quality monitor"}
        data = thread_map.build(map_nodes(), labels, {"ext_address": "BB00000000000001", "rloc16": 0x5400, "role": "leader"})
        data.update(refresh={"read": 6, "failed": 1, "skipped_sleepy": 2, "duration_s": 4.2, "at": NOW - 40},
                    matter_connected=True, border_router={"configured": True, "found": True, "error": None})
        return data

    async def zigbee_map_view(self, refresh: bool = False) -> dict:
        """Zmyślona sieć Zigbee: koordynator, gniazdko i żarówka (routery), czujnik na baterii pod gniazdkiem."""
        coordinator, plug, bulb, door = (f"00:01:24:b0:00:00:0a:0{i}" for i in (0, 1, 3, 2))

        def dev(ieee, nwk, model, logical, power):
            return {"ieee": ieee, "nwk": nwk, "model": model, "logical_type": logical, "power_source": power,
                    "available": True}

        def nb(ieee, nwk, kind, relation, lqi):
            return {"ieee": ieee, "nwk": nwk, "device_type": kind, "relationship": relation, "lqi": lqi}

        devices = [dev(plug, 0x1A2B, "Gniazdko Zigbee", "Router", "Mains"), dev(bulb, 0x2B3C, "Żarówka Zigbee", "Router", "Mains"),
                   dev(door, 0x4D5E, "Czujnik otwarcia Zigbee", "EndDevice", "Battery")]
        neighbors = {
            coordinator: [nb(plug, 0x1A2B, "Router", "Sibling", 210), nb(bulb, 0x2B3C, "Router", "Sibling", 120)],
            plug: [nb(coordinator, 0, "Coordinator", "Sibling", 200), nb(bulb, 0x2B3C, "Router", "Sibling", 150),
                   nb(door, 0x4D5E, "EndDevice", "Child", 90)],
            bulb: [nb(coordinator, 0, "Coordinator", "Sibling", 110), nb(plug, 0x1A2B, "Router", "Sibling", 160)],
        }
        labels = {plug: {"label": "Lampka - balkon", "detail": "Gniazdko Zigbee"},
                  door: {"label": "Okno - kuchnia", "detail": "Czujnik otwarcia Zigbee"}}
        data = zigbee_model.build_map(devices, coordinator, neighbors, {}, labels, NOW)
        for node in data["nodes"]:
            if node["id"] == zigbee_model.COORDINATOR_ID:
                node["channel"] = 20
        data.update(refresh={"at": NOW - 60}, zigbee_running=True)
        return data


ONLY = None
if "--only" in sys.argv:
    index = sys.argv.index("--only")
    ONLY = set(sys.argv[index + 1].split(","))
    del sys.argv[index:index + 2]


def wanted(name: str) -> bool:
    return ONLY is None or name.removeprefix("panel-") in ONLY


def dtsu_history(channel: int, reading: Reading) -> tuple[EnergyStore, Reading]:
    """Fikcyjny tydzień odczytów domu z fotowoltaiką. Oba rejestry zmieniają się skokowo."""
    zone = ZoneInfo("Europe/Warsaw")
    now = datetime(2026, 12, 20, 18, 52, tzinfo=zone).timestamp()
    store = EnergyStore(None, zone=zone, clock=lambda: now)
    step = 0.15
    import_kwh, export_kwh = reading.import_kwh, reading.export_kwh
    for minute in range(7 * 1440):
        stamp = now - (7 * 1440 - minute) * 60
        local = datetime.fromtimestamp(stamp, zone)
        hour = local.hour + local.minute / 60
        morning = 1360 * math.exp(-((hour - 7.5) / 0.9) ** 2)
        evening = 1720 * math.exp(-((hour - 18.7) / 1.8) ** 2)
        solar = 2850 * math.exp(-((hour - 12.5) / 2.4) ** 2)
        power = round(410 + morning + evening - solar + 95 * math.sin(minute * 0.55) + 60 * math.sin(minute * 0.15))
        import_kwh += max(0, power) / 60_000
        export_kwh += max(0, -power) / 60_000
        sample = replace(reading, power=power, import_kwh=round(math.floor(import_kwh / step) * step, 2),
                         export_kwh=round(math.floor(export_kwh / step) * step, 2))
        store.sample_dtsu(channel, "dtsu:1", sample, stamp)
    store.flush()
    return store, sample


async def dtsu_screenshots(open_page, login, open_tab) -> None:
    if not any(wanted(name) for name in ("dtsu", "dtsu-kanal", "dtsu-energia")):
        return

    # TEST-NET-1. Przeglądarka otrzymuje odpowiedź z atrapy /api/dtsu/check.
    address = "192.0.2.41"
    reading = Reading(
        "DTSU666CT", "OK", "12:45:08", 4128, 0,
        (Phase("A", 231.1, 2.35, 510, 0.94), Phase("C", 232.8, 5.96, -1365, -0.98),
         Phase("B", 229.5, 1.51, -320, -0.92)),
        50.03, -1175, 1020.15, 311.40,
    )
    ready = {"id": "dtsu", "enabled": True, "configured": True, "ip": address, "path": "/public",
             "order": "ACB", "online": True, "last_seen": NOW, "age_sec": 1, "reading": asdict(reading),
             "error": None, "error_increase": 0, "total_errors": 0, "channel": None}
    if wanted("dtsu"):
        page = await open_page(1100, 900, state_overrides={
            "dtsu": {**ready, "ip": "", "configured": False, "online": False, "reading": None,
                     "last_seen": None, "age_sec": None, "total_errors": None},
        })
        preview = {**ready, "energy_on_l3": True}
        await page.route("**/api/dtsu/check", lambda route: route.fulfill(json={"ok": True, "preview": preview}))
        await login(page)
        await open_tab(page, "system")
        await page.fill("#dtsu-ip", address)
        await page.select_option("#dtsu-order", "ACB")
        await page.check("#dtsu-energy-on-l3")
        await page.click("#dtsu-check")
        await page.locator("#dtsu-preview").get_by_text("DTSU666CT").wait_for()
        await page.mouse.move(0, 0)
        await page.locator("#dtsu-settings").screenshot(path=OUT / "panel-dtsu.png", scale="css")
        await page.context.close()

    channel = 18
    device = {"name": "dtsu", "caption": "Licznik DTSU", "type": "dtsu_meter", "transport": "dtsu",
              "supla_channel": channel, "state": "sensor", "last_seen": NOW}
    if wanted("dtsu-kanal"):
        phone = await open_page(412, 915, mobile=True, state_overrides={
            "dtsu": {**ready, "channel": channel, "energy_on_l3": True},
            "devices": [*STATE["devices"], device],
        })
        await login(phone)
        await open_tab(phone, "kanaly")
        row = phone.locator('#devices .item[data-key="dtsu"]')
        await row.get_by_role("button", name="Szczegóły").tap()
        await row.get_by_text("Energia oddana").wait_for()
        await row.screenshot(path=OUT / "panel-dtsu-kanal.png", scale="css")
        await phone.context.close()

    if wanted("dtsu-energia"):
        store, sample = dtsu_history(channel, reading)
        meter = {"channel": channel, "name": device["name"], "caption": device["caption"], "available": True,
                 "values": {"power": sample.power}, **store.summary(channel, bidirectional=True)}
        page = await open_page(1320, 1200, state_overrides={
            "dtsu": {**ready, "channel": channel, "reading": asdict(sample)},
            "devices": [*STATE["devices"], device],
        })
        await page.route("**/api/energy", lambda route: route.fulfill(json={
            "meters": [meter], "storage_error": None, "raw_keep_days": 10, "hourly_keep_days": 731,
        }))
        await page.route("**/api/energy/*", lambda route: route.fulfill(json=store.view(channel, bidirectional=True)))
        await login(page)
        await open_tab(page, "energia")
        await page.locator("#energy-export-bars svg .bar").first.wait_for()
        await page.mouse.move(0, 0)
        await page.locator("#tab-energia section").screenshot(path=OUT / "panel-dtsu-energia.png", scale="css")
        await page.context.close()
        store.close()


async def system_screenshots(open_page, login, open_tab) -> None:
    if not any(wanted(name) for name in ("system", "konto-supla")):
        return

    page = await open_page(1320, 1440, state_overrides={
        "supla": {"server": "", "mail": "konto@example.test"},
        "dtsu": {"enabled": False, "configured": False},
        "midea": {"enabled": False, "devices": []},
        "esp_import": {"existing_network": True},
        "version": {**STATE["version"], "update_available": False},
        "device_updates": {"available_count": 0, "job": None},
    })
    await login(page)
    await open_tab(page, "system")
    await page.mouse.move(0, 0)
    assert await page.input_value("#supla-mail") == "konto@example.test"
    assert not await page.input_value("#supla-server")
    if wanted("konto-supla"):
        await page.locator("#supla-account-section").screenshot(path=OUT / "panel-konto-supla.png", scale="css")
    if wanted("system"):
        await page.evaluate("window.scrollTo(0, 0)")
        bottom = await page.locator("#tab-system .dev-link").evaluate("link => Math.ceil(link.getBoundingClientRect().bottom + 12)")
        await page.screenshot(path=OUT / "panel-system.png", scale="css",
                              clip={"x": 0, "y": 0, "width": page.viewport_size["width"], "height": bottom})
    await page.context.close()


async def midea_screenshots(open_page, login, open_tab) -> None:
    methods = {"midea-konto": "smarthome", "midea-autoryzacja": "manual"}
    desktop_shots = ("midea-ustawienia", *methods, "midea-sterowanie", "midea-potwierdzenie", "midea-kanaly")
    if not any(wanted(name) for name in (*desktop_shots, "midea-telefon")):
        return

    # TEST-NET-1 i stan z atrapy. Formularz autoryzacji zostaje pusty.
    salon = {
        "id": "010203040506", "name": "Klimatyzator - salon", "ip": "192.0.2.31", "version": 3,
        "online": True, "mode": "COOL", "target": 23.5, "indoor": 24.5, "outdoor": 29,
        "min": 16, "max": 30, "modes": ["AUTO", "COOL", "HEAT", "DRY", "FAN"],
        "fan_speed": "MEDIUM", "fan_speeds": ["AUTO", "SILENT", "LOW", "MEDIUM", "HIGH", "MAX"], "fan_custom": False,
        "last_seen": NOW, "channel": 13, "thermometer": 14, "error": None,
    }
    gabinet = {
        **salon, "id": "010203040507", "name": "Klimatyzator - gabinet", "ip": "192.0.2.32", "version": 2,
        "mode": "AUTO", "target": 22, "indoor": 23, "channel": None, "thermometer": None,
        "fan_speed": 42, "fan_speeds": ["AUTO", "LOW", "MEDIUM", "HIGH"], "fan_custom": True,
    }
    state = {"enabled": False, "cloud": True, "error": None, "devices": []}
    thermostat = {
        "name": "midea_salon_ac", "caption": salon["name"], "transport": "midea",
        "node_id": "midea_" + salon["id"], "midea_id": salon["id"], "type": "midea_ac",
        "supla_channel": salon["channel"], "state": "on", "caption_linked": False, "can_command": False,
        "mode": salon["mode"], "target": salon["target"], "indoor": salon["indoor"], "last_seen": NOW,
    }
    thermometer = {
        **thermostat, "name": "midea_salon_temp", "type": "midea_temp", "state": "available",
        "supla_channel": salon["thermometer"], "caption_linked": True, "temperature": salon["indoor"],
    }
    overrides = {"midea": state, "version": {**STATE["version"], "update_available": False},
                 "device_updates": {"available_count": 0, "job": None}}

    async def capture(page, selector, name):
        await page.mouse.move(0, 0)
        await page.locator(selector).screenshot(path=OUT / f"panel-{name}.png", scale="css")

    async def capture_to(page, selector, name):
        await page.evaluate("window.scrollTo(0, 0)")
        bottom = await page.locator(selector).evaluate("section => Math.ceil(section.getBoundingClientRect().bottom + 8)")
        await page.screenshot(path=OUT / f"panel-{name}.png", scale="css",
                              clip={"x": 0, "y": 0, "width": page.viewport_size["width"], "height": bottom})

    if any(wanted(name) for name in desktop_shots):
        desktop = await open_page(1024, 800, state_overrides=overrides)
        await login(desktop)
        if wanted("midea-ustawienia"):
            await open_tab(desktop, "system")
            switch = desktop.locator("#midea-settings")
            await switch.wait_for()
            assert not await switch.locator("input").is_checked()
            await capture_to(desktop, "#midea-settings", "midea-ustawienia")

        await desktop.set_viewport_size({"width": 1320, "height": 850})
        state["enabled"] = True
        await desktop.evaluate("refresh()")
        if any(wanted(name) for name in methods):
            found = [
                {"id": device["id"], "ip": device["ip"], "version": device["version"], "paired": False}
                for device in (salon, gabinet)
            ]
            await desktop.route("**/api/midea/discover", lambda route: route.fulfill(json={"ok": True, "devices": found}))
            await open_tab(desktop, "midea")
            await desktop.click("#midea-scan")
            row = desktop.locator("#midea-results tr", has_text=salon["ip"])
            await row.get_by_role("button", name="Połącz…").click()
            for name, method in methods.items():
                if not wanted(name):
                    continue
                await desktop.select_option("#midea-method", method)
                await desktop.locator("#midea-name").blur()
                for field in ("name", "account", "password", "token", "key"):
                    assert not await desktop.input_value(f"#midea-{field}")
                await capture(desktop, "#midea-discovery", name)
            await desktop.click("#midea-pair-cancel")

        state["devices"] = [salon, gabinet]
        overrides["devices"] = [*STATE["devices"], thermostat, thermometer]
        await desktop.evaluate("refresh()")
        if wanted("midea-sterowanie") or wanted("midea-potwierdzenie"):
            await open_tab(desktop, "midea")
            office = desktop.get_by_role("article", name=gabinet["name"])
            await office.wait_for()
            if wanted("midea-sterowanie"):
                assert await office.locator(".midea-fan-percent").input_value() == "42"
                await capture(desktop, "#midea-overview", "midea-sterowanie")
            if wanted("midea-potwierdzenie"):
                await office.get_by_role("button", name="Dodaj do SUPLA…").click()
                await capture(desktop, "#confirm-dialog", "midea-potwierdzenie")
                await desktop.click("#confirm-cancel")
        if wanted("midea-kanaly"):
            await open_tab(desktop, "kanaly")
            await desktop.click("#chip-midea")
            await desktop.locator('#devices .item.child[data-key="midea_salon_temp"]').wait_for()
            await capture(desktop, "#tab-kanaly section:has(#devices)", "midea-kanaly")
        await desktop.context.close()

    if wanted("midea-telefon"):
        phone = await open_page(412, 1000, mobile=True, state_overrides={
            **overrides, "candidates": [], "midea": {**state, "enabled": True, "devices": [gabinet]},
        })
        await login(phone)
        await phone.click("#menu-toggle")
        await phone.click("#nav-midea")
        office = phone.get_by_role("article", name=gabinet["name"])
        await office.locator(".midea-fan-percent").wait_for()
        assert await office.locator(".midea-fan-percent").input_value() == "42"
        await capture_to(phone, "#midea-overview", "midea-telefon")
        await phone.context.close()


async def main() -> None:
    log_folder = tempfile.TemporaryDirectory()
    log_file = Path(log_folder.name) / "matter-server.log"
    log_file.write_text(MATTER_LOG, encoding="utf-8")
    os.environ["M2S_MATTER_LOG"] = str(log_file)
    manager = FakeManager()
    manager.demo, demo_folder = await actions_demo()
    manager.config = manager.demo.config  # create_app czyta adres kontrolera (pośrednik Bluetooth telefonu)
    app = create_app(manager, PASSWORD, None)  # type: ignore[arg-type]

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()
    base = f"http://127.0.0.1:{PORT}"

    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=sys.argv[1] if len(sys.argv) > 1 else None)

        async def open_page(width: int, height: int, mobile: bool = False, *, state_overrides: dict | None = None):
            context = await browser.new_context(
                viewport={"width": width, "height": height}, device_scale_factor=2.625 if mobile else 2, is_mobile=mobile, has_touch=mobile, locale="pl-PL"
            )
            page = await context.new_page()

            async def fake_state(route):
                await route.fulfill(json={**manager.snapshot(), "auth": True, "backups": BACKUPS,
                                           "backup_request": {"supported": True, "pending": False, "stale": False, "last_result": "success"},
                                           "maintenance": MAINTENANCE,
                                           "device_updates": {"available_count": DEVICE_UPDATES["available_count"], "job": None},
                                           **({} if "supla_identity" in manager.state else {"supla_identity": IDENTITY_OK}),
                                           **(state_overrides or {})})

            await page.route("**/api/state", fake_state)
            return page

        async def login(page):
            await page.goto(base + "/login")
            await page.fill("input[type=password]", PASSWORD)
            await page.keyboard.press("Enter")
            await page.wait_for_selector("footer a")
            await page.wait_for_timeout(800)

        page = await open_page(1320, 640)
        await page.goto(base + "/login")
        if wanted("logowanie"):
            await page.screenshot(path=OUT / "panel-logowanie.png")

        await login(page)
        if wanted("panel"):
            await page.screenshot(path=OUT / "panel.png", full_page=True)

        async def open_tab(target, tab: str) -> None:
            # Adres działa też dla podstron ustawień oraz zakładek w menu telefonu.
            await target.evaluate("tab => { location.hash = tab; }", tab)
            await target.wait_for_selector(f"#tab-{tab}:not([hidden])")

        async def shot(tab: str, selector: str, name: str, target=None) -> None:
            if not wanted(name):
                return
            target = target or page
            await open_tab(target, tab)
            await target.mouse.move(0, 0)  # bez podświetlenia wiersza pod kursorem
            await target.wait_for_timeout(300)
            await target.locator(selector).screenshot(path=OUT / f"{name}.png")

        await open_tab(page, "kanaly")
        if wanted("kanaly") or wanted("podurzadzenie"):
            lamp = page.locator("#devices .item", has_text="Lampa - sypialnia")
            await lamp.get_by_role("button", name="Szczegóły", exact=True).click()
            await lamp.get_by_text("Kanał należy do podurządzenia SUPLA.", exact=False).wait_for()
            if wanted("podurzadzenie"):
                await shot("kanaly", "#devices .item:has-text('Lampa - sypialnia')", "panel-podurzadzenie")
        if wanted("kanaly"):
            await page.locator("#devices details.members summary").first.click()
            await page.wait_for_timeout(400)
            await shot("kanaly", "#tab-kanaly section >> nth=0", "panel-kanaly")
        await shot("kanaly", "#candidates-section", "panel-bez-kanalu")
        if wanted("zigbee-brak-trasy"):
            plug = {
                **COMMON, "transport": "zigbee", "node_id": DRIVER_ID, "endpoint": 1, "type": "onoff",
                "name": "gniazdko_altana", "caption": "Gniazdko - altana", "vendor": "Tuya", "product": "TS0011",
                "supla_channel": -1, "state": "on",
            }
            candidate = {**plug, "available": True, "supported": True, "control": plug}
            phone = await open_page(412, 915, mobile=True, state_overrides={"candidates": [candidate]})
            await login(phone)
            await open_tab(phone, "kanaly")
            error = ("Zigbee: brak trasy do urządzenia (0xD0). Nie udało się potwierdzić stanu. "
                     "Sprawdź połączenie na mapie.")
            await phone.route("**/api/devices/gniazdko_altana/command",
                              lambda route: route.fulfill(status=400, json={"error": error}))
            await phone.locator("#candidates").get_by_role("switch").click()
            await phone.get_by_text(error, exact=True).wait_for()
            await shot("kanaly", "#candidates-section", "panel-zigbee-brak-trasy", phone)
            await phone.context.close()
        if wanted("grupa-ww"):
            driver = page.locator("#candidates .item", has_text="Oświetlenie półek")
            await driver.get_by_text("Szczegóły", exact=True).click()
            await driver.get_by_text("Przypisz do grupy").click()
            await page.locator("#lamp-group-target").blur()
            await shot("kanaly", "#lamp-group", "panel-grupa-ww")
            await page.click("#lamp-group-cancel")
            await driver.get_by_text("Zwiń", exact=True).click()
        if wanted("wirtualne"):
            await page.click("#virtual-form-box summary")
            await page.fill("#virtual-caption", "Tryb wakacyjny")
            await page.locator("#virtual-caption").blur()
            await shot("kanaly", "#virtual-section", "panel-wirtualne")
        if wanted("grupy") or wanted("grupa-nazwa"):
            await open_tab(page, "grupy")
            await page.locator("#groups summary").first.click()
            await page.select_option("#group-kind", "light_dimmer_group")
            await page.click("#group-preview-count")
        await shot("grupy", "#tab-grupy section", "panel-grupy")
        if wanted("grupa-nazwa"):
            await page.locator("#groups").get_by_text("Zmień nazwę", exact=True).first.click()
            await page.fill("#group-rename-caption", "Żyrandol nad stołem")
            await page.locator("#group-rename-caption").blur()
            await shot("grupy", "#group-rename", "panel-grupa-nazwa")
            await page.click("#group-rename-cancel")
        await shot("parowanie", "#tab-parowanie section:has(#commission-form)", "panel-parowanie")
        if wanted("urzadzenia-matter") or wanted("urzadzenia-zigbee") or wanted("parowanie-zigbee"):
            await open_tab(page, "parowanie")
            await page.wait_for_selector("#matter-devices .item")
            await shot("parowanie", "#matter-devices-section", "panel-urzadzenia-matter")
            await page.wait_for_selector("#zb-devices .item")
            await shot("parowanie", "#zigbee-devices-section", "panel-urzadzenia-zigbee")
            if wanted("parowanie-zigbee"):
                manager.state["zigbee"] = {
                    **STATE["zigbee"], "radio": "m2s-ncp", "join": None,
                    "joining": [{"ieee": "00:01:24:b0:00:00:0a:04", "model": None, "manufacturer": None,
                                 "status": "retrying", "at": NOW - 2, "slow": False, "power": "Battery"},
                                {"ieee": "00:01:24:b0:00:00:0a:05", "model": None, "manufacturer": None,
                                 "status": "no_descriptor", "at": NOW - 60, "slow": True, "power": "Mains"}],
                }
                await page.click("#pair-zigbee")
                await page.locator("#zb-joining li", has_text="ponowne rozpoznawanie").wait_for()
                await page.select_option("#zb-join-target", "none")
                await page.locator("#zb-join-target").blur()
                await shot("parowanie", "section:has(#zb-join-form)", "panel-parowanie-zigbee")
                await page.click("#pair-matter")
                manager.state["zigbee"] = STATE["zigbee"]
        await shot("system", "#tab-system section:has(#backups)", "panel-kopie")

        # Energia: 24 h z podpowiedzią nad wykresem mocy, potem miesiąc (słupki dni).
        if wanted("energia") or wanted("energia-miesiac"):
            await page.set_viewport_size({"width": 1320, "height": 1100})  # cała sekcja na ekranie - przewinięcie zdjęłoby podpowiedź
            await open_tab(page, "energia")
            await page.wait_for_timeout(500)  # przerysowanie po zmianie rozmiaru okna
            await page.wait_for_selector("#energy-power svg")
            await page.locator("#energy-power svg").scroll_into_view_if_needed()
            box = await page.locator("#energy-power svg").bounding_box()
            await page.mouse.move(box["x"] + box["width"] * 0.62, box["y"] + box["height"] * 0.5)
            if wanted("energia"):
                await page.locator("#tab-energia section").screenshot(path=OUT / "panel-energia.png")
            await page.click('#energy-views button[data-view="month"]')
            await page.wait_for_timeout(400)
            await page.locator("#energy-bars svg").scroll_into_view_if_needed()
            box = await page.locator("#energy-bars svg").bounding_box()
            await page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.6)
            if wanted("energia-miesiac"):
                await page.locator("#tab-energia section").screenshot(path=OUT / "panel-energia-miesiac.png")
            await page.click('#energy-views button[data-view="24h"]')
            await page.set_viewport_size({"width": 1320, "height": 640})
        if wanted("mapa"):
            await open_tab(page, "mapa")
            await page.wait_for_selector("#map-graph svg")
            await shot("mapa", "#tab-mapa section >> nth=0", "panel-mapa")

        if wanted("mapa-zigbee"):
            await open_tab(page, "mapa")
            await page.click('#map-net button[data-net="zigbee"]')
            await page.wait_for_timeout(500)
            await page.wait_for_selector("#map-graph svg")
            await shot("mapa", "#tab-mapa section >> nth=0", "panel-mapa-zigbee")
            await page.click('#map-net button[data-net="thread"]')
        if wanted("zigbee"):
            await open_tab(page, "zigbee")
            await page.locator("#zigbee-radio summary").click()
            await page.locator("#zigbee-failures summary").click()
            await shot("zigbee", "#zigbee-section", "panel-zigbee")
        if wanted("kanaly-zigbee"):
            await open_tab(page, "kanaly")
            balcony = page.locator("#devices .item", has_text="Lampka - balkon")
            await balcony.get_by_role("button", name="Szczegóły", exact=True).click()
            await balcony.locator(".details").wait_for()
            await balcony.screenshot(path=OUT / "panel-kanaly-zigbee.png")
            await balcony.get_by_role("button", name="Zwiń", exact=True).click()
        if wanted("zigbee-kreator"):
            manager.state["zigbee"] = {**STATE["zigbee"], "state": "setup", "network": None, "setup": None, "permit_left": 0,
                                       "joining": [], "join": None, "energy": None, "tx_failures": [], "default_channel": 15}
            await page.wait_for_timeout(2500)
            await shot("zigbee", "#zigbee-section", "panel-zigbee-kreator")
            manager.state["zigbee"] = STATE["zigbee"]

        if wanted("antena"):
            radio = {**STATE["radios"]["boxes"][1], "name": "XIAO ESP32-C6", "chip": "esp32c6",
                     "fw": "<wersja z obsługą anteny>", "ours": True, "claimed": True, "claim_window_s": 0,
                     "zigbee_radio": True, "zncp": {"network": "up", "channel": 15, "connected": True},
                     "antenna": {"active": "internal", "pending": False, "remaining_s": 0}}
            manager.state["radios"] = {**STATE["radios"], "boxes": [radio], "thread_radio": None}
            await open_tab(page, "radia")
            await page.wait_for_selector(".radio-antenna")
            await shot("radia", "#radios-list .radio-card", "panel-antena")
            manager.state["radios"] = STATE["radios"]
            await page.wait_for_selector(".radio-antenna", state="detached")

        if wanted("radia"):
            await open_tab(page, "radia")
            await page.locator("#radios-list .radio-card >> nth=0").locator("details summary", has_text="Liczniki").click()
            await shot("radia", "#tab-radia", "panel-radia")

        if any(wanted(name) for name in ("akcje", "reguly", "progi", "powiadomienia")):
            await open_tab(page, "akcje")
            await page.locator("#remotes-list article").first.wait_for()
            if wanted("akcje"):
                await page.locator("#akcje-piloty").get_by_text("Zapisane akcje w tabeli", exact=True).click()
                await page.get_by_role("button", name="Pilot - korytarz", exact=True).click()  # zwinięte opcje
                await shot("akcje", "#akcje-piloty", "panel-akcje")
            if wanted("reguly"):
                await page.locator("#rule-form-box summary").click()
                form = page.locator("#rule-form")
                await form.get_by_label("Kanał źródłowy").select_option("1")
                await form.get_by_label("Kanał celu").select_option("2")
                await form.get_by_label("Akcja").select_option("level")
                await form.get_by_label("Wartość (%)").fill("15")
                await form.get_by_text("Dodatkowe warunki", exact=True).click()
                await form.get_by_label("Tylko gdy kanał").select_option("5")
                await form.get_by_label("Tylko w godzinach").check()
                await form.get_by_label("Do (już poza oknem)").fill("06:30")
                await form.get_by_label("Wyłącz cel po (s)").fill("120")
                await form.get_by_label("Wyłącz cel po (s)").blur()
                await shot("akcje", "#akcje-stan", "panel-reguly")
            await shot("akcje", "#akcje-progi", "panel-progi")
            await shot("akcje", "#akcje-powiadomienia", "panel-powiadomienia")
        if wanted("akcje-telefon"):
            phone = await open_page(412, 915, mobile=True, state_overrides={
                "version": {**STATE["version"], "update_available": False},
                "device_updates": {"available_count": 0, "job": None},
            })
            await login(phone)
            await open_tab(phone, "akcje")
            card = phone.locator("#remotes-list article").first
            await card.locator("summary").first.click()
            await card.locator("fieldset").first.wait_for()
            await phone.evaluate("window.scrollTo(0, 0)")
            await phone.screenshot(path=OUT / "panel-akcje-telefon.png", scale="css")
            await phone.context.close()
        if wanted("akcje-zdarzenia"):
            phone = await open_page(412, 915, mobile=True)
            sample = manager.actions_view()
            sample["log"] = [{**entry, "time": NOW - 75 * position} for position, entry in enumerate(sample["log"])]
            await phone.route("**/api/actions", lambda route: route.fulfill(json=sample))
            await login(phone)
            await phone.evaluate("location.hash = 'akcje-zdarzenia'")
            await phone.locator("#actions-log li").first.wait_for()
            await phone.locator("#actions-log-heading").blur()
            await phone.locator("#akcje-zdarzenia").screenshot(path=OUT / "panel-akcje-zdarzenia.png", scale="css")
            await phone.context.close()

        await shot("aktualizacje", "#gw-section", "panel-wersja")
        if wanted("wersja-aktualna"):
            done = {"state": "ok", "from": "0.9.0", "to": "0.9.1", "requested": NOW - 86500, "started": NOW - 86460,
                    "finished": NOW - 86400, "phase": "", "message": "", "backup": None}
            current = await open_page(1320, 640, state_overrides={
                "gateway_update": {**STATE["gateway_update"], "current": "0.9.1", "available": False, "can_update": False,
                                   "reason": "zainstalowana wersja jest aktualna", "last": done, "history": [done]},
                "version": {**STATE["version"], "current": "0.9.1", "update_available": False}})
            await login(current)
            await shot("aktualizacje", "#gw-section", "panel-wersja-aktualna", current)
            await current.context.close()
        if wanted("aktualizacje"):
            await open_tab(page, "aktualizacje")
            await page.wait_for_selector("#ota-devices button")
            await shot("aktualizacje", "section:has(#ota-devices)", "panel-aktualizacje")
        await page.set_viewport_size({"width": 1320, "height": 1400})   # okna potwierdzenia w całości
        if wanted("aktualizacje-potwierdzenie"):
            await open_tab(page, "aktualizacje")
            await page.wait_for_timeout(400)
            await page.locator("#ota-devices button", has_text="Aktualizuj").first.click()
            await page.wait_for_timeout(300)
            await page.locator("#confirm-dialog").screenshot(path=OUT / "panel-aktualizacje-potwierdzenie.png")
            await page.click("#confirm-cancel")

        await shot("system", "#tab-system section:has(#maint-status)", "panel-odtworzenie")
        if wanted("import-esp"):
            from m2s_bridge.config import parse_config
            from m2s_bridge.esp_upload import preconditions

            esp_import = {
                "host": "ok", "network_only_supported": True, "ready": True,
                "existing_network": False,
                "conditions": preconditions(parse_config({}), True, 0, True, {"esp_import": 2}),
                "staged": {"expires": NOW + 1800, "preview": {
                    "notes": ["Po imporcie wybierz „Dodaj kanał” dla urządzeń, które chcesz udostępnić w SUPLA."],
                    "network_only": True, "firmware": "0.1.38", "stats": {"nodes": 7, "thread_channel": 15},
                }},
            }
            fresh = await open_page(1320, 1000, state_overrides={
                "devices": [], "candidates": [], "lights": [], "supla": {"server": "", "mail": ""},
                "server": {**STATE["server"], "thread_dataset_set": False},
                "zigbee": {**STATE["zigbee"], "network": None, "running": False},
                "esp_import": esp_import,
            })
            await login(fresh)
            await open_tab(fresh, "system")
            await fresh.locator("#esp-preview").wait_for()
            await shot("system", "#esp-section", "panel-import-esp", fresh)
            await fresh.context.close()
        for name, button in (("panel-odtworzenie-potwierdzenie", "#backups button:has-text('Odtwórz')"),
                             ("panel-stan-poczatkowy", "#factory-reset")):
            if wanted(name.removeprefix("panel-")):
                await open_tab(page, "system")
                await page.wait_for_timeout(300)
                await page.locator(button).first.click()
                await page.wait_for_timeout(300)
                await page.locator("#confirm-dialog").screenshot(path=OUT / f"{name}.png")
                await page.click("#confirm-cancel")
        await page.set_viewport_size({"width": 1320, "height": 640})
        if wanted("tozsamosc"):
            manager.state["supla_identity"] = IDENTITY_BLOCKED
            manager.state["supla_error"] = ("Połączenie z SUPLA wstrzymane: tożsamość tej bramki w SUPLA jest zapamiętana, "
                                            "a brak pliku guid_auth.yaml. Odtwórz tożsamość z kopii zapasowej albo świadomie "
                                            "utwórz nową (System, Tożsamość SUPLA).")
            await page.wait_for_timeout(2500)
            await shot("system", "#identity-section", "panel-tozsamosc")
            del manager.state["supla_identity"]
            manager.state["supla_error"] = STATE.get("supla_error")

        if wanted("logi"):
            await open_tab(page, "logi")
            await page.locator("#log-view", has_text="Commissioning").wait_for()
            await page.locator("#log-view").evaluate("el => el.style.height = 'auto'")
        await shot("logi", "#tab-logi section", "panel-logi")

        if wanted("parowanie-trwa"):
            manager.state["commission"] = {"running": True, "message": "Parowanie trwa (do kilku minut)…", "error": None}
            await page.wait_for_timeout(2500)
            await shot("parowanie", "#tab-parowanie section:has(#commission-form)", "panel-parowanie-trwa")
            manager.state["commission"] = STATE["commission"]

        if wanted("diagnostyka") or wanted("certyfikat"):
            # Formularz przed przygotowaniem raportu. Bez zgłoszenia i bez połączenia z serwisem.
            await page.route("**/api/dev/overview", lambda route: route.fulfill(json={
                "auth": True, "service": {"site": "https://matter2supla.zjawa.tech"},
                "sections": [], "log_level": "INFO",
                "tls": {"mode": "local-ca", "secure": True, "active": True, "ca_fingerprint": "<odcisk SHA-256>",
                        "server": {"not_after": NOW + 60 * 86400, "names": ["<nazwa-hosta>.local", "<adres-bramki>"]}},
                "nodes": [
                    {"node_id": "4", "label": "Czujnik Matter", "available": True, "channel": False}
                ]}))
            await page.goto(base + "/dev")
            if wanted("certyfikat"):
                await page.locator("#tls-ca").wait_for()
                await page.locator("#tls-section").screenshot(path=OUT / "panel-certyfikat.png", scale="css")
            if wanted("diagnostyka"):
                await page.select_option("#report-node", "4", timeout=5000)
                await page.locator("section:has(#report-prepare)").screenshot(path=OUT / "panel-diagnostyka.png")

        if wanted("ble-przerwane"):
            phone = await open_page(412, 915, mobile=True, state_overrides={
                "commission": {"running": True, "message": "Parowanie trwa (do kilku minut)…", "error": None},
                "server": {**STATE["server"], "bluetooth": False, "ble_proxy": True},
                "ble_phone": {"active": True, "since": int(NOW), "last_command": "connect", "lost": True}})
            await phone.add_init_script("Object.defineProperty(navigator, 'bluetooth', {value: {}})")
            await login(phone)
            await open_tab(phone, "parowanie")
            await phone.locator("#commission-status .notice").wait_for()
            await shot("parowanie", "#commission-status", "panel-ble-przerwane", phone)
            await phone.context.close()

        if any(wanted(name) for name in ("telefon", "energia-telefon", "menu", "ble-telefon")):
            phone = await open_page(412, 915, mobile=True)
            if wanted("ble-telefon"):
                # Tylko widok formularza. Zastępujemy wykrywanie Web Bluetooth, bez dostępu do radia.
                manager.state["server"].update(bluetooth=False, ble_proxy=True)
                await phone.add_init_script("Object.defineProperty(navigator, 'bluetooth', {value: {}})")
            await login(phone)
            await open_tab(phone, "kanaly")
            if wanted("telefon"):
                await phone.screenshot(path=OUT / "panel-telefon.png")
            if wanted("menu"):
                await phone.click("#menu-toggle")
                await phone.locator("#main-nav").screenshot(path=OUT / "panel-menu.png")
                await phone.click("#menu-toggle")
            if wanted("ble-telefon"):
                await open_tab(phone, "parowanie")
                await phone.locator("#ble-mode", has_text="ten telefon").wait_for()
                await shot("parowanie", "section:has(#commission-form)", "panel-ble-telefon", phone)
            if wanted("energia-telefon"):
                await open_tab(phone, "energia")
                await phone.wait_for_selector("#energy-power svg")
                await shot("energia", "#tab-energia section", "panel-energia-telefon", phone)
        await system_screenshots(open_page, login, open_tab)
        await dtsu_screenshots(open_page, login, open_tab)
        await midea_screenshots(open_page, login, open_tab)
        await browser.close()
    await runner.cleanup()
    shutil.rmtree(demo_folder, ignore_errors=True)
    log_folder.cleanup()


asyncio.run(main())

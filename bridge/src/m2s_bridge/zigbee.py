# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sieć Zigbee w łączniku: biblioteka `zha` (bez Home Assistanta) w pętli asyncio łącznika.

Łącznik sam jest koordynatorem sieci Zigbee: paruje urządzenia, steruje nimi i trzyma grupy. Radio to
dongle z układem CC2652 (`znp`, np. Sonoff ZBDongle-P po USB), ESP32-C5/C6 z firmware `ot_rcp` przez
serwer Ziggurat (`ziggurat`; stos Zigbee na serwerze, w radiu tylko 802.15.4) albo - niesprawdzone -
dongle z układem Silicon Labs (`ezsp`).

Cała wiedza o sieci (klucz, PAN, urządzenia, liczniki ramek) jest w bazie `zigbee.db` w katalogu danych
Zigbee; serwer Ziggurat nie przechowuje stanu. Obok baza dostaje okresowo kopię sieci w formacie Open
Coordinator Backup (`coordinator_backup.json`, ten sam format co w Zigbee2MQTT). Oba pliki są w kopii
zapasowej (host/backup.sh), tak samo `level-limits.json` z maksymalną jasnością świateł.

Biblioteki Zigbee są opcjonalne (dodatek `zigbee` w pyproject.toml, instalowany w obrazie): moduł
importuje je dopiero przy starcie radia, więc łącznik bez nich działa normalnie, a testy reszty kodu ich
nie potrzebują. Błąd radia nie zatrzymuje łącznika - sieć Zigbee wraca w tle (ponawianie z narastającą
przerwą), a stan i błąd widać w panelu.

Dla core.py sieć jest źródłem węzłów jak kontroler Matter (`device_command`, `write_attribute`): każde
urządzenie to węzeł o kluczu z adresu IEEE z atrybutami w postaci Matter (zigbee_model.py).

Maksymalna jasność światła jest przeliczana tutaj: core.py zna tylko poziom logiczny (254 = ustawione
maksimum), a radio, pamięć zigpy, `_level_changes` i diagnostyka - surowy.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import json
import logging
import os
import random
import re
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Coroutine

from . import light
from . import zigbee_model as zm
from . import zigbee_switch, zigbee_transfer
from . import zigbee_z2s as z2s
from .config import ieee_of, is_zigbee, zigbee_key
from .zigbee_model import ZigbeeError, ZigbeeSettings

log = logging.getLogger(__name__)

RETRY_MIN_SEC = 5.0
RETRY_MAX_SEC = 120.0
RETRY_MAX_BOX_SEC = 15.0  # pudełko przez Wi-Fi: zwykle wraca samo po chwili (restart, przerwa Wi-Fi)
RECONCILE_SEC = 10.0  # dostępność i zmiany, których nie zgłosiło zdarzenie
BACKUP_EVERY_SEC = 6 * 3600
BACKUP_FIRST_SEC = 120.0
GROUP_SYNC_SEC = 600.0
PERMIT_DEFAULT_SEC = 300  # okno parowania z panelu: 5 min
PERMIT_MAX_SEC = 900
PERMIT_STEP_SEC = 254  # najdłużej na jedno otwarcie w Zigbee (Mgmt_Permit_Joining_req, 0xFF = bez końca)
PERMIT_RENEW_BEFORE_SEC = 30  # dłuższe okno: kolejne otwarcie tyle przed końcem poprzedniego
COMMAND_TIMEOUT_SEC = 10.0
RECONFIGURE_TIMEOUT_SEC = 120.0  # ponowne rozpoznanie: deskryptory, powiązania, raportowanie, odczyt atrybutów
TX_FAILURES_KEPT = 20
JOIN_LIST_KEPT = 20
JOIN_SLOW_SEC = 45
JOIN_HISTORY_SEC = 600
JOIN_UNRESOLVED = ("joining", "interview")
CAPABILITIES_KEPT = 32  # flagi zasilania z ostatnich ogłoszeń
# TO-Q-SY1-ZT ma zasilanie sieciowe mimo flagi w deskryptorze używanej przez zha.
MAINS_DESPITE_FLAG = ("_TZ3000_gzvniqjb", "TS0011")
REMOTE_WAKE_SEC = 5.0  # naciśnięcie w trakcie nieudanej próby ma sens tylko tuż po wybudzeniu
GROUP_PREFIX = "m2s:"  # nazwa natywnej grupy Zigbee dla grupy świateł łącznika
GROUP_ID_RANGE = (0x0100, 0xFEFF)  # jak w zha: poniżej 0x0100 przydzielają piloty touchlink
LIMITS_NAME = "level-limits.json"  # maksymalna jasność świateł: {adres IEEE: {endpoint: procent}}
TAKEOVER_NAME = "takeover.json"  # kopia z Zigbee2MQTT czekająca na zapis do radia (zawiera klucz sieci)
DISCOVERY_START_SEC = 30.0
DISCOVERY_INTERVAL_SEC = 5.0
DISCOVERY_LIMIT = 256
RESTORE_COUNTER_MARGIN = 10_000  # zapas nad świeżym licznikiem ramek sprzed zatrzymania Zigbee
ENERGY_SCAN_CHANNELS = zm.CHANNELS
# Piloty: klastry wyjściowe (OnOff, LevelControl, Scenes) wiązane z grupą, w której jest koordynator - jak
# `default_bind_group` 901 w Zigbee2MQTT. Piloty IKEA bez powiązania wysyłają przyciski na grupę 0x0000,
# a stos w pudełku z koordynatorem grupy 0 nie przyjmuje; powiązań z urządzeniem (unicast) część pilotów
# nie obsługuje. Pilot śpi, więc każde zapytanie ponawiamy, dopóki go nie obudzi naciśnięcie przycisku.
REMOTE_GROUP = 0x0385
REMOTE_BIND_CLUSTERS = (0x0006, 0x0008, 0x0005)
REMOTE_BIND_WINDOW_SEC = 90.0
REMOTE_BIND_TRY_SEC = 9.0

# Dostępność urządzeń zasilanych z sieci. Biblioteka zha uznaje je za niedostępne dopiero po
# `consider_unavailable_mains` ciszy i dwóch nieudanych pytaniach (co 30-45 s), czyli po 10 min z hakiem
# przy naszym `M2S_ZIGBEE_MAINS_TIMEOUT`. Łącznik pyta sam: urządzenie milczące `ping_sec` (domyślnie 180 s)
# dostaje odczyt jednego atrybutu. Po `ping_failures` (domyślnie 4) nieudanych odczytach z rzędu
# urządzenie jest niedostępne.
# Urządzeń na baterii (uśpionych) nie pytamy nigdy - zostaje im czas biblioteki.
KEEPALIVE_TICK_SEC = 5.0
PINGS_PER_TICK = 5  # najwyżej tyle nowych pytań na takt ...
PING_SPACING_SEC = 1.0  # ... startujących co sekundę; przy wielu urządzeniach odstęp rośnie (1 s na urządzenie)
PING_CONCURRENCY = 2
PING_TIMEOUT_SEC = 8.0
LEVEL_REPORT_GRACE_SEC = 1.1  # TRADFRI potrafi wysłać raport końcowy sekundę po rozjaśnieniu
LEVEL_READ_TIMEOUT_SEC = 2.0
OFFLINE_PING_DELAYS = (60.0, 120.0, 240.0, 300.0)  # powrót bez ogłoszenia się
REFRESH_DELAY_SEC = 1.0  # po ponownym dołączeniu urządzenie kończy start, zanim zapytamy o stan
REFRESH_TIMEOUT_SEC = 5.0
ZDO_DEVICE_ANNCE = 0x0013
# Czujnik IAS na baterii może zasnąć w trakcie rozpoznania, zanim poda typ i stan strefy. Jego następna
# ramka oznacza, że nie śpi - wtedy łącznik dopytuje o brakujące atrybuty, najwyżej raz na tyle sekund.
IAS_READ_GAP_SEC = 10.0
# Atrybuty stanu odczytywane po powrocie urządzenia (StartUpOnOff mogło zmienić stan bez raportu);
# tylko te, które urządzenie już zgłaszało (są w pamięci klastra).
STATE_ATTRS: dict[int, tuple[int, ...]] = {
    zm.ONOFF: (0x0000,),
    zm.LEVEL: (0x0000,),
    zm.COLOR: (0x0000, 0x0001, 0x0003, 0x0004, 0x0007, 0x0008),
    zm.WINDOW_COVERING: (0x0008, 0x0009),
}
PING_TARGETS = ((zm.BASIC, 0x0000), (zm.ONOFF, 0x0000))  # ZCLVersion (obowiązkowy), awaryjnie OnOff
# Radio, które przestało nadawać (zaobserwowane: płytka ot_rcp zresetowana pod serwerem Ziggurat - serwer
# dalej „działa”, ale każda ramka kończy się „transmit failure”). Gdy wszystkie urządzenia zasilane z sieci
# są niedostępne, a od RADIO_STALL_SEC nie przyszła żadna ramka, łącznik łączy się z radiem od nowa (serwer
# Ziggurat przy tym ustawia płytkę od początku). Kolejne próby co 15 min, 30 min, ... najwyżej co 4 h.
RADIO_STALL_SEC = 300.0
RADIO_RETRY_MIN_SEC = 900.0
RADIO_RETRY_MAX_SEC = 4 * 3600.0
RADIO_PROBE_TIMEOUT_SEC = 20.0  # pytanie samego radia, zanim łącznik uzna je za zepsute

ReadyCallback = Callable[[int, bool], Awaitable[None]]
GatewayFactory = Callable[[ZigbeeSettings, Path, "int | None"], Awaitable[Any]]
RestoreFunction = Callable[[ZigbeeSettings, Path, dict], Awaitable[None]]


# --- obiekty biblioteki -> zrzut (zigbee_model) -----------------------------------------------------


def _jsonable(value: Any) -> Any:
    """Wartość z pamięci zigpy -> JSON: typy zigpy to podklasy int/str/bytes (także wyliczenia)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def _cluster_cache(cluster: Any) -> dict[str, Any]:
    """Wartości atrybutów standardowych, które biblioteka już zna (bez zapytań do urządzenia)."""
    result: dict[str, Any] = {}
    for attr_id, attr_def in getattr(cluster, "attributes", {}).items():
        if getattr(attr_def, "is_manufacturer_specific", False):
            continue
        try:
            value = cluster.get(attr_id)
        except Exception:  # noqa: BLE001 - nietypowy klaster z quirka nie może zatrzymać zrzutu
            continue
        if value is not None:
            result[str(int(attr_id))] = _jsonable(value)
    return result


def _enum_name(value: Any) -> str | None:
    return None if value is None else str(getattr(value, "name", value))


def _power_source(device: Any) -> str:
    # Sprawdzanie dostępności nadal korzysta z flagi zha.
    if (getattr(device, "manufacturer", None), getattr(device, "model", None)) == MAINS_DESPITE_FLAG:
        return "Mains"
    mains = getattr(device, "is_mains_powered", None)
    return "Mains" if mains else "Battery" if mains is False else "Unknown"


def _capability_power(flags: Any) -> str | None:
    """Zasilanie z flag MAC, które urządzenie samo podaje w ogłoszeniu i w Node Descriptor.

    Bez flagi zasilania z sieci, ale ze stale włączonym odbiornikiem, opis jest niejednoznaczny - None."""
    if flags is None:
        return None
    if int(flags) & 0x04:
        return "Mains"
    return None if int(flags) & 0x08 else "Battery"


def snapshot_of(device: Any) -> dict[str, Any]:
    """Zrzut urządzenia zha (format opisany w zigbee_model.py)."""
    zigpy_device = device.device
    endpoints: dict[str, Any] = {}
    for ep_id, endpoint in getattr(zigpy_device, "endpoints", {}).items():
        if ep_id in zm.SKIPPED_ENDPOINTS or not hasattr(endpoint, "in_clusters"):
            continue
        endpoints[str(ep_id)] = {
            "profile": _jsonable(getattr(endpoint, "profile_id", None)),
            "device_type": _jsonable(getattr(endpoint, "device_type", None)),
            "in": {str(int(cid)): _cluster_cache(cluster) for cid, cluster in endpoint.in_clusters.items()},
            "out": sorted(int(cid) for cid in getattr(endpoint, "out_clusters", {})),
        }
    node_desc = getattr(zigpy_device, "node_desc", None)
    logical = _enum_name(getattr(node_desc, "logical_type", None)) if node_desc is not None else None
    status = getattr(device, "status", None)
    return {
        "ieee": str(device.ieee),
        "nwk": _jsonable(getattr(device, "nwk", None)),
        "manufacturer": getattr(device, "manufacturer", None),
        "model": getattr(device, "model", None),
        "firmware": getattr(device, "firmware_version", None),
        "quirk": getattr(device, "quirk_class", None),
        "power_source": _power_source(device),
        "logical_type": logical,
        "available": bool(getattr(device, "available", False)),
        "initialized": _enum_name(status) == "INITIALIZED",
        "last_seen": getattr(device, "last_seen", None),
        "lqi": _jsonable(getattr(device, "lqi", None)),
        "rssi": _jsonable(getattr(device, "rssi", None)),
        "endpoints": endpoints,
    }


def _neighbor_dict(entry: Any) -> dict[str, Any]:
    return {
        "ieee": str(getattr(entry, "ieee", "")) or None,
        "nwk": _jsonable(getattr(entry, "nwk", None)),
        "device_type": _enum_name(getattr(entry, "device_type", None)),
        "relationship": _enum_name(getattr(entry, "relationship", None)),
        "rx_on_when_idle": _enum_name(getattr(entry, "rx_on_when_idle", None)),
        "lqi": _jsonable(getattr(entry, "lqi", None)),
        "depth": _jsonable(getattr(entry, "depth", None)),
    }


def _route_dict(entry: Any) -> dict[str, Any]:
    return {
        "dest_nwk": _jsonable(getattr(entry, "DstNWK", None)),
        "next_hop": _jsonable(getattr(entry, "NextHop", None)),
        "status": _enum_name(getattr(entry, "RouteStatus", None)),
    }


def _describe(err: BaseException) -> str:
    if isinstance(err, TimeoutError) and not str(err):
        return "brak odpowiedzi (przekroczony czas) - urządzenie wyłączone, poza zasięgiem albo uśpione"
    text = str(err) or type(err).__name__
    if "CHANNEL_ACCESS_FAILURE" in text or "CCA" in text:
        text += " - kanał radiowy zakłócony (nadajnik nie dostał wolnego kanału); rozważ zmianę kanału Zigbee"
    return text


def _cluster_label(cluster_id: Any, cluster: Any) -> str:
    """`0x0006 On/Off` - numer klastra i nazwa z definicji zigpy (gdy jest)."""
    name = getattr(cluster, "name", None) if cluster is not None else None
    text = f"0x{int(cluster_id):04x}"
    return f"{text} {name}" if isinstance(name, str) and name else text


def _write_refusal(result: Any) -> str | None:
    """Status pierwszego nieudanego zapisu z odpowiedzi Write Attributes (None - wszystko zapisane).

    zigpy zwraca `[[WriteAttributesStatusRecord, ...]]`; przy pełnym sukcesie urządzenie odsyła jeden rekord
    SUCCESS (albo nic), przy błędzie - rekordy z kodem dla każdego odrzuconego atrybutu."""
    records = result[0] if isinstance(result, (list, tuple)) and result else result
    if records is None:
        return None
    if not isinstance(records, (list, tuple)):
        records = [records]
    for record in records:
        name = _enum_name(getattr(record, "status", None))
        if name is None and hasattr(record, "name"):
            name = _enum_name(record)  # sama odpowiedź domyślna ze statusem
        if name is not None and name not in ("SUCCESS", "0"):
            return name
    return None


@dataclasses.dataclass
class _Health:
    """Dostępność urządzenia według łącznika (ponad tym, co wie zha)."""

    failures: int = 0  # nieudane pytania z rzędu
    offline: bool = False
    returning: bool = False  # znów się odezwało; niedostępne do odczytu stanu (najwyżej kilka sekund)
    last_try: float = 0.0
    pinging: bool = False
    refreshing: bool = False


class _RadioListener:
    """Słuchacz aplikacji zigpy: każda ramka od urządzenia (także ogłoszenie Device_annce) to znak życia."""

    def __init__(self, service: "ZigbeeService") -> None:
        self._service = service

    def device_init_failure(self, device: Any) -> None:
        """zigpy zgłasza tu również nieudaną próbę odczytu pierwszego deskryptora."""
        ieee = str(device.ieee)
        entry = self._service.joining.get(ieee)
        if entry is None or entry["status"] not in ("joining", "interview"):
            return
        missing = getattr(device, "node_desc", None) is None
        entry["_failure"] = "no_descriptor" if missing else "incomplete"
        log.warning("Zigbee: %s - %s", ieee, "brak Node Descriptor" if missing else "rozpoznanie nieukończone")
        # Sygnał w czasie oczekiwania na odpowiedź nie uruchamia w zigpy drugiego
        # odczytu. Wykorzystaj go raz, dopiero gdy zakończy się bieżące zadanie.
        woke = entry.pop("_wake_at", None)
        if woke is not None and time.monotonic() - woke <= REMOTE_WAKE_SEC:
            self._service._queue_join_retry(device, entry)

    def device_capability(self, ieee: Any, flags: int) -> None:
        """Flagi z ogłoszenia Device_annce przekazane osobnym zdarzeniem pudełka (`zncp_radio.py`)."""
        self._service._note_capability(str(ieee), int(flags))

    def handle_message(self, sender: Any, profile: int, cluster: int, src_ep: int, dst_ep: int, message: bytes) -> None:
        try:
            self._service._on_frame(str(sender.ieee), int(profile), int(cluster))
            if profile == 0 and cluster == ZDO_DEVICE_ANNCE and len(message) >= 12:
                # Device_annce: [tsn][nwk u16][ieee 8][capability]
                self._service._note_capability(str(sender.ieee), message[11])
            # Komenda pilota (Scenes, OnOff, LevelControl). Odpowiedzi na odczyty
            # i raporty atrybutów nie są naciśnięciem i nie mogą zapętlić prób.
            if (profile in (zm.PROFILE_HA, zm.PROFILE_ZLL) and cluster in (0x0005, zm.ONOFF, zm.LEVEL)
                    and src_ep and len(message) >= 3 and message[0] & 0x0F == 0x01):
                self._service._join_wake(sender)
        except Exception:  # noqa: BLE001 - słuchacz nie może przerwać obsługi ramki w zigpy
            log.exception("Zigbee: obsługa ramki")


# --- prawdziwa biblioteka --------------------------------------------------------------------------


def _zigpy_config(settings: ZigbeeSettings, data_dir: Path, channel: int | None) -> dict[str, Any]:
    config: dict[str, Any] = {
        "database_path": str(data_dir / zm.DB_NAME),
        # Menedżer OTA aplikacji zigpy wyłączony: sam nie pyta internetu i nie rozgłasza Image Notify.
        # Aktualizacje firmware prowadzi łącznik (zigbee_ota.py, własny menedżer z dostawcami z panelu);
        # na zapytania urządzeń zigpy i tak zawsze odpowiada „brak obrazu”.
        "ota": {"enabled": False},
    }
    if channel is not None:
        config["network"] = {"channel": channel, "channels": [channel]}
    return config


def build_zha_data(settings: ZigbeeSettings, data_dir: Path, channel: int | None) -> Any:
    """Konfiguracja `zha.Gateway` (ZHAData) - osobno, żeby dało się ją sprawdzić bez radia."""
    import zhaquirks
    from zha.application.helpers import (
        CoordinatorConfiguration,
        DeviceOptions,
        QuirksConfiguration,
        ZHAConfiguration,
        ZHAData,
    )

    return ZHAData(
        config=ZHAConfiguration(
            coordinator_configuration=CoordinatorConfiguration(
                path=settings.path,
                baudrate=settings.baudrate,
                flow_control=settings.flow_control,  # type: ignore[arg-type]
                radio_type=settings.radio,
            ),
            quirks_configuration=QuirksConfiguration(enabled=True, setup_function=zhaquirks.setup),
            device_options=DeviceOptions(
                # Zasilane z sieci: po tylu sekundach ciszy zha pyta urządzenie, a bez odpowiedzi - niedostępne.
                # To tylko zabezpieczenie: szybciej (ok. 2 min) wykrywa to sprawdzanie w ZigbeeService.
                consider_unavailable_mains=settings.mains_unavailable_sec,
                consider_unavailable_battery=settings.battery_unavailable_sec,
                enable_identify_on_join=True,
            ),
        ),
        zigpy_config=_zigpy_config(settings, data_dir, channel),
    )


def _controller_class(radio: str) -> Any:
    """Klasa aplikacji zigpy dla radia (`m2s-ncp` spoza wyliczenia `RadioType` biblioteki zha)."""
    if radio == "m2s-ncp":
        from .zncp_radio import ControllerApplication

        return ControllerApplication
    from zha.application.const import RadioType

    return RadioType[radio].controller


class _BindResultsAtInfo(logging.Filter):
    """Wyniki powiązań i raportowania z konfiguracji zha (u niej DEBUG) w dzienniku łącznika jako INFO."""

    SHOWN = ("[%s] Bound cluster", "[%s] Failed to bind cluster", "[%s] Configured reporting",
             "[%s] Failed to configure reporting", "[%s] async_configure_cluster")

    def filter(self, record: logging.LogRecord) -> bool:
        if str(record.msg).startswith(self.SHOWN):
            if record.levelno < logging.INFO:
                record.levelno, record.levelname = logging.INFO, "INFO"
            return True
        return record.levelno >= logging.INFO


def show_bind_results() -> None:
    logger = logging.getLogger("zha.zigbee.cluster_config")
    if not any(isinstance(f, _BindResultsAtInfo) for f in logger.filters):
        logger.addFilter(_BindResultsAtInfo())
    if logger.getEffectiveLevel() > logging.DEBUG:
        logger.setLevel(logging.DEBUG)


def is_controller(zigpy_device: Any) -> bool:
    """Pilot albo przycisk: wysyła OnOff (klaster wyjściowy), a sam nie ma OnOff do sterowania."""
    endpoints = [ep for ep_id, ep in getattr(zigpy_device, "endpoints", {}).items()
                 if ep_id not in zm.SKIPPED_ENDPOINTS and hasattr(ep, "out_clusters")]
    sends = any(zm.ONOFF in ep.out_clusters for ep in endpoints)
    return sends and not any(zm.ONOFF in getattr(ep, "in_clusters", {}) for ep in endpoints)


def _binding_text(entry: Any) -> str:
    dst = entry.DstAddress
    target = f"grupa 0x{int(dst.nwk):04x}" if int(dst.addrmode) == 1 else f"{dst.ieee}:{int(dst.endpoint)}"
    return f"ep {int(entry.SrcEndpoint)} klaster 0x{int(entry.ClusterId):04x} -> {target}"


def _identify_done(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    err = task.exception()  # odebrany - bez „Task exception was never retrieved” w dzienniku
    if err is not None:
        log.info("Zigbee: mignięcie po sparowaniu (%s) nie doszło: %s - zwykle urządzenie na baterii już śpi",
                 task.get_name().removesuffix(" trigger_effect identify"), _describe(err))


def quiet_identify_on_join(gateway: Any) -> None:
    """`zha` po sparowaniu każe urządzeniu mignąć (Identify) w osobnym zadaniu bez obsługi błędu; urządzenie
    na baterii zwykle już śpi i błąd doręczenia trafiał do dziennika jako nieobsłużony wyjątek zadania."""
    original = gateway.async_create_task

    def create_task(target: Any, name: str | None = None, eager_start: bool = False) -> asyncio.Task[Any]:
        task = original(target, name=name, eager_start=eager_start)
        if name and name.endswith("trigger_effect identify"):
            task.add_done_callback(_identify_done)
        return task

    gateway.async_create_task = create_task


@asynccontextmanager
async def diagnostic_controller(settings: ZigbeeSettings, directory: Path) -> AsyncIterator[Any]:
    """Połączenie diagnostyczne bez bazy i bez inicjalizacji sieci przez zigpy."""
    config = _zigpy_config(settings, directory, None)
    config.pop("database_path")
    config["device"] = {"path": settings.path, "baudrate": settings.baudrate}
    app = _controller_class(settings.radio)(config)
    try:
        await app.connect()
        yield app
    finally:
        await app.shutdown()


async def create_gateway(
    settings: ZigbeeSettings, data_dir: Path, channel: int | None, *, auto_form: bool = True,
) -> Any:
    """Uruchamia `zha.Gateway`: radio, sieć (nowa na podanym kanale, gdy radio jej nie ma), urządzenia z bazy."""
    if settings.radio == "m2s-ncp":
        from .zncp_radio import ControllerApplication, gateway_class

        Gateway = gateway_class()
        guard = zigbee_transfer.load_guard(data_dir)
        if not auto_form or guard is not None:
            class ExistingNetworkController(ControllerApplication):
                async def initialize(self, *, auto_form: bool = False) -> None:
                    if guard is not None:
                        await zigbee_transfer.verify(self, guard, settings.path.startswith("box://"))
                    await super().initialize(auto_form=False)

                async def startup(self, *, auto_form: bool = False) -> None:
                    # ZHA wywołuje startup(auto_form=True), także gdy sieć została już przejęta.
                    await super().startup(auto_form=False)

            class ExistingNetworkGateway(Gateway):
                def get_application_controller_data(self) -> tuple[type, dict[str, Any]]:
                    _, config = super().get_application_controller_data()
                    return ExistingNetworkController, config

            Gateway = ExistingNetworkGateway
    else:
        from zha.application.gateway import Gateway

    gateway = await Gateway.async_from_config(build_zha_data(settings, data_dir, channel))
    quiet_identify_on_join(gateway)
    show_bind_results()
    await gateway.async_initialize()
    try:
        await gateway.async_initialize_devices_and_entities()
    except BaseException:
        await gateway.shutdown()
        raise
    return gateway


def _check_box_identity(app: Any, expected: tuple[str, str]) -> None:
    if app.client.box_identity != expected:
        raise ZigbeeError("łącznik jest połączony z innym pudełkiem Zigbee")


def _restored_network_matches(app: Any, saved: dict[str, Any], margin: int) -> bool:
    current = app.backups.from_network_state().as_open_coordinator_json()
    fields = ("coordinator_ieee", "pan_id", "extended_pan_id", "channel", "nwk_update_id")
    current_key, saved_key = current["network_key"], saved["network_key"]
    return (
        all(current[field] == saved[field] for field in fields)
        and current_key["key"] == saved_key["key"]
        and current_key["sequence_number"] == saved_key["sequence_number"]
        and current_key["frame_counter"] >= saved_key["frame_counter"] + margin
    )


async def restore_backup(
    settings: ZigbeeSettings, data_dir: Path, backup: dict[str, Any], *,
    box_identity: tuple[str, str] | None = None,
) -> None:
    """Zapisuje sieć z kopii Open Coordinator Backup do radia (jak `zigpy radio ... restore`)."""
    import zigpy.backups
    import zigpy.exceptions

    controller = _controller_class(settings.radio)
    config = _zigpy_config(settings, data_dir, None)
    config["device"] = {"path": settings.path, "baudrate": settings.baudrate, "flow_control": settings.flow_control}
    app = await controller.new(config=config, auto_form=False, start_radio=False)
    try:
        await app.connect()
        if box_identity is not None:
            _check_box_identity(app, box_identity)
            try:
                await app.load_network_info()
            except zigpy.exceptions.NetworkNotFormed:
                pass
            else:
                _check_box_identity(app, box_identity)
                if _restored_network_matches(app, backup, 0):
                    return  # radio nadal ma starą sieć lub poprzednie przywracanie zdążyło zakończyć FORM
        await app.backups.restore_backup(
            zigpy.backups.NetworkBackup.from_open_coordinator_json(backup), counter_increment=RESTORE_COUNTER_MARGIN,
        )
        if box_identity is not None:
            _check_box_identity(app, box_identity)
            if not _restored_network_matches(app, backup, RESTORE_COUNTER_MARGIN):
                raise ZigbeeError("radio nie odtworzyło parametrów sieci Zigbee z kopii")
    finally:
        await app.shutdown()


# --- usługa ------------------------------------------------------------------------------------------


def _discovery_targets(backup: dict[str, Any], devices: dict[str, str] | None) -> list[str]:
    """Po imporcie pytaj o znane IEEE. Krótkie adresy z kopii mogły się już zmienić."""
    targets: dict[str, int] = {}
    for entry in backup.get("devices") or []:
        address = entry.get("ieee_address") if isinstance(entry, dict) else None
        if not isinstance(address, str) or not re.fullmatch(r"[a-fA-F0-9]{16}", address):
            continue
        ieee = address.lower()
        if ieee in ("0" * 16, "f" * 16, backup["coordinator_ieee"].lower()):
            continue
        if devices is not None and ieee not in devices:
            continue
        targets[ieee] = 0 if devices and devices[ieee] == "Router" else 1
    return sorted(targets, key=targets.get)[:DISCOVERY_LIMIT]


async def _request_nwk(app: Any, ieee: str) -> None:
    """zigpy obsłuży NWK_addr_rsp przez handle_join po odpowiedzi z sieci."""
    import zigpy.types as t
    import zigpy.zdo
    from zigpy.zdo.types import AddrRequestType, ZDOCmd

    await zigpy.zdo.broadcast(
        app, ZDOCmd.NWK_addr_req, grpid=None, radius=0,
        IEEEAddr=t.EUI64.convert(ieee), RequestType=AddrRequestType.Single, StartIndex=0,
    )


class ZigbeeService:
    """Cykl życia sieci Zigbee w łączniku i jej obsługa dla core.py, manager.py i panelu."""

    def __init__(
        self,
        settings: ZigbeeSettings,
        core: Any,
        data_dir: Path | None = None,
        gateway_factory: GatewayFactory | None = None,
        restorer: RestoreFunction | None = None,
    ) -> None:
        self.settings = settings
        self.core = core
        self.data_dir = Path(data_dir if data_dir is not None else settings.data_dir)
        self._factory = gateway_factory or create_gateway
        self._restorer = restorer or restore_backup
        self.gateway: Any = None
        self.state = "disabled" if not settings.enabled else "starting"
        self.error: str | None = None
        self.on_ready: ReadyCallback | None = None  # manager: urządzenie gotowe (nowe albo po ponownym dołączeniu)
        self.on_connected: Callable[[], Awaitable[Any]] | None = None  # manager: sieć działa (kanały nowych urządzeń)
        # Piloty (remotes.py): komenda wysłana przez urządzenie (`zha_event`) -> (klucz węzła, dane zdarzenia, model).
        self.on_remote_event: Callable[[int, dict[str, Any], str], None] | None = None
        self.joining: collections.OrderedDict[str, dict[str, Any]] = collections.OrderedDict()
        self._capabilities: collections.OrderedDict[str, int] = collections.OrderedDict()  # IEEE -> flagi z ogłoszenia
        self.permit_until = 0.0
        self._permit_task: asyncio.Task[None] | None = None
        self.tx_failures: collections.deque[dict[str, Any]] = collections.deque(maxlen=TX_FAILURES_KEPT)
        self.energy: dict[str, Any] | None = None
        self.topology_at: float | None = None
        self.backup_at: float | None = None
        self.backup_error: str | None = None
        self.restarts = 0
        self._wake = asyncio.Event()
        self._lost = asyncio.Event()
        self._pushed: dict[int, dict[str, Any]] = {}
        self._dirty: set[str] = set()
        self._flush_handle: asyncio.TimerHandle | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._cluster_unsubs: dict[str, list[Callable[[], None]]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._level_changes: dict[tuple[str, int], tuple[int, asyncio.Task[Any]]] = {}
        self._limits = self._load_limits()
        # (IEEE, endpoint, atrybut) -> ostatnio wysłana para (logiczny, surowy): podwójne zaokrąglenie
        # nie zmienia wtedy procentu ustawionego w SUPLA.
        self._sent_levels: dict[tuple[str, int, int], tuple[int, int]] = {}
        # Tylko raport lub odczyt z lampy. W pamięci klastra jest też stan przewidywany.
        self._reported_white: dict[tuple[str, int], int] = {}
        self._switches: dict[tuple[str, int], object] = {}
        self._next_switch_lookup = 0.0
        # Czujniki IAS bez typu albo stanu strefy (adres IEEE -> najwcześniejsza kolejna próba, zegar `clock`).
        self._ias_pending: dict[str, float] = {}
        self._desired_groups: dict[str, set[tuple[str, int]]] = {}
        self._group_lock = asyncio.Lock()
        self._busy: str | None = None  # długa operacja (zmiana kanału, skan) - drugiej nie zaczynamy
        self._lifecycle = asyncio.Lock()
        self._z2s_busy = False
        # Dostępność urządzeń zasilanych z sieci (adres IEEE -> stan); zegar i odstępy podmieniane w testach.
        self._health: dict[str, _Health] = {}
        self._ping_slots = asyncio.Semaphore(PING_CONCURRENCY)
        self._started_at = 0.0
        self._last_frame = 0.0
        self._radio_next = 0.0  # najwcześniejsza kolejna próba ponownego połączenia z radiem (zegar `clock`)
        self.radio_stalls = 0  # próby z rzędu bez ramki od urządzeń pomiędzy nimi
        self._radio_probing = False
        self.radio_probe: dict[str, Any] | None = None  # ostatnie sprawdzenie radia, które odpowiedziało
        self.radio_restart: dict[str, Any] | None = None  # ostatnia taka próba - dla panelu
        self.clock: Callable[[], float] = time.time  # ten sam zegar co `last_seen` w zigpy
        self.ping_spacing = PING_SPACING_SEC
        self.refresh_delay = REFRESH_DELAY_SEC

    # --- konfiguracja i stan -----------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    @property
    def running(self) -> bool:
        return self.state == "running" and self.gateway is not None

    def _path(self, name: str) -> Path:
        return self.data_dir / name

    def setup_choice(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self._path(zm.SETUP_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def configured(self) -> bool:
        """Sieć wybrana w kreatorze albo baza z poprzednich uruchomień (np. po odtworzeniu kopii)."""
        return self.setup_choice() is not None or self._path(zm.DB_NAME).exists()

    def _write_private(self, name: str, data: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        z2s.write_json(self._path(name), data)

    # --- maksymalna jasność świateł --------------------------------------------------------------

    def _load_limits(self) -> dict[tuple[str, int], int]:
        try:
            data = json.loads(self._path(LIMITS_NAME).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as err:
            log.error("Zigbee: nie odczytano maksymalnej jasności świateł (%s): %s", LIMITS_NAME, err)
            return {}
        low, high = zm.LEVEL_LIMIT_RANGE
        limits: dict[tuple[str, int], int] = {}
        for ieee, endpoints in (data.items() if isinstance(data, dict) else ()):
            for ep, percent in (endpoints.items() if isinstance(endpoints, dict) else ()):
                if str(ep).isdecimal() and type(percent) is int and low <= percent < high:
                    limits[ieee, int(ep)] = percent
                else:
                    log.warning("Zigbee: pominięto niepoprawną maksymalną jasność %s, endpoint %s", ieee, ep)
        return limits

    def _save_limits(self, limits: dict[tuple[str, int], int]) -> None:
        data: dict[str, dict[str, int]] = {}
        for (ieee, ep), percent in sorted(limits.items()):
            data.setdefault(ieee, {})[str(ep)] = percent
        self._write_private(LIMITS_NAME, data)
        self._limits = limits

    def _forget_levels(self, ieee: str, endpoint_id: int | None = None) -> None:
        for key in [k for k in self._sent_levels if k[0] == ieee and endpoint_id in (None, k[1])]:
            del self._sent_levels[key]

    def _limit(self, ieee: str, endpoint_id: int) -> int:
        return zm.limit_level(self._limits.get((ieee, endpoint_id), 100))

    def _raw_level(self, ieee: str, endpoint_id: int, attribute: int, level: int) -> int:
        """Poziom do wysłania; zapamiętuje parę dla `_logical_level`."""
        raw = zm.to_raw_level(level, self._limit(ieee, endpoint_id))
        if (ieee, endpoint_id) in self._limits:
            self._sent_levels[ieee, endpoint_id, attribute] = (level, raw)
        return raw

    def _logical_level(self, ieee: str, endpoint_id: int, attribute: int, raw: Any) -> Any:
        if (ieee, endpoint_id) not in self._limits or isinstance(raw, bool) or not isinstance(raw, int):
            return raw
        sent = self._sent_levels.get((ieee, endpoint_id, attribute))
        if sent is not None and sent[1] == raw:
            return sent[0]
        return zm.to_logical_level(raw, self._limit(ieee, endpoint_id))

    def _limited(self, command: zm.ZclCommand, ieee: str, endpoint_id: int) -> zm.ZclCommand:
        """Komenda jasności z poziomem surowym dla tego światła; inne bez zmian."""
        if command.cluster != zm.LEVEL:
            return command
        raw = self._raw_level(ieee, endpoint_id, 0, command.args["level"])
        return dataclasses.replace(
            command, args={**command.args, "level": raw}, expected={**command.expected, (zm.LEVEL, 0): raw},
        )

    def _node(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Węzeł dla core.py: jak `zm.node_of`, z poziomami w skali logicznej."""
        node = zm.node_of(snapshot)
        ieee, attributes = snapshot["ieee"], node["attributes"]
        for limited, ep in self._limits:
            if limited != ieee:
                continue
            for attribute in zm.LEVEL_LIMITED_ATTRS:
                path = f"{ep}/{zm.LEVEL}/{attribute}"
                if path in attributes:
                    attributes[path] = self._logical_level(ieee, ep, attribute, attributes[path])
        return node

    def _over_limit(self, device: Any, endpoint_id: int) -> int | None:
        """Surowe maksimum światła, gdy pamiętany przez nie poziom jest wyższy (ustawiony przed
        ograniczeniem albo pilotem); inaczej None. Samo On przywróciłoby wtedy ten wyższy poziom."""
        ieee = str(device.ieee)
        if (ieee, endpoint_id) not in self._limits:
            return None
        endpoint = device.device.endpoints.get(endpoint_id)
        cluster = endpoint.in_clusters.get(zm.LEVEL) if endpoint is not None else None
        level = cluster.get(0) if cluster is not None else None
        limit = self._limit(ieee, endpoint_id)
        if isinstance(level, int) and not isinstance(level, bool) and limit < level <= light.MAX_LEVEL:
            return limit
        return None

    def _on_within_limit(self, command: zm.ZclCommand, device: Any, endpoint_id: int) -> zm.ZclCommand:
        """Włączenie światła pamiętającego poziom ponad maksimum idzie jako MoveToLevelWithOnOff do maksimum."""
        if command.cluster != zm.ONOFF or command.expected.get((zm.ONOFF, 0)) is not True:
            return command
        limit = self._over_limit(device, endpoint_id)
        if limit is None:
            return command
        self._sent_levels[str(device.ieee), endpoint_id, 0] = (light.MAX_LEVEL, limit)
        return zm.ZclCommand(
            zm.LEVEL, "move_to_level_with_on_off", {"level": limit, "transition_time": light.TRANSITION},
            {(zm.LEVEL, 0): limit, (zm.ONOFF, 0): True},
        )

    def group_over_limit(self, group_name: str) -> bool:
        """Czy któreś światło natywnej grupy pamięta poziom ponad swoje maksimum (wtedy On idzie osobno)."""
        group = self._zigpy_groups().get(group_name) if self.running else None
        if group is None or not self._limits:
            return False
        devices = {str(d.ieee): d for d in self._devices()}
        return any(
            ieee in devices and self._over_limit(devices[ieee], ep) is not None for ieee, ep in self._members_of(group)
        )

    def max_brightness(self, node_id: int, endpoint_id: int) -> int:
        """Maksymalna jasność światła w procentach (100 = bez ograniczenia)."""
        return self._limits.get((ieee_of(node_id), endpoint_id), 100)

    def group_max_level(self, group_name: str) -> int | None:
        """Wspólny najwyższy poziom świateł natywnej grupy; None, gdy jest różny.

        Liczą się wszyscy członkowie grupy w sieci, także niedostępni - ramka grupowa do nich dociera."""
        group = self._zigpy_groups().get(group_name) if self.running else None
        members = self._members_of(group) if group is not None else set()
        limits = {self._limit(ieee, ep) for ieee, ep in members} or {light.MAX_LEVEL}
        return limits.pop() if len(limits) == 1 else None

    async def set_max_brightness(self, node_id: int, endpoint_id: int, percent: int) -> str | None:
        """Zapisuje maksymalną jasność światła. Świecące jaśniej jest od razu przyciemniane.

        Zwraca opis kłopotu z przyciemnieniem (ustawienie jest już wtedy zapisane) albo None."""
        low, high = zm.LEVEL_LIMIT_RANGE
        if type(percent) is not int or not low <= percent <= high:
            raise ZigbeeError(f"maksymalna jasność: {low}-{high} %")
        device = self._device(node_id)
        cluster = self._cluster(device, endpoint_id, zm.LEVEL)
        ieee = str(device.ieee)
        key = (ieee, endpoint_id)
        limits = {k: v for k, v in self._limits.items() if k != key}
        if percent < high:
            limits[key] = percent
        try:
            self._save_limits(limits)
        except OSError as err:
            raise ZigbeeError(f"nie zapisano maksymalnej jasności: {err}") from None
        self._forget_levels(ieee, endpoint_id)
        log.info("Zigbee: %s ep %d - maksymalna jasność %d%%", ieee, endpoint_id, percent)
        self._pushed.pop(node_id, None)  # ten sam poziom surowy znaczy teraz inny procent
        await self._push(device)
        pending = self._level_changes.get(key)
        level = pending[0] if pending else cluster.get(0)
        onoff = device.device.endpoints[endpoint_id].in_clusters.get(zm.ONOFF)
        if (onoff is not None and not onoff.get(0)) or not isinstance(level, int) \
                or not self._limit(ieee, endpoint_id) < level <= light.MAX_LEVEL:
            return None
        if self._down(ieee) or not device.available:
            return "światło jest niedostępne"
        try:
            await self.device_command(node_id, endpoint_id, zm.LEVEL, "MoveToLevel",
                                      {"level": light.MAX_LEVEL, "transitionTime": light.TRANSITION})
        except ZigbeeError as err:
            return str(err)
        return None

    async def setup_new(self, channel: int) -> None:
        """Kreator: nowa sieć na wybranym kanale (powstanie przy najbliższym starcie radia)."""
        if channel not in zm.CHANNELS:
            raise ZigbeeError("kanał Zigbee: 11-26")
        if self._z2s_busy or self._z2s_pending() or self.configured():
            raise ZigbeeError("sieć Zigbee już jest - kreator służy tylko do pierwszego uruchomienia")
        self._write_private(zm.SETUP_NAME, {"mode": "new", "channel": channel, "at": int(time.time())})
        log.info("Zigbee: wybrano nową sieć na kanale %d", channel)
        self._wake.set()

    async def setup_takeover(
        self, backup: dict[str, Any], *, devices: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Kreator: przejęcie sieci z kopii Zigbee2MQTT (`coordinator_backup.json`); zwraca podsumowanie."""
        summary = zm.check_backup(backup)
        if self._z2s_busy or self._z2s_pending() or self.configured():
            raise ZigbeeError("sieć Zigbee już jest - kreator służy tylko do pierwszego uruchomienia")
        targets = _discovery_targets(backup, devices)
        self._write_private(TAKEOVER_NAME, backup)
        self._write_private(
            zm.SETUP_NAME,
            {"mode": "takeover", "channel": summary["channel"], "source": summary["source"], "at": int(time.time()),
             "discover": targets},
        )
        log.info(
            "Zigbee: przejęcie sieci z kopii (%s, kanał %d, urządzeń w kopii %d)",
            summary["source"], summary["channel"], summary["devices"],
        )
        self._wake.set()
        return summary

    def _z2s_pending(self) -> bool:
        try:
            record = z2s.load_state(self.data_dir)
        except ZigbeeError:
            return True  # uszkodzony znacznik nie daje podstaw do uruchomienia sieci
        return record is not None and record["phase"] != "imported"

    def z2s_status(self) -> dict[str, Any]:
        """Stan importu i kopii do przywrócenia, bez danych sieci."""
        try:
            record = z2s.load_state(self.data_dir)
        except ZigbeeError as err:
            return {"available": False, "busy": self._z2s_busy, "pending": True, "error": str(err)}
        status: dict[str, Any] = {"available": False, "busy": self._z2s_busy, "pending": False}
        if record is not None:
            archive = self._path(record["archive"])
            status.update(
                available=archive.is_dir() and (not record["had_network"] or (archive / zm.BACKUP_NAME).is_file()),
                pending=record["phase"] != "imported",
                radio_id=record["radio_id"], had_network=record["had_network"], phase=record["phase"],
                at=record["at"],
            )
        return status

    def _z2s_target(self, radio_id: str) -> Any:
        from .box_link import KIND_ZNCP, LinkError, load_target

        try:
            target = load_target(Path(self.settings.path.removeprefix("box://") or "/config/radios.json"), KIND_ZNCP)
        except LinkError as err:
            raise ZigbeeError(str(err)) from None
        if target.box_id != radio_id:
            raise ZigbeeError("aktywne pudełko Zigbee zmieniło się")
        return target

    @asynccontextmanager
    async def _z2s_operation(self, name: str) -> AsyncIterator[None]:
        from .radios import RadioError

        if self.settings.radio != "m2s-ncp" or not self.settings.path.startswith("box://"):
            raise ZigbeeError("import Z2S wymaga aktywnego pudełka Zigbee po Wi-Fi")
        if self._busy:
            raise ZigbeeError(f"trwa inna operacja: {self._busy}")
        if self.permit_open:
            raise ZigbeeError("zamknij parowanie Zigbee przed zmianą sieci")
        self._busy, self._z2s_busy = name, True
        try:
            async with self._lifecycle:
                try:
                    yield
                except BaseException as err:
                    if self._z2s_pending() and self.state in ("maintenance", "starting"):
                        self.state, self.error = "error", "import Z2S wymaga przywrócenia poprzedniego stanu"
                        await self._shutdown(final=True)
                    if isinstance(err, RadioError):
                        raise ZigbeeError(str(err)) from None
                    if isinstance(err, Exception) and not isinstance(err, ZigbeeError):
                        raise ZigbeeError(f"{name}: {type(err).__name__}") from None
                    raise
        finally:
            self._busy, self._z2s_busy = None, False
            self._wake.set()

    async def _z2s_live_backup(self, replace: bool, box_identity: tuple[str, str]) -> dict[str, Any] | None:
        from . import zncp

        async def read(app: Any) -> dict[str, Any] | None:
            _check_box_identity(app, box_identity)
            info = await app.client.net_info()
            _check_box_identity(app, box_identity)
            if info.state == zncp.NET_NONE:
                return None
            if info.state != zncp.NET_UP:
                raise ZigbeeError("pudełko Zigbee nie zakończyło uruchamiania sieci")
            if info.permit_left:
                raise ZigbeeError("zamknij parowanie Zigbee przed zmianą sieci")
            if not replace:
                raise ZigbeeError("pudełko ma działającą sieć Zigbee - potwierdź jej zastąpienie")
            backup = await app.backups.create_backup(load_devices=True)
            _check_box_identity(app, box_identity)
            data = backup.as_open_coordinator_json()
            zm.check_backup(data)
            return data

        if self.gateway is not None:
            return await read(self.gateway.application_controller)
        async with diagnostic_controller(self.settings, self.data_dir) as app:
            return await read(app)

    async def import_z2s(self, *, replace: bool, radio_id: str, upload: Callable[[], Awaitable[None]]) -> dict[str, Any]:
        """Przejmuje sieć po migracji w radiu, z prywatną kopią poprzedniego stanu Zigbee."""
        async with self._z2s_operation("import Z2S"):
            previous = z2s.load_state(self.data_dir)
            if previous is not None and previous["phase"] != "imported":
                raise ZigbeeError("najpierw przywróć stan sprzed poprzedniego importu Z2S")
            configured = self.configured()
            if configured and not replace:
                raise ZigbeeError("Zigbee jest skonfigurowane - potwierdź zastąpienie sieci")
            if self._path(TAKEOVER_NAME).exists():
                raise ZigbeeError("najpierw zakończ przejęcie sieci Zigbee z poprzedniej kopii")
            target = self._z2s_target(radio_id)
            box_identity = (target.box_id, target.pin)
            backup = await self._z2s_live_backup(replace, box_identity)
            if configured and backup is None:
                raise ZigbeeError("brak działającej sieci w radiu, nie można zrobić aktualnej kopii Zigbee")
            if backup is not None and backup["network_key"]["frame_counter"] > 0xFFFFFFFF - RESTORE_COUNTER_MARGIN:
                raise ZigbeeError("licznik ramek Zigbee jest za wysoki do przywrócenia z kopii")
            self.state = "maintenance"
            await self._shutdown(final=True, strict=True)
            archive = z2s.stage(self.data_dir, backup)
            record = {
                "archive": archive.name, "radio_id": radio_id, "pin": target.pin,
                "phase": "pending", "had_network": backup is not None, "at": int(time.time()),
            }
            z2s.write_json(self._path(z2s.STATE), record)
            if previous is not None:
                shutil.rmtree(self._path(previous["archive"]), ignore_errors=True)
            await upload()
            if self._z2s_target(radio_id).pin != record["pin"]:
                raise ZigbeeError("pudełko Zigbee ma inny certyfikat")
            z2s.clear_network_files(self.data_dir)
            self._write_private(zm.SETUP_NAME, {"mode": "z2s", "at": record["at"]})
            self.joining.clear()
            self.backup_at, self.backup_error = None, None
            self.state = "starting"
            await self._start(auto_form=False, box_identity=box_identity)
            z2s.write_json(self._path(z2s.STATE), {**record, "phase": "imported"})
            self.state, self.error = "running", None
            await self.export_backup()
            return {"rollback": True, "network": self._network_info()}

    async def _z2s_erase_network(self, box_identity: tuple[str, str]) -> None:
        """Przywrócenie radia, na którym przed importem nie było sieci Zigbee."""
        from . import zncp

        async with diagnostic_controller(self.settings, self.data_dir) as app:
            client = app.client
            _check_box_identity(app, box_identity)
            info = await client.net_info()
            _check_box_identity(app, box_identity)
            if info.state == zncp.NET_NONE:
                return
            await client.request_ok(zncp.RESET, b"\x01")
            async with asyncio.timeout(45):
                while True:
                    await asyncio.sleep(1)
                    if await client.wait_connected(5):
                        _check_box_identity(app, box_identity)
                        with contextlib.suppress(zncp.NcpError):
                            if (await client.net_info()).state == zncp.NET_NONE:
                                _check_box_identity(app, box_identity)
                                return

    async def rollback_z2s(self) -> dict[str, Any]:
        """Odtwarza poprzednią sieć i jej bazę albo wraca do pustego radia i kreatora."""
        async with self._z2s_operation("przywracanie sieci sprzed importu Z2S"):
            record = z2s.load_state(self.data_dir)
            if record is None or not self.z2s_status()["available"]:
                raise ZigbeeError("brak kopii sieci sprzed importu Z2S")
            target = self._z2s_target(record["radio_id"])
            if target.pin != record["pin"]:
                raise ZigbeeError("pudełko Zigbee ma inny certyfikat niż zapisany przy imporcie")
            box_identity = (target.box_id, target.pin)
            archive = self._path(record["archive"])
            backup = None
            if record["had_network"]:
                backup = json.loads((archive / zm.BACKUP_NAME).read_text(encoding="utf-8"))
                zm.check_backup(backup)
            self.state = "maintenance"
            await self._shutdown(final=True, strict=True)
            z2s.write_json(self._path(z2s.STATE), {**record, "phase": "rolling_back"})
            if backup is not None:
                with tempfile.TemporaryDirectory(prefix="z2s-restore-", dir=self.data_dir) as temporary:
                    if self._restorer is restore_backup:
                        await restore_backup(self.settings, Path(temporary), backup, box_identity=box_identity)
                    else:
                        await self._restorer(self.settings, Path(temporary), backup)
            else:
                await self._z2s_erase_network(box_identity)
            z2s.restore_network_files(self.data_dir, archive)
            self.joining.clear()
            self.backup_at, self.backup_error = None, None
            if backup is not None and not self.configured():
                self._write_private(zm.SETUP_NAME, {"mode": "z2s", "at": record["at"]})
            if self.configured():
                self.state = "starting"
                await self._start(auto_form=False, box_identity=box_identity)
                self.state = "running"
            else:
                self.state = "setup"
            z2s.forget(self.data_dir, archive)
            self.error = None
            await self.export_backup()
            return {"rollback": False, "network": self._network_info()}

    def status(self) -> dict[str, Any]:
        """Stan dla panelu - bez klucza sieci."""
        result: dict[str, Any] = {
            "enabled": self.enabled,
            "state": self.state,
            "error": self.error,
            "radio": self.settings.radio,
            "path": self.settings.path,
            "default_channel": self.settings.channel,
            "preferred_channels": list(zm.PREFERRED_CHANNELS),
            "setup": self.setup_choice(),
            "permit_left": max(0, round(self.permit_until - time.monotonic())) if self.running else 0,
            "joining": [
                {"ieee": item["ieee"], "manufacturer": item["manufacturer"], "model": item["model"], "at": item["at"], "status": status,
                 "slow": self._join_slow(item, status), "power": self._join_power(item)}
                for item in self.joining.values() if (status := self._join_status(item)) is not None
            ],
            "tx_failures": list(self.tx_failures),
            "energy": self.energy,
            "busy": self._busy,
            "backup_at": self.backup_at,
            "backup_error": self.backup_error,
            "radio_restart": self.radio_restart,
            "radio_probe": self.radio_probe,
            "restart_hint": self.restart_hint(),
            "topology_at": self.topology_at,
            "availability": {
                "ping_sec": self.settings.ping_sec,
                "ping_failures": self.settings.ping_failures,
                "battery_timeout_sec": self.settings.battery_unavailable_sec,
            },
        }
        if result["setup"]:
            result["setup"].pop("discover", None)
        if self.running:
            result["network"] = self._network_info()
            result["devices"] = sum(1 for d in self._devices() if d is not None)
            pinged = sum(1 for d in self._devices() if self._pingable(d))
            result["availability"]["ping_interval_sec"] = self.ping_interval(pinged) if self.settings.ping_sec else None
            result["availability"]["offline"] = sorted(i for i, h in self._health.items() if h.offline)
        return result

    def _network_info(self) -> dict[str, Any] | None:
        """Kanał, PAN i adres koordynatora z bramy (bez klucza sieci); także w trakcie startu."""
        try:
            state = self.gateway.application_controller.state
            network, node = state.network_info, state.node_info
            return {
                "channel": int(network.channel),
                "pan_id": f"0x{int(network.pan_id):04x}",
                "extended_pan_id": str(network.extended_pan_id),
                "coordinator_ieee": str(node.ieee),
            }
        except Exception:  # noqa: BLE001 - stan sieci tylko dla informacji
            return None

    # --- pętla główna --------------------------------------------------------------------------

    async def run(self) -> None:
        """Zadanie w tle łącznika: start radia, praca, a po błędzie ponowna próba (bez końca)."""
        if not self.enabled:
            return
        delay = RETRY_MIN_SEC
        try:
            while True:
                lost = None
                retry = False
                async with self._lifecycle:
                    self._wake.clear()
                    if self._z2s_pending():
                        self.state, self.error = "error", "import Z2S wymaga przywrócenia poprzedniego stanu"
                    elif not self.configured():
                        self.state, self.error = "setup", None
                    else:
                        try:
                            if not self.running:
                                self.state = "starting"
                                await self._start()
                                self.state, self.error = "running", None
                            lost, delay = self._lost, RETRY_MIN_SEC
                        except Exception as err:  # noqa: BLE001 - radio nie może zatrzymać łącznika
                            self.error = _describe(err)
                            log.warning("Zigbee: %s - ponowna próba za %.0f s", self.error, delay)
                            await self._shutdown()
                            retry = True
                    if retry:
                        self.state = "error"
                        self.restarts += 1
                if lost is not None:
                    await lost.wait()
                    async with self._lifecycle:
                        if lost is not self._lost or not self.running:
                            continue  # zakończenie sesji podczas importu lub przywracania
                        self.error = "utracono połączenie z radiem Zigbee"
                        await self._shutdown()
                        self.state = "error"
                        self.restarts += 1
                    retry = True
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(delay if retry else None):
                        await self._wake.wait()
                if retry:
                    delay = min(delay * 2, self.retry_max_sec())
        finally:
            async with self._lifecycle:
                await self._shutdown(final=True)

    def retry_max_sec(self) -> float:
        """Najdłuższa przerwa między próbami startu radia: pudełko przez sieć krótko, radio przy USB dłużej."""
        return RETRY_MAX_BOX_SEC if self.settings.radio == "m2s-ncp" else RETRY_MAX_SEC

    async def _start(
        self, *, auto_form: bool = True, box_identity: tuple[str, str] | None = None,
    ) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        takeover = self._path(TAKEOVER_NAME)
        switching = zigbee_transfer.load_guard(self.data_dir) is not None
        if switching:
            if takeover.exists() or self.settings.radio != "m2s-ncp":
                raise ZigbeeError("zmiana łącza Zigbee wymaga tego samego koordynatora i braku importu")
            auto_form = False
        if takeover.exists() and auto_form:
            backup = json.loads(takeover.read_text(encoding="utf-8"))
            zm.check_backup(backup)
            log.info("Zigbee: zapis sieci z kopii do radia")
            await self._restorer(self.settings, self.data_dir, backup)
            takeover.unlink()  # klucz sieci jest już w radiu i w bazie; plik z kopią nie jest potrzebny
        choice = self.setup_choice() or {}
        channel = choice.get("channel") if choice.get("mode") == "new" else None
        auto_form = auto_form and choice.get("mode") != "z2s"
        self._lost = asyncio.Event()
        if self._factory is create_gateway and not auto_form:
            self.gateway = await create_gateway(self.settings, self.data_dir, channel, auto_form=False)
        else:
            self.gateway = await self._factory(self.settings, self.data_dir, channel)
        if box_identity is not None:
            _check_box_identity(self.gateway.application_controller, box_identity)
        self._unsubs.append(self.gateway.on_all_events(self._on_gateway_event))
        self._listen_radio(self.gateway.application_controller)
        self._started_at = self._last_frame = self.clock()
        nodes: dict[int, dict[str, Any]] = {}
        for device in self._devices():
            self._watch(device)
            snapshot = self._snap(device)
            if snapshot["initialized"]:
                node = self._node(snapshot)
                nodes[zigbee_key(snapshot["ieee"])] = node
        self._pushed = {key: node for key, node in nodes.items()}
        await self.core.zigbee_connected(self, nodes)
        if self.on_connected is not None:
            await self.on_connected()
        if switching:
            via = "wifi" if self.settings.path.startswith("box://") else "usb"
            self._write_private(zigbee_transfer.READY, {"via": via})
        # status() pokazuje sieć dopiero w stanie „running”, a ten zaczyna się po powrocie z _start
        info = self._network_info() or {}
        log.info(
            "Zigbee: sieć działa (radio %s, kanał %s, PAN %s, urządzeń %d)",
            self.settings.radio, info.get("channel"), info.get("pan_id"), len(nodes),
        )
        self._spawn(self._periodic(), "okresowe")
        if self.settings.ping_sec > 0:
            self._spawn(self._keepalive(), "dostępność")

        if choice.get("mode") == "takeover" and "discover" in choice:
            targets = choice.pop("discover")
            # Tylko przy pierwszym uruchomieniu po imporcie, bez odpytywania po każdym restarcie.
            try:
                self._write_private(zm.SETUP_NAME, choice)
            except OSError:
                log.warning("Zigbee: nie można zapisać stanu wykrywania po imporcie - pomijam odpytywanie")
            else:
                if isinstance(targets, list) and targets:
                    self._spawn(self._discover_imported(targets), "wykrywanie po imporcie")

    async def _discover_imported(self, targets: list[str]) -> None:
        await asyncio.sleep(DISCOVERY_START_SEC)
        app = self.gateway.application_controller
        sent = failed = 0
        for address in targets[:DISCOVERY_LIMIT]:
            while self._busy or self.permit_until > time.monotonic():
                await asyncio.sleep(DISCOVERY_INTERVAL_SEC)
            if not self.running or self._lost.is_set() or self._z2s_busy:
                return
            if not isinstance(address, str) or not re.fullmatch(r"[a-f0-9]{16}", address):
                continue
            ieee = bytes.fromhex(address).hex(":")
            if self._known(ieee) or any(str(key) == ieee for key in getattr(app, "devices", {})):
                continue
            try:
                async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                    await _request_nwk(app, ieee)
                sent += 1
            except Exception:  # awaria jednego zapytania nie przerywa pracy sieci
                failed += 1
            await asyncio.sleep(DISCOVERY_INTERVAL_SEC)
        log.info("Zigbee: wykrywanie po imporcie - wysłano %d zapytań, błędów nadawania %d", sent, failed)

    def _listen_radio(self, app: Any) -> None:
        """Ramki i ponowne dołączenia urządzeń wprost z zigpy (zha zgłasza tylko pierwsze dołączenie).

        Znane urządzenie po powrocie zasilania ogłasza się (Device_annce) albo dołącza ponownie przez
        koordynator; zigpy wywołuje wtedy `handle_join` („Device 0x... joined the network”), ale nie wysyła
        żadnego zdarzenia, gdy adres sieciowy się nie zmienił. Dlatego oprócz słuchacza ramek opakowujemy
        `handle_join` tej jednej instancji aplikacji (zdejmowane przy zatrzymaniu)."""
        add_listener = getattr(app, "add_listener", None)
        if add_listener is not None:
            listener = _RadioListener(self)
            add_listener(listener)
            remove = getattr(app, "remove_listener", None)
            if remove is not None:
                self._unsubs.append(lambda: remove(listener))
        original = getattr(app, "handle_join", None)
        if original is None:
            return

        def handle_join(*args: Any, **kwargs: Any) -> Any:
            ieee = kwargs.get("ieee", args[1] if len(args) > 1 else None)
            nwk = kwargs.get("nwk", args[0] if args else None)
            entry = self.joining.get(str(ieee))
            device = None
            if entry and entry["status"] == "joining" and ieee is not None:
                device = getattr(app, "devices", {}).get(ieee)
                # Drugie zgłoszenie pod tym samym adresem w zigpy 2.5.2
                # anuluje oczekujące zapytania i cały wywiad. Zmianę adresu
                # i obsługę blokad zostawiamy kontrolerowi.
                if (getattr(device, "initializing", False) and device.nwk == nwk
                        and not app._is_blocked(ieee) and nwk not in app._blocked_device_nwks):
                    device.last_seen = datetime.now(timezone.utc)
                    self._last_frame = self.clock()
                    if kwargs.get("handle_rejoin", True):
                        # Device_annce może być jedynym sygnałem pilota jeszcze
                        # bez powiązania. Odpowiedź na wyszukanie adresu nim nie jest.
                        self._join_wake(device)
                    return None
            result = original(*args, **kwargs)
            if (getattr(device, "initializing", False) and self.joining.get(str(ieee)) is entry
                    and not app._is_blocked(ieee)):
                self._join_retrying(str(ieee))
            if ieee is not None and kwargs.get("handle_rejoin", True):
                try:
                    self._alive(str(ieee), refresh=True)
                except Exception:  # noqa: BLE001 - nie przerywamy dołączania w zigpy
                    log.exception("Zigbee: obsługa ponownego dołączenia")
            return result

        app.handle_join = handle_join
        self._unsubs.append(lambda: app.__dict__.pop("handle_join", None))

    async def _shutdown(self, final: bool = False, *, strict: bool = False) -> None:
        gateway, self.gateway = self.gateway, None
        self._lost.set()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        self._tasks.clear()
        self._level_changes.clear()
        self._reported_white.clear()
        self._switches.clear()
        for unsub in self._unsubs:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubs.clear()
        for ieee in list(self._cluster_unsubs):
            self._unwatch(ieee)
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self.permit_until = 0.0
        if self._permit_task is not None:
            tasks.append(self._permit_task)
        self._stop_permit_renewal()
        await asyncio.gather(*tasks, return_exceptions=True)
        if gateway is not None:
            try:
                await gateway.shutdown()
            except Exception as err:  # noqa: BLE001
                if strict:
                    raise ZigbeeError("nie udało się zatrzymać Zigbee przed zmianą sieci") from None
                log.warning("Zigbee: zatrzymanie radia: %s", err)
            with contextlib.suppress(Exception):
                await self.core.zigbee_disconnected(0 if final else self.settings.offline_grace_sec)
        self._pushed.clear()
        self._health.clear()

    async def stop(self) -> None:
        async with self._lifecycle:
            await self._shutdown(final=True)
            self.state = "disabled" if not self.enabled else "stopped"

    def _spawn(self, coro: Coroutine[Any, Any, Any], name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=f"Zigbee: {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _periodic(self) -> None:
        last_backup = time.monotonic() - BACKUP_EVERY_SEC + BACKUP_FIRST_SEC
        last_groups = time.monotonic()
        while True:
            await asyncio.sleep(RECONCILE_SEC)
            try:
                await self.reconcile()
                now = time.monotonic()
                if now - last_backup >= BACKUP_EVERY_SEC:
                    last_backup = now
                    await self.export_backup()
                if now - last_groups >= GROUP_SYNC_SEC:
                    last_groups = now
                    await self.sync_groups()
            except Exception:  # noqa: BLE001
                log.exception("Zigbee: zadanie okresowe")

    # --- zdarzenia ------------------------------------------------------------------------------

    def _devices(self) -> list[Any]:
        gateway = self.gateway
        if gateway is None:
            return []
        return [d for d in gateway.devices.values() if not getattr(d, "is_coordinator", False)]

    def _device(self, node_id: int) -> Any:
        if self.gateway is None:
            raise ZigbeeError("sieć Zigbee nie działa")
        ieee = ieee_of(node_id)
        for device in self._devices():
            if str(device.ieee) == ieee:
                return device
        raise ZigbeeError(f"urządzenie Zigbee {ieee} nie jest w sieci")

    def _unwatch(self, ieee: str) -> None:
        """Wypisuje słuchaczy zdarzeń urządzenia (samo usunięcie listy zostawiłoby je w obiektach zha)."""
        self._ias_pending.pop(ieee, None)
        for key in [key for key in self._switches if key[0] == ieee]:
            del self._switches[key]
        for key in [key for key in self._reported_white if key[0] == ieee]:
            del self._reported_white[key]
        for key in [key for key in self._level_changes if key[0] == ieee]:
            self._level_changes.pop(key)[1].cancel()
        for unsub in self._cluster_unsubs.pop(ieee, []):
            with contextlib.suppress(Exception):
                unsub()

    def _white_report(self, event: Any) -> None:
        key = (str(event.device_ieee), event.endpoint_id)
        if event.attribute_id == 7:
            if event.data_type is not None and isinstance(event.value, int) and not isinstance(event.value, bool):
                self._reported_white[key] = int(event.value)
            else:
                self._reported_white.pop(key, None)
        elif event.attribute_id == 8 and event.value != light.COLOR_MODE_CT:
            self._reported_white.pop(key, None)

    def reported_white(self, node_id: int, endpoint: int) -> int | None:
        return self._reported_white.get((ieee_of(node_id), endpoint))

    def _watch(self, device: Any) -> None:
        """Zmiany atrybutów urządzenia (raporty) -> szybka publikacja stanu."""
        ieee = str(device.ieee)
        if ieee in self._cluster_unsubs:
            return
        unsubs = []
        for ep_id, endpoint in getattr(device.device, "endpoints", {}).items():
            if ep_id in zm.SKIPPED_ENDPOINTS:
                continue
            for cluster in getattr(endpoint, "in_clusters", {}).values():
                on_event = getattr(cluster, "on_event", None)
                if on_event is None:
                    continue
                if getattr(cluster, "cluster_id", None) == zm.COLOR:
                    for name in ("attribute_read", "attribute_report"):
                        with contextlib.suppress(Exception):
                            unsubs.append(on_event(name, self._white_report))
                for name in ("attribute_updated", "attribute_cleared", "attribute_report", "attribute_written"):
                    with contextlib.suppress(Exception):
                        unsubs.append(on_event(name, lambda *_args, _ieee=ieee: self._mark(_ieee)))
        # Naciśnięcia pilota: zha zgłasza komendy klastrów klienckich jako `zha_event` urządzenia (nie bramy).
        device_on_event = getattr(device, "on_event", None)
        if device_on_event is not None:
            with contextlib.suppress(Exception):
                unsubs.append(device_on_event("zha_event", lambda event, _device=device: self._remote_event(_device, event)))
        self._cluster_unsubs[ieee] = unsubs
        if self._ias_missing(device):
            self._ias_pending[ieee] = 0.0

    @staticmethod
    def _ias_missing(device: Any) -> list[Any]:
        """Klastry IAS Zone urządzenia, których typu albo stanu strefy jeszcze nie znamy."""
        return [
            cluster for ep_id, endpoint in getattr(device.device, "endpoints", {}).items()
            if ep_id not in zm.SKIPPED_ENDPOINTS
            and (cluster := getattr(endpoint, "in_clusters", {}).get(zm.IAS_ZONE)) is not None
            and (cluster.get(zm.ZONE_TYPE) is None or cluster.get(zm.ZONE_STATUS) is None)
        ]

    async def _read_ias(self, ieee: str) -> None:
        """Typ i stan strefy (oraz bateria) z czujnika, który właśnie się obudził."""
        device = next((d for d in self._devices() if str(d.ieee) == ieee), None)
        if device is None:
            return
        try:
            for cluster in self._ias_missing(device):
                async with asyncio.timeout(PING_TIMEOUT_SEC):
                    await cluster.read_attributes([zm.ZONE_TYPE, zm.ZONE_STATUS], allow_cache=False)
        except Exception as err:  # noqa: BLE001 - czujnik znów zasnął; ponowimy przy następnej ramce
            log.info("Zigbee: czujnik %s - odczyt typu strefy: %s", ieee, _describe(err))
            return
        # Czujnik odpowiedział: nie pytamy więcej, także gdy nie podał któregoś atrybutu.
        self._ias_pending.pop(ieee, None)
        log.info("Zigbee: czujnik %s - typ i stan strefy odczytane po wybudzeniu", ieee)
        for ep_id, endpoint in getattr(device.device, "endpoints", {}).items():
            power = None if ep_id in zm.SKIPPED_ENDPOINTS else getattr(endpoint, "in_clusters", {}).get(zm.POWER_CONFIGURATION)
            if power is not None and power.get(0x0021) is None:
                with contextlib.suppress(Exception):  # bateria nie jest potrzebna do rozpoznania
                    async with asyncio.timeout(PING_TIMEOUT_SEC):
                        await power.read_attributes([0x0021], allow_cache=False)
        await self._push(device)
        if self.on_ready is not None:
            await self.on_ready(zigbee_key(ieee), False)

    def _remote_event(self, device: Any, event: Any) -> None:
        data = getattr(event, "data", None)
        if self.on_remote_event is None or not isinstance(data, dict) or "command" not in data:
            return
        try:
            self.on_remote_event(zigbee_key(str(device.ieee)), data, str(getattr(device, "model", "") or ""))
        except Exception:  # błąd obsługi pilota nie może zatrzymać sieci Zigbee
            log.exception("Zigbee: błąd obsługi komendy pilota")

    def _mark(self, ieee: str) -> None:
        self._dirty.add(ieee)
        if self._flush_handle is None:
            loop = asyncio.get_running_loop()
            self._flush_handle = loop.call_later(0.05, lambda: self._spawn(self._flush(), "publikacja"))

    async def _flush(self) -> None:
        self._flush_handle = None
        dirty, self._dirty = self._dirty, set()
        for device in self._devices():
            if str(device.ieee) in dirty:
                await self._push(device)

    async def _push(self, device: Any) -> None:
        snapshot = self._snap(device)
        key = zigbee_key(snapshot["ieee"])
        if not snapshot["initialized"]:
            return  # rodzaj kanału ustalamy dopiero po pełnym rozpoznaniu urządzenia
        node = self._node(snapshot)
        old = self._pushed.get(key)
        if old is not None and old["available"] == node["available"] and old["attributes"] == node["attributes"]:
            return
        self._pushed[key] = node
        await self.core.zigbee_node(key, node)

    async def reconcile(self) -> None:
        """Porównuje wszystkie urządzenia z tym, co dostał core.py (dostępność zmienia się bez zdarzeń)."""
        present = set()
        for device in self._devices():
            present.add(zigbee_key(str(device.ieee)))
            await self._push(device)
        for key in [k for k in self._pushed if k not in present]:
            del self._pushed[key]
            await self.core.zigbee_node(key, None)
        stale = time.monotonic() - JOIN_HISTORY_SEC
        for ieee in [i for i, item in self.joining.items() if item.get("_t", 0) < stale and item["status"] != "joining"]:
            self.joining.pop(ieee, None)

    @staticmethod
    def _join_status(item: dict[str, Any] | None) -> str | None:
        # Ukrycie starego wpisu w panelu nie zmienia obsługi spóźnionego
        # device_fully_initialized, m.in. wiązania wybudzonego pilota.
        if not item:
            return None
        age = time.monotonic() - item["_t"]
        if age >= JOIN_HISTORY_SEC:
            return None
        if item.get("_failure"):
            return item["_failure"]
        if age >= JOIN_SLOW_SEC and item["status"] in ("joining", "interview"):
            return "waiting"
        if item.get("_retrying"):
            return "retrying"
        return item["status"]

    @staticmethod
    def _join_slow(item: dict[str, Any], status: str) -> bool:
        """Czy pokazać wskazówki. Kolejne dołączenia zerują `_t`, więc liczy się czas od pierwszego zgłoszenia."""
        if status in ("waiting", "no_descriptor", "incomplete"):
            return True
        return item["status"] in JOIN_UNRESOLVED and time.monotonic() - item["_since"] >= JOIN_SLOW_SEC

    def _note_capability(self, ieee: str, flags: int) -> None:
        self._capabilities.pop(ieee, None)
        self._capabilities[ieee] = flags
        while len(self._capabilities) > CAPABILITIES_KEPT:
            self._capabilities.popitem(last=False)

    def _join_power(self, item: dict[str, Any]) -> str | None:
        """Zasilanie dołączającego urządzenia: Mains, Battery albo None (jeszcze nieznane).

        Tylko z tego, co urządzenie podało: Node Descriptor, a przed jego odczytem ogłoszenie w sieci."""
        ieee = item["ieee"]
        devices = getattr(getattr(self.gateway, "application_controller", None), "devices", None) or {}
        device = next((dev for key, dev in devices.items() if str(key) == ieee), None)
        if (item["manufacturer"], item["model"]) == MAINS_DESPITE_FLAG:
            return "Mains"
        flags = getattr(getattr(device, "node_desc", None), "mac_capability_flags", None)
        return _capability_power(flags if flags is not None else self._capabilities.get(ieee))

    def _join_entry(self, ieee: str, status: str, **extra: Any) -> None:
        # Zmiana etapu unieważnia wybudzenia i odroczone próby z poprzedniego.
        prev = self.joining.pop(ieee, {})
        entry = {"ieee": ieee, "model": prev.get("model"), "manufacturer": prev.get("manufacturer")}
        now = time.monotonic()
        same_try = (status in JOIN_UNRESOLVED and prev.get("status") in JOIN_UNRESOLVED
                    and now - prev["_t"] < JOIN_HISTORY_SEC)
        entry.update(status=status, at=time.time(), _t=now, _since=prev["_since"] if same_try else now,
                     **{k: v for k, v in extra.items() if v})
        self.joining[ieee] = entry
        while len(self.joining) > JOIN_LIST_KEPT:
            self.joining.popitem(last=False)

    def _join_retrying(self, ieee: str) -> None:
        self._join_entry(ieee, "joining", _retrying=True)
        log.info("Zigbee: %s - urządzenie znów nadaje, ponowne rozpoznawanie", ieee)

    def _join_wake(self, device: Any) -> None:
        entry = self.joining.get(str(device.ieee))
        if not entry or entry["status"] != "joining" or device.is_initialized or device.reinterviewing:
            return
        if device.initializing:
            # Przytrzymanie przycisku może dać serię ramek w jednej próbie.
            now = time.monotonic()
            if not entry.get("_queued") and (not entry.get("_retrying") or now - entry["_t"] >= 1):
                entry["_wake_at"] = now
            return
        self._queue_join_retry(device, entry)

    def _queue_join_retry(self, device: Any, entry: dict[str, Any]) -> None:
        if not entry.get("_queued"):
            # handle_message jest przed automatycznym schedule_initialize w zigpy,
            # a device_init_failure jeszcze wewnątrz kończącego się zadania.
            entry["_queued"] = True
            asyncio.get_running_loop().call_soon(self._resume_join, device, entry)

    def _resume_join(self, device: Any, entry: dict[str, Any]) -> None:
        if not entry.pop("_queued", False):
            return
        ieee = str(device.ieee)
        if (self.joining.get(ieee) is not entry or entry["status"] != "joining"
                or not self.running or self._lost.is_set() or self._z2s_busy):
            return
        app = self.gateway.application_controller
        if (app.devices.get(device.ieee) is not device or app._is_blocked(device.ieee)
                or device.is_initialized or device.reinterviewing):
            return
        # Zwykła ramka zazwyczaj już uruchomiła próbę. Nigdy nie przerywamy
        # istniejącego zadania ani nie odtwarzamy gestu wybudzającego.
        try:
            if not device.initializing:
                device.schedule_initialize()
            if device.initializing:
                self._join_retrying(ieee)
        except Exception:  # noqa: BLE001 - błąd sterownika nie może przerwać obsługi następnej ramki
            log.exception("Zigbee: %s - nie udało się wznowić rozpoznawania", ieee)

    def _on_gateway_event(self, event: Any) -> None:
        name = getattr(event, "event", None)
        info = getattr(event, "device_info", None)
        ieee = str(getattr(info, "ieee", None) or getattr(event, "ieee", "") or "")
        if name == "connection_lost":
            exc = getattr(event, "exception", None)
            # Bez wyjątku = druga strona zamknęła połączenie (np. restart serwera Ziggurat), nie „None”.
            log.warning("Zigbee: utracono połączenie z radiem: %s", exc if exc is not None else "połączenie zamknięte")
            self._lost.set()
        elif name == "device_joined" and ieee:
            log.info("Zigbee: dołącza urządzenie %s", ieee)
            self._join_entry(ieee, "joining")
        elif name == "raw_device_initialized" and ieee:
            self._join_entry(ieee, "interview", model=getattr(info, "model", None), manufacturer=getattr(info, "manufacturer", None))
        elif name == "device_fully_initialized" and ieee:
            new_join = bool(getattr(event, "new_join", False))
            pairing = _enum_name(getattr(info, "pairing_status", None))
            log.info("Zigbee: urządzenie %s gotowe (%s)", ieee, pairing)
            if ieee in self.joining or new_join:
                self._join_entry(
                    ieee, "ready" if pairing == "INITIALIZED" else "configured",
                    model=getattr(info, "model", None), manufacturer=getattr(info, "manufacturer", None),
                )
            if pairing == "INITIALIZED":
                self._spawn(self._device_ready(ieee, ieee in self.joining), "gotowe")
            elif pairing == "CONFIGURED" and ieee in self._cluster_unsubs:
                self._rewatch(ieee)  # przebudowa po ponownym rozpoznaniu: nowe obiekty klastrów
        elif name == "device_left" and ieee:
            log.info("Zigbee: urządzenie %s opuściło sieć", ieee)
            if entry := self.joining.get(ieee):
                entry.pop("_wake_at", None)
                entry.pop("_queued", None)
            self._mark(ieee)
        elif name == "device_removed" and ieee:
            self._join_entry(ieee, "removed")
            self._unwatch(ieee)
            self._health.pop(ieee, None)
            self._spawn(self.reconcile(), "usunięte")

    async def _device_ready(self, ieee: str, joined_now: bool) -> None:
        for device in self._devices():
            if str(device.ieee) == ieee:
                self._watch(device)
                await self._push(device)
                if joined_now and is_controller(device.device):
                    self._spawn(self._bind_new_remote(device.device), "powiązanie pilota")
        if self.on_ready is not None:
            await self.on_ready(zigbee_key(ieee), joined_now)

    async def _bind_new_remote(self, zdev: Any) -> None:
        """Świeżo sparowany pilot jeszcze nie śpi - od razu wiążemy go z grupą koordynatora."""
        lines = await self.bind_remote(zdev)
        log.info("Zigbee: pilot %s po sparowaniu: %s", zdev.ieee, "; ".join(lines) or "bez zmian")

    # --- dostępność urządzeń zasilanych z sieci ---------------------------------------------------

    def _snap(self, device: Any) -> dict[str, Any]:
        """Zrzut urządzenia z dostępnością według łącznika (zha nie wie o naszym sprawdzaniu).

        Poziomy są surowe, także w diagnostyce. Na logiczne przelicza je `_node`."""
        snapshot = snapshot_of(device)
        # W trakcie przejścia supla-device mógłby zapamiętać chwilowe 6% jako
        # jasność następnego włączenia. Pamięć zigpy dalej przyjmuje raporty.
        if self._level_changes:
            for ep, data in snapshot["endpoints"].items():
                pending = self._level_changes.get((snapshot["ieee"], int(ep)))
                if pending and str(zm.LEVEL) in data["in"]:
                    data["in"][str(zm.LEVEL)]["0"] = pending[0]
        if self._down(snapshot["ieee"]):
            snapshot["available"] = False
        return snapshot

    def _down(self, ieee: str) -> bool:
        health = self._health.get(ieee)
        return health is not None and (health.offline or health.returning)

    def _health_of(self, ieee: str) -> _Health:
        health = self._health.get(ieee)
        if health is None:
            health = self._health[ieee] = _Health()
        return health

    @staticmethod
    def _ping_target(device: Any) -> tuple[Any, int] | None:
        """Klaster i atrybut do sprawdzenia: ZCLVersion z Basic, a gdy go nie ma - stan OnOff."""
        endpoints = [
            ep for ep_id, ep in sorted(getattr(device.device, "endpoints", {}).items())
            if ep_id not in zm.SKIPPED_ENDPOINTS and hasattr(ep, "in_clusters")
        ]
        for cluster_id, attr_id in PING_TARGETS:
            for endpoint in endpoints:
                cluster = endpoint.in_clusters.get(cluster_id)
                if cluster is not None:
                    return cluster, attr_id
        return None

    def _pingable(self, device: Any) -> bool:
        """Zasilane z sieci i rozpoznane. Urządzenia na baterii śpią - pytanie i tak by do nich nie doszło."""
        return (
            getattr(device, "is_mains_powered", None) is True
            and _enum_name(getattr(device, "status", None)) == "INITIALIZED"
            and self._ping_target(device) is not None
        )

    def ping_interval(self, count: int) -> float:
        """Cisza do pierwszego pytania: `ping_sec` lub 1 s na urządzenie, jeśli daje dłuższy odstęp."""
        return max(float(self.settings.ping_sec), count * PING_SPACING_SEC)

    def due_pings(self, now: float) -> list[Any]:
        """Urządzenia do zapytania teraz, od najdłużej milczących; najwyżej PINGS_PER_TICK naraz."""
        if self.settings.ping_sec <= 0:
            return []
        devices = [d for d in self._devices() if self._pingable(d)]
        interval = self.ping_interval(len(devices))
        due: list[tuple[float, Any]] = []
        for device in devices:
            health = self._health_of(str(device.ieee))
            if health.pinging or health.refreshing:
                continue
            if health.offline:
                missed = max(0, health.failures - self.settings.ping_failures)
                wait = OFFLINE_PING_DELAYS[min(missed, len(OFFLINE_PING_DELAYS) - 1)]
            elif health.failures:
                wait = interval / 2
            else:
                wait = interval
            last = max(float(getattr(device, "last_seen", None) or 0.0), health.last_try, self._started_at)
            overdue = now - last - wait
            if overdue >= 0:
                due.append((overdue, device))
        due.sort(key=lambda item: item[0], reverse=True)
        return [device for _, device in due[:PINGS_PER_TICK]]

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(KEEPALIVE_TICK_SEC)
            try:
                self.keepalive_round()
            except Exception:  # noqa: BLE001
                log.exception("Zigbee: sprawdzanie dostępności")

    def keepalive_round(self) -> list[tuple[str, float]]:
        """Jeden takt: zaplanowane pytania (adres, opóźnienie startu) - rozłożone co `ping_spacing`."""
        self._prune_health()
        self.radio_check(self.clock())
        started = []
        for index, device in enumerate(self.due_pings(self.clock())):
            delay = index * self.ping_spacing
            self._start_ping(device, delay)
            started.append((str(device.ieee), delay))
        return started

    def radio_stalled(self, now: float) -> float | None:
        """Ile sekund radio milczy, gdy wygląda na zepsute: każde urządzenie zasilane z sieci niedostępne
        (pytania łącznika bez odpowiedzi) i żadnej ramki od RADIO_STALL_SEC. None - radio w porządku albo
        nie ma czego sprawdzać (brak urządzeń zasilanych z sieci, pytania wyłączone)."""
        if self.settings.ping_sec <= 0:
            return None
        devices = [d for d in self._devices() if self._pingable(d)]
        if not devices or any(not self._health_of(str(d.ieee)).offline for d in devices):
            return None
        silent = now - max(self._last_frame, self._started_at)
        return silent if silent >= RADIO_STALL_SEC else None

    def radio_check(self, now: float) -> bool:
        """Sprawdzenie radia, gdy wszystko milczy (radio_stalled); nie w trakcie parowania ani długiej operacji.

        Milczenie urządzeń nie dowodzi awarii radia (np. jedyne gniazdko wyjęte z prądu), więc najpierw pytanie
        samego radia (`_probe_radio`); dopiero gdy nie odpowie - ponowne połączenie. True = sprawdzenie zaczęte."""
        silent = self.radio_stalled(now)
        if silent is None or now < self._radio_next or self.permit_open or self._busy or self._radio_probing:
            return False
        self.radio_stalls += 1
        self._radio_next = now + min(RADIO_RETRY_MIN_SEC * 2 ** (self.radio_stalls - 1), RADIO_RETRY_MAX_SEC)
        self._radio_probing = True
        self._spawn(self._radio_probe_then_restart(silent, self.radio_stalls), "sprawdzenie radia")
        return True

    async def _probe_radio(self, app: Any) -> str | None:
        """Pytanie do samego radia. None - odpowiada; tekst - nie odpowiada (opis błędu)."""
        try:
            async with asyncio.timeout(RADIO_PROBE_TIMEOUT_SEC):
                if self.settings.radio == "ziggurat":
                    # Serwer Ziggurat na zwykłe pytania odpowiada sam; skan energii jednego kanału wymaga płytki.
                    from zigpy.types import Channels

                    channel = int(app.state.network_info.channel)
                    await app.energy_scan(channels=Channels.from_channel_list([channel]), duration_exp=0, count=1)
                else:
                    await app._watchdog_feed()  # m2s-ncp: PING stosu w pudełku; znp/ezsp: pytanie do układu
        except Exception as err:  # noqa: BLE001 - każdy błąd to brak odpowiedzi radia
            return _describe(err) if not isinstance(err, TimeoutError) else f"brak odpowiedzi w {RADIO_PROBE_TIMEOUT_SEC:.0f} s"
        return None

    async def _radio_probe_then_restart(self, silent: float, attempt: int) -> None:
        try:
            app = self.gateway.application_controller if self.gateway is not None else None
            error = await self._probe_radio(app) if app is not None else "brama nie działa"
        finally:
            self._radio_probing = False
        minutes = round(silent / 60)
        if error is None:
            message = (f"żadne urządzenie Zigbee zasilane z sieci nie odpowiada od {minutes} min, ale radio odpowiada "
                       "- urządzenia są wyłączone z prądu albo poza zasięgiem; radio zostaje bez zmian")
            log.warning("Zigbee: %s", message)
            self.radio_probe = {"at": time.time(), "message": message}
            return
        message = (f"żadne urządzenie Zigbee zasilane z sieci nie odpowiada, radio nie odebrało ramki od {minutes} min "
                   f"i nie odpowiada na pytanie ({error}) - ponowne połączenie z radiem (próba {attempt})")
        log.warning("Zigbee: %s", message)
        self.radio_restart = {"at": time.time(), "message": message, "attempt": attempt, "recovered": False}
        self._lost.set()  # pętla run(): zatrzymanie bramy i start od nowa (serwer radia ustawia radio od początku)

    def restart_hint(self) -> str:
        """Polecenie ponownego uruchomienia usług Zigbee dla bieżącego trybu (dodatek compose ustawia
        `M2S_ZIGBEE_SERVICES`: usługi obok łącznika, np. `zigbee-serial ziggurat`)."""
        if self.settings.radio == "m2s-ncp" and self.settings.path.startswith("box://"):
            return ("uruchom ponownie pudełko Zigbee (zakładka Radia, „Uruchom ponownie”), a jeśli nie pomoże: "
                    "docker compose restart bridge")
        services = " ".join(os.environ.get("M2S_ZIGBEE_SERVICES", "").split())
        return f"docker compose restart {services + ' ' if services else ''}bridge"

    def _start_ping(self, device: Any, delay: float = 0.0) -> None:
        health = self._health_of(str(device.ieee))
        health.pinging = True
        health.last_try = self.clock()
        self._spawn(self._ping(device, delay), "sprawdzenie")

    async def _ping(self, device: Any, delay: float) -> None:
        """Odczyt jednego atrybutu; każda odpowiedź (także odmowa) znaczy, że urządzenie żyje."""
        ieee = str(device.ieee)
        health = self._health_of(ieee)
        error: BaseException | None = None
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            target = self._ping_target(device)
            if target is None:
                return
            cluster, attr_id = target
            async with self._ping_slots:
                health.last_try = self.clock()
                try:
                    async with asyncio.timeout(PING_TIMEOUT_SEC):
                        # Po potwierdzeniu niedostępności pytamy raz. Ponowienia zigpy
                        # niepotrzebnie uruchamiają kolejne próby szukania trasy.
                        options = {"retries": 0} if health.offline else {}
                        await cluster.read_attributes([attr_id], allow_cache=False, **options)
                except Exception as err:  # noqa: BLE001 - brak odpowiedzi, błąd dostarczenia, błąd radia
                    error = err
        finally:
            health.pinging = False
        if self._health.get(ieee) is not health:
            return  # urządzenie usunięte albo sieć zatrzymana w trakcie
        if error is None:
            self._alive(ieee, refresh=False)
            return
        if not await self._radio_link_ok():
            log.debug("Zigbee: %s bez odpowiedzi w czasie przerwy w łączu z radiem - nie liczy się", ieee)
            return
        health.failures += 1
        log.debug("Zigbee: %s nie odpowiada (%d z rzędu): %s", ieee, health.failures, _describe(error))
        if health.failures >= self.settings.ping_failures and not health.offline:
            health.offline = True
            health.returning = False
            log.warning(
                "Zigbee: urządzenie %s nie odpowiada na %d pytań z rzędu - niedostępne",
                ieee, health.failures,
            )
            self._mark(ieee)

    async def _radio_link_ok(self) -> bool:
        """Radio z własnym sprawdzeniem łącza (pudełko z koordynatorem: `radio_link_ok`) - False, gdy łącze
        jest przerwane albo pudełko nie odpowiada; pozostałe radia: zawsze True."""
        app = self.gateway.application_controller if self.gateway is not None else None
        check = getattr(app, "radio_link_ok", None)
        if check is None:
            return True
        try:
            return bool(await check())
        except Exception:  # noqa: BLE001 - sprawdzenie nie może przerwać obsługi
            return False

    def _delivery_failed(self, device: Any) -> None:
        """Komenda, zapis albo odczyt bez odpowiedzi: jedno szybkie sprawdzenie zamiast czekania na takt."""
        if self.settings.ping_sec <= 0 or not self._pingable(device):
            return
        health = self._health_of(str(device.ieee))
        if health.offline or health.pinging:
            return
        self._start_ping(device)

    def _on_frame(self, ieee: str, profile: int, cluster: int) -> None:
        """Ramka od urządzenia (słuchacz zigpy) - wywoływane dla każdej ramki, więc tanio."""
        self._last_frame = self.clock()
        if self.radio_stalls:
            self.radio_stalls, self._radio_next = 0, 0.0
            if self.radio_restart is not None:
                self.radio_restart["recovered"] = True
                log.info("Zigbee: radio znów odbiera ramki")
        if self._ias_pending.get(ieee, float("inf")) <= self._last_frame:
            self._ias_pending[ieee] = self._last_frame + PING_TIMEOUT_SEC + IAS_READ_GAP_SEC
            self._spawn(self._read_ias(ieee), "typ strefy")
        announce = profile == 0 and cluster == ZDO_DEVICE_ANNCE
        health = self._health.get(ieee)
        if announce or (health is not None and (health.offline or health.failures)):
            self._alive(ieee, refresh=announce)

    def _known(self, ieee: str) -> bool:
        return any(str(d.ieee) == ieee for d in self._devices())

    def _prune_health(self) -> None:
        """Wpisy tylko dla urządzeń w sieci (ramki z dowolnym adresem nie mogą zapełnić pamięci)."""
        known = {str(d.ieee) for d in self._devices()}
        for ieee in [i for i, h in self._health.items() if i not in known and not (h.pinging or h.refreshing)]:
            del self._health[ieee]

    def _alive(self, ieee: str, refresh: bool) -> None:
        """Znak życia. Po powrocie z „niedostępne” albo po ponownym dołączeniu - odczyt stanu z urządzenia."""
        if ieee not in self._health and not self._known(ieee):
            return  # nieznany adres (np. ogłoszenie podszyte albo urządzenie jeszcze nierozpoznane)
        health = self._health_of(ieee)
        health.failures = 0
        if health.offline:
            health.offline = False
            health.returning = True  # kanał wraca dopiero ze świeżym stanem (najwyżej kilka sekund)
            log.info("Zigbee: urządzenie %s znów odpowiada", ieee)
            refresh = True
        if refresh and not health.refreshing:
            health.refreshing = True
            self._spawn(self._refresh(ieee, health), "odczyt stanu")

    async def _refresh(self, ieee: str, health: _Health) -> None:
        """Stan wprost z urządzenia: po powrocie zasilania StartUpOnOff mógł go zmienić bez raportu."""
        try:
            if self.refresh_delay > 0:
                await asyncio.sleep(self.refresh_delay)
            device = next((d for d in self._devices() if str(d.ieee) == ieee), None)
            if device is None or _enum_name(getattr(device, "status", None)) != "INITIALIZED":
                return  # nowe urządzenie: stan przyjdzie z rozpoznania
            read, error = 0, None
            for ep_id, endpoint in sorted(getattr(device.device, "endpoints", {}).items()):
                if ep_id in zm.SKIPPED_ENDPOINTS or error is not None:
                    continue
                for cluster_id, attrs in STATE_ATTRS.items():
                    cluster = getattr(endpoint, "in_clusters", {}).get(cluster_id)
                    wanted = [a for a in attrs if cluster is not None and cluster.get(a) is not None]
                    if not wanted:
                        continue
                    try:
                        async with asyncio.timeout(REFRESH_TIMEOUT_SEC):
                            await cluster.read_attributes(wanted, allow_cache=False)
                        read += len(wanted)
                    except Exception as err:  # noqa: BLE001 - urządzenie jeszcze się uruchamia albo znów zniknęło
                        error = err
                        break
            if error is None:
                log.info("Zigbee: urządzenie %s - stan odczytany po ponownym dołączeniu (%d atrybutów)", ieee, read)
            else:
                log.info("Zigbee: urządzenie %s - odczyt stanu po ponownym dołączeniu: %s", ieee, _describe(error))
        finally:
            health.refreshing = False
            health.returning = False
            self._mark(ieee)

    # --- komendy (CommandSender dla core.py) -----------------------------------------------------

    def _note_failure(self, what: str, err: BaseException) -> None:
        text = _describe(err)
        self.tx_failures.appendleft({"at": time.time(), "what": what, "error": text})
        log.warning("Zigbee: %s: %s", what, text)

    async def switch_from_panel(self, node_id: int, endpoint_id: int, name: str) -> None:
        """Tylko jawne On i Off pojedynczego urządzenia. Bez rolet, Toggle i grup."""
        device = self._device(node_id)
        if (self.settings.radio != "m2s-ncp" or name not in ("On", "Off")
                or (name == "On" and self._over_limit(device, endpoint_id) is not None)):
            await self.device_command(node_id, endpoint_id, zm.ONOFF, name)
            return
        key = (str(device.ieee), endpoint_id)
        cluster = self._cluster(device, endpoint_id, zm.ONOFF)
        command = zm.zcl_command(zm.ONOFF, name, None)
        label = f"{key[0]} ep {endpoint_id} {command.name}"
        token = self._switches[key] = object()

        def current() -> bool:
            return self._switches.get(key) is token and not self._lost.is_set() and self.running

        async def lookup() -> None:
            # Jedno zapytanie ZDO o bieżący adres znanego urządzenia. Komenda
            # do światła zawsze pozostaje unicastem. Ograniczenie na całą sieć.
            now = time.monotonic()
            if now < self._next_switch_lookup or now < self.permit_until or self._busy or self._z2s_busy:
                return
            self._next_switch_lookup = now + 60
            try:
                async with asyncio.timeout(2):
                    await _request_nwk(self.gateway.application_controller, key[0])
            except Exception as err:  # noqa: BLE001 - nadal można użyć ostatniego adresu
                log.debug("Zigbee: %s - pytanie o adres: %s", label, err)

        try:
            result = await zigbee_switch.execute(cluster, name == "On", current, label, lookup)
            self._check_status(result, label)
            self._expect(device, endpoint_id, command)
        except zigbee_switch.SwitchError as err:
            self._note_failure(label, err)
            self._mark(key[0])
            raise
        except ZigbeeError as err:
            raise zigbee_switch.SwitchError("Zigbee: urządzenie odrzuciło polecenie.") from err
        finally:
            if self._switches.get(key) is token:
                del self._switches[key]

    async def device_command(
        self, node_id: int, endpoint_id: int, cluster_id: int, command_name: str, payload: dict[str, Any] | None = None
    ) -> Any:
        device = self._device(node_id)
        attrs = (self._pushed.get(node_id) or {}).get("attributes", {})
        command = zm.zcl_command(cluster_id, command_name, payload, {"on": attrs.get(f"{endpoint_id}/6/0")})
        command = self._limited(command, str(device.ieee), endpoint_id)
        command = self._on_within_limit(command, device, endpoint_id)
        cluster = self._cluster(device, endpoint_id, command.cluster)
        if command.cluster == zm.COLOR:
            self._reported_white.pop((str(device.ieee), endpoint_id), None)
        if command.cluster in (zm.LEVEL, zm.ONOFF):
            self._switches.pop((str(device.ieee), endpoint_id), None)
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                result = await getattr(cluster, command.name)(**command.args)
        except Exception as err:  # noqa: BLE001 - błąd radia, brak odpowiedzi, odmowa urządzenia
            self._note_failure(f"{ieee_of(node_id)} {command.name}", err)
            self._delivery_failed(device)
            raise ZigbeeError(_describe(err)) from None
        self._check_status(result, f"{ieee_of(node_id)} {command.name}")
        self._expect(device, endpoint_id, command)
        return result

    def _check_status(self, result: Any, what: str) -> None:
        status = getattr(result, "status", None)
        if status is None and isinstance(result, (list, tuple)) and len(result) >= 2:
            status = result[1]
        name = _enum_name(status)
        if name is not None and name not in ("SUCCESS", "0"):
            err = ZigbeeError(f"urządzenie odrzuciło komendę ({name})")
            self._note_failure(what, err)
            raise err

    @staticmethod
    def _cluster(device: Any, endpoint_id: int, cluster_id: int) -> Any:
        endpoint = device.device.endpoints.get(endpoint_id)
        cluster = endpoint.in_clusters.get(cluster_id) if endpoint is not None else None
        if cluster is None:
            raise ZigbeeError(f"urządzenie {device.ieee} nie ma klastra 0x{cluster_id:04x} na endpoincie {endpoint_id}")
        return cluster

    def _expect(self, device: Any, endpoint_id: int, command: zm.ZclCommand) -> None:
        """Po udanej komendzie: przewidywany stan do pamięci urządzenia (raport z urządzenia go potwierdzi)."""
        key = (str(device.ieee), endpoint_id)
        if command.cluster in (zm.LEVEL, zm.ONOFF):
            previous = self._level_changes.pop(key, None)
            if previous:
                previous[1].cancel()
                if command.cluster == zm.ONOFF:
                    # OFF w trakcie rozjaśniania nie może utrwalić próbki pośredniej.
                    with contextlib.suppress(Exception):
                        self._cluster(device, endpoint_id, zm.LEVEL).update_attribute(0, previous[0])
        for (cluster_id, attr_id), value in command.expected.items():
            with contextlib.suppress(Exception):
                self._cluster(device, endpoint_id, cluster_id).update_attribute(attr_id, value)
        if command.cluster == zm.LEVEL:
            level = command.args["level"]
            delay = command.args["transition_time"] / 10 + LEVEL_REPORT_GRACE_SEC
            task = self._spawn(self._settle_level(device, key, level, delay), "jasność")
            self._level_changes[key] = (level, task)
        self._mark(key[0])

    async def _settle_level(self, device: Any, key: tuple[str, int], target: int, delay: float) -> None:
        """Tylko sprzeczny raport wymaga jednego odczytu CurrentLevel po zakończeniu przejścia."""
        ieee, ep = key
        try:
            await asyncio.sleep(delay)
            cluster = self._cluster(device, ep, zm.LEVEL)

            def percent(raw: int) -> int:
                return light.level_to_percent(self._logical_level(ieee, ep, 0, raw))

            def matches(value: Any) -> bool:
                return isinstance(value, int) and 0 <= value <= light.MAX_LEVEL and percent(value) == percent(target)

            report = cluster.get(0)
            if matches(report):
                return
            try:
                async with asyncio.timeout(LEVEL_READ_TIMEOUT_SEC), self._ping_slots:
                    report = cluster.get(0)
                    if matches(report):
                        return
                    if not self._down(ieee) and device.available:
                        result, _ = await cluster.read_attributes([0], allow_cache=False, retries=0)
                        final = result.get(0)
                        if isinstance(final, int) and 0 <= final <= light.MAX_LEVEL:
                            # zigpy zapisał wynik. Pilot mógł już zmienić jasność.
                            log.info("Zigbee: %s ep %d - jasność po przejściu: cel %d, raport %s, odczyt %d",
                                     ieee, ep, target, report, final)
                            return
            except Exception as err:  # noqa: BLE001 - bez retransmisji i bez zmiany dostępności urządzenia
                log.debug("Zigbee: %s ep %d - nie odczytano jasności: %s", ieee, ep, err)
            # Po utracie odpowiedzi utrzymujemy stan przewidywany do kolejnego
            # raportu. Nie nadpisujemy świeżej wartości z innego źródła.
            if self._level_changes.get(key) == (target, asyncio.current_task()) and cluster.get(0) == report:
                cluster.update_attribute(0, target)
        except Exception as err:  # noqa: BLE001 - urządzenie mogło zniknąć lub zmienić klastry
            log.debug("Zigbee: %s ep %d - sprawdzenie jasności: %s", ieee, ep, err)
        finally:
            if self._level_changes.get(key) == (target, asyncio.current_task()):
                del self._level_changes[key]
                self._mark(ieee)

    async def write_attribute(self, node_id: int, attribute_path: str, value: Any) -> Any:
        """Zapis ustawienia urządzenia (device_settings.py) podany jak w Matter; ZigbeeError, gdy urządzenie odmówi."""
        device = self._device(node_id)
        endpoint_id, cluster_id, attr_id, zcl_value = zm.zcl_write(attribute_path, value)
        if cluster_id == zm.LEVEL and attr_id in zm.LEVEL_LIMITED_ATTRS and value is not None:
            zcl_value = self._raw_level(str(device.ieee), endpoint_id, attr_id, zcl_value)
        cluster = self._cluster(device, endpoint_id, cluster_id)
        what = f"{ieee_of(node_id)} zapis {attribute_path}"
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                result = await cluster.write_attributes({attr_id: zcl_value})
        except Exception as err:  # noqa: BLE001
            self._note_failure(what, err)
            self._delivery_failed(device)
            raise ZigbeeError(_describe(err)) from None
        refused = _write_refusal(result)
        if refused is not None:
            if refused == "UNSUPPORTED_ATTRIBUTE":
                raise zm.UnsupportedAttribute("urządzenie nie ma tego ustawienia (UNSUPPORTED_ATTRIBUTE)")
            err = ZigbeeError(f"urządzenie odrzuciło zapis ({refused})")
            self._note_failure(what, err)
            raise err
        self._mark(str(device.ieee))
        return result

    async def read_attribute(self, node_id: int, attribute_path: str) -> Any:
        """Odczyt atrybutu wprost z urządzenia (z pominięciem pamięci); wartość w postaci Matter.

        UnsupportedAttribute, gdy urządzenie go nie ma (zigpy zapamiętuje to i atrybut znika ze zrzutu)."""
        device = self._device(node_id)
        try:
            endpoint_id, cluster_id, attr_id = (int(part) for part in attribute_path.split("/"))
        except ValueError:
            raise ZigbeeError(f"nieprawidłowa ścieżka atrybutu {attribute_path!r}") from None
        try:
            cluster = self._cluster(device, endpoint_id, cluster_id)
        except ZigbeeError as err:
            raise zm.UnsupportedAttribute(str(err)) from None
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                success, failure = await cluster.read_attributes([attr_id], allow_cache=False)
        except Exception as err:  # noqa: BLE001 - brak odpowiedzi (urządzenie wyłączone albo uśpione), błąd radia
            self._note_failure(f"{ieee_of(node_id)} odczyt {attribute_path}", err)
            self._delivery_failed(device)
            raise ZigbeeError(_describe(err)) from None
        self._mark(str(device.ieee))
        if attr_id in success:
            value = zm.zcl_to_matter(cluster_id, attr_id, _jsonable(success[attr_id]))
            if cluster_id == zm.LEVEL and attr_id in zm.LEVEL_LIMITED_ATTRS:
                value = self._logical_level(str(device.ieee), endpoint_id, attr_id, value)
            return value
        status = _enum_name((failure or {}).get(attr_id))
        if status == "UNSUPPORTED_ATTRIBUTE":
            raise zm.UnsupportedAttribute("urządzenie nie ma tego ustawienia (UNSUPPORTED_ATTRIBUTE)")
        raise ZigbeeError(f"odczyt nie powiódł się ({status or 'brak wartości w odpowiedzi'})")

    # --- grupy ---------------------------------------------------------------------------------------

    def set_groups(self, groups: dict[str, list[tuple[int, int]]]) -> None:
        """Grupy świateł łącznika z ich członkami Zigbee; natywne grupy powstają przy `sync_groups`."""
        desired: dict[str, set[tuple[str, int]]] = {}
        for name, members in groups.items():
            zigbee = {(ieee_of(n), e) for n, e in members if is_zigbee(n)}
            if len(zigbee) >= 2:  # jedno światło i tak dostaje komendę wprost
                desired[name] = zigbee
        if desired != self._desired_groups:
            self._desired_groups = desired
            if self.running:
                self._spawn(self.sync_groups(), "grupy")

    def _zigpy_groups(self) -> dict[str, Any]:
        groups = self.gateway.application_controller.groups
        return {g.name[len(GROUP_PREFIX):]: g for g in groups.values() if str(getattr(g, "name", "")).startswith(GROUP_PREFIX)}

    @staticmethod
    def _members_of(group: Any) -> set[tuple[str, int]]:
        return {(str(ieee), int(ep)) for ieee, ep in group.members}

    async def sync_groups(self) -> None:
        """Natywne grupy Zigbee zgodne z grupami świateł łącznika (urządzenie nieosiągalne - przy następnej próbie)."""
        if not self.running:
            return
        async with self._group_lock:
            app = self.gateway.application_controller
            existing = self._zigpy_groups()
            for name, group in existing.items():
                if name not in self._desired_groups:
                    for ieee, ep in self._members_of(group):
                        await self._group_member(ieee, ep, group.group_id, add=False)
                    with contextlib.suppress(Exception):
                        app.groups.pop(group.group_id)
                    log.info("Zigbee: usunięto grupę natywną %s", name)
            for name, members in self._desired_groups.items():
                group = existing.get(name)
                if group is None:
                    group_id = self._free_group_id()
                    group = app.groups.add_group(group_id, GROUP_PREFIX + name)
                    log.info("Zigbee: grupa natywna %s = 0x%04x", name, group_id)
                current = self._members_of(group)
                for ieee, ep in members - current:
                    await self._group_member(ieee, ep, group.group_id, add=True)
                for ieee, ep in current - members:
                    await self._group_member(ieee, ep, group.group_id, add=False)

    def _free_group_id(self) -> int:
        used = set(self.gateway.application_controller.groups)
        for _ in range(100):
            candidate = random.randint(*GROUP_ID_RANGE)
            if candidate not in used and candidate != REMOTE_GROUP:
                return candidate
        raise ZigbeeError("brak wolnego numeru grupy Zigbee")

    async def _group_member(self, ieee: str, ep: int, group_id: int, add: bool) -> None:
        device = next((d for d in self._devices() if str(d.ieee) == ieee), None)
        endpoint = device.device.endpoints.get(ep) if device is not None else None
        if endpoint is None:
            return
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                if add:
                    await endpoint.add_to_group(group_id, name=f"0x{group_id:04X}")
                else:
                    await endpoint.remove_from_group(group_id)
        except Exception as err:  # noqa: BLE001 - urządzenie poza zasięgiem: spróbujemy przy kolejnej synchronizacji
            self._note_failure(f"{ieee} {'dodanie do' if add else 'usunięcie z'} grupy 0x{group_id:04x}", err)

    def native_members(self, group_name: str, members: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Członkowie grupy łącznika, którzy są też w jej natywnej grupie Zigbee (dostaną jedną ramkę)."""
        if not self.running or group_name not in self._desired_groups:
            return []
        group = self._zigpy_groups().get(group_name)
        if group is None:
            return []
        inside = self._members_of(group)
        return [(n, e) for n, e in members if is_zigbee(n) and (ieee_of(n), e) in inside]

    async def group_command(
        self, group_name: str, members: list[tuple[int, int]], cluster_id: int, command_name: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Jedna ramka do natywnej grupy Zigbee; przewidywany stan trafia do pamięci każdego członka."""
        group = self._zigpy_groups().get(group_name) if self.running else None
        if group is None:
            raise ZigbeeError(f"brak natywnej grupy Zigbee dla {group_name}")
        command = zm.zcl_command(cluster_id, command_name, payload)
        if command.cluster == zm.ONOFF and command.name != "off" and self.group_over_limit(group_name):
            raise ZigbeeError("światło grupy pamięta jasność ponad swoje maksimum - potrzebne osobne polecenia")
        if command.cluster == zm.LEVEL:
            if self.group_max_level(group_name) is None:
                raise ZigbeeError("światła grupy mają różną maksymalną jasność - potrzebują osobnych poleceń")
            logical = command
            for ieee, ep in self._members_of(group):  # wspólne ograniczenie = ten sam poziom surowy
                command = self._limited(logical, ieee, ep)
        if command.cluster == zm.COLOR:
            for key in self._members_of(group):
                self._reported_white.pop(key, None)
        if command.cluster in (zm.LEVEL, zm.ONOFF):
            for node_id, endpoint_id in members:
                self._switches.pop((ieee_of(node_id), endpoint_id), None)
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                await getattr(group.endpoint[command.cluster], command.name)(**command.args)
        except Exception as err:  # noqa: BLE001
            self._note_failure(f"grupa {group_name} {command.name}", err)
            raise ZigbeeError(_describe(err)) from None
        for node_id, endpoint_id in members:
            with contextlib.suppress(ZigbeeError):
                self._expect(self._device(node_id), endpoint_id, command)

    # --- parowanie, usuwanie, kanał ------------------------------------------------------------------

    def _require_running(self) -> Any:
        if not self.running:
            raise ZigbeeError("sieć Zigbee nie działa" + (f": {self.error}" if self.error else ""))
        return self.gateway.application_controller

    async def permit(self, seconds: int = PERMIT_DEFAULT_SEC) -> None:
        """Otwiera sieć na `seconds` (0 = zamyka). Okno dłuższe niż PERMIT_STEP_SEC (limit jednego otwarcia
        w Zigbee) łącznik przedłuża sam: kolejne otwarcie PERMIT_RENEW_BEFORE_SEC przed końcem poprzedniego."""
        if self._z2s_busy:
            raise ZigbeeError("trwa zmiana sieci Zigbee")
        app = self._require_running()
        seconds = max(0, min(PERMIT_MAX_SEC, int(seconds)))
        self._stop_permit_renewal()
        try:
            await app.permit(time_s=min(seconds, PERMIT_STEP_SEC))
        except Exception as err:  # noqa: BLE001
            self._note_failure("otwarcie sieci", err)
            raise ZigbeeError(_describe(err)) from None
        self.permit_until = time.monotonic() + seconds
        if seconds > PERMIT_STEP_SEC:
            self._permit_task = asyncio.ensure_future(self._renew_permit(app, min(seconds, PERMIT_STEP_SEC)))
        log.info("Zigbee: sieć %s", f"otwarta na {seconds} s" if seconds else "zamknięta")

    def _stop_permit_renewal(self) -> None:
        task, self._permit_task = self._permit_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _renew_permit(self, app: Any, step: int) -> None:
        """Przedłuża otwarcie sieci do `permit_until` (każde otwarcie najwyżej PERMIT_STEP_SEC). Kończy, gdy
        ostatnie otwarcie sięga końca okna - bez tego przy końcówce okna otwierał sieć co sekundę."""
        open_end = time.monotonic() + step  # do kiedy sieć jest otwarta ostatnim udanym otwarciem
        wait = step - PERMIT_RENEW_BEFORE_SEC
        while True:
            await asyncio.sleep(max(1.0, wait))
            now = time.monotonic()
            if not self.running or round(self.permit_until - open_end) <= 0:
                return
            left = round(self.permit_until - now)
            if left <= 0:
                return
            opened_for = min(left, PERMIT_STEP_SEC)
            try:
                await app.permit(time_s=opened_for)
                log.info("Zigbee: okno parowania przedłużone (zostało %d s)", left)
                open_end = now + opened_for
                wait = opened_for - PERMIT_RENEW_BEFORE_SEC
            except Exception as err:  # noqa: BLE001 - następna próba za chwilę
                self._note_failure("przedłużenie okna parowania", err)
                wait = 5.0

    @property
    def permit_open(self) -> bool:
        return self.running and self.permit_until > time.monotonic()

    async def remove(self, node_id: int) -> None:
        """Wysyła urządzeniu polecenie opuszczenia sieci i usuwa je z bazy."""
        device = self._device(node_id)
        try:
            async with asyncio.timeout(30):
                await self.gateway.async_remove_device(device.ieee)
        except Exception as err:  # noqa: BLE001
            self._note_failure(f"{device.ieee} usunięcie", err)
            raise ZigbeeError(_describe(err)) from None
        self._pushed.pop(node_id, None)
        self._health.pop(str(device.ieee), None)
        ieee = str(device.ieee)
        self._forget_levels(ieee)
        if any(k[0] == ieee for k in self._limits):
            try:
                self._save_limits({k: v for k, v in self._limits.items() if k[0] != ieee})
            except OSError as err:  # urządzenia już nie ma w sieci - usuwanie ma się dokończyć
                log.error("Zigbee: nie usunięto maksymalnej jasności %s: %s", ieee, err)
        await self.core.zigbee_node(node_id, None)
        log.info("Zigbee: usunięto urządzenie %s", device.ieee)

    def snapshot(self, node_id: int) -> dict[str, Any]:
        return self._snap(self._device(node_id))

    def diagnostics(self, node_id: int) -> dict[str, Any]:
        device = self._device(node_id)
        extra: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            extra["zha"] = json.loads(json.dumps(device.get_diagnostics_json(), default=str))
            extra["zha"].pop("ieee", None)
        limits = {str(ep): v for (ieee, ep), v in self._limits.items() if ieee == str(device.ieee)}
        if limits:
            extra["max_brightness"] = limits  # poziomy w zrzucie są surowe (sprzed przeliczenia dla SUPLA)
        return zm.diagnostics(self._snap(device), extra)

    def snapshots(self) -> list[dict[str, Any]]:
        return [self._snap(d) for d in self._devices()]

    def devices_overview(self) -> list[dict[str, Any]]:
        """Wszystkie urządzenia w sieci (bez koordynatora) dla listy w panelu - także nierozpoznane do końca.

        Bez wartości atrybutów i bez zapytań do urządzeń; dostępność według zha i według łącznika osobno."""
        app = getattr(self.gateway, "application_controller", None)
        transmission = getattr(app, "device_transmission", {})
        result = []
        for device in self._devices():
            ieee = str(device.ieee)
            snapshot = snapshot_of(device)
            health = self._health.get(ieee)
            joining = self.joining.get(ieee)
            nwk = snapshot["nwk"]
            result.append({
                **{k: v for k, v in snapshot.items() if k not in ("endpoints", "nwk")},
                "nwk": f"0x{nwk:04x}" if isinstance(nwk, int) else None,
                "endpoints": sorted(int(e) for e in snapshot["endpoints"]),
                "zha_available": snapshot["available"],
                "available": snapshot["available"] and not self._down(ieee),
                "health": None if health is None else {
                    "failures": health.failures, "offline": health.offline, "returning": health.returning},
                "pinged": self.settings.ping_sec > 0 and self._pingable(device),
                "transmission": transmission.get(ieee),
                "join_status": self._join_status(joining),
            })
        return result

    def device_info(self, node_id: int) -> dict[str, Any] | None:
        """Opis urządzenia dla panelu (jak „About” w Zigbee2MQTT) - bez zapytań do urządzenia; None poza siecią."""
        try:
            device = self._device(node_id)
        except ZigbeeError:
            return None
        zigpy_device = device.device
        node_desc = getattr(zigpy_device, "node_desc", None)
        endpoints = []
        for ep_id, endpoint in sorted(getattr(zigpy_device, "endpoints", {}).items()):
            if ep_id in zm.SKIPPED_ENDPOINTS or not hasattr(endpoint, "in_clusters"):
                continue
            endpoints.append({
                "endpoint": int(ep_id),
                "profile": _jsonable(getattr(endpoint, "profile_id", None)),
                "device_type": _jsonable(getattr(endpoint, "device_type", None)),
                "in": [_cluster_label(cid, cluster) for cid, cluster in sorted(endpoint.in_clusters.items())],
                "out": [_cluster_label(cid, cluster) for cid, cluster in sorted(getattr(endpoint, "out_clusters", {}).items())],
            })
        nwk = _jsonable(getattr(device, "nwk", None))
        return {
            "ieee": str(device.ieee),
            "nwk": f"0x{nwk:04x}" if isinstance(nwk, int) else None,
            "manufacturer": getattr(device, "manufacturer", None),
            "model": getattr(device, "model", None),
            "manufacturer_code": _jsonable(getattr(device, "manufacturer_code", None)),
            "firmware": getattr(device, "firmware_version", None),
            "quirk": getattr(device, "quirk_class", None),
            "power_source": _power_source(device),
            "logical_type": _enum_name(getattr(node_desc, "logical_type", None)) if node_desc is not None else None,
            "available": bool(getattr(device, "available", False)) and not self._down(str(device.ieee)),
            "last_seen": getattr(device, "last_seen", None),
            "lqi": _jsonable(getattr(device, "lqi", None)),
            "rssi": _jsonable(getattr(device, "rssi", None)),
            "endpoints": endpoints,
        }

    async def reconfigure(self, node_id: int) -> list[str]:
        """Ponowne rozpoznanie urządzenia (jak „Interview” / „Reconfigure” w Zigbee2MQTT i ZHA).

        Odczyt deskryptorów, powiązania i raportowanie atrybutów od nowa, potem odczyt atrybutów (także
        ustawień urządzenia). Urządzenie na baterii musi być obudzone (np. przyciskiem) tuż przed."""
        device = self._device(node_id)
        if self._busy:
            raise ZigbeeError(f"trwa inna operacja: {self._busy}")
        ieee = str(device.ieee)
        self._busy = f"ponowne rozpoznanie {ieee}"
        try:
            try:
                async with asyncio.timeout(RECONFIGURE_TIMEOUT_SEC):
                    reinterview = getattr(self.gateway, "async_reinterview_device", None)
                    if reinterview is not None:
                        await reinterview(device.ieee)
                    else:
                        await device.async_configure()
                        await device.async_initialize(from_cache=False)
            except Exception as err:  # noqa: BLE001 - brak odpowiedzi, urządzenie uśpione, błąd radia
                self._note_failure(f"{ieee} ponowne rozpoznanie", err)
                raise ZigbeeError(_describe(err)) from None
            self._rewatch(ieee)
            log.info("Zigbee: ponowne rozpoznanie %s zakończone", ieee)
            device = self._device(node_id)
            if not is_controller(device.device):
                return []
            # Pilot: przyciski mają dochodzić do koordynatora niezależnie od tego, co zha ustaliło wyżej.
            self._busy = f"powiązanie pilota {ieee}"
            return await self.bind_remote(device.device)
        finally:
            self._busy = None

    # --- piloty: powiązanie z grupą koordynatora ------------------------------------------------------

    async def _zdo_retry(self, zdev: Any, command: Any, *args: Any, deadline: float) -> Any:
        """Zapytanie ZDO do uśpionego urządzenia: ponawiane co REMOTE_BIND_TRY_SEC aż do `deadline`."""
        last: BaseException | None = None
        while time.monotonic() < deadline:
            try:
                async with asyncio.timeout(min(REMOTE_BIND_TRY_SEC, max(1.0, deadline - time.monotonic()))):
                    return await zdev.zdo.request(command, *args)
            except Exception as err:  # noqa: BLE001 - uśpione, poza zasięgiem, błąd nadania
                last = err
                await asyncio.sleep(0.5)
        raise last if last is not None else TimeoutError()

    async def _binding_table(self, zdev: Any, deadline: float) -> list[Any] | None:
        from zigpy.zdo.types import ZDOCmd

        entries: list[Any] = []
        start = 0
        try:
            while True:
                rsp = await self._zdo_retry(zdev, ZDOCmd.Mgmt_Bind_req, start, deadline=deadline)
                status, total, _index, chunk = rsp[0], rsp[1], rsp[2], list(rsp[3] or [])
                if int(status) != 0:
                    log.info("Zigbee: %s - tablica powiązań: status %s", zdev.ieee, status)
                    return None
                entries.extend(chunk)
                start += len(chunk)
                if not chunk or start >= int(total):
                    return entries
        except Exception as err:  # noqa: BLE001
            log.info("Zigbee: %s - odczyt tablicy powiązań nieudany: %s", zdev.ieee, _describe(err))
            return None

    async def bind_remote(self, zdev: Any) -> list[str]:
        """Wiąże klastry wyjściowe pilota z grupą REMOTE_GROUP i dopisuje do niej koordynator.

        Pilot musi być obudzony: w trakcie trzeba co 2-3 s naciskać jego przycisk. Zwraca opis dla panelu."""
        from zigpy.zdo.types import MultiAddress, ZDOCmd

        app = self.gateway.application_controller
        ieee = str(zdev.ieee)
        lines: list[str] = []
        deadline = time.monotonic() + REMOTE_BIND_WINDOW_SEC
        try:
            await app._device.add_to_group(REMOTE_GROUP, name="Piloty")
        except Exception as err:  # noqa: BLE001
            lines.append(f"koordynator w grupie 0x{REMOTE_GROUP:04x}: błąd ({_describe(err)})")
        group = MultiAddress(addrmode=1, nwk=REMOTE_GROUP)
        bound: list[tuple[int, int]] = []
        for ep_id, endpoint in sorted(zdev.endpoints.items()):
            if ep_id in zm.SKIPPED_ENDPOINTS or not hasattr(endpoint, "out_clusters"):
                continue
            for cluster_id in REMOTE_BIND_CLUSTERS:
                if cluster_id not in endpoint.out_clusters:
                    continue
                what = f"ep {ep_id} klaster 0x{cluster_id:04x} -> grupa 0x{REMOTE_GROUP:04x}"
                try:
                    rsp = await self._zdo_retry(zdev, ZDOCmd.Bind_req, zdev.ieee, ep_id, cluster_id, group,
                                                deadline=deadline)
                    status = rsp[0]
                    ok = int(status) == 0
                    lines.append(f"powiązanie {what}: {'ok' if ok else status}")
                    if ok:
                        bound.append((ep_id, cluster_id))
                except Exception as err:  # noqa: BLE001
                    lines.append(f"powiązanie {what}: brak odpowiedzi ({_describe(err)})")
                log.info("Zigbee: %s - %s", ieee, lines[-1])
        after = await self._binding_table(zdev, deadline) if bound else None
        if after is not None:
            log.info("Zigbee: %s - powiązania po: %s", ieee, [_binding_text(e) for e in after] or "brak")
            lines.append("tablica powiązań pilota: " + ("; ".join(_binding_text(e) for e in after) or "pusta"))
            # Powiązania unicast z koordynatorem dla tych samych klastrów dałyby każde naciśnięcie dwa razy.
            coordinator = app.state.node_info.ieee
            for entry in after:
                key = (int(entry.SrcEndpoint), int(entry.ClusterId))
                dst = entry.DstAddress
                if key in bound and int(dst.addrmode) == 3 and dst.ieee == coordinator:
                    try:
                        await self._zdo_retry(zdev, ZDOCmd.Unbind_req, zdev.ieee, key[0], key[1], dst,
                                              deadline=deadline)
                        lines.append(f"usunięte powiązanie {_binding_text(entry)} (zdublowałoby naciśnięcia)")
                    except Exception as err:  # noqa: BLE001
                        lines.append(f"nie usunięto powiązania {_binding_text(entry)}: {_describe(err)}")
        elif not bound:
            lines.append("pilot nie odpowiadał - naciskaj jego przycisk co 2-3 s w trakcie")
        return lines

    def _rewatch(self, ieee: str) -> None:
        """Po przebudowie urządzenia w zha (ponowne rozpoznanie) słuchamy zdarzeń nowych obiektów klastrów."""
        self._unwatch(ieee)
        for device in self._devices():
            if str(device.ieee) == ieee:
                self._watch(device)
        self._mark(ieee)

    async def energy_scan(self) -> dict[str, Any]:
        """Skan zakłóceń na wszystkich kanałach (kilka sekund, sieć działa dalej)."""
        app = self._require_running()
        if self._busy:
            raise ZigbeeError(f"trwa inna operacja: {self._busy}")
        self._busy = "skan zakłóceń"
        try:
            mask = _channel_mask(ENERGY_SCAN_CHANNELS)
            async with asyncio.timeout(60):
                raw = await app.energy_scan(channels=mask, duration_exp=4, count=1)
        except Exception as err:  # noqa: BLE001
            self._note_failure("skan zakłóceń", err)
            raise ZigbeeError(_describe(err)) from None
        finally:
            self._busy = None
        # Wartość 0-255: im wyżej, tym większe zakłócenia (energia w kanale).
        channels = {int(k): int(v) for k, v in raw.items()}
        self.energy = {"at": time.time(), "channels": channels, "best": _best_channels(channels)}
        log.info("Zigbee: skan zakłóceń: %s", ", ".join(f"{c}: {v}" for c, v in sorted(channels.items())))
        return self.energy

    async def change_channel(self, channel: int) -> None:
        """Przenosi sieć na inny kanał (urządzenia dostają polecenie zmiany; uśpione mogą wrócić później)."""
        app = self._require_running()
        if channel not in zm.CHANNELS:
            raise ZigbeeError("kanał Zigbee: 11-26")
        if self._busy:
            raise ZigbeeError(f"trwa inna operacja: {self._busy}")
        self._busy = f"zmiana kanału na {channel}"
        try:
            async with asyncio.timeout(180):
                await app.move_network_to_channel(channel)
        except Exception as err:  # noqa: BLE001
            self._note_failure(f"zmiana kanału na {channel}", err)
            raise ZigbeeError(_describe(err)) from None
        finally:
            self._busy = None
        log.info("Zigbee: sieć przeniesiona na kanał %d", channel)
        await self.export_backup()

    async def scan_topology(self) -> None:
        """Tablice sąsiadów i tras koordynatora i routerów (urządzeń na baterii nie budzi)."""
        app = self._require_running()
        if self._busy:
            raise ZigbeeError(f"trwa inna operacja: {self._busy}")
        self._busy = "odczyt mapy sieci"
        try:
            async with asyncio.timeout(180):
                await app.topology.scan()
        finally:
            self._busy = None
        self.topology_at = time.time()

    def map_data(self, labels: dict[str, dict[str, str]]) -> dict[str, Any]:
        if not self.running:
            data = zm.build_map([], None, {}, {}, labels)
        else:
            app = self.gateway.application_controller
            topology = app.topology
            neighbors = {str(k): [_neighbor_dict(n) for n in v] for k, v in topology.neighbors.items()}
            routes = {str(k): [_route_dict(r) for r in v] for k, v in topology.routes.items()}
            coordinator = str(app.state.node_info.ieee)
            data = zm.build_map(self.snapshots(), coordinator, neighbors, routes, labels)
            with contextlib.suppress(Exception):
                for node in data["nodes"]:
                    if node["id"] == zm.COORDINATOR_ID:
                        node["channel"] = int(app.state.network_info.channel)
        data["refresh"] = {"at": self.topology_at} if self.topology_at else None
        data["zigbee_running"] = self.running
        return data

    async def export_backup(self) -> None:
        """Kopia sieci w formacie Open Coordinator Backup obok bazy (zawiera klucz sieci - plik 0600)."""
        if not self.running:
            return
        app = self.gateway.application_controller
        try:
            backup = await app.backups.create_backup(load_devices=True)
            self._write_private(zm.BACKUP_NAME, backup.as_open_coordinator_json())
        except Exception as err:  # noqa: BLE001
            self.backup_error = _describe(err)
            log.warning("Zigbee: kopia sieci: %s", self.backup_error)
            return
        self.backup_at, self.backup_error = time.time(), None
        log.info("Zigbee: zapisano kopię sieci (%s)", zm.BACKUP_NAME)


def _best_channels(channels: dict[int, int]) -> list[int]:
    """Kanały od najmniej zakłóconego; przy równej wartości pierwszeństwo mają 15, 20, 25, 11."""
    order = {c: i for i, c in enumerate(zm.PREFERRED_CHANNELS)}
    return sorted(channels, key=lambda c: (channels[c], order.get(c, len(order)), c))[:4]


def _channel_mask(channels: tuple[int, ...]) -> Any:
    """Maska kanałów dla zigpy (bit n = kanał n); bez biblioteki - zwykła liczba (testy)."""
    mask = sum(1 << c for c in channels)
    try:
        import zigpy.types as t
    except ImportError:
        return mask
    return t.Channels(mask)

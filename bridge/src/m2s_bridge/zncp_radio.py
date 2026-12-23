# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sterownik zigpy dla pudełka Zigbee z koordynatorem na układzie (radio `m2s-ncp`, protokół M2S-ZNCP).

Sieć Zigbee (radio, MAC, NWK, APS, ZDO, bezpieczeństwo, dołączanie, trasy, kolejki dla urządzeń uśpionych)
prowadzi stos Espressifa w pudełku; ten sterownik przekazuje zigpy ramki APS i zdarzenia, a od zigpy bierze
ramki do wysłania. Obsługa urządzeń (wywiad, ZCL, quirki, grupy) zostaje w zha, jak przy innych radiach.

Budowa wzorowana na sterowniku Ziggurat (zigpy-ziggurat, Apache-2.0): statyczne urządzenie koordynatora,
punkty końcowe tylko po stronie łącznika, opóźnione `handle_join` dla nowych urządzeń.

Różnice wobec innych radiów:
- Łącze z pudełkiem wznawia `zncp.NcpClient` (pudełko trzyma sieć, więc chwilowa przerwa Wi-Fi nie jest
  utratą radia). Strażnik (`_watchdog_feed`) bez odpowiedzi na PING najpierw łączy się z pudełkiem od nowa;
  zigpy dowiaduje się o awarii dopiero, gdy łącze nie wróci w `WATCHDOG_LINK_WAIT_SEC` albo pudełko po
  ponownym połączeniu dalej nie odpowiada.
- Zapytania ZDO do koordynatora (deskryptory, adresy) obsługuje stos w pudełku; zigpy dostaje tylko ogłoszenia
  i odpowiedzi, żeby nie odpowiadać drugi raz.
- Polecenia klastrów (np. przycisk pilota) dosłane z kolejki pudełka po przerwie w łączu i starsze niż
  `zncp.REPLAY_MAX_AGE_SEC` są pomijane - nie wolno ich wykonać z opóźnieniem. Stare powtórzenie dołączenia
  pod tym samym adresem nie świadczy o wybudzeniu. Raporty atrybutów i odpowiedzi ZDO idą dalej.
- Zmiana kanału sieci nie jest obsługiwana (wersja 1 protokołu); skan zakłóceń - jeszcze nie.

Ścieżka radia (`M2S_ZIGBEE_PATH`): `box:///config/radios.json` (pudełko przejęte w panelu, TLS) albo port
szeregowy (`/dev/ttyUSB0`, `serial:///dev/ttyUSB0`) - płytka przy serwerze, np. do prób.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable

import zigpy.application
import zigpy.backups
import zigpy.config
import zigpy.device
import zigpy.endpoint
import zigpy.exceptions
import zigpy.state
import zigpy.types as t
import zigpy.zcl.foundation as zcl_f
import zigpy.zdo.types as zdo_t

from . import zncp

log = logging.getLogger(__name__)

RADIO_TYPE = "m2s-ncp"
DISPLAY_NAME = "Matter2Supla Zigbee NCP"
DEVICE_JOIN_MAX_DELAY = 5
ANNCE_GRACE_SEC = 1.0
WATCHDOG_LINK_WAIT_SEC = 90.0
RADIO_CHECK_SEC = 5.0  # radio_link_ok: pytanie pudełka po nieudanej komendzie
MAX_CONCURRENT = 8  # pudełko trzyma do 16 nadań czekających na potwierdzenie
DEFAULT_TC_LINK_KEY = t.KeyData(b"ZigBeeAlliance09")
MFG_ID = 0x134B  # jak w zigpy-ziggurat (Open Home Foundation)
SEND_RETRY_STATUSES = (zncp.E_BUSY, zncp.E_NO_MEM)


def _traffic_kind(params: zncp.SendParams) -> str:
    """Stała lista kategorii. Nie zapisujemy treści poleceń, atrybutów ani numerów transakcji."""
    if params.profile == 0:
        return "zdo"
    if params.profile not in (0x0104, 0xC05E):
        return "other"
    try:
        header, _ = zcl_f.ZCLHeader.deserialize(params.asdu)
    except (ValueError, IndexError):
        return "other"
    if header.frame_control.is_general:
        if header.command_id == zcl_f.GeneralCommand.Default_Response:
            return "default_response"
        if header.command_id == zcl_f.GeneralCommand.Read_Attributes:
            return "basic_read" if params.cluster == 0 else "read"
        return "general"
    if header.frame_control.is_cluster:
        return {4: "groups", 6: "on_off", 8: "level", 0x0300: "color", 0x0019: "ota"}.get(
            params.cluster, "cluster"
        )
    return "other"


# Zapytania ZDO, na które odpowiada stos w pudełku - zigpy ich nie dostaje (inaczej odpowiedź poszłaby dwa razy).
_ZDO_ANSWERED_BY_BOX = frozenset({
    0x0000,  # NWK_addr_req
    0x0001,  # IEEE_addr_req
    0x0002,  # Node_Desc_req
    0x0003,  # Power_Desc_req
    0x0004,  # Simple_Desc_req
    0x0005,  # Active_EP_req
    0x0006,  # Match_Desc_req
})


class M2sCoordinator(zigpy.device.Device):
    """Urządzenie koordynatora w zigpy (stałe - pudełko odpowiada na ZDO samo)."""

    @property
    def manufacturer(self) -> str:
        return "Matter2Supla"

    @manufacturer.setter
    def manufacturer(self, value: str) -> None:
        pass

    @property
    def model(self) -> str:
        return "Zigbee NCP"

    @model.setter
    def model(self, value: str) -> None:
        pass


class M2sGroupEndpoint(zigpy.endpoint.Endpoint):
    """Punkt końcowy koordynatora: członkostwo w grupie = wpis w tablicy grup APS pudełka.

    Bez tego zigpy wysyła polecenie ZCL Groups do samego koordynatora, na które nikt nie odpowiada, i koordynator
    nie dostaje ramek na grupę - np. przycisków pilota IKEA, który wysyła je na swoją grupę Lightlink
    (`zha` dodaje koordynator do tej grupy po sparowaniu). Tak samo robi `bellows` (EZSPGroupEndpoint).
    """

    async def add_to_group(self, grp_id: int, name: str | None = None) -> zcl_f.Status:
        app = self.device.application
        if grp_id == 0:
            # Stos w pudełku nie przyjmuje grupy 0 (zha dopisuje do niej koordynator dla pilotów Lightlink,
            # które nie podały swoich grup) - piloty wiąże z grupą zigbee.REMOTE_GROUP ponowne rozpoznanie.
            log.info("pudełko Zigbee: grupa 0x0000 nieobsługiwana przez stos - pilot zostanie powiązany z inną")
            return zcl_f.Status.FAILURE
        await app._subscribe_to_multicast_group(t.Group(grp_id), self.endpoint_id)
        group = app.groups.add_group(grp_id, name)
        group.add_member(self)
        return zcl_f.Status.SUCCESS

    async def remove_from_group(self, grp_id: int) -> zcl_f.Status:
        app = self.device.application
        await app._unsubscribe_from_multicast_group(t.Group(grp_id), self.endpoint_id)
        if grp_id in app.groups:
            app.groups[grp_id].remove_member(self)
        return zcl_f.Status.SUCCESS


def _eui(raw: bytes) -> t.EUI64:
    return t.EUI64(raw)


class _Radar:
    """Korelacja jednej odpowiedzi ZCL z ostatnim raportem Tuya. Stan osobny dla każdego IEEE."""

    def __init__(self, enabled: bool):
        self.stats = dict(distance=0, presence=0, light=0, other=0, repeats=0, skipped=0, enabled=enabled, retry=False)
        self.pending = None
        self.confirmed = None
        self.skipped = {}
        self.last = None
        self.ready_at = None

    def receive(self, raw: bytes, now: float) -> None:
        self.pending = None
        # TS0601: Data Report, jeden DP. Nie interpretuj mieszanych raportów jako odległości.
        key = "other"
        if len(raw) >= 9 and raw[0] == 9 and raw[2] == 2 and int.from_bytes(raw[7:9], "big") == len(raw) - 9:
            key = {104: "light", 105: "presence", 109: "distance"}.get(raw[5], "other")
        self.stats[key] += 1
        # Po połączeniu mogą przychodzić całe serie powtórzeń. Zaczekaj na stabilny ruch.
        repeated = self.last is not None and self.last[0] == raw and now - self.last[1] < 10
        self.last = (raw, now)
        if repeated:
            self.stats["repeats"] += 1
        if repeated or self.ready_at is None:
            self.ready_at = now + 20
        if not self.stats["enabled"]:
            return
        self.skipped = {seq: at for seq, at in self.skipped.items() if now - at < 10}
        if len(raw) >= 2 and raw[1] in self.skipped:
            # Możliwe ponowienie po braku Default Response. Wróć do pełnej obsługi do restartu.
            self.stats.update(enabled=False, retry=True)
            return
        if now < self.ready_at:
            self.confirmed = None
            return
        if key == "distance" and raw[3] == 0 and raw[6:9] == b"\x02\x00\x04":
            value = raw[9:]
            if self.confirmed and self.confirmed[0] != value:
                self.confirmed = None
            self.pending = (raw[1], value, now)
        else:
            self.confirmed = None

    def reply(self, raw: bytes, now: float) -> bool:
        """Pomiń tylko sukces dla niezmienionej odległości po udanej wysyłce."""
        if not self.pending:
            return False
        seq, value, received = self.pending
        if raw != bytes((0x10, seq, 0x0B, 2, 0)):
            return False
        self.pending = None
        if now - received >= 2:
            return False
        if self.confirmed and self.confirmed[0] == value and now - self.confirmed[1] < 10:
            self.skipped[seq] = now
            self.stats["skipped"] += 1
            return True
        return False


class ControllerApplication(zigpy.application.ControllerApplication):
    DISPLAY_NAME = DISPLAY_NAME
    DESCRIPTION = "Matter2Supla: koordynator Zigbee na ESP32 (esp-zigbee-sdk), protokół M2S-ZNCP"
    _watchdog_period = 30

    # Fabryka łącza do podmiany w testach (atrapa pudełka).
    link_factory: Callable[[str, int], zncp.LinkFactory] = staticmethod(zncp.link_factory)

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self._client: zncp.NcpClient | None = None
        self._annce_seen: dict[t.EUI64, float] = {}
        self._radars: dict[str, _Radar] = {}
        data = os.getenv("M2S_ZIGBEE_DATA")
        self._limit_radar = bool(data and (Path(data) / "limit-tuya-dp109").is_file())
        self.device_transmission: dict[str, dict[str, Any]] = {}
        self.resync_requests = 0
        self.link_retries = 0  # ponowne połączenia z pudełkiem po PING bez odpowiedzi
        self.on_resync: Callable[[str], None] | None = None  # dla ZigbeeService: odświeżenie stanu urządzeń
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    # --- łącze ---

    async def connect(self) -> None:
        device = self._config[zigpy.config.CONF_DEVICE]
        factory = self.link_factory(device[zigpy.config.CONF_DEVICE_PATH], device[zigpy.config.CONF_DEVICE_BAUDRATE])
        client = zncp.NcpClient(factory, on_event=self._on_event, on_resync=self._on_resync)
        try:
            await client.start()
        except BaseException:
            await client.close()
            raise
        self._client = client

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.close()

    @property
    def client(self) -> zncp.NcpClient:
        if self._client is None:
            raise zigpy.exceptions.ControllerException("brak połączenia z pudełkiem Zigbee")
        return self._client

    def _on_resync(self, why: str) -> None:
        self.resync_requests += 1
        log.warning("pudełko Zigbee: %s - stan urządzeń zostanie odświeżony", why)
        if self.state.node_info.ieee != t.EUI64.UNKNOWN:  # type: ignore[attr-defined]
            task = asyncio.get_running_loop().create_task(self.restore_groups())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        if self.on_resync is not None:
            self.on_resync(why)

    async def radio_link_ok(self, timeout: float = RADIO_CHECK_SEC) -> bool:
        """Czy pudełko odpowiada teraz (łącze i stos)? Dla zigbee.py: brak odpowiedzi urządzenia w czasie
        przerwy w łączu nie świadczy o urządzeniu."""
        client = self._client
        if client is None or not client.connected:
            return False
        try:
            async with asyncio.timeout(timeout):
                return bool((await client.ping())["stack_alive"])
        except (zncp.NcpError, TimeoutError):
            return False

    async def _watchdog_feed(self) -> None:
        client = self.client
        if not client.connected and not await client.wait_connected(WATCHDOG_LINK_WAIT_SEC):
            raise zncp.NcpError(f"brak łącza z pudełkiem Zigbee od ponad {WATCHDOG_LINK_WAIT_SEC:.0f} s")
        try:
            ping = await client.ping()
        except zncp.NcpError as err:
            # Milczące łącze (np. sesja TLS zawieszona przez Wi-Fi) to jeszcze nie utrata radia: nowe połączenie
            # ze wznowieniem zdarzeń, potem drugie pytanie. Błąd samego pudełka (status) idzie dalej od razu.
            if err.status not in (None, zncp.E_TIMEOUT):
                raise
            self.link_retries += 1
            log.warning("pudełko Zigbee: brak odpowiedzi na PING (%s) - ponowne połączenie z pudełkiem", err)
            client.force_reconnect("brak odpowiedzi na PING")
            if not await client.wait_connected(WATCHDOG_LINK_WAIT_SEC):
                raise zncp.NcpError(f"brak łącza z pudełkiem Zigbee od ponad {WATCHDOG_LINK_WAIT_SEC:.0f} s") from err
            ping = await client.ping()
        if not ping["stack_alive"]:
            raise zncp.NcpError("stos Zigbee w pudełku nie odpowiada")

    # --- sieć ---

    async def start_network(self) -> None:
        await self.load_network_info()
        self._register_coordinator_device()
        await self.register_endpoints()
        self._concurrent_requests_semaphore.max_concurrency = MAX_CONCURRENT
        await self.restore_groups()

    async def restore_groups(self) -> int:
        """Wpisuje do pudełka grupy koordynatora z bazy zigpy (po starcie łącznika i po restarcie pudełka)."""
        coordinator = self.state.node_info.ieee
        done = 0
        for group_id, group in list(self.groups.items()):
            for endpoint in list(group.values()):
                if endpoint.device.ieee != coordinator:
                    continue
                if group_id == 0:  # zapis sprzed obsługi grup (stos grupy 0 nie przyjmuje)
                    group.remove_member(endpoint)
                    continue
                try:
                    await self._subscribe_to_multicast_group(t.Group(group_id), endpoint.endpoint_id)
                    done += 1
                except (zncp.NcpError, zigpy.exceptions.ControllerException) as err:
                    log.warning("pudełko Zigbee: grupa 0x%04x koordynatora: %s", group_id, err)
        if done:
            log.info("pudełko Zigbee: grupy koordynatora wpisane do pudełka: %d", done)
        return done

    def _register_coordinator_device(self) -> None:
        coordinator = M2sCoordinator(self, self.state.node_info.ieee, self.state.node_info.nwk)
        coordinator.node_desc = zdo_t.NodeDescriptor(
            logical_type=zdo_t.LogicalType.Coordinator,
            complex_descriptor_available=0,
            user_descriptor_available=0,
            reserved=0,
            aps_flags=0,
            frequency_band=zdo_t.NodeDescriptor.FrequencyBand.Freq2400MHz,
            mac_capability_flags=(
                zdo_t.NodeDescriptor.MACCapabilityFlags.FullFunctionDevice
                | zdo_t.NodeDescriptor.MACCapabilityFlags.MainsPowered
                | zdo_t.NodeDescriptor.MACCapabilityFlags.RxOnWhenIdle
                | zdo_t.NodeDescriptor.MACCapabilityFlags.AllocateAddress
            ),
            manufacturer_code=MFG_ID,
            maximum_buffer_size=82,
            maximum_incoming_transfer_size=128,
            server_mask=0x2C01,
            maximum_outgoing_transfer_size=128,
            descriptor_capability_field=zdo_t.NodeDescriptor.DescriptorCapability.NONE,
        )
        coordinator.status = zigpy.device.Status.ENDPOINTS_INIT
        self.devices[self.state.node_info.ieee] = coordinator

    async def load_network_info(self, *, load_devices: bool = False) -> None:
        client = self.client
        info = await client.net_info()
        version = client.hello.version if client.hello else ""
        if info.state != zncp.NET_UP:
            raise zigpy.exceptions.NetworkNotFormed()
        ieee = _eui(info.ieee)
        self.state.node_info = zigpy.state.NodeInfo(
            nwk=t.NWK(info.nwk), ieee=ieee, logical_type=zdo_t.LogicalType.Coordinator,
            manufacturer="Matter2Supla", model="Zigbee NCP", version=version)
        key_table: list[zigpy.state.Key] = []
        children: list[t.EUI64] = []
        nwk_addresses: dict[t.EUI64, t.NWK] = {}
        if load_devices:
            for entry in await client.keys():
                key_table.append(zigpy.state.Key(key=t.KeyData(entry.key), partner_ieee=_eui(entry.ieee),
                                                 tx_counter=entry.tx_counter, rx_counter=entry.rx_counter, seq=0))
            for nb in await client.neighbors():
                nwk_addresses[_eui(nb.ieee)] = t.NWK(nb.nwk)
                if nb.relationship == 1:
                    children.append(_eui(nb.ieee))
        self.state.network_info = zigpy.state.NetworkInfo(
            extended_pan_id=t.ExtendedPanId(info.ext_pan),
            pan_id=t.PanId(info.pan_id),
            nwk_update_id=info.update_id,
            nwk_manager_id=t.NWK(0x0000),
            channel=info.channel,
            channel_mask=t.Channels.from_channel_list([info.channel]),
            security_level=5,
            tx_power=info.tx_power,
            network_key=zigpy.state.Key(key=t.KeyData(info.key), seq=info.key_seq, tx_counter=info.frame_counter),
            tc_link_key=zigpy.state.Key(key=DEFAULT_TC_LINK_KEY, partner_ieee=ieee, tx_counter=0),
            key_table=key_table,
            children=children,
            nwk_addresses=nwk_addresses,
            stack_specific={},
        )

    async def write_network_info(self, *, network_info: zigpy.state.NetworkInfo,
                                 node_info: zigpy.state.NodeInfo) -> None:
        client = self.client
        ieee = b"\x00" * 8
        if node_info.ieee != t.EUI64.UNKNOWN:  # type: ignore[attr-defined]
            ieee = node_info.ieee.serialize()
        if network_info.tc_link_key and network_info.tc_link_key.key not in (DEFAULT_TC_LINK_KEY, None):
            log.warning("pudełko Zigbee: własny klucz centrum zaufania z kopii nie jest obsługiwany - "
                        "używany jest domyślny (ZigBeeAlliance09)")
        params = zncp.FormParams(
            channel=int(network_info.channel),
            pan_id=int(network_info.pan_id),
            ext_pan=network_info.extended_pan_id.serialize(),
            key=network_info.network_key.key.serialize(),
            key_seq=int(network_info.network_key.seq),
            frame_counter=int(network_info.network_key.tx_counter),
            ieee=ieee,
            update_id=int(network_info.nwk_update_id),
        )
        log.info("pudełko Zigbee: zapis sieci (kanał %d, PAN 0x%04x) - pudełko utworzy ją od nowa",
                 params.channel, params.pan_id)
        await client.form(params)
        # Klucze łącza urządzeń (po utworzeniu sieci - zapis sieci kasuje tablicę kluczy w pudełku).
        for key in network_info.key_table:
            if key.partner_ieee in (None, t.EUI64.UNKNOWN):  # type: ignore[attr-defined]
                continue
            try:
                await client.key_set(zncp.KeyEntry(key.partner_ieee.serialize(), key.key.serialize(),
                                                   int(key.tx_counter), int(key.rx_counter)))
            except zncp.NcpError as err:
                if err.status != zncp.E_UNKNOWN:
                    raise
                # Stos 2.0.5 w pudełku nie ma zapisu kluczy łącza urządzeń: urządzenia z domyślnym kluczem
                # centrum zaufania działają dalej, z własnym kluczem (wymiana TCLK) - po ponownym parowaniu.
                log.warning("pudełko Zigbee: ta wersja firmware nie przyjmuje kluczy łącza urządzeń z kopii "
                            "(%d pominiętych) - urządzenie z własnym kluczem trzeba sparować ponownie",
                            len(network_info.key_table))
                break
        if network_info.children:
            log.info("pudełko Zigbee: %d urządzeń końcowych z kopii dołączy ponownie samo (stos nie przyjmuje "
                     "listy dzieci)", len(network_info.children))
        await self.load_network_info(load_devices=False)

    async def reset_network_info(self) -> None:
        await self.client.reset(erase=True)

    async def force_remove(self, dev: zigpy.device.Device) -> None:
        try:
            await self.client.leave_device(dev.ieee.serialize(), int(dev.nwk))
        except zncp.NcpError as err:
            log.warning("pudełko Zigbee: usunięcie %s z sieci: %s", dev.ieee, err)

    async def add_endpoint(self, descriptor: zdo_t.SimpleDescriptor) -> None:
        # Punkty końcowe są tylko po stronie łącznika (pudełko ma stały punkt 1 na potrzeby ZDO).
        endpoint = M2sGroupEndpoint(self._device, descriptor.endpoint)
        self._device.endpoints[descriptor.endpoint] = endpoint
        endpoint.status = zigpy.endpoint.Status.ZDO_INIT
        endpoint.profile_id = descriptor.profile
        endpoint.device_type = descriptor.device_type  # type: ignore[assignment]
        for cluster_id in descriptor.input_clusters:
            endpoint.add_input_cluster(cluster_id)
        for cluster_id in descriptor.output_clusters:
            endpoint.add_output_cluster(cluster_id)

    async def permit_ncp(self, time_s: int = 60) -> None:
        await self.client.permit(max(0, min(int(time_s), 254)))

    async def permit_with_link_key(self, node: t.EUI64, link_key: t.KeyData, time_s: int = 60) -> None:
        raise NotImplementedError("dołączanie kodem instalacyjnym nie jest jeszcze obsługiwane przez pudełko")

    async def _subscribe_to_multicast_group(self, group_id: t.Group, endpoint_id: int) -> None:
        await self.client.group(True, int(group_id), endpoint_id or 1)

    async def _unsubscribe_from_multicast_group(self, group_id: t.Group, endpoint_id: int) -> None:
        await self.client.group(False, int(group_id), endpoint_id or 1)

    async def energy_scan(self, channels: t.Channels, duration_exp: int, count: int) -> dict[int, float]:
        log.info("pudełko Zigbee: skan zakłóceń jeszcze nieobsługiwany")
        return {channel: 0.0 for channel in channels}

    async def _move_network_to_channel(self, new_channel: int, new_nwk_update_id: int) -> None:
        raise NotImplementedError("zmiana kanału sieci nie jest obsługiwana przez pudełko (nowa sieć w panelu)")

    # --- nadawanie ---

    def _destination_ieee(self, dst: t.AddrModeAddress) -> str | None:
        # Rozwiąż krótki adres przed wysłaniem. Po ponownym dołączeniu może się zmienić.
        if dst.addr_mode not in (t.AddrMode.NWK, t.AddrMode.IEEE):
            return None
        try:
            return str(self.get_device_with_address(dst).ieee)
        except KeyError:
            return None

    def _record_delivery(self, ieee: str | None, kind: str, retry: bool, error: str | None = None) -> None:
        if ieee is None:
            return
        stats = self.device_transmission.setdefault(ieee, {"sent": 0, "failed": 0})
        counts = stats.setdefault("traffic", {}).setdefault(kind, {"sent": 0, "failed": 0, "retry": 0})
        counts["sent"] += 1
        counts["retry"] += int(retry)
        stats["sent"] += 1
        if error is not None:
            counts["failed"] += 1
            if error in ("APS 0xA7", "APS 0xD0"):
                counts[error] = counts.get(error, 0) + 1
            stats["failed"] += 1
            stats["last_error"] = error
            stats["last_error_at"] = time.time()

    @staticmethod
    def _delivery_reason(err: zncp.NcpError) -> str:
        if err.status == zncp.E_DELIVERY and err.stack_code:
            reason = f"APS 0x{err.stack_code:02X}"
        elif err.status is not None:
            reason = f"ZNCP 0x{err.status:02X}"
        else:
            reason = "łącze z radiem"
        return reason

    def _late_delivery(self, ieee: str, kind: str, retry: bool, task: asyncio.Task[None]) -> None:
        self._bg_tasks.discard(task)
        if task.cancelled():
            return
        err = task.exception()
        if err is None:
            self._record_delivery(ieee, kind, retry)
        elif isinstance(err, zncp.NcpError):
            self._record_delivery(ieee, kind, retry, self._delivery_reason(err))
        else:
            log.warning("Zigbee: błąd oczekiwania na potwierdzenie (%s)", type(err).__name__)
            return
        stats = self.device_transmission[ieee]
        stats["late"] = stats.get("late", 0) + 1

    async def _send_once(self, params: zncp.SendParams, ieee: str | None, kind: str, retry: bool) -> None:
        if ieee is None:
            await self.client.send(params)
            return
        # Anulowanie pytania po 8 s nie cofa ramki w radiu. Zachowaj odbiór
        # potwierdzenia do limitu SEND, bez ponawiania anulowanego polecenia.
        task = asyncio.create_task(self.client.send(params))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            self._bg_tasks.add(task)
            task.add_done_callback(lambda done: self._late_delivery(ieee, kind, retry, done))
            raise

    async def send_packet(self, packet: t.ZigbeePacket) -> None:
        dst = packet.dst
        assert dst is not None and dst.address is not None
        tx = 0
        if t.TransmitOptions.ACK in packet.tx_options:
            tx |= zncp.TX_ACK
        if t.TransmitOptions.APS_Encryption in packet.tx_options:
            tx |= zncp.TX_SECURITY
        dst_value: int | bytes
        if dst.addr_mode == t.AddrMode.Group:
            mode, dst_value, dst_ep = zncp.ADDR_GROUP, int(dst.address), 0
        elif dst.addr_mode == t.AddrMode.IEEE:
            mode, dst_value, dst_ep = zncp.ADDR_IEEE, t.EUI64(dst.address).serialize(), packet.dst_ep or 0
        else:  # NWK albo rozgłoszenie (0xFFF8-0xFFFF)
            mode, dst_value, dst_ep = zncp.ADDR_NWK, int(dst.address), packet.dst_ep or 0
            if dst.addr_mode == t.AddrMode.Broadcast:
                tx &= ~zncp.TX_ACK
        params = zncp.SendParams(
            dst_mode=mode, dst=dst_value, dst_ep=dst_ep, src_ep=packet.src_ep or 0,
            profile=int(packet.profile_id), cluster=int(packet.cluster_id or 0),
            asdu=packet.data.serialize(), tx_options=tx, radius=int(packet.radius or 0))
        async with self._limit_concurrency(priority=packet.priority):
            ieee = self._destination_ieee(dst)
            radar = self._radars.get(ieee) if ieee and params.profile == 0x0104 and params.cluster == 0xEF00 else None
            pending = None
            if radar and params.dst_ep == 1 and radar.pending:
                candidate = radar.pending
                if radar.reply(params.asdu, time.monotonic()):
                    return
                if radar.pending is None:
                    pending = candidate
            kind = _traffic_kind(params)
            # zigpy ustawia tę flagę przy ponowieniu. Samo radio może niezależnie ponawiać na poziomie APS.
            retry = t.TransmitOptions.FORCE_ROUTE_DISCOVERY in packet.tx_options
            for attempt in range(3):
                try:
                    await self._send_once(params, ieee, kind, retry)
                    if pending and radar and radar.pending is None and time.monotonic() - pending[2] < 2:
                        radar.confirmed = (pending[1], pending[2])
                    self._record_delivery(ieee, kind, retry)
                    return
                except zncp.NcpError as err:
                    if err.status in SEND_RETRY_STATUSES and attempt < 2:
                        await asyncio.sleep(0.2 * (attempt + 1))
                        continue
                    reason = self._delivery_reason(err)
                    self._record_delivery(ieee, kind, retry, reason)
                    raise zigpy.exceptions.DeliveryError(f"pudełko Zigbee: {err}",
                                                         status=err.stack_code or err.status) from None
                except zigpy.exceptions.ControllerException as err:
                    self._record_delivery(ieee, kind, retry, "połączenie z kontrolerem")
                    raise zigpy.exceptions.DeliveryError(str(err)) from None

    # --- odbiór ---

    def packet_received(self, packet: t.ZigbeePacket) -> None:
        # Kopia własnej ramki ZDO koordynatora (np. rozgłoszenia Mgmt_Permit_Joining_req przy otwarciu sieci) -
        # stos oddaje ją z nadmiarowymi bajtami w ASDU („Data remains after deserializing ZDO frame”), a zigpy
        # niczego od siebie samego nie potrzebuje.
        if (packet.profile_id == 0x0000 and packet.src is not None and packet.src.addr_mode == t.AddrMode.NWK
                and int(packet.src.address) == int(self.state.node_info.nwk)):
            return
        # Zapytania ZDO do koordynatora obsłużył już stos w pudełku.
        if (packet.profile_id == 0x0000 and packet.dst_ep == 0
                and int(packet.cluster_id) in _ZDO_ANSWERED_BY_BOX
                and packet.dst is not None and packet.dst.addr_mode == t.AddrMode.NWK
                and int(packet.dst.address) == int(self.state.node_info.nwk)):
            return
        if packet.profile_id == 0x0000 and int(packet.cluster_id) == 0x0013 and len(packet.data.serialize()) >= 11:
            # Device_annce: [tsn][nwk u16][ieee 8][capability]
            raw = packet.data.serialize()
            self._annce_seen[_eui(raw[3:11])] = time.monotonic()
        super().packet_received(packet)

    def _old_wake(self, ieee: t.EUI64, nwk: t.NWK) -> bool:
        """Tylko duplikat dla rozpoznawanego urządzenia. Nowy adres i blokady obsługuje zigpy."""
        dev = self.devices.get(ieee)
        return (dev is not None and not dev.is_initialized and dev.nwk == nwk
                and not self._is_blocked(ieee) and nwk not in self._blocked_device_nwks)

    def _on_event(self, event: zncp.Event) -> None:
        if event.kind == zncp.EV_APS:
            self._on_aps(event)
        elif event.kind == zncp.EV_JOIN:
            data = event.data
            ieee, nwk, parent = _eui(data["ieee"]), t.NWK(data["nwk"]), t.NWK(data["parent"])
            log.info("pudełko Zigbee: 0x%04x, rodzic 0x%04x, stan %d, decyzja centrum zaufania %d%s",
                     nwk, parent, data["status"], data["tc_action"], " (z kolejki)" if event.replayed else "")
            if data["status"] == 2:  # odszedł
                self.handle_leave(nwk=nwk, ieee=ieee)
            elif data["tc_action"] == 0 and not (event.replayed and self._old_wake(ieee, nwk)):
                # Pominięte lub odrzucone skojarzenie nie rozpoczyna wywiadu.
                self._handle_device_joined(nwk, ieee, parent)
        elif event.kind == zncp.EV_AUTH:
            data = event.data
            result = {0: "udana", 1: "przekroczony czas"}.get(data["status"], "nieudana")
            log.info("pudełko Zigbee: 0x%04x, autoryzacja: %s (rodzaj %d, stan %d)%s",
                     data["nwk"], result, data["type"], data["status"], " (z kolejki)" if event.replayed else "")
        elif event.kind == zncp.EV_ANNCE:
            data = event.data
            ieee, nwk = _eui(data["ieee"]), t.NWK(data["nwk"])
            self.listener_event("device_capability", ieee, data["capability"])
            if event.replayed and self._old_wake(ieee, nwk):
                return
            log.info("pudełko Zigbee: 0x%04x, ogłoszenie urządzenia%s", nwk, " (z kolejki)" if event.replayed else "")
            asyncio.get_running_loop().call_later(ANNCE_GRACE_SEC, self._annce_fallback, ieee, nwk)
        elif event.kind == zncp.EV_LEAVE:
            data = event.data
            self.handle_leave(nwk=t.NWK(data["nwk"]), ieee=_eui(data["ieee"]))
        elif event.kind == zncp.EV_PERMIT:
            log.info("pudełko Zigbee: %s", f"sieć otwarta na {event.data} s" if event.data else "sieć zamknięta")
        elif event.kind == zncp.EV_NET:
            if event.data != zncp.NET_UP:
                log.warning("pudełko Zigbee: sieć nie działa (stan %s)", event.data)

    def _annce_fallback(self, ieee: t.EUI64, nwk: t.NWK) -> None:
        """Ogłoszenie z sygnału stosu, gdy kopia ramki ZDO nie dotarła do zigpy (wtedy zigpy wie z ramki)."""
        seen = self._annce_seen.pop(ieee, None)
        if seen is not None and time.monotonic() - seen < 10:
            return
        self.handle_join(nwk=nwk, ieee=ieee, parent_nwk=None)

    def _handle_device_joined(self, nwk: t.NWK, ieee: t.EUI64, parent_nwk: t.NWK) -> None:
        try:
            self.get_device(ieee=ieee)
        except KeyError:
            pass
        else:
            self.handle_join(nwk=nwk, ieee=ieee, parent_nwk=parent_nwk)
            return

        def join_if_still_unannounced() -> None:
            try:
                self.get_device(ieee=ieee)
            except KeyError:
                self.handle_join(nwk=nwk, ieee=ieee, parent_nwk=parent_nwk)

        asyncio.get_running_loop().call_later(DEVICE_JOIN_MAX_DELAY, join_if_still_unannounced)

    def _on_aps(self, event: zncp.Event) -> None:
        aps: zncp.ApsEvent = event.data
        if event.replayed and aps.profile == 0 and aps.cluster == 0x0013 and len(aps.asdu) >= 12:
            if self._old_wake(_eui(aps.asdu[3:11]), t.NWK(int.from_bytes(aps.asdu[1:3], "little"))):
                return
        if event.replayed and aps.profile != 0x0000 and zncp.is_cluster_command(aps.asdu):
            log.info("pudełko Zigbee: pominięte opóźnione polecenie klastra 0x%04x (sprzed %.0f s)", aps.cluster,
                     self.client.event_age_sec(event) if self._client else -1)
            return
        if aps.src_ieee is not None:
            src = t.AddrModeAddress(addr_mode=t.AddrMode.IEEE, address=_eui(aps.src_ieee))
        else:
            src = t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(aps.src_nwk))
        dst_ep: int | None = aps.dst_ep
        if aps.dst_group is not None:
            dst = t.AddrModeAddress(addr_mode=t.AddrMode.Group, address=t.Group(aps.dst_group))
            dst_ep = None
        elif aps.dst_nwk is not None and aps.dst_nwk >= 0xFFF8:
            dst = t.AddrModeAddress(addr_mode=t.AddrMode.Broadcast, address=t.BroadcastAddress(aps.dst_nwk))
        else:
            dst = t.AddrModeAddress(addr_mode=t.AddrMode.NWK, address=t.NWK(aps.dst_nwk or 0))
        packet = t.ZigbeePacket(
            src=src, dst=dst, src_ep=t.uint8_t(aps.src_ep),
            dst_ep=t.uint8_t(dst_ep) if dst_ep is not None else None,
            profile_id=t.uint16_t(aps.profile), cluster_id=t.uint16_t(aps.cluster),
            lqi=t.uint8_t(aps.lqi), rssi=t.int8s(aps.rssi),
            tx_options=t.TransmitOptions.APS_Encryption if aps.security else t.TransmitOptions.NONE,
            data=t.SerializableBytes(aps.asdu))
        if aps.profile == 0x0104 and aps.cluster == 0xEF00:
            try:
                device = self.get_device_with_address(src)
            except KeyError:
                device = None
            if device and device.manufacturer == "_TZE204_sxm7l9xa" and device.model == "TS0601":
                ieee = str(device.ieee)
                if ieee not in self._radars:
                    self._radars[ieee] = _Radar(self._limit_radar)
                    stats = self.device_transmission.setdefault(ieee, {"sent": 0, "failed": 0})
                    stats["radar"] = self._radars[ieee].stats
                radar = self._radars[ieee]
                radar.pending = None
                if aps.src_ep == 1 and dst.addr_mode == t.AddrMode.NWK and not event.replayed:
                    radar.receive(aps.asdu, time.monotonic())
        self.packet_received(packet)


class RadioTypeInfo:
    """Odpowiednik pozycji `zha.application.const.RadioType` dla radia spoza tej listy."""

    name = RADIO_TYPE
    description = f"{DISPLAY_NAME} = koordynator Zigbee na ESP32 (pudełko Matter2Supla)"
    pretty_name = DISPLAY_NAME
    controller = ControllerApplication

    def __str__(self) -> str:
        return self.name


def gateway_class() -> type:
    """`zha.Gateway` z radiem `m2s-ncp` (zha zna tylko radia ze swojego wyliczenia `RadioType`)."""
    from zha.application.gateway import Gateway

    class M2sGateway(Gateway):  # type: ignore[misc, valid-type]
        @property
        def radio_type(self) -> Any:
            return RadioTypeInfo()

    return M2sGateway

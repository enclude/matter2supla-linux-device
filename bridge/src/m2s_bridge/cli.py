# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Wiersz poleceń: uruchomienie łącznika oraz narzędzia do parowania i konfiguracji."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import getpass
import logging
import os
import re
import signal
import sqlite3
import sys
from typing import Any

from pathlib import Path

from . import energy, logs, wifi
from .config import Config, ConfigError, MatterConfig, load_config
from .matter_client import MatterClient, MatterConnectionError, MatterError
from .supla_config import ChannelConflictError, write_supla_config
from .version import describe

DEFAULT_CONFIG = "/config/devices.yaml"
DEFAULT_SUPLA_OUTPUT = "/config/supla/supla-device.yaml"

_ONOFF_PATH = re.compile(r"^(\d+)/6/0$")


def _matter_url(args: argparse.Namespace) -> str:
    if args.matter_url:
        return args.matter_url
    try:
        return load_config(args.config).matter.url
    except ConfigError:
        return MatterConfig.url


def _load_or_default(path: str) -> Config:
    """Brak pliku nie jest błędem: przy automatycznych kanałach łącznik utworzy go sam."""
    if not Path(path).exists():
        logging.getLogger(__name__).info("brak %s - start z ustawieniami domyślnymi", path)
        return Config()
    return load_config(path)


async def _run(config: Config, config_path: str) -> None:
    from .manager import Manager
    from .runner import run
    from .web import check_web_security

    password = os.environ.get("M2S_WEB_PASSWORD") or None
    check_web_security(config.web, password)
    logging.getLogger(__name__).info("m2s-bridge %s", describe())
    manager = Manager(
        config,
        config_path=Path(config_path),
        supla_output=Path(os.environ.get("M2S_SUPLA_OUTPUT", DEFAULT_SUPLA_OUTPUT)),
        supla_server=os.environ.get("SUPLA_SERVER", ""),
        supla_mail=os.environ.get("SUPLA_MAIL", ""),
        data_dir=energy.data_dir_from_env(),
    )
    _attach_zigbee(manager)
    task = asyncio.ensure_future(run(manager, password))
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        logging.getLogger(__name__).info("zatrzymano")


def _attach_zigbee(manager: Any) -> None:
    """Sieć Zigbee, gdy w .env wybrano radio (M2S_ZIGBEE_RADIO); zły wpis wyłącza tylko Zigbee."""
    from .zigbee import ZigbeeService
    from .zigbee_model import ZigbeeError, settings_from_env

    log = logging.getLogger(__name__)
    try:
        settings = settings_from_env()
    except ZigbeeError as err:
        log.error("Zigbee wyłączone - błąd ustawień: %s", err)
        return
    if settings.enabled:
        log.info("Zigbee: radio %s (%s), dane w %s", settings.radio, settings.path, settings.data_dir)
        manager.attach_zigbee(ZigbeeService(settings, manager.core))


def _describe_node(node: dict[str, Any]) -> str:
    attrs = node.get("attributes") or {}
    endpoints = sorted(int(m.group(1)) for path in attrs if (m := _ONOFF_PATH.match(path)))
    return (
        f"node_id={node.get('node_id')}  dostępny={'tak' if node.get('available') else 'nie'}  "
        f"VID={attrs.get('0/40/2')} PID={attrs.get('0/40/4')}  "
        f"{attrs.get('0/40/1', '?')} / {attrs.get('0/40/3', '?')}  "
        f"endpointy OnOff: {endpoints or 'brak'}"
    )


async def _nodes(url: str) -> None:
    async with MatterClient(url) as client:
        nodes = await client.command("get_nodes") or []
        info = client.server_info
        print(
            f"matter-server {info.get('sdk_version')}  schemat {info.get('schema_version')}  "
            f"dataset Thread ustawiony: {info.get('thread_credentials_set')}  "
            f"Bluetooth: {info.get('bluetooth_enabled')}"
        )
        if not nodes:
            print("Brak sparowanych węzłów.")
        for node in nodes:
            print(_describe_node(node))


async def _diagnostics(url: str, node_id: int, full: bool) -> None:
    import json

    from .diagnostics import build_diagnostics

    async with MatterClient(url) as client:
        node = await client.command("get_node", node_id=node_id)
    print(json.dumps(build_diagnostics(node_id, node or {}, full), indent=2, ensure_ascii=False))


async def _set_thread_dataset(url: str, dataset: str) -> None:
    async with MatterClient(url) as client:
        await client.command("set_thread_dataset", dataset=dataset)
    print("Dataset Thread zapisany w matter-server.")


async def _set_wifi(url: str, path: Path, ssid: str | None, remove: bool) -> None:
    """Zapisuje sieć Wi-Fi w łączniku (plik obok devices.yaml) i przekazuje ją kontrolerowi."""
    async with MatterClient(url) as client:
        if remove:
            await client.command("remove_wifi_credentials")
            wifi.remove(path)
            print("Sieć Wi-Fi usunięta z łącznika i z matter-server.")
            return
        ssid = (ssid or input("Nazwa sieci Wi-Fi (SSID): ")).strip()
        # hasło tylko z pytania: nie trafia do historii powłoki ani na listę procesów
        creds = wifi.validate(ssid, getpass.getpass("Hasło sieci Wi-Fi: "))
        await client.command("set_wifi_credentials", ssid=creds.ssid, credentials=creds.secret)
        wifi.save(path, creds)
    print(f"Sieć Wi-Fi „{creds.ssid}” zapisana w łączniku ({path}) i w matter-server.")


def _radio_service(config_path: str) -> Any:
    from . import radios

    store = radios.RadioStore(Path(config_path).parent / radios.FILE_NAME)
    if store.error:
        raise radios.RadioError(store.error)
    return radios.RadioService(store, discovery_factory=None)


async def _radio_dataset_get(config_path: str) -> None:
    """Dataset sieci Thread z pudełka (dla host/backup.sh): sam ciąg hex na standardowym wyjściu."""
    print(await _radio_service(config_path).thread_dataset())


async def _radio_dataset_set(config_path: str, url: str, dataset: str, *, if_empty: bool = False) -> None:
    """Wysyła dataset (np. z kopii zapasowej) do pudełka będącego radiem Thread, czeka na dołączenie
    do sieci i przekazuje ten sam dataset kontrolerowi Matter."""
    from . import radios

    service = _radio_service(config_path)
    box_id = service.store.thread_radio
    if box_id is None:
        raise radios.RadioError("żadne pudełko nie jest radiem Thread - wybierz je w panelu (zakładka Radia)")
    info = radios.parse_dataset(dataset)
    if not info.complete:
        raise radios.RadioError(radios.ERRORS["incomplete_dataset"])
    service.check_dataset_target(box_id)
    client = service.client(box_id)
    if if_empty and await client.dataset() not in (None, dataset.lower()):
        raise radios.RadioError("pudełko ma inną sieć Thread - zastąpienie wymaga potwierdzenia w panelu")
    result = await client.set_dataset(dataset.lower())
    print(f"Dataset wysłany do {service.name_of(box_id)} ({'zmieniony' if result.get('changed') else 'bez zmian'}).")
    role = await service._wait_attached(box_id, info.ext_panid)
    print(f"Pudełko w sieci {radios.describe_dataset(info)}, rola {role}.")
    async with MatterClient(url) as client:
        await client.command("set_thread_dataset", dataset=dataset.lower())
    print("Dataset Thread zapisany w matter-server.")


async def _radio_status(config_path: str) -> int:
    """Stan radia Thread (pudełka) i trasy hosta do sieci Thread; kod 0 = pudełko w sieci i trasa jest."""
    service = _radio_service(config_path)
    box_id = service.store.thread_radio
    if box_id is None:
        print("Radio Thread: brak pudełka (bramka używa dongla USB z otbr albo jeszcze nie wybrano radia).")
        return 3
    status = await service.refresh_status(box_id) or {}
    thread = status.get("thread") or {}
    print(f"Radio Thread: {service.name_of(box_id)} ({box_id}), adres {(service.address_of(box_id) or ('?',))[0]}")
    if not status:
        print(f"  nie odpowiada: {service.status_error.get(box_id)}")
        return 1
    print(f"  firmware {status.get('fw')} ({status.get('chip')}), rola {thread.get('role')}, "
          f"sieć „{thread.get('network_name')}” kanał {thread.get('channel')}, OMR {thread.get('omr_prefix') or '-'}")
    route = service.route_check() or {}
    print(f"  trasa hosta: {route.get('message')}")
    for fix in route.get("fix") or []:
        print(f"    - {fix}")
    attached = thread.get("role") in ("child", "router", "leader")
    return 0 if attached and route.get("level") in ("ok", "warn") else 2


async def _commission(url: str, code: str, network_only: bool) -> None:
    # Parowanie przez Thread trwa długo - osobny, dłuższy limit czasu.
    async with MatterClient(url, command_timeout=300) as client:
        args: dict[str, Any] = {"code": code}
        if network_only:
            args["network_only"] = True
        node = await client.command("commission_with_code", **args)
    if isinstance(node, dict):
        print("Sparowano: " + _describe_node(node))
    else:
        print("Sparowano.")


def _import_esp(args: argparse.Namespace) -> int:
    """Import kopii bramki ESP (.m2s); 0 - zapisano albo próba bez zapisu, 3 - import niemożliwy (nic nie zapisano)."""
    from . import esp_import

    root = Path(args.output_root)
    try:
        data = Path(args.file).read_bytes()
    except OSError as err:
        print(f"Błąd: nie można odczytać {args.file}: {err.strerror or err}", file=sys.stderr)
        return 2
    devices_yaml = root / "config" / "devices.yaml"
    existing = devices_yaml.read_text(encoding="utf-8") if devices_yaml.exists() else None
    plan = esp_import.build_plan(
        data, existing_devices_yaml=existing, include_wifi=args.with_wifi, network_only=args.network_only,
    )
    matter_dir = root / "data" / "matter"
    if plan.ok and matter_dir.is_dir() and any(p.name != "logs" for p in matter_dir.iterdir()):
        # Kontroler z własnym CA pominąłby migrację (LegacyDataInjector: „Storage already holds a controller CA”).
        plan.problems.append("kontroler Matter ma już dane (data/matter) - import wymaga pustego katalogu "
                             "(host/import-esp.sh przenosi go na bok)")
    taken = esp_import.existing_targets(plan, root) if plan.ok else []
    if taken and not args.replace:
        plan.problems.append("pliki już istnieją: " + ", ".join(taken) + " (--replace je zastąpi)")
    print(plan.text(), end="")
    if not plan.ok:
        for problem in plan.problems:
            print(f"Błąd: {problem}", file=sys.stderr)
        return 3
    if args.dry_run:
        print("Próba (--dry-run): nic nie zapisano.")
        return 0
    written = esp_import.write_plan(plan, root, replace=args.replace)
    summary = esp_import.PlanFile("data/esp-import/summary.txt", plan.text().encode())
    esp_import.write_plan(dataclasses.replace(plan, files=[summary]), root, replace=True)
    print(f"Zapisano {len(written)} plików w {root}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="m2s-bridge", description=__doc__)
    parser.add_argument(
        "--config",
        default=os.environ.get("M2S_CONFIG", DEFAULT_CONFIG),
        help=f"plik mapowania urządzeń (domyślnie {DEFAULT_CONFIG} lub $M2S_CONFIG)",
    )
    parser.add_argument(
        "--matter-url",
        default=os.environ.get("M2S_MATTER_URL"),
        help="adres WebSocket matter-server (domyślnie z pliku konfiguracyjnego)",
    )
    parser.add_argument("--log-level", default=os.environ.get("M2S_LOG_LEVEL", "INFO"))
    parser.add_argument("--version", action="version", version=f"m2s-bridge {describe()}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("run", help="uruchom łącznik (domyślne)")

    gen = sub.add_parser("gen-supla-config", help="wygeneruj supla-device.yaml z devices.yaml")
    gen.add_argument("--output", default=DEFAULT_SUPLA_OUTPUT)
    gen.add_argument("--server", default=os.environ.get("SUPLA_SERVER"), help="lub $SUPLA_SERVER, puste dla automatycznego wyboru SUPLA Cloud")
    gen.add_argument("--mail", default=os.environ.get("SUPLA_MAIL"), help="lub $SUPLA_MAIL")
    gen.add_argument(
        "--force",
        action="store_true",
        help="pomiń kontrolę trwałości kanałów (tylko po usunięciu urządzenia z SUPLA Cloud)",
    )

    sub.add_parser("nodes", help="wypisz węzły sparowane w matter-server")

    diag = sub.add_parser("diagnostics", help="wypisz zrzut diagnostyczny węzła (JSON)")
    diag.add_argument("node_id", type=int)
    diag.add_argument("--full", action="store_true", help="bez usuwania numeru seryjnego i danych sieci")

    dataset = sub.add_parser("set-thread-dataset", help="przekaż dataset Thread do matter-server")
    dataset.add_argument("dataset", nargs="?", help="hex z `ot-ctl dataset active -x`; „-” - ze standardowego wejścia; bez argumentu - pytanie")

    wifi_cmd = sub.add_parser(
        "set-wifi-credentials", help="zapisz sieć Wi-Fi dla urządzeń Matter over Wi-Fi i przekaż ją do matter-server"
    )
    wifi_cmd.add_argument("ssid", nargs="?", help="nazwa sieci; bez argumentu - pytanie. Hasło zawsze z pytania")
    wifi_cmd.add_argument("--remove", action="store_true", help="usuń zapisaną sieć z łącznika i z matter-server")

    backup = sub.add_parser(
        "energy-backup", help="spójna kopia bazy historii energii (dla host/backup.sh, także przy działającym łączniku)"
    )
    backup.add_argument("target", help="plik kopii, np. /data/energy-backup.db")

    zb_backup = sub.add_parser(
        "zigbee-backup", help="spójna kopia bazy sieci Zigbee (dla host/backup.sh, także przy działającym łączniku)"
    )
    zb_backup.add_argument("target", help="plik kopii, np. /zigbee/zigbee-backup.db")
    checkpoint = sub.add_parser("zigbee-checkpoint", help="dla host/switch-radio.sh po zatrzymaniu usługi bridge")
    checkpoint.add_argument("--arm", action="store_true", help="zabezpiecz sieć na podstawie zapisanej kopii bez łączenia z radiem")

    serial_cmd = sub.add_parser(
        "serial-tcp", help="port szeregowy radia jako gniazdo TCP dla serwera Ziggurat (bez resetu przy otwarciu)"
    )
    serial_cmd.add_argument("--device", default="/dev/zigbee-rcp")
    serial_cmd.add_argument("--baudrate", type=int, default=460800)
    serial_cmd.add_argument("--listen", default="127.0.0.1:6638", help="host:port (domyślnie 127.0.0.1:6638)")
    serial_cmd.add_argument("--no-reset", action="store_true", help="bez impulsu resetu radia po otwarciu portu")

    link_cmd = sub.add_parser(
        "radio-link", help="pudełko radiowe Zigbee (strumień Spinel przez TLS) jako gniazdo TCP dla serwera Ziggurat"
    )
    link_cmd.add_argument("--radios", default="/config/radios.json", help="plik pudełek łącznika (tylko odczyt)")
    link_cmd.add_argument("--listen", default="127.0.0.1:6638", help="host:port (domyślnie 127.0.0.1:6638)")

    radio_ds = sub.add_parser(
        "radio-dataset", help="dataset Thread pudełka radiowego: wypisz (dla host/backup.sh) albo wyślij (--set)"
    )
    radio_ds.add_argument(
        "--set", action="store_true",
        help="czytaj dataset (hex) ze standardowego wejścia, wyślij do pudełka i do matter-server",
    )
    radio_ds.add_argument("--if-empty", action="store_true", help="przy --set nie zastępuj innej sieci Thread")
    sub.add_parser("radio-status", help="stan pudełka - radia Thread i trasy hosta do sieci Thread")
    from . import radio_transfer

    switch = sub.add_parser("radio-transfer", help="operacje host/switch-radio.sh")
    switch.add_argument("action", choices=radio_transfer.ACTIONS)

    sub.add_parser(
        "factory-channels",
        help="stan początkowy z zachowaną tożsamością SUPLA: kanały devices.yaml jako wolne (dla host/factory-reset.sh)",
    )

    imp = sub.add_parser(
        "import-esp", help="przenieś kopię bramki ESP (.m2s): kanały i tożsamość SUPLA, kontroler Matter, sieć Thread"
    )
    imp.add_argument("file", help="plik kopii z panelu bramki ESP")
    imp.add_argument("--dry-run", action="store_true", help="tylko sprawdź i pokaż podsumowanie, nic nie zapisuj")
    imp.add_argument(
        "--output-root", default=os.environ.get("M2S_IMPORT_ROOT", "."),
        help="katalog projektu z config/ i data/ (domyślnie $M2S_IMPORT_ROOT albo bieżący)",
    )
    imp.add_argument("--replace", action="store_true", help="zastąp istniejące pliki docelowe (host/import-esp.sh)")
    mode = imp.add_mutually_exclusive_group()
    mode.add_argument(
        "--network-only", action="store_true",
        help="tylko sieć Thread i sparowane urządzenia Matter, bez konta SUPLA, kanałów i automatyzacji",
    )
    mode.add_argument(
        "--with-wifi", action="store_true",
        help="zapisz sieć Wi-Fi bramki jako sieć dla urządzeń Matter over Wi-Fi (config/wifi.json)",
    )

    commission = sub.add_parser("commission", help="sparuj urządzenie kodem (MT:… albo numerycznym)")
    commission.add_argument("code", nargs="?", help="bez argumentu - pytanie (kod nie trafi do historii powłoki)")
    commission.add_argument(
        "--network-only",
        action="store_true",
        help="bez Bluetootha: urządzenie jest już w sieci (udostępnione z innej aplikacji)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log_format = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=args.log_level.upper(), format=log_format)
    logs.install(log_format)  # kopia w pamięci dla zakładki „Logi” panelu
    command = args.command or "run"
    try:
        if command == "run":
            asyncio.run(_run(_load_or_default(args.config), args.config))
        elif command == "gen-supla-config":
            server, mail = args.server or "", args.mail or ""
            account = Path(args.output).parent / "account.json"
            if not mail and account.exists():
                # konto wpisane w panelu WWW
                import json

                saved = json.loads(account.read_text(encoding="utf-8"))
                server, mail = server or str(saved.get("server", "")), mail or str(saved.get("mail", ""))
            path = write_supla_config(load_config(args.config), args.output, server, mail, args.force)
            print(f"Zapisano {path}")
        elif command == "nodes":
            asyncio.run(_nodes(_matter_url(args)))
        elif command == "diagnostics":
            asyncio.run(_diagnostics(_matter_url(args), args.node_id, args.full))
        elif command == "set-thread-dataset":
            # „-”: dataset ze standardowego wejścia (skrypty hosta - sekret nie trafia do argumentów procesu).
            value = sys.stdin.readline(4096) if args.dataset == "-" else args.dataset or getpass.getpass("Dataset Thread (hex): ")
            asyncio.run(_set_thread_dataset(_matter_url(args), value.strip()))
        elif command == "set-wifi-credentials":
            path = Path(args.config).parent / wifi.WIFI_FILE_NAME
            try:
                asyncio.run(_set_wifi(_matter_url(args), path, args.ssid, args.remove))
            except OSError as err:
                raise wifi.WifiError(f"nie można zapisać {path}: {err.strerror or err}") from None
        elif command == "energy-backup":
            data_dir = energy.data_dir_from_env()
            if data_dir is None:
                raise ValueError("brak katalogu danych (M2S_DATA_DIR)")
            try:
                energy.backup_file(data_dir / energy.DB_NAME, Path(args.target))
            except (OSError, sqlite3.Error) as err:
                print(f"Błąd: kopia historii energii: {err}", file=sys.stderr)
                return 1
            print(f"Zapisano {args.target}")
        elif command == "zigbee-backup":
            from .zigbee_model import settings_from_env

            source = Path(settings_from_env().data_dir) / "zigbee.db"
            try:
                energy.backup_file(source, Path(args.target))
            except (OSError, sqlite3.Error) as err:
                print(f"Błąd: kopia bazy sieci Zigbee: {err}", file=sys.stderr)
                return 1
            print(f"Zapisano {args.target}")
        elif command == "zigbee-checkpoint":
            from . import zigbee_transfer

            try:
                asyncio.run(zigbee_transfer.prepare(args.config, arm=args.arm))
            except Exception as err:  # wyjątki sterownika mogą zawierać dane sieci
                print(f"Błąd kontroli koordynatora ({type(err).__name__}). Sprawdź sieć, kopię i parowanie.",
                      file=sys.stderr)
                return 1
        elif command == "serial-tcp":
            from .serial_tcp import main as serial_main

            return serial_main(args.device, args.baudrate, args.listen, not args.no_reset)
        elif command == "radio-link":
            from .box_link import main as link_main

            return link_main(args.radios, args.listen)
        elif command == "radio-transfer":
            try:
                asyncio.run(radio_transfer.run(args.action, _radio_service(args.config), _matter_url(args)))
            except radio_transfer.TransferError as err:
                print(f"Błąd zmiany radia: {err}", file=sys.stderr)
                return 1
            except Exception as err:  # odpowiedzi serwera i treść danych sieci są prywatne
                print(f"Błąd zmiany radia ({type(err).__name__})", file=sys.stderr)
                return 1
        elif command in ("radio-dataset", "radio-status"):
            from .radios import RadioError

            try:
                if command == "radio-status":
                    return asyncio.run(_radio_status(args.config))
                if args.set:
                    value = sys.stdin.readline().strip() if not sys.stdin.isatty() else getpass.getpass("Dataset Thread (hex): ")
                    asyncio.run(_radio_dataset_set(args.config, _matter_url(args), value.strip(), if_empty=args.if_empty))
                elif args.if_empty:
                    raise RadioError("--if-empty wymaga --set")
                else:
                    asyncio.run(_radio_dataset_get(args.config))
            except RadioError as err:
                print(f"Błąd: {err}", file=sys.stderr)
                return 1
        elif command == "import-esp":
            return _import_esp(args)
        elif command == "factory-channels":
            from .config import save_config
            from .maintenance import factory_channels

            if not Path(args.config).exists():
                print(f"Brak {args.config} - nic do zmiany")
                return 0
            config = factory_channels(load_config(args.config))
            save_config(config, args.config)
            print(f"Zapisano {args.config}: kanałów zostało {len(config.devices)}, wszystkie bez urządzeń")
        elif command == "commission":
            code = args.code or getpass.getpass("Kod parowania: ")
            asyncio.run(_commission(_matter_url(args), code.strip(), args.network_only))
    except (ConfigError, ChannelConflictError, ValueError) as err:
        print(f"Błąd konfiguracji: {err}", file=sys.stderr)
        return 2
    except wifi.WifiError as err:
        print(f"Błąd: {err}", file=sys.stderr)
        return 2
    except (MatterConnectionError, MatterError) as err:
        print(f"Błąd: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

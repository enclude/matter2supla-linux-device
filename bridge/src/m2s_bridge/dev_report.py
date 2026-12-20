# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Strona `/dev` panelu: przegląd stanu bramki, dane diagnostyczne i podgląd dzienników na żywo.

Odpowiednik strony `/dev` panelu bramki ESP (ten sam autor): jeden tekst ze znacznikiem zgłoszenia,
który przyjmuje usługa zgłoszeń strony wgrywania (`webflasher/diag/diag_server.py`, `POST /api/diag`).
Wszystko powstaje w łączniku i przechodzi przez `redact.Redactor` (sekrety zawsze, dane prywatne przy
anonimizacji), zanim trafi do przeglądarki. Łącznik sam niczego nie wysyła - zgłoszenie i podgląd na żywo
wysyła przeglądarka, po kliknięciu i potwierdzeniu.

Do tekstu nie trafiają: hasła, tokeny, klucze, dataset Thread, kody parowania, numery seryjne w postaci
jawnej (tylko przy wyłączonej anonimizacji), dane z plików kontrolera poza końcówką jego dziennika.
"""

from __future__ import annotations

import collections
import importlib.metadata
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import socket
import time
from typing import Any

from . import logs
from .config import NO_CHANNEL, ieee_of, is_zigbee
from .diagnostics import build_diagnostics
from .redact import Redactor
from .supla_config import ChannelConflictError, load_lock
from .version import current_revision, current_version, describe

log = logging.getLogger(__name__)

# Strona wgrywania z usługą zgłoszeń i podglądu na żywo - ten sam adres co FLASHER w host/wizard.sh.
DIAG_SITE = "https://matter2supla.zjawa.tech"
DIAG_UPLOAD = DIAG_SITE + "/api/diag"
LIVE_SEND = DIAG_SITE + "/api/live/send"
LIVE_END = DIAG_SITE + "/api/live/end"
LIVE_VIEW = DIAG_SITE + "/podglad.html#"
MARKER = "=== Matter2Supla Linux: dane diagnostyczne ==="   # MARKER w diag_server.py
REPORT_MAX_BYTES = 480 * 1024   # usługa przyjmuje do 512 KB (DIAG_MAX_BODY), zapas na opis problemu
LOG_LINES = 1000
LIVE_MAX_LINES = 200            # wierszy łącznika na jedno zapytanie podglądu
LIVE_MAX_LINE = 1000            # dłuższe wiersze są przycinane (przeglądarka dzieli wysyłkę na części do 48 KB)
LIVE_SESSIONS = 8
LIVE_SESSION_TTL = 2 * 3600 + 600   # jak LIVE_MAX_AGE + LIVE_IDLE usługi
LIVE_ID = re.compile(r"[0-9a-f]{16,64}")
DEBUG_MAX_SEC = 30 * 60         # szczegółowy dziennik wraca sam do poziomu startowego po 30 min
LIBRARIES = ("aiohttp", "aiomqtt", "websockets", "cryptography", "zeroconf", "Pillow", "zxing-cpp", "PyYAML",
             "zha", "zha-quirks", "zigpy", "zigpy-znp", "bellows", "zigpy-ziggurat", "pyserial")
# Zmienne środowiska łącznika pokazywane w danych (wartości i tak przechodzą przez ukrywanie).
ENV_HIDDEN = re.compile(r"PASSWORD|TOKEN|SECRET|_KEY$|AUTH", re.I)
# Klucze, których wartości nigdy nie trafiają do tekstu (widoki panelu ich nie mają - to druga linia obrony).
SECRET_KEY = re.compile(r"token|password|secret|dataset|psk|network_?key|authkey|credential|_hint$", re.I)

STARTED = time.time()
_STARTED_MONO = time.monotonic()


# --- pomocnicze -------------------------------------------------------------------------------------------

def _safe(value: Any) -> Any:
    """Kopia widoku bez kluczy z sekretami (rekurencyjnie)."""
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items() if not SECRET_KEY.search(str(k))}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    return value


def _json(value: Any) -> str:
    return json.dumps(_safe(value), ensure_ascii=False, sort_keys=True, default=str)


def _yes(value: Any) -> str:
    return "tak" if value else "nie"


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, sec = divmod(rest, 60)
    return (f"{days} d " if days else "") + f"{hours:02d}:{minutes:02d}:{sec:02d}"


def _when(stamp: Any) -> str | None:
    if not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or stamp <= 0:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))


def _versions() -> str:
    found = []
    for name in LIBRARIES:
        try:
            found.append(f"{name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            continue
    return ", ".join(found)


def _memory_kb() -> int | None:
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _disk(path: str) -> str | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return f"{path}: wolne {usage.free // (1024 * 1024)} MB z {usage.total // (1024 * 1024)} MB"


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]").split("%")[0])
        return True
    except ValueError:
        return False


def node_summary(node_id: int, node: dict[str, Any]) -> dict[str, Any]:
    """Producent, model, wersja i klastry węzła - bez numeru seryjnego i danych sieci."""
    summary = build_diagnostics(node_id, node)["summary"]
    return {
        "vendor": summary.get("vendor"), "product": summary.get("product"),
        "vendor_id": summary.get("vendor_id"), "product_id": summary.get("product_id"),
        "software": summary.get("software_version"), "clusters": summary.get("clusters_by_endpoint"),
        "available": bool(node.get("available")),
    }


# --- poznawanie wartości do ukrycia ------------------------------------------------------------------------

_TREE_TAGS = {
    "ssid": "sieć Wi-Fi", "wifi_ssid": "sieć Wi-Fi", "controller_ssid": "sieć Wi-Fi",
    "network_name": "sieć Thread", "networkname": "sieć Thread",
    "pan_id": "PAN ID", "panid": "PAN ID",
    "ext_panid": "id", "extended_pan_id": "id", "extpanid": "id",
    "hostname": "host", "host": "host", "instance": "host",
    "fingerprint": "id", "expected": "id", "registered_for": "id", "cert_sha256": "odcisk",
    "compressed_fabric_id": "fabric", "fabric_id": "fabric",
}


def _learn_tree(redactor: Redactor, value: Any, key: str = "") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _learn_tree(redactor, v, str(k).lower())
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _learn_tree(redactor, item, key)
        return
    if key in ("ieee", "coordinator_ieee"):
        redactor.learn_ieee(value)
    elif key in ("serial", "serial_number", "serialnumber"):
        redactor.learn_serial(value)
    elif key in _TREE_TAGS and value not in (None, "", 0, 1) and not isinstance(value, bool):
        if key in ("host", "instance") and isinstance(value, str) and _is_ip(value):
            return
        if key == "fabric_id" and isinstance(value, int) and value < 1000:
            return   # numer fabric (np. 1) nic nie zdradza, a pasowałby do każdej jedynki
        redactor.learn(value, _TREE_TAGS[key])


def redactor_for(manager: Any, anonymize: bool, panel_password: str | None = None,
                 redactor: Redactor | None = None) -> Redactor:
    """Redactor z sekretami i wartościami prywatnymi poznanymi z bieżącego stanu bramki."""
    r = redactor or Redactor(anonymize)
    config = manager.config
    for secret in (panel_password, config.mqtt.password, getattr(manager.radios.store, "thread_dataset", None)):
        r.add_secret(secret)
    for id_, saved in getattr(getattr(manager, "midea", None), "saved", {}).items():
        if saved.keys:
            r.add_secret(saved.keys.token)
            r.add_secret(saved.keys.key)
        if anonymize:
            r.learn(id_, "id klimatyzatora")
            r.learn_name(saved.name)
    if not anonymize:
        return r
    for value in (manager._supla_server, os.environ.get("SUPLA_SERVER")):
        r.learn(value, "serwer SUPLA")
    for value in (manager._supla_mail, os.environ.get("SUPLA_MAIL")):
        r.learn(value, "e-mail")
    names = {socket.gethostname(), socket.getfqdn(), config.web.host}
    names |= {n.strip() for n in os.environ.get("M2S_WEB_HOSTS", "").split(",") if n.strip()}
    for name in names:
        if name and not _is_ip(name) and name not in ("localhost", "0.0.0.0"):
            r.learn(name, "host")
            r.learn(name.split(".")[0], "host")
    info = manager.server_info or {}
    _learn_tree(r, {k: info.get(k) for k in ("wifi_ssid", "compressed_fabric_id", "fabric_id")})
    wifi = getattr(manager, "_wifi", None)
    if wifi is not None:
        r.learn(wifi.ssid, "sieć Wi-Fi")
    try:
        _learn_tree(r, manager.radios.view())
        for box_id in set(manager.radios.boxes) | set(manager.radios.store.radios):
            r.learn(box_id, "id pudełka")
    except Exception as err:  # noqa: BLE001 - dane do ukrycia zbierane najlepiej jak się da
        log.debug("dev: radia: %s", err)
    _learn_tree(r, manager.zigbee_view())
    _learn_tree(r, manager.identity_view())
    try:
        lock = load_lock(manager.supla_output) if manager.supla_output else None
    except ChannelConflictError:
        lock = None
    if lock is not None and lock.registered_for:
        r.learn(lock.registered_for, "id")
    for dev in config.devices:
        r.learn_name(dev.caption)
        if dev.midea_id:
            r.learn(dev.midea_id, "id klimatyzatora")
            r.learn_name(dev.name, "kanał Midea")
        if is_zigbee(dev.node_id):
            r.learn_ieee(ieee_of(dev.node_id))
    for _, _, name in config.names:
        r.learn_name(name)
    for node_id, node in manager.core.nodes.items():
        if is_zigbee(node_id):
            r.learn_ieee(ieee_of(node_id))
        attrs = node.get("attributes") or {}
        for path in ("0/40/15", "0/40/18"):
            r.learn_serial(attrs.get(path))
        for path in ("0/40/5", "0/40/6"):
            r.learn_name(attrs.get(path))
    try:
        for remote in manager.remotes.view(manager.core.nodes).get("remotes", []):
            r.learn_name(remote.get("name"))
    except Exception as err:  # noqa: BLE001
        log.debug("dev: piloty: %s", err)
    try:
        r.learn_name(manager.notify.account.device)
        for rule in manager.notify.settings.rules:
            r.learn_name(getattr(rule, "text", None))
    except AttributeError:
        pass
    return r


# --- przegląd (strona i pierwsza część raportu) -------------------------------------------------------------

def overview(manager: Any, panel: dict[str, Any]) -> list[dict[str, Any]]:
    """Sekcje przeglądu: [{"title", "rows": [[nazwa, wartość], ...]}]. Bez sekretów; dane prywatne
    są tu jawne (strona dla zalogowanego właściciela) - raport do wysłania przechodzi przez Redactor."""
    info = manager.server_info or {}
    updates = manager.updates.info()
    sections: list[dict[str, Any]] = []

    load = None
    try:
        load = " / ".join(f"{v:.2f}" for v in os.getloadavg())
    except OSError:
        pass
    memory = _memory_kb()
    bridge_logger = logging.getLogger("m2s_bridge")
    level = logging.getLevelName(bridge_logger.getEffectiveLevel())
    if panel.get("debug_until"):
        level += f" (szczegółowy do {time.strftime('%H:%M', time.localtime(panel['debug_until']))})"
    sections.append({"title": "Łącznik", "rows": [
        ["wersja", describe()],
        ["wydanie obrazu", current_version()],
        ["rewizja", (current_revision() or "")[:12] or "(budowa lokalna)"],   # pełne 40 znaków wyglądałoby jak klucz
        ["najnowsze wydanie na GitHubie", updates.get("latest") or "nie sprawdzono"],
        ["uruchomiony", f"{_when(STARTED)}, czas pracy {_duration(time.monotonic() - _STARTED_MONO)}"],
        ["Python", f"{platform.python_version()} ({platform.python_implementation()})"],
        ["system (kontener)", f"{platform.system()} {platform.release()}, {platform.machine()}"],
        ["pamięć łącznika", f"{memory // 1024} MB" if memory else "?"],
        ["obciążenie hosta (1/5/15 min)", load or "?"],
        ["dysk", "; ".join(d for d in (_disk("/config"), _disk("/data")) if d) or "?"],
        ["strefa czasowa", os.environ.get("TZ") or "/".join(time.tzname)],
        ["poziom dziennika łącznika", level],
        ["biblioteki", _versions()],
    ]})

    matter_nodes = sum(1 for n in manager.core.nodes if not is_zigbee(n))
    sections.append({"title": "Kontroler Matter", "rows": [
        ["połączenie", "połączony" if manager.core.matter is not None else "brak połączenia"],
        ["adres", manager.config.matter.url],
        ["wersja", info.get("sdk_version") or "?"],
        ["schemat", str(info.get("schema_version", "?")) + (f" (najstarszy obsługiwany {info['min_supported_schema_version']})"
                                                         if info.get("min_supported_schema_version") is not None else "")],
        ["fabric", f"{info.get('fabric_id')}, skrócony identyfikator {info.get('compressed_fabric_id')}"],
        ["dataset Thread w kontrolerze", _yes(info.get("thread_credentials_set"))],
        ["sieć Wi-Fi w kontrolerze", (info.get("wifi_ssid") or "tak") if info.get("wifi_credentials_set") else "nie"],
        ["Bluetooth", "telefon (tryb pośrednika)" if info.get("ble_proxy_enabled")
         else _yes(info.get("bluetooth_enabled"))],
        ["węzłów Matter", str(matter_nodes)],
        ["węzłów niedostępnych", str(sum(1 for n, v in manager.core.nodes.items()
                                         if not is_zigbee(n) and not v.get("available")))],
    ]})

    channels = manager.supla_channels_view()
    identity = manager.identity_view()
    conflict = channels.get("conflict")
    rows = [
        ["serwer", manager._supla_server or ("automatycznie (SUPLA Cloud)" if manager._supla_mail else "(brak)")],
        ["e-mail", manager._supla_mail or "(brak)"],
        ["rejestracja", (f"{channels.get('status_text')} (kod {channels.get('status')}, "
                         f"{_when(channels.get('status_time')) or '?'})") if channels.get("available")
         else "brak pliku stanu supla-device"],
        ["usuwanie kanałów w Cloud", f"{_yes(channels.get('deletion_enabled'))}, flagi wysłane: "
                                     f"{_yes(channels.get('flags_sent'))}"],
        ["tożsamość", f"{identity.get('state') or '?'}{', WSTRZYMANA' if identity.get('blocked') else ''}"],
        ["kanałów w konfiguracji", str(sum(1 for d in manager.config.devices if d.supla_channel != NO_CHANNEL))],
        ["wycofane numery", ", ".join(str(r["number"]) for r in channels.get("retired", [])) or "brak"],
        ["czekają na SUPLA Cloud", ", ".join(map(str, channels.get("awaiting_cloud", []))) or "brak"],
        ["wstrzymane nowe", ", ".join(map(str, channels.get("held", []))) or "brak"],
        ["konflikt kanałów", "brak" if not conflict else
         f"brak na serwerze {conflict['missing_on_server']}, brak w bramce {conflict['missing_on_device']}, "
         f"inny typ {conflict['invalid_type']}"],
    ]
    if manager.supla_error or manager.identity_error():
        rows.append(["błąd", manager.identity_error() or manager.supla_error])
    if channels.get("errors"):
        rows.append(["błędy plików", "; ".join(channels["errors"])])
    sections.append({"title": "SUPLA", "rows": rows})

    mqtt = manager.config.mqtt
    sections.append({"title": "MQTT", "rows": [
        ["połączenie", "połączony" if manager.mqtt is not None else "brak połączenia"],
        ["broker", f"{mqtt.host}:{mqtt.port}{' (z loginem)' if mqtt.username else ''}"],
        ["prefiks tematów", mqtt.topic_prefix],
        ["opublikowanych tematów", str(len(getattr(manager.core, "_published", {})))],
    ]})

    radios = manager.radios.view()
    boxes = radios.get("boxes") or []
    otbr = radios.get("otbr_network")
    zigbee = manager.zigbee_view()
    network = zigbee.get("network") or {}
    sections.append({"title": "Radia", "rows": [
        ["radio Thread", (f"pudełko {radios['thread_radio']}" if radios.get("thread_radio")
                          else "OTBR z donglem USB" if manager.thread_map.otbr_url else "brak")],
        ["sieć Thread (OTBR)", "brak" if not otbr else
         f"{otbr.get('network_name')}, kanał {otbr.get('channel')}, rozszerzony PAN ID {otbr.get('ext_panid')}"],
        ["pudełek radiowych", f"{len(boxes)} (wyszukiwanie: {(radios.get('discovery') or {}).get('state')})"],
        ["border routerów w sieci", str(len(radios.get("border_routers") or []))],
        ["Zigbee", "wyłączone" if not zigbee.get("enabled") else
         f"{zigbee.get('state')}, radio {zigbee.get('radio')}"
         + (f", kanał {network.get('channel')}, PAN ID {network.get('pan_id')}" if network else "")
         + (f", urządzeń {zigbee.get('devices')}" if zigbee.get("devices") is not None else "")
         + (f", błąd: {zigbee.get('error')}" if zigbee.get("error") else "")],
    ]})

    env = sorted((k, v[:12] if k == "M2S_BUILD_REVISION" else v) for k, v in os.environ.items()
                 if k.startswith("M2S_") and not ENV_HIDDEN.search(k))
    sections.append({"title": "Ustawienia", "rows": [
        ["panel", f"{manager.config.web.host}:{manager.config.web.port}, HTTPS: {panel.get('tls') or 'wyłączone'}, "
                  f"hasło: {_yes(panel.get('password'))}{'' if panel.get('password') else ' (tylko podgląd)'}"],
        ["devices.yaml", f"auto_add {manager.config.auto_add}, lights_as_channels {manager.config.lights_as_channels}, "
                         f"update_check {manager.config.update_check}, heartbeat_sec {manager.config.heartbeat_sec}, "
                         f"state_expiration_sec {manager.config.state_expiration_sec}"],
        ["zmienne M2S_", ", ".join(f"{k}={v}" for k, v in env) or "brak"],
    ]})
    return sections


def _render_sections(sections: list[dict[str, Any]]) -> list[str]:
    out = []
    for section in sections:
        out.append(f"\n=== {section['title']} ===")
        out.extend(f"{name}: {value}" for name, value in section["rows"])
    return out


# --- raport --------------------------------------------------------------------------------------------------

def _channels_text(manager: Any) -> list[str]:
    out = []
    for dev in sorted(manager.config.devices, key=lambda d: (d.supla_channel == NO_CHANNEL, d.supla_channel)):
        where = ""
        if dev.has_node:
            where = f", węzeł {dev.node_id}, endpoint {dev.endpoint}"
        elif dev.detached and dev.former_node_id is not None:
            where = f", odłączony (był węzeł {dev.former_node_id}, endpoint {dev.former_endpoint})"
        members = f", światła {' '.join(f'{n}/{e}' for n, e in dev.members)}" if dev.members else ""
        number = "bez kanału" if dev.supla_channel == NO_CHANNEL else f"kanał {dev.supla_channel}"
        out.append(f"{number}: {dev.type} ({dev.transport}), {dev.name}{where}{members}, nazwa \"{dev.caption or ''}\""
                   + (f", przejście {dev.transition / 10:g} s" if dev.transition is not None else ""))
    return out or ["(brak)"]


def _nodes_text(manager: Any) -> list[str]:
    out = []
    for node_id, node in sorted(manager.core.nodes.items()):
        s = node_summary(node_id, node)
        clusters = "; ".join(f"ep {ep}: {','.join(map(str, ids))}" for ep, ids in (s["clusters"] or {}).items())
        out.append(f"węzeł {node_id} ({'Zigbee' if is_zigbee(node_id) else 'Matter'}): {s['vendor'] or '?'} "
                   f"{s['product'] or '?'}, VID {s['vendor_id']}, PID {s['product_id']}, firmware {s['software'] or '?'}, "
                   f"{'dostępny' if s['available'] else 'NIEDOSTĘPNY'}; klastry: {clusters}")
    return out or ["(brak)"]


def _candidates_text(manager: Any) -> list[str]:
    out = []
    for c in manager.candidates():
        out.append(f"węzeł {c.get('node_id')}, endpoint {c.get('endpoint')}: {c.get('type') or '-'}, "
                   f"{'obsługiwany' if c.get('supported') else 'bez kanału'}"
                   + (f" ({c['reason']})" if c.get("reason") else ""))
    return out or ["(brak)"]


def _lock_text(manager: Any) -> list[str]:
    try:
        lock = load_lock(manager.supla_output) if manager.supla_output else None
    except ChannelConflictError as err:
        return [f"błąd blokady: {err}"]
    if lock is None:
        return ["(brak pliku blokady)"]
    channels = ", ".join(f"{n}:{v.get('type')}" for n, v in sorted(lock.channels.items()))
    retired = ", ".join(f"{n}:{v.get('type')}" for n, v in sorted(lock.retired.items()))
    return [
        f"kanały: {channels or 'brak'}",
        f"wycofane: {retired or 'brak'}",
        f"przyjęte przez serwer: {sorted(lock.registered)}, nowe: {sorted(lock.new)}, wstrzymywać nowe: {_yes(lock.hold_new)}",
        f"czekają na SUPLA Cloud: {sorted(lock.awaiting_cloud)}, flagi usuwania: {lock.channel_deletion}, "
        f"tożsamość rejestracji: {lock.registered_for or '?'}",
    ]


def _conflict_text(manager: Any) -> list[str]:
    report = getattr(manager.supla_watch, "report", None)
    if report is None:
        return ["(brak)"]
    return [
        f"czas: {_when(report.time) or report.time}, usuwanie kanałów: {_yes(report.deletion_enabled)}",
        f"bajty raportu: {' '.join(map(str, report.report[:128]))}",
        f"kanały bramki: {', '.join(f'{n}:{t}' for n, t in report.channels)}",
        f"brak na serwerze {report.missing_on_server}, brak w bramce {report.missing_on_device}, "
        f"inny typ {report.invalid_type}",
    ]


async def _thread_map_text(manager: Any) -> list[str]:
    try:
        data = await manager.thread_map_view(refresh=False)
    except Exception as err:  # noqa: BLE001 - mapa tylko dla informacji
        return [f"(nie odczytano: {err})"]
    out = []
    refresh = data.get("refresh") or {}
    br = data.get("border_router") or {}
    counts = f" (odczytane {refresh.get('read')}, nieudane {refresh.get('failed')})" if refresh.get("at") else ""
    out.append(f"ostatnie odświeżenie: {_when(refresh.get('at')) or 'brak'}{counts}; border router: "
               f"{'znaleziony' if br.get('found') else 'nie znaleziony'} ({br.get('source') or '-'})"
               + (f", błąd: {br['error']}" if br.get("error") else ""))
    for node in data.get("nodes") or []:
        out.append(f"{node.get('kind')} {node.get('short_address') or '?'}"
                   f"{' lider' if node.get('leader') else ''}{'' if node.get('available') else ' NIEDOSTĘPNY'}"
                   f", rola {node.get('role') or node.get('last_role') or '?'}, węzeł {node.get('node_id') or '-'}"
                   f", adres {node.get('address') or '?'}, rodzic {node.get('parent') or '-'}")
    links = data.get("links") or []
    for link in links[:200]:
        out.append(f"łącze {link.get('a')} - {link.get('b')}: jakość {link.get('quality_ab')}/{link.get('quality_ba')}, "
                   f"RSSI {link.get('rssi_ab')}/{link.get('rssi_ba')}{', rodzic' if link.get('child') else ''}")
    return out


def _automation_text(manager: Any) -> list[str]:
    try:
        view = manager.actions_view()
    except Exception as err:  # noqa: BLE001
        return [f"(nie odczytano: {err})"]
    remotes, rules, notify = view.get("remotes") or {}, view.get("rules") or {}, view.get("notify") or {}
    return [
        f"piloty: {len(remotes.get('remotes') or [])}",
        f"reguły: {len(rules.get('rules') or [])}, reguły progowe: {len(rules.get('level_rules') or [])}",
        f"powiadomienia Pushover: konto {_yes(notify.get('configured'))}, włączone {_yes(notify.get('enabled'))}, "
        f"reguł {len(notify.get('rules') or [])}, stan {_json(notify.get('status'))}"
        + (f", błąd {notify['error']}" if notify.get("error") else ""),
    ]


def _log_lines(manager: Any) -> tuple[list[str], list[str] | None]:
    bridge = logs.memory_log.raw_tail(LOG_LINES)
    matter = logs.file_tail(logs.matter_log_path(), LOG_LINES)
    return bridge, matter


async def build_report(manager: Any, panel: dict[str, Any], redactor: Redactor,
                       node_id: int | None = None, only_node: bool = False) -> str:
    """Pełny tekst danych diagnostycznych (po ukryciu). `node_id` - z dołączonym zrzutem atrybutów węzła;
    `only_node` - sam zrzut (jak „Wyślij sam zrzut” w bramce ESP)."""
    now = time.time()
    head = [
        MARKER,
        "źródło: panel bramki (Linux), strona /dev",
        f"utworzono: {time.strftime('%Y-%m-%d %H:%M:%S %Z', time.localtime(now))}",
        f"wersja łącznika: {describe()}",
        "ukrywanie danych prywatnych: " + ("tak" if redactor.anonymize_enabled else
                                            "NIE (hasła, klucze, tokeny i kody parowania usunięte zawsze)"),
    ]
    dump: list[str] = []
    if node_id is not None:
        data = manager.diagnostics(node_id)
        summary = data.get("summary") or {}
        dump = ["", "=== Zrzut urządzenia (do dopisania obsługi nowego typu) ===",
                f"węzeł {node_id}: {summary.get('vendor') or '?'} {summary.get('product') or '?'}, "
                f"VID {summary.get('vendor_id')}, PID {summary.get('product_id')}, firmware {summary.get('software_version') or '?'}; "
                f"pominięte ścieżki: {len(data.get('redacted_paths') or [])}",
                json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True, default=str)]
    if only_node:
        head.append("zawartość: sam zrzut urządzenia")
        return redactor.text("\n".join(head + dump) + "\n")

    body = _render_sections(overview(manager, panel))
    body += ["", "=== Kanały SUPLA ==="] + _channels_text(manager)
    body += ["", "=== Urządzenia (węzły) ==="] + _nodes_text(manager)
    body += ["", "=== Endpointy bez kanału i nieobsługiwane ==="] + _candidates_text(manager)
    body += ["", "=== Blokada kanałów SUPLA ==="] + _lock_text(manager)
    body += ["", "=== Ostatni raport konfliktu kanałów (supla-device) ==="] + _conflict_text(manager)
    radios = manager.radios.view()
    body += ["", "=== Pudełka radiowe ==="] + ([_json(box) for box in radios.get("boxes") or []] or ["(brak)"])
    body += ["border routery: " + _json(radios.get("border_routers")),
             "praca: " + _json(radios.get("job")), "trasa: " + _json(radios.get("route")),
             "sieć zapisana w bramce: " + _json(radios.get("saved_network"))]
    zigbee = manager.zigbee_view()
    body += ["", "=== Zigbee ===", _json({k: v for k, v in zigbee.items() if k not in ("joining",)})]
    body += ["", "=== Mapa sieci Thread (ostatnia) ==="] + await _thread_map_text(manager)
    body += ["", "=== Aktualizacje urządzeń ===", _json(manager.device_updates_view())]
    body += ["", "=== Sieć Wi-Fi dla urządzeń Matter ===", _json(manager.wifi_view())]
    body += ["", "=== Automatyka ==="] + _automation_text(manager)
    if manager.commission_state.get("message") or manager.commission_state.get("error"):
        body += ["", "=== Ostatnie parowanie ===", _json(manager.commission_state)]

    fixed = redactor.text("\n".join(head + body + dump) + "\n")
    bridge, matter = _log_lines(manager)
    budget = REPORT_MAX_BYTES - len(fixed.encode("utf-8")) - 400
    sections = [("Dziennik łącznika (najnowsze na końcu)", redactor.text("\n".join(bridge)).split("\n")),
                ("Dziennik kontrolera Matter (koniec pliku)",
                 redactor.text("\n".join(matter)).split("\n") if matter is not None
                 else ["(niedostępny - patrz zakładka Logi)"])]
    parts = [fixed]
    for index, (title, lines) in enumerate(sections):
        share = budget // (len(sections) - index)   # niewykorzystana część przechodzi na następny dziennik
        kept: collections.deque[str] = collections.deque()
        used = 0
        for line in reversed(lines):
            size = len(line.encode("utf-8")) + 1
            if used + size > share:
                break
            kept.appendleft(line)
            used += size
        budget -= used
        cut = f" (pominięto {len(lines) - len(kept)} starszych wierszy - limit rozmiaru)" if len(kept) < len(lines) else ""
        parts.append(f"\n=== {title}{cut} ===\n" + "\n".join(kept) + "\n")
    return "".join(parts)


# --- podgląd na żywo -------------------------------------------------------------------------------------

class LiveSessions:
    """Stan podglądu dzienników na żywo: dla każdej sesji przeglądarki jeden Redactor (stałe pseudonimy)."""

    def __init__(self) -> None:
        self._sessions: collections.OrderedDict[str, tuple[float, Redactor]] = collections.OrderedDict()

    def redactor(self, session: str, anonymize: bool) -> Redactor:
        now = time.monotonic()
        for key in [k for k, (t, _) in self._sessions.items() if now - t > LIVE_SESSION_TTL]:
            del self._sessions[key]
        key = f"{session}:{int(anonymize)}"
        entry = self._sessions.get(key)
        if entry is None:
            entry = (now, Redactor(anonymize))
            self._sessions[key] = entry
            while len(self._sessions) > LIVE_SESSIONS:
                self._sessions.popitem(last=False)
        self._sessions.move_to_end(key)
        return entry[1]


def live_chunk(redactor: Redactor, bridge_seq: int | None, matter_offset: int | None,
               with_matter: bool) -> dict[str, Any]:
    """Nowe wiersze dzienników od pozycji klienta (pierwsze wywołanie: ostatnie 100 wierszy łącznika
    i ok. 8 KB dziennika kontrolera), po ukryciu. Wiersze kontrolera z przedrostkiem `[matter] `."""
    if bridge_seq is None or bridge_seq < 0:
        bridge_seq = max(0, logs.memory_log.total - 100)
    seq, bridge, skipped = logs.memory_log.raw_since(bridge_seq, LIVE_MAX_LINES)
    lines = [("", line) for line in bridge]
    position = matter_offset
    if with_matter:
        path = logs.matter_log_path()
        if matter_offset is None or matter_offset < 0:
            try:
                start = max(0, path.stat().st_size - 8192)
            except OSError:
                start = 0
            result = logs.file_since(path, start, 16 * 1024)
            if result is not None and start > 0 and result[1]:
                result = (result[0], result[1][1:], False)   # pierwszy wiersz zwykle ucięty
        else:
            result = logs.file_since(path, matter_offset, 32 * 1024)
        if result is not None:
            position, matter, cut = result
            lines += [("[matter] ", line) for line in matter]
            skipped = skipped or cut
    out = []
    for prefix, line in lines:
        line = line if len(line) <= LIVE_MAX_LINE else line[:LIVE_MAX_LINE] + " [...]"
        out.append(prefix + redactor.text(line))
    return {"bridge": seq, "matter": position, "lines": out, "skipped": skipped}

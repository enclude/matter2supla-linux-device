# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Nazwy tematów MQTT - jedno miejsce wspólne dla łącznika i generatora konfiguracji SUPLA."""

from __future__ import annotations

from .config import DTSU, DTSU_TYPE, GROUP_TYPES, Device, ieee_of, is_zigbee
from .virtual import VIRTUAL_TYPES


def _base(prefix: str, dev: Device) -> str:
    if dev.type == DTSU_TYPE:
        return f"{prefix}/{DTSU}"
    if dev.midea_id:
        return f"{prefix}/midea/{dev.midea_id}/{dev.type}"
    if dev.type in GROUP_TYPES:
        # Grupa nie ma węzła; nazwa jest stała, więc tematy nie zmieniają się ze składem grupy.
        return f"{prefix}/group/{dev.name}"
    if dev.type in VIRTUAL_TYPES:
        # Kanał wirtualny (także wolny, `detached`): nazwa techniczna się nie zmienia, nawet po przejęciu kanału.
        return f"{prefix}/virtual/{dev.name}"
    if dev.detached:
        # Kanał odłączonego urządzenia: bez węzła, więc tematy od nazwy (stan zawsze „niedostępne”).
        return f"{prefix}/detached/{dev.name}"
    if is_zigbee(dev.node_id):
        # Urządzenie Zigbee: adres IEEE bez dwukropków (stały, nie zmienia się po ponownym parowaniu);
        # człon `zigbee` oddziela te tematy od numerycznych węzłów Matter.
        return f"{prefix}/zigbee/{ieee_of(dev.node_id).replace(':', '')}/{dev.endpoint}/{dev.type}"
    return f"{prefix}/{dev.node_id}/{dev.endpoint}/{dev.type}"


def state_topic(prefix: str, dev: Device) -> str:
    return f"{_base(prefix, dev)}/state"


def set_topic(prefix: str, dev: Device) -> str:
    return f"{_base(prefix, dev)}/set"


def command_topic(prefix: str, dev: Device) -> str:
    """Roleta na dwóch przekaźnikach: polecenia z panelu dla silnika czasowego w supla-device."""
    return f"{_base(prefix, dev)}/cmd"


def position_topic(prefix: str, dev: Device) -> str:
    """Roleta na dwóch przekaźnikach: pozycja raportowana przez supla-device (dla panelu)."""
    return f"{_base(prefix, dev)}/position"


def bridge_status_topic(prefix: str) -> str:
    return f"{prefix}/bridge/status"

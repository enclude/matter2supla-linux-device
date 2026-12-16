# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Roleta na dwóch przekaźnikach Matter (podwójny przekaźnik: endpoint "góra" i "dół").

Pozycję liczy silnik czasowy RollerShutter w rozszerzeniu MatterRelayCover po stronie
supla-device (supla-device/extensions/matter_relay_cover) - łącznik nie liczy czasu ruchu.
Łącznik raportuje stan przekaźników, wykonuje polecenia włączenia i wyłączenia każdego z nich
i sam też pilnuje blokady: nie włączy przekaźnika, dopóki drugi nie jest zgłoszony jako wyłączony.

Tematy `<prefix>/<węzeł>/<endpoint góra>/cover_relays/...` (zwykły tekst):

  state     `S U D` (łącznik -> supla-device, zachowany) - S: 1 = dostępne, -1 = niedostępne;
            U, D: przekaźnik góra / dół: 1 = włączony, 0 = wyłączony, -1 = nieznany.
            Niedostępne: `-1 -1 -1`.
  set       `UP ON` | `UP OFF` | `DOWN ON` | `DOWN OFF` (supla-device -> łącznik)
  cmd       `OPEN` | `CLOSE` | `STOP` | `0`-`100` (łącznik -> supla-device, bez retain) -
            polecenia z panelu; trafiają do silnika czasowego jak polecenia z SUPLA.
  position  `P D C T` (supla-device -> łącznik, bez retain, po zmianie i co 15 s) -
            P: pozycja 0 (otwarta) - 100 (zamknięta), -1 = nieznana; D: 0 = stoi, 1 = otwiera
            się, 2 = zamyka się; C: 1 = kalibracja w toku; T: 1 = czasy przejazdu ustawione
            w SUPLA Cloud. Tylko do pokazania w panelu.
"""

from __future__ import annotations

from typing import Any

RELAY_COVER_TYPE = "cover_relays"
UP, DOWN = "up", "down"
UNAVAILABLE_PAYLOAD = "-1 -1 -1"
# Raport pozycji przychodzi co 15 s; starszy oznacza, że supla-device (rozszerzenie) nie działa.
POSITION_FRESH_SEC = 60

_RELAYS = {"UP": UP, "DOWN": DOWN}
_SWITCH = {"ON": True, "OFF": False}


def _relay_value(value: bool | None) -> int:
    return -1 if value is None else int(value)


def payload(relays: tuple[bool | None, bool | None] | None) -> str:
    """Komunikat stanu `S U D`; None = urządzenie niedostępne."""
    if relays is None:
        return UNAVAILABLE_PAYLOAD
    return f"1 {_relay_value(relays[0])} {_relay_value(relays[1])}"


def parse_relay_command(text: str) -> tuple[str, bool] | None:
    """`UP ON` / `DOWN OFF` itd. -> ("up" | "down", włączyć?); None = błędna komenda."""
    words = text.strip().strip('"').upper().split()
    if len(words) != 2 or words[0] not in _RELAYS or words[1] not in _SWITCH:
        return None
    return _RELAYS[words[0]], _SWITCH[words[1]]


def parse_position(text: str) -> dict[str, Any] | None:
    """Raport `P D C T` z rozszerzenia; None = błędny."""
    try:
        values = [int(part) for part in text.split()]
    except ValueError:
        return None
    if len(values) != 4:
        return None
    position, direction, calibrating, times_set = values
    if not -1 <= position <= 100 or direction not in (0, 1, 2) or calibrating not in (0, 1) or times_set not in (0, 1):
        return None
    return {
        "position": position,
        "direction": direction,
        "calibrating": bool(calibrating),
        # Pozycja pośrednia ma sens dopiero, gdy silnik czasowy zna czasy przejazdu.
        "can_position": bool(times_set),
    }


def command_payload(command: str | int) -> str | None:
    """Polecenie dla tematu `cmd`: "open" / "close" / "stop" albo pozycja 0-100."""
    if command in ("open", "close", "stop"):
        return str(command).upper()
    if isinstance(command, int) and not isinstance(command, bool) and 0 <= command <= 100:
        return str(command)
    return None


def pick_endpoints(endpoints: list[int]) -> tuple[int, int] | None:
    """Dwa przekaźniki rolety: niższy endpoint = góra, następny = dół (jak w wersji ESP).

    Odwrotne podłączenie silnika poprawia się w SUPLA Cloud opcją odwróconego silnika.
    """
    ordered = sorted(set(endpoints))
    if len(ordered) < 2:
        return None
    return ordered[0], ordered[1]

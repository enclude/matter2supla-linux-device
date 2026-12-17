# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Okno godzinowe („tylko w godzinach od-do”, opcjonalnie w wybrane dni tygodnia).

Przeniesione z bramki ESP (m2s_window.h), te same pola i znaczenie:
- `start`: minuta doby 0..1439, należy do okna; `end`: minuta doby, już poza oknem,
- `end < start` = okno przez północ, `end == start` = cała doba,
- `days`: dni, w których okno się ZACZYNA (bit 0 = poniedziałek ... bit 6 = niedziela), 0x7F = codziennie;
  „pt 22:00-6:00” obejmuje sobotę do 6:00, a „pn-pt 22:00-6:00” nie obejmuje poniedziałku 0:00-6:00.

Czas: lokalny czas hosta (strefa ze zmiennej `TZ` albo z systemu), sprawdzany w chwili zdarzenia według
wskazania zegara ściennego - zmiana czasu letniego nie przesuwa okna. ESP ma stałą strefę polską.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

MINUTES_PER_DAY = 24 * 60
ALL_DAYS = 0x7F
DAY_NAMES = ("pn", "wt", "śr", "cz", "pt", "sb", "nd")
MIN_CLOCK_YEAR = 2025  # wcześniejsza data = zegar hosta nieustawiony (ESP: brak czasu z SNTP)
_TIME = re.compile(r"\s*(\d{1,2})(?:[:.](\d{2}))?\s*")


class WindowError(ValueError):
    pass


@dataclass(frozen=True)
class TimeWindow:
    start: int
    end: int
    days: int = ALL_DAYS

    def valid(self) -> bool:
        return 0 <= self.start < MINUTES_PER_DAY and 0 <= self.end < MINUTES_PER_DAY and 0 < self.days <= ALL_DAYS

    def length(self) -> int:
        """Długość w minutach: 1..1440."""
        length = (self.end - self.start) % MINUTES_PER_DAY
        return length or MINUTES_PER_DAY

    def contains(self, weekday: int, minute: int) -> bool:
        """Czy chwila (0 = poniedziałek ... 6 = niedziela, minuta doby) mieści się w oknie."""
        if not self.valid() or not 0 <= weekday <= 6 or not 0 <= minute < MINUTES_PER_DAY:
            return False
        length, yesterday = self.length(), (weekday + 6) % 7
        if self.days & (1 << weekday) and minute >= self.start and minute - self.start < length:
            return True  # okno zaczęte dziś
        return bool(self.days & (1 << yesterday)) and minute + MINUTES_PER_DAY - self.start < length  # zaczęte wczoraj

    def allows(self, moment: datetime) -> bool | None:
        """True / False; None, gdy zegar hosta nie jest ustawiony (okno wtedy nie przepuszcza)."""
        if moment.year < MIN_CLOCK_YEAR:
            return None
        return self.contains(moment.weekday(), moment.hour * 60 + moment.minute)

    def text(self) -> str:
        """Opis jak w ESP, np. „22:00-6:00, pn-pt”, „cała doba, sb, nd”, „7:30-8:00, codziennie”."""
        if not self.valid():
            return "okno uszkodzone"
        parts = ["cała doba" if self.start == self.end else f"{format_time(self.start)}-{format_time(self.end)}"]
        if self.days == ALL_DAYS:
            parts.append("codziennie")
            return ", ".join(parts)
        day = 0
        while day < 7:
            if not self.days & (1 << day):
                day += 1
                continue
            last = day
            while last + 1 < 7 and self.days & (1 << (last + 1)):
                last += 1
            if last - day >= 2:  # co najmniej trzy dni z rzędu: zakres
                parts.append(f"{DAY_NAMES[day]}-{DAY_NAMES[last]}")
            else:
                parts.extend(DAY_NAMES[day : last + 1])
            day = last + 1
        return ", ".join(parts)

    def as_dict(self) -> dict[str, int]:
        return {"from": self.start, "to": self.end, "days": self.days}


def format_time(minute: int) -> str:
    return f"{minute // 60}:{minute % 60:02d}"


def parse_time(value: Any) -> int:
    """Minuta doby z liczby minut albo tekstu „H”, „HH”, „H:MM”, „HH:MM” (także pola time); „24:00” = 0:00."""
    if isinstance(value, int) and not isinstance(value, bool):
        if 0 <= value < MINUTES_PER_DAY:
            return value
        raise WindowError("godzina poza zakresem doby")
    match = _TIME.fullmatch(str(value))
    if not match:
        raise WindowError(f"błędna godzina: {value!r} (np. 22:00)")
    hours, minutes = int(match.group(1)), int(match.group(2) or 0)
    if minutes > 59 or hours > 24 or (hours == 24 and minutes):
        raise WindowError(f"błędna godzina: {value!r}")
    return (hours % 24) * 60 + minutes


def parse_days(value: Any) -> int:
    """Dni jako maska bitowa (0x01 = pn ... 0x40 = nd) albo lista numerów 0..6 (0 = poniedziałek)."""
    if isinstance(value, bool):
        raise WindowError("błędne dni tygodnia")
    if isinstance(value, int):
        days = value
    elif isinstance(value, (list, tuple)):
        days = 0
        for day in value:
            if isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6:
                raise WindowError("dni tygodnia to liczby 0-6 (0 = poniedziałek)")
            days |= 1 << day
    else:
        raise WindowError("błędne dni tygodnia")
    if not 0 < days <= ALL_DAYS:
        raise WindowError("wybierz co najmniej jeden dzień tygodnia")
    return days


def parse_window(data: Any) -> TimeWindow | None:
    """Okno z JSON ({"from", "to", "days"}) albo None (brak okna)."""
    if data is None or data == {}:
        return None
    if not isinstance(data, dict):
        raise WindowError("błędne okno godzinowe")
    return TimeWindow(parse_time(data.get("from")), parse_time(data.get("to")), parse_days(data.get("days", ALL_DAYS)))


_zone: tzinfo | None = None


def local_now() -> datetime:
    """Czas lokalny hosta (strefa z `TZ`, jak wykresy energii; obraz ma bazę stref z pakietu tzdata)."""
    global _zone
    if _zone is None:
        from .energy import local_zone

        _zone = local_zone()
    return datetime.now(_zone)

"""Open call times with the team.

Slots are generated, not stored: 30-minute weekday slots in US Eastern business
hours for the next two weeks. A booking is a request the team confirms by email.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
SLOT_MINUTES = 30
OPEN_MINUTE = 9 * 60
CLOSE_MINUTE = 17 * 60
HORIZON_DAYS = 14
MIN_NOTICE = timedelta(hours=2)
NEXT_SLOT_COUNT = 6

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^\d{2}:\d{2}$")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True, slots=True)
class Slot:
    starts_at: datetime
    day: str
    time: str
    label: str


def _day_label(day: date) -> str:
    return f"{_WEEKDAYS[day.weekday()]}, {_MONTHS[day.month - 1]} {day.day}"


def _slot(starts_at: datetime) -> Slot:
    hour = starts_at.hour % 12 or 12
    meridiem = "AM" if starts_at.hour < 12 else "PM"
    return Slot(
        starts_at=starts_at,
        day=starts_at.date().isoformat(),
        time=f"{starts_at.hour:02d}:{starts_at.minute:02d}",
        label=f"{_day_label(starts_at.date())}, {hour}:{starts_at.minute:02d} {meridiem} ET",
    )


def today_label(now: datetime) -> str:
    """Today's date in Eastern time, for example `Thu, Nov 12, 2026`."""
    today = now.astimezone(EASTERN).date()
    return f"{_day_label(today)}, {today.year}"


def parse_day(value: object) -> date | None:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def open_slots(now: datetime, day: date | None = None) -> list[Slot]:
    """Open slots at the timezone-aware instant `now`.

    Without `day`, the next few open times. With `day`, every open time that day.
    """
    local_now = now.astimezone(EASTERN)
    earliest = local_now + MIN_NOTICE
    first = local_now.date()
    last = first + timedelta(days=HORIZON_DAYS)
    if day is not None:
        days = [day]
    else:
        days = [first + timedelta(days=offset) for offset in range(HORIZON_DAYS + 1)]
    slots: list[Slot] = []
    for current in days:
        if current < first or current > last or current.weekday() >= 5:
            continue
        for minute in range(OPEN_MINUTE, CLOSE_MINUTE, SLOT_MINUTES):
            starts_at = datetime(
                current.year,
                current.month,
                current.day,
                minute // 60,
                minute % 60,
                tzinfo=EASTERN,
            )
            if starts_at < earliest:
                continue
            slots.append(_slot(starts_at))
            if day is None and len(slots) == NEXT_SLOT_COUNT:
                return slots
    return slots


def find_open_slot(now: datetime, day: object, time_of_day: object) -> Slot | None:
    """The open, future slot at `day` (YYYY-MM-DD) and `time_of_day` (HH:MM Eastern), if any."""
    parsed = parse_day(day)
    if parsed is None or not isinstance(time_of_day, str) or not _TIME.fullmatch(time_of_day):
        return None
    return next((slot for slot in open_slots(now, parsed) if slot.time == time_of_day), None)

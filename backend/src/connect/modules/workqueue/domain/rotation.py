"""Automatic assignment by shift (3 December 2026): new work of a queue is given, in turn,
to the people on shift, while a person has the rotation running.

Any module's queue can use it; Intake's incoming faxes (`intake_fax`) are the first. A
shift says on which days and between which hours a person takes the queue's work, in the
rotation's time zone; a shift that ends before it starts runs past midnight. The rotation
gives each new item to the next person on shift after the one given the last item (round
robin, in the order of their names' ids so it never depends on who was added first).
Starting and stopping, each item given and each taken back, and each shift saved are kept
in the log. A person can still give an item to someone else by hand: the rotation only
chooses the first assignee.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.platform.common.errors import ValidationError

RotationAction = Literal["started", "stopped", "assigned", "released", "shift_saved"]
ROTATION_ACTIONS: tuple[RotationAction, ...] = (
    "started",
    "stopped",
    "assigned",
    "released",
    "shift_saved",
)
DEFAULT_TIME_ZONE = "America/New_York"
"""Until a person chooses the organization's own zone for the rotation."""
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_QUEUE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


@dataclass(frozen=True, slots=True)
class Shift:
    """When one person takes a queue's work."""

    id: UUID
    tenant_id: UUID
    queue: str
    user_id: UUID
    days: tuple[int, ...]
    """ISO weekdays: 1 is Monday, 7 is Sunday."""
    starts: time
    ends: time
    """Before `starts`: the shift runs past midnight into the next day."""
    active: bool = True
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def covers(self, at: datetime) -> bool:
        """On shift at this local time. A shift past midnight counts for the day it began."""
        if not self.active:
            return False
        now = at.time().replace(tzinfo=None)
        day = at.isoweekday()
        if self.starts < self.ends:
            return day in self.days and self.starts <= now < self.ends
        if now >= self.starts:
            return day in self.days
        yesterday = 7 if day == 1 else day - 1
        return now < self.ends and yesterday in self.days


@dataclass(frozen=True, slots=True)
class Rotation:
    tenant_id: UUID
    queue: str
    running: bool = False
    time_zone: str = DEFAULT_TIME_ZONE
    last_user_id: UUID | None = None
    started_at: datetime | None = None
    started_by: UUID | None = None
    stopped_at: datetime | None = None
    stopped_by: UUID | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class LogEntry:
    id: UUID
    tenant_id: UUID
    queue: str
    action: RotationAction
    at: datetime
    by: UUID | None = None
    """The person who did it; None for the rotation itself."""
    user_id: UUID | None = None
    """Who was given the item, whose item was taken back, or whose shift was saved."""
    record_id: UUID | None = None
    detail: str = ""


def clean_queue(queue: str, known: Iterable[str]) -> str:
    text = queue.strip().lower()
    if not _QUEUE.match(text) or text not in set(known):
        raise ValidationError("that queue does not take automatic assignment")
    return text


def clean_days(days: Sequence[int]) -> tuple[int, ...]:
    found = tuple(sorted(set(days)))
    if not found:
        raise ValidationError("choose at least one day of the shift")
    if any(day < 1 or day > 7 for day in found):
        raise ValidationError("a day is 1 (Monday) to 7 (Sunday)")
    return found


def clean_hours(starts: time, ends: time) -> tuple[time, time]:
    starts, ends = starts.replace(tzinfo=None), ends.replace(tzinfo=None)
    if starts == ends:
        raise ValidationError("a shift ends at another time than it starts")
    return starts, ends


def clean_time_zone(value: str) -> str:
    text = value.strip()
    try:
        ZoneInfo(text)
    except ZoneInfoNotFoundError, ValueError:
        raise ValidationError("choose a time zone such as America/New_York") from None
    return text


def local_time(at: datetime, time_zone: str) -> datetime:
    return at.astimezone(ZoneInfo(time_zone))


def on_shift(shifts: Iterable[Shift], at: datetime, time_zone: str) -> list[UUID]:
    """The people on shift at this moment, in a stable order."""
    local = local_time(at, time_zone)
    return sorted(
        {shift.user_id for shift in shifts if shift.covers(local)}, key=lambda person: person.int
    )


def next_person(people: Sequence[UUID], last: UUID | None) -> UUID | None:
    """Round robin: the person after the one given the last item, or the first."""
    if not people:
        return None
    if last is None or last not in people:
        if last is not None:
            later = [person for person in people if person.int > last.int]
            return later[0] if later else people[0]
        return people[0]
    return people[(people.index(last) + 1) % len(people)]


def days_text(days: Sequence[int]) -> str:
    return ", ".join(DAY_NAMES[day - 1] for day in days)

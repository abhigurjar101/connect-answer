"""When a contact prefers to be texted or called.

A contact may say when they like to hear from the client: from a time to a time, in their
own time zone, on some weekdays or every day. A care or marketing text or call outside
that window waits for its next start (as it waits out the quiet hours); a message the
contact asked for (transactional) and an email go at once. The client's quiet hours still
apply on top.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from connect.modules.messaging.domain.messages import clock, zone
from connect.platform.common.errors import ValidationError

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True, slots=True)
class ContactTimes:
    contact_id: UUID
    starts: str
    """HH:MM, the contact's own time."""
    ends: str
    """HH:MM; earlier than `starts` for a window across midnight."""
    days: tuple[int, ...] = ()
    """ISO weekdays (1 Monday to 7 Sunday) the window starts on; empty for every day."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def text(self) -> str:
        when = ", ".join(DAY_NAMES[d - 1] for d in self.days) if self.days else "Every day"
        return f"{when}, {self.starts} to {self.ends}"


def clean_contact_times(
    starts: str, ends: str, days: list[int] | tuple[int, ...]
) -> tuple[str, str, tuple[int, ...]]:
    try:
        begins, finishes = clock(starts), clock(ends)
    except ValidationError:
        raise ValidationError("give the times as HH:MM, such as 09:00") from None
    if begins == finishes:
        raise ValidationError("the times must start and end at different times")
    chosen = tuple(sorted(set(days)))
    if any(d < 1 or d > 7 for d in chosen):
        raise ValidationError("a weekday is 1 (Monday) to 7 (Sunday)")
    if len(chosen) == 7:
        chosen = ()
    return begins.strftime("%H:%M"), finishes.strftime("%H:%M"), chosen


def wait_for_contact(now: datetime, times: ContactTimes, time_zone: str) -> datetime | None:
    """None when `now` is inside one of the contact's windows. Otherwise when the next one
    starts, in UTC."""
    where = zone(time_zone)
    local = now.astimezone(where)
    begins, finishes = clock(times.starts), clock(times.ends)
    for offset in range(-1, 9):
        day = local.date() + timedelta(days=offset)
        if times.days and day.isoweekday() not in times.days:
            continue
        start = datetime.combine(day, begins, tzinfo=where)
        end_day = day if finishes > begins else day + timedelta(days=1)
        end = datetime.combine(end_day, finishes, tzinfo=where)
        if start <= local < end:
            return None
        if start > local:
            return start.astimezone(UTC)
    return None

"""The hours a patient may be messaged, in the client's time zone."""

from __future__ import annotations

import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.platform.common.errors import ValidationError

DEFAULT_TIME_ZONE = "America/New_York"
_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def clock(text: str) -> time:
    """`08:00` as a time. Refuses anything else."""
    found = _CLOCK.match(text.strip())
    if found is None:
        raise ValidationError("give contact hours as HH:MM, such as 08:00")
    return time(int(found[1]), int(found[2]))


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except ZoneInfoNotFoundError, ValueError:
        raise ValidationError("choose a time zone from the list") from None


def check_hours(start: str, end: str, time_zone: str) -> None:
    if clock(start) >= clock(end):
        raise ValidationError("the contact hours must start before they end")
    zone(time_zone)


def next_open(now: datetime, start: str, end: str, time_zone: str) -> datetime | None:
    """None when `now` is inside the contact hours. Otherwise the next time they open, in
    UTC. The hours start on the minute and end before the minute: 08:00 to 20:00 lets a
    message go at 08:00 and at 19:59, not at 20:00."""
    where = zone(time_zone)
    local = now.astimezone(where)
    opens, closes = clock(start), clock(end)
    if opens <= local.time() < closes:
        return None
    day = local.date() if local.time() < opens else local.date() + timedelta(days=1)
    return datetime.combine(day, opens, tzinfo=where).astimezone(UTC)


def inside(when: datetime, start: str, end: str, time_zone: str) -> bool:
    return next_open(when, start, end, time_zone) is None


def day_before(
    starts_at: datetime, now: datetime, start: str, end: str, time_zone: str
) -> datetime | None:
    """When a reminder for a setup at `starts_at` goes: the start of the contact hours on
    the day before, in the client's time zone, or now when that is later and still inside
    the hours of that day. None when the day before has already passed its hours."""
    where = zone(time_zone)
    day = starts_at.astimezone(where).date() - timedelta(days=1)
    opens = datetime.combine(day, clock(start), tzinfo=where).astimezone(UTC)
    closes = datetime.combine(day, clock(end), tzinfo=where).astimezone(UTC)
    when = max(opens, now)
    if when >= closes or when >= starts_at:
        return None
    return when


def still_day_before(starts_at: datetime, now: datetime, end: str, time_zone: str) -> bool:
    """Whether `now` is still on the day before the setup, before the contact hours end."""
    where = zone(time_zone)
    day = starts_at.astimezone(where).date() - timedelta(days=1)
    local = now.astimezone(where)
    return local.date() == day and local.time() < clock(end)

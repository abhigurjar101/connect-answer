"""Clock helpers. Stored timestamps are timezone-aware UTC; business dates (due dates, "today"
on a work list, received on) are the tenant's calendar day, from its IANA time zone."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.platform.common.errors import ValidationError


def utcnow() -> datetime:
    return datetime.now(UTC)


def utc_cutoff(*, now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)


def business_date(at: datetime, tz: str) -> date:
    """The calendar day `at` falls on in zone `tz`. No silent fallback to UTC."""
    if at.tzinfo is None:
        raise ValueError("business_date needs an aware datetime")
    try:
        zone = ZoneInfo(tz)
    # A directory name such as "America" raises OSError on Linux; a NULL zone, TypeError.
    except (ValueError, OSError, TypeError, ZoneInfoNotFoundError) as exc:
        raise ValidationError("the organization has no valid time zone") from exc
    return at.astimezone(zone).date()


def business_today(tz: str, *, now: datetime | None = None) -> date:
    return business_date(now or utcnow(), tz)

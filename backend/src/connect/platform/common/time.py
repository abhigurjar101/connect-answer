"""Clock helpers. Stored timestamps are timezone-aware UTC."""

from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC)


def utc_cutoff(*, now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)

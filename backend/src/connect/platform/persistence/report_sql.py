"""SQL pieces the modules' read-only report queries share: the age of a record in
buckets of days, worked out by the database from a time or a date and the day asked
about. Only for reading; nothing here writes."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import Date, case, cast, func, literal

AGE_BUCKETS: tuple[str, ...] = ("0-7 days", "8-30 days", "31-90 days", "over 90 days")
AGING_BUCKETS: tuple[str, ...] = (
    "0-30 days",
    "31-60 days",
    "61-90 days",
    "91-120 days",
    "over 120 days",
)


def days_since(column: Any, as_of: date, *, is_date: bool = False) -> Any:
    """Whole days from the column (a UTC time, or a date) to `as_of`."""
    day = column if is_date else func.date(func.timezone("UTC", column))
    return cast(literal(as_of), Date) - day


def age_bucket(column: Any, as_of: date, *, is_date: bool = False) -> Any:
    """Work in hand: 0-7, 8-30, 31-90 or over 90 days old."""
    days = days_since(column, as_of, is_date=is_date)
    return case(
        (days <= 7, AGE_BUCKETS[0]),
        (days <= 30, AGE_BUCKETS[1]),
        (days <= 90, AGE_BUCKETS[2]),
        else_=AGE_BUCKETS[3],
    )


def aging_bucket(column: Any, as_of: date, *, is_date: bool = True) -> Any:
    """Money owed: 0-30, 31-60, 61-90, 91-120 or over 120 days from the date."""
    days = days_since(column, as_of, is_date=is_date)
    return case(
        (days <= 30, AGING_BUCKETS[0]),
        (days <= 60, AGING_BUCKETS[1]),
        (days <= 90, AGING_BUCKETS[2]),
        (days <= 120, AGING_BUCKETS[3]),
        else_=AGING_BUCKETS[4],
    )

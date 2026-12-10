"""Holidays that come back every year (t_0086): a fixed day (July 4) or a floating one (the
fourth Thursday of November), and the rule for the day it is observed when it falls on a
weekend.

A rule makes nothing by itself. Generating its occurrences gives each branch a closed day
(an hour exception with no hours) on the observed date of each year asked for.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

HolidayKind = Literal["fixed", "floating"]
ObservedRule = Literal["actual", "nearest_weekday", "next_monday", "previous_friday"]

OBSERVED_LABELS: dict[str, str] = {
    "actual": "On the day",
    "nearest_weekday": "Friday before a Saturday, Monday after a Sunday",
    "next_monday": "Monday after a weekend",
    "previous_friday": "Friday before a weekend",
}
LAST = 5
"""The occurrence that means the last such weekday of the month."""
MAX_YEARS = 10
MIN_YEAR = 2000
MAX_YEAR = 2100


@dataclass(frozen=True, slots=True)
class HolidayRule:
    id: UUID
    tenant_id: UUID
    title: str
    kind: HolidayKind
    month: int
    created_at: datetime
    day: int | None = None
    """For a fixed holiday: the day of the month."""
    weekday: int | None = None
    """For a floating holiday: 0 for Monday to 6 for Sunday."""
    occurrence: int | None = None
    """For a floating holiday: 1 to 4, or 5 for the last."""
    observed: ObservedRule = "actual"
    description: str = ""
    branch_id: UUID | None = None
    """None: every branch the occurrences are made for."""
    active: bool = True
    created_by: UUID | None = None


def clean_rule(rule: HolidayRule) -> HolidayRule:
    title = " ".join(rule.title.split())
    if not title:
        raise ValidationError("enter a title for the holiday")
    if len(title) > 120:
        raise ValidationError("a holiday title is at most 120 characters")
    if not 1 <= rule.month <= 12:
        raise ValidationError("choose the month")
    if rule.observed not in OBSERVED_LABELS:
        raise ValidationError("choose the observed rule from the list")
    description = rule.description.strip()[:1000]
    if rule.kind == "fixed":
        last_day = calendar.monthrange(2024, rule.month)[1]  # a leap year allows Feb 29
        if rule.day is None or not 1 <= rule.day <= last_day:
            raise ValidationError("choose a day of that month")
        return HolidayRule(
            id=rule.id,
            tenant_id=rule.tenant_id,
            title=title,
            kind="fixed",
            month=rule.month,
            day=rule.day,
            observed=rule.observed,
            description=description,
            branch_id=rule.branch_id,
            active=rule.active,
            created_at=rule.created_at,
            created_by=rule.created_by,
        )
    if rule.kind != "floating":
        raise ValidationError("a holiday is fixed or floating")
    if rule.weekday is None or not 0 <= rule.weekday <= 6:
        raise ValidationError("choose the weekday")
    if rule.occurrence is None or not 1 <= rule.occurrence <= LAST:
        raise ValidationError("choose which occurrence of the weekday")
    return HolidayRule(
        id=rule.id,
        tenant_id=rule.tenant_id,
        title=title,
        kind="floating",
        month=rule.month,
        weekday=rule.weekday,
        occurrence=rule.occurrence,
        observed=rule.observed,
        description=description,
        branch_id=rule.branch_id,
        active=rule.active,
        created_at=rule.created_at,
        created_by=rule.created_by,
    )


def falls_on(rule: HolidayRule, year: int) -> date | None:
    """The holiday's own date in `year`. None for Feb 29 in a year without one."""
    if rule.kind == "fixed":
        day = rule.day or 1
        if day > calendar.monthrange(year, rule.month)[1]:
            return None
        return date(year, rule.month, day)
    weekday, occurrence = rule.weekday or 0, rule.occurrence or 1
    first = date(year, rule.month, 1)
    offset = (weekday - first.weekday()) % 7
    days = [first + timedelta(days=offset + 7 * n) for n in range(5)]
    days = [d for d in days if d.month == rule.month]
    return days[-1] if occurrence == LAST else days[occurrence - 1]


def observed_on(rule: HolidayRule, year: int) -> date | None:
    """The day the organization closes for it in `year`."""
    day = falls_on(rule, year)
    if day is None or rule.observed == "actual" or day.weekday() < 5:
        return day
    saturday = day.weekday() == 5
    if rule.observed == "nearest_weekday":
        return day - timedelta(days=1) if saturday else day + timedelta(days=1)
    if rule.observed == "next_monday":
        return day + timedelta(days=2 if saturday else 1)
    return day - timedelta(days=1 if saturday else 2)


def check_years(first: int, last: int) -> range:
    if not MIN_YEAR <= first <= last <= MAX_YEAR:
        raise ValidationError(f"choose years from {MIN_YEAR} to {MAX_YEAR}, the first one first")
    if last - first + 1 > MAX_YEARS:
        raise ValidationError(f"generate at most {MAX_YEARS} years at a time")
    return range(first, last + 1)

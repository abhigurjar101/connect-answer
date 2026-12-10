"""Service areas: the ZIP codes (and, where a ZIP is split, the city) each location
serves, with an optional limit of how many a day it takes.

A ZIP may be served by more than one location. The lookup answers the locations that
serve it, best first: an area naming the same city before one for the whole ZIP, then by
the location's code. The first is the one that serves it; the others are fallbacks a
person or the route builder may choose when the first is full for the day.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_DAILY_LIMIT = 10000
MAX_AREAS_AT_ONCE = 500
_ZIP = re.compile(r"^(\d{5})(-\d{4})?$")


def clean_zip(text: str) -> str:
    """Five digits; a ZIP+4 is cut to its first five."""
    found = _ZIP.match(text.strip())
    if found is None:
        raise ValidationError("a ZIP code is five digits")
    return found.group(1)


def clean_city(text: str) -> str:
    city = " ".join(text.split())
    if len(city) > 60:
        raise ValidationError("a city is at most 60 characters")
    return city


def check_daily_limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not 1 <= limit <= MAX_DAILY_LIMIT:
        raise ValidationError(f"a daily limit is 1 to {MAX_DAILY_LIMIT}, or none")
    return limit


@dataclass(frozen=True, slots=True)
class ServiceArea:
    """One ZIP (and city) a location serves."""

    id: UUID
    tenant_id: UUID
    location_id: UUID
    postal_code: str
    created_at: datetime
    updated_at: datetime
    city: str = ""
    """Blank: the whole ZIP."""
    daily_limit: int | None = None
    """How many visits or deliveries a day it takes there; None: no limit."""
    created_by: UUID | None = None
    region: str = ""
    """The state, two letters, or blank (t_0086)."""
    weekdays: tuple[int, ...] = ()
    """The days it is served, 0 for Monday to 6 for Sunday; empty: every day (t_0086)."""
    starts_on: date | None = None
    """The first day it is served; None: from the start (t_0086)."""
    ends_on: date | None = None
    """The last day it is served; None: with no end (t_0086)."""

    @property
    def label(self) -> str:
        return f"{self.postal_code} {self.city}".strip()

    def serves_on(self, day: date) -> bool:
        """Whether the area is served that day: inside its dates and on one of its days."""
        if self.starts_on is not None and day < self.starts_on:
            return False
        if self.ends_on is not None and day > self.ends_on:
            return False
        return not self.weekdays or day.weekday() in self.weekdays


def clean_region(text: str) -> str:
    region = text.strip().upper()
    if region and not re.fullmatch(r"[A-Z]{2}", region):
        raise ValidationError("enter the state as two letters, such as VA")
    return region


def clean_weekdays(days: Sequence[int]) -> tuple[int, ...]:
    if any(isinstance(d, bool) or not 0 <= d <= 6 for d in days):
        raise ValidationError("a scheduled day is 0 (Monday) to 6 (Sunday)")
    return tuple(sorted(set(days)))


def check_window(starts_on: date | None, ends_on: date | None) -> tuple[date | None, date | None]:
    if starts_on is not None and ends_on is not None and ends_on < starts_on:
        raise ValidationError("the end date is before the start date")
    return starts_on, ends_on


def ranked(areas: list[ServiceArea], city: str, codes: dict[UUID, str]) -> list[ServiceArea]:
    """The areas that serve this ZIP and city, best first. With a city: an area naming
    that city, then one for the whole ZIP; an area naming another city does not serve it.
    Without a city: an area for the whole ZIP, then those naming a city. One per location
    (its best)."""
    wanted = clean_city(city).casefold()
    if wanted:
        fitting = [a for a in areas if not a.city or a.city.casefold() == wanted]
        fitting.sort(key=lambda a: (0 if a.city else 1, codes.get(a.location_id, ""), a.city))
    else:
        fitting = list(areas)
        fitting.sort(key=lambda a: (1 if a.city else 0, codes.get(a.location_id, ""), a.city))
    best: dict[UUID, ServiceArea] = {}
    for area in fitting:
        best.setdefault(area.location_id, area)
    return list(best.values())

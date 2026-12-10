"""The work around a monitored device: internal notes, follow-ups, the maker's reports and
their reading, therapy detail and long-term checks.

- A note is internal: open until a person closes it. Never sent anywhere.
- A follow-up is due on a day, for a person or nobody yet, with a note; a person marks it
  done. One comes from the bucket's schedule when a device enters it, or a person adds one.
- A report is a document of the device's contact (from the maker, uploaded, or one already
  on file). Its reading proposes each day's minutes, each with the words it was read
  from; nothing is kept as usage until a person accepts the days.
- Therapy detail is one row per device and day from the maker's system.
- A long-term check counts the days that met the rule's minutes in a period after the
  initial period was met.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_NOTE = 2000
MAX_SUBJECT = 150

FollowUpOrigin = Literal["schedule", "person"]
ReportOrigin = Literal["maker", "upload", "document"]
ReadStatus = Literal["not_read", "queued", "proposed", "accepted", "rejected", "failed"]
READ_STATUSES: tuple[ReadStatus, ...] = get_args(ReadStatus)
CheckResult = Literal["met", "low", "no_data"]

MAX_READ_TRIES = 3
"""Readings tried before the report is parked for a person."""
RETRY_AFTER = timedelta(minutes=30)


def clean_text(value: str, what: str, limit: int = MAX_NOTE, *, required: bool = True) -> str:
    text = value.strip()
    if required and not text:
        raise ValidationError(f"write the {what}")
    if len(text) > limit:
        raise ValidationError(f"the {what} is at most {limit} characters")
    return text


def read_status_of(value: str) -> ReadStatus:
    for status in READ_STATUSES:
        if status == value:
            return status
    return "not_read"


@dataclass(frozen=True, slots=True)
class Note:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    body: str
    created_at: datetime
    created_by: UUID | None = None
    closed_at: datetime | None = None
    closed_by: UUID | None = None

    @property
    def open(self) -> bool:
        return self.closed_at is None


@dataclass(frozen=True, slots=True)
class FollowUp:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    due_on: date
    created_at: datetime
    origin: FollowUpOrigin = "person"
    bucket: str = ""
    """The status the device was in when it was made."""
    note: str = ""
    assignee_id: UUID | None = None
    created_by: UUID | None = None
    done_at: datetime | None = None
    done_by: UUID | None = None
    done_note: str = ""
    raised_at: datetime | None = None
    """When its "Needs you" item was raised, once due."""

    @property
    def open(self) -> bool:
        return self.done_at is None


@dataclass(frozen=True, slots=True)
class ProposedDay:
    """A day's minutes the reading found, with the page and the words it was read from."""

    day: date
    minutes: int
    page: int = 0
    quote: str = ""


@dataclass(frozen=True, slots=True)
class Report:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    document_id: UUID
    origin: ReportOrigin
    created_at: datetime
    created_by: UUID | None = None
    start: date | None = None
    end: date | None = None
    read_status: ReadStatus = "not_read"
    attempts: int = 0
    next_try_at: datetime | None = None
    problem: str = ""
    proposed: tuple[ProposedDay, ...] = ()
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    decision_note: str = ""


@dataclass(frozen=True, slots=True)
class Therapy:
    device_id: UUID
    day: date
    minutes: int
    received_at: datetime
    ahi: float | None = None
    leak_median: float | None = None
    leak_95: float | None = None
    pressure_median: float | None = None
    pressure_95: float | None = None
    pressure_max: float | None = None
    hourly: tuple[int, ...] = ()
    settings: Mapping[str, str] = field(default_factory=dict[str, str])
    central_ai: float | None = None
    obstructive_ai: float | None = None
    unknown_ai: float | None = None
    rera_index: float | None = None


@dataclass(frozen=True, slots=True)
class LongTermCheck:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    period_start: date
    period_end: date
    checked_at: datetime
    result: CheckResult
    days_known: int
    days_counting: int
    days_required: int
    min_minutes: int
    rule_set_id: UUID | None = None
    rule_version: int = 0
    order_id: UUID | None = None


def long_term_result(
    minutes: Mapping[date, int], start: date, end: date, min_minutes: int, percent: int
) -> tuple[CheckResult, int, int, int]:
    """The result of a long-term check over the days from `start` to `end`: met when the
    days at `min_minutes` or more reach `percent` of the period (rounded up), low when not,
    no data when no day of the period is known. Also the days known, counting and needed."""
    period = (end - start).days + 1
    required = math.ceil(percent * period / 100)
    known = [m for d, m in minutes.items() if start <= d <= end]
    counting = sum(1 for m in known if m >= min_minutes)
    if not known:
        return "no_data", 0, 0, required
    return ("met" if counting >= required else "low"), len(known), counting, required


_DAY = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})/(\d{1,2})/(\d{2,4})")
_DURATION = re.compile(r"(?<![\d/:])(\d{1,2}):([0-5]\d)(?![\d/:])")
_HOURS = re.compile(r"(?<![\d/.:])(\d{1,2}(?:\.\d{1,2})?)\s*(?:h|hr|hrs|hours)\b", re.I)


def day_in(text: str) -> date | None:
    match = _DAY.search(text)
    if match is None:
        return None
    try:
        if match.group(1):
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        year = int(match.group(6))
        year = year + 2000 if year < 100 else year
        return date(year, int(match.group(4)), int(match.group(5)))
    except ValueError:
        return None


def minutes_in(text: str) -> int | None:
    """The use written in a line: "5:42" or "5.7 hours". None when there is none."""
    without_day = _DAY.sub(" ", text)
    match = _DURATION.search(without_day)
    if match is not None:
        minutes = int(match.group(1)) * 60 + int(match.group(2))
        return minutes if minutes <= 1440 else None
    hours = _HOURS.search(without_day)
    if hours is not None:
        minutes = round(float(hours.group(1)) * 60)
        return minutes if minutes <= 1440 else None
    return None


def proposed_from_lines(pages: Sequence[tuple[int, Sequence[str]]]) -> tuple[ProposedDay, ...]:
    """Each line naming one day and a use, as a proposal: the plain reading used when no
    model is connected. A day found twice with different minutes is left out."""
    found: dict[date, ProposedDay] = {}
    doubtful: set[date] = set()
    for number, lines in pages:
        for line in lines:
            day, minutes = day_in(line), minutes_in(line)
            if day is None or minutes is None:
                continue
            before = found.get(day)
            if before is not None and before.minutes != minutes:
                doubtful.add(day)
            found.setdefault(day, ProposedDay(day, minutes, number, line.strip()[:200]))
    return tuple(sorted((p for d, p in found.items() if d not in doubtful), key=lambda p: p.day))


def check_proposed(
    days: Sequence[ProposedDay], setup_on: date, today: date
) -> tuple[ProposedDay, ...]:
    """The proposals that can be usage of the device: from the setup day to yesterday, at
    most a day's minutes, each day once (the first kept)."""
    kept: dict[date, ProposedDay] = {}
    for day in days:
        if setup_on <= day.day < today and 0 <= day.minutes <= 1440:
            kept.setdefault(day.day, day)
    return tuple(sorted(kept.values(), key=lambda p: p.day))

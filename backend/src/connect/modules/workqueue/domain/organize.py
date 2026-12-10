"""How an organization organizes its work: comments on notes, the reasons each note type
offers, buckets a person works, queues with shifts that hand work out automatically, and
reminders of tasks that are due.

Pure rules, no storage. A bucket is a short tag a raising module puts on a task or item
(`order_type:CPAP`, `branch:<id>`, `queue:fax-intake`) or a record type (`record:order`).
A queue hands its work to the people on shift now, by turn or to whoever has the fewest
open, and every automatic hand-out is recorded with the rule and why.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.platform.common.errors import ValidationError

MAX_COMMENT = 2000
MAX_BUCKETS = 50
BUCKET_KINDS = ("record", "order_type", "branch", "queue", "tag")

AssignRule = Literal["round_robin", "fewest_open"]
ASSIGN_RULES: tuple[AssignRule, ...] = ("round_robin", "fewest_open")
ASSIGN_RULE_LABELS: Mapping[str, str] = {
    "round_robin": "By turn",
    "fewest_open": "Whoever has the fewest open",
}
ReminderKind = Literal["due_soon", "overdue"]


@dataclass(frozen=True, slots=True)
class NoteComment:
    """A comment on a note. Only ever added: never changed, never deleted."""

    id: UUID
    tenant_id: UUID
    note_id: UUID
    text: str
    created_by: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Queue:
    id: UUID
    tenant_id: UUID
    key: str
    """Short and stable, named by the module that raises work for it (`fax-intake`)."""
    name: str
    rule: AssignRule = "round_robin"
    manager_id: UUID | None = None
    """Told when work arrives and nobody is on shift."""
    active: bool = True
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Shift:
    id: UUID
    tenant_id: UUID
    queue_id: UUID
    name: str
    days: tuple[int, ...]
    """Days of the week it runs, Monday 0 to Sunday 6."""
    starts: time
    ends: time
    """When `ends` is not after `starts` the shift runs past midnight."""
    time_zone: str = "America/New_York"
    branch_id: UUID | None = None
    members: tuple[UUID, ...] = ()
    active: bool = True


@dataclass(frozen=True, slots=True)
class Assignment:
    """One automatic (or manual) hand-out of a task or item from a queue. Only added."""

    id: UUID
    tenant_id: UUID
    queue_key: str
    target_type: Literal["task", "item"]
    target_id: UUID
    assigned_to: UUID | None
    rule: str
    reason: str
    at: datetime
    by: UUID | None = None
    """None: the queue's own rule did it."""


@dataclass(frozen=True, slots=True)
class WorkSettings:
    tenant_id: UUID
    enforce_buckets: bool = False
    """False (the default): "my buckets" is a filter a person chooses, so no work is hidden."""
    reminders_on: bool = True
    remind_hours_before: int = 24
    email_reminders: bool = False
    """In-app reminders always; an email as well only when the organization turns it on."""


@dataclass(frozen=True, slots=True)
class Reminder:
    id: UUID
    tenant_id: UUID
    task_id: UUID
    user_id: UUID
    kind: ReminderKind
    due_on: str
    title: str
    created_at: datetime
    read_at: datetime | None = None
    snoozed_until: datetime | None = None
    emailed: bool = False


@dataclass(frozen=True, slots=True)
class TaskCounts:
    due_today: int
    overdue: int
    open: int


@dataclass(frozen=True, slots=True)
class Pick:
    person: UUID | None
    reason: str
    on_shift: tuple[UUID, ...] = field(default_factory=tuple)


def clean_comment(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError("write the comment")
    if len(text) > MAX_COMMENT:
        raise ValidationError(f"a comment is at most {MAX_COMMENT} characters")
    return text


def clean_bucket(value: object) -> str:
    """`kind:value`, such as `order_type:CPAP` or `record:order`."""
    text = str(value or "").strip()
    kind, sep, rest = text.partition(":")
    rest = rest.strip()
    if not sep or kind not in BUCKET_KINDS or not rest or len(rest) > 80:
        raise ValidationError(
            "a bucket is a kind and a value, such as order_type:CPAP, branch:<id>, "
            "queue:fax-intake or record:order"
        )
    return f"{kind}:{rest}"


def clean_buckets(values: Sequence[object]) -> tuple[str, ...]:
    cleaned = tuple(dict.fromkeys(clean_bucket(value) for value in values))
    if len(cleaned) > MAX_BUCKETS:
        raise ValidationError(f"a person has at most {MAX_BUCKETS} buckets")
    return cleaned


def clean_queue_key(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text or len(text) > 40 or not all(c.isalnum() or c in "-_" for c in text):
        raise ValidationError("a queue key is up to 40 letters, digits, - or _")
    return text


def clean_name(value: object, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text or len(text) > 120:
        raise ValidationError(f"name the {what} (up to 120 characters)")
    return text


def rule_of(value: object) -> AssignRule:
    for rule in ASSIGN_RULES:
        if rule == value:
            return rule
    raise ValidationError("choose how the queue hands out work")


def clean_days(values: Sequence[int]) -> tuple[int, ...]:
    days = tuple(sorted({int(v) for v in values}))
    if not days or any(d < 0 or d > 6 for d in days):
        raise ValidationError("choose the days the shift runs")
    return days


def zone_of(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValidationError("choose a time zone, such as America/New_York") from error


def on_shift(shift: Shift, now: datetime) -> bool:
    """Whether the shift is running at `now` (an aware time), in its own time zone. A
    shift that ends at or before it starts runs past midnight into the next day."""
    if not shift.active:
        return False
    local = now.astimezone(zone_of(shift.time_zone))
    clock = local.time().replace(tzinfo=None)
    if shift.starts < shift.ends:
        return local.weekday() in shift.days and shift.starts <= clock < shift.ends
    if clock >= shift.starts:
        return local.weekday() in shift.days
    return (local - timedelta(days=1)).weekday() in shift.days and clock < shift.ends


def people_on_shift(shifts: Sequence[Shift], now: datetime) -> tuple[UUID, ...]:
    found: dict[UUID, None] = {}
    for shift in shifts:
        if on_shift(shift, now):
            for person in shift.members:
                found[person] = None
    return tuple(sorted(found, key=str))


def pick(
    rule: AssignRule,
    on: Sequence[UUID],
    *,
    last: UUID | None,
    open_counts: Mapping[UUID, int],
) -> Pick:
    """Who gets the next piece of work. By turn: the person after the last one given work
    (in a fixed order). Fewest open: the person with the fewest open, ties by the same
    fixed order. Nobody on shift: nobody, and a person is told."""
    people = tuple(sorted(dict.fromkeys(on), key=str))
    if not people:
        return Pick(None, "nobody is on shift now", ())
    if rule == "fewest_open":
        chosen = min(people, key=lambda p: (open_counts.get(p, 0), str(p)))
        return Pick(chosen, f"fewest open ({open_counts.get(chosen, 0)}) of those on shift", people)
    chosen = people[(people.index(last) + 1) % len(people)] if last in people else people[0]
    return Pick(chosen, "next by turn of those on shift", people)


def reminder_due(
    due_on: str, *, today: date, now: datetime, hours_before: int
) -> ReminderKind | None:
    """Whether an open task with this due date needs a reminder now: overdue once the day
    has passed, due soon within the hours before the end of its day."""
    if not due_on:
        return None
    try:
        due = date.fromisoformat(due_on)
    except ValueError:
        return None
    if due < today:
        return "overdue"
    end_of_day = datetime.combine(due + timedelta(days=1), time(0), tzinfo=now.tzinfo)
    if end_of_day - now <= timedelta(hours=max(1, hours_before)):
        return "due_soon"
    return None

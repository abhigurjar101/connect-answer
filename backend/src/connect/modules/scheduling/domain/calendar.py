"""Resources, working hours, holidays and time off, appointment types, and free slots.

A resource's working hours are its own when it has any; otherwise its branch's. A holiday
blocks every resource of its branch (or of the whole organization when it names no
branch); time off blocks one resource. Times of day are in the branch's time zone; a
block's start and end, like every stored moment, are UTC. Slots are worked out from these
and the appointments already held, never stored.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.platform.common.errors import ValidationError

DEFAULT_TIME_ZONE = "America/New_York"
"""When neither the branch nor the organization names one."""

ResourceKind = Literal["person", "vehicle", "room", "team"]
RESOURCE_KINDS: tuple[ResourceKind, ...] = get_args(ResourceKind)
Mode = Literal["in_person", "delivery", "phone", "video"]
MODES: tuple[Mode, ...] = get_args(Mode)
BlockKind = Literal["holiday", "time_off"]
BLOCK_KINDS: tuple[BlockKind, ...] = get_args(BlockKind)
HoursOwner = Literal["resource", "branch"]
RecordSource = Literal["person", "legacy"]

MAX_CAPACITY = 100
MAX_NAME = 120
MAX_REASON = 500
MAX_SLOT_DAYS = 31
"""The longest range one search for free slots covers."""
MIN_MINUTES = 5
MAX_MINUTES = 1440
MAX_BUFFER = 480
MAX_KEPT_TYPES = 20

_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_\-]{0,19}$")


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except ZoneInfoNotFoundError, ValueError:
        raise ValidationError(f"{name} is not a time zone") from None


def clock(text: str) -> time:
    found = _CLOCK.match(text.strip())
    if found is None:
        raise ValidationError("give a time of day as HH:MM, such as 08:00")
    return time(int(found.group(1)), int(found.group(2)))


def clean_name(text: str) -> str:
    name = " ".join(text.split())
    if not name:
        raise ValidationError("give a name")
    if len(name) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    return name


def clean_code(text: str) -> str:
    code = text.strip().upper()
    if not _CODE.match(code):
        raise ValidationError("a code is 1 to 20 letters, digits, - or _")
    return code


def clean_reason(text: str, *, needed: bool) -> str:
    reason = " ".join(text.split())
    if needed and not reason:
        raise ValidationError("give a reason")
    if len(reason) > MAX_REASON:
        raise ValidationError(f"a reason is at most {MAX_REASON} characters")
    return reason


def kind_of(value: str) -> ResourceKind:
    for kind in RESOURCE_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a resource is a person, a vehicle, a room or a team")


def mode_of(value: str) -> Mode:
    for mode in MODES:
        if mode == value:
            return mode
    raise ValidationError("an appointment is in person, a delivery, by phone or by video")


def block_kind_of(value: str) -> BlockKind:
    for kind in BLOCK_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a block is a holiday or time off")


@dataclass(frozen=True, slots=True)
class Resource:
    """Who or what an appointment is with: a person, a vehicle, a room or a team."""

    id: UUID
    tenant_id: UUID
    name: str
    kind: ResourceKind
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None
    """The branch it works from, kept by `tenants` (no foreign key). None: the
    organization's default time zone and no branch hours."""
    capacity: int = 1
    """How many appointments it takes at one time (a team of two may take two)."""
    user_id: UUID | None = None
    """The organization's person it is, for a resource of the kind `person`."""
    active: bool = True
    source: RecordSource = "person"
    legacy_id: str | None = None
    feed_ref: str = ""
    """The driver's id in an outside route feed (Omnitracs), so a feed's route finds its
    resource. Empty: none."""
    vehicle_id: UUID | None = None
    """The vehicle resource (the truck) a person drives, for a resource of the kind
    `person`. None: none named."""


def clean_feed_ref(text: str) -> str:
    value = text.strip()
    if len(value) > 60:
        raise ValidationError("a route feed id is at most 60 characters")
    return value


def check_capacity(capacity: int) -> int:
    if not 1 <= capacity <= MAX_CAPACITY:
        raise ValidationError(f"a resource takes 1 to {MAX_CAPACITY} appointments at a time")
    return capacity


@dataclass(frozen=True, slots=True)
class Interval:
    """One working stretch on one weekday (0 is Monday), in the branch's time zone."""

    weekday: int
    starts: time
    ends: time


def clean_week(intervals: Iterable[Interval]) -> tuple[Interval, ...]:
    """A week of working hours: each stretch starts before it ends and none overlaps
    another on its day."""
    week = sorted(intervals, key=lambda i: (i.weekday, i.starts))
    for i, interval in enumerate(week):
        if not 0 <= interval.weekday <= 6:
            raise ValidationError("a weekday is 0 (Monday) to 6 (Sunday)")
        if interval.starts >= interval.ends:
            raise ValidationError("working hours start before they end")
        if i and week[i - 1].weekday == interval.weekday and week[i - 1].ends > interval.starts:
            raise ValidationError("working hours on one day may not overlap")
    if len(week) > 7 * 6:
        raise ValidationError("at most six working stretches a day")
    return tuple(week)


MAX_EVERY_WEEKS = 4
Stretch = tuple[time, time]


def clean_stretches(stretches: Iterable[Stretch]) -> tuple[Stretch, ...]:
    """One day's working stretches: each starts before it ends, none overlaps another."""
    day = sorted(stretches)
    for i, (starts, ends) in enumerate(day):
        if starts >= ends:
            raise ValidationError("working hours start before they end")
        if i and day[i - 1][1] > starts:
            raise ValidationError("working hours on one day may not overlap")
    if len(day) > 6:
        raise ValidationError("at most six working stretches a day")
    return tuple(day)


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True, slots=True)
class HoursRule:
    """A repeating series of working hours: a week of stretches that repeats every week, or
    every second, third or fourth week counted from the week of its first day, from that
    day until its last (none: open-ended). Splitting a series ends it the day before and
    starts a new one, which names the one it came from. Ending one keeps it."""

    id: UUID
    tenant_id: UUID
    owner: HoursOwner
    owner_id: UUID
    starts_on: date
    intervals: tuple[Interval, ...]
    created_at: datetime
    ends_on: date | None = None
    every_weeks: int = 1
    note: str = ""
    split_from: UUID | None = None
    created_by: UUID | None = None
    active: bool = True

    def applies(self, day: date) -> bool:
        if not self.active or day < self.starts_on:
            return False
        if self.ends_on is not None and day > self.ends_on:
            return False
        weeks = (_monday(day) - _monday(self.starts_on)).days // 7
        return weeks % self.every_weeks == 0

    def on(self, day: date) -> tuple[Stretch, ...]:
        return tuple((i.starts, i.ends) for i in self.intervals if i.weekday == day.weekday())


def check_rule(rule: HoursRule) -> HoursRule:
    if not 1 <= rule.every_weeks <= MAX_EVERY_WEEKS:
        raise ValidationError(f"a series repeats every 1 to {MAX_EVERY_WEEKS} weeks")
    if rule.ends_on is not None and rule.ends_on < rule.starts_on:
        raise ValidationError("a series ends on or after the day it starts")
    clean_week(rule.intervals)
    if len(rule.note) > MAX_REASON:
        raise ValidationError(f"a note is at most {MAX_REASON} characters")
    return rule


@dataclass(frozen=True, slots=True)
class HoursException:
    """One day that is not like its series or week: other stretches, or none (a day off
    for the whole owner). Removing one keeps it, marked removed."""

    id: UUID
    tenant_id: UUID
    owner: HoursOwner
    owner_id: UUID
    day: date
    stretches: tuple[Stretch, ...]
    created_at: datetime
    reason: str = ""
    created_by: UUID | None = None
    active: bool = True
    capacity: int | None = None
    """Appointments at one time in these hours. None: the resource's own capacity."""
    type_ids: tuple[UUID, ...] = ()
    """The appointment types these hours are kept for. Empty: any type."""


def check_exception_rules(
    capacity: int | None, type_ids: Iterable[UUID]
) -> tuple[int | None, tuple[UUID, ...]]:
    """A one-day change's own seats and the types it is kept for."""
    if capacity is not None:
        check_capacity(capacity)
    kept = tuple(dict.fromkeys(type_ids))
    if len(kept) > MAX_KEPT_TYPES:
        raise ValidationError(f"hours are kept for at most {MAX_KEPT_TYPES} appointment types")
    return capacity, kept


@dataclass(frozen=True, slots=True)
class WorkingTime:
    """When a resource works: its plain week, its repeating series and its one-day
    changes. A one-day change wins; then the series in force that day that started last;
    then the plain week."""

    week: tuple[Interval, ...] = ()
    rules: tuple[HoursRule, ...] = ()
    exceptions: tuple[HoursException, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.week or self.rules or self.exceptions)

    def change(self, day: date) -> HoursException | None:
        """The one-day change in force that day, if any."""
        changed = [e for e in self.exceptions if e.active and e.day == day]
        return changed[-1] if changed else None

    def seats(self, day: date, resource: Resource, kind: AppointmentType | None) -> int:
        """How many appointments of this type the resource takes at once that day: its own
        capacity, or the day's change's; 0 when the day's hours are kept for other types."""
        change = self.change(day)
        if change is None:
            return resource.capacity
        if change.type_ids and (kind is None or kind.id not in change.type_ids):
            return 0
        return change.capacity or resource.capacity

    def stretches(self, day: date) -> tuple[Stretch, ...]:
        change = self.change(day)
        if change is not None:
            return change.stretches
        ruling = sorted(
            (r for r in self.rules if r.applies(day)), key=lambda r: (r.starts_on, r.created_at)
        )
        if ruling:
            return ruling[-1].on(day)
        return tuple((i.starts, i.ends) for i in self.week if i.weekday == day.weekday())


def working_time(value: WorkingTime | Sequence[Interval]) -> WorkingTime:
    return value if isinstance(value, WorkingTime) else WorkingTime(week=tuple(value))


@dataclass(frozen=True, slots=True)
class Block:
    """A holiday (a branch's, or the organization's) or a resource's time off. Removing
    one keeps it, marked removed."""

    id: UUID
    tenant_id: UUID
    kind: BlockKind
    starts_at: datetime
    ends_at: datetime
    created_at: datetime
    reason: str = ""
    branch_id: UUID | None = None
    resource_id: UUID | None = None
    created_by: UUID | None = None
    active: bool = True
    removed_at: datetime | None = None
    removed_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    yearly: bool = False
    """A holiday that comes back every year on the same date: the next year's is added
    ahead of time (`next_year`), each one a block of its own."""
    series_id: UUID | None = None
    """The first block of a yearly holiday; every year's block names it."""

    def blocks(self, resource: Resource) -> bool:
        if not self.active:
            return False
        if self.kind == "time_off":
            return self.resource_id == resource.id
        return self.branch_id is None or self.branch_id == resource.branch_id


def check_block(block: Block) -> Block:
    if block.starts_at >= block.ends_at:
        raise ValidationError("a block starts before it ends")
    if block.kind == "time_off" and block.resource_id is None:
        raise ValidationError("time off names its resource")
    if block.kind == "holiday" and block.resource_id is not None:
        raise ValidationError("a holiday is for a branch or the whole organization")
    if block.ends_at - block.starts_at > timedelta(days=366):
        raise ValidationError("a block is at most a year")
    if block.yearly and block.kind != "holiday":
        raise ValidationError("only a holiday repeats every year")
    if block.yearly and block.ends_at - block.starts_at > timedelta(days=31):
        raise ValidationError("a holiday that repeats every year is at most 31 days")
    return block


def _year_later(moment: datetime) -> datetime:
    """The same local date and time a year later; 29 February becomes 28 February."""
    try:
        return moment.replace(year=moment.year + 1)
    except ValueError:
        return moment.replace(year=moment.year + 1, day=28)


def next_year(block: Block, time_zone: str) -> tuple[datetime, datetime]:
    """When a yearly holiday falls the next year: the same local date and clock time in the
    branch's time zone, as long as it was."""
    where = zone(time_zone)
    start = block.starts_at.astimezone(where).replace(tzinfo=None)
    end = block.ends_at.astimezone(where).replace(tzinfo=None)
    later_start = _year_later(start).replace(tzinfo=where).astimezone(UTC)
    later_end = _year_later(end).replace(tzinfo=where).astimezone(UTC)
    return later_start, later_end


@dataclass(frozen=True, slots=True)
class AppointmentType:
    """A kind of appointment: how long it is, the time kept free after it, the kinds of
    resource it takes and how it happens."""

    id: UUID
    tenant_id: UUID
    code: str
    name: str
    minutes: int
    mode: Mode
    created_at: datetime
    updated_at: datetime
    buffer_minutes: int = 0
    resource_kinds: tuple[ResourceKind, ...] = ("person",)
    active: bool = True
    source: RecordSource = "person"
    legacy_id: str | None = None

    def takes(self, resource: Resource) -> bool:
        return resource.kind in self.resource_kinds


def check_type(kind: AppointmentType) -> AppointmentType:
    if not MIN_MINUTES <= kind.minutes <= MAX_MINUTES:
        raise ValidationError(f"an appointment is {MIN_MINUTES} to {MAX_MINUTES} minutes")
    if not 0 <= kind.buffer_minutes <= MAX_BUFFER:
        raise ValidationError(f"the time kept free after one is 0 to {MAX_BUFFER} minutes")
    if not kind.resource_kinds:
        raise ValidationError("name the kinds of resource it takes")
    return kind


@dataclass(frozen=True, slots=True)
class Settings:
    """When reminders go and when an unconfirmed appointment needs a person."""

    tenant_id: UUID
    reminder_hours: int = 24
    """A reminder goes this many hours before the start (0: none)."""
    confirm_alert_hours: int = 48
    """A booked appointment not confirmed this many hours before its start raises a
    "Needs you" item (0: none)."""
    send_confirmations: bool = True
    """A booking a person makes sends the contact a confirmation."""
    order_moves: Mapping[str, str] = field(default_factory=dict[str, str])
    """The order status an order moves to when its appointment is booked, confirmed, on the
    way, done or a no-show (`ORDER_EVENTS`), as the client chose. None set: booking moves no
    order."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


ORDER_EVENTS: tuple[str, ...] = ("booked", "confirmed", "en_route", "done", "cancelled", "no_show")
"""The appointment events that may move its order."""
_ORDER_STATUS = re.compile(r"^[a-z][a-z_]{1,19}$")


def check_settings(settings: Settings) -> Settings:
    for event, status in settings.order_moves.items():
        if event not in ORDER_EVENTS:
            raise ValidationError(f"{event} is not an appointment event")
        if not _ORDER_STATUS.match(status):
            raise ValidationError("name an order status for each event")
        if status == "cancelled":
            raise ValidationError(
                "an appointment never cancels an order by itself: a person cancels it"
            )
    if not 0 <= settings.reminder_hours <= 168:
        raise ValidationError("a reminder goes 0 to 168 hours before")
    if not 0 <= settings.confirm_alert_hours <= 336:
        raise ValidationError("an unconfirmed appointment is flagged 0 to 336 hours before")
    return settings


@dataclass(frozen=True, slots=True)
class Slot:
    resource_id: UUID
    starts_at: datetime
    ends_at: datetime
    seats_left: int


def hold_range(
    starts_at: datetime, ends_at: datetime, buffer_minutes: int
) -> tuple[datetime, datetime]:
    """The time an appointment holds its resource: its window and the buffer after it."""
    return starts_at, ends_at + timedelta(minutes=buffer_minutes)


def _overlaps(a: tuple[datetime, datetime], b: tuple[datetime, datetime]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def busy_seats(
    held: Sequence[tuple[datetime, datetime, int]], window: tuple[datetime, datetime]
) -> set[int]:
    """The seats taken by a hold that overlaps the window."""
    return {seat for start, end, seat in held if _overlaps((start, end), window)}


def free_seat(
    held: Sequence[tuple[datetime, datetime, int]], window: tuple[datetime, datetime], capacity: int
) -> int | None:
    """The lowest seat free for the whole window, or None when the resource is full."""
    taken = busy_seats(held, window)
    return next((seat for seat in range(1, capacity + 1) if seat not in taken), None)


def within_hours(
    week: WorkingTime | Sequence[Interval], starts_at: datetime, ends_at: datetime, time_zone: str
) -> bool:
    """The window falls inside one working stretch of its local day."""
    where = zone(time_zone)
    start = starts_at.astimezone(where)
    end = ends_at.astimezone(where)
    if end.date() != start.date():
        return False
    return any(
        starts <= start.time() and end.time() <= ends
        for starts, ends in working_time(week).stretches(start.date())
    )


def blocked(
    blocks: Sequence[Block], resource: Resource, window: tuple[datetime, datetime]
) -> Block | None:
    return next(
        (b for b in blocks if b.blocks(resource) and _overlaps((b.starts_at, b.ends_at), window)),
        None,
    )


def free_slots(
    kind: AppointmentType,
    resources: Sequence[Resource],
    weeks: Mapping[UUID, WorkingTime | Sequence[Interval]],
    zones: Mapping[UUID, str],
    blocks: Sequence[Block],
    held: Mapping[UUID, Sequence[tuple[datetime, datetime, int]]],
    *,
    first_day: date,
    last_day: date,
    now: datetime,
) -> list[Slot]:
    """Every free slot of this type, soonest first, then by resource name: each working
    stretch of each day is cut into windows of the type's length plus its buffer; a window
    past, blocked, or with every seat held is left out."""
    if last_day < first_day:
        raise ValidationError("the range ends before it starts")
    if (last_day - first_day).days >= MAX_SLOT_DAYS:
        raise ValidationError(f"look at most {MAX_SLOT_DAYS} days at a time")
    length = timedelta(minutes=kind.minutes)
    step = timedelta(minutes=kind.minutes + kind.buffer_minutes)
    found: list[tuple[datetime, str, Slot]] = []
    for resource in resources:
        if not resource.active or not kind.takes(resource):
            continue
        where = zone(zones.get(resource.id, ""))
        own = held.get(resource.id, ())
        day = first_day
        hours = working_time(weeks.get(resource.id, ()))
        while day <= last_day:
            seats = hours.seats(day, resource, kind)
            for opens, closes in hours.stretches(day) if seats else ():
                start = datetime.combine(day, opens, where).astimezone(UTC)
                close = datetime.combine(day, closes, where).astimezone(UTC)
                while start + length <= close:
                    window = hold_range(start, start + length, kind.buffer_minutes)
                    if start > now and blocked(blocks, resource, window) is None:
                        left = seats - len(busy_seats(own, window))
                        if left > 0:
                            slot = Slot(resource.id, start, start + length, left)
                            found.append((start, resource.name, slot))
                    start += step
            day += timedelta(days=1)
    found.sort(key=lambda entry: (entry[0], entry[1]))
    return [entry[2] for entry in found]


@dataclass(frozen=True, slots=True)
class Load:
    """One resource's day: how long it works, how long is held, and how many appointments
    it takes at once."""

    resource_id: UUID
    working_minutes: int
    held_minutes: int
    appointments: int
    capacity: int

    @property
    def free_minutes(self) -> int:
        return max(self.working_minutes * self.capacity - self.held_minutes, 0)

    @property
    def used_percent(self) -> int:
        room = self.working_minutes * self.capacity
        return round(100 * self.held_minutes / room) if room else 0


def day_load(
    resource: Resource,
    hours: WorkingTime | Sequence[Interval],
    held: Sequence[tuple[datetime, datetime, int]],
    blocks: Sequence[Block],
    *,
    day: date,
    time_zone: str,
) -> Load:
    """A resource's working minutes on its local day (less holidays and time off), and the
    minutes held by its appointments that day."""
    where = zone(time_zone)
    working = 0
    for opens, closes in working_time(hours).stretches(day):
        start = datetime.combine(day, opens, where).astimezone(UTC)
        end = datetime.combine(day, closes, where).astimezone(UTC)
        minutes = int((end - start).total_seconds() // 60)
        for b in blocks:
            if b.blocks(resource) and _overlaps((b.starts_at, b.ends_at), (start, end)):
                cut = min(end, b.ends_at) - max(start, b.starts_at)
                minutes -= int(cut.total_seconds() // 60)
        working += max(minutes, 0)
    first = datetime.combine(day, time(0), where).astimezone(UTC)
    last = first + timedelta(days=1)
    mine = [(s, e) for s, e, _seat in held if s < last and first < e]
    held_minutes = sum(int((min(e, last) - max(s, first)).total_seconds() // 60) for s, e in mine)
    return Load(resource.id, working, held_minutes, len(mine), resource.capacity)

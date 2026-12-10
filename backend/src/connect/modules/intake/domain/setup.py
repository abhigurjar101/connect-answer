"""The patient's steps on the secure link: where the order stands, the setup time a patient
asks for, and the payment.

Slots come from the client's settings: the weekdays, the opening hours, the length of a
slot, how many setups fit at the same time and how many days ahead the first one is. Slots
already asked for or booked are taken. Choosing a slot is a request: a person, or a
scheduling system when one is connected, confirms it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.intake.domain.contact_hours import DEFAULT_TIME_ZONE, clock, zone
from connect.platform.common.errors import ValidationError

SetupKind = Literal["home", "clinic"]
SETUP_KINDS: tuple[SetupKind, ...] = get_args(SetupKind)
SETUP_LABEL: dict[SetupKind, str] = {"home": "Home visit", "clinic": "In clinic"}
AppointmentStatus = Literal["requested", "confirmed", "cancelled"]
PaymentStatus = Literal["pending", "paid", "failed", "expired"]

StepKey = Literal["confirm", "paperwork", "card", "setup", "payment"]
STEP_KEYS: tuple[StepKey, ...] = get_args(StepKey)
SKIPPABLE: frozenset[str] = frozenset({"paperwork", "card", "setup", "payment"})
"""Steps a client may switch off. Confirming who you are is never skipped."""
STEP_LABEL: dict[StepKey, str] = {
    "confirm": "Confirm your details",
    "paperwork": "Paperwork",
    "card": "Insurance card photo",
    "setup": "Pick a setup time",
    "payment": "Payment",
}

Progress = Literal["received", "waiting_on_doctor", "checking_insurance", "ready", "scheduled"]
PROGRESS: tuple[Progress, ...] = get_args(Progress)
PROGRESS_LABEL: dict[Progress, str] = {
    "received": "We received your order",
    "waiting_on_doctor": "Waiting on your doctor",
    "checking_insurance": "Checking your insurance",
    "ready": "Ready to schedule",
    "scheduled": "Setup scheduled",
}

SLOT_DAYS = 14
"""How many days of slots the patient is offered, from the first day allowed."""
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def progress(stage: str, state: str, *, booked: bool) -> Progress:
    """Where the order stands, in words for a patient. Nothing clinical."""
    if booked or state == "done" or stage in ("handover", "done"):
        return "scheduled"
    if stage == "documents":
        return "waiting_on_doctor"
    if stage in ("eligibility", "same_similar", "authorization"):
        return "checking_insurance"
    if stage in ("registration", "review", "schedule"):
        return "ready"
    return "received"


@dataclass(frozen=True, slots=True)
class SlotRules:
    """The client's setup times."""

    days: tuple[int, ...] = (0, 1, 2, 3, 4)
    """Weekdays, Monday 0 to Sunday 6."""
    opens: str = "08:00"
    closes: str = "17:00"
    minutes: int = 120
    per_time: int = 1
    """How many setups can start at the same time."""
    lead_days: int = 1
    """The first slot offered is this many days after today."""
    time_zone: str = DEFAULT_TIME_ZONE


def check_slot_rules(rules: SlotRules) -> None:
    if not rules.days or any(day not in range(7) for day in rules.days):
        raise ValidationError("choose at least one weekday for setups")
    if clock(rules.opens) >= clock(rules.closes):
        raise ValidationError("the setup hours must start before they end")
    if not 15 <= rules.minutes <= 480:
        raise ValidationError("a setup slot is between 15 and 480 minutes")
    if not 1 <= rules.per_time <= 20:
        raise ValidationError("setups at the same time must be between 1 and 20")
    if not 0 <= rules.lead_days <= 30:
        raise ValidationError("days before the first slot must be between 0 and 30")
    zone(rules.time_zone)


@dataclass(frozen=True, slots=True)
class Slot:
    starts_at: datetime
    """UTC."""
    ends_at: datetime


def slots(now: datetime, rules: SlotRules, taken: Iterable[datetime]) -> list[Slot]:
    """The free slots from the first day allowed, for `SLOT_DAYS` days, in order. A slot is
    free while fewer setups than `per_time` start at that time."""
    where = zone(rules.time_zone)
    counts = Counter(moment.astimezone(UTC) for moment in taken)
    first = now.astimezone(where).date() + timedelta(days=rules.lead_days)
    opens, closes = clock(rules.opens), clock(rules.closes)
    length = timedelta(minutes=rules.minutes)
    found: list[Slot] = []
    for offset in range(SLOT_DAYS):
        day = first + timedelta(days=offset)
        if day.weekday() not in rules.days:
            continue
        start = datetime.combine(day, opens, tzinfo=where)
        end_of_day = datetime.combine(day, closes, tzinfo=where)
        while start + length <= end_of_day:
            begins = start.astimezone(UTC)
            if begins > now and counts[begins] < rules.per_time:
                found.append(Slot(begins, (start + length).astimezone(UTC)))
            start += length
    return found


def _hour(moment: datetime) -> str:
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def day_words(moment: datetime, time_zone: str) -> str:
    """`Tuesday, December 1` in the client's time zone."""
    local = moment.astimezone(zone(time_zone))
    return f"{local:%A}, {local:%B} {local.day}"


def time_words(starts_at: datetime, ends_at: datetime, time_zone: str) -> str:
    """`10:00 AM to 12:00 PM` in the client's time zone."""
    where = zone(time_zone)
    return f"{_hour(starts_at.astimezone(where))} to {_hour(ends_at.astimezone(where))}"


def local_day(moment: datetime, time_zone: str) -> date:
    return moment.astimezone(zone(time_zone)).date()


@dataclass(frozen=True, slots=True)
class Appointment:
    """A setup time. `requested` until a person or a scheduling system confirms it. Kept by
    the shared `scheduling` module since wave 3, step 1, reached through Intake's
    `Appointments` port."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    kind: SetupKind
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus
    requested_at: datetime
    reminder: bool = False
    """The patient asked for a reminder the day before."""
    address: str = ""
    """For a home visit: where. Patient data, stored sealed."""
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    contact_id: UUID | None = None
    """The patient, kept by `contacts`. Lets scheduling name the contact."""
    order_id: UUID | None = None
    """The order, kept by `orders`. Lets the order checks see the setup."""


def live(appointments: Sequence[Appointment]) -> Appointment | None:
    """The appointment that counts: the newest that is not cancelled."""
    kept = [a for a in appointments if a.status != "cancelled"]
    return max(kept, key=lambda a: a.requested_at) if kept else None


def setup_kind(text: str) -> SetupKind:
    for kind in SETUP_KINDS:
        if kind == text:
            return kind
    raise ValidationError("choose a home visit or the clinic")


@dataclass(frozen=True, slots=True)
class Payment:
    """A payment link made for an order through the payment port. No card number is ever
    seen here."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    amount_cents: int
    status: PaymentStatus
    created_at: datetime
    updated_at: datetime
    session_id: str = ""
    url: str = ""
    contact_id: UUID | None = None
    """The patient who pays, so billing applies the payment to the patient's account."""


def money(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"

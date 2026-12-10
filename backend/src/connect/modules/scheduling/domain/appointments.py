"""An appointment on any record, its status, and the table of status moves.

An appointment names its record by a type and an id (no key into another module's table),
and may name the order it is for and the contact. Its window is kept in UTC with the time
zone of its branch, and the address is a snapshot, sealed where it is stored. A status is
never written by a caller: `SchedulingService` checks the move against `MOVES`, stamps the
time and keeps a history line. A rescheduled appointment ends as `rescheduled`, pointing at
the one that replaced it, which points back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.scheduling.domain.calendar import Mode, clean_reason
from connect.platform.common.errors import ConflictError, ValidationError

Status = Literal[
    "requested", "booked", "confirmed", "en_route", "done", "cancelled", "no_show", "rescheduled"
]
STATUSES: tuple[Status, ...] = get_args(Status)
STATUS_LABEL: dict[Status, str] = {
    "requested": "Requested",
    "booked": "Booked",
    "confirmed": "Confirmed",
    "en_route": "On the way",
    "done": "Done",
    "cancelled": "Cancelled",
    "no_show": "No-show",
    "rescheduled": "Rescheduled",
}

MOVES: dict[Status, frozenset[Status]] = {
    "requested": frozenset({"booked", "confirmed", "cancelled", "rescheduled"}),
    "booked": frozenset({"confirmed", "en_route", "done", "cancelled", "no_show", "rescheduled"}),
    "confirmed": frozenset({"en_route", "done", "cancelled", "no_show", "rescheduled"}),
    "en_route": frozenset({"done", "no_show", "cancelled"}),
    "done": frozenset(),
    "cancelled": frozenset(),
    "no_show": frozenset(),
    "rescheduled": frozenset(),
}
"""The only status moves there are. Done, cancelled, no-show and rescheduled are final: a
new appointment is booked instead."""

REASON_NEEDED: frozenset[Status] = frozenset({"cancelled", "no_show", "rescheduled"})
LIVE: frozenset[Status] = frozenset({"requested", "booked", "confirmed", "en_route"})
"""Still to happen."""
KEPT: frozenset[Status] = frozenset({"booked", "confirmed", "en_route", "done"})
"""Booked and not given up: what "an appointment is booked" means to an order check."""
RELEASES: frozenset[Status] = frozenset({"cancelled", "rescheduled"})
"""A move into these gives the resource's time back."""

Origin = Literal["person", "employee", "public_link", "system"]
"""Who booked or moved it: a person, an AI employee (by its module), the contact through a
secure link, or the system (a job)."""
ORIGINS: tuple[Origin, ...] = get_args(Origin)
Source = Literal["person", "intake", "legacy"]

_RECORD_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
MAX_PURPOSE = 60


def status_of(value: str) -> Status:
    for status in STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not an appointment status")


def origin_of(value: str) -> Origin:
    for origin in ORIGINS:
        if origin == value:
            return origin
    return "person"


def clean_record_type(text: str) -> str:
    value = text.strip().lower()
    if not _RECORD_TYPE.match(value):
        raise ValidationError("a record type is 2 to 40 lowercase letters, digits or _")
    return value


def clean_purpose(text: str) -> str:
    value = " ".join(text.split())
    if len(value) > MAX_PURPOSE:
        raise ValidationError(f"a purpose is at most {MAX_PURPOSE} characters")
    return value


def check_move(current: Status, to: Status, reason: str) -> str:
    """The reason, cleaned, when the move is allowed."""
    if to == current:
        raise ConflictError(f"the appointment is already {STATUS_LABEL[to].lower()}")
    if to not in MOVES[current]:
        raise ConflictError(
            f"an appointment that is {STATUS_LABEL[current].lower()} cannot become"
            f" {STATUS_LABEL[to].lower()}"
        )
    return clean_reason(reason, needed=to in REASON_NEEDED)


@dataclass(frozen=True, slots=True)
class Appointment:
    id: UUID
    tenant_id: UUID
    record_type: str
    record_id: UUID
    mode: Mode
    starts_at: datetime
    ends_at: datetime
    time_zone: str
    """The branch's time zone when it was booked: the window is shown in it."""
    status: Status
    created_at: datetime
    updated_at: datetime
    order_id: UUID | None = None
    """The order it is for, kept by `orders` (no foreign key)."""
    contact_id: UUID | None = None
    type_id: UUID | None = None
    purpose: str = ""
    """In the booking module's words (Intake: `setup`)."""
    branch_id: UUID | None = None
    resource_id: UUID | None = None
    seat: int | None = None
    held_until: datetime | None = None
    """While it holds its resource: the end of its window and buffer. None holds nothing."""
    address: str = ""
    """A snapshot of where, sealed where it is stored."""
    reminder: bool = False
    """The contact asked for a reminder (Intake's patients do)."""
    notify: bool = True
    """Scheduling sends its own confirmation and reminder. False when the booking module
    sends its own (Intake does)."""
    booked_origin: Origin = "person"
    booked_by: UUID | None = None
    booked_by_module: str = ""
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    rescheduled_from: UUID | None = None
    rescheduled_to: UUID | None = None
    reminder_sent_at: datetime | None = None
    alerted_at: datetime | None = None
    """When a "Needs you" item was raised for it, unconfirmed close to its time."""
    source: Source = "person"
    legacy_id: str | None = None

    @property
    def holds(self) -> bool:
        return self.held_until is not None


@dataclass(frozen=True, slots=True)
class Move:
    """One line of an appointment's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    appointment_id: UUID
    at: datetime
    from_status: Status | None
    to_status: Status
    origin: Origin
    by_user: UUID | None = None
    by_module: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class BookingDraft:
    """What a booking asks for. Without a resource it is a request a person books later."""

    record_type: str
    record_id: UUID
    starts_at: datetime
    type_id: UUID | None = None
    ends_at: datetime | None = None
    """Only without a type: the type gives the length."""
    mode: Mode | None = None
    branch_id: UUID | None = None
    resource_id: UUID | None = None
    order_id: UUID | None = None
    contact_id: UUID | None = None
    address: str = ""
    purpose: str = ""
    reminder: bool = False
    notify: bool = True
    status: Literal["requested", "booked", "confirmed"] | None = None
    """None: booked with a resource, else requested."""
    source: Source = "person"
    id: UUID | None = None
    """The id the booking module gave it (Intake gives its own). None: a new one."""
    requested_at: datetime | None = None
    """When the booking module took the request. None: now."""
    rescheduled_from: UUID | None = None


@dataclass(frozen=True, slots=True)
class Booker:
    """Who is booking: a person, an AI employee's module, or the contact through a link."""

    origin: Origin
    user_id: UUID | None = None
    module: str = ""

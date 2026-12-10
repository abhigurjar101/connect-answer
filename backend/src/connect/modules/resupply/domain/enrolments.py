"""An enrolment of a contact in a program, each item's next date, and the table of status
moves.

An enrolment is active, paused or stopped (with a reason). Stopped is the end: a contact
who wants supplies again is enrolled again. A status is never written by a caller:
`ResupplyService` checks the move in `MOVES` and keeps a history line.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.resupply.domain.primary import PrimaryLine
from connect.modules.resupply.domain.programs import RecordSource
from connect.platform.common.errors import ConflictError, ValidationError

EnrolmentStatus = Literal["active", "paused", "stopped"]
ENROLMENT_STATUSES: tuple[EnrolmentStatus, ...] = get_args(EnrolmentStatus)

MOVES: dict[EnrolmentStatus, frozenset[EnrolmentStatus]] = {
    "active": frozenset({"paused", "stopped"}),
    "paused": frozenset({"active", "stopped"}),
    "stopped": frozenset(),
}
REASON_NEEDED: frozenset[EnrolmentStatus] = frozenset({"paused", "stopped"})

Origin = Literal["person", "system"]
"""Who moved it: a person, or the module's own job (a device returned, a rental ended)."""


def enrolment_status_of(value: str) -> EnrolmentStatus:
    for status in ENROLMENT_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not an enrolment status")


@dataclass(frozen=True, slots=True)
class EnrolmentItem:
    """One item of an enrolment: its own date when a person or the contact moved it."""

    code: str
    not_before: date | None = None
    """No cycle asks for it before this day (set by "not now", a decline, an order made,
    or a person). Never makes it earlier than allowed."""


@dataclass(frozen=True, slots=True)
class Enrolment:
    id: UUID
    tenant_id: UUID
    program_id: UUID
    contact_id: UUID
    """Kept by `contacts` (no foreign key)."""
    status: EnrolmentStatus
    started_on: date
    created_at: datetime
    updated_at: datetime
    items: tuple[EnrolmentItem, ...] = ()
    order_id: UUID | None = None
    """The order the equipment came on, kept by `orders` (no foreign key)."""
    branch_id: UUID | None = None
    status_reason: str = ""
    next_due_on: date | None = None
    """The soonest date of its items, kept for the lists; worked out again by the job."""
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    primary: tuple[PrimaryLine, ...] = ()
    """The contact's current mask and tubing, when a person set them."""

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(i.code for i in self.items)

    def primary_of(self, role: str) -> PrimaryLine | None:
        return next((line for line in self.primary if line.role == role), None)

    def item(self, code: str) -> EnrolmentItem | None:
        return next((i for i in self.items if i.code == code), None)


@dataclass(frozen=True, slots=True)
class EnrolmentMove:
    """One line of an enrolment's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    enrolment_id: UUID
    from_status: EnrolmentStatus | None
    to_status: EnrolmentStatus
    at: datetime
    origin: Origin = "person"
    by_user: UUID | None = None
    reason: str = ""


def check_enrolment_move(current: EnrolmentStatus, to: EnrolmentStatus, reason: str) -> str:
    """The reason, cleaned, when the move is in the table."""
    if to == current:
        raise ConflictError(f"the enrolment is already {to}")
    if to not in MOVES[current]:
        raise ConflictError(f"an enrolment that is {current} cannot be made {to}")
    cleaned = " ".join(reason.split())
    if len(cleaned) > 500:
        raise ValidationError("a reason is at most 500 characters")
    if to in REASON_NEEDED and not cleaned:
        raise ValidationError("say why")
    return cleaned

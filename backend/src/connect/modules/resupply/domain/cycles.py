"""A cycle: one round of asking a contact what they need, their answer, and the order it
made.

A cycle opens when items are due, asks the contact (through `messaging`) up to the
program's number of times, and then tells a person (a "Needs you" item). The contact's
answer, or a staff member's entry of it, is the confirmation: the items and quantities,
and whether the address or the insurance changed. Only a confirmed cycle makes an order,
once. Declined and "not now" close it with the next date set. Statuses move by `MOVES`,
with history; ordered, declined, not now and cancelled are the end.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.resupply.domain.detail import OrderDetail
from connect.modules.resupply.domain.programs import MAX_QUANTITY, RecordSource, clean_code
from connect.platform.common.errors import ConflictError, ValidationError

CycleStatus = Literal[
    "open", "asking", "escalated", "confirmed", "ordered", "declined", "not_now", "cancelled"
]
CYCLE_STATUSES: tuple[CycleStatus, ...] = get_args(CycleStatus)
LIVE: frozenset[CycleStatus] = frozenset({"open", "asking", "escalated", "confirmed"})
"""A cycle still in hand: one per enrolment at a time (the database holds it)."""
ANSWERABLE: frozenset[CycleStatus] = frozenset({"open", "asking", "escalated"})

MOVES: dict[CycleStatus, frozenset[CycleStatus]] = {
    "open": frozenset({"asking", "escalated", "confirmed", "declined", "not_now", "cancelled"}),
    "asking": frozenset({"escalated", "confirmed", "declined", "not_now", "cancelled"}),
    "escalated": frozenset({"confirmed", "declined", "not_now", "cancelled"}),
    "confirmed": frozenset({"ordered", "cancelled"}),
    "ordered": frozenset(),
    "declined": frozenset(),
    "not_now": frozenset(),
    "cancelled": frozenset(),
}
REASON_NEEDED: frozenset[CycleStatus] = frozenset({"cancelled"})

ConfirmedBy = Literal["person", "contact"]
"""A staff member typed the answer, or the contact gave it (a reply, a call, a link)."""
Origin = Literal["person", "system", "contact"]

MAX_ADDRESS = 300
MAX_NOTE = 500


def cycle_status_of(value: str) -> CycleStatus:
    for status in CYCLE_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a cycle status")


@dataclass(frozen=True, slots=True)
class CycleItem:
    code: str
    label: str
    eligible_on: date
    due_on: date
    quantity: int
    """What was suggested."""
    max_quantity: int
    confirmed_quantity: int | None = None
    """What the contact confirmed; None before a confirmation, 0 for "not this one"."""
    product: str = ""
    """The product and size of the contact's primary mask or tubing, when this item is
    one (copied when the cycle opens)."""


@dataclass(frozen=True, slots=True)
class Confirmation:
    """What the contact said they need, as recorded."""

    by: ConfirmedBy
    quantities: tuple[tuple[str, int], ...]
    """Item code and quantity, 0 for an item not wanted this time."""
    address_changed: bool = False
    new_address: str = ""
    """Sealed where it is stored."""
    insurance_changed: bool = False
    insurance_note: str = ""
    """Sealed where it is stored."""
    reference: str = ""
    """How the answer came: a reply's message id, a call, the contact's link."""
    answers: tuple[tuple[UUID, str, str], ...] = ()
    """Answers to the cycle's questions given with it: the question set, the question's
    key and the answer."""


@dataclass(frozen=True, slots=True)
class Cycle:
    id: UUID
    tenant_id: UUID
    enrolment_id: UUID
    program_id: UUID
    contact_id: UUID
    status: CycleStatus
    due_on: date
    items: tuple[CycleItem, ...]
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None
    attempts: int = 0
    last_attempt_at: datetime | None = None
    escalated_at: datetime | None = None
    confirmed_at: datetime | None = None
    confirmed_by: ConfirmedBy | None = None
    confirmed_by_user: UUID | None = None
    confirmed_reference: str = ""
    address_changed: bool = False
    new_address: str = ""
    insurance_changed: bool = False
    insurance_note: str = ""
    order_id: UUID | None = None
    """The draft order made from the confirmation, kept by `orders`."""
    next_on: date | None = None
    """For "not now": the day the contact named."""
    outcome_reason: str = ""
    review_reason: str = ""
    """Why a person must look before the order is made (an answer asked for it). Empty
    once a person released it, or when nothing asked for it."""
    source: RecordSource = "person"
    legacy_id: str | None = None
    owner_id: UUID | None = None
    """The person who owns the resupply order (t_0084); the draft order gets them."""
    assignee_id: UUID | None = None
    """The person it is assigned to (t_0084); the draft order gets them."""
    detail: OrderDetail = field(default_factory=OrderDetail)
    """What a person set for the order before it is made (`domain/detail.py`)."""

    @property
    def live(self) -> bool:
        return self.status in LIVE

    def item(self, code: str) -> CycleItem | None:
        return next((i for i in self.items if i.code == code), None)

    def wanted(self) -> tuple[CycleItem, ...]:
        """The items confirmed with a quantity."""
        return tuple(i for i in self.items if (i.confirmed_quantity or 0) > 0)


@dataclass(frozen=True, slots=True)
class CycleMove:
    """One line of a cycle's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    cycle_id: UUID
    from_status: CycleStatus | None
    to_status: CycleStatus
    at: datetime
    origin: Origin = "system"
    by_user: UUID | None = None
    reason: str = ""


def check_cycle_move(current: CycleStatus, to: CycleStatus, reason: str) -> str:
    if to == current:
        raise ConflictError(f"the cycle is already {to.replace('_', ' ')}")
    if to not in MOVES[current]:
        raise ConflictError(
            f"a cycle that is {current.replace('_', ' ')} cannot be made {to.replace('_', ' ')}"
        )
    cleaned = " ".join(reason.split())
    if len(cleaned) > MAX_NOTE:
        raise ValidationError(f"a reason is at most {MAX_NOTE} characters")
    if to in REASON_NEEDED and not cleaned:
        raise ValidationError("say why")
    return cleaned


def apply_confirmation(
    items: Sequence[CycleItem], confirmation: Confirmation, today: date, lead_days: int
) -> tuple[CycleItem, ...]:
    """The cycle's items with the confirmed quantities. Every item named must be one of the
    cycle's, at most its most, and not yet too early to send; items not named are not
    wanted this time. At least one item must be wanted."""
    by_code = {i.code: i for i in items}
    quantities: dict[str, int] = {}
    for code, quantity in confirmation.quantities:
        cleaned = clean_code(code)
        if cleaned in quantities:
            raise ValidationError(f"{cleaned} is named twice")
        found = by_code.get(cleaned)
        if found is None:
            raise ValidationError(f"{cleaned} is not an item of this cycle")
        if isinstance(quantity, bool) or not 0 <= quantity <= MAX_QUANTITY:
            raise ValidationError(f"the quantity of {cleaned} is 0 to {MAX_QUANTITY}")
        if quantity > found.max_quantity:
            raise ValidationError(f"at most {found.max_quantity} of {cleaned} may be sent")
        if quantity > 0 and (found.due_on - today).days > lead_days:
            raise ValidationError(f"{cleaned} may not be confirmed before {found.due_on}")
        quantities[cleaned] = quantity
    if not any(q > 0 for q in quantities.values()):
        raise ValidationError("confirm at least one item with a quantity")
    return tuple(
        CycleItem(
            code=i.code,
            label=i.label,
            eligible_on=i.eligible_on,
            due_on=i.due_on,
            quantity=i.quantity,
            max_quantity=i.max_quantity,
            confirmed_quantity=quantities.get(i.code, 0),
            product=i.product,
        )
        for i in items
    )


def clean_confirmation(confirmation: Confirmation) -> Confirmation:
    address = " ".join(confirmation.new_address.split())
    note = " ".join(confirmation.insurance_note.split())
    if confirmation.address_changed and not address:
        raise ValidationError("give the new address")
    if len(address) > MAX_ADDRESS:
        raise ValidationError(f"an address is at most {MAX_ADDRESS} characters")
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    reference = " ".join(confirmation.reference.split())[:200]
    return Confirmation(
        by=confirmation.by,
        quantities=confirmation.quantities,
        address_changed=confirmation.address_changed,
        new_address=address if confirmation.address_changed else "",
        insurance_changed=confirmation.insurance_changed or bool(note),
        insurance_note=note,
        reference=reference,
        answers=confirmation.answers,
    )


MAX_ITEMS = 40


def added_item(
    items: Sequence[CycleItem], code: str, label: str, quantity: int, today: date
) -> tuple[CycleItem, ...]:
    """The cycle's items with one more product a person added (the old "Add Product"):
    due today, at most the quantity asked for."""
    cleaned = clean_code(code)
    if any(i.code == cleaned for i in items):
        raise ConflictError(f"{cleaned} is already a product of this order")
    if len(items) >= MAX_ITEMS:
        raise ValidationError(f"an order has at most {MAX_ITEMS} products")
    if isinstance(quantity, bool) or not 1 <= quantity <= MAX_QUANTITY:
        raise ValidationError(f"the quantity of {cleaned} is 1 to {MAX_QUANTITY}")
    name = " ".join(label.split())
    if len(name) > 120:
        raise ValidationError("a product name is at most 120 characters")
    return (
        *items,
        CycleItem(
            code=cleaned,
            label=name,
            eligible_on=today,
            due_on=today,
            quantity=quantity,
            max_quantity=quantity,
        ),
    )


def order_needed_on(items: Sequence[CycleItem], today: date) -> date:
    """The day the order is needed: never before any wanted item may be sent."""
    days = [i.due_on for i in items if (i.confirmed_quantity or 0) > 0]
    return max([today, *days])

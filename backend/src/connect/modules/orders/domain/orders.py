"""An order and its items, its medical part, and the table of status moves.

The generic part of an order holds no medical field. What is medical, or was sealed before
the order moved here (each item's diagnoses and notes, the medical necessity, and the
details the module that made the order keeps with it), sits in the medical part, which is
sealed where it is stored and read only behind its own permission.

A status is never written by a caller: `OrderService.move` asks the order workflow, whose
first version is `MOVES`, stamps the status before and the server's time, and keeps a
history line.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.paperwork import PaperMedical
from connect.platform.common.errors import ConflictError, ValidationError

OrderStatus = Literal["open", "on_hold", "done", "cancelled"]
STATUSES: tuple[OrderStatus, ...] = get_args(OrderStatus)
STATUS_LABEL: dict[OrderStatus, str] = {
    "open": "Open",
    "on_hold": "On hold",
    "done": "Completed",
    "cancelled": "Cancelled",
}

OrderSource = Literal["person", "intake", "resupply", "compliance", "legacy"]
"""Who made the order: a person, the Intake employee, a resupply cycle's confirmation, a
compliance result (met, or a long-term check), or a loader of the existing product's
records."""
SOURCES: tuple[OrderSource, ...] = get_args(OrderSource)

OrderPurpose = Literal["delivery", "pickup", "exchange"]
"""What the order does: delivers items, picks up equipment the contact has, or swaps it."""
PURPOSES: tuple[OrderPurpose, ...] = get_args(OrderPurpose)
PURPOSE_LABEL: dict[OrderPurpose, str] = {
    "delivery": "Delivery",
    "pickup": "Pickup",
    "exchange": "Exchange",
}

MadeFrom = Literal["", "copy", "split", "pickup", "exchange"]
"""How the order was made from another one (`from_order_id`). Empty: made on its own."""

Approval = Literal["", "pending", "approved", "rejected"]
"""An order of a type that needs approval starts pending; an approver approves or rejects
it. Empty: the order needs no approval."""
APPROVALS: tuple[Approval, ...] = get_args(Approval)

MOVES: dict[OrderStatus, frozenset[OrderStatus]] = {
    "open": frozenset({"on_hold", "done", "cancelled"}),
    "on_hold": frozenset({"open", "done", "cancelled"}),
    "done": frozenset({"open"}),
    "cancelled": frozenset({"open"}),
}
"""The only status moves there are. Moving a completed order back to open is a reopen, which
anything downstream (billing, later) may forbid through the `ReopenGuard` port."""

REASON_NEEDED: frozenset[OrderStatus] = frozenset({"on_hold", "cancelled"})
"""Putting an order on hold or cancelling it needs a reason, and so does every reopen."""

MAX_ITEMS = 60
MAX_DIAGNOSES = 12
MAX_REASON = 500
MAX_NECESSITY = 4000
MAX_NOTES = 255

_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")
_NPI = re.compile(r"^\d{10}$")


@dataclass(frozen=True, slots=True)
class Item:
    """One thing on the order: a product or service code and a quantity."""

    id: UUID
    code: str
    """The product or service code (for a medical supplier, an HCPCS code)."""
    quantity: int = 1
    charge_cents: int | None = None
    authorization_required: bool | None = None
    """Whether a payer must approve this item first. None when not known."""
    price_type: str = ""
    """A code of the client's `price_type` list, such as rental or purchase."""
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MedicalLine:
    """The medical part of one item: its diagnoses and a person's notes on it."""

    item_id: UUID
    diagnoses: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True, slots=True)
class MedicalPart:
    """What is sealed with an order. Read and changed only behind `orders.medical.*`."""

    lines: tuple[MedicalLine, ...] = ()
    necessity: str = ""
    """Why the order is medically needed, in a person's words."""
    details: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """What the module that made the order keeps sealed with it (Intake: its order screen's
    details, the delivery address and instructions among them). Never shown on the orders
    routes; kept unchanged when a person changes the medical part."""
    papers: Mapping[str, PaperMedical] = field(default_factory=dict[str, PaperMedical])
    """What each paper of the order says (its diagnoses and answers), by the paper's id.
    Kept unchanged when the items' lines or the necessity change."""

    def line(self, item_id: UUID) -> MedicalLine:
        return next((line for line in self.lines if line.item_id == item_id), MedicalLine(item_id))

    def paper(self, paper_id: UUID) -> PaperMedical:
        return self.papers.get(str(paper_id), PaperMedical())

    @property
    def diagnoses(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(code for line in self.lines for code in line.diagnoses))


@dataclass(frozen=True, slots=True)
class Order:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    """The contact the order is for, kept by `contacts` (no foreign key)."""
    number: str
    status: OrderStatus
    created_at: datetime
    updated_at: datetime
    items: tuple[Item, ...] = ()
    order_type: str = ""
    """A code of the `order_type` list, which belongs to orders."""
    branch_id: UUID | None = None
    order_date: str = ""
    needed_date: str = ""
    """ISO dates, or empty."""
    self_pay: bool = False
    """The contact pays: the insurance and authorization checks do not apply."""
    prescriber_name: str = ""
    prescriber_npi: str = ""
    """Who ordered it, when someone did (for a medical supplier, the ordering doctor)."""
    external_id: str = ""
    """The order's id in the client's own system, once it is entered there."""
    status_changed_at: datetime | None = None
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: OrderSource = "person"
    legacy_id: str | None = None
    """The order's id in the existing product, for loading its records later. Never shown
    in a browser."""
    medical: MedicalPart = field(default_factory=MedicalPart)
    assignee_id: UUID | None = None
    """The person of the organization who works the order, when one is chosen."""
    purpose: OrderPurpose = "delivery"
    from_order_id: UUID | None = None
    """The order this one was made from: the order copied, the order picked up or
    exchanged, or for a split the first order of the family (its number is the base)."""
    made_from: MadeFrom = ""
    split_count: int = 0
    """On the first order of a family: how many child orders were split from it."""
    approval: Approval = ""
    approval_by: UUID | None = None
    approval_at: datetime | None = None
    approval_note: str = ""
    owner_id: UUID | None = None
    """The person answerable for the order (t_0079), beside the assignee who works it."""
    warehouse_id: UUID | None = None
    """The inventory location that fills the order; stock is held from it by default."""
    deleted_at: datetime | None = None
    """A draft order deleted by a person: cancelled and left out of the lists, never
    removed (see `connect.modules.orders.domain.desk.delete_refusal`)."""
    deleted_by: UUID | None = None
    delete_reason: str = ""
    # t_0102 (wave 3): the referring provider beside the prescriber, the primary care
    # provider, and the payer contract the order (and its claims) are under.
    referring_name: str = ""
    referring_npi: str = ""
    """Who referred the patient, when not (only) the prescriber. Carried to the claim."""
    pcp_name: str = ""
    pcp_npi: str = ""
    contract_id: UUID | None = None
    """The billing contract (kept by `billing`, no key) the order is under."""

    @property
    def codes(self) -> frozenset[str]:
        return frozenset(item.code for item in self.items)

    @property
    def closed(self) -> bool:
        """Completed or cancelled: only a status move changes it."""
        return self.status in ("done", "cancelled")


@dataclass(frozen=True, slots=True)
class StatusMove:
    """One line of an order's status history. Only ever added."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    from_status: OrderStatus | None
    """None for the line written when the order was made."""
    to_status: OrderStatus
    at: datetime
    """The server's time of the move."""
    by_user: UUID | None = None
    by_module: str = ""
    """The module or employee that moved it (`intake`), when no person did."""
    reason: str = ""


def status_of(value: object) -> OrderStatus:
    for status in STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not an order status")


def is_reopen(current: OrderStatus, to: OrderStatus) -> bool:
    return current in ("done", "cancelled") and to == "open"


def check_move(current: OrderStatus, to: OrderStatus, reason: str) -> str:
    """The reason, cleaned, when the move is in the table. A move that is not is refused."""
    if to == current:
        raise ConflictError(f"the order is already {STATUS_LABEL[to].lower()}")
    if to not in MOVES[current]:
        raise ConflictError(
            f"an order that is {STATUS_LABEL[current].lower()} cannot be made "
            f"{STATUS_LABEL[to].lower()}"
        )
    cleaned = " ".join(reason.split())
    if len(cleaned) > MAX_REASON:
        raise ValidationError(f"the reason can be at most {MAX_REASON} characters")
    if not cleaned and (to in REASON_NEEDED or is_reopen(current, to)):
        raise ValidationError("say why the status changes")
    return cleaned


def clean_code(value: object, what: str = "each item") -> str:
    code = "".join(str(value or "").split()).upper()
    if not code:
        raise ValidationError(f"{what} needs a code")
    if not _CODE.match(code):
        raise ValidationError(f"{code[:24]} is not a code")
    return code


def clean_date(value: object, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(f"{what} is not a date") from None


def clean_npi(value: object) -> str:
    text = "".join(str(value or "").split())
    if text and not _NPI.match(text):
        raise ValidationError("an NPI has 10 digits")
    return text


def clean_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def clean_item(
    item_id: UUID,
    *,
    code: object,
    quantity: object = 1,
    charge_cents: object = None,
    authorization_required: bool | None = None,
    price_type: str = "",
    modifiers: Sequence[str] = (),
) -> Item:
    cleaned = clean_code(code)
    try:
        units = 1 if quantity is None or quantity == "" else int(str(quantity))
    except ValueError:
        raise ValidationError(f"the quantity for {cleaned} is not a number") from None
    if not 1 <= units <= 999999:
        raise ValidationError(f"the quantity for {cleaned} must be at least 1")
    cents: int | None = None
    if charge_cents is not None and charge_cents != "":
        try:
            cents = int(str(charge_cents))
        except ValueError:
            raise ValidationError(f"the charge for {cleaned} is not an amount") from None
        if cents < 0:
            raise ValidationError(f"the charge for {cleaned} cannot be negative")
    marks = tuple(" ".join(m.split()).upper() for m in modifiers if m.strip())
    if len(marks) > 4:
        raise ValidationError(f"{cleaned} can have at most four modifiers")
    return Item(
        id=item_id,
        code=cleaned,
        quantity=units,
        charge_cents=cents,
        authorization_required=authorization_required,
        price_type=price_type.strip(),
        modifiers=marks,
    )


def check_items(items: Sequence[Item]) -> tuple[Item, ...]:
    """No more than `MAX_ITEMS`, and no code twice."""
    if len(items) > MAX_ITEMS:
        raise ValidationError(f"an order can have at most {MAX_ITEMS} items")
    seen: set[str] = set()
    for item in items:
        if item.code in seen:
            raise ValidationError(f"{item.code} is on the order twice")
        seen.add(item.code)
    return tuple(items)


def clean_diagnoses(values: Sequence[str], code: str) -> tuple[str, ...]:
    found = tuple("".join(value.split()).upper() for value in values if value.strip())
    if len(found) != len(set(found)):
        raise ValidationError(f"a diagnosis is given twice for {code}")
    if len(found) > MAX_DIAGNOSES:
        raise ValidationError(f"{code} can have at most {MAX_DIAGNOSES} diagnoses")
    for value in found:
        if not _CODE.match(value):
            raise ValidationError(f"{value[:24]} is not a diagnosis code")
    return found


def medical_after_items(medical: MedicalPart, items: Sequence[Item]) -> MedicalPart:
    """The medical part with only the lines of items still on the order, in their order."""
    by_item = {line.item_id: line for line in medical.lines}
    lines = tuple(by_item[item.id] for item in items if item.id in by_item)
    return MedicalPart(
        lines=lines, necessity=medical.necessity, details=medical.details, papers=medical.papers
    )


def purpose_of(value: object) -> OrderPurpose:
    for purpose in PURPOSES:
        if purpose == value:
            return purpose
    return "delivery"


def made_from_of(value: object) -> MadeFrom:
    made_from: tuple[MadeFrom, ...] = get_args(MadeFrom)
    for made in made_from:
        if made == value:
            return made
    return ""


def approval_of(value: object) -> Approval:
    for approval in APPROVALS:
        if approval == value:
            return approval
    return ""

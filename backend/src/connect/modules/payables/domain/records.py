"""Vendors, purchase orders, receipts, bills, payments, credits, the ledger, the settings,
and the tables of status moves.

Money is an integer count of the currency's minor unit (cents for USD) with its ISO
currency code; a document has one currency. A vendor keeps no bank details: only a sealed
remittance note and the name of a secret in the secret store where a person keeps them.

A purchase order is draft, approved, sent, partly received, received or closed; or
cancelled. Receiving moves it between sent, partly received and received. A bill is
entered, matched, approved, scheduled or paid; or void. Every move is a history line.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

PoStatus = Literal[
    "draft", "approved", "sent", "partly_received", "received", "closed", "cancelled"
]
PO_STATUSES: tuple[PoStatus, ...] = get_args(PoStatus)
PO_MOVES: dict[PoStatus, frozenset[PoStatus]] = {
    "draft": frozenset({"approved", "cancelled"}),
    "approved": frozenset({"sent", "cancelled"}),
    "sent": frozenset({"partly_received", "received", "cancelled"}),
    "partly_received": frozenset({"received", "closed"}),
    "received": frozenset({"closed"}),
    "closed": frozenset(),
    "cancelled": frozenset(),
}
"""Receiving makes the moves to partly received and received; a person makes the rest.
Closing a partly received order (the rest will not come) and cancelling need a reason."""
PO_BILLABLE: frozenset[PoStatus] = frozenset(
    {"approved", "sent", "partly_received", "received", "closed"}
)

BillStatus = Literal["entered", "matched", "approved", "scheduled", "paid", "void", "closed"]
BILL_STATUSES: tuple[BillStatus, ...] = get_args(BillStatus)
BILL_MOVES: dict[BillStatus, frozenset[BillStatus]] = {
    "entered": frozenset({"matched", "void", "closed"}),
    "matched": frozenset({"approved", "void", "closed"}),
    "approved": frozenset({"scheduled", "paid", "void"}),
    "scheduled": frozenset({"approved", "paid", "void"}),
    "paid": frozenset({"approved"}),
    "void": frozenset(),
    "closed": frozenset(),
}
"""Paid back to approved only when a payment is voided. Void is the end. Closed is an
invoice settled with no payable (reconciled to orders, nothing owed): the end too."""
POSTED: frozenset[BillStatus] = frozenset({"approved", "scheduled", "paid"})
"""A bill counts in the ledger from its approval."""

PaymentMethod = Literal["check", "ach", "wire", "card", "cash", "other"]
PAYMENT_METHODS: tuple[PaymentMethod, ...] = get_args(PaymentMethod)
LedgerKind = Literal["bill", "payment", "credit", "credit_applied", "reversal"]
AddressKind = Literal["remit_to", "order_from", "other"]
RecordKind = Literal["purchase_order", "bill", "purchase", "vendor"]
"""A vendor's lines are its audit: added, details changed, switched off or on (t_0087)."""
RecordSource = Literal["person", "legacy"]
SentVia = Literal["email", "edi", "portal", "other"]
SENT_VIA: tuple[SentVia, ...] = get_args(SentVia)
"""How an order reached the vendor: by email or EDI or a vendor's portal through the
`VendorOrdering` port, or by other means a person reports (phone, paper)."""
ON_ORDER: frozenset[PoStatus] = frozenset({"approved", "sent", "partly_received"})
"""An order whose lines not yet received count as on order."""
MAX_TRACKING = 20

MAX_LINES = 200
MAX_QUANTITY = 1_000_000
MAX_AMOUNT = 10**13
"""The most minor units one line, document or payment may be (100 billion in a two-place
currency)."""
MAX_TEXT = 500
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_SECRET_REF = re.compile(r"^[a-z0-9][a-z0-9-]{2,126}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")


def _one_of[T: str](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{str(value)[:30]} is not {what}")


def po_status_of(value: object) -> PoStatus:
    return _one_of(value, PO_STATUSES, "a purchase order status")


def bill_status_of(value: object) -> BillStatus:
    return _one_of(value, BILL_STATUSES, "a bill status")


def method_of(value: object) -> PaymentMethod:
    return _one_of(value, PAYMENT_METHODS, "a payment method")


def clean_text(value: object, limit: int = MAX_TEXT, what: str = "the text") -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_currency(value: object) -> str:
    text = str(value or "").strip().upper()
    if not _CURRENCY.match(text):
        raise ValidationError("a currency is three letters, such as USD")
    return text


def clean_secret_ref(value: object) -> str:
    """The name of a secret in the secret store, never the secret itself."""
    text = str(value or "").strip()
    if text and not _SECRET_REF.match(text):
        raise ValidationError(
            "a secret reference is the secret's name: lower case letters, digits and -"
        )
    return text


def clean_email(value: object) -> str:
    text = str(value or "").strip().lower()
    if text and (len(text) > 254 or not _EMAIL.match(text)):
        raise ValidationError("that is not an email address")
    return text


def check_quantity(value: int) -> int:
    if isinstance(value, bool) or not 1 <= value <= MAX_QUANTITY:
        raise ValidationError(f"a quantity is 1 to {MAX_QUANTITY:,}")
    return value


def check_amount(value: int, *, positive: bool = False) -> int:
    low = 1 if positive else 0
    if isinstance(value, bool) or not low <= value <= MAX_AMOUNT:
        raise ValidationError("that amount is out of range")
    return value


Gender = Literal["", "male", "female", "other", "unknown"]
GENDERS: tuple[Gender, ...] = get_args(Gender)
MAX_MODIFIERS = 4
_MODIFIER = re.compile(r"^[A-Z0-9]{2}$")


def clean_modifiers(values: object) -> tuple[str, ...]:
    """A line's billing modifiers (such as NU, RR, KX): two letters or digits each, at
    most four, in the order given, each once."""
    if values is None:
        return ()
    if isinstance(values, str):
        values = re.split(r"[\s,]+", values)
    if not isinstance(values, list | tuple):
        raise ValidationError("modifiers are a list")
    kept: list[str] = []
    for value in values:  # pyright: ignore[reportUnknownVariableType]
        code = str(value).strip().upper()  # pyright: ignore[reportUnknownArgumentType]
        if not code:
            continue
        if not _MODIFIER.match(code):
            raise ValidationError(f"modifier {code[:10]} is two letters or digits")
        if code not in kept:
            kept.append(code)
    if len(kept) > MAX_MODIFIERS:
        raise ValidationError(f"a line has at most {MAX_MODIFIERS} modifiers")
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class BillPatient:
    """Whom an outside provider's invoice is for, as typed from it: kept sealed."""

    first_name: str = ""
    last_name: str = ""
    gender: Gender = ""
    dob: date | None = None
    policy_number: str = ""

    @property
    def empty(self) -> bool:
        return not (
            self.first_name or self.last_name or self.gender or self.dob or self.policy_number
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "first_name": self.first_name,
            "last_name": self.last_name,
            "gender": self.gender,
            "dob": self.dob.isoformat() if self.dob else "",
            "policy_number": self.policy_number,
        }

    @classmethod
    def of(cls, value: Mapping[str, Any]) -> BillPatient:
        dob = str(value.get("dob") or "")
        return cls(
            first_name=str(value.get("first_name", "")),
            last_name=str(value.get("last_name", "")),
            gender=_one_of(str(value.get("gender", "")), GENDERS, "a gender"),
            dob=date.fromisoformat(dob) if dob else None,
            policy_number=str(value.get("policy_number", "")),
        )


def clean_patient(patient: BillPatient | None, today: date) -> BillPatient | None:
    if patient is None:
        return None
    cleaned = BillPatient(
        first_name=clean_text(patient.first_name, 100, "a first name"),
        last_name=clean_text(patient.last_name, 100, "a last name"),
        gender=_one_of(patient.gender, GENDERS, "a gender"),
        dob=patient.dob,
        policy_number=clean_text(patient.policy_number, 60, "a policy number"),
    )
    if cleaned.dob is not None and (cleaned.dob > today or cleaned.dob.year < 1900):
        raise ValidationError("that date of birth is not possible")
    return None if cleaned.empty else cleaned


@dataclass(frozen=True, slots=True)
class Address:
    kind: AddressKind
    line1: str
    line2: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""
    country: str = ""


@dataclass(frozen=True, slots=True)
class Vendor:
    id: UUID
    tenant_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    code: str = ""
    email: str = ""
    phone: str = ""
    addresses: tuple[Address, ...] = ()
    terms_days: int = 30
    """Days from the bill date a bill is due, unless the bill says otherwise."""
    currency: str = "USD"
    tax_form_received: bool = False
    """Whether the vendor's tax form is on file."""
    remittance_note: str = ""
    """How the vendor wants to be paid, in words. Sealed; never bank account numbers."""
    remittance_secret_ref: str = ""
    """The name of the secret-store entry where a person keeps the bank details."""
    active: bool = True
    created_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class PoLine:
    id: UUID
    line_no: int
    quantity: int
    unit_cost: int
    """Minor units each."""
    item_id: UUID | None = None
    """The inventory item, or None for a line that is not stock (a service, freight)."""
    description: str = ""
    received: int = 0
    vendor_part_number: str = ""
    """The vendor's own number for the item, from the vendor's catalog."""
    purchase_unit: str = ""
    """What the quantity counts (a case); blank: the item's own unit."""
    units_per: int = 1
    """Stock units in one of `quantity` (a case of 10: 10). The cost is per purchase
    unit; receiving puts quantity x units_per into stock."""

    @property
    def amount(self) -> int:
        return self.quantity * self.unit_cost


@dataclass(frozen=True, slots=True)
class PurchaseOrder:
    id: UUID
    tenant_id: UUID
    number: str
    vendor_id: UUID
    status: PoStatus
    currency: str
    created_at: datetime
    updated_at: datetime
    lines: tuple[PoLine, ...] = ()
    expected_on: date | None = None
    notes: str = ""
    status_reason: str = ""
    approved_by: UUID | None = None
    approved_at: datetime | None = None
    created_by: UUID | None = None
    sent_via: SentVia | None = None
    sent_to: str = ""
    """The address or account it was sent to."""
    sent_reference: str = ""
    """The outside system's reference of the order sent, when there is one."""
    tracking: tuple[str, ...] = ()
    """The carriers' tracking numbers of what is on its way."""
    copied_from: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None

    @property
    def total(self) -> int:
        return sum(line.amount for line in self.lines)


@dataclass(frozen=True, slots=True)
class VendorItem:
    """One line of a vendor's catalog: an inventory item the vendor sells, the vendor's
    own number for it, and what it costs from them."""

    id: UUID
    tenant_id: UUID
    vendor_id: UUID
    item_id: UUID
    unit_cost: int
    """Minor units each, in `currency`."""
    currency: str
    created_at: datetime
    updated_at: datetime
    vendor_part_number: str = ""
    minimum_order: int = 1
    """The fewest the vendor sells at once."""
    preferred: bool = False
    """The vendor to order this item from first; one per item."""
    active: bool = True
    notes: str = ""
    created_by: UUID | None = None
    purchase_unit: str = ""
    """What the vendor sells it in (a case); blank with no `units_per_purchase`: the
    item's own purchase unit."""
    units_per_purchase: int | None = None
    """Stock units in one purchase unit from this vendor; None: the item's own. The cost
    is per purchase unit."""


def sent_via_of(value: object) -> SentVia:
    return _one_of(value, SENT_VIA, "a way of sending")


@dataclass(frozen=True, slots=True)
class ReceiptLine:
    id: UUID
    po_line_id: UUID
    quantity: int
    lot: str = ""
    expires_on: date | None = None
    serials: tuple[str, ...] = ()
    movement_ids: tuple[UUID, ...] = ()
    """The inventory movements the receipt made."""


@dataclass(frozen=True, slots=True)
class Receipt:
    id: UUID
    tenant_id: UUID
    po_id: UUID
    idempotency_key: str
    received_on: date
    created_at: datetime
    lines: tuple[ReceiptLine, ...] = ()
    location_id: UUID | None = None
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class BillLine:
    id: UUID
    line_no: int
    quantity: int
    unit_cost: int
    description: str = ""
    po_line_id: UUID | None = None
    modifiers: tuple[str, ...] = ()
    """Billing modifiers of the line, as the invoice gives them (t_0087)."""

    @property
    def amount(self) -> int:
        return self.quantity * self.unit_cost


@dataclass(frozen=True, slots=True)
class Bill:
    id: UUID
    tenant_id: UUID
    vendor_id: UUID
    invoice_number: str
    """The vendor's own number for the bill."""
    bill_date: date
    due_date: date
    currency: str
    status: BillStatus
    created_at: datetime
    updated_at: datetime
    lines: tuple[BillLine, ...] = ()
    po_id: UUID | None = None
    notes: str = ""
    status_reason: str = ""
    issues: tuple[str, ...] = ()
    """What the last match found wrong."""
    alerted: bool = False
    """Whether a "Needs you" item was raised for the issues."""
    scheduled_on: date | None = None
    entered_by: UUID | None = None
    approved_by: UUID | None = None
    approved_at: datetime | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    adjusted: int = 0
    """What adjustments by reason took off the lines, in minor units."""
    patient: BillPatient | None = None
    """Whom an outside provider's invoice is for, as typed from it (t_0087)."""

    @property
    def gross(self) -> int:
        """What the lines add up to."""
        return sum(line.amount for line in self.lines)

    @property
    def total(self) -> int:
        """What is owed: the lines less the adjustments."""
        return self.gross - self.adjusted


@dataclass(frozen=True, slots=True)
class PaymentLine:
    bill_id: UUID
    amount: int


@dataclass(frozen=True, slots=True)
class Payment:
    """A payment a person made outside this system and reports here."""

    id: UUID
    tenant_id: UUID
    vendor_id: UUID
    paid_on: date
    method: PaymentMethod
    currency: str
    created_at: datetime
    lines: tuple[PaymentLine, ...] = ()
    reference: str = ""
    """The check number or the bank's reference."""
    comments: str = ""
    """What the person recording it wrote (t_0087)."""
    recorded_by: UUID | None = None
    voided_at: datetime | None = None
    void_reason: str = ""
    source: RecordSource = "person"
    legacy_id: str | None = None

    @property
    def total(self) -> int:
        return sum(line.amount for line in self.lines)


@dataclass(frozen=True, slots=True)
class Credit:
    """A vendor's credit note: money the vendor owes back, applied to bills."""

    id: UUID
    tenant_id: UUID
    vendor_id: UUID
    number: str
    credit_date: date
    currency: str
    amount: int
    created_at: datetime
    reason: str = ""
    recorded_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One movement of what is owed to a vendor. Only ever added; positive is owed."""

    id: UUID
    tenant_id: UUID
    posting_id: UUID
    at: datetime
    kind: LedgerKind
    vendor_id: UUID
    amount: int
    currency: str
    bill_id: UUID | None = None
    payment_id: UUID | None = None
    credit_id: UUID | None = None
    reverses_id: UUID | None = None
    note: str = ""
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class StatusMove:
    id: UUID
    tenant_id: UUID
    record_kind: RecordKind
    record_id: UUID
    from_status: str | None
    to_status: str
    at: datetime
    by_user: UUID | None = None
    origin: Literal["person", "system"] = "person"
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Settings:
    tenant_id: UUID
    currency: str = "USD"
    """The organization's own currency, in which the approval limits are."""
    approval_limits: Mapping[str, int | None] = field(
        default_factory=lambda: {"owner": None, "admin": None}
    )
    """The most a role may approve, in minor units; None is no limit; a role not named
    may approve nothing."""
    same_person_limit: int = 0
    """A bill above this amount is approved by someone other than the person who entered
    it. 0: always someone else."""
    quantity_tolerance_percent: int = 0
    price_tolerance_percent: int = 0
    price_tolerance_amount: int = 0
    """Minor units each a billed price may be above the ordered one."""
    alerts: bool = True
    """Raise a "Needs you" item for a mismatch."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def check_settings(settings: Settings) -> Settings:
    clean_currency(settings.currency)
    for role, limit in settings.approval_limits.items():
        if not role or len(role) > 40:
            raise ValidationError("name each role")
        if limit is not None:
            check_amount(limit)
    check_amount(settings.same_person_limit)
    for value in (settings.quantity_tolerance_percent, settings.price_tolerance_percent):
        if not 0 <= value <= 100:
            raise ValidationError("a tolerance is 0 to 100 percent")
    check_amount(settings.price_tolerance_amount)
    return settings


def may_approve(settings: Settings, role: str | None, amount: int, currency: str) -> bool:
    """Whether someone of this role may approve this amount. In another currency than
    the organization's only a role with no limit may."""
    if role is None or role not in settings.approval_limits:
        return False
    limit = settings.approval_limits[role]
    if limit is None:
        return True
    return currency == settings.currency and amount <= limit


def _check_move(
    what: str, moves: Mapping[Any, frozenset[Any]], current: str, to: str, reason: str
) -> str:
    if to == current:
        raise ConflictError(f"the {what} is already {to.replace('_', ' ')}")
    if to not in moves[current]:
        raise ConflictError(
            f"a {what} that is {current.replace('_', ' ')} cannot be made {to.replace('_', ' ')}"
        )
    return clean_text(reason, MAX_TEXT, "a reason")


def check_po_move(current: PoStatus, to: PoStatus, reason: str) -> str:
    cleaned = _check_move("purchase order", PO_MOVES, current, to, reason)
    if not cleaned and (to == "cancelled" or (to == "closed" and current == "partly_received")):
        raise ValidationError("say why")
    return cleaned


def check_bill_move(current: BillStatus, to: BillStatus, reason: str) -> str:
    cleaned = _check_move("bill", BILL_MOVES, current, to, reason)
    if not cleaned and to in ("void", "closed"):
        raise ValidationError("say why")
    return cleaned


# ---- unit conversion ---------------------------------------------------------------------

MAX_UNITS_PER = 100_000


def check_units_per(value: int) -> int:
    if isinstance(value, bool) or not 1 <= value <= MAX_UNITS_PER:
        raise ValidationError(f"a purchase unit holds 1 to {MAX_UNITS_PER:,} units")
    return value


def stock_units(quantity: int, units_per: int) -> int:
    """Purchase units as stock units: 2 cases of 10 are 20."""
    return quantity * units_per


def stock_cost(unit_cost: int, units_per: int) -> int:
    """The cost of one stock unit from the cost of a purchase unit, rounded half up to the
    minor unit: a case of 10 at 1,005 is 101 each."""
    return (unit_cost * 2 + units_per) // (units_per * 2)


# ---- direct purchases --------------------------------------------------------------------

PurchaseStatus = Literal["draft", "received", "cancelled"]
PURCHASE_STATUSES: tuple[PurchaseStatus, ...] = get_args(PurchaseStatus)
PURCHASE_MOVES: dict[PurchaseStatus, frozenset[PurchaseStatus]] = {
    "draft": frozenset({"received", "cancelled"}),
    "received": frozenset(),
    "cancelled": frozenset(),
}
"""A direct purchase is bought already: a draft is on its way (it may carry tracking
numbers) and counts as on order; receiving it puts its stock lines into inventory at once;
cancelling (it never came) needs a reason."""


def purchase_status_of(value: object) -> PurchaseStatus:
    return _one_of(value, PURCHASE_STATUSES, "a purchase status")


def check_purchase_move(current: PurchaseStatus, to: PurchaseStatus, reason: str) -> str:
    cleaned = _check_move("purchase", PURCHASE_MOVES, current, to, reason)
    if not cleaned and to == "cancelled":
        raise ValidationError("say why")
    return cleaned


@dataclass(frozen=True, slots=True)
class PurchaseLine:
    id: UUID
    line_no: int
    quantity: int
    unit_cost: int
    """Minor units per purchase unit."""
    item_id: UUID | None = None
    """The inventory item, or None for a line that is not stock (freight, a service)."""
    description: str = ""
    purchase_unit: str = ""
    units_per: int = 1
    lot: str = ""
    expires_on: date | None = None
    serials: tuple[str, ...] = ()
    """One per stock unit of a serialized item, given when it is received."""
    movement_ids: tuple[UUID, ...] = ()
    """The inventory movements its receipt made."""

    @property
    def amount(self) -> int:
        return self.quantity * self.unit_cost

    @property
    def stock_quantity(self) -> int:
        return stock_units(self.quantity, self.units_per)


@dataclass(frozen=True, slots=True)
class Purchase:
    """A purchase made without a purchase order (a card at a store, an online order)."""

    id: UUID
    tenant_id: UUID
    number: str
    vendor_id: UUID
    status: PurchaseStatus
    purchased_on: date
    currency: str
    created_at: datetime
    updated_at: datetime
    lines: tuple[PurchaseLine, ...] = ()
    location_id: UUID | None = None
    """Where its stock goes when received."""
    vendor_reference: str = ""
    """The vendor's receipt or invoice number."""
    notes: str = ""
    tracking: tuple[str, ...] = ()
    status_reason: str = ""
    received_at: datetime | None = None
    received_by: UUID | None = None
    created_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None

    @property
    def total(self) -> int:
        return sum(line.amount for line in self.lines)


# ---- carriers' tracking ------------------------------------------------------------------

_UPS = re.compile(r"^1Z[0-9A-Z]{16}$")
_DIGITS = re.compile(r"^\d+$")


def carrier_of(tracking_number: str) -> str:
    """The carrier a tracking number most likely belongs to, from its shape: UPS (1Z and
    16 more), USPS (20 to 22 digits, or 13 characters ending in US), FedEx (12, 15 or 34
    digits). Blank when the shape says nothing; the shipping service then decides."""
    number = "".join(tracking_number.split()).upper()
    if _UPS.match(number):
        return "ups"
    if len(number) == 13 and number.endswith("US") and number[:2].isalpha():
        return "usps"
    if _DIGITS.match(number):
        if 20 <= len(number) <= 22:
            return "usps"
        if len(number) in (12, 15, 34):
            return "fedex"
    return ""

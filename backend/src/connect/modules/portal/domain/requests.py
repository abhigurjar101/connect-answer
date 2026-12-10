"""What a patient asks to change from the portal, and the portal's settings.

A patient never changes a record directly. A change to their details or insurance is a
request: a "Needs you" item is raised, and a person approves it (the details are then
saved through `contacts`' own service) or turns it down with a reason. Insurance is never
entered from a request; the person who approves enters the policy on the contact's
coverage. The values are sealed where they are stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

RequestKind = Literal["details", "insurance"]
REQUEST_KINDS: tuple[RequestKind, ...] = get_args(RequestKind)
REQUEST_KIND_LABEL: dict[RequestKind, str] = {
    "details": "Contact details",
    "insurance": "Insurance",
}
RequestStatus = Literal["pending", "approved", "declined", "withdrawn"]
REQUEST_STATUSES: tuple[RequestStatus, ...] = get_args(RequestStatus)
REQUEST_STATUS_LABEL: dict[RequestStatus, str] = {
    "pending": "Waiting for the office",
    "approved": "Approved",
    "declined": "Declined",
    "withdrawn": "Withdrawn",
}

DETAIL_FIELDS: dict[str, str] = {
    "mobile": "Mobile phone",
    "phone": "Home phone",
    "email": "Email",
    "address": "Street address",
    "address2": "Apartment, suite",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
}
INSURANCE_FIELDS: dict[str, str] = {
    "payer_name": "Insurance company",
    "member_id": "Member ID",
    "group_number": "Group number",
    "holder_name": "Policy holder",
    "holder_relation": "Relation to the patient",
    "note": "Anything else",
}
FIELDS: dict[RequestKind, dict[str, str]] = {
    "details": DETAIL_FIELDS,
    "insurance": INSURANCE_FIELDS,
}
_ADDRESS = frozenset({"address", "address2", "city", "state", "zip"})
_ADDRESS_NEEDED = frozenset({"address", "city", "state", "zip"})
"""An address is all or nothing, as contacts keeps it."""
MAX_VALUE = 200
MAX_REASON = 500
MAX_PENDING = 5
"""Open requests a patient may have at once."""
_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^\d{5}(-\d{4})?$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

NEEDS_YOU_KIND = "portal_change_request"
RECORD_TYPE = "portal_change_request"
OWNER = "portal"


def clean_values(kind: str, values: Mapping[str, str]) -> dict[str, str]:
    """The fields of a request, trimmed; unknown and empty fields dropped. At least one
    is needed."""
    if kind not in REQUEST_KINDS:
        raise ValidationError("ask to change contact details or insurance")
    allowed = FIELDS[kind]
    cleaned: dict[str, str] = {}
    for name, raw in values.items():
        if name not in allowed:
            raise ValidationError(f"{name} cannot be changed here")
        text = " ".join(str(raw).split())
        if not text:
            continue
        if len(text) > MAX_VALUE:
            raise ValidationError(f"{allowed[name]} is too long")
        cleaned[name] = text
    if not cleaned:
        raise ValidationError("fill in what changed")
    if "state" in cleaned:
        cleaned["state"] = cleaned["state"].upper()
        if not _STATE.match(cleaned["state"]):
            raise ValidationError("enter the state as two letters, such as TX")
    if "zip" in cleaned and not _ZIP.match(cleaned["zip"]):
        raise ValidationError("enter a 5-digit ZIP code")
    if "email" in cleaned:
        cleaned["email"] = cleaned["email"].lower()
        if not _EMAIL.match(cleaned["email"]):
            raise ValidationError("enter an email address")
    for name in ("mobile", "phone"):
        if name in cleaned:
            digits = "".join(c for c in cleaned[name] if c.isdigit())
            if len(digits) == 11 and digits.startswith("1"):
                digits = digits[1:]
            if len(digits) != 10:
                raise ValidationError(f"enter the {allowed[name].lower()} as 10 digits")
            cleaned[name] = digits
    if kind == "details" and _ADDRESS & cleaned.keys() and not cleaned.keys() >= _ADDRESS_NEEDED:
        raise ValidationError("give the whole new address: street, city, state and ZIP code")
    if kind == "insurance" and "payer_name" not in cleaned and "member_id" not in cleaned:
        raise ValidationError("enter the insurance company or the member ID")
    return cleaned


@dataclass(frozen=True, slots=True)
class ChangeRequest:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    kind: RequestKind
    values: Mapping[str, str]
    status: RequestStatus
    created_at: datetime
    account_id: UUID | None = None
    """The portal account that asked; None when staff recorded it."""
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    reason: str = ""
    work_item_id: UUID | None = None


def check_decision(found: ChangeRequest, approve: bool, reason: str) -> str:
    if found.status != "pending":
        raise ConflictError(f"this request is {REQUEST_STATUS_LABEL[found.status].lower()} already")
    cleaned = " ".join(reason.split())
    if len(cleaned) > MAX_REASON:
        raise ValidationError(f"keep the reason under {MAX_REASON} characters")
    if not approve and not cleaned:
        raise ValidationError("say why the request is declined; the patient sees it")
    return cleaned


def summary(kind: RequestKind) -> str:
    """The "Needs you" line. No values: the item names the request."""
    return f"A patient asked to change their {REQUEST_KIND_LABEL[kind].lower()} on the portal"


@dataclass(frozen=True, slots=True)
class PortalSettings:
    """One organization's portal settings."""

    tenant_id: UUID
    everyone: bool = False
    """Every patient may sign in unless staff switch it off for them. False: only those
    staff switched on (or sent an invitation)."""
    document_kinds: tuple[str, ...] = field(default_factory=tuple[str, ...])
    """The document kinds (codes of the `document_type` list) patients see. Signed forms
    and forms waiting for a signature are always shown."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    pay_minimum_cents: int = 100
    """The least a patient may pay online when they choose the amount."""
    pay_fee_cents: int = 0
    pay_fee_basis_points: int = 0
    """An online payment fee on top of what the patient pays: a fixed amount plus a share
    in hundredths of a percent. Both 0 (no fee) by default."""


MAX_FEE_CENTS = 2_500
MAX_FEE_BASIS_POINTS = 500
"""A fee is at most $25 plus 5%."""


def online_fee(settings: PortalSettings, amount_cents: int) -> int:
    """The fee on a payment of this amount, rounded to the nearest cent."""
    share = (amount_cents * settings.pay_fee_basis_points + 5_000) // 10_000
    return settings.pay_fee_cents + share


def pay_amount(settings: PortalSettings, balance_cents: int, asked: int | None) -> int:
    """What the patient pays: the whole balance, or the amount they chose, from the
    minimum (or the balance, when it is smaller) up to the balance."""
    if asked is None:
        return balance_cents
    least = min(settings.pay_minimum_cents, balance_cents)
    if asked < least:
        raise ValidationError(f"pay at least ${least / 100:.2f}")
    if asked > balance_cents:
        raise ValidationError("you cannot pay more than you owe")
    return asked


def clean_pay_settings(minimum_cents: int, fee_cents: int, fee_basis_points: int) -> None:
    if minimum_cents < 100 or minimum_cents > 100_000:
        raise ValidationError("the least payment is between $1 and $1,000")
    if fee_cents < 0 or fee_cents > MAX_FEE_CENTS:
        raise ValidationError("a fixed fee is between $0 and $25")
    if fee_basis_points < 0 or fee_basis_points > MAX_FEE_BASIS_POINTS:
        raise ValidationError("a fee share is between 0% and 5%")


CARD_SIDES: dict[str, str] = {"front": "card_front", "back": "card_back"}
CARD_LABEL: dict[str, str] = {
    "card_front": "Insurance card, front (photo)",
    "card_back": "Insurance card, back (photo)",
}
CARD_TYPES = frozenset({"image/jpeg", "image/png", "application/pdf"})
MAX_CARD_BYTES = 10 * 1024 * 1024


def clean_kinds(kinds: Sequence[str], known: Sequence[str]) -> tuple[str, ...]:
    found: list[str] = []
    for kind in kinds:
        code = kind.strip()
        if not code:
            continue
        if code not in known:
            raise ValidationError(f"{code} is not on your document type list")
        if code not in found:
            found.append(code)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class Access:
    """Whether one patient may sign in, as staff set it. No row: the settings decide."""

    tenant_id: UUID
    contact_id: UUID
    enabled: bool
    changed_at: datetime
    changed_by: UUID | None = None


def may_sign_in(settings: PortalSettings, access: Access | None) -> bool:
    return access.enabled if access is not None else settings.everyone

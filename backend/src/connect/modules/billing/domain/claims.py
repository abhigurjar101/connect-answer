"""Charges, rentals, claims and the ledger.

A charge is what one order item costs for one service period: a purchase once, a rental
once per rental month. It is made from a delivered order's item, priced by the fee
schedules, and made once (the database holds it: one charge per item and rental month).
A rental is followed month by month until it reaches its cap or ends.

A claim asks one payer to pay charges. Its lines name the charges, with the code,
modifiers, units, service dates, amount, the authorization and the diagnoses they point
to. A claim's status moves only by the table `MOVES`, through `ClaimService`, with a
history line each time. A corrected or void claim names the claim it replaces; a secondary
claim names the primary claim it follows.

Money moves only as ledger rows. A row is never changed: a correction is a row that
reverses another. A charge is a row owed by insurance (not yet billed) or by the patient
(self pay); billing a claim moves what insurance owes onto the claim; a payer's payment,
a contractual adjustment and the patient's share are rows on the claim (step 3), a
patient's payment a row on the patient's side (step 4). A balance is the sum of rows.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.billing.domain.money import CURRENCY
from connect.modules.billing.domain.pricing import RecordSource
from connect.platform.common.errors import ConflictError, ValidationError

Party = Literal["insurance", "patient"]
LedgerParty = Literal["insurance", "patient", "facility"]
"""Who owes a ledger row: a payer on a claim (or not yet billed), the patient, or a facility
billed instead of either (a facility invoice)."""
ChargeStatus = Literal["open", "billed", "void"]
RentalStatus = Literal["active", "capped", "ended"]
ClaimStatus = Literal[
    "draft",
    "ready",
    "submitted",
    "accepted",
    "rejected",
    "paid",
    "partly_paid",
    "denied",
    "appealed",
    "closed",
    "void",
    "corrected",
]
CLAIM_STATUSES: tuple[ClaimStatus, ...] = get_args(ClaimStatus)
Frequency = Literal["original", "corrected", "void"]
SubmitHow = Literal["electronic", "paper", "portal"]
SUBMIT_HOWS: tuple[SubmitHow, ...] = get_args(SubmitHow)
Level = Literal["P", "S", "T", "W"]
LEVELS: tuple[Level, ...] = get_args(Level)

LedgerKind = Literal[
    "charge",
    "bill",
    "unbill",
    "patient_share",
    "to_secondary",
    "payer_payment",
    "contractual",
    "write_off",
    "takeback",
    "patient_payment",
    "refund",
    "reversal",
    "transfer",
    "credit_applied",
    "to_facility",
    "facility_payment",
]
LEDGER_KINDS: tuple[LedgerKind, ...] = get_args(LedgerKind)
TRANSFERS: frozenset[LedgerKind] = frozenset(
    {"bill", "unbill", "patient_share", "to_secondary", "transfer", "credit_applied", "to_facility"}
)
"""Kinds that move money from one side to another: the rows of one posting sum to zero."""

STATUS_LABEL: dict[ClaimStatus, str] = {
    "draft": "Draft",
    "ready": "Ready",
    "submitted": "Submitted",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "paid": "Paid",
    "partly_paid": "Partly paid",
    "denied": "Denied",
    "appealed": "Appealed",
    "closed": "Closed",
    "void": "Void",
    "corrected": "Corrected",
}

MOVES: dict[ClaimStatus, frozenset[ClaimStatus]] = {
    "draft": frozenset({"ready", "void"}),
    "ready": frozenset({"draft", "submitted", "void"}),
    "submitted": frozenset({"accepted", "rejected"}),
    "accepted": frozenset({"paid", "partly_paid", "denied", "rejected", "void", "corrected"}),
    "rejected": frozenset({"draft", "ready", "void"}),
    "paid": frozenset({"partly_paid", "closed", "void", "corrected"}),
    "partly_paid": frozenset({"paid", "denied", "appealed", "closed", "void", "corrected"}),
    "denied": frozenset({"appealed", "paid", "partly_paid", "closed", "void", "corrected"}),
    "appealed": frozenset({"paid", "partly_paid", "denied", "closed"}),
    "closed": frozenset({"void", "corrected"}),
    "void": frozenset(),
    "corrected": frozenset(),
}
"""The only status moves there are."""

BY_PERSON: frozenset[ClaimStatus] = frozenset(
    {"draft", "accepted", "rejected", "paid", "partly_paid", "denied", "appealed", "closed"}
)
"""Where a person may move a claim with `POST /claims/{id}/status`, as a paper or portal
claim's answer comes by mail. `ready` passes the scrub, `submitted` is the submission,
`void` and `corrected` make the claim that replaces it: each has its own path."""

REASON_NEEDED: frozenset[ClaimStatus] = frozenset(
    {"draft", "denied", "appealed", "closed", "void", "corrected"}
)
LIVE: frozenset[ClaimStatus] = frozenset(set(CLAIM_STATUSES) - {"void", "corrected"})
"""A claim that still bills its charges."""
SENT: frozenset[ClaimStatus] = frozenset(
    {"submitted", "accepted", "paid", "partly_paid", "denied", "appealed", "closed"}
)
"""A claim the payer has had: voiding it sends a void claim."""
EDITABLE: frozenset[ClaimStatus] = frozenset({"draft"})

MAX_REASON = 500
MAX_DIAGNOSES = 12
MAX_POINTERS = 4
RENTAL_MODIFIERS = frozenset({"RR", "KH", "KI", "KJ"})
DEFAULT_RENTAL_CAP = 13

_NPI = re.compile(r"^\d{10}$")


@dataclass(frozen=True, slots=True)
class Charge:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    order_item_id: UUID
    contact_id: UUID
    code: str
    units: int
    service_from: date
    service_to: date
    amount_cents: int
    """For all the units."""
    party: Party
    """Who it is billed to first: insurance, or the patient for self pay."""
    created_at: datetime
    status: ChargeStatus = "open"
    modifiers: tuple[str, ...] = ()
    price_type: str = ""
    rental_month: int | None = None
    allowed_cents: int | None = None
    currency: str = CURRENCY
    authorization_required: bool | None = None
    max_units: int = 0
    schedule_id: UUID | None = None
    version_id: UUID | None = None
    line_id: UUID | None = None
    price_reason: str = ""
    """Why the schedule that priced it was chosen."""
    by_user: UUID | None = None
    by_module: str = ""
    void_reason: str = ""
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class Rental:
    """A rental of one order item, charged month by month from the day it was delivered
    until it reaches its cap or ends."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    order_item_id: UUID
    contact_id: UUID
    code: str
    starts_on: date
    cap_months: int
    """0: no cap."""
    created_at: datetime
    updated_at: datetime
    months_charged: int = 0
    status: RentalStatus = "active"
    ends_on: date | None = None
    end_reason: str = ""

    def next_month(self) -> int:
        return self.months_charged + 1


@dataclass(frozen=True, slots=True)
class ClaimLine:
    id: UUID
    claim_id: UUID
    number: int
    charge_id: UUID
    code: str
    units: int
    service_from: date
    service_to: date
    amount_cents: int
    modifiers: tuple[str, ...] = ()
    rental_month: int | None = None
    authorization_id: UUID | None = None
    authorization_number: str = ""
    diagnosis_pointers: tuple[int, ...] = ()
    """1 to 12: the claim's diagnoses this line is for, at most four."""
    units_used: bool = False
    """The units were counted on the authorization when the claim was submitted."""


@dataclass(frozen=True, slots=True)
class ScrubFinding:
    key: str
    label: str
    severity: Literal["error", "warning"]
    detail: str = ""
    line: int | None = None


@dataclass(frozen=True, slots=True)
class Claim:
    id: UUID
    tenant_id: UUID
    number: str
    contact_id: UUID
    order_id: UUID
    status: ClaimStatus
    created_at: datetime
    updated_at: datetime
    level: Level = "P"
    payer_id: str = ""
    policy_id: UUID | None = None
    frequency: Frequency = "original"
    billing_branch_id: UUID | None = None
    billing_name: str = ""
    billing_npi: str = ""
    prescriber_name: str = ""
    prescriber_npi: str = ""
    diagnoses: tuple[str, ...] = ()
    """The order's diagnoses, in the order the lines point to them. Sealed."""
    total_cents: int = 0
    currency: str = CURRENCY
    original_claim_id: UUID | None = None
    """For a corrected or void claim: the claim it replaces."""
    primary_claim_id: UUID | None = None
    """For a secondary or tertiary claim: the claim it follows."""
    status_changed_at: datetime | None = None
    submitted_at: datetime | None = None
    submitted_how: SubmitHow | None = None
    submitted_by: UUID | None = None
    queued_at: datetime | None = None
    """Released for electronic submission, waiting for the clearinghouse job."""
    payer_claim_number: str = ""
    scrubbed_at: datetime | None = None
    findings: tuple[ScrubFinding, ...] = ()
    created_by: UUID | None = None
    by_module: str = ""
    source: RecordSource = "person"
    legacy_id: str | None = None
    # t_0102 (wave 3): copied from the order when the claim is made.
    referring_name: str = ""
    referring_npi: str = ""
    """The referring provider, beside the ordering one (`prescriber_*`)."""
    contract_id: UUID | None = None
    """The payer contract the order is under."""

    @property
    def live(self) -> bool:
        return self.status in LIVE

    @property
    def secondary(self) -> bool:
        return self.primary_claim_id is not None


@dataclass(frozen=True, slots=True)
class ClaimMove:
    """One line of a claim's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    from_status: ClaimStatus | None
    to_status: ClaimStatus
    at: datetime
    by_user: UUID | None = None
    by_module: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One posting of money. Never changed: a correction is a row that reverses it."""

    id: UUID
    tenant_id: UUID
    posting_id: UUID
    """The rows written by one action share it; a transfer's rows sum to zero."""
    at: datetime
    kind: LedgerKind
    party: LedgerParty
    contact_id: UUID
    charge_id: UUID | None
    """None only for a patient's payment kept on account, or a refund."""
    amount_cents: int
    """Positive: owed more. Negative: owed less."""
    currency: str = CURRENCY
    claim_id: UUID | None = None
    claim_line_id: UUID | None = None
    reverses_id: UUID | None = None
    remittance_id: UUID | None = None
    remittance_line_id: UUID | None = None
    payment_id: UUID | None = None
    refund_id: UUID | None = None
    group_code: str = ""
    reason_code: str = ""
    note: str = ""
    by_user: UUID | None = None
    by_module: str = ""


@dataclass(frozen=True, slots=True)
class BillingSettings:
    tenant_id: UUID
    updated_at: datetime
    rental_cap_months: int = DEFAULT_RENTAL_CAP
    scrub: dict[str, str] = field(default_factory=dict[str, str])
    """Per scrub check: error, warning or off. A check not named keeps its own severity."""
    updated_by: UUID | None = None
    scrub_words: dict[str, str] = field(default_factory=dict[str, str])
    """Per scrub check: the organization's own wording of it, shown on a finding in place
    of the built-in label. A check not named keeps the built-in wording."""


# ---- moves ------------------------------------------------------------------------------


def status_of(value: object) -> ClaimStatus:
    for status in CLAIM_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a claim status")


def submit_how(value: object) -> SubmitHow:
    for how in SUBMIT_HOWS:
        if how == value:
            return how
    raise ValidationError("a claim is sent electronically, on paper or through a portal")


def check_move(current: ClaimStatus, to: ClaimStatus, reason: str) -> str:
    """The reason, cleaned, when the move is in the table. A move that is not is refused."""
    if to == current:
        raise ConflictError(f"the claim is already {STATUS_LABEL[to].lower()}")
    if to not in MOVES[current]:
        raise ConflictError(
            f"a claim that is {STATUS_LABEL[current].lower()} cannot be made "
            f"{STATUS_LABEL[to].lower()}"
        )
    cleaned = " ".join(reason.split())
    if len(cleaned) > MAX_REASON:
        raise ValidationError(f"the reason can be at most {MAX_REASON} characters")
    if not cleaned and to in REASON_NEEDED:
        raise ValidationError("say why the status changes")
    return cleaned


# ---- rentals ----------------------------------------------------------------------------


def add_months(day: date, months: int) -> date:
    """The same day of the month `months` later, or the month's last day."""
    total = day.month - 1 + months
    year, month = day.year + total // 12, total % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def rental_period(starts_on: date, month: int) -> tuple[date, date]:
    """The days of rental month `month` (1 is the first): from the start's day of the month
    to the day before the next month starts."""
    if month < 1:
        raise ValidationError("a rental month starts at 1")
    begin = add_months(starts_on, month - 1)
    return begin, add_months(starts_on, month) - timedelta(days=1)


def rental_due(rental: Rental, today: date) -> bool:
    """Whether the next month is due today: active, under its cap, started, and not after
    the rental ended."""
    if rental.status != "active":
        return False
    month = rental.next_month()
    if rental.cap_months and month > rental.cap_months:
        return False
    begin, _end = rental_period(rental.starts_on, month)
    if rental.ends_on is not None and begin > rental.ends_on:
        return False
    return begin <= today


# ---- claims -----------------------------------------------------------------------------


def npi_valid(npi: str) -> bool:
    """Ten digits whose last is the check digit of the Luhn sum with the 80840 prefix."""
    if not _NPI.match(npi):
        return False
    digits = [int(c) for c in "80840" + npi[:9]]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10 == int(npi[9])


def diagnoses_and_pointers(
    per_item: Iterable[tuple[UUID, tuple[str, ...]]],
) -> tuple[tuple[str, ...], dict[UUID, tuple[int, ...]]]:
    """The claim's diagnoses (each once, in the order first named) and, for each item,
    the numbers of the ones it points to (at most four)."""
    listed: list[str] = []
    pointers: dict[UUID, tuple[int, ...]] = {}
    for item_id, codes in per_item:
        numbers: list[int] = []
        for code in codes:
            if code not in listed:
                listed.append(code)
            number = listed.index(code) + 1
            if number not in numbers:
                numbers.append(number)
        pointers[item_id] = tuple(numbers[:MAX_POINTERS])
    return tuple(listed), pointers


def clean_pointers(values: Iterable[int], count: int) -> tuple[int, ...]:
    found = tuple(dict.fromkeys(values))
    if len(found) > MAX_POINTERS:
        raise ValidationError(f"a line points to at most {MAX_POINTERS} diagnoses")
    for value in found:
        if not 1 <= value <= max(count, 1) or value > MAX_DIAGNOSES:
            raise ValidationError(f"{value} is not one of the claim's diagnoses")
    return found


def total(lines: Iterable[ClaimLine]) -> int:
    return sum(line.amount_cents for line in lines)


def balance(rows: Iterable[LedgerRow]) -> int:
    return sum(row.amount_cents for row in rows)


def reversal_of(row: LedgerRow, *, row_id: UUID, posting_id: UUID, at: datetime) -> LedgerRow:
    """The row that undoes another: the same charge, side and claim, the opposite amount."""
    if row.kind == "reversal":
        raise ConflictError("a reversal is not reversed: post the row again instead")
    return LedgerRow(
        id=row_id,
        tenant_id=row.tenant_id,
        posting_id=posting_id,
        at=at,
        kind="reversal",
        party=row.party,
        contact_id=row.contact_id,
        charge_id=row.charge_id,
        amount_cents=-row.amount_cents,
        currency=row.currency,
        claim_id=row.claim_id,
        claim_line_id=row.claim_line_id,
        reverses_id=row.id,
        remittance_id=row.remittance_id,
        remittance_line_id=row.remittance_line_id,
        payment_id=row.payment_id,
        refund_id=row.refund_id,
        group_code=row.group_code,
        reason_code=row.reason_code,
    )

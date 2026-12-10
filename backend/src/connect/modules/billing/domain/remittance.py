"""Claim batches, acknowledgements, remittances and deposits.

A remittance is what a payer paid and why, claim by claim and line by line. It is kept as
it came (from the clearinghouse, or typed by a person from a paper explanation of
benefits), each of its lines matched to one claim line, and then posted: each matched line
becomes ledger rows on its claim. Posting is done once per remittance (by its reference)
and once per line; a line that matches nothing waits for a person.

How a line posts:

- what the payer paid is a payer payment;
- a contractual (CO), other (OA) or payer-initiated (PI) adjustment is a contractual
  adjustment, except that a line the payer paid nothing on with a reason that is not a
  contractual write-down is a denial: nothing is posted for it and the claim is denied;
- a patient responsibility (PR) adjustment moves that much from the claim to the patient
  (deductible, co-insurance, co-payment);
- a reversal undoes, row by row, what was posted earlier on the same claim line; a
  negative payment with nothing to undo is a takeback.

A deposit groups the remittances (and, from step 4, the patient payments) that reached
the bank together.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.billing.domain.claims import ClaimLine
from connect.modules.billing.domain.money import CURRENCY
from connect.platform.common.errors import ValidationError

BatchStatus = Literal["sent", "failed", "draft", "released"]
"""A batch the clearinghouse took (sent) or did not (failed); or one a person saved to
send later (draft) and then sent (released)."""
RemittanceSource = Literal["clearinghouse", "manual"]
RemittanceStatus = Literal["received", "posted", "partly_posted"]
LineKind = Literal["payment", "reversal"]
LineStatus = Literal["matched", "unmatched", "posted", "denied"]
DepositStatus = Literal["open", "closed"]

CONTRACTUAL_REASONS = frozenset({"45", "42", "59", "94", "97", "131", "253", "B10"})
"""Reasons of a CO adjustment that write the charge down to what the payer allows, rather
than refuse it."""
PATIENT_GROUP = "PR"
WRITE_DOWN_GROUPS = frozenset({"CO", "OA", "PI", "CR"})


@dataclass(frozen=True, slots=True)
class Adjustment:
    group: str
    reason: str
    amount_cents: int


@dataclass(frozen=True, slots=True)
class Batch:
    id: UUID
    tenant_id: UUID
    number: str
    clearinghouse: str
    status: BatchStatus
    created_at: datetime
    claim_ids: tuple[UUID, ...] = ()
    reference: str = ""
    message: str = ""
    total_cents: int = 0
    description: str = ""
    assigned_to: UUID | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    submitted_by: UUID | None = None
    submitted_at: datetime | None = None
    control_number: str = ""
    """Read: the transaction control number of the claim file sent for the batch."""
    edi_file_id: UUID | None = None
    """Read: the claim file sent for the batch."""


@dataclass(frozen=True, slots=True)
class Acknowledgement:
    id: UUID
    tenant_id: UUID
    claim_id: UUID
    state: Literal["accepted", "rejected"]
    at: datetime
    payer_claim_number: str = ""
    codes: tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True, slots=True)
class RemittanceLineRecord:
    id: UUID
    remittance_id: UUID
    number: int
    claim_number: str
    kind: LineKind
    code: str
    service_from: date
    billed_cents: int
    paid_cents: int
    status: LineStatus
    modifiers: tuple[str, ...] = ()
    service_to: date | None = None
    units: int = 1
    adjustments: tuple[Adjustment, ...] = ()
    payer_claim_number: str = ""
    claim_id: UUID | None = None
    claim_line_id: UUID | None = None
    message: str = ""
    posted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RemittanceRecord:
    id: UUID
    tenant_id: UUID
    reference: str
    source: RemittanceSource
    payer_id: str
    paid_on: date
    total_cents: int
    status: RemittanceStatus
    received_at: datetime
    currency: str = CURRENCY
    trace_number: str = ""
    deposit_id: UUID | None = None
    posted_at: datetime | None = None
    by_user: UUID | None = None
    note: str = ""
    edi_file_id: UUID | None = None
    """The received file (835) it was read from."""
    claim_count: int = 0
    """Read: the claims its lines name."""
    order_ids: tuple[UUID, ...] = ()
    """Read: the orders of the claims it paid."""
    applied_cents: int = 0
    """Read: what was posted of it to claims."""


@dataclass(frozen=True, slots=True)
class Deposit:
    id: UUID
    tenant_id: UUID
    number: str
    deposited_on: date
    status: DepositStatus
    created_at: datetime
    branch_id: UUID | None = None
    note: str = ""
    created_by: UUID | None = None
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    assigned_to: UUID | None = None
    needed_on: date | None = None
    cancel_order: bool = False
    """It holds money of cancelled orders."""
    refunded_cents: int = 0
    """Read: given back of the patient payments in it."""
    reopened_by: UUID | None = None
    """Read: who opened it again last."""
    reopened_at: datetime | None = None


PROVIDER_ADJUSTMENT_LABEL: dict[str, str] = {
    "WO": "Overpayment recovery",
    "L6": "Interest owed",
    "FB": "Forwarding balance",
    "72": "Authorized return",
    "CS": "Adjustment",
    "J1": "Nonreimbursable",
    "B2": "Rebate",
    "BD": "Bad debt adjustment",
    "IR": "Tax withholding",
    "OB": "Offset for affiliated providers",
    "AP": "Acceleration of benefits",
    "C5": "Temporary allowance",
    "E3": "Withholding",
    "GO": "Garnishment",
    "WU": "Unspecified recovery",
    "50": "Late charge",
    "90": "Early payment allowance",
}
"""Provider-level adjustment reasons (the 835's PLB), in plain words. Another two-letter
code is taken too."""


@dataclass(frozen=True, slots=True)
class ProviderAdjustment:
    """An amount a payer took from or added to a whole remittance, not to any claim:
    interest, a recovery of an earlier overpayment, a forwarded balance. Positive: the
    payment is reduced by it; negative: added to it. Only ever added."""

    id: UUID
    tenant_id: UUID
    remittance_id: UUID
    code: str
    amount_cents: int
    created_at: datetime
    reference: str = ""
    """The payer's reference: often the claim or check the recovery is for."""
    note: str = ""
    by_user: UUID | None = None


def clean_adjustment_code(value: str) -> str:
    code = value.strip().upper()
    if not code or len(code) > 2 or not code.isalnum():
        raise ValidationError("a provider-level adjustment code is one or two letters or digits")
    return code


@dataclass(frozen=True, slots=True)
class LinePlan:
    """What posting one remittance line writes, before it is written."""

    paid_cents: int = 0
    """The payer's payment, as a positive number; negative for a takeback."""
    contractual_cents: int = 0
    patient_cents: int = 0
    denied: bool = False
    reasons: tuple[str, ...] = field(default_factory=tuple[str, ...])


def plan_line(line: RemittanceLineRecord) -> LinePlan:
    """Split a payment line into a payment, contractual adjustments and the patient's
    share, or say it is a denial."""
    contractual = sum(a.amount_cents for a in line.adjustments if a.group in WRITE_DOWN_GROUPS)
    patient = sum(a.amount_cents for a in line.adjustments if a.group == PATIENT_GROUP)
    refusals = tuple(
        f"{a.group}-{a.reason}"
        for a in line.adjustments
        if a.group in WRITE_DOWN_GROUPS and a.reason not in CONTRACTUAL_REASONS
    )
    if line.paid_cents == 0 and patient == 0 and refusals:
        return LinePlan(denied=True, reasons=refusals)
    return LinePlan(
        paid_cents=line.paid_cents,
        contractual_cents=contractual,
        patient_cents=patient,
        reasons=tuple(f"{a.group}-{a.reason}" for a in line.adjustments),
    )


def match_line(
    line: RemittanceLineRecord, candidates: Sequence[ClaimLine], taken: set[UUID]
) -> ClaimLine | None:
    """The claim line a remittance line pays: the same code, first day and billed amount
    with the same modifiers; else the same without the modifiers. A claim line already
    matched on this remittance is not matched twice."""
    billed = abs(line.billed_cents)
    free = [c for c in candidates if c.id not in taken and c.code == line.code]
    exact = [
        c
        for c in free
        if c.service_from == line.service_from
        and c.amount_cents == billed
        and frozenset(c.modifiers) == frozenset(line.modifiers)
    ]
    if exact:
        return exact[0]
    loose = [c for c in free if c.service_from == line.service_from and c.amount_cents == billed]
    return loose[0] if loose else None

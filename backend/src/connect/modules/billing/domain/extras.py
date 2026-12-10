"""Billing extras: fees, adjustment and posting codes, EOBs read from documents, receipt
files, a claim's clinical answers, and the billing summary.

- Fees are patient charges billing raises itself: a cancellation fee when an order of a
  type the organization names is cancelled, a late fee on a patient invoice past due (off
  by default), and a penalty a person adds. Each is one charge, made once (its item id is
  made from what it is for), and a person may waive it with a reason (the charge is
  voided while nothing was paid on it).
- Adjustment reason codes (CARC), remark codes (RARC) and the organization's own posting
  codes are loaded by a person from the public code lists (a CSV file). None ship with the
  product: the lists change several times a year.
- An EOB document is read into a draft a person checks and changes; only the person
  posts it, through the same path as a payment typed from paper.
- Receipt files (check images, EOB pages) are kept on a remittance, a payment or a
  deposit. Removing one keeps the record of who removed it and why.
- A claim's clinical answers (onset and last-seen dates, height and weight, the
  certificate of medical necessity, the paperwork sent apart from the claim, the
  insurance verification and the sales rep) are kept sealed; the onset, last-seen dates
  and paperwork go out on the 837.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_CENTS = 10_000_000_00
"""Ten million dollars: the most any one fee may be."""

# ---- fees --------------------------------------------------------------------------------

FeeKind = Literal["cancellation", "late", "penalty"]
FEE_KINDS: tuple[FeeKind, ...] = get_args(FeeKind)
FEE_KIND_LABEL: dict[str, str] = {
    "cancellation": "Cancellation fee",
    "late": "Late fee",
    "penalty": "Penalty",
}
FeeStatus = Literal["active", "waived"]
FeeBasis = Literal["flat", "percent"]
FEE_BASES: tuple[FeeBasis, ...] = get_args(FeeBasis)
_FEE_SPACE = UUID("0b6f3f8e-3d1c-5d8e-9a51-6f0c2d7a4b11")


def fee_item_id(kind: FeeKind, key: str) -> UUID:
    """The charge's item id: the same fee for the same thing is charged once."""
    return uuid.uuid5(_FEE_SPACE, f"{kind}:{key}")


def _code(value: str, what: str) -> str:
    text = "".join(value.split()).upper()
    if not text or len(text) > 12 or not text.replace("-", "").isalnum():
        raise ValidationError(f"{what} is one to twelve letters and digits")
    return text


def _cents(value: int, what: str, *, zero: bool = False) -> int:
    if value < (0 if zero else 1) or value > MAX_CENTS:
        low = "0" if zero else "above 0"
        raise ValidationError(f"{what} is {low} and at most $10,000,000")
    return value


def _percent(value: int) -> int:
    if not 1 <= value <= 10_000:
        raise ValidationError("a percent is 0.01% to 100% (1 to 10000 hundredths)")
    return value


@dataclass(frozen=True, slots=True)
class CancellationFee:
    order_type: str
    code: str
    amount_cents: int


@dataclass(frozen=True, slots=True)
class FeeRules:
    """An organization's fee settings. Everything is off until the organization sets it."""

    tenant_id: UUID
    cancellation: tuple[CancellationFee, ...] = ()
    """A fee per order type; an order type not named has none."""
    late_enabled: bool = False
    late_basis: FeeBasis = "flat"
    late_amount_cents: int = 0
    late_percent: int = 0
    """Hundredths of a percent of the invoice's unpaid balance (150 is 1.5%)."""
    late_after_days: int = 30
    """Days after the invoice is due before the first late fee."""
    late_min_balance_cents: int = 100
    """No late fee on an unpaid balance below this."""
    late_repeat_days: int = 0
    """0: one late fee per invoice; otherwise another every this many days."""
    late_max_count: int = 1
    """The most late fees on one invoice."""
    late_code: str = "LATEFEE"
    penalty_code: str = "PENALTY"
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clean_fee_rules(rules: FeeRules) -> FeeRules:
    seen: set[str] = set()
    fees: list[CancellationFee] = []
    for fee in rules.cancellation:
        order_type = " ".join(fee.order_type.split())[:60]
        if not order_type:
            raise ValidationError("name the order type of each cancellation fee")
        if order_type.lower() in seen:
            raise ValidationError(f"order type {order_type} has two cancellation fees")
        seen.add(order_type.lower())
        fees.append(
            CancellationFee(
                order_type=order_type,
                code=_code(fee.code, "a fee code"),
                amount_cents=_cents(fee.amount_cents, "a cancellation fee"),
            )
        )
    if len(fees) > 100:
        raise ValidationError("at most 100 cancellation fees")
    if rules.late_basis not in FEE_BASES:
        raise ValidationError("a late fee is flat or a percent")
    if not 0 <= rules.late_after_days <= 365:
        raise ValidationError("late fees start 0 to 365 days after the due date")
    if not 0 <= rules.late_repeat_days <= 365:
        raise ValidationError("late fees repeat every 0 (never) to 365 days")
    if not 1 <= rules.late_max_count <= 24:
        raise ValidationError("an invoice has 1 to 24 late fees at most")
    amount = rules.late_amount_cents
    percent = rules.late_percent
    if rules.late_enabled:
        if rules.late_basis == "flat":
            amount = _cents(amount, "the late fee")
        else:
            percent = _percent(percent)
    return FeeRules(
        tenant_id=rules.tenant_id,
        cancellation=tuple(fees),
        late_enabled=rules.late_enabled,
        late_basis=rules.late_basis,
        late_amount_cents=max(0, min(amount, MAX_CENTS)),
        late_percent=max(0, min(percent, 10_000)),
        late_after_days=rules.late_after_days,
        late_min_balance_cents=_cents(
            rules.late_min_balance_cents, "the smallest balance", zero=True
        ),
        late_repeat_days=rules.late_repeat_days,
        late_max_count=rules.late_max_count,
        late_code=_code(rules.late_code, "the late fee code"),
        penalty_code=_code(rules.penalty_code, "the penalty code"),
        updated_at=rules.updated_at,
        updated_by=rules.updated_by,
    )


def cancellation_fee_for(rules: FeeRules, order_type: str) -> CancellationFee | None:
    wanted = " ".join(order_type.split()).lower()
    return next((f for f in rules.cancellation if f.order_type.lower() == wanted), None)


def share_of(balance_cents: int, percent: int) -> int:
    """Hundredths of a percent of a balance, rounded half up to the cent."""
    return (balance_cents * percent + 5_000) // 10_000


def late_fee_amount(rules: FeeRules, balance_cents: int) -> int:
    """The late fee on an unpaid balance: 0 below the organization's smallest balance."""
    if not rules.late_enabled or balance_cents < max(1, rules.late_min_balance_cents):
        return 0
    if rules.late_basis == "flat":
        return rules.late_amount_cents
    return share_of(balance_cents, rules.late_percent)


def late_fees_due(rules: FeeRules, due_on: date, today: date) -> int:
    """How many late fees an invoice due on `due_on` has earned by today."""
    if not rules.late_enabled:
        return 0
    first = due_on + timedelta(days=rules.late_after_days)
    if today < first:
        return 0
    if rules.late_repeat_days <= 0:
        return 1
    return min(rules.late_max_count, 1 + (today - first).days // rules.late_repeat_days)


def penalty_amount(basis: FeeBasis, amount_cents: int, percent: int, balance_cents: int) -> int:
    if basis == "flat":
        return _cents(amount_cents, "the penalty")
    found = share_of(max(0, balance_cents), _percent(percent))
    if found < 1:
        raise ValidationError("there is no unpaid balance on the order to take a percent of")
    return found


@dataclass(frozen=True, slots=True)
class Fee:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    kind: FeeKind
    key: str
    """What the fee is for: the order (cancellation), the invoice and its count (late), or
    the fee's own id (penalty)."""
    charge_id: UUID
    order_id: UUID
    code: str
    amount_cents: int
    reason: str
    created_at: datetime
    status: FeeStatus = "active"
    invoice_id: UUID | None = None
    by_user: UUID | None = None
    by_module: str = ""
    waived_at: datetime | None = None
    waived_by: UUID | None = None
    waive_reason: str = ""


# ---- adjustment and posting codes -----------------------------------------------------

CodeKind = Literal["carc", "rarc", "posting"]
CODE_KINDS: tuple[CodeKind, ...] = get_args(CodeKind)
CODE_KIND_LABEL: dict[str, str] = {
    "carc": "Claim adjustment reason codes (CARC)",
    "rarc": "Remittance advice remark codes (RARC)",
    "posting": "Our posting codes",
}
GROUP_CODES: dict[str, str] = {
    "CO": "Contractual obligation",
    "PR": "Patient responsibility",
    "OA": "Other adjustment",
    "PI": "Payer initiated reduction",
    "CR": "Correction and reversal",
}
"""The claim adjustment group codes (X12 CAS01); fixed by the standard."""
MAX_CODES = 5_000
MAX_DESCRIPTION = 1_000


MAX_ALLOWED_CAS = 50
MAX_PAYMENT_TYPE = 20


@dataclass(frozen=True, slots=True)
class CodeSetup:
    """How a posting code (the old Transaction Code Setup) posts: its claim adjustment group
    (CO, PR, OA, PI, CR), the kind of payment it is (a code of billing's `payment_type`
    list), the adjustment reason codes (CARC) it may carry, and whether it is the default
    reason of its list. A code list loaded from a file never changes it."""

    group_code: str = ""
    payment_type: str = ""
    allowed_cas: tuple[str, ...] = ()
    default_reason: bool = False


@dataclass(frozen=True, slots=True)
class AdjustmentCode:
    tenant_id: UUID
    kind: CodeKind
    code: str
    description: str
    starts_on: date | None = None
    ends_on: date | None = None
    active: bool = True
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    setup: CodeSetup | None = None
    """How the code posts. None when saving: the kept setup stays as it is."""


def clean_setup(setup: CodeSetup) -> CodeSetup:
    group = setup.group_code.strip().upper()
    if group and group not in GROUP_CODES:
        raise ValidationError("the adjustment group is CO, PR, OA, PI or CR")
    payment = setup.payment_type.strip().upper()
    if len(payment) > MAX_PAYMENT_TYPE:
        raise ValidationError("the payment type is a code of at most 20 characters")
    if len(setup.allowed_cas) > MAX_ALLOWED_CAS:
        raise ValidationError("name at most 50 allowed CAS codes")
    allowed = tuple(dict.fromkeys(clean_list_code(c) for c in setup.allowed_cas if c.strip()))
    return CodeSetup(group, payment, allowed, setup.default_reason)


def code_kind_of(value: str) -> CodeKind:
    for kind in CODE_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a code list is carc, rarc or posting")


def clean_list_code(value: str) -> str:
    text = "".join(value.split()).upper()
    if not text or len(text) > 12 or not text.replace("-", "").isalnum():
        raise ValidationError("a code is one to twelve letters and digits")
    return text


def clean_description(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValidationError("say what the code means")
    return text[:MAX_DESCRIPTION]


def _list_day(value: str) -> date | None:
    text = value.strip()
    if not text:
        return None
    for shape in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, shape).date()
        except ValueError:
            continue
    raise ValueError(text)


_CODE_HEADERS = ("code", "reason code", "remark code", "carc", "rarc")
_TEXT_HEADERS = ("description", "desc", "meaning", "text", "reason")
_START_HEADERS = ("start", "start date", "starts on", "effective", "effective date")
_END_HEADERS = ("end", "stop", "stop date", "end date", "ends on", "deactivated")


@dataclass(frozen=True, slots=True)
class CodeListRow:
    code: str
    description: str
    starts_on: date | None = None
    ends_on: date | None = None


@dataclass(frozen=True, slots=True)
class CodeListRead:
    rows: tuple[CodeListRow, ...]
    problems: tuple[str, ...]


def read_code_list(text: str) -> CodeListRead:
    """A code list as CSV (or tab separated): a header row naming the code and description
    columns, and optionally start and stop dates. Problems name the row, never its
    content."""
    sample = text[:4096]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        return CodeListRead((), ("the file is empty",))

    def column(names: Sequence[str]) -> int | None:
        return next((i for i, h in enumerate(header) if h in names), None)

    code_at = column(_CODE_HEADERS)
    text_at = column(_TEXT_HEADERS)
    if code_at is None or text_at is None:
        return CodeListRead((), ("the first row must name a code column and a description column",))
    start_at = column(_START_HEADERS)
    end_at = column(_END_HEADERS)
    rows: list[CodeListRow] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(rows) >= MAX_CODES:
            problems.append(f"more than {MAX_CODES} codes: split the file")
            break

        def cell(at: int | None, row: list[str] = row) -> str:
            return row[at] if at is not None and at < len(row) else ""

        try:
            code = clean_list_code(cell(code_at))
            meaning = clean_description(cell(text_at))
        except ValidationError as exc:
            problems.append(f"row {number}: {exc}")
            continue
        try:
            starts = _list_day(cell(start_at))
            ends = _list_day(cell(end_at))
        except ValueError:
            problems.append(f"row {number}: a date is not a date")
            continue
        if starts and ends and ends < starts:
            problems.append(f"row {number}: the code stops before it starts")
            continue
        if code in seen:
            problems.append(f"row {number}: code {code} is in the file twice")
            continue
        seen.add(code)
        rows.append(CodeListRow(code, meaning, starts, ends))
    if not rows and not problems:
        problems.append("the file has no codes")
    return CodeListRead(tuple(rows), tuple(problems[:50]))


def split_adjustment(value: str) -> tuple[str, str]:
    """ "CO-45" or "CO45" as ("CO", "45"); "N130" as ("", "N130")."""
    text = "".join(value.split()).upper()
    if "-" in text:
        group, _, reason = text.partition("-")
        return (group, reason) if group in GROUP_CODES else ("", text)
    if len(text) > 2 and text[:2] in GROUP_CODES and text[2:].isalnum():
        return text[:2], text[2:]
    return "", text


# ---- EOBs read from documents ---------------------------------------------------------

EobStatus = Literal["uploaded", "read", "posted", "set_aside"]
EOB_STATUSES: tuple[EobStatus, ...] = get_args(EobStatus)
EOB_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_EOB_LINES = 200


@dataclass(frozen=True, slots=True)
class EobAdjustment:
    group: str
    reason: str
    amount_cents: int


@dataclass(frozen=True, slots=True)
class EobLine:
    claim_number: str = ""
    code: str = ""
    service_from: date | None = None
    billed_cents: int = 0
    paid_cents: int = 0
    adjustments: tuple[EobAdjustment, ...] = ()
    claim_line_id: UUID | None = None
    """The claim line the person (or the match) chose; required before posting."""


@dataclass(frozen=True, slots=True)
class EobDraft:
    payer_name: str = ""
    payer_id: str = ""
    reference: str = ""
    """The check or EFT trace number."""
    paid_on: date | None = None
    total_cents: int | None = None
    lines: tuple[EobLine, ...] = ()
    found: tuple[tuple[str, str, int], ...] = ()
    """What the reader found: (field, the words it read, page)."""


@dataclass(frozen=True, slots=True)
class EobFile:
    id: UUID
    tenant_id: UUID
    name: str
    content_type: str
    size: int
    status: EobStatus
    created_at: datetime
    by_user: UUID | None = None
    page_count: int = 0
    draft: EobDraft | None = None
    read_at: datetime | None = None
    remittance_id: UUID | None = None
    posted_at: datetime | None = None
    posted_by: UUID | None = None
    reason: str = ""


def clean_file(name: str, content_type: str, data: bytes, types: frozenset[str]) -> str:
    text = " ".join(name.replace("/", " ").replace("\\", " ").split())[:200] or "file"
    if content_type not in types:
        raise ValidationError("the file is a PDF, PNG, JPEG or TIFF")
    if not data:
        raise ValidationError("the file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("the file is larger than 15 MB")
    return text


def clean_eob_draft(draft: EobDraft) -> EobDraft:
    if len(draft.lines) > MAX_EOB_LINES:
        raise ValidationError(f"an EOB has at most {MAX_EOB_LINES} lines")
    lines: list[EobLine] = []
    for line in draft.lines:
        if line.paid_cents < 0 or line.billed_cents < 0:
            raise ValidationError("an amount is not below zero")
        adjustments = tuple(
            EobAdjustment(
                group="".join(a.group.split()).upper()[:2],
                reason="".join(a.reason.split()).upper()[:5],
                amount_cents=a.amount_cents,
            )
            for a in line.adjustments
        )
        for adjustment in adjustments:
            if adjustment.group not in GROUP_CODES:
                raise ValidationError("an adjustment's group is CO, PR, OA, PI or CR")
            if not adjustment.reason:
                raise ValidationError("an adjustment names its reason code")
        lines.append(
            EobLine(
                claim_number=" ".join(line.claim_number.split())[:40],
                code="".join(line.code.split()).upper()[:10],
                service_from=line.service_from,
                billed_cents=line.billed_cents,
                paid_cents=line.paid_cents,
                adjustments=adjustments,
                claim_line_id=line.claim_line_id,
            )
        )
    return EobDraft(
        payer_name=" ".join(draft.payer_name.split())[:200],
        payer_id=" ".join(draft.payer_id.split())[:40],
        reference=" ".join(draft.reference.split())[:60],
        paid_on=draft.paid_on,
        total_cents=draft.total_cents,
        lines=tuple(lines),
        found=draft.found,
    )


def eob_problems(draft: EobDraft) -> list[str]:
    """What stops an EOB draft from being posted, in plain English."""
    found: list[str] = []
    if not draft.reference:
        found.append("Enter the check or EFT number.")
    if draft.paid_on is None:
        found.append("Enter the date the payer paid.")
    if not draft.lines:
        found.append("Add at least one line.")
    for number, line in enumerate(draft.lines, start=1):
        if line.claim_line_id is None:
            found.append(f"Choose the claim line that line {number} pays.")
    if draft.total_cents is not None and draft.lines:
        paid = sum(line.paid_cents for line in draft.lines)
        if paid != draft.total_cents:
            found.append("The lines do not add up to the EOB's total paid.")
    return found


# ---- receipt files ----------------------------------------------------------------------

ReceiptRecord = Literal["remittance", "payment", "deposit"]
RECEIPT_RECORDS: tuple[ReceiptRecord, ...] = get_args(ReceiptRecord)
RECEIPT_TYPES = EOB_TYPES


@dataclass(frozen=True, slots=True)
class ReceiptFile:
    id: UUID
    tenant_id: UUID
    record_kind: ReceiptRecord
    record_id: UUID
    name: str
    content_type: str
    size: int
    at: datetime
    by_user: UUID | None = None
    removed_at: datetime | None = None
    removed_by: UUID | None = None
    remove_reason: str = ""


def receipt_record_of(value: str) -> ReceiptRecord:
    for kind in RECEIPT_RECORDS:
        if kind == value:
            return kind
    raise ValidationError("a receipt file is kept on a remittance, a payment or a deposit")


# ---- a claim's clinical answers ---------------------------------------------------------

PAPERWORK_TYPES: dict[str, str] = {
    "CT": "Certification",
    "DB": "Durable medical equipment prescription",
    "OX": "Oxygen therapy certification",
    "PE": "Parenteral or enteral certification",
    "PO": "Prosthetics or orthotic certification",
    "B3": "Physician order",
    "M1": "Medical record attachment",
    "LA": "Laboratory results",
    "DG": "Diagnostic report",
    "08": "Plan of treatment",
    "09": "Progress report",
    "EB": "Explanation of benefits (another payer)",
    "OZ": "Support data for claim",
}
"""The paperwork report types (X12 PWK01) a supplier sends most."""
PAPERWORK_SENT: dict[str, str] = {
    "AA": "Available on request at our office",
    "BM": "By mail",
    "EL": "Electronically only",
    "EM": "By email",
    "FT": "By file transfer",
    "FX": "By fax",
}
"""How the paperwork goes (X12 PWK02)."""
CmnType = Literal["", "initial", "revised", "renewal"]
CMN_TYPES: tuple[CmnType, ...] = get_args(CmnType)


@dataclass(frozen=True, slots=True)
class Paperwork:
    report_type: str
    sent_by: str
    control: str = ""
    """The attachment control number the paperwork carries (PWK06)."""
    description: str = ""


@dataclass(frozen=True, slots=True)
class ClinicalFields:
    tenant_id: UUID
    claim_id: UUID
    onset_date: date | None = None
    initial_treatment_date: date | None = None
    last_seen_date: date | None = None
    height_inches: int | None = None
    weight_pounds: int | None = None
    cmn_type: CmnType = ""
    cmn_initial_date: date | None = None
    cmn_revised_date: date | None = None
    cmn_recert_date: date | None = None
    cmn_length_months: int | None = None
    paperwork: tuple[Paperwork, ...] = ()
    verification_reference: str = ""
    verified_on: date | None = None
    sales_rep: str = ""
    note: str = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def _line_text(value: str, most: int) -> str:
    return " ".join(value.split())[:most]


def cmn_type_of(value: str) -> CmnType:
    for kind in CMN_TYPES:
        if kind == value:
            return kind
    return ""


def clean_clinical(fields: ClinicalFields, today: date) -> ClinicalFields:
    for when, what in (
        (fields.onset_date, "the onset date"),
        (fields.initial_treatment_date, "the first treatment date"),
        (fields.last_seen_date, "the date last seen"),
        (fields.verified_on, "the verification date"),
    ):
        if when is not None and when > today:
            raise ValidationError(f"{what} is not in the future")
    if fields.height_inches is not None and not 1 <= fields.height_inches <= 120:
        raise ValidationError("height is 1 to 120 inches")
    if fields.weight_pounds is not None and not 1 <= fields.weight_pounds <= 1500:
        raise ValidationError("weight is 1 to 1,500 pounds")
    if fields.cmn_type not in CMN_TYPES:
        raise ValidationError("a certificate is initial, revised or renewal")
    if fields.cmn_length_months is not None and not 1 <= fields.cmn_length_months <= 99:
        raise ValidationError("the length of need is 1 to 99 months")
    if len(fields.paperwork) > 10:
        raise ValidationError("a claim names at most 10 pieces of paperwork")
    paperwork: list[Paperwork] = []
    for item in fields.paperwork:
        report = item.report_type.strip().upper()
        sent = item.sent_by.strip().upper()
        if report not in PAPERWORK_TYPES:
            raise ValidationError(f"{report or 'an empty value'} is not a paperwork type we send")
        if sent not in PAPERWORK_SENT:
            raise ValidationError(
                "say how the paperwork goes: mail, fax, email, file or on request"
            )
        control = "".join(item.control.split())[:50]
        if sent != "AA" and not control:
            raise ValidationError("paperwork sent apart from the claim needs its control number")
        paperwork.append(Paperwork(report, sent, control, _line_text(item.description, 200)))
    return ClinicalFields(
        tenant_id=fields.tenant_id,
        claim_id=fields.claim_id,
        onset_date=fields.onset_date,
        initial_treatment_date=fields.initial_treatment_date,
        last_seen_date=fields.last_seen_date,
        height_inches=fields.height_inches,
        weight_pounds=fields.weight_pounds,
        cmn_type=fields.cmn_type,
        cmn_initial_date=fields.cmn_initial_date,
        cmn_revised_date=fields.cmn_revised_date,
        cmn_recert_date=fields.cmn_recert_date,
        cmn_length_months=fields.cmn_length_months,
        paperwork=tuple(paperwork),
        verification_reference=_line_text(fields.verification_reference, 60),
        verified_on=fields.verified_on,
        sales_rep=_line_text(fields.sales_rep, 120),
        note=" ".join(fields.note.split())[:2000],
        updated_at=fields.updated_at,
        updated_by=fields.updated_by,
    )


def clinical_body(fields: ClinicalFields) -> dict[str, object]:
    """The answers as kept (sealed)."""

    def day(value: date | None) -> str:
        return value.isoformat() if value else ""

    return {
        "onset_date": day(fields.onset_date),
        "initial_treatment_date": day(fields.initial_treatment_date),
        "last_seen_date": day(fields.last_seen_date),
        "height_inches": fields.height_inches,
        "weight_pounds": fields.weight_pounds,
        "cmn_type": fields.cmn_type,
        "cmn_initial_date": day(fields.cmn_initial_date),
        "cmn_revised_date": day(fields.cmn_revised_date),
        "cmn_recert_date": day(fields.cmn_recert_date),
        "cmn_length_months": fields.cmn_length_months,
        "paperwork": [
            {
                "report_type": p.report_type,
                "sent_by": p.sent_by,
                "control": p.control,
                "description": p.description,
            }
            for p in fields.paperwork
        ],
        "verification_reference": fields.verification_reference,
        "verified_on": day(fields.verified_on),
        "sales_rep": fields.sales_rep,
        "note": fields.note,
    }


def clinical_of(
    tenant_id: UUID,
    claim_id: UUID,
    body: Mapping[str, object],
    *,
    updated_at: datetime | None,
    updated_by: UUID | None,
) -> ClinicalFields:
    def day(name: str) -> date | None:
        text = str(body.get(name) or "")
        try:
            return date.fromisoformat(text) if text else None
        except ValueError:
            return None

    def number(name: str) -> int | None:
        value = body.get(name)
        return value if isinstance(value, int) else None

    def text(name: str) -> str:
        return str(body.get(name) or "")

    raw = body.get("paperwork")
    items: list[Paperwork] = []
    if isinstance(raw, list):
        for entry in raw:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(entry, dict):
                item: dict[str, object] = {str(k): v for k, v in entry.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
                items.append(
                    Paperwork(
                        str(item.get("report_type") or ""),
                        str(item.get("sent_by") or ""),
                        str(item.get("control") or ""),
                        str(item.get("description") or ""),
                    )
                )
    cmn = text("cmn_type")
    return ClinicalFields(
        tenant_id=tenant_id,
        claim_id=claim_id,
        onset_date=day("onset_date"),
        initial_treatment_date=day("initial_treatment_date"),
        last_seen_date=day("last_seen_date"),
        height_inches=number("height_inches"),
        weight_pounds=number("weight_pounds"),
        cmn_type=cmn_type_of(cmn),
        cmn_initial_date=day("cmn_initial_date"),
        cmn_revised_date=day("cmn_revised_date"),
        cmn_recert_date=day("cmn_recert_date"),
        cmn_length_months=number("cmn_length_months"),
        paperwork=tuple(items),
        verification_reference=text("verification_reference"),
        verified_on=day("verified_on"),
        sales_rep=text("sales_rep"),
        note=text("note"),
        updated_at=updated_at,
        updated_by=updated_by,
    )


# ---- the billing summary ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SummaryBucket:
    key: str
    label: str
    group: str
    count: int
    amount_cents: int
    link: str = ""
    """Where the list behind the bucket is, in the workspace."""


@dataclass(frozen=True, slots=True)
class BillingSummary:
    as_of: datetime
    buckets: tuple[SummaryBucket, ...] = field(default_factory=tuple[SummaryBucket, ...])

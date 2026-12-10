"""Working claims: holds, notes with comment threads, audit and appeal records, who a claim
is assigned to, the work list's buckets, balance transfers and write-off batches.

A hold stops a claim from going out (and, for some kinds, from the patient's statements)
until a person releases it. Each kind has its own reason to exist:

- a manual hold: a person stopped the claim, with a reason; it stops sending and
  statements;
- a span-date hold: the claim waits until a day (a span of service that is not over); it
  is released by itself on that day;
- an unassigned hold: the claim waits for someone to own it; it is released by itself
  when the claim is assigned;
- a statement hold: the claim's patient share stays off statements and reminders; the
  claim itself may be sent;
- a reprint hold: the claim waits to be printed again on paper; it is released by itself
  when its form is printed.

One open hold of a kind per claim. A note is open until a person closes it; its follow-up
day puts the claim in the work list's "follow-up due" bucket. An appeal (or an audit) is a
record of what was disputed, line by line, when it is due, when it was sent and how it
ended; sending an appeal moves a denied or partly paid claim to appealed.

A write-off batch is proposed by one person and approved by another (two people), then
posted line by line as write-off rows; nothing is written off before the second person
says yes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.billing.domain.claims import ClaimStatus
from connect.platform.common.errors import ValidationError

HoldKind = Literal["manual", "span_date", "unassigned", "statement", "reprint", "route_review"]
HOLD_KINDS: tuple[HoldKind, ...] = get_args(HoldKind)
HOLD_LABEL: dict[HoldKind, str] = {
    "manual": "Manual hold",
    "span_date": "Span-date hold",
    "unassigned": "Unassigned hold",
    "statement": "Statement hold",
    "reprint": "Reprint hold",
    "route_review": "Route review hold",
}
"""A route review hold (t_0095): the claim routing matrix, when it is on, found no route,
an expired one, routes that disagree, or a manual review route; a person releases it."""
STOPS_SENDING: frozenset[HoldKind] = frozenset(
    {"manual", "span_date", "unassigned", "reprint", "route_review"}
)
STOPS_STATEMENTS: frozenset[HoldKind] = frozenset({"manual", "statement"})

NoteStatus = Literal["open", "closed"]
AppealKind = Literal["appeal", "audit"]
AppealStatus = Literal["open", "sent", "won", "partly_won", "lost", "withdrawn"]
APPEAL_STATUSES: tuple[AppealStatus, ...] = get_args(AppealStatus)
APPEAL_LABEL: dict[AppealStatus, str] = {
    "open": "Open",
    "sent": "Sent to the payer",
    "won": "Won",
    "partly_won": "Partly won",
    "lost": "Lost",
    "withdrawn": "Withdrawn",
}
APPEAL_MOVES: dict[AppealStatus, frozenset[AppealStatus]] = {
    "open": frozenset({"sent", "withdrawn"}),
    "sent": frozenset({"won", "partly_won", "lost", "withdrawn"}),
    "won": frozenset(),
    "partly_won": frozenset(),
    "lost": frozenset(),
    "withdrawn": frozenset(),
}
APPEAL_DECIDED: frozenset[AppealStatus] = frozenset({"won", "partly_won", "lost", "withdrawn"})
MAX_APPEAL_LEVEL = 5
DEFAULT_APPEAL_DAYS = 60

BatchStatus = Literal["proposed", "approved", "refused"]
TransferDirection = Literal["to_patient", "to_insurance"]

MAX_TEXT = 2000
MAX_REASON = 500
MAX_BULK = 200

Bucket = Literal[
    "draft",
    "ready",
    "rejected",
    "waiting",
    "denied",
    "partly_paid",
    "appealed",
    "held",
    "follow_up",
    "unassigned",
]
BUCKETS: tuple[Bucket, ...] = get_args(Bucket)
BUCKET_LABEL: dict[Bucket, str] = {
    "draft": "Draft",
    "ready": "Ready to send",
    "rejected": "Rejected",
    "waiting": "Waiting on the payer",
    "denied": "Denied",
    "partly_paid": "Partly paid",
    "appealed": "Appealed",
    "held": "On hold",
    "follow_up": "Follow-up due",
    "unassigned": "Not assigned",
}
BUCKET_STATUSES: dict[Bucket, frozenset[ClaimStatus]] = {
    "draft": frozenset({"draft"}),
    "ready": frozenset({"ready"}),
    "rejected": frozenset({"rejected"}),
    "waiting": frozenset({"submitted", "accepted"}),
    "denied": frozenset({"denied"}),
    "partly_paid": frozenset({"partly_paid"}),
    "appealed": frozenset({"appealed"}),
}
WORKED: frozenset[ClaimStatus] = frozenset(
    {"draft", "ready", "rejected", "submitted", "accepted", "denied", "partly_paid", "appealed"}
)
"""A claim still being worked: the work list shows these, and the held, follow-up and
unassigned buckets count only these."""


def clean_text(value: str, what: str, *, limit: int = MAX_TEXT, required: bool = True) -> str:
    text = "\n".join(" ".join(line.split()) for line in value.strip().splitlines()).strip()
    if required and not text:
        raise ValidationError(f"write the {what}")
    if len(text) > limit:
        raise ValidationError(f"the {what} can be at most {limit} characters")
    return text


def hold_kind(value: object) -> HoldKind:
    for kind in HOLD_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a hold is manual, span-date, unassigned, statement or reprint")


@dataclass(frozen=True, slots=True)
class ClaimHold:
    id: UUID
    tenant_id: UUID
    claim_id: UUID
    kind: HoldKind
    reason: str
    placed_at: datetime
    placed_by: UUID | None = None
    by_module: str = ""
    until: date | None = None
    """A span-date hold's day: released by itself on it."""
    released_at: datetime | None = None
    released_by: UUID | None = None
    release_reason: str = ""

    @property
    def active(self) -> bool:
        return self.released_at is None


def check_hold(kind: HoldKind, reason: str, until: date | None, today: date) -> str:
    """The reason, cleaned. A span-date hold needs a day after today; only it has one."""
    text = clean_text(reason, "reason", limit=MAX_REASON, required=kind == "manual")
    if kind == "span_date":
        if until is None:
            raise ValidationError("a span-date hold needs the day it ends")
        if until <= today:
            raise ValidationError("a span-date hold ends after today")
    elif until is not None:
        raise ValidationError("only a span-date hold has an end day")
    return text


def stops_sending(holds: list[ClaimHold] | tuple[ClaimHold, ...]) -> tuple[ClaimHold, ...]:
    return tuple(h for h in holds if h.active and h.kind in STOPS_SENDING)


def stops_statements(holds: list[ClaimHold] | tuple[ClaimHold, ...]) -> tuple[ClaimHold, ...]:
    return tuple(h for h in holds if h.active and h.kind in STOPS_STATEMENTS)


def held_text(holds: tuple[ClaimHold, ...]) -> str:
    return ", ".join(HOLD_LABEL[h.kind].lower() for h in holds)


@dataclass(frozen=True, slots=True)
class NoteComment:
    id: UUID
    note_id: UUID
    text: str
    at: datetime
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class ClaimNote:
    id: UUID
    tenant_id: UUID
    claim_id: UUID
    text: str
    status: NoteStatus
    created_at: datetime
    created_by: UUID | None = None
    by_module: str = ""
    follow_up_on: date | None = None
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    comments: tuple[NoteComment, ...] = ()


def check_follow_up(day: date | None, today: date) -> date | None:
    if day is not None and day < today:
        raise ValidationError("a follow-up is today or later")
    return day


@dataclass(frozen=True, slots=True)
class AppealItem:
    claim_line_id: UUID
    amount_cents: int
    """What is disputed on the line."""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Appeal:
    """An appeal of a payer's decision, or an audit the payer opened, on one claim."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    kind: AppealKind
    level: int
    status: AppealStatus
    reason: str
    opened_on: date
    created_at: datetime
    updated_at: datetime
    due_on: date | None = None
    """The last day the payer takes it: from the payer's appeal days after the denial."""
    sent_on: date | None = None
    decided_on: date | None = None
    outcome: str = ""
    recovered_cents: int = 0
    reference: str = ""
    """The payer's reference for the appeal or audit."""
    items: tuple[AppealItem, ...] = ()
    created_by: UUID | None = None
    updated_by: UUID | None = None
    audited_on: date | None = None
    """For an audit: the day the payer audited the claim."""
    classification: str = ""
    dme_mac: str = ""
    """The DME Medicare administrative contractor (jurisdiction) that audits."""
    case_id: str = ""

    @property
    def disputed_cents(self) -> int:
        return sum(i.amount_cents for i in self.items)


def appeal_kind(value: object) -> AppealKind:
    if value == "audit":
        return "audit"
    if value == "appeal":
        return "appeal"
    raise ValidationError("a record is an appeal or an audit")


def appeal_status(value: object) -> AppealStatus:
    for status in APPEAL_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not an appeal status")


def appeal_due(denied_on: date, appeal_days: int) -> date:
    return denied_on + timedelta(days=appeal_days if appeal_days > 0 else DEFAULT_APPEAL_DAYS)


def check_level(level: int) -> int:
    if not 1 <= level <= MAX_APPEAL_LEVEL:
        raise ValidationError(f"an appeal level is 1 to {MAX_APPEAL_LEVEL}")
    return level


@dataclass(frozen=True, slots=True)
class Assignment:
    claim_id: UUID
    tenant_id: UUID
    assigned_to: UUID
    assigned_at: datetime
    assigned_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class WorkRow:
    """One claim of the work list, with what the list shows of it."""

    claim_id: UUID
    number: str
    contact_id: UUID
    payer_id: str
    status: ClaimStatus
    total_cents: int
    balance_cents: int
    currency: str
    status_changed_at: datetime | None
    assigned_to: UUID | None
    holds: tuple[HoldKind, ...]
    follow_up_on: date | None
    """The earliest follow-up of the claim's open notes."""
    appeal_due_on: date | None
    """The earliest due day of the claim's open or sent appeals."""
    order_id: UUID | None = None
    policy_id: UUID | None = None
    billing_branch_id: UUID | None = None
    level: str = "P"
    allowed_cents: int | None = None
    """What the payer allows: the charge less its contractual write-downs, once the payer
    answered."""


@dataclass(frozen=True, slots=True)
class BucketCount:
    bucket: Bucket
    count: int
    amount_cents: int


@dataclass(frozen=True, slots=True)
class WorkFilter:
    bucket: Bucket | None = None
    assigned_to: UUID | None = None
    unassigned: bool = False
    payer_id: str | None = None
    contact_id: UUID | None = None
    older_than_days: int = 0
    lop: bool = False
    """Only letter of protection claims."""


def bucket_of(value: object) -> Bucket:
    for bucket in BUCKETS:
        if bucket == value:
            return bucket
    raise ValidationError(f"{value} is not a work list bucket")


# ---- balance transfers -------------------------------------------------------------------


def transfer_direction(value: object) -> TransferDirection:
    if value == "to_patient":
        return "to_patient"
    if value == "to_insurance":
        return "to_insurance"
    raise ValidationError("a balance moves to the patient or back to the payer")


def spread(amount_cents: int, owed: list[tuple[UUID, int]]) -> list[tuple[UUID, int]]:
    """`amount_cents` taken from each key in turn, never more than it owes. The caller
    checks the total first; what cannot be taken is left out."""
    left = amount_cents
    taken: list[tuple[UUID, int]] = []
    for key, can in owed:
        if left <= 0:
            break
        take = min(left, can)
        if take > 0:
            taken.append((key, take))
            left -= take
    return taken


# ---- write-off batches -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WriteOffItem:
    id: UUID
    batch_id: UUID
    contact_id: UUID
    amount_cents: int
    """What was proposed."""
    claim_id: UUID | None = None
    """An insurance balance on a claim; or else a patient's balance on a charge."""
    charge_id: UUID | None = None
    posted_cents: int = 0
    """What was written off on approval: never more than was owed then."""
    message: str = ""


@dataclass(frozen=True, slots=True)
class WriteOffBatch:
    id: UUID
    tenant_id: UUID
    number: str
    status: BatchStatus
    reason: str
    proposed_at: datetime
    proposed_by: UUID
    items: tuple[WriteOffItem, ...] = ()
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    decision_note: str = ""
    currency: str = "USD"

    @property
    def total_cents(self) -> int:
        return sum(i.amount_cents for i in self.items)

    @property
    def posted_cents(self) -> int:
        return sum(i.posted_cents for i in self.items)


@dataclass(frozen=True, slots=True)
class WriteOffCandidate:
    """A small balance the write-off work list offers: on a claim (insurance) or a charge
    the patient owes."""

    contact_id: UUID
    owed_cents: int
    age_days: int
    claim_id: UUID | None = None
    claim_number: str = ""
    payer_id: str = ""
    charge_id: UUID | None = None
    code: str = ""
    status: str = ""
    policy_id: UUID | None = None
    charge_cents: int = 0
    allowed_cents: int | None = None
    paid_cents: int = 0
    service_from: date | None = None
    branch_id: UUID | None = None
    prescriber_name: str = ""
    assigned_to: UUID | None = None
    adjustments: tuple[tuple[str, int], ...] = ()
    """Each adjustment reason (group-reason, as CO-45) and how much it wrote off."""


# ---- what a biller types on a claim ------------------------------------------------------

AUDIT_STATUS: dict[str, str] = {
    "": "None",
    "pending": "Audit pending",
    "in_audit": "In audit",
    "passed": "Passed",
    "failed": "Failed",
    "closed": "Closed",
}
VOID_REASON_TYPE: dict[str, str] = {
    "": "None",
    "wrong_patient": "Wrong patient",
    "wrong_payer": "Wrong insurance",
    "wrong_provider": "Wrong provider",
    "duplicate": "Duplicate claim",
    "wrong_service": "Wrong service or dates",
    "not_rendered": "Service not rendered",
    "other": "Other",
}
DELAY_REASON: dict[str, str] = {
    "": "None",
    "1": "1 Proof of eligibility unknown or unavailable",
    "2": "2 Litigation",
    "3": "3 Authorization delays",
    "4": "4 Delay in certifying provider",
    "5": "5 Delay in supplying billing forms",
    "6": "6 Delay in delivery of custom-made appliances",
    "7": "7 Third party processing delay",
    "8": "8 Delay in eligibility determination",
    "9": "9 Original claim rejected or denied for a reason unrelated to the billing limit",
    "10": "10 Administration delay in the prior approval process",
    "11": "11 Other",
    "15": "15 Natural disaster",
}
"""The X12 claim delay reason codes (CLM20)."""


@dataclass(frozen=True, slots=True)
class ClaimWorkDetails:
    """What a biller types on the old claim page that the claim itself does not keep."""

    claim_id: UUID
    tenant_id: UUID
    updated_at: datetime
    date_needed: date | None = None
    audit_status: str = ""
    void_reason_type: str = ""
    delay_reason: str = ""
    box_10d: str = ""
    box_10: str = ""
    box_24ia: str = ""
    box_24jb: str = ""
    eclaims_attachment: bool = False
    attachment_id: str = ""
    zero_on_void: bool = False
    notes: str = ""
    lop: bool = False
    """A letter of protection claim: an attorney's promise to pay from a settlement."""
    updated_by: UUID | None = None


def _choice(value: str, choices: dict[str, str], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{value} is not a {what}")
    return value


def _box(value: str, what: str, limit: int = 80) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def check_details(details: ClaimWorkDetails) -> ClaimWorkDetails:
    return ClaimWorkDetails(
        claim_id=details.claim_id,
        tenant_id=details.tenant_id,
        updated_at=details.updated_at,
        date_needed=details.date_needed,
        audit_status=_choice(details.audit_status, AUDIT_STATUS, "audit status"),
        void_reason_type=_choice(details.void_reason_type, VOID_REASON_TYPE, "void reason type"),
        delay_reason=_choice(details.delay_reason, DELAY_REASON, "delay reason"),
        box_10d=_box(details.box_10d, "box 10D", 19),
        box_10=_box(details.box_10, "box 10"),
        box_24ia=_box(details.box_24ia, "box 24Ia", 2),
        box_24jb=_box(details.box_24jb, "box 24Jb", 17),
        eclaims_attachment=details.eclaims_attachment,
        attachment_id=_box(details.attachment_id, "the attachment id", 50),
        zero_on_void=details.zero_on_void,
        notes=clean_text(details.notes, "notes", required=False),
        lop=details.lop,
        updated_by=details.updated_by,
    )


# ---- settings ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkSettings:
    """What the work list, the write-off list, printing and reminders use. One per
    organization."""

    tenant_id: UUID
    updated_at: datetime
    small_balance_cents: int = 1000
    """The write-off list offers balances at or below this."""
    small_balance_days: int = 90
    """And only when the claim (or charge) is at least this old."""
    print_offset_x: int = 0
    print_offset_y: int = 0
    """Points (1/72 inch) to move printed values when they land off the red form's boxes."""
    reminders_on: bool = False
    reminder_days: tuple[int, ...] = (15, 30)
    """Days after a statement each reminder goes, while the patient still owes."""
    reminder_minimum_cents: int = 500
    updated_by: UUID | None = None


def check_work_settings(settings: WorkSettings) -> WorkSettings:
    if not 0 <= settings.small_balance_cents <= 100_000:
        raise ValidationError("the small balance is $0 to $1,000")
    if not 0 <= settings.small_balance_days <= 3650:
        raise ValidationError("the age is 0 to 3650 days")
    if not (-72 <= settings.print_offset_x <= 72 and -72 <= settings.print_offset_y <= 72):
        raise ValidationError("a print offset is at most one inch (72 points) either way")
    days = tuple(sorted(set(settings.reminder_days)))
    if len(days) > 6 or any(not 1 <= d <= 365 for d in days):
        raise ValidationError("up to six reminders, each 1 to 365 days after the statement")
    if not 0 <= settings.reminder_minimum_cents <= 1_000_000:
        raise ValidationError("the reminder minimum is $0 to $10,000")
    return WorkSettings(
        tenant_id=settings.tenant_id,
        updated_at=settings.updated_at,
        small_balance_cents=settings.small_balance_cents,
        small_balance_days=settings.small_balance_days,
        print_offset_x=settings.print_offset_x,
        print_offset_y=settings.print_offset_y,
        reminders_on=settings.reminders_on,
        reminder_days=days,
        reminder_minimum_cents=settings.reminder_minimum_cents,
        updated_by=settings.updated_by,
    )

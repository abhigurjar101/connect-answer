"""Working claims over HTTP: holds, notes and comments, appeal and audit records, who works a
claim, the work list and its buckets, bulk updates, changing the payer, moving a balance,
the write-off work list, paper claim forms and their print history.

Looking needs `billing.see`. Holds, notes, appeals, assignment, bulk updates, changing the
payer and printing need `billing.claims.change`; moving a balance and proposing write-offs
need `billing.payments.post`; approving or refusing write-offs needs
`billing.writeoffs.approve` (and a second person: never the one who proposed them); payer
forms and the work settings need `billing.settings.change`. Every route names the
organization in the path; a record of another organization is answered as not found.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.claims_routes import BillingClaimResponse
from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import (
    APPROVE_WRITE_OFFS,
    CLAIMS,
    PAYMENTS,
    SEE,
    SETTINGS,
)
from connect.modules.billing.application.claim_work import BulkResult, WorkView
from connect.modules.billing.domain.claim_work import (
    APPEAL_LABEL,
    AUDIT_STATUS,
    BUCKET_LABEL,
    DELAY_REASON,
    HOLD_LABEL,
    VOID_REASON_TYPE,
    Appeal,
    AppealItem,
    AppealKind,
    AppealStatus,
    Assignment,
    Bucket,
    BucketCount,
    ClaimHold,
    ClaimNote,
    ClaimWorkDetails,
    HoldKind,
    TransferDirection,
    WorkFilter,
    WorkRow,
    WorkSettings,
    WriteOffBatch,
    WriteOffCandidate,
)
from connect.modules.billing.domain.claims import ClaimStatus
from connect.modules.billing.domain.forms import FORM_LABEL, ClaimForm, ClaimPrint, PayerForm

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-claim-work"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


# ---- models ------------------------------------------------------------------------------


class BillingHoldModel(BaseModel):
    id: UUID
    claim_id: UUID
    kind: HoldKind
    label: str
    reason: str
    placed_at: datetime
    placed_by: UUID | None
    by_module: str
    until: date | None
    active: bool
    released_at: datetime | None
    released_by: UUID | None
    release_reason: str

    @classmethod
    def of(cls, hold: ClaimHold) -> BillingHoldModel:
        return cls(
            id=hold.id,
            claim_id=hold.claim_id,
            kind=hold.kind,
            label=HOLD_LABEL[hold.kind],
            reason=hold.reason,
            placed_at=hold.placed_at,
            placed_by=hold.placed_by,
            by_module=hold.by_module,
            until=hold.until,
            active=hold.active,
            released_at=hold.released_at,
            released_by=hold.released_by,
            release_reason=hold.release_reason,
        )


class BillingNoteCommentModel(BaseModel):
    id: UUID
    text: str
    at: datetime
    by_user: UUID | None


class BillingNoteModel(BaseModel):
    id: UUID
    claim_id: UUID
    text: str
    status: Literal["open", "closed"]
    created_at: datetime
    created_by: UUID | None
    by_module: str
    follow_up_on: date | None
    closed_at: datetime | None
    closed_by: UUID | None
    comments: list[BillingNoteCommentModel]

    @classmethod
    def of(cls, note: ClaimNote) -> BillingNoteModel:
        return cls(
            id=note.id,
            claim_id=note.claim_id,
            text=note.text,
            status=note.status,
            created_at=note.created_at,
            created_by=note.created_by,
            by_module=note.by_module,
            follow_up_on=note.follow_up_on,
            closed_at=note.closed_at,
            closed_by=note.closed_by,
            comments=[
                BillingNoteCommentModel(id=c.id, text=c.text, at=c.at, by_user=c.by_user)
                for c in note.comments
            ],
        )


class BillingAppealItemModel(BaseModel):
    claim_line_id: UUID
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    note: str = Field(default="", max_length=500)


class BillingAppealModel(BaseModel):
    id: UUID
    claim_id: UUID
    kind: AppealKind
    level: int
    status: AppealStatus
    status_label: str
    reason: str
    opened_on: date
    due_on: date | None
    sent_on: date | None
    decided_on: date | None
    outcome: str
    recovered_cents: int
    disputed_cents: int
    reference: str
    items: list[BillingAppealItemModel]
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None
    audited_on: date | None = None
    classification: str = ""
    dme_mac: str = ""
    case_id: str = ""

    @classmethod
    def of(cls, appeal: Appeal) -> BillingAppealModel:
        return cls(
            id=appeal.id,
            claim_id=appeal.claim_id,
            kind=appeal.kind,
            level=appeal.level,
            status=appeal.status,
            status_label=APPEAL_LABEL[appeal.status],
            reason=appeal.reason,
            opened_on=appeal.opened_on,
            due_on=appeal.due_on,
            sent_on=appeal.sent_on,
            decided_on=appeal.decided_on,
            outcome=appeal.outcome,
            recovered_cents=appeal.recovered_cents,
            disputed_cents=appeal.disputed_cents,
            reference=appeal.reference,
            items=[
                BillingAppealItemModel(
                    claim_line_id=i.claim_line_id, amount_cents=i.amount_cents, note=i.note
                )
                for i in appeal.items
            ],
            created_at=appeal.created_at,
            updated_at=appeal.updated_at,
            created_by=appeal.created_by,
            audited_on=appeal.audited_on,
            classification=appeal.classification,
            dme_mac=appeal.dme_mac,
            case_id=appeal.case_id,
        )


class BillingClaimDetailsModel(BaseModel):
    """What a biller types on the claim page that the claim itself does not keep."""

    date_needed: date | None = None
    audit_status: str = Field(default="", max_length=20)
    void_reason_type: str = Field(default="", max_length=30)
    delay_reason: str = Field(default="", max_length=3)
    box_10d: str = Field(default="", max_length=19)
    box_10: str = Field(default="", max_length=80)
    box_24ia: str = Field(default="", max_length=2)
    box_24jb: str = Field(default="", max_length=17)
    eclaims_attachment: bool = False
    attachment_id: str = Field(default="", max_length=50)
    zero_on_void: bool = False
    notes: str = Field(default="", max_length=2000)
    lop: bool = False
    """A letter of protection claim."""

    @classmethod
    def of(cls, found: ClaimWorkDetails) -> BillingClaimDetailsModel:
        return cls(
            date_needed=found.date_needed,
            audit_status=found.audit_status,
            void_reason_type=found.void_reason_type,
            delay_reason=found.delay_reason,
            box_10d=found.box_10d,
            box_10=found.box_10,
            box_24ia=found.box_24ia,
            box_24jb=found.box_24jb,
            eclaims_attachment=found.eclaims_attachment,
            attachment_id=found.attachment_id,
            zero_on_void=found.zero_on_void,
            notes=found.notes,
            lop=found.lop,
        )


class BillingClaimDetailsResponse(BaseModel):
    details: BillingClaimDetailsModel
    updated_at: datetime | None
    updated_by: UUID | None
    audit_statuses: dict[str, str]
    void_reason_types: dict[str, str]
    delay_reasons: dict[str, str]

    @classmethod
    def of(cls, found: ClaimWorkDetails, *, kept: bool = True) -> BillingClaimDetailsResponse:
        return cls(
            details=BillingClaimDetailsModel.of(found),
            updated_at=found.updated_at if kept else None,
            updated_by=found.updated_by,
            audit_statuses=AUDIT_STATUS,
            void_reason_types=VOID_REASON_TYPE,
            delay_reasons=DELAY_REASON,
        )


class BillingAssignmentModel(BaseModel):
    claim_id: UUID
    assigned_to: UUID
    assigned_at: datetime
    assigned_by: UUID | None

    @classmethod
    def of(cls, found: Assignment | None) -> BillingAssignmentModel | None:
        if found is None:
            return None
        return cls(
            claim_id=found.claim_id,
            assigned_to=found.assigned_to,
            assigned_at=found.assigned_at,
            assigned_by=found.assigned_by,
        )


class BillingClaimPrintModel(BaseModel):
    id: UUID
    claim_id: UUID
    form: ClaimForm
    form_label: str
    number: int
    printed_at: datetime
    data_only: bool
    pages: int
    printed_by: UUID | None
    document_id: UUID | None
    """Download it through the documents routes."""
    reason: str

    @classmethod
    def of(cls, printed: ClaimPrint) -> BillingClaimPrintModel:
        return cls(
            id=printed.id,
            claim_id=printed.claim_id,
            form=printed.form,
            form_label=FORM_LABEL[printed.form],
            number=printed.number,
            printed_at=printed.printed_at,
            data_only=printed.data_only,
            pages=printed.pages,
            printed_by=printed.printed_by,
            document_id=printed.document_id,
            reason=printed.reason,
        )


class BillingClaimWorkResponse(BaseModel):
    claim_id: UUID
    assignment: BillingAssignmentModel | None
    holds: list[BillingHoldModel]
    """Newest first, open and released."""
    notes: list[BillingNoteModel]
    appeals: list[BillingAppealModel]
    prints: list[BillingClaimPrintModel]
    form: ClaimForm
    """The paper form the claim's payer takes."""
    details: BillingClaimDetailsModel | None = None

    @classmethod
    def of(cls, view: WorkView) -> BillingClaimWorkResponse:
        return cls(
            claim_id=view.claim_id,
            assignment=BillingAssignmentModel.of(view.assignment),
            holds=[BillingHoldModel.of(h) for h in view.holds],
            notes=[BillingNoteModel.of(n) for n in view.notes],
            appeals=[BillingAppealModel.of(a) for a in view.appeals],
            prints=[BillingClaimPrintModel.of(p) for p in view.prints],
            form=view.form,
            details=BillingClaimDetailsModel.of(view.details) if view.details else None,
        )


class BillingWorkRowModel(BaseModel):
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
    holds: list[HoldKind]
    follow_up_on: date | None
    appeal_due_on: date | None
    order_id: UUID | None = None
    policy_id: UUID | None = None
    billing_branch_id: UUID | None = None
    level: str = "P"
    allowed_cents: int | None = None

    @classmethod
    def of(cls, row: WorkRow) -> BillingWorkRowModel:
        return cls(
            claim_id=row.claim_id,
            number=row.number,
            contact_id=row.contact_id,
            payer_id=row.payer_id,
            status=row.status,
            total_cents=row.total_cents,
            balance_cents=row.balance_cents,
            currency=row.currency,
            status_changed_at=row.status_changed_at,
            assigned_to=row.assigned_to,
            holds=list(row.holds),
            follow_up_on=row.follow_up_on,
            appeal_due_on=row.appeal_due_on,
            order_id=row.order_id,
            policy_id=row.policy_id,
            billing_branch_id=row.billing_branch_id,
            level=row.level,
            allowed_cents=row.allowed_cents,
        )


class BillingWorkListResponse(BaseModel):
    claims: list[BillingWorkRowModel]
    """Oldest status first: the claim waiting longest is worked first."""
    total: int


class BillingBucketModel(BaseModel):
    bucket: Bucket
    label: str
    count: int
    amount_cents: int

    @classmethod
    def of(cls, found: BucketCount) -> BillingBucketModel:
        return cls(
            bucket=found.bucket,
            label=BUCKET_LABEL[found.bucket],
            count=found.count,
            amount_cents=found.amount_cents,
        )


class BillingBucketsResponse(BaseModel):
    buckets: list[BillingBucketModel]


class BillingBulkResultModel(BaseModel):
    claim_id: UUID
    done: bool
    message: str

    @classmethod
    def of(cls, result: BulkResult) -> BillingBulkResultModel:
        return cls(claim_id=result.claim_id, done=result.done, message=result.message)


class BillingBulkResponse(BaseModel):
    results: list[BillingBulkResultModel]
    done: int
    failed: int


class BillingWriteOffAdjustmentModel(BaseModel):
    code: str
    """Group and reason, as CO-45."""
    amount_cents: int


class BillingWriteOffCandidateModel(BaseModel):
    contact_id: UUID
    owed_cents: int
    age_days: int
    claim_id: UUID | None
    claim_number: str
    payer_id: str
    charge_id: UUID | None
    code: str
    status: str
    policy_id: UUID | None = None
    charge_cents: int = 0
    allowed_cents: int | None = None
    paid_cents: int = 0
    service_from: date | None = None
    branch_id: UUID | None = None
    prescriber_name: str = ""
    assigned_to: UUID | None = None
    adjustments: list[BillingWriteOffAdjustmentModel] = Field(
        default_factory=list[BillingWriteOffAdjustmentModel]
    )

    @classmethod
    def of(cls, found: WriteOffCandidate) -> BillingWriteOffCandidateModel:
        return cls(
            contact_id=found.contact_id,
            owed_cents=found.owed_cents,
            age_days=found.age_days,
            claim_id=found.claim_id,
            claim_number=found.claim_number,
            payer_id=found.payer_id,
            charge_id=found.charge_id,
            code=found.code,
            status=found.status,
            policy_id=found.policy_id,
            charge_cents=found.charge_cents,
            allowed_cents=found.allowed_cents,
            paid_cents=found.paid_cents,
            service_from=found.service_from,
            branch_id=found.branch_id,
            prescriber_name=found.prescriber_name,
            assigned_to=found.assigned_to,
            adjustments=[
                BillingWriteOffAdjustmentModel(code=code, amount_cents=cents)
                for code, cents in found.adjustments
            ],
        )


class BillingWriteOffCandidatesResponse(BaseModel):
    candidates: list[BillingWriteOffCandidateModel]
    max_cents: int
    older_than_days: int


class BillingWriteOffItemModel(BaseModel):
    id: UUID
    contact_id: UUID
    claim_id: UUID | None
    charge_id: UUID | None
    amount_cents: int
    posted_cents: int
    message: str


class BillingWriteOffBatchModel(BaseModel):
    id: UUID
    number: str
    status: Literal["proposed", "approved", "refused"]
    reason: str
    proposed_at: datetime
    proposed_by: UUID
    decided_at: datetime | None
    decided_by: UUID | None
    decision_note: str
    total_cents: int
    posted_cents: int
    currency: str
    items: list[BillingWriteOffItemModel]

    @classmethod
    def of(cls, batch: WriteOffBatch) -> BillingWriteOffBatchModel:
        return cls(
            id=batch.id,
            number=batch.number,
            status=batch.status,
            reason=batch.reason,
            proposed_at=batch.proposed_at,
            proposed_by=batch.proposed_by,
            decided_at=batch.decided_at,
            decided_by=batch.decided_by,
            decision_note=batch.decision_note,
            total_cents=batch.total_cents,
            posted_cents=batch.posted_cents,
            currency=batch.currency,
            items=[
                BillingWriteOffItemModel(
                    id=i.id,
                    contact_id=i.contact_id,
                    claim_id=i.claim_id,
                    charge_id=i.charge_id,
                    amount_cents=i.amount_cents,
                    posted_cents=i.posted_cents,
                    message=i.message,
                )
                for i in batch.items
            ],
        )


class BillingWriteOffBatchesResponse(BaseModel):
    batches: list[BillingWriteOffBatchModel]
    total: int


class BillingPayerFormModel(BaseModel):
    payer_id: str
    form: ClaimForm
    form_label: str
    type_of_bill: str
    updated_at: datetime
    edi_payer_id: str = ""
    filing_code: str = ""

    @classmethod
    def of(cls, form: PayerForm) -> BillingPayerFormModel:
        return cls(
            payer_id=form.payer_id,
            form=form.form,
            form_label=FORM_LABEL[form.form],
            type_of_bill=form.type_of_bill,
            updated_at=form.updated_at,
            edi_payer_id=form.edi_payer_id,
            filing_code=form.filing_code,
        )


class BillingPayerFormsResponse(BaseModel):
    forms: list[BillingPayerFormModel]
    """Payers not listed take the CMS-1500."""


class BillingWorkSettingsModel(BaseModel):
    small_balance_cents: int = Field(ge=0, le=100_000)
    small_balance_days: int = Field(ge=0, le=3650)
    print_offset_x: int = Field(ge=-72, le=72)
    print_offset_y: int = Field(ge=-72, le=72)
    reminders_on: bool
    reminder_days: list[int] = Field(max_length=6)
    reminder_minimum_cents: int = Field(ge=0, le=1_000_000)

    @classmethod
    def of(cls, settings: WorkSettings) -> BillingWorkSettingsModel:
        return cls(
            small_balance_cents=settings.small_balance_cents,
            small_balance_days=settings.small_balance_days,
            print_offset_x=settings.print_offset_x,
            print_offset_y=settings.print_offset_y,
            reminders_on=settings.reminders_on,
            reminder_days=list(settings.reminder_days),
            reminder_minimum_cents=settings.reminder_minimum_cents,
        )


# ---- bodies ------------------------------------------------------------------------------


class BillingHoldBody(BaseModel):
    kind: HoldKind
    reason: str = Field(default="", max_length=500)
    until: date | None = None
    """A span-date hold's last day: released by itself on it."""


class BillingReleaseBody(BaseModel):
    reason: str = Field(default="", max_length=500)


class BillingNoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    follow_up_on: date | None = None


class BillingCommentBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class BillingAppealBody(BaseModel):
    kind: AppealKind = "appeal"
    level: int = Field(default=1, ge=1, le=5)
    reason: str = Field(min_length=1, max_length=500)
    items: list[BillingAppealItemModel] = Field(
        default_factory=list[BillingAppealItemModel], max_length=50
    )
    reference: str = Field(default="", max_length=50)
    due_on: date | None = None
    audited_on: date | None = None
    classification: str = Field(default="", max_length=60)
    dme_mac: str = Field(default="", max_length=60)
    case_id: str = Field(default="", max_length=60)


class BillingAppealMoveBody(BaseModel):
    to: AppealStatus
    outcome: str = Field(default="", max_length=500)
    recovered_cents: int = Field(default=0, ge=0, le=10_000_000_000)
    on: date | None = None


class BillingAssignBody(BaseModel):
    assigned_to: UUID | None
    """None takes the claim off its person."""


class BillingBulkBody(BaseModel):
    claim_ids: list[UUID] = Field(min_length=1, max_length=200)
    action: Literal["assign", "hold", "release", "note", "status"]
    assign_to: UUID | None = None
    hold_kind: HoldKind | None = None
    reason: str = Field(default="", max_length=500)
    until: date | None = None
    text: str = Field(default="", max_length=2000)
    follow_up_on: date | None = None
    to: ClaimStatus | None = None


class BillingChangePayerBody(BaseModel):
    policy_id: UUID
    reason: str = Field(min_length=1, max_length=500)


class BillingTransferBody(BaseModel):
    direction: TransferDirection
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    reason: str = Field(min_length=1, max_length=500)


class BillingWriteOffPickModel(BaseModel):
    contact_id: UUID
    owed_cents: int = Field(gt=0, le=10_000_000_000)
    claim_id: UUID | None = None
    charge_id: UUID | None = None


class BillingProposeWriteOffsBody(BaseModel):
    items: list[BillingWriteOffPickModel] = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)


class BillingDecideWriteOffsBody(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


class BillingPayerFormBody(BaseModel):
    form: ClaimForm
    type_of_bill: str = Field(default="", max_length=4)
    edi_payer_id: str = Field(default="", max_length=20)
    filing_code: str = Field(default="", max_length=2)


class BillingPrintBody(BaseModel):
    data_only: bool = False
    """Only the values, placed for the red pre-printed form; otherwise the whole form is
    drawn (for the record)."""
    form: ClaimForm | None = None
    """The payer's form when not given."""
    reason: str = Field(default="", max_length=500)
    """Needed to print a claim again."""


# ---- a claim -----------------------------------------------------------------------------


@router.get("/claims/{claim_id}/work", **SEE)
async def get_billing_claim_work(claim_id: UUID, client: Client) -> BillingClaimWorkResponse:
    return BillingClaimWorkResponse.of(await client.work.overview(client.tenant_id, claim_id))


@router.post("/claims/{claim_id}/holds", **CLAIMS)
async def place_billing_claim_hold(
    claim_id: UUID, body: BillingHoldBody, client: Client
) -> BillingHoldModel:
    hold = await client.work.place_hold(
        client.tenant_id,
        client.user_id,
        claim_id,
        body.kind,
        reason=body.reason,
        until=body.until,
    )
    return BillingHoldModel.of(hold)


@router.post("/claims/{claim_id}/holds/{hold_id}/release", **CLAIMS)
async def release_billing_claim_hold(
    claim_id: UUID, hold_id: UUID, body: BillingReleaseBody, client: Client
) -> BillingHoldModel:
    hold = await client.work.release_hold(
        client.tenant_id, client.user_id, hold_id, reason=body.reason
    )
    return BillingHoldModel.of(hold)


@router.post("/claims/{claim_id}/notes", **CLAIMS)
async def add_billing_claim_note(
    claim_id: UUID, body: BillingNoteBody, client: Client
) -> BillingNoteModel:
    note = await client.work.add_note(
        client.tenant_id, client.user_id, claim_id, text=body.text, follow_up_on=body.follow_up_on
    )
    return BillingNoteModel.of(note)


@router.post("/claim-notes/{note_id}/comments", **CLAIMS)
async def comment_billing_claim_note(
    note_id: UUID, body: BillingCommentBody, client: Client
) -> BillingNoteModel:
    note = await client.work.comment(client.tenant_id, client.user_id, note_id, text=body.text)
    return BillingNoteModel.of(note)


@router.post("/claim-notes/{note_id}/close", **CLAIMS)
async def close_billing_claim_note(note_id: UUID, client: Client) -> BillingNoteModel:
    return BillingNoteModel.of(
        await client.work.close_note(client.tenant_id, client.user_id, note_id)
    )


@router.post("/claims/{claim_id}/appeals", **CLAIMS)
async def open_billing_claim_appeal(
    claim_id: UUID, body: BillingAppealBody, client: Client
) -> BillingAppealModel:
    appeal = await client.work.open_appeal(
        client.tenant_id,
        client.user_id,
        claim_id,
        kind=body.kind,
        level=body.level,
        reason=body.reason,
        items=[AppealItem(i.claim_line_id, i.amount_cents, i.note) for i in body.items],
        reference=body.reference,
        due_on=body.due_on,
        audited_on=body.audited_on,
        classification=body.classification,
        dme_mac=body.dme_mac,
        case_id=body.case_id,
    )
    return BillingAppealModel.of(appeal)


@router.get("/claims/{claim_id}/details", **SEE)
async def get_billing_claim_details(claim_id: UUID, client: Client) -> BillingClaimDetailsResponse:
    """What a biller typed on the claim page, with the choices of its lists."""
    found = await client.work.details(client.tenant_id, claim_id)
    return BillingClaimDetailsResponse.of(found, kept=found.updated_by is not None)


@router.put("/claims/{claim_id}/details", **CLAIMS)
async def save_billing_claim_details(
    claim_id: UUID, body: BillingClaimDetailsModel, client: Client
) -> BillingClaimDetailsResponse:
    saved = await client.work.save_details(
        client.tenant_id,
        client.user_id,
        claim_id,
        ClaimWorkDetails(
            claim_id=claim_id,
            tenant_id=client.tenant_id,
            updated_at=datetime.now(),
            date_needed=body.date_needed,
            audit_status=body.audit_status,
            void_reason_type=body.void_reason_type,
            delay_reason=body.delay_reason,
            box_10d=body.box_10d,
            box_10=body.box_10,
            box_24ia=body.box_24ia,
            box_24jb=body.box_24jb,
            eclaims_attachment=body.eclaims_attachment,
            attachment_id=body.attachment_id,
            zero_on_void=body.zero_on_void,
            notes=body.notes,
            lop=body.lop,
        ),
    )
    return BillingClaimDetailsResponse.of(saved)


@router.post("/appeals/{appeal_id}/status", **CLAIMS)
async def move_billing_appeal(
    appeal_id: UUID, body: BillingAppealMoveBody, client: Client
) -> BillingAppealModel:
    appeal = await client.work.move_appeal(
        client.tenant_id,
        client.user_id,
        appeal_id,
        body.to,
        outcome=body.outcome,
        recovered_cents=body.recovered_cents,
        on=body.on,
    )
    return BillingAppealModel.of(appeal)


@router.put("/claims/{claim_id}/assignment", **CLAIMS)
async def assign_billing_claim(
    claim_id: UUID, body: BillingAssignBody, client: Client
) -> BillingClaimWorkResponse:
    await client.work.assign(client.tenant_id, client.user_id, claim_id, body.assigned_to)
    return BillingClaimWorkResponse.of(await client.work.overview(client.tenant_id, claim_id))


@router.post("/claims/{claim_id}/payer", **CLAIMS)
async def change_billing_claim_payer(
    claim_id: UUID, body: BillingChangePayerBody, client: Client
) -> BillingClaimResponse:
    view = await client.work.change_payer(
        client.tenant_id, client.user_id, claim_id, body.policy_id, reason=body.reason
    )
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/transfer", **PAYMENTS)
async def transfer_billing_claim_balance(
    claim_id: UUID, body: BillingTransferBody, client: Client
) -> BillingClaimResponse:
    view = await client.work.transfer(
        client.tenant_id,
        client.user_id,
        claim_id,
        body.direction,
        body.amount_cents,
        reason=body.reason,
    )
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/prints", **CLAIMS)
async def print_billing_claim(
    claim_id: UUID, body: BillingPrintBody, client: Client
) -> BillingClaimPrintModel:
    printed = await client.work.print_claim(
        client.tenant_id,
        client.user_id,
        claim_id,
        data_only=body.data_only,
        form=body.form,
        reason=body.reason,
    )
    return BillingClaimPrintModel.of(printed)


@router.get("/claims/{claim_id}/prints", **SEE)
async def list_billing_claim_prints(claim_id: UUID, client: Client) -> list[BillingClaimPrintModel]:
    return [
        BillingClaimPrintModel.of(p) for p in await client.work.prints(client.tenant_id, claim_id)
    ]


# ---- the work list -----------------------------------------------------------------------


@router.get("/work-list", **SEE)
async def list_billing_work(
    client: Client,
    bucket: Bucket | None = None,
    assigned_to: UUID | None = None,
    unassigned: bool = False,
    payer_id: Annotated[str | None, Query(max_length=40)] = None,
    contact_id: UUID | None = None,
    older_than_days: Annotated[int, Query(ge=0, le=3650)] = 0,
    lop: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingWorkListResponse:
    rows, total = await client.work.work_list(
        client.tenant_id,
        WorkFilter(
            bucket=bucket,
            assigned_to=assigned_to,
            unassigned=unassigned,
            payer_id=payer_id or None,
            contact_id=contact_id,
            older_than_days=older_than_days,
            lop=lop,
        ),
        limit=limit,
        offset=offset,
    )
    return BillingWorkListResponse(claims=[BillingWorkRowModel.of(r) for r in rows], total=total)


@router.get("/work-list/buckets", **SEE)
async def list_billing_work_buckets(
    client: Client, assigned_to: UUID | None = None
) -> BillingBucketsResponse:
    found = await client.work.buckets(client.tenant_id, assigned_to=assigned_to)
    return BillingBucketsResponse(buckets=[BillingBucketModel.of(b) for b in found])


@router.post("/work-list/bulk", **CLAIMS)
async def bulk_billing_claims(body: BillingBulkBody, client: Client) -> BillingBulkResponse:
    results = await client.work.bulk(
        client.tenant_id,
        client.user_id,
        body.claim_ids,
        body.action,
        assign_to=body.assign_to,
        hold_kind=body.hold_kind,
        reason=body.reason,
        until=body.until,
        text=body.text,
        follow_up_on=body.follow_up_on,
        to=body.to,
    )
    done = sum(1 for r in results if r.done)
    return BillingBulkResponse(
        results=[BillingBulkResultModel.of(r) for r in results],
        done=done,
        failed=len(results) - done,
    )


# ---- write-offs --------------------------------------------------------------------------


@router.get("/write-offs/candidates", **SEE)
async def list_billing_write_off_candidates(
    client: Client,
    max_cents: Annotated[int | None, Query(ge=0, le=100_000)] = None,
    older_than_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
) -> BillingWriteOffCandidatesResponse:
    settings = await client.work.settings(client.tenant_id)
    found = await client.work.write_off_candidates(
        client.tenant_id, max_cents=max_cents, older_than_days=older_than_days
    )
    return BillingWriteOffCandidatesResponse(
        candidates=[BillingWriteOffCandidateModel.of(c) for c in found],
        max_cents=settings.small_balance_cents if max_cents is None else max_cents,
        older_than_days=(
            settings.small_balance_days if older_than_days is None else older_than_days
        ),
    )


@router.get("/write-offs", **SEE)
async def list_billing_write_off_batches(
    client: Client,
    status: Literal["proposed", "approved", "refused"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingWriteOffBatchesResponse:
    found, total = await client.work.batches(
        client.tenant_id, status=status, limit=limit, offset=offset
    )
    return BillingWriteOffBatchesResponse(
        batches=[BillingWriteOffBatchModel.of(b) for b in found], total=total
    )


@router.get("/write-offs/{batch_id}", **SEE)
async def get_billing_write_off_batch(batch_id: UUID, client: Client) -> BillingWriteOffBatchModel:
    return BillingWriteOffBatchModel.of(await client.work.batch(client.tenant_id, batch_id))


@router.post("/write-offs", **PAYMENTS)
async def propose_billing_write_offs(
    body: BillingProposeWriteOffsBody, client: Client
) -> BillingWriteOffBatchModel:
    batch = await client.work.propose_write_offs(
        client.tenant_id,
        client.user_id,
        items=[
            WriteOffCandidate(
                contact_id=i.contact_id,
                owed_cents=i.owed_cents,
                age_days=0,
                claim_id=i.claim_id,
                charge_id=i.charge_id,
            )
            for i in body.items
        ],
        reason=body.reason,
    )
    return BillingWriteOffBatchModel.of(batch)


@router.post("/write-offs/{batch_id}/decision", **APPROVE_WRITE_OFFS)
async def decide_billing_write_offs(
    batch_id: UUID, body: BillingDecideWriteOffsBody, client: Client
) -> BillingWriteOffBatchModel:
    batch = await client.work.decide_write_offs(
        client.tenant_id, client.user_id, batch_id, approve=body.approve, note=body.note
    )
    return BillingWriteOffBatchModel.of(batch)


# ---- settings ----------------------------------------------------------------------------


@router.get("/payer-forms", **SEE)
async def list_billing_payer_forms(client: Client) -> BillingPayerFormsResponse:
    found = await client.work.payer_forms(client.tenant_id)
    return BillingPayerFormsResponse(forms=[BillingPayerFormModel.of(f) for f in found])


@router.put("/payer-forms/{payer_id}", **SETTINGS)
async def save_billing_payer_form(
    payer_id: str, body: BillingPayerFormBody, client: Client
) -> BillingPayerFormModel:
    saved = await client.work.save_payer_form(
        client.tenant_id,
        client.user_id,
        payer_id,
        form=body.form,
        type_of_bill=body.type_of_bill,
        edi_payer_id=body.edi_payer_id,
        filing_code=body.filing_code,
    )
    return BillingPayerFormModel.of(saved)


@router.post("/payer-forms/{payer_id}/remove", **SETTINGS)
async def remove_billing_payer_form(payer_id: str, client: Client) -> BillingPayerFormsResponse:
    await client.work.remove_payer_form(client.tenant_id, payer_id)
    found = await client.work.payer_forms(client.tenant_id)
    return BillingPayerFormsResponse(forms=[BillingPayerFormModel.of(f) for f in found])


@router.get("/work-settings", **SEE)
async def get_billing_work_settings(client: Client) -> BillingWorkSettingsModel:
    return BillingWorkSettingsModel.of(await client.work.settings(client.tenant_id))


@router.put("/work-settings", **SETTINGS)
async def save_billing_work_settings(
    body: BillingWorkSettingsModel, client: Client
) -> BillingWorkSettingsModel:
    saved = await client.work.save_settings(
        client.tenant_id,
        client.user_id,
        small_balance_cents=body.small_balance_cents,
        small_balance_days=body.small_balance_days,
        print_offset_x=body.print_offset_x,
        print_offset_y=body.print_offset_y,
        reminders_on=body.reminders_on,
        reminder_days=body.reminder_days,
        reminder_minimum_cents=body.reminder_minimum_cents,
    )
    return BillingWorkSettingsModel.of(saved)

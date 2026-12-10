"""Billing extras over HTTP: fees and their settings, code lists, EOBs read from documents,
receipt files, a claim's clinical answers and the billing summary.

Looking needs `billing.see`. Fee settings and code lists need `billing.settings.change`;
adding a penalty, EOB work and receipt files need `billing.payments.post`; waiving a fee
needs `billing.writeoffs.approve`; a claim's clinical answers need
`billing.claims.change`. Files travel in base64 inside JSON. Reading an EOB only proposes
a draft: a person checks it and posts it. Every route names the organization in the path,
and a record of another organization is answered as not found.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import (
    APPROVE_WRITE_OFFS,
    CLAIMS,
    PAYMENTS,
    SEE,
    SETTINGS,
)
from connect.modules.billing.application.extras import CodeLoad, EobView
from connect.modules.billing.application.remittance import RemittanceView
from connect.modules.billing.domain.extras import (
    CODE_KIND_LABEL,
    FEE_KIND_LABEL,
    GROUP_CODES,
    PAPERWORK_SENT,
    PAPERWORK_TYPES,
    AdjustmentCode,
    BillingSummary,
    CancellationFee,
    ClinicalFields,
    CodeSetup,
    EobAdjustment,
    EobDraft,
    EobFile,
    EobLine,
    Fee,
    FeeRules,
    Paperwork,
    ReceiptFile,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-extras"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
FileType = Literal["application/pdf", "image/tiff", "image/png", "image/jpeg"]
Reason = Annotated[str, Field(min_length=1, max_length=500)]


def _bytes(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("the file did not arrive whole") from error


class BillingReasonBody(BaseModel):
    reason: Reason


# ---- fees ----------------------------------------------------------------------------------


class BillingCancellationFeeModel(BaseModel):
    order_type: str = Field(min_length=1, max_length=60)
    code: str = Field(min_length=1, max_length=12)
    amount_cents: int = Field(ge=1, le=1_000_000_000)


class BillingFeeRulesModel(BaseModel):
    cancellation: list[BillingCancellationFeeModel] = Field(default_factory=list, max_length=100)
    late_enabled: bool = False
    late_basis: Literal["flat", "percent"] = "flat"
    late_amount_cents: int = Field(default=0, ge=0, le=1_000_000_000)
    late_percent: int = Field(default=0, ge=0, le=10_000)
    """Hundredths of a percent (150 is 1.5%)."""
    late_after_days: int = Field(default=30, ge=0, le=365)
    late_min_balance_cents: int = Field(default=100, ge=0, le=1_000_000_000)
    late_repeat_days: int = Field(default=0, ge=0, le=365)
    late_max_count: int = Field(default=1, ge=1, le=24)
    late_code: str = Field(default="LATEFEE", min_length=1, max_length=12)
    penalty_code: str = Field(default="PENALTY", min_length=1, max_length=12)
    updated_at: datetime | None = None

    @classmethod
    def of(cls, rules: FeeRules) -> BillingFeeRulesModel:
        return cls(
            cancellation=[
                BillingCancellationFeeModel(
                    order_type=f.order_type, code=f.code, amount_cents=f.amount_cents
                )
                for f in rules.cancellation
            ],
            late_enabled=rules.late_enabled,
            late_basis=rules.late_basis,
            late_amount_cents=rules.late_amount_cents,
            late_percent=rules.late_percent,
            late_after_days=rules.late_after_days,
            late_min_balance_cents=rules.late_min_balance_cents,
            late_repeat_days=rules.late_repeat_days,
            late_max_count=rules.late_max_count,
            late_code=rules.late_code,
            penalty_code=rules.penalty_code,
            updated_at=rules.updated_at,
        )


class BillingFeeModel(BaseModel):
    id: UUID
    contact_id: UUID
    kind: str
    kind_label: str
    charge_id: UUID
    order_id: UUID
    invoice_id: UUID | None
    code: str
    amount_cents: int
    reason: str
    status: str
    created_at: datetime
    by_user: UUID | None
    by_module: str
    waived_at: datetime | None
    waived_by: UUID | None
    waive_reason: str

    @classmethod
    def of(cls, fee: Fee) -> BillingFeeModel:
        return cls(
            id=fee.id,
            contact_id=fee.contact_id,
            kind=fee.kind,
            kind_label=FEE_KIND_LABEL.get(fee.kind, fee.kind),
            charge_id=fee.charge_id,
            order_id=fee.order_id,
            invoice_id=fee.invoice_id,
            code=fee.code,
            amount_cents=fee.amount_cents,
            reason=fee.reason,
            status=fee.status,
            created_at=fee.created_at,
            by_user=fee.by_user,
            by_module=fee.by_module,
            waived_at=fee.waived_at,
            waived_by=fee.waived_by,
            waive_reason=fee.waive_reason,
        )


class BillingFeesResponse(BaseModel):
    fees: list[BillingFeeModel]
    total: int


class BillingPenaltyBody(BaseModel):
    contact_id: UUID
    order_id: UUID
    basis: Literal["flat", "percent"] = "flat"
    amount_cents: int = Field(default=0, ge=0, le=1_000_000_000)
    percent: int = Field(default=0, ge=0, le=10_000)
    reason: Reason


@router.get("/fee-rules", **SEE)
async def get_billing_fee_rules(client: Client) -> BillingFeeRulesModel:
    return BillingFeeRulesModel.of(await client.extras.fee_rules(client.tenant_id))


@router.put("/fee-rules", **SETTINGS)
async def save_billing_fee_rules(
    body: BillingFeeRulesModel, client: Client
) -> BillingFeeRulesModel:
    """Cancellation fees per order type and the late fee. Everything is off until set."""
    saved = await client.extras.save_fee_rules(
        client.tenant_id,
        client.user_id,
        FeeRules(
            tenant_id=client.tenant_id,
            cancellation=tuple(
                CancellationFee(f.order_type, f.code, f.amount_cents) for f in body.cancellation
            ),
            late_enabled=body.late_enabled,
            late_basis=body.late_basis,
            late_amount_cents=body.late_amount_cents,
            late_percent=body.late_percent,
            late_after_days=body.late_after_days,
            late_min_balance_cents=body.late_min_balance_cents,
            late_repeat_days=body.late_repeat_days,
            late_max_count=body.late_max_count,
            late_code=body.late_code,
            penalty_code=body.penalty_code,
        ),
    )
    return BillingFeeRulesModel.of(saved)


@router.get("/fees", **SEE)
async def list_billing_fees(
    client: Client,
    contact_id: UUID | None = None,
    kind: Literal["cancellation", "late", "penalty"] | None = None,
    status: Literal["active", "waived"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingFeesResponse:
    found, total = await client.extras.fees(
        client.tenant_id,
        contact_id=contact_id,
        kind=kind,
        status=status,
        limit=limit,
        offset=offset,
    )
    return BillingFeesResponse(fees=[BillingFeeModel.of(f) for f in found], total=total)


@router.post("/fees/penalties", **PAYMENTS)
async def add_billing_penalty(body: BillingPenaltyBody, client: Client) -> BillingFeeModel:
    """A penalty on an order: flat, or a percent of what the patient still owes on it."""
    fee = await client.extras.add_penalty(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        order_id=body.order_id,
        basis=body.basis,
        amount_cents=body.amount_cents,
        percent=body.percent,
        reason=body.reason,
    )
    return BillingFeeModel.of(fee)


@router.post("/fees/{fee_id}/waive", **APPROVE_WRITE_OFFS)
async def waive_billing_fee(
    fee_id: UUID, body: BillingReasonBody, client: Client
) -> BillingFeeModel:
    """The fee's charge is voided, while nothing was paid on it. Who and why are kept."""
    return BillingFeeModel.of(
        await client.extras.waive(client.tenant_id, client.user_id, fee_id, body.reason)
    )


# ---- code lists ----------------------------------------------------------------------------


class BillingCodeSetupModel(BaseModel):
    """How a posting code posts (the old Transaction Code Setup)."""

    group_code: str = Field(default="", max_length=2)
    """The claim adjustment group: CO, PR, OA, PI, CR, or empty."""
    payment_type: str = Field(default="", max_length=20)
    """A code of billing's `payment_type` list, or empty."""
    allowed_cas: list[str] = Field(default_factory=list[str], max_length=50)
    """The adjustment reason codes (CARC) this code may carry."""
    default_reason: bool = False

    def setup(self) -> CodeSetup:
        return CodeSetup(
            self.group_code, self.payment_type, tuple(self.allowed_cas), self.default_reason
        )


class BillingAdjustmentCodeModel(BaseModel):
    kind: str
    code: str
    description: str
    starts_on: date | None
    ends_on: date | None
    active: bool
    updated_at: datetime | None
    setup: BillingCodeSetupModel = Field(default_factory=BillingCodeSetupModel)

    @classmethod
    def of(cls, code: AdjustmentCode) -> BillingAdjustmentCodeModel:
        setup = code.setup or CodeSetup()
        return cls(
            kind=code.kind,
            code=code.code,
            description=code.description,
            starts_on=code.starts_on,
            ends_on=code.ends_on,
            active=code.active,
            updated_at=code.updated_at,
            setup=BillingCodeSetupModel(
                group_code=setup.group_code,
                payment_type=setup.payment_type,
                allowed_cas=list(setup.allowed_cas),
                default_reason=setup.default_reason,
            ),
        )


class BillingAdjustmentCodesResponse(BaseModel):
    codes: list[BillingAdjustmentCodeModel]
    total: int


class BillingCodeListKindModel(BaseModel):
    kind: str
    label: str


class BillingCodeListsResponse(BaseModel):
    kinds: list[BillingCodeListKindModel]
    groups: dict[str, str]
    """The claim adjustment group codes, fixed by the standard."""


class BillingCodeLoadBody(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    """The code list as CSV (or tab separated) with a header row."""


class BillingCodeLoadResponse(BaseModel):
    added: int
    changed: int
    problems: list[str]

    @classmethod
    def of(cls, load: CodeLoad) -> BillingCodeLoadResponse:
        return cls(added=load.added, changed=load.changed, problems=list(load.problems))


class BillingAdjustmentCodeBody(BaseModel):
    description: str = Field(min_length=1, max_length=1000)
    active: bool = True
    setup: BillingCodeSetupModel | None = None
    """How the code posts. Left out: the kept setup stays as it is."""


class BillingCodeWordsResponse(BaseModel):
    words: dict[str, str]


CodeKindName = Literal["carc", "rarc", "posting"]


@router.get("/code-lists", **SEE)
async def list_billing_code_lists(client: Client) -> BillingCodeListsResponse:
    return BillingCodeListsResponse(
        kinds=[BillingCodeListKindModel(kind=k, label=v) for k, v in CODE_KIND_LABEL.items()],
        groups=dict(GROUP_CODES),
    )


@router.get("/code-lists/{kind}", **SEE)
async def list_billing_adjustment_codes(
    kind: CodeKindName,
    client: Client,
    q: Annotated[str, Query(max_length=60)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingAdjustmentCodesResponse:
    found, total = await client.extras.codes(
        client.tenant_id, kind, text=q, limit=limit, offset=offset
    )
    return BillingAdjustmentCodesResponse(
        codes=[BillingAdjustmentCodeModel.of(c) for c in found], total=total
    )


@router.post("/code-lists/{kind}/load", **SETTINGS)
async def load_billing_adjustment_codes(
    kind: CodeKindName, body: BillingCodeLoadBody, client: Client
) -> BillingCodeLoadResponse:
    """A code list from the public lists, checked whole first: nothing is loaded while any
    row has a problem."""
    return BillingCodeLoadResponse.of(
        await client.extras.load_codes(client.tenant_id, client.user_id, kind, body.text)
    )


@router.put("/code-lists/{kind}/{code}", **SETTINGS)
async def save_billing_adjustment_code(
    kind: CodeKindName, code: str, body: BillingAdjustmentCodeBody, client: Client
) -> BillingAdjustmentCodeModel:
    """One code by hand (most often a posting code). A code is switched off, never
    deleted."""
    saved = await client.extras.save_code(
        client.tenant_id,
        client.user_id,
        kind,
        code,
        body.description,
        active=body.active,
        setup=body.setup.setup() if body.setup is not None else None,
    )
    return BillingAdjustmentCodeModel.of(saved)


@router.get("/code-words", **SEE)
async def describe_billing_codes(
    client: Client, codes: Annotated[list[str], Query(max_length=200)]
) -> BillingCodeWordsResponse:
    """Plain words for adjustment codes as a remittance shows them ("CO-45", "N130")."""
    return BillingCodeWordsResponse(words=await client.extras.describe(client.tenant_id, codes))


# ---- EOBs ----------------------------------------------------------------------------------


class BillingEobAdjustmentModel(BaseModel):
    group: str = Field(min_length=2, max_length=2)
    reason: str = Field(min_length=1, max_length=5)
    amount_cents: int = Field(ge=-1_000_000_000, le=1_000_000_000)


class BillingEobLineModel(BaseModel):
    claim_number: str = Field(default="", max_length=40)
    code: str = Field(default="", max_length=10)
    service_from: date | None = None
    billed_cents: int = Field(default=0, ge=0, le=1_000_000_000)
    paid_cents: int = Field(default=0, ge=0, le=1_000_000_000)
    adjustments: list[BillingEobAdjustmentModel] = Field(default_factory=list, max_length=20)
    claim_line_id: UUID | None = None

    @classmethod
    def of(cls, line: EobLine) -> BillingEobLineModel:
        return cls(
            claim_number=line.claim_number,
            code=line.code,
            service_from=line.service_from,
            billed_cents=line.billed_cents,
            paid_cents=line.paid_cents,
            adjustments=[
                BillingEobAdjustmentModel(
                    group=a.group, reason=a.reason, amount_cents=a.amount_cents
                )
                for a in line.adjustments
            ],
            claim_line_id=line.claim_line_id,
        )


class BillingEobFoundModel(BaseModel):
    field: str
    words: str
    page: int


class BillingEobDraftModel(BaseModel):
    payer_name: str = Field(default="", max_length=200)
    payer_id: str = Field(default="", max_length=40)
    reference: str = Field(default="", max_length=60)
    paid_on: date | None = None
    total_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    lines: list[BillingEobLineModel] = Field(default_factory=list, max_length=200)
    found: list[BillingEobFoundModel] = Field(default_factory=list)
    """What the reader found and where (read only)."""

    @classmethod
    def of(cls, draft: EobDraft) -> BillingEobDraftModel:
        return cls(
            payer_name=draft.payer_name,
            payer_id=draft.payer_id,
            reference=draft.reference,
            paid_on=draft.paid_on,
            total_cents=draft.total_cents,
            lines=[BillingEobLineModel.of(line) for line in draft.lines],
            found=[BillingEobFoundModel(field=f, words=w, page=p) for f, w, p in draft.found],
        )

    def draft(self) -> EobDraft:
        return EobDraft(
            payer_name=self.payer_name,
            payer_id=self.payer_id,
            reference=self.reference,
            paid_on=self.paid_on,
            total_cents=self.total_cents,
            lines=tuple(
                EobLine(
                    claim_number=line.claim_number,
                    code=line.code,
                    service_from=line.service_from,
                    billed_cents=line.billed_cents,
                    paid_cents=line.paid_cents,
                    adjustments=tuple(
                        EobAdjustment(a.group, a.reason, a.amount_cents) for a in line.adjustments
                    ),
                    claim_line_id=line.claim_line_id,
                )
                for line in self.lines
            ),
        )


class BillingEobFileModel(BaseModel):
    id: UUID
    name: str
    content_type: str
    size: int
    page_count: int
    status: str
    created_at: datetime
    by_user: UUID | None
    read_at: datetime | None
    remittance_id: UUID | None
    posted_at: datetime | None
    posted_by: UUID | None
    reason: str

    @classmethod
    def of(cls, file: EobFile) -> BillingEobFileModel:
        return cls(
            id=file.id,
            name=file.name,
            content_type=file.content_type,
            size=file.size,
            page_count=file.page_count,
            status=file.status,
            created_at=file.created_at,
            by_user=file.by_user,
            read_at=file.read_at,
            remittance_id=file.remittance_id,
            posted_at=file.posted_at,
            posted_by=file.posted_by,
            reason=file.reason,
        )


class BillingEobFilesResponse(BaseModel):
    files: list[BillingEobFileModel]
    total: int


class BillingEobDetail(BaseModel):
    file: BillingEobFileModel
    draft: BillingEobDraftModel | None
    problems: list[str]
    """What stops posting, in plain English (empty: ready)."""

    @classmethod
    def of(cls, view: EobView) -> BillingEobDetail:
        return cls(
            file=BillingEobFileModel.of(view.file),
            draft=BillingEobDraftModel.of(view.file.draft) if view.file.draft else None,
            problems=list(view.problems),
        )


class BillingFileUploadBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    content_type: FileType
    data_base64: str = Field(min_length=1, max_length=21_000_000)


class BillingFileContentResponse(BaseModel):
    name: str
    content_type: str
    data_base64: str


class BillingEobPostedResponse(BaseModel):
    remittance_id: UUID
    status: str
    total_cents: int


@router.get("/eob-files", **SEE)
async def list_billing_eob_files(
    client: Client,
    status: Literal["uploaded", "read", "posted", "set_aside"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingEobFilesResponse:
    found, total = await client.extras.eobs(
        client.tenant_id, status=status, limit=limit, offset=offset
    )
    return BillingEobFilesResponse(files=[BillingEobFileModel.of(f) for f in found], total=total)


@router.post("/eob-files", **PAYMENTS)
async def upload_billing_eob_file(body: BillingFileUploadBody, client: Client) -> BillingEobDetail:
    """An EOB document (a PDF or scan), kept sealed and waiting for a person to read it."""
    view = await client.extras.upload_eob(
        client.tenant_id,
        client.user_id,
        name=body.name,
        content_type=body.content_type,
        data=_bytes(body.data_base64),
    )
    return BillingEobDetail.of(view)


@router.get("/eob-files/{file_id}", **SEE)
async def get_billing_eob_file(file_id: UUID, client: Client) -> BillingEobDetail:
    return BillingEobDetail.of(await client.extras.eob(client.tenant_id, file_id))


@router.get("/eob-files/{file_id}/content", **SEE)
async def get_billing_eob_file_content(file_id: UUID, client: Client) -> BillingFileContentResponse:
    file, data = await client.extras.eob_content(client.tenant_id, file_id)
    return BillingFileContentResponse(
        name=file.name,
        content_type=file.content_type,
        data_base64=base64.b64encode(data).decode("ascii"),
    )


@router.post("/eob-files/{file_id}/read", **PAYMENTS)
async def read_billing_eob_file(file_id: UUID, client: Client) -> BillingEobDetail:
    """Reads the EOB into a draft and matches each line to a claim line where it plainly
    fits. Nothing is posted."""
    return BillingEobDetail.of(
        await client.extras.read_eob(client.tenant_id, client.user_id, file_id)
    )


@router.put("/eob-files/{file_id}/draft", **PAYMENTS)
async def save_billing_eob_draft(
    file_id: UUID, body: BillingEobDraftModel, client: Client
) -> BillingEobDetail:
    return BillingEobDetail.of(
        await client.extras.save_eob_draft(client.tenant_id, client.user_id, file_id, body.draft())
    )


@router.post("/eob-files/{file_id}/post", **PAYMENTS)
async def post_billing_eob_file(file_id: UUID, client: Client) -> BillingEobPostedResponse:
    """The person confirms the checked draft: it is posted as a payment typed from paper,
    and the EOB file is kept on the remittance."""
    view: RemittanceView = await client.extras.post_eob(client.tenant_id, client.user_id, file_id)
    return BillingEobPostedResponse(
        remittance_id=view.remittance.id,
        status=view.remittance.status,
        total_cents=view.remittance.total_cents,
    )


@router.post("/eob-files/{file_id}/set-aside", **PAYMENTS)
async def set_billing_eob_file_aside(
    file_id: UUID, body: BillingReasonBody, client: Client
) -> BillingEobDetail:
    return BillingEobDetail.of(
        await client.extras.set_eob_aside(client.tenant_id, client.user_id, file_id, body.reason)
    )


# ---- receipt files -------------------------------------------------------------------------

RecordName = Literal["remittance", "payment", "deposit"]


class BillingReceiptFileModel(BaseModel):
    id: UUID
    record_kind: str
    record_id: UUID
    name: str
    content_type: str
    size: int
    at: datetime
    by_user: UUID | None
    removed_at: datetime | None
    removed_by: UUID | None
    remove_reason: str

    @classmethod
    def of(cls, file: ReceiptFile) -> BillingReceiptFileModel:
        return cls(
            id=file.id,
            record_kind=file.record_kind,
            record_id=file.record_id,
            name=file.name,
            content_type=file.content_type,
            size=file.size,
            at=file.at,
            by_user=file.by_user,
            removed_at=file.removed_at,
            removed_by=file.removed_by,
            remove_reason=file.remove_reason,
        )


class BillingReceiptFilesResponse(BaseModel):
    files: list[BillingReceiptFileModel]


@router.get("/receipts/{record_kind}/{record_id}/files", **SEE)
async def list_billing_receipt_files(
    record_kind: RecordName, record_id: UUID, client: Client
) -> BillingReceiptFilesResponse:
    found = await client.extras.receipts(client.tenant_id, record_kind, record_id)
    return BillingReceiptFilesResponse(files=[BillingReceiptFileModel.of(f) for f in found])


@router.post("/receipts/{record_kind}/{record_id}/files", **PAYMENTS)
async def add_billing_receipt_file(
    record_kind: RecordName, record_id: UUID, body: BillingFileUploadBody, client: Client
) -> BillingReceiptFileModel:
    """A check image or EOB page kept on a remittance, payment or deposit, sealed."""
    file = await client.extras.add_receipt(
        client.tenant_id,
        client.user_id,
        record_kind,
        record_id,
        name=body.name,
        content_type=body.content_type,
        data=_bytes(body.data_base64),
    )
    return BillingReceiptFileModel.of(file)


@router.get("/receipt-files/{file_id}/content", **SEE)
async def get_billing_receipt_file_content(
    file_id: UUID, client: Client
) -> BillingFileContentResponse:
    file, data = await client.extras.receipt_content(client.tenant_id, file_id)
    return BillingFileContentResponse(
        name=file.name,
        content_type=file.content_type,
        data_base64=base64.b64encode(data).decode("ascii"),
    )


@router.post("/receipt-files/{file_id}/remove", **PAYMENTS)
async def remove_billing_receipt_file(
    file_id: UUID, body: BillingReasonBody, client: Client
) -> BillingReceiptFileModel:
    """Taken off its record; who removed it and why are kept."""
    return BillingReceiptFileModel.of(
        await client.extras.remove_receipt(client.tenant_id, client.user_id, file_id, body.reason)
    )


# ---- a claim's clinical answers ------------------------------------------------------------


class BillingPaperworkModel(BaseModel):
    report_type: str = Field(min_length=2, max_length=2)
    sent_by: str = Field(min_length=2, max_length=2)
    control: str = Field(default="", max_length=50)
    description: str = Field(default="", max_length=200)


class BillingClinicalModel(BaseModel):
    onset_date: date | None = None
    initial_treatment_date: date | None = None
    last_seen_date: date | None = None
    height_inches: int | None = Field(default=None, ge=1, le=120)
    weight_pounds: int | None = Field(default=None, ge=1, le=1500)
    cmn_type: Literal["", "initial", "revised", "renewal"] = ""
    cmn_initial_date: date | None = None
    cmn_revised_date: date | None = None
    cmn_recert_date: date | None = None
    cmn_length_months: int | None = Field(default=None, ge=1, le=99)
    paperwork: list[BillingPaperworkModel] = Field(default_factory=list, max_length=10)
    verification_reference: str = Field(default="", max_length=60)
    verified_on: date | None = None
    sales_rep: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, fields: ClinicalFields) -> BillingClinicalModel:
        return cls(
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
            paperwork=[
                BillingPaperworkModel(
                    report_type=p.report_type,
                    sent_by=p.sent_by,
                    control=p.control,
                    description=p.description,
                )
                for p in fields.paperwork
            ],
            verification_reference=fields.verification_reference,
            verified_on=fields.verified_on,
            sales_rep=fields.sales_rep,
            note=fields.note,
            updated_at=fields.updated_at,
            updated_by=fields.updated_by,
        )


class BillingClinicalChoicesResponse(BaseModel):
    paperwork_types: dict[str, str]
    paperwork_sent: dict[str, str]


@router.get("/clinical-choices", **SEE)
async def get_billing_clinical_choices(client: Client) -> BillingClinicalChoicesResponse:
    return BillingClinicalChoicesResponse(
        paperwork_types=dict(PAPERWORK_TYPES), paperwork_sent=dict(PAPERWORK_SENT)
    )


@router.get("/claims/{claim_id}/clinical", **SEE)
async def get_billing_claim_clinical(claim_id: UUID, client: Client) -> BillingClinicalModel:
    return BillingClinicalModel.of(await client.extras.clinical(client.tenant_id, claim_id))


@router.put("/claims/{claim_id}/clinical", **CLAIMS)
async def save_billing_claim_clinical(
    claim_id: UUID, body: BillingClinicalModel, client: Client
) -> BillingClinicalModel:
    """The onset and last-seen dates and the paperwork go out on the 837; the rest is kept
    for the people working the claim."""
    saved = await client.extras.save_clinical(
        client.tenant_id,
        client.user_id,
        ClinicalFields(
            tenant_id=client.tenant_id,
            claim_id=claim_id,
            onset_date=body.onset_date,
            initial_treatment_date=body.initial_treatment_date,
            last_seen_date=body.last_seen_date,
            height_inches=body.height_inches,
            weight_pounds=body.weight_pounds,
            cmn_type=body.cmn_type,
            cmn_initial_date=body.cmn_initial_date,
            cmn_revised_date=body.cmn_revised_date,
            cmn_recert_date=body.cmn_recert_date,
            cmn_length_months=body.cmn_length_months,
            paperwork=tuple(
                Paperwork(p.report_type, p.sent_by, p.control, p.description)
                for p in body.paperwork
            ),
            verification_reference=body.verification_reference,
            verified_on=body.verified_on,
            sales_rep=body.sales_rep,
            note=body.note,
        ),
    )
    return BillingClinicalModel.of(saved)


# ---- the summary ---------------------------------------------------------------------------


class BillingSummaryBucketModel(BaseModel):
    key: str
    label: str
    group: str
    count: int
    amount_cents: int
    link: str


class BillingSummaryResponse(BaseModel):
    as_of: datetime
    buckets: list[BillingSummaryBucketModel]

    @classmethod
    def of(cls, summary: BillingSummary) -> BillingSummaryResponse:
        return cls(
            as_of=summary.as_of,
            buckets=[
                BillingSummaryBucketModel(
                    key=b.key,
                    label=b.label,
                    group=b.group,
                    count=b.count,
                    amount_cents=b.amount_cents,
                    link=b.link,
                )
                for b in summary.buckets
            ],
        )


@router.get("/summary", **SEE)
async def get_billing_summary(client: Client) -> BillingSummaryResponse:
    """Counts and amounts per bucket: claims by status, charges not yet billed, payments
    waiting, patients owing."""
    return BillingSummaryResponse.of(await client.extras.summary(client.tenant_id))

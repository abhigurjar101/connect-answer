"""Claim files, the clearinghouse setup, payers' status answers, billing options, the
missing-setup check and reopening a closed deposit.

A file's content is given only to a person who may see billing, and never logged."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import (
    ENROLLMENT_APPLY,
    ENROLLMENT_SEE,
    PAYMENTS,
    SEE,
    SETTINGS,
    SUBMIT,
)
from connect.modules.billing.api.remittance_routes import (
    BillingDepositResponse,
)
from connect.modules.billing.application.edi import ClaimFileResult, SetupView
from connect.modules.billing.application.enrollment import EnrollmentStep
from connect.modules.billing.domain.edi import (
    BillingOptions,
    ClaimStatusRecord,
    ClearinghouseChoice,
    ClearinghouseSetup,
    DepositReopening,
    EdiFileRecord,
    SetupCheck,
)
from connect.modules.billing.domain.forms import FILING_CODES
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-edi"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class BillingHouseOptionModel(BaseModel):
    choice: str
    label: str
    connected: bool


class BillingClearinghouseModel(BaseModel):
    clearinghouse: ClearinghouseChoice = ""
    submitter_id: str = Field(default="", max_length=15)
    submitter_name: str = Field(default="", max_length=60)
    contact_name: str = Field(default="", max_length=60)
    contact_phone: str = Field(default="", max_length=20)
    receiver_id: str = Field(default="", max_length=15)
    receiver_name: str = Field(default="", max_length=60)
    usage: Literal["test", "production"] = "production"
    status_requests: bool = False
    status_after_days: int = Field(default=21, ge=1, le=365)
    validate_before_sending: bool = False


class BillingClearinghouseResponse(BaseModel):
    setup: BillingClearinghouseModel
    options: list[BillingHouseOptionModel]
    in_use: str
    connected: bool
    files_possible: bool
    filing_codes: dict[str, str]
    updated_at: datetime | None

    @classmethod
    def of(cls, view: SetupView) -> BillingClearinghouseResponse:
        s = view.setup
        return cls(
            setup=BillingClearinghouseModel(
                clearinghouse=s.clearinghouse,
                submitter_id=s.submitter_id,
                submitter_name=s.submitter_name,
                contact_name=s.contact_name,
                contact_phone=s.contact_phone,
                receiver_id=s.receiver_id,
                receiver_name=s.receiver_name,
                usage=s.usage,
                status_requests=s.status_requests,
                status_after_days=s.status_after_days,
                validate_before_sending=s.validate_before_sending,
            ),
            options=[
                BillingHouseOptionModel(choice=o.choice, label=o.label, connected=o.connected)
                for o in view.options
            ],
            in_use=view.in_use,
            connected=view.connected,
            files_possible=view.files_possible,
            filing_codes=dict(FILING_CODES),
            updated_at=s.updated_at if s.updated_by is not None else None,
        )


class BillingOptionsModel(BaseModel):
    deposit_reopen: bool = False
    release_clean_claims: bool = False
    default_modifier: str = Field(default="", max_length=2)
    """The modifier an item with none is priced with (for example NU), or empty."""

    @classmethod
    def of(cls, options: BillingOptions) -> BillingOptionsModel:
        return cls(
            deposit_reopen=options.deposit_reopen,
            release_clean_claims=options.release_clean_claims,
            default_modifier=options.default_modifier,
        )


class BillingSetupCheckModel(BaseModel):
    key: str
    label: str
    where: str

    @classmethod
    def of(cls, check: SetupCheck) -> BillingSetupCheckModel:
        return cls(key=check.key, label=check.label, where=check.where)


class BillingSetupCheckResponse(BaseModel):
    missing: list[BillingSetupCheckModel]


class BillingEdiFileModel(BaseModel):
    id: UUID
    direction: str
    kind: str
    name: str
    status: str
    size: int
    clearinghouse: str
    batch_id: UUID | None
    claim_ids: list[UUID]
    control_number: str
    summary: str
    created_at: datetime
    processed_at: datetime | None
    uploaded_at: datetime | None

    @classmethod
    def of(cls, record: EdiFileRecord) -> BillingEdiFileModel:
        return cls(
            id=record.id,
            direction=record.direction,
            kind=record.kind,
            name=record.name,
            status=record.status,
            size=record.size,
            clearinghouse=record.clearinghouse,
            batch_id=record.batch_id,
            claim_ids=list(record.claim_ids),
            control_number=record.control_number,
            summary=record.summary,
            created_at=record.created_at,
            processed_at=record.processed_at,
            uploaded_at=record.uploaded_at,
        )


class BillingEdiFilesResponse(BaseModel):
    files: list[BillingEdiFileModel]
    total: int


class BillingEdiContentResponse(BaseModel):
    file: BillingEdiFileModel
    content: str


class BillingClaimFileBody(BaseModel):
    claim_ids: list[UUID] = Field(default_factory=list[UUID], max_length=5000)


class BillingClaimFileResponse(BaseModel):
    files: list[BillingEdiFileModel]
    skipped: list[str]

    @classmethod
    def of(cls, result: ClaimFileResult) -> BillingClaimFileResponse:
        return cls(
            files=[BillingEdiFileModel.of(f) for f in result.files], skipped=list(result.skipped)
        )


class BillingEdiUploadBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    data_base64: str = Field(min_length=1, max_length=7_000_000)


class BillingClaimStatusModel(BaseModel):
    id: UUID
    category: str
    label: str
    status_code: str
    at: datetime
    source: str
    payer_claim_number: str
    paid_cents: int | None
    message: str

    @classmethod
    def of(cls, record: ClaimStatusRecord) -> BillingClaimStatusModel:
        return cls(
            id=record.id,
            category=record.category,
            label=record.label,
            status_code=record.status_code,
            at=record.at,
            source=record.source,
            payer_claim_number=record.payer_claim_number,
            paid_cents=record.paid_cents,
            message=record.message,
        )


class BillingClaimStatusesResponse(BaseModel):
    statuses: list[BillingClaimStatusModel]


class BillingClearinghouseCheckResponse(BaseModel):
    problems: list[str]
    passed: bool


class BillingReopenBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class BillingReopeningModel(BaseModel):
    id: UUID
    reason: str
    by_user: UUID
    at: datetime

    @classmethod
    def of(cls, item: DepositReopening) -> BillingReopeningModel:
        return cls(id=item.id, reason=item.reason, by_user=item.by_user, at=item.at)


class BillingReopeningsResponse(BaseModel):
    reopenings: list[BillingReopeningModel]


# ---- setup -----------------------------------------------------------------------------


@router.get("/clearinghouse", **SEE)
async def get_billing_clearinghouse(client: Client) -> BillingClearinghouseResponse:
    return BillingClearinghouseResponse.of(await client.edi.setup(client.tenant_id))


@router.put("/clearinghouse", **SETTINGS)
async def save_billing_clearinghouse(
    body: BillingClearinghouseModel, client: Client
) -> BillingClearinghouseResponse:
    view = await client.edi.save_setup(
        client.tenant_id,
        client.user_id,
        ClearinghouseSetup(
            tenant_id=client.tenant_id,
            updated_at=datetime.now(),
            clearinghouse=body.clearinghouse,
            submitter_id=body.submitter_id,
            submitter_name=body.submitter_name,
            contact_name=body.contact_name,
            contact_phone=body.contact_phone,
            receiver_id=body.receiver_id,
            receiver_name=body.receiver_name,
            usage=body.usage,
            status_requests=body.status_requests,
            status_after_days=body.status_after_days,
            validate_before_sending=body.validate_before_sending,
        ),
    )
    return BillingClearinghouseResponse.of(view)


@router.get("/options", **SEE)
async def get_billing_options(client: Client) -> BillingOptionsModel:
    return BillingOptionsModel.of(await client.edi.options(client.tenant_id))


@router.put("/options", **SETTINGS)
async def save_billing_options(body: BillingOptionsModel, client: Client) -> BillingOptionsModel:
    saved = await client.edi.save_options(
        client.tenant_id,
        client.user_id,
        BillingOptions(
            tenant_id=client.tenant_id,
            updated_at=datetime.now(),
            deposit_reopen=body.deposit_reopen,
            release_clean_claims=body.release_clean_claims,
            default_modifier=body.default_modifier,
        ),
    )
    return BillingOptionsModel.of(saved)


@router.get("/setup-check", **SEE)
async def check_billing_setup(client: Client) -> BillingSetupCheckResponse:
    found = await client.edi.setup_check(client.tenant_id)
    return BillingSetupCheckResponse(missing=[BillingSetupCheckModel.of(c) for c in found])


# ---- files -----------------------------------------------------------------------------


@router.get("/edi-files", **SEE)
async def list_billing_edi_files(
    client: Client,
    direction: Literal["sent", "received"] | None = None,
    status: Literal["ready", "uploaded", "processed", "failed", "kept"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingEdiFilesResponse:
    found, total = await client.edi.files(
        client.tenant_id, direction=direction, status=status, limit=limit, offset=offset
    )
    return BillingEdiFilesResponse(files=[BillingEdiFileModel.of(f) for f in found], total=total)


@router.get("/edi-files/{file_id}", **SEE)
async def get_billing_edi_file(file_id: UUID, client: Client) -> BillingEdiFileModel:
    return BillingEdiFileModel.of(await client.edi.file(client.tenant_id, file_id))


@router.get("/edi-files/{file_id}/content", **SEE)
async def download_billing_edi_file(file_id: UUID, client: Client) -> BillingEdiContentResponse:
    record, content = await client.edi.download(client.tenant_id, file_id)
    return BillingEdiContentResponse(file=BillingEdiFileModel.of(record), content=content)


@router.post("/edi-files/claims", **SUBMIT)
async def make_billing_claim_files(
    body: BillingClaimFileBody, client: Client
) -> BillingClaimFileResponse:
    result = await client.edi.make_claim_files(client.tenant_id, client.user_id, body.claim_ids)
    return BillingClaimFileResponse.of(result)


@router.post("/edi-files/{file_id}/uploaded", **SUBMIT)
async def mark_billing_claim_file_uploaded(file_id: UUID, client: Client) -> BillingEdiFileModel:
    return BillingEdiFileModel.of(
        await client.edi.mark_uploaded(client.tenant_id, client.user_id, file_id)
    )


@router.post("/edi-files/{file_id}/withdraw", **SUBMIT)
async def withdraw_billing_claim_file(file_id: UUID, client: Client) -> BillingEdiFileModel:
    return BillingEdiFileModel.of(
        await client.edi.withdraw(client.tenant_id, client.user_id, file_id)
    )


@router.post("/edi-files/upload", **PAYMENTS)
async def upload_billing_edi_file(
    body: BillingEdiUploadBody, client: Client
) -> BillingEdiFileModel:
    try:
        data = base64.b64decode(body.data_base64, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("the file did not arrive whole") from error
    return BillingEdiFileModel.of(
        await client.edi.upload(client.tenant_id, client.user_id, body.name, data)
    )


@router.post("/edi-files/{file_id}/run", **PAYMENTS)
async def run_billing_edi_file(file_id: UUID, client: Client) -> BillingEdiFileModel:
    return BillingEdiFileModel.of(
        await client.edi.run_again(client.tenant_id, client.user_id, file_id)
    )


# ---- claims ----------------------------------------------------------------------------


@router.get("/claims/{claim_id}/statuses", **SEE)
async def list_billing_claim_statuses(
    claim_id: UUID, client: Client
) -> BillingClaimStatusesResponse:
    found = await client.edi.claim_statuses(client.tenant_id, claim_id)
    return BillingClaimStatusesResponse(statuses=[BillingClaimStatusModel.of(s) for s in found])


@router.post("/claims/{claim_id}/clearinghouse-check", **SUBMIT)
async def check_billing_claim_with_clearinghouse(
    claim_id: UUID, client: Client
) -> BillingClearinghouseCheckResponse:
    problems = await client.edi.validate(client.tenant_id, claim_id)
    return BillingClearinghouseCheckResponse(problems=problems, passed=not problems)


# ---- deposits --------------------------------------------------------------------------


@router.post("/deposits/{deposit_id}/reopen", **PAYMENTS)
async def reopen_billing_deposit(
    deposit_id: UUID, body: BillingReopenBody, client: Client
) -> BillingDepositResponse:
    await client.edi.reopen_deposit(client.tenant_id, client.user_id, deposit_id, body.reason)
    return BillingDepositResponse.of(await client.remittances.deposit(client.tenant_id, deposit_id))


@router.get("/deposits/{deposit_id}/reopenings", **SEE)
async def list_billing_deposit_reopenings(
    deposit_id: UUID, client: Client
) -> BillingReopeningsResponse:
    found = await client.edi.reopenings(client.tenant_id, deposit_id)
    return BillingReopeningsResponse(reopenings=[BillingReopeningModel.of(r) for r in found])


# ---- 834 enrollment ----------------------------------------------------------------------


class BillingEnrollmentStepModel(BaseModel):
    index: int
    member: str
    maintenance: str
    action: Literal["end", "dates", "none", "no_match", "several"]
    note: str
    policy_id: UUID | None
    contact_id: UUID | None
    starts: str
    ends: str

    @classmethod
    def of(cls, step: EnrollmentStep) -> BillingEnrollmentStepModel:
        return cls(
            index=step.index,
            member=step.member,
            maintenance=step.maintenance,
            action=step.action,
            note=step.note,
            policy_id=step.policy_id,
            contact_id=step.contact_id,
            starts=step.starts,
            ends=step.ends,
        )


class BillingEnrollmentApplyBody(BaseModel):
    steps: list[Annotated[int, Field(ge=0, le=100_000)]] = Field(min_length=1, max_length=5000)


@router.get("/edi-files/{file_id}/enrollment", **ENROLLMENT_SEE)
async def get_billing_enrollment_steps(
    file_id: UUID, client: Client
) -> list[BillingEnrollmentStepModel]:
    """What an 834 file asks of the policies, member by member. Nothing is changed."""
    steps = await client.edi.enrollment(client.tenant_id, file_id)
    return [BillingEnrollmentStepModel.of(s) for s in steps]


@router.post("/edi-files/{file_id}/enrollment", **ENROLLMENT_APPLY)
async def apply_billing_enrollment_steps(
    file_id: UUID, body: BillingEnrollmentApplyBody, client: Client
) -> list[BillingEnrollmentStepModel]:
    """Does the steps a person chose (ending a policy or changing its dates); returns
    those done. A member with no policy here is added by hand."""
    done = await client.edi.apply_enrollment(client.tenant_id, client.user_id, file_id, body.steps)
    return [BillingEnrollmentStepModel.of(s) for s in done]

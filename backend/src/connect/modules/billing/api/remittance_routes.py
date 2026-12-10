"""Remittances, payer payments typed from paper, write-offs, claim batches and deposits over
HTTP.

Looking needs `billing.see`; posting a payer's payment, matching a remittance line by
hand, posting a remittance again, writing off what is left on a claim and the deposits
need `billing.payments.post`. Every route names the organization in the path; a record
of another organization is answered as not found. Nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.claims_routes import BillingClaimResponse
from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import PAYMENTS, SEE, SUBMIT
from connect.modules.billing.application.remittance import DepositView, ManualLine, RemittanceView
from connect.modules.billing.domain.remittance import (
    PROVIDER_ADJUSTMENT_LABEL,
    Acknowledgement,
    Adjustment,
    Batch,
    Deposit,
    ProviderAdjustment,
    RemittanceLineRecord,
    RemittanceRecord,
    RemittanceStatus,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-remittances"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class BillingAdjustmentModel(BaseModel):
    group: str = Field(pattern=r"^(CO|PR|OA|PI|CR)$")
    """CO contractual, PR patient responsibility, OA other, PI payer initiated, CR correction."""
    reason: str = Field(min_length=1, max_length=5)
    amount_cents: int = Field(ge=0, le=10_000_000_000)


class BillingRemittanceLineModel(BaseModel):
    id: UUID
    number: int
    claim_number: str
    kind: str
    code: str
    modifiers: list[str]
    service_from: date
    service_to: date | None
    units: int
    billed_cents: int
    paid_cents: int
    adjustments: list[BillingAdjustmentModel]
    status: str
    """matched, unmatched, posted or denied."""
    claim_id: UUID | None
    claim_line_id: UUID | None
    message: str
    posted_at: datetime | None

    @classmethod
    def of(cls, line: RemittanceLineRecord) -> BillingRemittanceLineModel:
        return cls(
            id=line.id,
            number=line.number,
            claim_number=line.claim_number,
            kind=line.kind,
            code=line.code,
            modifiers=list(line.modifiers),
            service_from=line.service_from,
            service_to=line.service_to,
            units=line.units,
            billed_cents=line.billed_cents,
            paid_cents=line.paid_cents,
            adjustments=[
                BillingAdjustmentModel(group=a.group, reason=a.reason, amount_cents=a.amount_cents)
                for a in line.adjustments
                if a.amount_cents >= 0 and a.group in ("CO", "PR", "OA", "PI", "CR")
            ],
            status=line.status,
            claim_id=line.claim_id,
            claim_line_id=line.claim_line_id,
            message=line.message,
            posted_at=line.posted_at,
        )


class BillingRemittanceModel(BaseModel):
    id: UUID
    reference: str
    source: str
    payer_id: str
    paid_on: date
    total_cents: int
    currency: str
    trace_number: str
    status: str
    deposit_id: UUID | None
    received_at: datetime
    posted_at: datetime | None
    note: str
    by_user: UUID | None = None
    """Who typed it, then who posted it."""
    edi_file_id: UUID | None = None
    """The received file (835) it was read from; download it through the EDI files."""
    claim_count: int = 0
    applied_cents: int = 0
    """What was posted of it to claims."""
    order_ids: list[UUID] = Field(default_factory=list[UUID])

    @classmethod
    def of(cls, record: RemittanceRecord) -> BillingRemittanceModel:
        return cls(
            id=record.id,
            reference=record.reference,
            source=record.source,
            payer_id=record.payer_id,
            paid_on=record.paid_on,
            total_cents=record.total_cents,
            currency=record.currency,
            trace_number=record.trace_number,
            status=record.status,
            deposit_id=record.deposit_id,
            received_at=record.received_at,
            posted_at=record.posted_at,
            note=record.note,
            by_user=record.by_user,
            edi_file_id=record.edi_file_id,
            claim_count=record.claim_count,
            applied_cents=record.applied_cents,
            order_ids=list(record.order_ids),
        )


class BillingProviderAdjustmentModel(BaseModel):
    id: UUID
    code: str
    label: str
    amount_cents: int
    """Positive: taken from the payment (an overpayment recovered). Negative: added to it
    (interest)."""
    reference: str
    note: str
    created_at: datetime

    @classmethod
    def of(cls, adjustment: ProviderAdjustment) -> BillingProviderAdjustmentModel:
        return cls(
            id=adjustment.id,
            code=adjustment.code,
            label=PROVIDER_ADJUSTMENT_LABEL.get(adjustment.code, "Other"),
            amount_cents=adjustment.amount_cents,
            reference=adjustment.reference,
            note=adjustment.note,
            created_at=adjustment.created_at,
        )


class BillingRemittanceResponse(BaseModel):
    remittance: BillingRemittanceModel
    lines: list[BillingRemittanceLineModel]
    provider_adjustments: list[BillingProviderAdjustmentModel]
    difference_cents: int
    """The total less what the lines paid after provider-level adjustments: zero when the
    remittance balances."""

    @classmethod
    def of(cls, view: RemittanceView) -> BillingRemittanceResponse:
        return cls(
            remittance=BillingRemittanceModel.of(view.remittance),
            lines=[BillingRemittanceLineModel.of(line) for line in view.lines],
            provider_adjustments=[
                BillingProviderAdjustmentModel.of(a) for a in view.provider_adjustments
            ],
            difference_cents=view.difference_cents,
        )


class BillingProviderAdjustmentBody(BaseModel):
    code: str = Field(min_length=1, max_length=2)
    amount_cents: int = Field(ge=-100_000_000, le=100_000_000)
    reference: str = Field(default="", max_length=50)
    note: str = Field(default="", max_length=500)


class BillingRemittancesResponse(BaseModel):
    remittances: list[BillingRemittanceModel]
    """Newest first."""
    total: int


class BillingManualLineBody(BaseModel):
    claim_line_id: UUID
    paid_cents: int = Field(ge=0, le=10_000_000_000)
    adjustments: list[BillingAdjustmentModel] = Field(
        default_factory=list[BillingAdjustmentModel], max_length=10
    )


class BillingManualPaymentBody(BaseModel):
    reference: str = Field(min_length=1, max_length=80)
    """The check or explanation of benefits number: a payment is posted once per number."""
    payer_id: str = Field(default="", max_length=40)
    paid_on: date
    note: str = Field(default="", max_length=500)
    lines: list[BillingManualLineBody] = Field(min_length=1, max_length=200)


class BillingMatchBody(BaseModel):
    claim_line_id: UUID


class BillingWriteOffBody(BaseModel):
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    reason: str = Field(min_length=1, max_length=500)


@router.get("/remittances", **SEE)
async def list_billing_remittances(
    client: Client,
    status: RemittanceStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingRemittancesResponse:
    found, total = await client.remittances.remittances(
        client.tenant_id, status=status, limit=limit, offset=offset
    )
    return BillingRemittancesResponse(
        remittances=[BillingRemittanceModel.of(r) for r in found], total=total
    )


@router.get("/remittances/{remittance_id}", **SEE)
async def get_billing_remittance(remittance_id: UUID, client: Client) -> BillingRemittanceResponse:
    return BillingRemittanceResponse.of(
        await client.remittances.view(client.tenant_id, remittance_id)
    )


@router.post("/remittances", **PAYMENTS)
async def post_billing_payer_payment(
    body: BillingManualPaymentBody, client: Client
) -> BillingRemittanceResponse:
    view = await client.remittances.post_manual(
        client.tenant_id,
        client.user_id,
        reference=body.reference,
        payer_id=body.payer_id,
        paid_on=body.paid_on,
        note=body.note,
        lines=[
            ManualLine(
                claim_line_id=line.claim_line_id,
                paid_cents=line.paid_cents,
                adjustments=tuple(
                    Adjustment(a.group, a.reason.upper(), a.amount_cents) for a in line.adjustments
                ),
            )
            for line in body.lines
        ],
    )
    return BillingRemittanceResponse.of(view)


@router.put("/remittances/{remittance_id}/lines/{line_id}/match", **PAYMENTS)
async def match_billing_remittance_line(
    remittance_id: UUID, line_id: UUID, body: BillingMatchBody, client: Client
) -> BillingRemittanceResponse:
    view = await client.remittances.match(
        client.tenant_id, client.user_id, remittance_id, line_id, body.claim_line_id
    )
    return BillingRemittanceResponse.of(view)


@router.post("/remittances/{remittance_id}/post", **PAYMENTS)
async def post_billing_remittance(remittance_id: UUID, client: Client) -> BillingRemittanceResponse:
    view = await client.remittances.post(client.tenant_id, client.user_id, remittance_id)
    return BillingRemittanceResponse.of(view)


@router.post("/remittances/{remittance_id}/provider-adjustments", **PAYMENTS)
async def add_billing_provider_adjustment(
    remittance_id: UUID, body: BillingProviderAdjustmentBody, client: Client
) -> BillingRemittanceResponse:
    view = await client.remittances.add_provider_adjustment(
        client.tenant_id,
        client.user_id,
        remittance_id,
        code=body.code,
        amount_cents=body.amount_cents,
        reference=body.reference,
        note=body.note,
    )
    return BillingRemittanceResponse.of(view)


@router.post("/claims/{claim_id}/write-off", **PAYMENTS)
async def write_off_billing_claim(
    claim_id: UUID, body: BillingWriteOffBody, client: Client
) -> BillingClaimResponse:
    view = await client.claims.write_off(
        client.tenant_id, client.user_id, claim_id, body.amount_cents, reason=body.reason
    )
    return BillingClaimResponse.of(view)


# ---- batches and acknowledgements --------------------------------------------------------


class BillingBatchModel(BaseModel):
    id: UUID
    number: str
    clearinghouse: str
    status: str
    reference: str
    message: str
    claim_ids: list[UUID]
    total_cents: int
    created_at: datetime
    description: str = ""
    assigned_to: UUID | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    submitted_by: UUID | None = None
    submitted_at: datetime | None = None
    control_number: str = ""
    """The transaction control number of the claim file sent for it."""
    edi_file_id: UUID | None = None
    """The claim file sent for it; download it through the EDI files."""

    @classmethod
    def of(cls, batch: Batch) -> BillingBatchModel:
        return cls(
            id=batch.id,
            number=batch.number,
            clearinghouse=batch.clearinghouse,
            status=batch.status,
            reference=batch.reference,
            message=batch.message,
            claim_ids=list(batch.claim_ids),
            total_cents=batch.total_cents,
            created_at=batch.created_at,
            description=batch.description,
            assigned_to=batch.assigned_to,
            created_by=batch.created_by,
            updated_at=batch.updated_at,
            updated_by=batch.updated_by,
            submitted_by=batch.submitted_by,
            submitted_at=batch.submitted_at,
            control_number=batch.control_number,
            edi_file_id=batch.edi_file_id,
        )


class BillingBatchBody(BaseModel):
    claim_ids: list[UUID] = Field(default_factory=list[UUID], max_length=500)
    description: str = Field(default="", max_length=500)
    assigned_to: UUID | None = None


class BillingBatchAssignBody(BaseModel):
    assigned_to: UUID | None


class BillingBatchSentResponse(BaseModel):
    batch: BillingBatchModel
    problems: list[str]
    """The claims that could not be sent, each with why."""


class BillingBatchesResponse(BaseModel):
    batches: list[BillingBatchModel]
    """Newest first."""
    total: int


class BillingAckModel(BaseModel):
    state: str
    at: datetime
    payer_claim_number: str
    codes: list[str]
    message: str

    @classmethod
    def of(cls, ack: Acknowledgement) -> BillingAckModel:
        return cls(
            state=ack.state,
            at=ack.at,
            payer_claim_number=ack.payer_claim_number,
            codes=list(ack.codes),
            message=ack.message,
        )


class BillingAcksResponse(BaseModel):
    acknowledgements: list[BillingAckModel]


@router.get("/batches", **SEE)
async def list_billing_batches(
    client: Client, limit: Limit = 50, offset: Offset = 0
) -> BillingBatchesResponse:
    found, total = await client.remittances.batches(client.tenant_id, limit=limit, offset=offset)
    return BillingBatchesResponse(batches=[BillingBatchModel.of(b) for b in found], total=total)


@router.post("/batches", **SUBMIT)
async def save_billing_batch(body: BillingBatchBody, client: Client) -> BillingBatchModel:
    """A batch of ready claims saved to send later."""
    batch = await client.remittances.save_batch(
        client.tenant_id,
        client.user_id,
        claim_ids=body.claim_ids,
        description=body.description,
        assigned_to=body.assigned_to,
    )
    return BillingBatchModel.of(batch)


@router.put("/batches/{batch_id}", **SUBMIT)
async def change_billing_batch(
    batch_id: UUID, body: BillingBatchBody, client: Client
) -> BillingBatchModel:
    batch = await client.remittances.save_batch(
        client.tenant_id,
        client.user_id,
        claim_ids=body.claim_ids,
        description=body.description,
        assigned_to=body.assigned_to,
        batch_id=batch_id,
    )
    return BillingBatchModel.of(batch)


@router.post("/batches/{batch_id}/assign", **SUBMIT)
async def assign_billing_batch(
    batch_id: UUID, body: BillingBatchAssignBody, client: Client
) -> BillingBatchModel:
    batch = await client.remittances.assign_batch(
        client.tenant_id, client.user_id, batch_id, body.assigned_to
    )
    return BillingBatchModel.of(batch)


@router.post("/batches/{batch_id}/send", **SUBMIT)
async def send_billing_batch(batch_id: UUID, client: Client) -> BillingBatchSentResponse:
    """A saved batch sent: each claim released for the clearinghouse."""
    batch, problems = await client.remittances.send_batch(
        client.tenant_id, client.user_id, batch_id
    )
    return BillingBatchSentResponse(batch=BillingBatchModel.of(batch), problems=problems)


@router.get("/claims/{claim_id}/acknowledgements", **SEE)
async def list_billing_claim_acknowledgements(
    claim_id: UUID, client: Client
) -> BillingAcksResponse:
    await client.claims.view(client.tenant_id, claim_id)
    found = await client.remittances.acknowledgements(client.tenant_id, claim_id)
    return BillingAcksResponse(acknowledgements=[BillingAckModel.of(a) for a in found])


# ---- deposits ------------------------------------------------------------------------------


class BillingDepositModel(BaseModel):
    id: UUID
    number: str
    deposited_on: date
    status: str
    branch_id: UUID | None
    note: str
    created_at: datetime
    closed_at: datetime | None
    created_by: UUID | None = None
    closed_by: UUID | None = None
    assigned_to: UUID | None = None
    needed_on: date | None = None
    cancel_order: bool = False
    refunded_cents: int = 0
    reopened_by: UUID | None = None
    reopened_at: datetime | None = None

    @classmethod
    def of(cls, deposit: Deposit) -> BillingDepositModel:
        return cls(
            id=deposit.id,
            number=deposit.number,
            deposited_on=deposit.deposited_on,
            status=deposit.status,
            branch_id=deposit.branch_id,
            note=deposit.note,
            created_at=deposit.created_at,
            closed_at=deposit.closed_at,
            created_by=deposit.created_by,
            closed_by=deposit.closed_by,
            assigned_to=deposit.assigned_to,
            needed_on=deposit.needed_on,
            cancel_order=deposit.cancel_order,
            refunded_cents=deposit.refunded_cents,
            reopened_by=deposit.reopened_by,
            reopened_at=deposit.reopened_at,
        )


class BillingDepositResponse(BaseModel):
    deposit: BillingDepositModel
    remittances: list[BillingRemittanceModel]
    total_cents: int

    @classmethod
    def of(cls, view: DepositView) -> BillingDepositResponse:
        return cls(
            deposit=BillingDepositModel.of(view.deposit),
            remittances=[BillingRemittanceModel.of(r) for r in view.remittances],
            total_cents=view.total_cents,
        )


class BillingDepositsResponse(BaseModel):
    deposits: list[BillingDepositModel]
    total: int


class BillingDepositBody(BaseModel):
    deposited_on: date
    branch_id: UUID | None = None
    note: str = Field(default="", max_length=500)
    assigned_to: UUID | None = None
    needed_on: date | None = None
    cancel_order: bool = False


class BillingDepositChangeBody(BaseModel):
    note: str = Field(default="", max_length=500)
    assigned_to: UUID | None = None
    needed_on: date | None = None
    cancel_order: bool = False


class BillingDepositItemBody(BaseModel):
    remittance_id: UUID


@router.get("/deposits", **SEE)
async def list_billing_deposits(
    client: Client, limit: Limit = 50, offset: Offset = 0
) -> BillingDepositsResponse:
    found, total = await client.remittances.deposits(client.tenant_id, limit=limit, offset=offset)
    return BillingDepositsResponse(deposits=[BillingDepositModel.of(d) for d in found], total=total)


@router.get("/deposits/{deposit_id}", **SEE)
async def get_billing_deposit(deposit_id: UUID, client: Client) -> BillingDepositResponse:
    return BillingDepositResponse.of(await client.remittances.deposit(client.tenant_id, deposit_id))


@router.post("/deposits", **PAYMENTS)
async def add_billing_deposit(body: BillingDepositBody, client: Client) -> BillingDepositModel:
    deposit = await client.remittances.add_deposit(
        client.tenant_id,
        client.user_id,
        deposited_on=body.deposited_on,
        branch_id=body.branch_id,
        note=body.note,
        assigned_to=body.assigned_to,
        needed_on=body.needed_on,
        cancel_order=body.cancel_order,
    )
    return BillingDepositModel.of(deposit)


@router.put("/deposits/{deposit_id}", **PAYMENTS)
async def change_billing_deposit(
    deposit_id: UUID, body: BillingDepositChangeBody, client: Client
) -> BillingDepositResponse:
    view = await client.remittances.change_deposit(
        client.tenant_id,
        deposit_id,
        note=body.note,
        assigned_to=body.assigned_to,
        needed_on=body.needed_on,
        cancel_order=body.cancel_order,
    )
    return BillingDepositResponse.of(view)


@router.post("/deposits/{deposit_id}/remittances", **PAYMENTS)
async def add_billing_deposit_remittance(
    deposit_id: UUID, body: BillingDepositItemBody, client: Client
) -> BillingDepositResponse:
    view = await client.remittances.put_in_deposit(client.tenant_id, deposit_id, body.remittance_id)
    return BillingDepositResponse.of(view)


@router.post("/deposits/{deposit_id}/close", **PAYMENTS)
async def close_billing_deposit(deposit_id: UUID, client: Client) -> BillingDepositResponse:
    view = await client.remittances.close_deposit(client.tenant_id, client.user_id, deposit_id)
    return BillingDepositResponse.of(view)

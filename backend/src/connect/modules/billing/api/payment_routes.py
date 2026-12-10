"""The patient account over HTTP: balance, invoices and statements, payment requests,
payments, refunds and payment plans; and the provider's notices.

Looking needs `billing.see`; issuing and sending an invoice or statement, asking for a
payment, recording cash or a check and the payment plans need `billing.payments.post`; a
refund needs `billing.payments.refund`. The provider's notice route is public: it names
the organization, and nothing is taken from it but which session to ask the provider
about, once its signature verifies. No card number is ever taken or shown.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field

from connect.modules.billing.api.claims_routes import BillingLedgerRowModel
from connect.modules.billing.api.dependencies import (
    BillingClient,
    BillingEvents,
    get_billing,
    get_billing_events,
)
from connect.modules.billing.api.permissions import PAYMENTS, REFUND, SEE
from connect.modules.billing.application.payments import Account
from connect.modules.billing.domain.payments import (
    Invoice,
    InvoiceKind,
    Payment,
    PaymentMethod,
    PaymentPlan,
    PaymentRequest,
    Refund,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-payments"])
public_router = APIRouter(prefix="/public/billing", tags=["billing-payments"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class BillingOpenChargeModel(BaseModel):
    charge_id: UUID
    code: str
    service_from: date
    owed_cents: int


class BillingAccountResponse(BaseModel):
    contact_id: UUID
    balance_cents: int
    """What the patient owes now; below zero, a credit."""
    on_account_cents: int
    open_charges: list[BillingOpenChargeModel]
    currency: str
    paid_cents: int = 0
    """Everything the patient paid."""
    adjusted_cents: int = 0
    """Written off what the patient owed."""
    refunded_cents: int = 0

    @classmethod
    def of(cls, account: Account) -> BillingAccountResponse:
        return cls(
            contact_id=account.contact_id,
            balance_cents=account.balance_cents,
            on_account_cents=account.on_account_cents,
            open_charges=[
                BillingOpenChargeModel(
                    charge_id=c.charge_id,
                    code=c.code,
                    service_from=c.service_from,
                    owed_cents=c.owed_cents,
                )
                for c in account.open_charges
            ],
            currency=account.currency,
            paid_cents=account.paid_cents,
            adjusted_cents=account.adjusted_cents,
            refunded_cents=account.refunded_cents,
        )


class BillingAccountLedgerResponse(BaseModel):
    rows: list[BillingLedgerRowModel]


@router.get("/accounts/{contact_id}", **SEE)
async def get_billing_account(contact_id: UUID, client: Client) -> BillingAccountResponse:
    return BillingAccountResponse.of(await client.payments.account(client.tenant_id, contact_id))


@router.get("/accounts/{contact_id}/ledger", **SEE)
async def get_billing_account_ledger(
    contact_id: UUID, client: Client
) -> BillingAccountLedgerResponse:
    rows = await client.payments.ledger(client.tenant_id, contact_id)
    return BillingAccountLedgerResponse(rows=[BillingLedgerRowModel.of(r) for r in rows])


# ---- invoices ------------------------------------------------------------------------------


class BillingInvoiceLineModel(BaseModel):
    number: int
    description: str
    amount_cents: int
    charge_id: UUID | None
    service_from: date | None


class BillingInvoiceModel(BaseModel):
    id: UUID
    number: str
    contact_id: UUID
    kind: str
    issued_on: date
    due_on: date
    total_cents: int
    currency: str
    status: str
    document_id: UUID | None
    message_id: UUID | None
    lines: list[BillingInvoiceLineModel]
    created_at: datetime

    @classmethod
    def of(cls, invoice: Invoice) -> BillingInvoiceModel:
        return cls(
            id=invoice.id,
            number=invoice.number,
            contact_id=invoice.contact_id,
            kind=invoice.kind,
            issued_on=invoice.issued_on,
            due_on=invoice.due_on,
            total_cents=invoice.total_cents,
            currency=invoice.currency,
            status=invoice.status,
            document_id=invoice.document_id,
            message_id=invoice.message_id,
            lines=[
                BillingInvoiceLineModel(
                    number=line.number,
                    description=line.description,
                    amount_cents=line.amount_cents,
                    charge_id=line.charge_id,
                    service_from=line.service_from,
                )
                for line in invoice.lines
            ],
            created_at=invoice.created_at,
        )


class BillingInvoicesResponse(BaseModel):
    invoices: list[BillingInvoiceModel]
    total: int


class BillingInvoiceBody(BaseModel):
    contact_id: UUID
    kind: InvoiceKind = "invoice"
    due_in_days: int = Field(default=30, ge=0, le=365)
    charge_ids: list[UUID] = Field(default_factory=list[UUID], max_length=500)
    """For an invoice: the charges it lists; empty lists every one the patient owes on."""


@router.post("/invoices", **PAYMENTS)
async def issue_billing_invoice(body: BillingInvoiceBody, client: Client) -> BillingInvoiceModel:
    invoice = await client.payments.issue(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        kind=body.kind,
        due_in_days=body.due_in_days,
        charge_ids=body.charge_ids,
    )
    return BillingInvoiceModel.of(invoice)


@router.get("/invoices", **SEE)
async def list_billing_invoices(
    client: Client, contact_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> BillingInvoicesResponse:
    found, total = await client.payments.invoices(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingInvoicesResponse(invoices=[BillingInvoiceModel.of(i) for i in found], total=total)


@router.get("/invoices/{invoice_id}", **SEE)
async def get_billing_invoice(invoice_id: UUID, client: Client) -> BillingInvoiceModel:
    return BillingInvoiceModel.of(await client.payments.invoice(client.tenant_id, invoice_id))


class BillingInvoiceLineAmountsModel(BaseModel):
    number: int
    charge_id: UUID | None
    claim_id: UUID | None
    claim_number: str
    order_id: UUID | None
    charge_cents: int
    insurance_paid_cents: int
    insurance_adjusted_cents: int
    patient_paid_cents: int
    patient_adjusted_cents: int
    balance_cents: int


class BillingInvoiceAmountsResponse(BaseModel):
    lines: list[BillingInvoiceLineAmountsModel]


@router.get("/invoices/{invoice_id}/amounts", **SEE)
async def get_billing_invoice_amounts(
    invoice_id: UUID, client: Client
) -> BillingInvoiceAmountsResponse:
    """Each line of a statement with the insurance's and the patient's payments and
    adjustments on its charge."""
    found = await client.payments.invoice_amounts(client.tenant_id, invoice_id)
    return BillingInvoiceAmountsResponse(
        lines=[
            BillingInvoiceLineAmountsModel(
                number=a.number,
                charge_id=a.charge_id,
                claim_id=a.claim_id,
                claim_number=a.claim_number,
                order_id=a.order_id,
                charge_cents=a.charge_cents,
                insurance_paid_cents=a.insurance_paid_cents,
                insurance_adjusted_cents=a.insurance_adjusted_cents,
                patient_paid_cents=a.patient_paid_cents,
                patient_adjusted_cents=a.patient_adjusted_cents,
                balance_cents=a.balance_cents,
            )
            for a in found
        ]
    )


@router.post("/invoices/{invoice_id}/send", **PAYMENTS)
async def send_billing_invoice(invoice_id: UUID, client: Client) -> BillingInvoiceModel:
    invoice = await client.payments.send_invoice(client.tenant_id, client.user_id, invoice_id)
    return BillingInvoiceModel.of(invoice)


@router.post("/invoices/{invoice_id}/void", **PAYMENTS)
async def void_billing_invoice(invoice_id: UUID, client: Client) -> BillingInvoiceModel:
    return BillingInvoiceModel.of(await client.payments.void_invoice(client.tenant_id, invoice_id))


# ---- payment requests -----------------------------------------------------------------------


class BillingPaymentRequestModel(BaseModel):
    id: UUID
    record_type: str
    record_id: UUID
    contact_id: UUID | None
    amount_cents: int
    currency: str
    status: str
    url: str
    """The provider's payment page, while the request is pending."""
    description: str
    invoice_id: UUID | None
    instalment_id: UUID | None
    payment_id: UUID | None
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None

    @classmethod
    def of(cls, request: PaymentRequest) -> BillingPaymentRequestModel:
        return cls(
            id=request.id,
            record_type=request.record_type,
            record_id=request.record_id,
            contact_id=request.contact_id,
            amount_cents=request.amount_cents,
            currency=request.currency,
            status=request.status,
            url=request.url if request.status == "pending" else "",
            description=request.description,
            invoice_id=request.invoice_id,
            instalment_id=request.instalment_id,
            payment_id=request.payment_id,
            created_at=request.created_at,
            updated_at=request.updated_at,
            branch_id=request.branch_id,
        )


class BillingPaymentRequestsResponse(BaseModel):
    requests: list[BillingPaymentRequestModel]
    total: int


class BillingPaymentRequestBody(BaseModel):
    contact_id: UUID
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    description: str = Field(default="", max_length=200)
    return_url: str = Field(default="", max_length=500)
    invoice_id: UUID | None = None
    instalment_id: UUID | None = None
    branch_id: UUID | None = None
    """The branch the payment is booked to."""


@router.post("/payment-requests", **PAYMENTS)
async def add_billing_payment_request(
    body: BillingPaymentRequestBody, client: Client
) -> BillingPaymentRequestModel:
    made = await client.payments.request(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        amount_cents=body.amount_cents,
        description=body.description or "Payment",
        return_url=body.return_url,
        invoice_id=body.invoice_id,
        instalment_id=body.instalment_id,
        branch_id=body.branch_id,
    )
    return BillingPaymentRequestModel.of(made)


@router.get("/payment-requests", **SEE)
async def list_billing_payment_requests(
    client: Client, contact_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> BillingPaymentRequestsResponse:
    found, total = await client.payments.requests(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingPaymentRequestsResponse(
        requests=[BillingPaymentRequestModel.of(r) for r in found], total=total
    )


@router.post("/payment-requests/{request_id}/refresh", **SEE)
async def refresh_billing_payment_request(
    request_id: UUID, client: Client
) -> BillingPaymentRequestModel:
    """Ask the provider how the request stands; a payment it verifies is recorded."""
    found = await client.payments.refresh(client.tenant_id, request_id)
    return BillingPaymentRequestModel.of(found)


# ---- payments and refunds ---------------------------------------------------------------------


class BillingPaymentModel(BaseModel):
    id: UUID
    contact_id: UUID
    amount_cents: int
    refunded_cents: int
    currency: str
    method: str
    source: str
    provider: str
    provider_ref: str
    request_id: UUID | None
    deposit_id: UUID | None
    received_at: datetime
    note: str
    fee_cents: int
    order_id: UUID | None = None
    """The order a person named when recording it."""
    applied_cents: int = 0
    """What of it was applied to charges."""
    order_ids: list[UUID] = Field(default_factory=list[UUID])
    """The orders of the charges it paid, and the order named."""
    branch_id: UUID | None = None

    @classmethod
    def of(cls, payment: Payment) -> BillingPaymentModel:
        return cls(
            id=payment.id,
            contact_id=payment.contact_id,
            amount_cents=payment.amount_cents,
            refunded_cents=payment.refunded_cents,
            currency=payment.currency,
            method=payment.method,
            source=payment.source,
            provider=payment.provider,
            provider_ref=payment.provider_ref,
            request_id=payment.request_id,
            deposit_id=payment.deposit_id,
            received_at=payment.received_at,
            note=payment.note,
            fee_cents=payment.fee_cents,
            order_id=payment.order_id,
            applied_cents=payment.applied_cents,
            order_ids=list(payment.order_ids),
            branch_id=payment.branch_id,
        )


class BillingPaymentsResponse(BaseModel):
    payments: list[BillingPaymentModel]
    total: int


class BillingManualPatientPaymentBody(BaseModel):
    contact_id: UUID
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    method: PaymentMethod
    reference: str = Field(min_length=1, max_length=80)
    """The check or receipt number: a payment is recorded once per number."""
    note: str = Field(default="", max_length=500)
    order_id: UUID | None = None
    """The patient's order the payment is for."""
    branch_id: UUID | None = None
    """The branch the payment is booked to."""


class BillingRefundModel(BaseModel):
    id: UUID
    payment_id: UUID
    amount_cents: int
    reason: str
    provider_ref: str
    created_at: datetime

    @classmethod
    def of(cls, refund: Refund) -> BillingRefundModel:
        return cls(
            id=refund.id,
            payment_id=refund.payment_id,
            amount_cents=refund.amount_cents,
            reason=refund.reason,
            provider_ref=refund.provider_ref,
            created_at=refund.created_at,
        )


class BillingRefundsResponse(BaseModel):
    refunds: list[BillingRefundModel]


class BillingRefundBody(BaseModel):
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    reason: str = Field(min_length=1, max_length=500)


@router.get("/payments", **SEE)
async def list_billing_payments(
    client: Client, contact_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> BillingPaymentsResponse:
    found, total = await client.payments.payments(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingPaymentsResponse(payments=[BillingPaymentModel.of(p) for p in found], total=total)


@router.post("/payments", **PAYMENTS)
async def record_billing_payment(
    body: BillingManualPatientPaymentBody, client: Client
) -> BillingPaymentModel:
    payment = await client.payments.record_manual(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        amount_cents=body.amount_cents,
        method=body.method,
        reference=body.reference,
        note=body.note,
        order_id=body.order_id,
        branch_id=body.branch_id,
    )
    return BillingPaymentModel.of(payment)


@router.get("/payments/{payment_id}", **SEE)
async def get_billing_payment(payment_id: UUID, client: Client) -> BillingPaymentModel:
    return BillingPaymentModel.of(await client.payments.payment(client.tenant_id, payment_id))


@router.get("/payments/{payment_id}/refunds", **SEE)
async def list_billing_refunds(payment_id: UUID, client: Client) -> BillingRefundsResponse:
    found = await client.payments.refunds(client.tenant_id, payment_id)
    return BillingRefundsResponse(refunds=[BillingRefundModel.of(r) for r in found])


@router.post("/payments/{payment_id}/refunds", **REFUND)
async def refund_billing_payment(
    payment_id: UUID, body: BillingRefundBody, client: Client
) -> BillingRefundModel:
    refund = await client.payments.refund(
        client.tenant_id,
        client.user_id,
        payment_id,
        amount_cents=body.amount_cents,
        reason=body.reason,
    )
    return BillingRefundModel.of(refund)


class BillingPaymentVoidBody(BaseModel):
    reason: str = Field(min_length=1, max_length=400)


@router.post("/payments/{payment_id}/void", **REFUND)
async def void_billing_payment(
    payment_id: UUID, body: BillingPaymentVoidBody, client: Client
) -> BillingRefundModel:
    """Take back the whole of a payment taken today, fee included, before it settles."""
    refund = await client.payments.void(
        client.tenant_id, client.user_id, payment_id, reason=body.reason
    )
    return BillingRefundModel.of(refund)


# ---- payment plans -----------------------------------------------------------------------------


class BillingInstalmentModel(BaseModel):
    id: UUID
    number: int
    due_on: date
    amount_cents: int
    status: str


class BillingPlanModel(BaseModel):
    id: UUID
    contact_id: UUID
    total_cents: int
    currency: str
    status: str
    cancel_reason: str
    instalments: list[BillingInstalmentModel]
    created_at: datetime

    @classmethod
    def of(cls, plan: PaymentPlan) -> BillingPlanModel:
        return cls(
            id=plan.id,
            contact_id=plan.contact_id,
            total_cents=plan.total_cents,
            currency=plan.currency,
            status=plan.status,
            cancel_reason=plan.cancel_reason,
            instalments=[
                BillingInstalmentModel(
                    id=i.id,
                    number=i.number,
                    due_on=i.due_on,
                    amount_cents=i.amount_cents,
                    status=i.status,
                )
                for i in plan.instalments
            ],
            created_at=plan.created_at,
        )


class BillingPlansResponse(BaseModel):
    plans: list[BillingPlanModel]
    total: int


class BillingPlanBody(BaseModel):
    contact_id: UUID
    total_cents: int = Field(gt=0, le=10_000_000_000)
    instalments: int = Field(ge=1, le=60)
    first_due: date


class BillingPlanCancelBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/payment-plans", **PAYMENTS)
async def add_billing_payment_plan(body: BillingPlanBody, client: Client) -> BillingPlanModel:
    plan = await client.payments.add_plan(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        total_cents=body.total_cents,
        count=body.instalments,
        first_due=body.first_due,
    )
    return BillingPlanModel.of(plan)


@router.get("/payment-plans", **SEE)
async def list_billing_payment_plans(
    client: Client, contact_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> BillingPlansResponse:
    found, total = await client.payments.plans(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingPlansResponse(plans=[BillingPlanModel.of(p) for p in found], total=total)


@router.get("/payment-plans/{plan_id}", **SEE)
async def get_billing_payment_plan(plan_id: UUID, client: Client) -> BillingPlanModel:
    return BillingPlanModel.of(await client.payments.plan(client.tenant_id, plan_id))


@router.post("/payment-plans/{plan_id}/cancel", **PAYMENTS)
async def cancel_billing_payment_plan(
    plan_id: UUID, body: BillingPlanCancelBody, client: Client
) -> BillingPlanModel:
    plan = await client.payments.cancel_plan(
        client.tenant_id, client.user_id, plan_id, reason=body.reason
    )
    return BillingPlanModel.of(plan)


# ---- the provider's notices ---------------------------------------------------------------------


class BillingEventResponse(BaseModel):
    taken: bool


@public_router.post("/{tenant_id}/payment-events")
async def take_billing_payment_event(
    tenant_id: UUID,
    request: Request,
    events: Annotated[BillingEvents, Depends(get_billing_events)],
    signature: Annotated[str, Header(alias="x-payment-signature", max_length=200)] = "",
) -> BillingEventResponse:
    body = await request.body()
    if len(body) > 20_000:
        return BillingEventResponse(taken=False)
    return BillingEventResponse(taken=await events.take(tenant_id, body, signature))

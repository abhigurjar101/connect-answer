"""Patient aging and credit, statement cycles and runs, printed statements, facility
invoices and balance reminders over HTTP.

Looking needs `billing.see`. Applying credit, preparing and sending a run, printing a
statement and facility invoices need `billing.payments.post`; the cycles need
`billing.settings.change`. A run is prepared by the scheduler on the cycle's day or by a
person; it is only ever sent by a person. Every route names the organization in the path;
a record of another organization is answered as not found.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import PAYMENTS, SEE, SETTINGS
from connect.modules.billing.application.statements import AccountAging, FacilityView, RunView
from connect.modules.billing.domain.statements import (
    AGING_BUCKETS,
    Aging,
    BalanceReminder,
    FacilityInvoice,
    StatementCycle,
    StatementDetail,
    StatementPrint,
    StatementRun,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-statements"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class BillingAgingBucketModel(BaseModel):
    label: str
    amount_cents: int


def _buckets(found: Aging) -> list[BillingAgingBucketModel]:
    return [
        BillingAgingBucketModel(label=label, amount_cents=cents)
        for (label, _low, _high), cents in zip(AGING_BUCKETS, found.buckets, strict=True)
    ]


class BillingAgingResponse(BaseModel):
    contact_id: UUID
    patient: list[BillingAgingBucketModel]
    """What the patient owes, by the age of the service."""
    patient_total_cents: int
    insurance: list[BillingAgingBucketModel]
    """What the patient's payers still owe, by the age of the service."""
    insurance_total_cents: int
    currency: str

    @classmethod
    def of(cls, found: AccountAging) -> BillingAgingResponse:
        return cls(
            contact_id=found.contact_id,
            patient=_buckets(found.patient),
            patient_total_cents=found.patient.total_cents,
            insurance=_buckets(found.insurance),
            insurance_total_cents=found.insurance.total_cents,
            currency=found.currency,
        )


class BillingCreditAppliedResponse(BaseModel):
    applied_cents: int


class BillingStatementCycleModel(BaseModel):
    id: UUID
    name: str
    day_of_month: int
    minimum_cents: int
    max_statements: int
    due_in_days: int
    message: str
    disclaimer: str
    active: bool
    updated_at: datetime

    @classmethod
    def of(cls, cycle: StatementCycle) -> BillingStatementCycleModel:
        return cls(
            id=cycle.id,
            name=cycle.name,
            day_of_month=cycle.day_of_month,
            minimum_cents=cycle.minimum_cents,
            max_statements=cycle.max_statements,
            due_in_days=cycle.due_in_days,
            message=cycle.message,
            disclaimer=cycle.disclaimer,
            active=cycle.active,
            updated_at=cycle.updated_at,
        )


class BillingStatementCyclesResponse(BaseModel):
    cycles: list[BillingStatementCycleModel]


class BillingStatementCycleBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    day_of_month: int = Field(ge=1, le=28)
    minimum_cents: int = Field(ge=0, le=1_000_000)
    max_statements: int = Field(ge=0, le=24)
    due_in_days: int = Field(ge=0, le=120)
    message: str = Field(default="", max_length=500)
    disclaimer: str = Field(default="", max_length=2000)
    active: bool = True


class BillingStatementDetailModel(BaseModel):
    invoice_id: UUID
    contact_id: UUID
    aging: list[BillingAgingBucketModel]
    sequence: int
    """How many statements in a row the patient has had, this one included."""
    run_id: UUID | None
    cycle_id: UUID | None
    message: str
    disclaimer: str
    insurance_cents: int

    @classmethod
    def of(cls, detail: StatementDetail) -> BillingStatementDetailModel:
        return cls(
            invoice_id=detail.invoice_id,
            contact_id=detail.contact_id,
            aging=_buckets(detail.aging),
            sequence=detail.sequence,
            run_id=detail.run_id,
            cycle_id=detail.cycle_id,
            message=detail.message,
            disclaimer=detail.disclaimer,
            insurance_cents=detail.insurance_cents,
        )


class BillingStatementRunModel(BaseModel):
    id: UUID
    cycle_id: UUID
    run_on: date
    status: Literal["prepared", "sent"]
    created_at: datetime
    statements: int
    total_cents: int
    skipped: int
    prepared_by: UUID | None
    by_module: str
    sent_at: datetime | None
    sent_by: UUID | None
    emailed: int
    print_document_id: UUID | None
    """The statements that go by mail, in one file: download it through the documents
    routes."""

    @classmethod
    def of(cls, run: StatementRun) -> BillingStatementRunModel:
        return cls(
            id=run.id,
            cycle_id=run.cycle_id,
            run_on=run.run_on,
            status=run.status,
            created_at=run.created_at,
            statements=run.statements,
            total_cents=run.total_cents,
            skipped=run.skipped,
            prepared_by=run.prepared_by,
            by_module=run.by_module,
            sent_at=run.sent_at,
            sent_by=run.sent_by,
            emailed=run.emailed,
            print_document_id=run.print_document_id,
        )


class BillingStatementRunResponse(BaseModel):
    run: BillingStatementRunModel
    details: list[BillingStatementDetailModel]

    @classmethod
    def of(cls, view: RunView) -> BillingStatementRunResponse:
        return cls(
            run=BillingStatementRunModel.of(view.run),
            details=[BillingStatementDetailModel.of(d) for d in view.details],
        )


class BillingStatementRunsResponse(BaseModel):
    runs: list[BillingStatementRunModel]
    total: int


class BillingStatementPrintModel(BaseModel):
    id: UUID
    invoice_id: UUID
    contact_id: UUID
    printed_at: datetime
    document_id: UUID | None
    printed_by: UUID | None
    run_id: UUID | None

    @classmethod
    def of(cls, printed: StatementPrint) -> BillingStatementPrintModel:
        return cls(
            id=printed.id,
            invoice_id=printed.invoice_id,
            contact_id=printed.contact_id,
            printed_at=printed.printed_at,
            document_id=printed.document_id,
            printed_by=printed.printed_by,
            run_id=printed.run_id,
        )


class BillingStatementPrintsResponse(BaseModel):
    prints: list[BillingStatementPrintModel]
    total: int


class BillingFacilityLineModel(BaseModel):
    number: int
    charge_id: UUID
    contact_id: UUID
    description: str
    amount_cents: int
    from_party: Literal["insurance", "patient"]
    paid_cents: int


class BillingFacilityPaymentModel(BaseModel):
    id: UUID
    amount_cents: int
    reference: str
    received_on: date
    created_at: datetime


class BillingFacilityInvoiceModel(BaseModel):
    id: UUID
    number: str
    facility_id: UUID
    facility_name: str
    issued_on: date
    due_on: date
    status: Literal["open", "paid", "void"]
    created_at: datetime
    total_cents: int
    paid_cents: int
    currency: str
    document_id: UUID | None
    note: str
    void_reason: str
    lines: list[BillingFacilityLineModel]

    @classmethod
    def of(cls, invoice: FacilityInvoice) -> BillingFacilityInvoiceModel:
        return cls(
            id=invoice.id,
            number=invoice.number,
            facility_id=invoice.facility_id,
            facility_name=invoice.facility_name,
            issued_on=invoice.issued_on,
            due_on=invoice.due_on,
            status=invoice.status,
            created_at=invoice.created_at,
            total_cents=invoice.total_cents,
            paid_cents=invoice.paid_cents,
            currency=invoice.currency,
            document_id=invoice.document_id,
            note=invoice.note,
            void_reason=invoice.void_reason,
            lines=[
                BillingFacilityLineModel(
                    number=x.number,
                    charge_id=x.charge_id,
                    contact_id=x.contact_id,
                    description=x.description,
                    amount_cents=x.amount_cents,
                    from_party=x.from_party,
                    paid_cents=x.paid_cents,
                )
                for x in invoice.lines
            ],
        )


class BillingFacilityInvoiceResponse(BaseModel):
    invoice: BillingFacilityInvoiceModel
    payments: list[BillingFacilityPaymentModel]

    @classmethod
    def of(cls, view: FacilityView) -> BillingFacilityInvoiceResponse:
        return cls(
            invoice=BillingFacilityInvoiceModel.of(view.invoice),
            payments=[
                BillingFacilityPaymentModel(
                    id=p.id,
                    amount_cents=p.amount_cents,
                    reference=p.reference,
                    received_on=p.received_on,
                    created_at=p.created_at,
                )
                for p in view.payments
            ],
        )


class BillingFacilityInvoicesResponse(BaseModel):
    invoices: list[BillingFacilityInvoiceModel]
    total: int


class BillingFacilityInvoiceBody(BaseModel):
    facility_id: UUID
    """A place in the client's directory."""
    charge_ids: list[UUID] = Field(min_length=1, max_length=200)
    due_in_days: int = Field(default=30, ge=0, le=365)
    note: str = Field(default="", max_length=500)


class BillingFacilityPaymentBody(BaseModel):
    amount_cents: int = Field(gt=0, le=10_000_000_000)
    reference: str = Field(min_length=1, max_length=80)
    """The check or receipt number: recorded once per invoice."""
    received_on: date


class BillingVoidBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class BillingReminderModel(BaseModel):
    id: UUID
    invoice_id: UUID
    contact_id: UUID
    day: int
    status: Literal["sent", "blocked", "no_address"]
    sent_at: datetime
    owed_cents: int

    @classmethod
    def of(cls, reminder: BalanceReminder) -> BillingReminderModel:
        return cls(
            id=reminder.id,
            invoice_id=reminder.invoice_id,
            contact_id=reminder.contact_id,
            day=reminder.day,
            status=reminder.status,
            sent_at=reminder.sent_at,
            owed_cents=reminder.owed_cents,
        )


class BillingRemindersResponse(BaseModel):
    reminders: list[BillingReminderModel]


# ---- a patient's account -----------------------------------------------------------------


@router.get("/accounts/{contact_id}/aging", **SEE)
async def get_billing_account_aging(contact_id: UUID, client: Client) -> BillingAgingResponse:
    return BillingAgingResponse.of(await client.statements.aging(client.tenant_id, contact_id))


@router.post("/accounts/{contact_id}/apply-credit", **PAYMENTS)
async def apply_billing_account_credit(
    contact_id: UUID, client: Client
) -> BillingCreditAppliedResponse:
    applied = await client.statements.apply_credit(client.tenant_id, client.user_id, contact_id)
    return BillingCreditAppliedResponse(applied_cents=applied)


@router.get("/statement-prints", **SEE)
async def list_billing_statement_prints(
    client: Client, contact_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> BillingStatementPrintsResponse:
    found, total = await client.statements.prints(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingStatementPrintsResponse(
        prints=[BillingStatementPrintModel.of(p) for p in found], total=total
    )


@router.post("/invoices/{invoice_id}/print", **PAYMENTS)
async def print_billing_statement(invoice_id: UUID, client: Client) -> BillingStatementPrintModel:
    printed = await client.statements.print_statement(client.tenant_id, client.user_id, invoice_id)
    return BillingStatementPrintModel.of(printed)


@router.get("/invoices/{invoice_id}/statement-detail", **SEE)
async def get_billing_statement_detail(
    invoice_id: UUID, client: Client
) -> BillingStatementDetailModel | None:
    found = await client.statements.detail(client.tenant_id, invoice_id)
    return BillingStatementDetailModel.of(found) if found is not None else None


@router.get("/reminders", **SEE)
async def list_billing_reminders(
    client: Client, contact_id: UUID | None = None, invoice_id: UUID | None = None
) -> BillingRemindersResponse:
    found = await client.statements.reminders(
        client.tenant_id, contact_id=contact_id, invoice_id=invoice_id
    )
    return BillingRemindersResponse(reminders=[BillingReminderModel.of(r) for r in found])


# ---- cycles and runs ---------------------------------------------------------------------


@router.get("/statement-cycles", **SEE)
async def list_billing_statement_cycles(client: Client) -> BillingStatementCyclesResponse:
    found = await client.statements.cycles(client.tenant_id)
    return BillingStatementCyclesResponse(cycles=[BillingStatementCycleModel.of(c) for c in found])


async def _save_cycle(
    client: BillingClient, cycle_id: UUID | None, body: BillingStatementCycleBody
) -> BillingStatementCycleModel:
    saved = await client.statements.save_cycle(
        client.tenant_id,
        client.user_id,
        cycle_id=cycle_id,
        name=body.name,
        day_of_month=body.day_of_month,
        minimum_cents=body.minimum_cents,
        max_statements=body.max_statements,
        due_in_days=body.due_in_days,
        message=body.message,
        disclaimer=body.disclaimer,
        active=body.active,
    )
    return BillingStatementCycleModel.of(saved)


@router.post("/statement-cycles", **SETTINGS)
async def add_billing_statement_cycle(
    body: BillingStatementCycleBody, client: Client
) -> BillingStatementCycleModel:
    return await _save_cycle(client, None, body)


@router.put("/statement-cycles/{cycle_id}", **SETTINGS)
async def change_billing_statement_cycle(
    cycle_id: UUID, body: BillingStatementCycleBody, client: Client
) -> BillingStatementCycleModel:
    return await _save_cycle(client, cycle_id, body)


@router.post("/statement-cycles/{cycle_id}/runs", **PAYMENTS)
async def prepare_billing_statement_run(
    cycle_id: UUID, client: Client
) -> BillingStatementRunResponse:
    view = await client.statements.prepare_run(client.tenant_id, client.user_id, cycle_id)
    return BillingStatementRunResponse.of(view)


@router.get("/statement-runs", **SEE)
async def list_billing_statement_runs(
    client: Client, limit: Limit = 50, offset: Offset = 0
) -> BillingStatementRunsResponse:
    found, total = await client.statements.runs(client.tenant_id, limit=limit, offset=offset)
    return BillingStatementRunsResponse(
        runs=[BillingStatementRunModel.of(r) for r in found], total=total
    )


@router.get("/statement-runs/{run_id}", **SEE)
async def get_billing_statement_run(run_id: UUID, client: Client) -> BillingStatementRunResponse:
    return BillingStatementRunResponse.of(await client.statements.run(client.tenant_id, run_id))


@router.post("/statement-runs/{run_id}/send", **PAYMENTS)
async def send_billing_statement_run(run_id: UUID, client: Client) -> BillingStatementRunResponse:
    view = await client.statements.send_run(client.tenant_id, client.user_id, run_id)
    return BillingStatementRunResponse.of(view)


# ---- facility invoices -------------------------------------------------------------------


@router.get("/facility-invoices", **SEE)
async def list_billing_facility_invoices(
    client: Client,
    facility_id: UUID | None = None,
    contact_id: UUID | None = None,
    status: Literal["open", "paid", "void"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingFacilityInvoicesResponse:
    found, total = await client.statements.facility_invoices(
        client.tenant_id,
        facility_id=facility_id,
        contact_id=contact_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return BillingFacilityInvoicesResponse(
        invoices=[BillingFacilityInvoiceModel.of(i) for i in found], total=total
    )


@router.get("/facility-invoices/{invoice_id}", **SEE)
async def get_billing_facility_invoice(
    invoice_id: UUID, client: Client
) -> BillingFacilityInvoiceResponse:
    return BillingFacilityInvoiceResponse.of(
        await client.statements.facility_invoice(client.tenant_id, invoice_id)
    )


@router.post("/facility-invoices", **PAYMENTS)
async def add_billing_facility_invoice(
    body: BillingFacilityInvoiceBody, client: Client
) -> BillingFacilityInvoiceResponse:
    view = await client.statements.create_facility_invoice(
        client.tenant_id,
        client.user_id,
        facility_id=body.facility_id,
        charge_ids=body.charge_ids,
        due_in_days=body.due_in_days,
        note=body.note,
    )
    return BillingFacilityInvoiceResponse.of(view)


@router.post("/facility-invoices/{invoice_id}/payments", **PAYMENTS)
async def record_billing_facility_payment(
    invoice_id: UUID, body: BillingFacilityPaymentBody, client: Client
) -> BillingFacilityInvoiceResponse:
    view = await client.statements.record_facility_payment(
        client.tenant_id,
        client.user_id,
        invoice_id,
        amount_cents=body.amount_cents,
        reference=body.reference,
        received_on=body.received_on,
    )
    return BillingFacilityInvoiceResponse.of(view)


@router.post("/facility-invoices/{invoice_id}/void", **PAYMENTS)
async def void_billing_facility_invoice(
    invoice_id: UUID, body: BillingVoidBody, client: Client
) -> BillingFacilityInvoiceResponse:
    view = await client.statements.void_facility_invoice(
        client.tenant_id, client.user_id, invoice_id, reason=body.reason
    )
    return BillingFacilityInvoiceResponse.of(view)

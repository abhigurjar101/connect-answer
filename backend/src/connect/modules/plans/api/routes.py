"""Billing routes: `/admin/billing/...` for staff and `/tenants/{id}/billing` for a
tenant's own administrators."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.plans.api.dependencies import (
    ClientBilling,
    ClientEmployees,
    StaffBilling,
    get_client_billing,
    get_client_employees,
    get_staff_billing,
)
from connect.modules.plans.application.billing import Account, InvoiceRow, SwitchedEmployee
from connect.modules.plans.application.hiring import Offer
from connect.modules.plans.domain.billing import Card, Invoice, Plan, Subscription
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import BILLING_ACCOUNT, BILLING_EMPLOYEES, Level

SEE_BILLING = needs(BILLING_ACCOUNT, Level.READ)
CHANGE_BILLING = needs(BILLING_ACCOUNT, Level.WRITE)
SEE_EMPLOYEES = needs(BILLING_EMPLOYEES, Level.READ)
CHANGE_EMPLOYEES = needs(BILLING_EMPLOYEES, Level.WRITE)

staff_router = APIRouter(prefix="/admin/billing", tags=["billing"])
client_router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing"])
employees_router = APIRouter(prefix="/tenants/{tenant_id}/ai-employees", tags=["ai-employees"])

Staff = Annotated[StaffBilling, Depends(get_staff_billing)]
Client = Annotated[ClientBilling, Depends(get_client_billing)]


class PlanResponse(BaseModel):
    id: UUID
    key: str
    name: str
    description: str
    monthly_price_cents: int
    trial_days: int
    active: bool
    # "organization", or "employee" for the monthly price of one AI employee.
    kind: str

    @classmethod
    def of(cls, plan: Plan) -> PlanResponse:
        return cls(
            id=plan.id,
            kind=plan.kind,
            key=plan.key,
            name=plan.name,
            description=plan.description,
            monthly_price_cents=plan.monthly_price_cents,
            trial_days=plan.trial_days,
            active=plan.active,
        )


class SubscriptionResponse(BaseModel):
    plan_id: UUID
    plan_name: str
    status: str
    monthly_price_cents: int
    started_at: datetime
    trial_ends_at: datetime | None
    next_charge_at: datetime
    retry_at: datetime | None
    failed_attempts: int
    canceled_at: datetime | None

    @classmethod
    def of(cls, item: Subscription) -> SubscriptionResponse:
        return cls(
            plan_id=item.plan_id,
            plan_name=item.plan_name,
            status=item.status,
            monthly_price_cents=item.monthly_price_cents,
            started_at=item.started_at,
            trial_ends_at=item.trial_ends_at,
            next_charge_at=item.next_charge_at,
            retry_at=item.retry_at,
            failed_attempts=item.failed_attempts,
            canceled_at=item.canceled_at,
        )


class CardResponse(BaseModel):
    """What we show of a card. FluidPay's ids for it stay on the server."""

    brand: str
    last4: str
    expires: str
    updated_at: datetime

    @classmethod
    def of(cls, card: Card) -> CardResponse:
        return cls(
            brand=card.brand, last4=card.last4, expires=card.expires, updated_at=card.updated_at
        )


class InvoiceResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    tenant_name: str
    plan_name: str
    amount_cents: int
    period_start: datetime
    period_end: datetime
    status: str
    attempts: int
    failure: str
    transaction_id: str
    created_at: datetime
    paid_at: datetime | None

    @classmethod
    def of(cls, invoice: Invoice, *, tenant_name: str = "") -> InvoiceResponse:
        return cls(
            id=invoice.id,
            tenant_id=invoice.tenant_id,
            tenant_name=tenant_name,
            plan_name=invoice.plan_name,
            amount_cents=invoice.amount_cents,
            period_start=invoice.period_start,
            period_end=invoice.period_end,
            status=invoice.status,
            attempts=invoice.attempts,
            failure=invoice.failure,
            transaction_id=invoice.transaction_id,
            created_at=invoice.created_at,
            paid_at=invoice.paid_at,
        )

    @classmethod
    def of_row(cls, row: InvoiceRow) -> InvoiceResponse:
        return cls.of(row.invoice, tenant_name=row.tenant.name if row.tenant else "")


class AccountResponse(BaseModel):
    tenant_id: UUID
    tenant_name: str
    tenant_code: str
    lifecycle_status: str
    subscription: SubscriptionResponse | None
    card: CardResponse | None

    @classmethod
    def of(cls, account: Account) -> AccountResponse:
        return cls(
            tenant_id=account.tenant.tenant_id,
            tenant_name=account.tenant.name,
            tenant_code=account.tenant.code,
            lifecycle_status=account.tenant.lifecycle_status,
            subscription=SubscriptionResponse.of(account.subscription)
            if account.subscription
            else None,
            card=CardResponse.of(account.card) if account.card else None,
        )


class AccountPageResponse(BaseModel):
    items: list[AccountResponse]
    total: int


class InvoicePageResponse(BaseModel):
    items: list[InvoiceResponse]
    total: int


class PlanBody(BaseModel):
    name: str = Field(max_length=100)
    description: str = Field(default="", max_length=400)
    monthly_price_cents: int = Field(ge=0)
    trial_days: int = Field(ge=0)
    active: bool
    reason: str = Field(max_length=600)


class SetPlanBody(BaseModel):
    plan_id: UUID
    reason: str = Field(max_length=600)


class ReasonBody(BaseModel):
    reason: str = Field(max_length=600)


class SettleBody(BaseModel):
    paid: bool
    reason: str = Field(max_length=600)


class SwitchedEmployeeResponse(BaseModel):
    """An AI employee Connect Answer switches on for a client."""

    key: str
    name: str
    role: str
    summary: str
    on: bool
    since: datetime | None

    @classmethod
    def of(cls, item: SwitchedEmployee) -> SwitchedEmployeeResponse:
        return cls(
            key=item.employee.key,
            name=item.employee.name,
            role=item.employee.role,
            summary=item.employee.summary,
            on=item.on,
            since=item.subscription.started_at if item.subscription and item.on else None,
        )


class SwitchEmployeeBody(BaseModel):
    on: bool
    reason: str = Field(max_length=600)


# Staff


@staff_router.get("/plans")
async def list_plans(staff: Staff) -> list[PlanResponse]:
    return [PlanResponse.of(item) for item in await staff.desk.plans(staff.actor)]


@staff_router.put("/plans/{plan_id}")
async def update_plan(plan_id: UUID, body: PlanBody, staff: Staff) -> PlanResponse:
    """Change a plan's name, price, trial, or whether it can be chosen. Organizations
    already on the plan keep their price."""
    return PlanResponse.of(
        await staff.desk.update_plan(
            staff.actor,
            plan_id,
            name=body.name,
            description=body.description,
            monthly_price_cents=body.monthly_price_cents,
            trial_days=body.trial_days,
            active=body.active,
            reason=body.reason,
        )
    )


@staff_router.get("/accounts")
async def list_accounts(
    staff: Staff,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AccountPageResponse:
    """One page of organizations with their plan, status, and card."""
    page = await staff.desk.accounts(staff.actor, query=q, limit=limit, offset=offset)
    return AccountPageResponse(
        items=[AccountResponse.of(item) for item in page.items], total=page.total
    )


@staff_router.put("/accounts/{tenant_id}/plan")
async def set_plan(tenant_id: UUID, body: SetPlanBody, staff: Staff) -> SubscriptionResponse:
    return SubscriptionResponse.of(
        await staff.desk.set_plan(staff.actor, tenant_id, plan_id=body.plan_id, reason=body.reason)
    )


@staff_router.post("/accounts/{tenant_id}/cancel")
async def cancel_subscription(
    tenant_id: UUID, body: ReasonBody, staff: Staff
) -> SubscriptionResponse:
    return SubscriptionResponse.of(
        await staff.desk.cancel(staff.actor, tenant_id, reason=body.reason)
    )


@staff_router.get("/accounts/{tenant_id}/employees")
async def list_switched_employees(tenant_id: UUID, staff: Staff) -> list[SwitchedEmployeeResponse]:
    """The AI employees that are switched on from the admin portal, for one organization."""
    return [
        SwitchedEmployeeResponse.of(item)
        for item in await staff.desk.employees(staff.actor, tenant_id)
    ]


@staff_router.put("/accounts/{tenant_id}/employees/{employee_key}")
async def switch_employee(
    tenant_id: UUID, employee_key: str, body: SwitchEmployeeBody, staff: Staff
) -> list[SwitchedEmployeeResponse]:
    """Switch an AI employee on or off for one organization. Nothing is charged."""
    return [
        SwitchedEmployeeResponse.of(item)
        for item in await staff.desk.switch_employee(
            staff.actor, tenant_id, employee_key, on=body.on, reason=body.reason
        )
    ]


@staff_router.post("/accounts/{tenant_id}/retry")
async def retry_charge(tenant_id: UUID, body: ReasonBody, staff: Staff) -> SubscriptionResponse:
    """Queue a past-due subscription for the next charge run. It does not charge now."""
    return SubscriptionResponse.of(
        await staff.desk.retry(staff.actor, tenant_id, reason=body.reason)
    )


@staff_router.get("/invoices")
async def list_invoices(
    staff: Staff,
    status: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InvoicePageResponse:
    page = await staff.desk.invoices(staff.actor, status=status or None, limit=limit, offset=offset)
    return InvoicePageResponse(
        items=[InvoiceResponse.of_row(item) for item in page.items], total=page.total
    )


@staff_router.post("/invoices/{invoice_id}/settle")
async def settle_invoice(invoice_id: UUID, body: SettleBody, staff: Staff) -> InvoiceResponse:
    """Record the real result of a charge we lost track of, after checking FluidPay."""
    return InvoiceResponse.of(
        await staff.desk.settle(staff.actor, invoice_id, paid=body.paid, reason=body.reason)
    )


# A tenant's own administrators


class CardFormResponse(BaseModel):
    """What the browser needs to show FluidPay's card form. `enabled` is false until
    card payments are set up."""

    enabled: bool
    public_key: str
    url: str


class BillingOverviewResponse(BaseModel):
    subscription: SubscriptionResponse | None
    card: CardResponse | None
    invoices: list[InvoiceResponse]
    card_form: CardFormResponse


class CardTokenBody(BaseModel):
    token: str = Field(min_length=1, max_length=200)


async def _overview(client: Client) -> BillingOverviewResponse:
    overview = await client.billing.overview(client.tenant_id, administrator=client.administrator)
    key = client.runtime.card_form_key
    return BillingOverviewResponse(
        subscription=SubscriptionResponse.of(overview.subscription)
        if overview.subscription
        else None,
        card=CardResponse.of(overview.card) if overview.card else None,
        invoices=[
            InvoiceResponse.of(item, tenant_name=client.organization) for item in overview.invoices
        ],
        card_form=CardFormResponse(
            enabled=bool(key), public_key=key, url=client.runtime.card_form_url
        ),
    )


@client_router.get("", **SEE_BILLING)
async def billing_overview(client: Client) -> BillingOverviewResponse:
    return await _overview(client)


@client_router.put("/card", **CHANGE_BILLING)
async def save_card(body: CardTokenBody, client: Client) -> BillingOverviewResponse:
    """Keep a card for the monthly charge. `token` comes from FluidPay's card form; the
    card number itself is never sent to this API."""
    await client.billing.save_card(
        client.tenant_id,
        administrator=client.administrator,
        by=client.user_id,
        email=client.email,
        organization=client.organization,
        token=body.token,
    )
    return await _overview(client)


# AI employees an organization hires for itself


def _shown_price(offer: Offer, complimentary: bool) -> int | None:
    """What this person pays each month: the price fixed when it was hired, nothing for
    someone who hires at no charge, otherwise the list price."""
    if offer.employee.by_admin:
        return None
    if offer.hired and offer.subscription is not None:
        return offer.subscription.monthly_price_cents
    if offer.plan is None:
        return None
    return 0 if complimentary else offer.plan.monthly_price_cents


class EmployeeResponse(BaseModel):
    """One AI employee, with its price and whether this organization has hired it."""

    key: str
    name: str
    role: str
    summary: str
    points: list[str]
    notice: str
    available: bool
    # True when Connect Answer switches it on for the client. It has no price here and
    # the client can neither hire nor cancel it.
    by_admin: bool
    # None when it has no price yet and so cannot be hired.
    monthly_price_cents: int | None
    # Days of free trial a first hire gets. 0 means the first month is charged at once.
    trial_days: int
    can_hire: bool
    hired: bool
    # "", or the subscription's status: trialing, active, past_due, canceled.
    status: str
    next_charge_at: datetime | None

    @classmethod
    def of(cls, offer: Offer, *, complimentary: bool = False) -> EmployeeResponse:
        employee, plan, subscription = offer.employee, offer.plan, offer.subscription
        return cls(
            key=employee.key,
            name=employee.name,
            role=employee.role,
            summary=employee.summary,
            points=list(employee.points),
            notice=employee.notice,
            available=employee.available,
            by_admin=employee.by_admin,
            monthly_price_cents=_shown_price(offer, complimentary),
            # A trial is for a first hire only.
            trial_days=plan.trial_days
            if plan and subscription is None and not complimentary
            else 0,
            can_hire=offer.can_hire,
            hired=offer.hired,
            status=subscription.status if subscription else "",
            next_charge_at=subscription.next_charge_at
            if subscription and offer.hired and not employee.by_admin
            else None,
        )


class TeamResponse(BaseModel):
    setup_complete: bool
    can_manage: bool
    # True when this person hires AI employees at no charge.
    complimentary: bool
    employees: list[EmployeeResponse]
    card: CardResponse | None
    card_form: CardFormResponse


class HireResponse(BaseModel):
    hired: bool
    # Why it did not go through, in words for the customer. Empty when it did.
    message: str
    team: TeamResponse


Employees = Annotated[ClientEmployees, Depends(get_client_employees)]


async def _team(client: Employees) -> TeamResponse:
    team = await client.desk.team(client.tenant_id, setup_complete=client.setup_complete)
    key = client.runtime.card_form_key
    return TeamResponse(
        setup_complete=team.setup_complete,
        can_manage=client.administrator,
        complimentary=client.complimentary,
        employees=[
            EmployeeResponse.of(offer, complimentary=client.complimentary) for offer in team.offers
        ],
        card=CardResponse.of(team.card) if team.card else None,
        card_form=CardFormResponse(
            enabled=bool(key), public_key=key, url=client.runtime.card_form_url
        ),
    )


@employees_router.get("", **SEE_EMPLOYEES)
async def list_ai_employees(client: Employees) -> TeamResponse:
    """The AI employees this organization can hire, with prices, and the ones it has."""
    return await _team(client)


@employees_router.post("/{employee_key}/hire", **CHANGE_EMPLOYEES)
async def hire_ai_employee(employee_key: str, client: Employees) -> HireResponse:
    """Start paying for an AI employee with the card on file. Without a free trial the
    first month is charged now, and `hired` is true only if the charge was approved."""
    result = await client.desk.hire(
        client.tenant_id,
        employee_key,
        administrator=client.administrator,
        setup_complete=client.setup_complete,
        complimentary=client.complimentary,
    )
    return HireResponse(hired=result.hired, message=result.message, team=await _team(client))


@employees_router.post("/{employee_key}/cancel", **CHANGE_EMPLOYEES)
async def cancel_ai_employee(employee_key: str, client: Employees) -> TeamResponse:
    """Stop paying for an AI employee. Access ends now. Nothing is refunded."""
    await client.desk.cancel(client.tenant_id, employee_key, administrator=client.administrator)
    return await _team(client)

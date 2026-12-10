"""Billing use cases: what staff do in the admin portal and what a tenant's administrator
does on their own billing page. Every staff change needs a reason and is audited."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from connect.integrations.ports import Payments
from connect.modules.plans.application.ports import (
    AuditRecorder,
    CardStore,
    InvoiceStore,
    PlanStore,
    SubscriptionStore,
)
from connect.modules.plans.domain.billing import (
    Card,
    Invoice,
    Plan,
    Subscription,
    add_month,
    clean_reason,
    format_money,
    validate_plan,
)
from connect.modules.plans.domain.employees import CATALOG, Employee, find_employee
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.tenancy.directory import TenantCatalog, TenantLabel

MAX_PAGE_SIZE = 100
INVOICE_STATUSES: frozenset[str] = frozenset({"charging", "paid", "failed", "uncertain", "void"})


@dataclass(frozen=True, slots=True)
class BillingActor:
    user_id: UUID
    email: str
    permissions: frozenset[str]

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise PermissionDeniedError("your staff role does not allow this")


@dataclass(frozen=True, slots=True)
class Account:
    tenant: TenantLabel
    subscription: Subscription | None
    card: Card | None


@dataclass(frozen=True, slots=True)
class SwitchedEmployee:
    """An AI employee Connect Answer switches on for a client, and whether it is on."""

    employee: Employee
    subscription: Subscription | None

    @property
    def on(self) -> bool:
        return self.subscription is not None and self.subscription.gives_access


@dataclass(frozen=True, slots=True)
class AccountPage:
    items: list[Account]
    total: int


@dataclass(frozen=True, slots=True)
class InvoiceRow:
    invoice: Invoice
    tenant: TenantLabel | None


@dataclass(frozen=True, slots=True)
class InvoicePage:
    items: list[InvoiceRow]
    total: int


def _page(limit: int, offset: int) -> tuple[int, int]:
    return min(max(limit, 1), MAX_PAGE_SIZE), max(offset, 0)


class BillingDesk:
    """Staff side."""

    def __init__(
        self,
        *,
        plans: PlanStore,
        subscriptions: SubscriptionStore,
        cards: CardStore,
        invoices: InvoiceStore,
        tenants: TenantCatalog,
        audit: AuditRecorder,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._plans = plans
        self._subscriptions = subscriptions
        self._cards = cards
        self._invoices = invoices
        self._tenants = tenants
        self._audit = audit
        self._clock = clock or utcnow

    # Plans

    async def plans(self, actor: BillingActor) -> list[Plan]:
        actor.require("billing.read")
        return await self._plans.list()

    async def update_plan(
        self,
        actor: BillingActor,
        plan_id: UUID,
        *,
        name: str,
        description: str,
        monthly_price_cents: int,
        trial_days: int,
        active: bool,
        reason: str,
    ) -> Plan:
        """Change a plan. Existing subscriptions keep the price they were given."""
        actor.require("billing.manage")
        why = clean_reason(reason)
        plan = await self._plans.get(plan_id)
        if plan is None:
            raise NotFoundError("plan not found")
        cleaned = validate_plan(
            name=name,
            description=description,
            monthly_price_cents=monthly_price_cents,
            trial_days=trial_days,
        )
        updated = replace(
            plan,
            name=cleaned,
            description=description.strip(),
            monthly_price_cents=monthly_price_cents,
            trial_days=trial_days,
            active=active,
        )
        now = self._clock()
        await self._plans.save(updated, now=now)
        await self._record(
            actor,
            action="billing.plan_updated",
            tenant_id=None,
            subject=f"{'AI employee ' if updated.kind == 'employee' else ''}{updated.name}: "
            f"{format_money(updated.monthly_price_cents)} a month, "
            f"{updated.trial_days} trial days, {'active' if updated.active else 'retired'}",
            reason=why,
            now=now,
        )
        return updated

    # Accounts

    async def accounts(
        self, actor: BillingActor, *, query: str, limit: int, offset: int
    ) -> AccountPage:
        """One page of organizations with the plan and card each has, if any."""
        actor.require("billing.read")
        size, start = _page(limit, offset)
        tenants, total = await self._tenants.page(query=query.strip(), limit=size, offset=start)
        ids = [item.tenant_id for item in tenants]
        subscriptions = await self._subscriptions.for_tenants(ids)
        cards = await self._cards.for_tenants(ids)
        return AccountPage(
            items=[
                Account(
                    tenant=item,
                    subscription=subscriptions.get(item.tenant_id),
                    card=cards.get(item.tenant_id),
                )
                for item in tenants
            ],
            total=total,
        )

    async def set_plan(
        self, actor: BillingActor, tenant_id: UUID, *, plan_id: UUID, reason: str
    ) -> Subscription:
        """Put an organization on a plan.

        A first subscription starts with the plan's trial. Changing the plan of a running
        subscription takes effect at the next charge; nothing is charged or refunded for
        the part-month. Setting a plan on a canceled subscription restarts it now.
        """
        actor.require("billing.manage")
        why = clean_reason(reason)
        tenant = await self._tenant(tenant_id)
        if tenant.lifecycle_status == "archived":
            raise ConflictError("this organization is archived")
        plan = await self._plans.get(plan_id)
        if plan is None:
            raise NotFoundError("plan not found")
        if plan.kind != "organization":
            raise ConflictError(
                "this is the price of an AI employee. The organization hires it for itself"
            )
        if not plan.active:
            raise ConflictError("this plan is retired. Choose an active plan")
        now = self._clock()
        current = await self._subscriptions.get(tenant_id)
        if current is None:
            trial_ends = now + timedelta(days=plan.trial_days) if plan.trial_days else None
            updated = Subscription(
                tenant_id=tenant_id,
                plan_id=plan.id,
                plan_name=plan.name,
                status="trialing" if trial_ends else "active",
                monthly_price_cents=plan.monthly_price_cents,
                started_at=now,
                trial_ends_at=trial_ends,
                next_charge_at=trial_ends or now,
                retry_at=None,
                failed_attempts=0,
                last_attempt_at=None,
                canceled_at=None,
            )
        elif current.status == "canceled":
            updated = replace(
                current,
                plan_id=plan.id,
                plan_name=plan.name,
                status="active",
                monthly_price_cents=plan.monthly_price_cents,
                next_charge_at=now,
                retry_at=None,
                failed_attempts=0,
                canceled_at=None,
            )
        else:
            updated = replace(
                current,
                plan_id=plan.id,
                plan_name=plan.name,
                monthly_price_cents=plan.monthly_price_cents,
            )
        await self._subscriptions.save(updated, now=now)
        await self._record(
            actor,
            action="billing.plan_set",
            tenant_id=tenant_id,
            subject=f"{tenant.name} ({tenant.code}): {plan.name} at "
            f"{format_money(plan.monthly_price_cents)} a month",
            reason=why,
            now=now,
        )
        return updated

    async def cancel(self, actor: BillingActor, tenant_id: UUID, *, reason: str) -> Subscription:
        """Stop charging an organization. It does not close the organization."""
        actor.require("billing.manage")
        why = clean_reason(reason)
        tenant = await self._tenant(tenant_id)
        current = await self._subscription(tenant_id)
        if current.status == "canceled":
            raise ConflictError("this subscription is already canceled")
        now = self._clock()
        updated = replace(current, status="canceled", canceled_at=now, retry_at=None)
        await self._subscriptions.save(updated, now=now)
        await self._record(
            actor,
            action="billing.canceled",
            tenant_id=tenant_id,
            subject=f"{tenant.name} ({tenant.code}): {current.plan_name}",
            reason=why,
            now=now,
        )
        return updated

    async def retry(self, actor: BillingActor, tenant_id: UUID, *, reason: str) -> Subscription:
        """Ask for a past-due subscription to be charged again on the next run."""
        actor.require("billing.manage")
        why = clean_reason(reason)
        tenant = await self._tenant(tenant_id)
        current = await self._subscription(tenant_id)
        if current.status != "past_due":
            raise ConflictError("only a past-due subscription can be retried")
        now = self._clock()
        updated = replace(current, retry_at=now)
        await self._subscriptions.save(updated, now=now)
        await self._record(
            actor,
            action="billing.retry_requested",
            tenant_id=tenant_id,
            subject=f"{tenant.name} ({tenant.code})",
            reason=why,
            now=now,
        )
        return updated

    # AI employees switched on for a client

    async def employees(self, actor: BillingActor, tenant_id: UUID) -> list[SwitchedEmployee]:
        """The AI employees that are switched on from here, for one organization."""
        actor.require("billing.read")
        await self._tenant(tenant_id)
        held = {item.item: item for item in await self._subscriptions.employees(tenant_id)}
        return [
            SwitchedEmployee(employee=employee, subscription=held.get(employee.key))
            for employee in CATALOG
            if employee.by_admin
        ]

    async def switch_employee(
        self, actor: BillingActor, tenant_id: UUID, key: str, *, on: bool, reason: str
    ) -> list[SwitchedEmployee]:
        """Switch an AI employee on or off for one organization. Nothing is charged here:
        what the client pays for it is agreed with that client outside this system."""
        actor.require("billing.manage")
        why = clean_reason(reason)
        tenant = await self._tenant(tenant_id)
        employee = find_employee(key)
        if employee is None or not employee.by_admin:
            raise NotFoundError("AI employee not found")
        if not employee.available:
            raise ConflictError(f"{employee.name} is not ready yet")
        current = await self._subscriptions.get(tenant_id, employee.key)
        is_on = current is not None and current.gives_access
        if is_on == on:
            raise ConflictError(
                f"{employee.name} is already switched {'on' if on else 'off'} for this organization"
            )
        now = self._clock()
        if on:
            plan = await self._plans.by_key(employee.key)
            if plan is None or plan.kind != "employee":
                raise ConflictError(f"{employee.name} has no plan row; run the migrations")
            await self._subscriptions.save(
                Subscription(
                    tenant_id=tenant_id,
                    plan_id=plan.id,
                    plan_name=f"{employee.name} ({employee.role})",
                    status="active",
                    # Fixed at zero, so the monthly run moves it on without an invoice.
                    monthly_price_cents=0,
                    started_at=now,
                    trial_ends_at=None,
                    next_charge_at=now,
                    retry_at=None,
                    failed_attempts=0,
                    last_attempt_at=None,
                    canceled_at=None,
                    item=employee.key,
                ),
                now=now,
            )
        else:
            assert current is not None
            await self._subscriptions.save(
                replace(current, status="canceled", canceled_at=now, retry_at=None), now=now
            )
        await self._record(
            actor,
            action="employee.switched_on" if on else "employee.switched_off",
            tenant_id=tenant_id,
            subject=f"{tenant.name} ({tenant.code}): {employee.name}",
            reason=why,
            now=now,
        )
        return await self.employees(actor, tenant_id)

    # Invoices

    async def invoices(
        self, actor: BillingActor, *, status: str | None, limit: int, offset: int
    ) -> InvoicePage:
        actor.require("billing.read")
        if status is not None and status not in INVOICE_STATUSES:
            raise ValidationError("unknown invoice status")
        size, start = _page(limit, offset)
        found = await self._invoices.list(tenant_id=None, status=status, limit=size, offset=start)
        labels = await self._tenants.describe(list({item.tenant_id for item in found}))
        return InvoicePage(
            items=[InvoiceRow(invoice=item, tenant=labels.get(item.tenant_id)) for item in found],
            total=await self._invoices.count(tenant_id=None, status=status),
        )

    async def settle(
        self, actor: BillingActor, invoice_id: UUID, *, paid: bool, reason: str
    ) -> Invoice:
        """Close an invoice whose charge has an unknown result, after staff looked it up
        in FluidPay. Nothing is charged here."""
        actor.require("billing.manage")
        why = clean_reason(reason)
        invoice = await self._invoices.get(invoice_id)
        if invoice is None:
            raise NotFoundError("invoice not found")
        if invoice.status not in ("uncertain", "charging"):
            raise ConflictError("this invoice has a known result")
        now = self._clock()
        subscription = await self._subscriptions.get(invoice.tenant_id, invoice.item)
        if paid:
            updated = replace(invoice, status="paid", paid_at=now, failure="")
            if subscription and subscription.next_charge_at == invoice.period_start:
                await self._subscriptions.save(
                    replace(
                        subscription,
                        status="active"
                        if subscription.status != "canceled"
                        else subscription.status,
                        next_charge_at=add_month(invoice.period_start),
                        retry_at=None,
                        failed_attempts=0,
                    ),
                    now=now,
                )
        else:
            updated = replace(
                invoice, status="failed", failure="Staff confirmed the charge did not go through."
            )
            if subscription and subscription.status in ("trialing", "active"):
                await self._subscriptions.save(
                    replace(subscription, status="past_due", retry_at=now), now=now
                )
        await self._invoices.save(updated)
        tenant = (await self._tenants.describe([invoice.tenant_id])).get(invoice.tenant_id)
        await self._record(
            actor,
            action="billing.invoice_settled_paid" if paid else "billing.invoice_settled_failed",
            tenant_id=invoice.tenant_id,
            subject=f"{tenant.name if tenant else invoice.tenant_id}: "
            f"{format_money(invoice.amount_cents)} for {invoice.period_start:%d %b %Y}",
            reason=why,
            now=now,
        )
        return updated

    async def _tenant(self, tenant_id: UUID) -> TenantLabel:
        tenant = (await self._tenants.describe([tenant_id])).get(tenant_id)
        if tenant is None:
            raise NotFoundError("tenant not found")
        return tenant

    async def _subscription(self, tenant_id: UUID) -> Subscription:
        current = await self._subscriptions.get(tenant_id)
        if current is None:
            raise NotFoundError("this organization has no subscription")
        return current

    async def _record(
        self,
        actor: BillingActor,
        *,
        action: str,
        tenant_id: UUID | None,
        subject: str,
        reason: str,
        now: datetime,
    ) -> None:
        await self._audit.record(
            actor_id=actor.user_id,
            actor_email=actor.email,
            action=action,
            tenant_id=tenant_id,
            subject=subject,
            reason=reason,
            now=now,
        )


@dataclass(frozen=True, slots=True)
class BillingOverview:
    subscription: Subscription | None
    card: Card | None
    invoices: list[Invoice]


class TenantBilling:
    """What a tenant's own people see and do. The caller has already checked that the
    person belongs to the tenant; `administrator` says whether they run it."""

    def __init__(
        self,
        *,
        subscriptions: SubscriptionStore,
        cards: CardStore,
        invoices: InvoiceStore,
        payments: Payments,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._subscriptions = subscriptions
        self._cards = cards
        self._invoices = invoices
        self._payments = payments
        self._clock = clock or utcnow

    async def overview(self, tenant_id: UUID, *, administrator: bool) -> BillingOverview:
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can see billing")
        return BillingOverview(
            subscription=await self._subscriptions.get(tenant_id),
            card=await self._cards.get(tenant_id),
            invoices=await self._invoices.list(
                tenant_id=tenant_id, status=None, limit=24, offset=0
            ),
        )

    async def save_card(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        by: UUID,
        email: str,
        organization: str,
        token: str,
    ) -> Card:
        """Keep the card FluidPay just tokenized as the one to charge. `token` comes from
        FluidPay's card form in the browser and is good for two minutes."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can change the card")
        cleaned = token.strip()
        if not cleaned or len(cleaned) > 200:
            raise ValidationError("the card could not be read. Enter it again")
        previous = await self._cards.get(tenant_id)
        saved = await asyncio.to_thread(
            self._payments.save_card, token=cleaned, description=organization, email=email
        )
        card = Card(
            tenant_id=tenant_id,
            customer_id=saved.customer_id,
            payment_method_id=saved.payment_method_id,
            brand=saved.brand,
            last4=saved.last4,
            expires=saved.expires,
            updated_at=self._clock(),
        )
        await self._cards.save(card, by=by)
        if previous is not None and previous.customer_id != card.customer_id:
            await asyncio.to_thread(self._payments.forget_card, customer_id=previous.customer_id)
        return card

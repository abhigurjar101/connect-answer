"""Hiring an AI employee: the list an organization chooses from, paying for one, and
stopping the payment.

An AI employee is paid for monthly, on top of the organization's own plan. The first
month is charged when it is hired, unless staff have switched a free trial on for that
employee. After that the hourly charge run bills it like any other subscription.

Hiring uses the same `Charger` as the monthly run, so the rule that keeps a customer
from being charged twice is the same one.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from connect.modules.plans.application.charging import Charger
from connect.modules.plans.application.ports import (
    CardStore,
    InvoiceStore,
    PlanStore,
    SubscriptionStore,
)
from connect.modules.plans.domain.billing import Card, Plan, Subscription
from connect.modules.plans.domain.employees import CATALOG, Employee, find_employee
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

SETUP_FIRST = "finish your organization setup first"
BY_ADMIN = "Connect Answer switches this AI employee on for you. Contact us."
UNCERTAIN = (
    "We could not confirm the payment. You will not be charged twice. Our team will "
    "check it and contact you."
)


@dataclass(frozen=True, slots=True)
class Offer:
    """One AI employee as an organization sees it."""

    employee: Employee
    # None when no price is set or staff have retired it: it cannot be hired.
    plan: Plan | None
    subscription: Subscription | None

    @property
    def can_hire(self) -> bool:
        return (
            self.employee.available
            and not self.employee.by_admin
            and self.plan is not None
            and not self.hired
        )

    @property
    def hired(self) -> bool:
        return self.subscription is not None and self.subscription.gives_access


@dataclass(frozen=True, slots=True)
class Team:
    offers: list[Offer]
    card: Card | None
    setup_complete: bool


@dataclass(frozen=True, slots=True)
class HireResult:
    hired: bool
    # What to tell the person: why it did not go through, or empty.
    message: str


class EmployeeDesk:
    """The caller has already checked that the person belongs to the tenant."""

    def __init__(
        self,
        *,
        plans: PlanStore,
        subscriptions: SubscriptionStore,
        cards: CardStore,
        invoices: InvoiceStore,
        charger: Charger,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._plans = plans
        self._subscriptions = subscriptions
        self._cards = cards
        self._invoices = invoices
        self._charger = charger
        self._clock = clock or utcnow

    async def team(self, tenant_id: UUID, *, setup_complete: bool) -> Team:
        hired = {item.item: item for item in await self._subscriptions.employees(tenant_id)}
        return Team(
            offers=[
                Offer(
                    employee=employee,
                    plan=await self._plan(employee.key),
                    subscription=hired.get(employee.key),
                )
                for employee in CATALOG
                if employee.kind == "employee"
            ],
            card=await self._cards.get(tenant_id),
            setup_complete=setup_complete,
        )

    async def has(self, tenant_id: UUID, key: str) -> bool:
        """Whether the organization has paid for this employee and may use it."""
        current = await self._subscriptions.get(tenant_id, key)
        return current is not None and current.gives_access

    async def hire(
        self,
        tenant_id: UUID,
        key: str,
        *,
        administrator: bool,
        setup_complete: bool,
        complimentary: bool = False,
    ) -> HireResult:
        """Start paying for an AI employee. With no trial, the first month is charged
        now and the employee is hired only if the charge is approved.

        `complimentary` hires it at no charge: no card is needed and nothing is ever
        billed for it. The caller decides who gets that, from a list in the settings.
        """
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can hire an AI employee")
        if not setup_complete:
            raise ConflictError(SETUP_FIRST)
        employee = find_employee(key)
        if employee is None:
            raise NotFoundError("AI employee not found")
        if employee.by_admin:
            raise ConflictError(BY_ADMIN)
        plan = await self._plan(employee.key)
        if not employee.available or plan is None:
            raise ConflictError(f"{employee.name} cannot be hired yet")
        current = await self._subscriptions.get(tenant_id, employee.key)
        if current is not None and current.gives_access:
            return HireResult(hired=True, message="")
        if complimentary:
            # The price is fixed at zero on the subscription, so the monthly run moves
            # it on each month without an invoice, whatever the list price becomes.
            plan = replace(plan, monthly_price_cents=0, trial_days=0)
        if plan.monthly_price_cents > 0 and await self._cards.get(tenant_id) is None:
            raise ValidationError("add a card first")

        now = self._clock()
        # A trial is given once. Hiring again after canceling is charged at once.
        if current is None and plan.trial_days > 0:
            trial_ends = now + timedelta(days=plan.trial_days)
            await self._subscriptions.save(
                self._new(tenant_id, employee, plan, now=now, trial_ends=trial_ends), now=now
            )
            return HireResult(hired=True, message="")

        # Saved as not yet paid, so a crash before the answer never gives access.
        pending = replace(
            self._new(tenant_id, employee, plan, now=now, trial_ends=None),
            status="past_due",
            started_at=current.started_at if current else now,
            # Marks this attempt, so the hourly run does not pick it up as "the customer
            # saved a new card since the last try".
            last_attempt_at=now,
        )
        await self._subscriptions.save(pending, now=now)
        outcome = await self._charger.charge(pending, now=now)
        if outcome == "paid" or (outcome == "skipped" and plan.monthly_price_cents == 0):
            return HireResult(hired=True, message="")
        if outcome == "failed":
            invoice = await self._invoices.for_period(tenant_id, now, employee.key)
            # Stop here. A declined hire is not retried days later behind the
            # customer's back: they fix the card and press Hire again.
            await self._subscriptions.save(
                replace(
                    pending,
                    status="canceled",
                    canceled_at=now,
                    retry_at=None,
                    last_attempt_at=now,
                ),
                now=now,
            )
            return HireResult(
                hired=False,
                message=invoice.failure
                if invoice and invoice.failure
                else "The card was declined.",
            )
        return HireResult(hired=False, message=UNCERTAIN)

    async def cancel(self, tenant_id: UUID, key: str, *, administrator: bool) -> Subscription:
        """Stop paying for an AI employee. Access ends now and nothing is refunded."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can cancel an AI employee")
        employee = find_employee(key)
        if employee is not None and employee.by_admin:
            raise ConflictError(BY_ADMIN)
        current = await self._subscriptions.get(tenant_id, key)
        if current is None or current.status == "canceled":
            raise ConflictError("this AI employee is not hired")
        now = self._clock()
        updated = replace(current, status="canceled", canceled_at=now, retry_at=None)
        await self._subscriptions.save(updated, now=now)
        return updated

    async def _plan(self, key: str) -> Plan | None:
        plan = await self._plans.by_key(key)
        if plan is None or plan.kind != "employee" or not plan.active:
            return None
        return plan

    @staticmethod
    def _new(
        tenant_id: UUID,
        employee: Employee,
        plan: Plan,
        *,
        now: datetime,
        trial_ends: datetime | None,
    ) -> Subscription:
        return Subscription(
            tenant_id=tenant_id,
            plan_id=plan.id,
            plan_name=f"{employee.name} ({employee.role})",
            status="trialing" if trial_ends else "active",
            monthly_price_cents=plan.monthly_price_cents,
            started_at=now,
            trial_ends_at=trial_ends,
            next_charge_at=trial_ends or now,
            retry_at=None,
            failed_attempts=0,
            last_attempt_at=None,
            canceled_at=None,
            item=employee.key,
        )

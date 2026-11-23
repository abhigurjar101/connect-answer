"""SQL storage for billing."""

from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from connect.modules.plans.domain.billing import (
    Card,
    Invoice,
    InvoiceStatus,
    Plan,
    PlanKind,
    Subscription,
    SubscriptionStatus,
)
from connect.modules.plans.infrastructure.models import (
    InvoiceRow,
    PaymentMethodRow,
    PlanRow,
    SubscriptionRow,
)


def _plan(row: PlanRow) -> Plan:
    return Plan(
        id=row.id,
        key=row.key,
        name=row.name,
        description=row.description,
        monthly_price_cents=row.monthly_price_cents,
        trial_days=row.trial_days,
        active=row.active,
        sort=row.sort,
        kind=cast(PlanKind, row.kind),
    )


def _subscription(row: SubscriptionRow) -> Subscription:
    return Subscription(
        tenant_id=row.tenant_id,
        plan_id=row.plan_id,
        plan_name=row.plan_name,
        status=cast(SubscriptionStatus, row.status),
        monthly_price_cents=row.monthly_price_cents,
        started_at=row.started_at,
        trial_ends_at=row.trial_ends_at,
        next_charge_at=row.next_charge_at,
        retry_at=row.retry_at,
        failed_attempts=row.failed_attempts,
        last_attempt_at=row.last_attempt_at,
        canceled_at=row.canceled_at,
        item=row.item,
    )


def _card(row: PaymentMethodRow) -> Card:
    return Card(
        tenant_id=row.tenant_id,
        customer_id=row.provider_customer_id,
        payment_method_id=row.provider_payment_method_id,
        brand=row.brand,
        last4=row.last4,
        expires=row.expires,
        updated_at=row.updated_at,
    )


def _invoice(row: InvoiceRow) -> Invoice:
    return Invoice(
        id=row.id,
        tenant_id=row.tenant_id,
        plan_name=row.plan_name,
        amount_cents=row.amount_cents,
        period_start=row.period_start,
        period_end=row.period_end,
        status=cast(InvoiceStatus, row.status),
        attempts=row.attempts,
        transaction_id=row.provider_transaction_id,
        failure=row.failure,
        created_at=row.created_at,
        last_attempt_at=row.last_attempt_at,
        paid_at=row.paid_at,
        item=row.item,
    )


class SqlPlanStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self) -> list[Plan]:
        rows = await self._session.scalars(select(PlanRow).order_by(PlanRow.sort, PlanRow.name))
        return [_plan(row) for row in rows]

    async def get(self, plan_id: UUID) -> Plan | None:
        row = await self._session.get(PlanRow, plan_id)
        return None if row is None else _plan(row)

    async def by_key(self, key: str) -> Plan | None:
        row = await self._session.scalar(
            select(PlanRow).where(PlanRow.key == key).execution_options(populate_existing=True)
        )
        return None if row is None else _plan(row)

    async def save(self, plan: Plan, *, now: datetime) -> None:
        row = await self._session.get(PlanRow, plan.id)
        if row is None:
            self._session.add(
                PlanRow(
                    id=plan.id,
                    key=plan.key,
                    name=plan.name,
                    description=plan.description,
                    monthly_price_cents=plan.monthly_price_cents,
                    trial_days=plan.trial_days,
                    active=plan.active,
                    sort=plan.sort,
                    kind=plan.kind,
                    updated_at=now,
                )
            )
        else:
            row.name = plan.name
            row.description = plan.description
            row.monthly_price_cents = plan.monthly_price_cents
            row.trial_days = plan.trial_days
            row.active = plan.active
            row.updated_at = now
        await self._session.flush()


class SqlSubscriptionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, item: str = "") -> Subscription | None:
        row = await self._session.scalar(
            select(SubscriptionRow)
            .where(SubscriptionRow.tenant_id == tenant_id, SubscriptionRow.item == item)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _subscription(row)

    async def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Subscription]:
        if not tenant_ids:
            return {}
        rows = await self._session.scalars(
            select(SubscriptionRow)
            .where(SubscriptionRow.tenant_id.in_(tenant_ids), SubscriptionRow.item == "")
            .execution_options(populate_existing=True)
        )
        return {row.tenant_id: _subscription(row) for row in rows}

    async def employees(self, tenant_id: UUID) -> list[Subscription]:
        rows = await self._session.scalars(
            select(SubscriptionRow)
            .where(SubscriptionRow.tenant_id == tenant_id, SubscriptionRow.item != "")
            .order_by(SubscriptionRow.item)
            .execution_options(populate_existing=True)
        )
        return [_subscription(row) for row in rows]

    async def save(self, subscription: Subscription, *, now: datetime) -> None:
        values = {
            "plan_id": subscription.plan_id,
            "plan_name": subscription.plan_name,
            "status": subscription.status,
            "monthly_price_cents": subscription.monthly_price_cents,
            "started_at": subscription.started_at,
            "trial_ends_at": subscription.trial_ends_at,
            "next_charge_at": subscription.next_charge_at,
            "retry_at": subscription.retry_at,
            "failed_attempts": subscription.failed_attempts,
            "last_attempt_at": subscription.last_attempt_at,
            "canceled_at": subscription.canceled_at,
            "updated_at": now,
        }
        await self._session.execute(
            insert(SubscriptionRow)
            .values(tenant_id=subscription.tenant_id, item=subscription.item, **values)
            .on_conflict_do_update(
                index_elements=[SubscriptionRow.tenant_id, SubscriptionRow.item], set_=values
            )
        )

    async def due(self, *, now: datetime, limit: int) -> list[Subscription]:
        card_is_newer = and_(
            SubscriptionRow.retry_at.is_(None),
            PaymentMethodRow.updated_at.is_not(None),
            or_(
                SubscriptionRow.last_attempt_at.is_(None),
                PaymentMethodRow.updated_at > SubscriptionRow.last_attempt_at,
            ),
        )
        rows = await self._session.scalars(
            select(SubscriptionRow)
            .outerjoin(PaymentMethodRow, PaymentMethodRow.tenant_id == SubscriptionRow.tenant_id)
            .where(
                or_(
                    and_(
                        SubscriptionRow.status.in_(("trialing", "active")),
                        SubscriptionRow.next_charge_at <= now,
                    ),
                    and_(
                        SubscriptionRow.status == "past_due",
                        or_(SubscriptionRow.retry_at <= now, card_is_newer),
                    ),
                )
            )
            .order_by(
                SubscriptionRow.next_charge_at, SubscriptionRow.tenant_id, SubscriptionRow.item
            )
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_subscription(row) for row in rows]


class SqlCardStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> Card | None:
        return (await self.for_tenants([tenant_id])).get(tenant_id)

    async def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Card]:
        if not tenant_ids:
            return {}
        rows = await self._session.scalars(
            select(PaymentMethodRow)
            .where(PaymentMethodRow.tenant_id.in_(tenant_ids))
            .execution_options(populate_existing=True)
        )
        return {row.tenant_id: _card(row) for row in rows}

    async def save(self, card: Card, *, by: UUID) -> None:
        values = {
            "provider_customer_id": card.customer_id,
            "provider_payment_method_id": card.payment_method_id,
            "brand": card.brand,
            "last4": card.last4,
            "expires": card.expires,
            "updated_at": card.updated_at,
            "updated_by": by,
        }
        await self._session.execute(
            insert(PaymentMethodRow)
            .values(tenant_id=card.tenant_id, **values)
            .on_conflict_do_update(index_elements=[PaymentMethodRow.tenant_id], set_=values)
        )


class SqlInvoiceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, invoice_id: UUID) -> Invoice | None:
        row = await self._session.scalar(
            select(InvoiceRow)
            .where(InvoiceRow.id == invoice_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _invoice(row)

    async def for_period(
        self, tenant_id: UUID, period_start: datetime, item: str = ""
    ) -> Invoice | None:
        row = await self._session.scalar(
            select(InvoiceRow)
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.item == item,
                InvoiceRow.period_start == period_start,
            )
            .execution_options(populate_existing=True)
        )
        return None if row is None else _invoice(row)

    async def save(self, invoice: Invoice) -> None:
        values = {
            "plan_name": invoice.plan_name,
            "amount_cents": invoice.amount_cents,
            "period_start": invoice.period_start,
            "period_end": invoice.period_end,
            "status": invoice.status,
            "attempts": invoice.attempts,
            "provider_transaction_id": invoice.transaction_id,
            "failure": invoice.failure,
            "last_attempt_at": invoice.last_attempt_at,
            "paid_at": invoice.paid_at,
        }
        await self._session.execute(
            insert(InvoiceRow)
            .values(
                id=invoice.id,
                tenant_id=invoice.tenant_id,
                item=invoice.item,
                created_at=invoice.created_at,
                **values,
            )
            .on_conflict_do_update(index_elements=[InvoiceRow.id], set_=values)
        )

    @staticmethod
    def _where(tenant_id: UUID | None, status: str | None) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if tenant_id is not None:
            filters.append(InvoiceRow.tenant_id == tenant_id)
        if status is not None:
            filters.append(InvoiceRow.status == status)
        return filters

    async def list(
        self, *, tenant_id: UUID | None, status: str | None, limit: int, offset: int
    ) -> list[Invoice]:
        rows = await self._session.scalars(
            select(InvoiceRow)
            .where(*self._where(tenant_id, status))
            .order_by(InvoiceRow.period_start.desc(), InvoiceRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_invoice(row) for row in rows]

    async def count(self, *, tenant_id: UUID | None, status: str | None) -> int:
        statement = (
            select(func.count()).select_from(InvoiceRow).where(*self._where(tenant_id, status))
        )
        return int(await self._session.scalar(statement) or 0)

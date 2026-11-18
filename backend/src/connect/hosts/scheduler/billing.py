"""Runs the monthly charges. The scheduler calls it every hour."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import Payments
from connect.modules.plans.application.charging import Charger, ChargeRun
from connect.modules.plans.infrastructure.repository import (
    SqlCardStore,
    SqlInvoiceStore,
    SqlSubscriptionStore,
)
from connect.modules.tenants.infrastructure.staff_repository import SqlTenantCatalog
from connect.platform.tenancy.context import apply_session_context


async def run_charges(session: AsyncSession, *, payments: Payments, now: datetime) -> ChargeRun:
    """Charges what is due. Commits as it goes, so each result is kept even if a later
    charge fails."""

    async def as_staff() -> None:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )

    async def checkpoint() -> None:
        await session.commit()
        # The row-level security settings last one transaction. Set them again.
        await as_staff()

    await as_staff()
    return await Charger(
        subscriptions=SqlSubscriptionStore(session),
        cards=SqlCardStore(session),
        invoices=SqlInvoiceStore(session),
        tenants=SqlTenantCatalog(session),
        payments=payments,
        checkpoint=checkpoint,
    ).charge_due(now=now)

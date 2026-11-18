"""Runs the monthly charges. The scheduler calls it every hour."""

from datetime import datetime

from sqlalchemy.orm import Session

from connect.integrations.ports import Payments
from connect.modules.plans.application.charging import Charger, ChargeRun
from connect.modules.plans.infrastructure.repository import (
    SqlCardStore,
    SqlInvoiceStore,
    SqlSubscriptionStore,
)
from connect.modules.tenants.infrastructure.staff_repository import SqlTenantCatalog
from connect.platform.tenancy.context import apply_session_context


def run_charges(session: Session, *, payments: Payments, now: datetime) -> ChargeRun:
    """Charges what is due. Commits as it goes, so each result is kept even if a later
    charge fails."""

    def as_staff() -> None:
        apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )

    def checkpoint() -> None:
        session.commit()
        # The row-level security settings last one transaction. Set them again.
        as_staff()

    as_staff()
    return Charger(
        subscriptions=SqlSubscriptionStore(session),
        cards=SqlCardStore(session),
        invoices=SqlInvoiceStore(session),
        tenants=SqlTenantCatalog(session),
        payments=payments,
        checkpoint=checkpoint,
    ).charge_due(now=now)

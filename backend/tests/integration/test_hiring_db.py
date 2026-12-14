"""Hiring an AI employee against PostgreSQL: what is stored, what the organization's own
people can see of it, and that they cannot write it."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import has_employee, setup_check
from connect.hosts.scheduler.billing import run_charges
from connect.modules.plans.api.dependencies import employee_desk
from connect.modules.plans.application.billing import TenantBilling
from connect.modules.plans.application.hiring import EmployeeDesk
from connect.modules.plans.domain.billing import add_month
from connect.modules.plans.infrastructure.repository import (
    SqlCardStore,
    SqlInvoiceStore,
    SqlSubscriptionStore,
)
from connect.modules.plans.tests.fakes import FakePayments
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
KEY = "outbound_sales"


def _tenants(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Co", "slug": slug, "now": NOW},
            )


async def _as_client(session: AsyncSession, tenant_id: UUID = TENANT) -> None:
    await apply_session_context(
        session, principal_kind="client", tenant_id=tenant_id, tenant_ids=frozenset({tenant_id})
    )


async def _as_billing(session: AsyncSession) -> None:
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )


async def _desk(session: AsyncSession, payments: FakePayments) -> EmployeeDesk:
    async def checkpoint() -> None:
        await session.commit()
        await _as_billing(session)

    await _as_billing(session)
    return await employee_desk(session, payments, checkpoint)


async def _save_card(
    session: AsyncSession, payments: FakePayments, tenant_id: UUID = TENANT
) -> None:
    await _as_client(session, tenant_id)
    await TenantBilling(
        subscriptions=SqlSubscriptionStore(session),
        cards=SqlCardStore(session),
        invoices=SqlInvoiceStore(session),
        payments=payments,
        clock=lambda: NOW,
    ).save_card(
        tenant_id,
        administrator=True,
        by=USER,
        email="owner@example.test",
        organization="Example Co",
        token="tok_test",
    )
    await session.commit()


async def _price(session: AsyncSession) -> int:
    """Sam's monthly price as staff have set it. The tests do not assume a figure."""
    await _as_billing(session)
    price = await session.scalar(
        text("SELECT monthly_price_cents FROM billing_plans WHERE key = :key"), {"key": KEY}
    )
    await session.rollback()
    assert isinstance(price, int) and price > 0
    return price


async def test_migration_adds_sams_price_with_no_trial(app_session: AsyncSession) -> None:
    await _as_billing(app_session)
    row = (
        await app_session.execute(
            text("SELECT kind, trial_days, active FROM billing_plans WHERE key = :key"),
            {"key": KEY},
        )
    ).one()
    assert tuple(row) == ("employee", 0, True)


async def test_hiring_is_stored_and_the_organization_can_see_it_but_not_change_it(
    admin_engine: Engine, app_session: AsyncSession
) -> None:
    _tenants(admin_engine)
    price = await _price(app_session)
    payments = FakePayments()
    await _save_card(app_session, payments)

    desk = await _desk(app_session, payments)
    result = await desk.hire(TENANT, KEY, administrator=True, setup_complete=True)
    await app_session.commit()
    assert result.hired is True
    assert [amount for _c, amount, _k in payments.charges] == [price]

    # The organization's own people see that they have Sam. The other organization
    # does not have it, and sees nothing of this one's.
    await _as_client(app_session)
    assert await has_employee(app_session, TENANT, KEY) is True
    statuses = (
        await app_session.execute(text("SELECT item, status FROM billing_invoices ORDER BY item"))
    ).all()
    assert [tuple(row) for row in statuses] == [(KEY, "paid")]
    await app_session.rollback()
    await _as_client(app_session, OTHER)
    assert await has_employee(app_session, OTHER, KEY) is False
    assert await has_employee(app_session, TENANT, KEY) is False
    await app_session.rollback()

    # A browser session can never mark something paid or give itself an employee.
    await _as_client(app_session)
    for statement in (
        "UPDATE tenant_subscriptions SET status = 'active' WHERE tenant_id = :tenant",
        "UPDATE billing_invoices SET status = 'paid' WHERE tenant_id = :tenant",
    ):
        assert (await app_session.execute(text(statement), {"tenant": TENANT})).rowcount == 0  # type: ignore[attr-defined]
    with pytest.raises(DBAPIError):
        await app_session.execute(
            text(
                "INSERT INTO tenant_subscriptions (tenant_id, item, plan_id, plan_name, status,"
                " monthly_price_cents, started_at, next_charge_at, updated_at)"
                " SELECT :tenant, 'customer_service', id, 'x', 'active', 0, now(), now(), now()"
                " FROM billing_plans LIMIT 1"
            ),
            {"tenant": TENANT},
        )
    await app_session.rollback()


async def test_the_hourly_run_charges_the_employee_again_a_month_later(
    admin_engine: Engine, app_session: AsyncSession
) -> None:
    _tenants(admin_engine)
    price = await _price(app_session)
    payments = FakePayments()
    await _save_card(app_session, payments)
    await (await _desk(app_session, payments)).hire(
        TENANT, KEY, administrator=True, setup_complete=True
    )
    await app_session.commit()

    # Hiring used the real clock, so read when the next month starts.
    await _as_billing(app_session)
    subscription = await SqlSubscriptionStore(app_session).get(TENANT, KEY)
    assert subscription is not None
    next_month = subscription.next_charge_at
    assert next_month == add_month(subscription.started_at)
    await app_session.commit()

    early = await run_charges(app_session, payments=payments, now=next_month - timedelta(minutes=1))
    assert early.paid == 0
    run = await run_charges(app_session, payments=payments, now=next_month)
    await app_session.commit()
    assert run.paid == 1
    assert [amount for _c, amount, _k in payments.charges] == [price, price]


async def test_a_declined_hire_gives_no_access(
    admin_engine: Engine, app_session: AsyncSession
) -> None:
    _tenants(admin_engine)
    payments = FakePayments()
    await _save_card(app_session, payments)
    payments.code = 202
    result = await (await _desk(app_session, payments)).hire(
        TENANT, KEY, administrator=True, setup_complete=True
    )
    await app_session.commit()
    assert result.hired is False
    assert "insufficient funds" in result.message
    await _as_client(app_session)
    assert await has_employee(app_session, TENANT, KEY) is False


async def test_setup_is_complete_only_when_every_step_is_done_or_skipped(
    admin_engine: Engine,
    app_session: AsyncSession,
    database_urls: DatabaseUrls,
    tenant_dbs: TenantDatabases,
) -> None:
    _tenants(admin_engine)
    databases = Databases.build(database_urls.settings())
    try:
        setup_complete = setup_check(databases)
        # Without its own database yet, an organization cannot have finished setup.
        await _as_client(app_session)
        assert await setup_complete(app_session, TENANT) is False
        await app_session.rollback()

        tenant_dbs.provision(TENANT)
        await _as_client(app_session)
        assert await setup_complete(app_session, TENANT) is False
    finally:
        await databases.close()

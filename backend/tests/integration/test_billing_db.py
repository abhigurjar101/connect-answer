"""Billing against PostgreSQL: the charge run, what is kept between commits, and what a
tenant's own people can and cannot touch."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import audit_recorder
from connect.hosts.scheduler.alerts import run_alert_checks
from connect.hosts.scheduler.billing import run_charges
from connect.modules.plans.application.billing import BillingActor, BillingDesk, TenantBilling
from connect.modules.plans.domain.billing import add_month
from connect.modules.plans.infrastructure.repository import (
    SqlCardStore,
    SqlInvoiceStore,
    SqlPlanStore,
    SqlSubscriptionStore,
)
from connect.modules.plans.tests.fakes import FakePayments
from connect.modules.tenants.infrastructure.staff_repository import SqlTenantCatalog
from connect.platform.alerts.store import SqlAlertStore
from connect.platform.tenancy.context import apply_session_context

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BUSINESS = UUID("a1000000-0000-4000-8000-000000000002")
REASON = "Agreed with the customer by phone"
STAFF = BillingActor(
    user_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    email="billing@connectanswer.test",
    permissions=frozenset({"billing.read", "billing.manage"}),
)


def _tenants(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, true, :now, :now, 'clinic', 'active')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Clinic", "slug": slug, "now": NOW},
            )
        # No trial, so the first charge is due at once.
        connection.execute(text("UPDATE billing_plans SET trial_days = 0"))


async def _as_staff(session: AsyncSession) -> None:
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )


async def _as_client(session: AsyncSession, tenant_id: UUID = TENANT) -> None:
    await apply_session_context(
        session, principal_kind="client", tenant_id=tenant_id, tenant_ids=frozenset({tenant_id})
    )


async def _desk(session: AsyncSession) -> BillingDesk:
    return BillingDesk(
        plans=SqlPlanStore(session),
        subscriptions=SqlSubscriptionStore(session),
        cards=SqlCardStore(session),
        invoices=SqlInvoiceStore(session),
        tenants=SqlTenantCatalog(session),
        audit=audit_recorder(session),
        clock=lambda: NOW,
    )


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
        email="owner@exampleclinic.test",
        organization="Example Clinic",
        token="tok_test",
    )
    await session.commit()


async def test_the_placeholder_plans_exist(app_session: AsyncSession) -> None:
    await _as_staff(app_session)
    plans = await SqlPlanStore(app_session).list()
    assert [item.key for item in plans] == [
        "starter",
        "business",
        "enterprise",
        "outbound_sales",
        "intake",
        "eligibility",
        "acquisition",
        "resupply",
        "scribe",
        "insurance_agent",
        "appointment_agent",
        "communication_agent",
        "summary_agent",
    ]
    assert all(item.active for item in plans)


async def test_a_subscription_is_charged_and_the_result_survives_each_commit(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _tenants(admin_engine)
    payments = FakePayments()
    await _as_staff(app_session)
    await (await _desk(app_session)).set_plan(STAFF, TENANT, plan_id=BUSINESS, reason=REASON)
    await app_session.commit()
    await _save_card(app_session, payments)

    run = await run_charges(app_session, payments=payments, now=NOW)
    await app_session.commit()
    assert (run.paid, run.failed, run.uncertain) == (1, 0, 0)
    assert [(customer, amount) for customer, amount, _key in payments.charges] == [("cus_1", 79900)]

    with admin_engine.connect() as connection:
        invoice = connection.execute(
            text(
                "SELECT status, amount_cents, attempts, provider_transaction_id"
                " FROM billing_invoices"
            )
        ).one()
        subscription = connection.execute(
            text("SELECT status, next_charge_at, failed_attempts FROM tenant_subscriptions")
        ).one()
        audit = connection.execute(text("SELECT action, reason FROM staff_audit_log")).one()
    assert tuple(invoice) == ("paid", 79900, 1, "txn_1")
    assert (subscription.status, subscription.failed_attempts) == ("active", 0)
    assert subscription.next_charge_at == add_month(NOW)
    assert tuple(audit) == ("billing.plan_set", REASON)

    # A second run the same hour charges nothing.
    again = await run_charges(app_session, payments=payments, now=NOW + timedelta(minutes=30))
    await app_session.commit()
    assert again.paid == 0
    assert len(payments.charges) == 1


async def test_an_unknown_result_stays_uncertain_and_raises_an_alert(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _tenants(admin_engine)
    payments = FakePayments()
    await _as_staff(app_session)
    await (await _desk(app_session)).set_plan(STAFF, TENANT, plan_id=BUSINESS, reason=REASON)
    await app_session.commit()
    await _save_card(app_session, payments)

    payments.broken = True
    assert (await run_charges(app_session, payments=payments, now=NOW)).uncertain == 1
    await app_session.commit()
    payments.broken = False
    later = NOW + timedelta(days=2)
    assert (await run_charges(app_session, payments=payments, now=later)).skipped == 1
    await app_session.commit()
    assert len(payments.charges) == 1

    await run_alert_checks(app_session, now=later)
    await app_session.commit()
    await _as_staff(app_session)
    alerts = await SqlAlertStore(app_session).list(state="open", limit=25, offset=0)
    assert [(item.rule, item.severity, item.tenant_id) for item in alerts] == [
        ("payment.uncertain", "critical", TENANT)
    ]


async def test_a_decline_makes_the_subscription_past_due_with_an_alert(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _tenants(admin_engine)
    payments = FakePayments()
    payments.code = 202
    await _as_staff(app_session)
    await (await _desk(app_session)).set_plan(STAFF, TENANT, plan_id=BUSINESS, reason=REASON)
    await app_session.commit()
    await _save_card(app_session, payments)
    assert (await run_charges(app_session, payments=payments, now=NOW)).failed == 1
    await app_session.commit()

    await _as_staff(app_session)
    subscription = await SqlSubscriptionStore(app_session).get(TENANT)
    assert subscription is not None
    assert (subscription.status, subscription.retry_at) == ("past_due", NOW + timedelta(days=1))
    await app_session.rollback()

    await run_alert_checks(app_session, now=NOW)
    await app_session.commit()
    await _as_staff(app_session)
    assert [
        item.rule
        for item in await SqlAlertStore(app_session).list(state="open", limit=25, offset=0)
    ] == ["payment.past_due"]


async def test_a_tenant_reads_its_own_billing_and_changes_only_its_card(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _tenants(admin_engine)
    payments = FakePayments()
    await _as_staff(app_session)
    desk = await _desk(app_session)
    await desk.set_plan(STAFF, TENANT, plan_id=BUSINESS, reason=REASON)
    await desk.set_plan(STAFF, OTHER, plan_id=BUSINESS, reason=REASON)
    await app_session.commit()
    await _save_card(app_session, payments, TENANT)
    await _save_card(app_session, payments, OTHER)
    await run_charges(app_session, payments=payments, now=NOW)
    await app_session.commit()

    await _as_client(app_session, TENANT)
    subscriptions = SqlSubscriptionStore(app_session)
    cards = SqlCardStore(app_session)
    invoices = SqlInvoiceStore(app_session)
    assert await subscriptions.get(TENANT) is not None
    assert await subscriptions.get(OTHER) is None
    assert await cards.get(OTHER) is None
    assert await invoices.count(tenant_id=None, status=None) == 1
    assert [
        item.tenant_id
        for item in await invoices.list(tenant_id=None, status=None, limit=25, offset=0)
    ] == [TENANT]

    # It cannot give itself a cheaper plan, mark an invoice paid, or edit a plan.
    changed = await app_session.execute(
        text("UPDATE tenant_subscriptions SET monthly_price_cents = 0, status = 'active'")
    )
    assert getattr(changed, "rowcount", 0) == 0
    changed = await app_session.execute(text("UPDATE billing_invoices SET status = 'void'"))
    assert getattr(changed, "rowcount", 0) == 0
    changed = await app_session.execute(text("UPDATE billing_plans SET monthly_price_cents = 0"))
    assert getattr(changed, "rowcount", 0) == 0
    # Nor write another tenant's card.
    changed = await app_session.execute(
        text("UPDATE tenant_payment_methods SET last4 = '0000' WHERE tenant_id = :other"),
        {"other": OTHER},
    )
    assert getattr(changed, "rowcount", 0) == 0
    with pytest.raises(DBAPIError):
        await app_session.execute(
            text(
                "INSERT INTO billing_invoices (id, tenant_id, plan_name, amount_cents,"
                " period_start, period_end, status, created_at)"
                " VALUES (gen_random_uuid(), :tenant, 'Free', 0, now(), now(), 'paid', now())"
            ),
            {"tenant": TENANT},
        )
    await app_session.rollback()


def test_a_period_cannot_be_invoiced_twice(app_session: AsyncSession, admin_engine: Engine) -> None:
    _tenants(admin_engine)
    insert = text(
        "INSERT INTO billing_invoices (id, tenant_id, plan_name, amount_cents, period_start,"
        " period_end, status, created_at)"
        " VALUES (gen_random_uuid(), :tenant, 'Business', 79900, :start, :end, 'paid', :start)"
    )
    values = {"tenant": TENANT, "start": NOW, "end": add_month(NOW)}
    with admin_engine.begin() as connection:
        connection.execute(insert, values)
    with pytest.raises(DBAPIError), admin_engine.begin() as connection:
        connection.execute(insert, values)

"""Billing rules: plans, subscriptions, the card on file, and the monthly charge."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from connect.modules.plans.domain.billing import (
    add_month,
    decline_message,
    format_money,
    retry_after,
)
from connect.modules.plans.tests.fakes import (
    BUSINESS,
    MANAGER,
    NOW,
    READER,
    REASON,
    STARTER,
    World,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)


def test_a_month_later_keeps_the_day_or_uses_the_last_day() -> None:
    assert add_month(datetime(2026, 11, 16, tzinfo=UTC)) == datetime(2026, 12, 16, tzinfo=UTC)
    assert add_month(datetime(2026, 12, 31, tzinfo=UTC)) == datetime(2027, 1, 31, tzinfo=UTC)
    assert add_month(datetime(2027, 1, 31, tzinfo=UTC)) == datetime(2027, 2, 28, tzinfo=UTC)
    assert add_month(datetime(2028, 1, 31, tzinfo=UTC)) == datetime(2028, 2, 29, tzinfo=UTC)


def test_retries_stop_after_the_last_delay() -> None:
    assert retry_after(1, now=NOW) == NOW + timedelta(days=1)
    assert retry_after(2, now=NOW) == NOW + timedelta(days=3)
    assert retry_after(3, now=NOW) == NOW + timedelta(days=5)
    assert retry_after(4, now=NOW) is None


def test_money_and_decline_wording() -> None:
    assert format_money(29900) == "$299.00"
    assert format_money(1234567) == "$12,345.67"
    assert "insufficient funds" in decline_message(202)
    assert "bank" in decline_message(225)
    assert "gateway" in decline_message(301)


# Staff: plans


async def test_editing_a_plan_needs_the_permission_and_a_reason_and_is_audited() -> None:
    world = World()
    with pytest.raises(PermissionDeniedError):
        await world.desk.update_plan(
            READER,
            STARTER.id,
            name="Starter",
            description="",
            monthly_price_cents=100,
            trial_days=0,
            active=True,
            reason=REASON,
        )
    with pytest.raises(ValidationError):
        await world.desk.update_plan(
            MANAGER,
            STARTER.id,
            name="Starter",
            description="",
            monthly_price_cents=100,
            trial_days=0,
            active=True,
            reason="ok",
        )
    with pytest.raises(ValidationError):
        await world.desk.update_plan(
            MANAGER,
            STARTER.id,
            name="Starter",
            description="",
            monthly_price_cents=-1,
            trial_days=0,
            active=True,
            reason=REASON,
        )
    assert world.plans.rows[STARTER.id] == STARTER
    assert world.audit.rows == []

    updated = await world.desk.update_plan(
        MANAGER,
        STARTER.id,
        name="  Essentials ",
        description="For one location",
        monthly_price_cents=34900,
        trial_days=30,
        active=True,
        reason=REASON,
    )
    assert (updated.name, updated.monthly_price_cents, updated.trial_days) == (
        "Essentials",
        34900,
        30,
    )
    line = world.audit.rows[0]
    assert line.action == "billing.plan_updated"
    assert "$349.00" in line.subject
    assert line.reason == REASON
    assert [item.name for item in await world.desk.plans(READER)] == [
        "Essentials",
        "Business",
        "Sam (Outbound Sales)",
    ]


# Staff: subscriptions


async def test_a_first_subscription_starts_with_the_trial() -> None:
    world = World()
    tenant = await world.tenants.add()
    subscription = await world.desk.set_plan(MANAGER, tenant, plan_id=STARTER.id, reason=REASON)
    assert subscription.status == "trialing"
    assert subscription.trial_ends_at == NOW + timedelta(days=14)
    assert subscription.next_charge_at == NOW + timedelta(days=14)
    assert subscription.monthly_price_cents == 29900
    assert world.audit.rows[0].action == "billing.plan_set"
    assert world.audit.rows[0].tenant_id == tenant

    no_trial = await world.tenants.add("Second Clinic")
    assert (
        await world.desk.set_plan(MANAGER, no_trial, plan_id=BUSINESS.id, reason=REASON)
    ).status == "active"


async def test_a_plan_price_change_does_not_touch_existing_subscriptions() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=STARTER.id, reason=REASON)
    await world.desk.update_plan(
        MANAGER,
        STARTER.id,
        name="Starter",
        description="",
        monthly_price_cents=99900,
        trial_days=14,
        active=True,
        reason=REASON,
    )
    assert world.subscriptions.rows[tenant].monthly_price_cents == 29900


async def test_changing_the_plan_keeps_the_billing_date() -> None:
    world = World()
    tenant = await world.tenants.add()
    first = await world.desk.set_plan(MANAGER, tenant, plan_id=STARTER.id, reason=REASON)
    world.now = NOW + timedelta(days=3)
    changed = await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    assert changed.plan_name == "Business"
    assert changed.monthly_price_cents == 79900
    assert changed.next_charge_at == first.next_charge_at
    assert changed.status == "trialing"


async def test_set_plan_refusals() -> None:
    world = World()
    tenant = await world.tenants.add()
    archived = await world.tenants.add("Closed Clinic", status="archived")
    world.plans.rows[BUSINESS.id] = replace(BUSINESS, active=False)
    with pytest.raises(PermissionDeniedError):
        await world.desk.set_plan(READER, tenant, plan_id=STARTER.id, reason=REASON)
    with pytest.raises(NotFoundError):
        await world.desk.set_plan(MANAGER, uuid4(), plan_id=STARTER.id, reason=REASON)
    with pytest.raises(NotFoundError):
        await world.desk.set_plan(MANAGER, tenant, plan_id=uuid4(), reason=REASON)
    with pytest.raises(ConflictError):
        await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    with pytest.raises(ConflictError):
        await world.desk.set_plan(MANAGER, archived, plan_id=STARTER.id, reason=REASON)
    assert world.subscriptions.rows == {}
    assert world.audit.rows == []


async def test_canceling_stops_charges_and_setting_a_plan_restarts_them() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    canceled = await world.desk.cancel(MANAGER, tenant, reason=REASON)
    assert canceled.status == "canceled"
    assert (await world.charger.charge_due(now=NOW + timedelta(days=40))).paid == 0
    assert world.payments.charges == []
    with pytest.raises(ConflictError):
        await world.desk.cancel(MANAGER, tenant, reason=REASON)

    world.now = NOW + timedelta(days=50)
    restarted = await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    assert restarted.status == "active"
    assert restarted.next_charge_at == world.now
    assert (await world.charger.charge_due(now=world.now)).paid == 1


async def test_the_accounts_page_lists_every_organization() -> None:
    world = World()
    with_plan = await world.tenants.add("Alpha Clinic")
    await world.tenants.add("Beta Clinic")
    await world.desk.set_plan(MANAGER, with_plan, plan_id=STARTER.id, reason=REASON)
    await world.save_card(with_plan)
    page = await world.desk.accounts(READER, query="", limit=25, offset=0)
    assert page.total == 2
    assert [item.tenant.name for item in page.items] == ["Alpha Clinic", "Beta Clinic"]
    assert page.items[0].subscription is not None
    assert page.items[0].card is not None
    assert page.items[0].card.last4 == "1111"
    assert page.items[1].subscription is None
    assert (await world.desk.accounts(READER, query="beta", limit=25, offset=0)).total == 1


# The tenant's own administrators


async def test_only_an_administrator_sees_billing_or_saves_a_card() -> None:
    world = World()
    tenant = await world.tenants.add()
    with pytest.raises(PermissionDeniedError):
        await world.tenant_billing.overview(tenant, administrator=False)
    with pytest.raises(PermissionDeniedError):
        await world.tenant_billing.save_card(
            tenant,
            administrator=False,
            by=uuid4(),
            email="nurse@example.test",
            organization="Example Clinic",
            token="tok_test",
        )
    assert world.payments.saved == []
    with pytest.raises(ValidationError):
        await world.save_card(tenant, token="   ")


async def test_saving_a_new_card_replaces_the_old_one_at_the_provider() -> None:
    world = World()
    tenant = await world.tenants.add()
    first = await world.save_card(tenant, "tok_one")
    second = await world.save_card(tenant, "tok_two")
    assert (first.customer_id, second.customer_id) == ("cus_1", "cus_2")
    assert world.cards.rows[tenant].customer_id == "cus_2"
    assert world.payments.forgotten == ["cus_1"]
    overview = await world.tenant_billing.overview(tenant, administrator=True)
    assert overview.card is not None
    assert overview.card.brand == "visa"


# The monthly charge


async def test_a_due_subscription_is_charged_once_and_moves_on_a_month() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)

    run = await world.charger.charge_due(now=NOW)
    assert (run.paid, run.failed, run.uncertain) == (1, 0, 0)
    assert [(customer, amount) for customer, amount, _key in world.payments.charges] == [
        ("cus_1", 79900)
    ]
    invoice = next(iter(world.invoices.rows.values()))
    assert (invoice.status, invoice.amount_cents, invoice.attempts) == ("paid", 79900, 1)
    assert invoice.transaction_id == "txn_1"
    assert invoice.period_end == add_month(NOW)
    subscription = world.subscriptions.rows[tenant]
    assert subscription.status == "active"
    assert subscription.next_charge_at == add_month(NOW)

    # Nothing is due until next month.
    assert (await world.charger.charge_due(now=NOW + timedelta(days=5))).paid == 0
    assert (await world.charger.charge_due(now=add_month(NOW))).paid == 1
    assert len(world.payments.charges) == 2
    assert len(world.invoices.rows) == 2


async def test_the_invoice_is_saved_as_charging_before_the_provider_is_called() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    await world.charger.charge_due(now=NOW)
    assert world.saved_states == [["charging"], ["paid"]]


async def test_a_trial_is_not_charged_until_it_ends() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=STARTER.id, reason=REASON)
    await world.save_card(tenant)
    assert (await world.charger.charge_due(now=NOW + timedelta(days=13))).paid == 0
    assert world.payments.charges == []
    assert (await world.charger.charge_due(now=NOW + timedelta(days=14))).paid == 1
    assert world.subscriptions.rows[tenant].status == "active"


async def test_a_decline_is_retried_on_a_schedule_and_then_stops() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    world.payments.code = 202

    assert (await world.charger.charge_due(now=NOW)).failed == 1
    subscription = world.subscriptions.rows[tenant]
    assert subscription.status == "past_due"
    assert subscription.retry_at == NOW + timedelta(days=1)
    invoice = next(iter(world.invoices.rows.values()))
    assert invoice.status == "failed"
    assert "insufficient funds" in invoice.failure

    # Not before the retry date.
    assert (await world.charger.charge_due(now=NOW + timedelta(hours=12))).failed == 0
    moment = NOW
    for wait in (1, 3, 5):
        moment = moment + timedelta(days=wait)
        assert (await world.charger.charge_due(now=moment)).failed == 1
    subscription = world.subscriptions.rows[tenant]
    assert subscription.failed_attempts == 4
    assert subscription.retry_at is None
    assert (await world.charger.charge_due(now=moment + timedelta(days=30))).failed == 0
    assert len(world.payments.charges) == 4
    # One invoice for the period, however many tries.
    assert len(world.invoices.rows) == 1
    # Each try has its own idempotency key.
    assert len({key for _customer, _amount, key in world.payments.charges}) == 4


async def test_a_retry_that_succeeds_clears_the_past_due_state() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    world.payments.code = 225
    await world.charger.charge_due(now=NOW)
    world.payments.code = 100
    assert (await world.charger.charge_due(now=NOW + timedelta(days=1))).paid == 1
    subscription = world.subscriptions.rows[tenant]
    assert (subscription.status, subscription.failed_attempts, subscription.retry_at) == (
        "active",
        0,
        None,
    )
    # The next period is counted from the period start, not from the day it was paid.
    assert subscription.next_charge_at == add_month(NOW)
    invoice = next(iter(world.invoices.rows.values()))
    assert (invoice.status, invoice.attempts) == ("paid", 2)


async def test_no_card_means_past_due_until_a_card_is_saved() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    assert (await world.charger.charge_due(now=NOW)).failed == 1
    assert world.payments.charges == []
    assert world.subscriptions.rows[tenant].status == "past_due"
    assert (await world.charger.charge_due(now=NOW + timedelta(days=2))).failed == 0

    world.now = NOW + timedelta(days=3)
    await world.save_card(tenant)
    assert (await world.charger.charge_due(now=world.now + timedelta(minutes=30))).paid == 1
    assert world.subscriptions.rows[tenant].status == "active"


async def test_staff_can_ask_for_a_retry_after_the_schedule_ran_out() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    with pytest.raises(ConflictError):
        await world.desk.retry(MANAGER, tenant, reason=REASON)
    world.payments.code = 202
    moment = NOW
    for wait in (0, 1, 3, 5):
        moment = moment + timedelta(days=wait)
        await world.charger.charge_due(now=moment)
    assert world.subscriptions.rows[tenant].retry_at is None

    world.now = moment + timedelta(days=10)
    world.payments.code = 100
    await world.desk.retry(MANAGER, tenant, reason=REASON)
    assert (await world.charger.charge_due(now=world.now)).paid == 1
    assert world.audit.rows[-1].action == "billing.retry_requested"


async def test_an_unknown_result_is_never_charged_again_until_staff_settle_it() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    world.payments.broken = True
    assert (await world.charger.charge_due(now=NOW)).uncertain == 1
    invoice = next(iter(world.invoices.rows.values()))
    assert invoice.status == "uncertain"

    world.payments.broken = False
    for days in (1, 5, 40):
        assert (await world.charger.charge_due(now=NOW + timedelta(days=days))).skipped == 1
    assert len(world.payments.charges) == 1

    with pytest.raises(PermissionDeniedError):
        await world.desk.settle(READER, invoice.id, paid=True, reason=REASON)
    settled = await world.desk.settle(MANAGER, invoice.id, paid=True, reason=REASON)
    assert settled.status == "paid"
    assert world.subscriptions.rows[tenant].next_charge_at == add_month(NOW)
    assert world.audit.rows[-1].action == "billing.invoice_settled_paid"
    with pytest.raises(ConflictError):
        await world.desk.settle(MANAGER, invoice.id, paid=False, reason=REASON)
    # Settling charged nothing.
    assert len(world.payments.charges) == 1


async def test_settling_as_not_paid_queues_a_new_try() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    world.payments.broken = True
    await world.charger.charge_due(now=NOW)
    invoice = next(iter(world.invoices.rows.values()))
    world.payments.broken = False
    world.now = NOW + timedelta(hours=2)
    await world.desk.settle(MANAGER, invoice.id, paid=False, reason=REASON)
    assert world.subscriptions.rows[tenant].status == "past_due"
    assert (await world.charger.charge_due(now=world.now)).paid == 1
    assert len(world.invoices.rows) == 1


async def test_a_suspended_organization_is_not_charged() -> None:
    world = World()
    tenant = await world.tenants.add(status="suspended")
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    run = await world.charger.charge_due(now=NOW)
    assert (run.paid, run.skipped) == (0, 1)
    assert world.payments.charges == []


async def test_a_free_plan_moves_on_without_an_invoice_or_a_charge() -> None:
    world = World()
    world.plans.rows[BUSINESS.id] = replace(BUSINESS, monthly_price_cents=0)
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.charger.charge_due(now=NOW)
    assert world.payments.charges == []
    assert world.invoices.rows == {}
    assert world.subscriptions.rows[tenant].next_charge_at == add_month(NOW)


async def test_staff_list_invoices_by_status() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await world.save_card(tenant)
    await world.charger.charge_due(now=NOW)
    page = await world.desk.invoices(READER, status="paid", limit=25, offset=0)
    assert page.total == 1
    assert page.items[0].tenant is not None
    assert page.items[0].tenant.name == "Example Clinic"
    assert (await world.desk.invoices(READER, status="failed", limit=25, offset=0)).total == 0
    with pytest.raises(ValidationError):
        await world.desk.invoices(READER, status="lost", limit=25, offset=0)

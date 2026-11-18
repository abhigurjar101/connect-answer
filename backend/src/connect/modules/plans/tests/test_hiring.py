"""Hiring an AI employee: the first charge, the optional free trial, the monthly charge
beside the organization's plan, and canceling."""

from dataclasses import replace
from datetime import timedelta

import pytest

from connect.modules.plans.application.hiring import SETUP_FIRST, UNCERTAIN
from connect.modules.plans.domain.billing import add_month
from connect.modules.plans.tests.fakes import BUSINESS, MANAGER, NOW, REASON, SAM, World
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

KEY = "outbound_sales"


def _hire(world: World, tenant_id, **changes: bool):  # type: ignore[no-untyped-def]
    options = {"administrator": True, "setup_complete": True, **changes}
    return world.employees.hire(tenant_id, KEY, **options)


def test_the_list_shows_every_employee_with_its_price() -> None:
    world = World()
    tenant = world.tenants.add()
    team = world.employees.team(tenant, setup_complete=True)
    sam, jess = team.offers
    assert (sam.employee.name, sam.plan, sam.can_hire, sam.hired) == ("Sam", SAM, True, False)
    assert (jess.employee.name, jess.plan, jess.can_hire) == ("Jess", None, False)
    assert team.card is None


def test_hiring_charges_the_first_month_at_once() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    result = _hire(world, tenant)
    assert (result.hired, result.message) == (True, "")
    assert [(amount, key is not None) for _c, amount, key in world.payments.charges] == [
        (19900, True)
    ]
    subscription = world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.plan_name) == ("active", "Sam (Outbound Sales)")
    assert subscription.next_charge_at == add_month(NOW)
    invoice = world.invoices.for_period(tenant, NOW, KEY)
    assert invoice is not None
    assert (invoice.status, invoice.amount_cents, invoice.item) == ("paid", 19900, KEY)
    assert world.employees.has(tenant, KEY) is True
    # The invoice was saved as `charging` before the provider was called.
    assert world.saved_states[0] == ["charging"]


def test_hiring_twice_does_not_charge_twice() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    _hire(world, tenant)
    assert _hire(world, tenant).hired is True
    assert len(world.payments.charges) == 1


def test_a_declined_card_does_not_hire_and_is_not_retried_later() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    world.payments.code = 202
    result = _hire(world, tenant)
    assert result.hired is False
    assert "insufficient funds" in result.message
    assert world.employees.has(tenant, KEY) is False
    subscription = world.subscriptions.get(tenant, KEY)
    assert subscription is not None and subscription.status == "canceled"
    # Nothing is due, so the hourly run leaves it alone.
    world.now = NOW + timedelta(days=6)
    assert world.subscriptions.due(now=world.now, limit=10) == []

    # With a working card, pressing Hire again charges once and hires.
    world.payments.code = 100
    assert _hire(world, tenant).hired is True
    assert len(world.payments.charges) == 2
    assert world.employees.has(tenant, KEY) is True


def test_no_answer_from_the_provider_never_gives_access_or_charges_again() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    world.payments.broken = True
    result = _hire(world, tenant)
    assert (result.hired, result.message) == (False, UNCERTAIN)
    assert world.employees.has(tenant, KEY) is False
    invoice = world.invoices.for_period(tenant, NOW, KEY)
    assert invoice is not None and invoice.status == "uncertain"

    # The hourly run does not charge an invoice with an unknown result.
    world.payments.broken = False
    world.charger.charge_due(now=NOW + timedelta(hours=1))
    assert len(world.payments.charges) == 1

    # Staff look it up in FluidPay and settle it as paid: the employee is then hired.
    world.desk.settle(MANAGER, invoice.id, paid=True, reason=REASON)
    assert world.employees.has(tenant, KEY) is True


def test_a_card_is_needed_unless_the_price_is_zero() -> None:
    world = World()
    tenant = world.tenants.add()
    with pytest.raises(ValidationError, match="add a card first"):
        _hire(world, tenant)
    world.plans.rows[SAM.id] = replace(SAM, monthly_price_cents=0)
    assert _hire(world, tenant).hired is True
    assert world.payments.charges == []
    assert world.invoices.rows == {}


def test_a_complimentary_hire_needs_no_card_and_is_never_charged() -> None:
    world = World()
    tenant = world.tenants.add()
    result = world.employees.hire(
        tenant, KEY, administrator=True, setup_complete=True, complimentary=True
    )
    assert (result.hired, result.message) == (True, "")
    subscription = world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.monthly_price_cents) == ("active", 0)
    assert world.employees.has(tenant, KEY) is True

    # The monthly run moves it on without charging or writing an invoice, and a later
    # change to the list price does not reach it.
    world.plans.rows[SAM.id] = replace(SAM, monthly_price_cents=49900)
    world.save_card(tenant)
    world.charger.charge_due(now=add_month(NOW))
    world.charger.charge_due(now=add_month(add_month(NOW)))
    assert world.payments.charges == []
    assert world.invoices.rows == {}
    assert world.employees.has(tenant, KEY) is True


def test_a_complimentary_hire_still_needs_an_administrator_and_a_finished_setup() -> None:
    world = World()
    tenant = world.tenants.add()
    with pytest.raises(PermissionDeniedError):
        world.employees.hire(
            tenant, KEY, administrator=False, setup_complete=True, complimentary=True
        )
    with pytest.raises(ConflictError, match=SETUP_FIRST):
        world.employees.hire(
            tenant, KEY, administrator=True, setup_complete=False, complimentary=True
        )


def test_a_free_trial_switched_on_by_staff_delays_the_first_charge() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    world.desk.update_plan(
        MANAGER,
        SAM.id,
        name=SAM.name,
        description="",
        monthly_price_cents=19900,
        trial_days=14,
        active=True,
        reason=REASON,
    )
    assert _hire(world, tenant).hired is True
    assert world.payments.charges == []
    subscription = world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert subscription.status == "trialing"
    assert subscription.next_charge_at == NOW + timedelta(days=14)

    # The hourly run charges it when the trial ends, not before.
    world.charger.charge_due(now=NOW + timedelta(days=13))
    assert world.payments.charges == []
    world.charger.charge_due(now=NOW + timedelta(days=14))
    assert [amount for _c, amount, _k in world.payments.charges] == [19900]


def test_a_trial_is_given_once() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    world.plans.rows[SAM.id] = replace(SAM, trial_days=14)
    _hire(world, tenant)
    world.employees.cancel(tenant, KEY, administrator=True)
    assert world.employees.has(tenant, KEY) is False
    assert _hire(world, tenant).hired is True
    assert [amount for _c, amount, _k in world.payments.charges] == [19900]


def test_the_plan_and_the_employee_are_charged_separately_each_month() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    _hire(world, tenant)
    world.charger.charge_due(now=NOW)
    assert sorted(amount for _c, amount, _k in world.payments.charges) == [19900, 79900]

    world.charger.charge_due(now=add_month(NOW))
    assert sorted(amount for _c, amount, _k in world.payments.charges) == [
        19900,
        19900,
        79900,
        79900,
    ]
    assert len(world.invoices.rows) == 4
    # Each one keeps its own subscription.
    assert world.subscriptions.get(tenant) is not None
    assert world.subscriptions.get(tenant, KEY) is not None


def test_a_missed_monthly_payment_keeps_access_only_while_retries_remain() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    _hire(world, tenant)
    world.payments.code = 202
    moment = add_month(NOW)
    world.charger.charge_due(now=moment)
    assert world.employees.has(tenant, KEY) is True
    for days in (1, 3, 5):
        moment += timedelta(days=days)
        world.charger.charge_due(now=moment)
    subscription = world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.retry_at) == ("past_due", None)
    assert world.employees.has(tenant, KEY) is False


def test_canceling_stops_the_charges_and_ends_access() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    _hire(world, tenant)
    world.employees.cancel(tenant, KEY, administrator=True)
    world.charger.charge_due(now=add_month(NOW))
    assert len(world.payments.charges) == 1
    assert world.employees.has(tenant, KEY) is False
    with pytest.raises(ConflictError):
        world.employees.cancel(tenant, KEY, administrator=True)


def test_who_can_hire_and_when() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    with pytest.raises(PermissionDeniedError):
        _hire(world, tenant, administrator=False)
    with pytest.raises(ConflictError, match=SETUP_FIRST):
        _hire(world, tenant, setup_complete=False)
    with pytest.raises(NotFoundError):
        world.employees.hire(tenant, "nobody", administrator=True, setup_complete=True)
    with pytest.raises(ConflictError, match="Jess cannot be hired yet"):
        world.employees.hire(tenant, "customer_service", administrator=True, setup_complete=True)
    with pytest.raises(PermissionDeniedError):
        world.employees.cancel(tenant, KEY, administrator=False)
    assert world.payments.charges == []


def test_a_retired_price_cannot_be_hired_and_staff_cannot_put_an_organization_on_it() -> None:
    world = World()
    tenant = world.tenants.add()
    world.save_card(tenant)
    with pytest.raises(ConflictError, match="hires it for itself"):
        world.desk.set_plan(MANAGER, tenant, plan_id=SAM.id, reason=REASON)
    world.plans.rows[SAM.id] = replace(SAM, active=False)
    with pytest.raises(ConflictError, match="cannot be hired yet"):
        _hire(world, tenant)

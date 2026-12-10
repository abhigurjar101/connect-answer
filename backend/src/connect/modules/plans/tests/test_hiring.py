"""Hiring an AI employee: the first charge, the optional free trial, the monthly charge
beside the organization's plan, and canceling."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.plans.application.hiring import BY_ADMIN, SETUP_FIRST, UNCERTAIN
from connect.modules.plans.domain.billing import add_month
from connect.modules.plans.tests.fakes import (
    BUSINESS,
    MANAGER,
    NOW,
    READER,
    REASON,
    SAM,
    World,
)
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


async def test_the_list_shows_every_employee_with_its_price() -> None:
    world = World()
    tenant = await world.tenants.add()
    team = await world.employees.team(tenant, setup_complete=True)
    sam, intake, scribe, alex, resupply, *agents, jess = team.offers
    # The four AI agents are switched on by staff, like Scribe.
    assert [a.employee.key for a in agents] == [
        "insurance_agent",
        "appointment_agent",
        "communication_agent",
        "summary_agent",
    ]
    assert all(a.employee.by_admin and not a.hired for a in agents)
    assert (sam.employee.name, sam.plan, sam.can_hire, sam.hired) == ("Sam", SAM, True, False)
    # Intake is in the list; it can be hired once staff give it a price.
    assert (intake.employee.name, intake.plan, intake.hired) == ("Intake", None, False)
    assert (scribe.employee.name, scribe.employee.by_admin, scribe.hired) == ("Scribe", True, False)
    # Alex (patient acquisition) is switched on by staff per client, like Intake.
    assert (alex.employee.key, alex.employee.by_admin, alex.hired) == ("acquisition", True, False)
    # The resupply employee is switched on by staff per client too.
    assert (resupply.employee.key, resupply.employee.by_admin, resupply.hired) == (
        "resupply",
        True,
        False,
    )
    assert (jess.employee.name, jess.plan, jess.can_hire) == ("Jess", None, False)
    assert team.card is None


async def test_hiring_charges_the_first_month_at_once() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    result = await _hire(world, tenant)
    assert (result.hired, result.message) == (True, "")
    assert [(amount, key is not None) for _c, amount, key in world.payments.charges] == [
        (19900, True)
    ]
    subscription = await world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.plan_name) == ("active", "Sam (Outbound Sales)")
    assert subscription.next_charge_at == add_month(NOW)
    invoice = await world.invoices.for_period(tenant, NOW, KEY)
    assert invoice is not None
    assert (invoice.status, invoice.amount_cents, invoice.item) == ("paid", 19900, KEY)
    assert await world.employees.has(tenant, KEY) is True
    # The invoice was saved as `charging` before the provider was called.
    assert world.saved_states[0] == ["charging"]


async def test_hiring_twice_does_not_charge_twice() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    await _hire(world, tenant)
    assert (await _hire(world, tenant)).hired is True
    assert len(world.payments.charges) == 1


async def test_a_declined_card_does_not_hire_and_is_not_retried_later() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    world.payments.code = 202
    result = await _hire(world, tenant)
    assert result.hired is False
    assert "insufficient funds" in result.message
    assert await world.employees.has(tenant, KEY) is False
    subscription = await world.subscriptions.get(tenant, KEY)
    assert subscription is not None and subscription.status == "canceled"
    # Nothing is due, so the hourly run leaves it alone.
    world.now = NOW + timedelta(days=6)
    assert await world.subscriptions.due(now=world.now, limit=10) == []

    # With a working card, pressing Hire again charges once and hires.
    world.payments.code = 100
    assert (await _hire(world, tenant)).hired is True
    assert len(world.payments.charges) == 2
    assert await world.employees.has(tenant, KEY) is True


async def test_no_answer_from_the_provider_never_gives_access_or_charges_again() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    world.payments.broken = True
    result = await _hire(world, tenant)
    assert (result.hired, result.message) == (False, UNCERTAIN)
    assert await world.employees.has(tenant, KEY) is False
    invoice = await world.invoices.for_period(tenant, NOW, KEY)
    assert invoice is not None and invoice.status == "uncertain"

    # The hourly run does not charge an invoice with an unknown result.
    world.payments.broken = False
    await world.charger.charge_due(now=NOW + timedelta(hours=1))
    assert len(world.payments.charges) == 1

    # Staff look it up in FluidPay and settle it as paid: the employee is then hired.
    await world.desk.settle(MANAGER, invoice.id, paid=True, reason=REASON)
    assert await world.employees.has(tenant, KEY) is True


async def test_a_card_is_needed_unless_the_price_is_zero() -> None:
    world = World()
    tenant = await world.tenants.add()
    with pytest.raises(ValidationError, match="add a card first"):
        await _hire(world, tenant)
    world.plans.rows[SAM.id] = replace(SAM, monthly_price_cents=0)
    assert (await _hire(world, tenant)).hired is True
    assert world.payments.charges == []
    assert world.invoices.rows == {}


async def test_a_complimentary_hire_needs_no_card_and_is_never_charged() -> None:
    world = World()
    tenant = await world.tenants.add()
    result = await world.employees.hire(
        tenant, KEY, administrator=True, setup_complete=True, complimentary=True
    )
    assert (result.hired, result.message) == (True, "")
    subscription = await world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.monthly_price_cents) == ("active", 0)
    assert await world.employees.has(tenant, KEY) is True

    # The monthly run moves it on without charging or writing an invoice, and a later
    # change to the list price does not reach it.
    world.plans.rows[SAM.id] = replace(SAM, monthly_price_cents=49900)
    await world.save_card(tenant)
    await world.charger.charge_due(now=add_month(NOW))
    await world.charger.charge_due(now=add_month(add_month(NOW)))
    assert world.payments.charges == []
    assert world.invoices.rows == {}
    assert await world.employees.has(tenant, KEY) is True


async def test_a_complimentary_hire_still_needs_an_administrator_and_a_finished_setup() -> None:
    world = World()
    tenant = await world.tenants.add()
    with pytest.raises(PermissionDeniedError):
        await world.employees.hire(
            tenant, KEY, administrator=False, setup_complete=True, complimentary=True
        )
    with pytest.raises(ConflictError, match=SETUP_FIRST):
        await world.employees.hire(
            tenant, KEY, administrator=True, setup_complete=False, complimentary=True
        )


async def test_a_free_trial_switched_on_by_staff_delays_the_first_charge() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    await world.desk.update_plan(
        MANAGER,
        SAM.id,
        name=SAM.name,
        description="",
        monthly_price_cents=19900,
        trial_days=14,
        active=True,
        reason=REASON,
    )
    assert (await _hire(world, tenant)).hired is True
    assert world.payments.charges == []
    subscription = await world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert subscription.status == "trialing"
    assert subscription.next_charge_at == NOW + timedelta(days=14)

    # The hourly run charges it when the trial ends, not before.
    await world.charger.charge_due(now=NOW + timedelta(days=13))
    assert world.payments.charges == []
    await world.charger.charge_due(now=NOW + timedelta(days=14))
    assert [amount for _c, amount, _k in world.payments.charges] == [19900]


async def test_a_trial_is_given_once() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    world.plans.rows[SAM.id] = replace(SAM, trial_days=14)
    await _hire(world, tenant)
    await world.employees.cancel(tenant, KEY, administrator=True)
    assert await world.employees.has(tenant, KEY) is False
    assert (await _hire(world, tenant)).hired is True
    assert [amount for _c, amount, _k in world.payments.charges] == [19900]


async def test_the_plan_and_the_employee_are_charged_separately_each_month() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    await world.desk.set_plan(MANAGER, tenant, plan_id=BUSINESS.id, reason=REASON)
    await _hire(world, tenant)
    await world.charger.charge_due(now=NOW)
    assert sorted(amount for _c, amount, _k in world.payments.charges) == [19900, 79900]

    await world.charger.charge_due(now=add_month(NOW))
    assert sorted(amount for _c, amount, _k in world.payments.charges) == [
        19900,
        19900,
        79900,
        79900,
    ]
    assert len(world.invoices.rows) == 4
    # Each one keeps its own subscription.
    assert await world.subscriptions.get(tenant) is not None
    assert await world.subscriptions.get(tenant, KEY) is not None


async def test_a_missed_monthly_payment_keeps_access_only_while_retries_remain() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    await _hire(world, tenant)
    world.payments.code = 202
    moment = add_month(NOW)
    await world.charger.charge_due(now=moment)
    assert await world.employees.has(tenant, KEY) is True
    for days in (1, 3, 5):
        moment += timedelta(days=days)
        await world.charger.charge_due(now=moment)
    subscription = await world.subscriptions.get(tenant, KEY)
    assert subscription is not None
    assert (subscription.status, subscription.retry_at) == ("past_due", None)
    assert await world.employees.has(tenant, KEY) is False


async def test_canceling_stops_the_charges_and_ends_access() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    await _hire(world, tenant)
    await world.employees.cancel(tenant, KEY, administrator=True)
    await world.charger.charge_due(now=add_month(NOW))
    assert len(world.payments.charges) == 1
    assert await world.employees.has(tenant, KEY) is False
    with pytest.raises(ConflictError):
        await world.employees.cancel(tenant, KEY, administrator=True)


async def test_who_can_hire_and_when() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    with pytest.raises(PermissionDeniedError):
        await _hire(world, tenant, administrator=False)
    with pytest.raises(ConflictError, match=SETUP_FIRST):
        await _hire(world, tenant, setup_complete=False)
    with pytest.raises(NotFoundError):
        await world.employees.hire(tenant, "nobody", administrator=True, setup_complete=True)
    with pytest.raises(ConflictError, match="Jess cannot be hired yet"):
        await world.employees.hire(
            tenant, "customer_service", administrator=True, setup_complete=True
        )
    with pytest.raises(PermissionDeniedError):
        await world.employees.cancel(tenant, KEY, administrator=False)
    assert world.payments.charges == []


async def test_a_retired_price_cannot_be_hired_and_staff_cannot_put_an_organization_on_it() -> None:
    world = World()
    tenant = await world.tenants.add()
    await world.save_card(tenant)
    with pytest.raises(ConflictError, match="hires it for itself"):
        await world.desk.set_plan(MANAGER, tenant, plan_id=SAM.id, reason=REASON)
    world.plans.rows[SAM.id] = replace(SAM, active=False)
    with pytest.raises(ConflictError, match="cannot be hired yet"):
        await _hire(world, tenant)


# An employee Connect Answer switches on for a client. It has no listed price.

INTAKE = replace(
    SAM,
    id=UUID("a2000000-0000-4000-8000-000000000002"),
    key="intake",
    name="Intake (Order Intake)",
    monthly_price_cents=0,
)


async def _with_intake() -> tuple[World, UUID]:
    world = World()
    world.plans.rows[INTAKE.id] = INTAKE
    return world, await world.tenants.add()


async def test_a_client_cannot_hire_or_cancel_an_employee_that_is_switched_on_for_it() -> None:
    world, tenant = await _with_intake()
    team = await world.employees.team(tenant, setup_complete=True)
    intake = next(offer for offer in team.offers if offer.employee.key == "intake")
    assert intake.employee.by_admin and not intake.can_hire

    with pytest.raises(ConflictError, match=BY_ADMIN):
        await world.employees.hire(
            tenant,
            "intake",
            administrator=True,
            setup_complete=True,
            complimentary=True,
        )
    assert not await world.employees.has(tenant, "intake")

    await world.desk.switch_employee(MANAGER, tenant, "intake", on=True, reason=REASON)
    with pytest.raises(ConflictError, match=BY_ADMIN):
        await world.employees.cancel(tenant, "intake", administrator=True)
    assert await world.employees.has(tenant, "intake")


async def test_switching_an_employee_on_gives_access_with_no_card_and_no_charge() -> None:
    world, tenant = await _with_intake()

    listed = await world.desk.employees(READER, tenant)
    assert [(item.employee.key, item.on) for item in listed] == [
        ("intake", False),
        ("scribe", False),
        ("acquisition", False),
        ("resupply", False),
        ("eligibility", False),
        ("insurance_agent", False),
        ("appointment_agent", False),
        ("communication_agent", False),
        ("summary_agent", False),
    ]

    after = await world.desk.switch_employee(MANAGER, tenant, "intake", on=True, reason=REASON)
    assert [(item.employee.key, item.on) for item in after] == [
        ("intake", True),
        ("scribe", False),
        ("acquisition", False),
        ("resupply", False),
        ("eligibility", False),
        ("insurance_agent", False),
        ("appointment_agent", False),
        ("communication_agent", False),
        ("summary_agent", False),
    ]
    assert await world.employees.has(tenant, "intake")
    assert world.payments.charges == [] and world.invoices.rows == {}
    assert world.audit.rows[-1].action == "employee.switched_on"
    assert world.audit.rows[-1].reason == REASON

    # A month later the charge run moves it on without an invoice.
    world.now = add_month(NOW) + timedelta(hours=1)
    await world.charger.charge_due(now=world.now)
    assert world.payments.charges == [] and world.invoices.rows == {}
    assert await world.employees.has(tenant, "intake")

    await world.desk.switch_employee(MANAGER, tenant, "intake", on=False, reason=REASON)
    assert not await world.employees.has(tenant, "intake")
    assert world.audit.rows[-1].action == "employee.switched_off"

    # And on again later.
    await world.desk.switch_employee(MANAGER, tenant, "intake", on=True, reason=REASON)
    assert await world.employees.has(tenant, "intake")


ALEX = replace(
    SAM,
    # The row control-plane migration cp_0011 adds.
    id=UUID("a2000000-0000-4000-8000-000000000005"),
    key="acquisition",
    name="Alex (Patient Acquisition and Onboarding)",
    monthly_price_cents=0,
)


async def test_alex_is_switched_on_per_client_like_intake_with_no_price() -> None:
    world = World()
    tenant = await world.tenants.add()
    team = await world.employees.team(tenant, setup_complete=True)
    alex = next(offer for offer in team.offers if offer.employee.key == "acquisition")
    assert alex.employee.by_admin and not alex.can_hire
    # Without its plan row the switch says to run the migrations.
    with pytest.raises(ConflictError, match="run the migrations"):
        await world.desk.switch_employee(MANAGER, tenant, "acquisition", on=True, reason=REASON)
    world.plans.rows[ALEX.id] = ALEX
    await world.desk.switch_employee(MANAGER, tenant, "acquisition", on=True, reason=REASON)
    assert await world.employees.has(tenant, "acquisition")
    assert world.payments.charges == [] and world.invoices.rows == {}
    with pytest.raises(ConflictError, match=BY_ADMIN):
        await world.employees.cancel(tenant, "acquisition", administrator=True)


async def test_switching_needs_the_permission_a_reason_and_a_real_change() -> None:
    world, tenant = await _with_intake()

    with pytest.raises(PermissionDeniedError):
        await world.desk.switch_employee(READER, tenant, "intake", on=True, reason=REASON)
    with pytest.raises(ValidationError):
        await world.desk.switch_employee(MANAGER, tenant, "intake", on=True, reason=" ")
    with pytest.raises(ConflictError):
        await world.desk.switch_employee(MANAGER, tenant, "intake", on=False, reason=REASON)
    # An employee a client hires for itself is not switched from here.
    with pytest.raises(NotFoundError):
        await world.desk.switch_employee(MANAGER, tenant, KEY, on=True, reason=REASON)
    assert world.audit.rows == []

"""A changed reminder schedule moves the reminder already waiting (owner decision of 1
December 2026, W8): the time the last fax went plus the new days, or the next pass when it
is already overdue, with a line on the order's activity. Sample data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.domain.request_tracking import moved_wait
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World

FIRST_PAGE = CPAP_FAX.split("\f")[0]
ADMIN = Actor(USER, administrator=True)
SENT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def test_the_wait_moves_by_the_new_days_or_goes_now() -> None:
    waiting = SENT + timedelta(days=3)
    assert moved_wait(waiting, 3, 3, SENT) is None
    assert moved_wait(waiting, 3, 7, SENT) == SENT + timedelta(days=7)
    assert moved_wait(waiting, 3, 1, SENT) == SENT + timedelta(days=1)
    # Two days after the fax, a change to one day is overdue: it goes on the next pass.
    later = SENT + timedelta(days=2)
    assert moved_wait(waiting, 3, 1, later) == later


async def test_a_per_order_change_moves_the_waiting_reminder() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    waited = world.case(case).wait_until
    assert world.case(case).waiting_for == "doctor" and waited is not None
    # The client's setting is 3 days; this order now waits 7.
    await world.engine.edit_request(TENANT, case.id, by=USER, follow_up=(None, 7))
    moved = world.case(case).wait_until
    assert moved == waited + timedelta(days=4)
    assert any("moved to" in line for line in world.said(case))
    # Nothing goes before the new day.
    world.later(days=3, minutes=1)
    await world.engine.run_due(TENANT)
    assert world.case(case).attempts == 1


async def test_an_overdue_reminder_goes_on_the_next_pass() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    world.later(days=2)
    await world.engine.edit_request(TENANT, case.id, by=USER, follow_up=(None, 1))
    found = world.case(case)
    assert found.wait_until is not None and found.wait_until <= world.clock
    assert any("next pass" in line for line in world.said(case))
    await world.engine.run_due(TENANT)
    reminders = [
        m.attempt
        for m in world.store.message_rows.values()
        if m.case_id == case.id and m.kind == "doctor_request"
    ]
    assert reminders == [0, 1]


async def _save_days(world: World, days: int) -> None:
    desk = IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock)
    agent = await world.store.agent(TENANT)
    assert agent is not None
    await desk.save_settings(
        TENANT, ADMIN, replace(agent.settings, doctor_reminder_days=days), agent.branch
    )


async def test_a_change_of_the_client_settings_moves_waiting_reminders() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    waited = world.case(case).wait_until
    assert waited is not None
    await _save_days(world, 10)
    assert world.case(case).wait_until == waited + timedelta(days=7)
    assert any("Your settings changed the days" in line for line in world.said(case))


async def test_an_order_with_its_own_days_keeps_them_when_the_settings_change() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    await world.engine.edit_request(TENANT, case.id, by=USER, follow_up=(None, 5))
    kept = world.case(case).wait_until
    await _save_days(world, 10)
    assert world.case(case).wait_until == kept

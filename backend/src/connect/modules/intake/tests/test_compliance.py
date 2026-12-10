"""The compliance monitor: dates, the four lists, and asking the doctor. Invented data."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.compliance import (
    ComplianceList,
    ComplianceRules,
    OrderFacts,
    add_months,
    check_rules,
    compliance_rows,
    days_left,
    is_soon,
    left_words,
    may_send_again,
    prescription_ends,
)
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.common.errors import ValidationError

ACTOR = Actor(USER, administrator=False)
SOON: dict[ComplianceList, int] = {
    "authorization": 30,
    "prescription": 30,
    "notes": 30,
    "usage": 30,
}


# ---- dates -------------------------------------------------------------------------------


def test_months_are_added_to_the_same_day_or_the_last_of_the_month() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)


def test_a_prescription_runs_out_after_its_length_of_need() -> None:
    assert prescription_ends("2025-12-10", "2025-12-01", 12) == date(2026, 12, 10)
    assert prescription_ends("", "2025-12-01", 6) == date(2026, 6, 1)
    assert prescription_ends("2025-12-10", "", 99) is None  # lifetime
    assert prescription_ends("2025-12-10", "", None) is None  # not known
    assert prescription_ends("", "", 12) is None
    assert prescription_ends("not a date", "", 12) is None


def test_days_left_and_soon() -> None:
    today = date(2026, 11, 23)
    assert days_left(today, date(2026, 12, 23)) == 30
    assert days_left(today, date(2026, 11, 17)) == -6
    assert is_soon(30, 30) and not is_soon(31, 30) and is_soon(-6, 30)
    assert left_words(-6) == "Overdue 6 days" and left_words(-1) == "Overdue 1 day"
    assert left_words(0) == "Today" and left_words(1) == "1 day" and left_words(13) == "13 days"


def test_a_row_is_asked_again_only_after_the_interval() -> None:
    now = datetime(2026, 11, 23, 15, tzinfo=UTC)
    assert may_send_again(None, now, 3)
    assert not may_send_again(now - timedelta(days=2, hours=23), now, 3)
    assert may_send_again(now - timedelta(days=3), now, 3)


def test_the_rules_are_checked() -> None:
    with pytest.raises(ValidationError):
        check_rules(ComplianceRules(soon_days={**SOON, "notes": 0}))
    with pytest.raises(ValidationError):
        check_rules(ComplianceRules(soon_days=SOON, notes_every_months=6))
    check_rules(ComplianceRules(soon_days=SOON, notes_every_months=6, notes_hcpcs=("E0601",)))


def test_the_lists_hold_what_is_soon_soonest_first() -> None:
    today = date(2026, 11, 23)
    patient = uuid4()

    def order(number: str, **changes: object) -> OrderFacts:
        base = OrderFacts(
            case_id=uuid4(),
            order_id=uuid4(),
            order_number=number,
            patient_id=patient,
            patient="T.S.",
            codes=("E0601",),
            made_on=date(2026, 1, 10),
        )
        return replace(base, **changes)  # pyright: ignore[reportArgumentType]

    orders = [
        order("ORD-1", authorization_ends="2026-12-06", authorization_number="AV-1"),
        order("ORD-2", authorization_ends="2027-03-01"),
        order("ORD-3", signed_date="2025-12-10", length_of_need=12, doctor="Dr. Pat Example"),
        order("ORD-4", signed_date="2025-12-10", length_of_need=99),
        order("ORD-5", codes=("A7030",)),
    ]
    rules = ComplianceRules(soon_days=SOON, notes_every_months=11, notes_hcpcs=("e0601",))
    lists = compliance_rows(
        orders, rules, today, notes_seen={patient: date(2026, 1, 1)}, last_sent={}
    )
    assert [r.order_number for r in lists["authorization"]] == ["ORD-1"]
    assert lists["authorization"][0].days_left == 13
    assert lists["authorization"][0].reference == "AV-1"
    assert [r.order_number for r in lists["prescription"]] == ["ORD-3"]
    assert lists["prescription"][0].reference == "Dr. Pat Example"
    # Notes: every 11 months from 10 January (the order is newer than the notes seen).
    assert [r.due for r in lists["notes"]] == [date(2026, 12, 10)] * 4
    assert lists["usage"] == []


# ---- asking the doctor -------------------------------------------------------------------


async def _finished(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    await world.engine.event(TENANT, case.id, "registered")
    case = await world.engine.event(TENANT, case.id, "setup_done")
    assert case.state == "done"
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(
        order,
        authorization_expires="2026-12-06",
        authorization_number="AV-0001",
        signed_date="2025-12-10",
        extras=replace(order.extras, length_of_need=12),
    )
    # Batch 5: the approved authorization's own end date is the one the monitor reads.
    for auth in await world.authorizations.for_case(TENANT, case.id):
        if auth.status == "approved":
            await world.auth_store.save(replace(auth, ends="2026-12-06", number="AV-0001"))
    return case


async def test_one_call_gives_every_list_with_initials_only() -> None:
    world = World()
    case = await _finished(world)
    monitor = await world.compliance().monitor(TENANT)
    assert {name: len(rows) for name, rows in monitor.lists.items()} == {
        "authorization": 1,
        "prescription": 1,
        "notes": 0,
        "usage": 0,
    }
    row = monitor.lists["authorization"][0]
    assert (row.patient, row.case_id, row.reference) == ("T.S.", case.id, "AV-0001")
    assert not monitor.usage_connected and not monitor.auto and not monitor.shadow


async def test_an_old_order_stays_on_the_monitor_behind_thousands_of_newer_cases() -> None:
    # B3: the monitor read only the newest 5,000 cases, so an older active order vanished.
    world = World()
    case = await _finished(world)
    for n in range(5001):
        filler = replace(case, id=uuid4(), number=f"IN-9{n:05d}", order_id=None, state="closed")
        world.store.cases[filler.id] = filler
    monitor = await world.compliance().monitor(TENANT)
    assert [row.case_id for row in monitor.lists["authorization"]] == [case.id]


async def test_asking_sends_one_request_per_order_and_never_twice_in_the_interval() -> None:
    world = World()
    case = await _finished(world)
    desk = world.compliance()
    monitor = await desk.monitor(TENANT)
    keys = [monitor.lists["authorization"][0].key, monitor.lists["prescription"][0].key]
    before = len(world.outbox.all("fax"))
    result = await desk.ask(TENANT, ACTOR, keys)
    assert (result.sent, result.held, result.skipped) == (1, 0, ())
    faxes = world.outbox.all("fax")
    assert len(faxes) == before + 1
    body = faxes[-1].body
    assert "A new signed prescription for E0601, E0562" in body
    assert "renew the prior authorization" in body and "T.S." in body
    assert "Testa" not in body
    sent = [m for m in world.store.message_rows.values() if m.kind == "compliance_request"]
    assert len(sent) == 1 and sent[0].status == "sent" and sent[0].audience == "doctor"
    # The same rows again, the same day: nothing is sent.
    with pytest.raises(ValidationError, match="asked in the last 3 days"):
        await desk.ask(TENANT, ACTOR, keys)
    assert len(world.outbox.all("fax")) == before + 1
    monitor = await desk.monitor(TENANT)
    assert monitor.lists["authorization"][0].last_sent == world.clock
    # After the reminder interval the row may be asked again.
    world.later(days=3)
    again = await desk.ask(TENANT, ACTOR, keys[:1])
    assert again.sent == 1 and len(world.outbox.all("fax")) == before + 2
    assert "Asked the doctor for 2 renewal documents with the order status form." in world.said(
        case
    )


async def test_shadow_sends_nothing() -> None:
    world = World()
    await _finished(world)
    settings = world.store.agents[TENANT].settings
    world.set_settings(autonomy={**settings.autonomy, "document_chaser": "shadow"})
    desk = world.compliance()
    monitor = await desk.monitor(TENANT)
    assert monitor.shadow
    before = len(world.outbox.all("fax"))
    result = await desk.ask(TENANT, ACTOR, [monitor.lists["authorization"][0].key])
    assert (result.sent, result.held) == (0, 1)
    assert len(world.outbox.all("fax")) == before
    held = [m for m in world.store.message_rows.values() if m.kind == "compliance_request"]
    assert [m.status for m in held] == ["held"]


async def test_the_pass_sends_only_when_the_client_switched_it_on() -> None:
    world = World()
    await _finished(world)
    desk = world.compliance()
    before = len(world.outbox.all("fax"))
    assert await desk.auto(TENANT) is None
    assert len(world.outbox.all("fax")) == before
    world.set_settings(compliance_auto=True)
    result = await desk.auto(TENANT)
    assert result is not None and result.sent == 1
    assert len(world.outbox.all("fax")) == before + 1
    # The next pass, minutes later, sends nothing more.
    world.later(minutes=5)
    assert await desk.auto(TENANT) is None
    assert len(world.outbox.all("fax")) == before + 1


async def test_unknown_rows_and_usage_are_not_sent() -> None:
    world = World()
    await _finished(world)
    with pytest.raises(ValidationError):
        await world.compliance().ask(TENANT, ACTOR, ["usage:x:2026-12-01", "made-up"])
    with pytest.raises(ValidationError):
        await world.compliance().ask(TENANT, ACTOR, [" "])

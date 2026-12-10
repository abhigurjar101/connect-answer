"""The client's wireframes W6 to W10: the work list's order type, assignee and filters;
the prior authorization log's details and call back day; the doctor request's reminders
still to come, per-order schedule, patient text tick and the form's NPI and item sentence;
the compliance monitor's statuses, actions and queue; and payer matching by state and
member ID prefix. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.coverage.domain.payers import Payer, clean_payer, match_payers, member_prefix
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.domain.authorization import (
    CallRecord,
    SubmissionDetails,
    callback_due,
    clean_call,
    clean_submission,
    fee_schedule_name,
)
from connect.modules.intake.domain.board import clean_filter
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.compliance import (
    ComplianceList,
    ComplianceRules,
    OrderFacts,
    compliance_rows,
    row_status,
)
from connect.modules.intake.domain.doctor_request import RequestEdits, edits_json, edits_of
from connect.modules.intake.domain.forms import order_status_form, ordered_sentence
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.request_tracking import clean_override, plan_of, schedule
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
OTHER = UUID("55555555-5555-4555-8555-555555555555")
ACTOR = Actor(USER, administrator=True)


class Listed:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(USER, "Sample Manager"), Worker(OTHER, "Jo Sample")]


def _desk(world: World) -> IntakeDesk:
    return IntakeDesk(
        world.store, world.engine, files=world.files, now=lambda: world.clock, workers=Listed()
    )


def _someone_else(text: str) -> str:
    return (
        text.replace("Testa Sampleton", "Rowan Exampleton")
        .replace("03/04/1957", "05/06/1960")
        .replace("ZZT0001234", "ZZT0009999")
        .replace("(555) 010-0142", "(555) 010-0188")
    )


# ---- W6 the work list ------------------------------------------------------------------


async def test_the_work_list_shows_order_type_and_assignee_and_filters_on_the_server() -> None:
    world = World()
    one = await world.one(FIRST_PAGE)
    two = await world.one(_someone_else(CPAP_FAX))
    await world.store.save_case(replace(world.case(two), assigned_to=OTHER))
    desk = _desk(world)

    work = await desk.work(TENANT, USER, clean_filter())
    rows = {row.case.id: row for row in work.rows}
    assert set(rows) == {one.id, two.id} and not work.filtered
    assert rows[two.id].assigned_name == "Jo Sample"  # the person, not the AI team member
    assert rows[one.id].assigned_name == ""
    with_order = [row for row in work.rows if row.case.order_id is not None]
    assert with_order
    for row in with_order:
        order = world.store.orders[row.case.order_id]  # pyright: ignore[reportArgumentType]
        assert row.order_type == order.extras.order_type
        if row.order_type:
            assert row.order_type_label
    assert [key for key, _label in work.payers] == ["SHP01"]

    mine = await desk.work(TENANT, USER, clean_filter(assignee=str(OTHER)))
    assert [row.case.id for row in mine.rows] == [two.id] and mine.filtered
    assert sum(count for _status, count in mine.counts) == 1  # the strip counts the rows shown
    nobody = await desk.work(TENANT, USER, clean_filter(assignee="unassigned"))
    assert [row.case.id for row in nobody.rows] == [one.id]
    me = await desk.work(TENANT, OTHER, clean_filter(assignee="me"))
    assert [row.case.id for row in me.rows] == [two.id]
    other_payer = await desk.work(TENANT, USER, clean_filter(payers=["NOPE1"]))
    assert other_payer.rows == () and [k for k, _l in other_payer.payers] == ["SHP01"]
    today = world.clock.date()
    later = await desk.work(
        TENANT, USER, clean_filter(received_from=(today + timedelta(days=2)).isoformat())
    )
    assert later.rows == ()
    around = await desk.work(
        TENANT,
        USER,
        clean_filter(
            received_from=(today - timedelta(days=1)).isoformat(),
            received_to=(today + timedelta(days=1)).isoformat(),
        ),
    )
    assert len(around.rows) == 2
    # Without a filter, as before.
    assert len((await desk.work(TENANT)).rows) == 2


# ---- W7 the prior authorization log --------------------------------------------------------


def test_a_submission_keeps_portal_units_and_document_kinds() -> None:
    kinds = ("prescription", "chart_notes", "study")
    cleaned = clean_submission(
        SubmissionDetails(" Availity ", " 1 unit,  13 months ", ("prescription", "study", "study")),
        channel="portal",
        kinds=kinds,
    )
    assert cleaned == SubmissionDetails("Availity", "1 unit, 13 months", ("prescription", "study"))
    with pytest.raises(ValidationError, match="from the list"):
        clean_submission(SubmissionDetails(documents=("payslip",)), channel="portal", kinds=kinds)
    with pytest.raises(ValidationError, match="portal submission"):
        clean_submission(SubmissionDetails(portal="Availity"), channel="fax", kinds=kinds)


def test_a_call_back_day_goes_only_with_a_request_the_payer_still_has() -> None:
    called = datetime(2026, 11, 23, 15, 0, tzinfo=NOW.tzinfo)
    ok = clean_call(CallRecord(called, "Rep", "R1", "pending", callback_on="2026-11-27"), called)
    assert ok.callback_on == "2026-11-27"
    with pytest.raises(ValidationError, match="before the call"):
        clean_call(CallRecord(called, "Rep", "R1", "pending", callback_on="2026-11-20"), called)
    with pytest.raises(ValidationError, match="still has"):
        clean_call(
            CallRecord(called, "Rep", "R1", "denied", reason="No.", callback_on="2026-11-27"),
            called,
        )
    with pytest.raises(ValidationError, match="90 days"):
        clean_call(CallRecord(called, "Rep", "R1", "pending", callback_on="2027-06-01"), called)
    due = callback_due("2026-11-27", "America/New_York")
    assert (due.hour, due.date()) == (8, date(2026, 11, 27))


def test_the_fee_schedule_line_is_named() -> None:
    assert fee_schedule_name("", "", "") == "Default fee schedule"
    assert fee_schedule_name("SHP01", "Sample Health Plan", "2026-01-01") == (
        "Sample Health Plan fee schedule, from 2026-01-01"
    )


async def test_a_logged_portal_submission_keeps_its_details_and_who_logged_it() -> None:
    world = World()
    world.engine._outside = replace(world.outside, authorization=None)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    await world.engine.record_submission(
        TENANT,
        case.id,
        channel="portal",
        submitted_at=world.clock,
        reference="AV-1",
        by=USER,
        details=SubmissionDetails("Availity", "1 unit, 13 months", ("prescription", "study")),
    )
    line = world.auth_store.log[-1]
    assert (line.portal, line.units_requested, line.documents, line.by) == (
        "Availity",
        "1 unit, 13 months",
        ("prescription", "study"),
        USER,
    )
    assert line.result == "Submitted by a person, by portal on Availity."


async def test_a_call_back_day_holds_the_checks_and_reminds_a_person_that_day() -> None:
    world = World()
    world.engine._outside = replace(world.outside, authorization=None)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    case = await world.engine.record_submission(
        TENANT, case.id, channel="phone", submitted_at=world.clock, reference="", by=USER
    )
    callback = (world.clock + timedelta(days=4)).date().isoformat()
    case = await world.engine.record_call(
        TENANT,
        case.id,
        CallRecord(world.clock, "Rep Example", "C-7", "pending", callback_on=callback),
        by=USER,
    )
    call = world.auth_store.log[-1]
    assert (call.action, call.callback_on) == ("call", callback)
    assert f"Call back on {callback}." in call.result
    auth = next(a for a in world.auth_store.rows.values() if a.case_id == case.id and a.open)
    assert auth.next_check == callback_due(callback, "America/New_York")
    assert world.case(case).state == "waiting"
    # The days before: the order keeps waiting, no checks are counted.
    world.later(days=3)
    await world.engine.run_due(TENANT)
    assert world.case(case).state == "waiting"
    # On the day: a person is reminded to call, and the reminder is in the log.
    world.clock = callback_due(callback, "America/New_York") + timedelta(minutes=1)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.state, case.reason) == ("needs_person", "authorization_no_answer")
    assert f"asked for a call back on {callback}" in case.detail
    assert world.auth_store.log[-1].result.startswith(f"Call back day {callback}")
    # "Check the status again" goes on to a check, not to the same reminder.
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("check_again", {}), by=USER)
    case = world.case(case)
    assert (case.state, case.reason) == ("waiting", None)
    reminders = [line for line in world.auth_store.log if line.result.startswith("Call back day")]
    assert len(reminders) == 1


# ---- W8 the doctor request over time --------------------------------------------------------


def test_the_reminders_still_to_come_and_the_escalation_day() -> None:
    plan = plan_of(RequestEdits(), reminders=2, days=3, text_patient=True)
    assert not plan.own
    start = date(2026, 11, 21)
    before = schedule(0, start, plan)
    assert [(s.on.isoformat(), s.kind) for s in before] == [
        ("2026-11-21", "request"),
        ("2026-11-24", "reminder"),
        ("2026-11-27", "final"),
        ("2026-11-30", "escalate"),
    ]
    waiting = schedule(1, date(2026, 11, 24), plan)
    assert [(s.attempt, s.label) for s in waiting] == [
        (1, "Reminder 1"),
        (2, "Final reminder (reminder 2)"),
        (3, "No reply after the final reminder: a person is asked"),
    ]
    done = schedule(3, date(2026, 11, 30), plan)
    assert [(s.on.isoformat(), s.kind) for s in done] == [("2026-11-30", "escalate")]
    # A person's own schedule for one order wins over the settings.
    own = plan_of(
        RequestEdits(reminders=1, reminder_days=7), reminders=2, days=3, text_patient=False
    )
    assert (own.reminders, own.days, own.own) == (1, 7, True)
    assert [s.on.isoformat() for s in schedule(1, date(2026, 11, 28), own)] == [
        "2026-11-28",
        "2026-12-05",
    ]
    with pytest.raises(ValidationError):
        clean_override(11, None)
    with pytest.raises(ValidationError):
        clean_override(None, 0)


def test_the_request_edits_keep_the_schedule_and_the_tick() -> None:
    edits = RequestEdits(reminders=1, reminder_days=5, text_patient=False)
    assert edits_of(edits_json(edits)) == edits
    assert edits_json(RequestEdits()) is None
    assert edits_of({"reminders": True, "text_patient": "yes"}) == RequestEdits()


async def test_a_per_order_schedule_changes_the_final_reminder_and_the_escalation() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert case.attempts == 1
    case = await world.engine.edit_request(TENANT, case.id, by=USER, follow_up=(1, 2))
    view = await world.engine.request_view(TENANT, case.id)
    assert view.plan is not None and (view.plan.reminders, view.plan.days) == (1, 2)
    assert [s.kind for s in view.upcoming] == ["final", "escalate"]
    world.clock = world.case(case).wait_until or world.clock
    await world.engine.run_due(TENANT)
    requests = [
        (m.attempt, m.final)
        for m in world.store.message_rows.values()
        if m.case_id == case.id and m.kind == "doctor_request"
    ]
    assert requests == [(0, False), (1, True)]  # reminder 1 is the final one for this order
    world.later(days=2, minutes=1)
    await world.engine.run_due(TENANT)
    assert world.case(case).reason == "doctor_not_responding"
    # Cleared, the settings apply again.
    await world.engine.edit_request(TENANT, case.id, by=USER, follow_up=(None, None))
    assert world.case(case).doctor_request.reminders is None


async def _no_fax_number(world: World) -> Case:
    patient = await _consenting(world)
    case = await world.one(FIRST_PAGE.replace("   Fax: (555) 010-0199", ""))
    assert case.reason == "doctor_not_responding" and case.attempts == 0
    assert case.patient_id == patient
    return case


async def _consenting(world: World) -> UUID:
    from connect.modules.intake.tests.test_messages import (
        _known_patient,  # pyright: ignore[reportPrivateUsage]
    )

    return (await _known_patient(world, Consent(text=True, phone="5550100142"))).id


async def test_the_text_patient_tick_per_order_still_needs_consent() -> None:
    world = World()
    case = await _no_fax_number(world)
    await world.engine.edit_request(TENANT, case.id, by=USER, text_patient="off")
    item = world.open_item(case)
    await world.engine.resolve(
        TENANT, item.id, Resolution("retry", {"physician_fax": "5550100199"}), by=USER
    )
    kinds = [m.kind for m in world.store.message_rows.values() if m.case_id == case.id]
    assert "doctor_request" in kinds and "waiting_on_doctor" not in kinds

    on = World()
    on.set_settings(text_waiting_on_doctor=False)
    case = await _no_fax_number(on)
    await on.engine.edit_request(TENANT, case.id, by=USER, text_patient="on")
    item = on.open_item(case)
    await on.engine.resolve(
        TENANT, item.id, Resolution("retry", {"physician_fax": "5550100199"}), by=USER
    )
    sent = [(m.kind, m.status) for m in on.store.message_rows.values() if m.case_id == case.id]
    assert ("waiting_on_doctor", "delivered") in sent


async def test_the_tick_without_consent_sends_nothing() -> None:
    world = World()
    world.set_settings(text_waiting_on_doctor=False)
    case = await world.one(FIRST_PAGE.replace("   Fax: (555) 010-0199", ""))
    await world.engine.edit_request(TENANT, case.id, by=USER, text_patient="on")
    item = world.open_item(case)
    await world.engine.resolve(
        TENANT, item.id, Resolution("retry", {"physician_fax": "5550100199"}), by=USER
    )
    sent = [(m.kind, m.status) for m in world.store.message_rows.values() if m.case_id == case.id]
    assert ("waiting_on_doctor", "no_consent") in sent
    assert world.outbox.all("text") == []


def test_the_form_names_the_doctors_npi_and_the_items_ordered() -> None:
    assert ordered_sentence([("CPAP device", "E0601"), ("Full face mask", "A7030")]) == (
        "We received your order for: CPAP device (E0601), full face mask (A7030)."
    )
    assert ordered_sentence([("", "E0601")]) == "We received your order for: E0601."
    assert ordered_sentence([]) == "We received your order."
    form = order_status_form(
        client_name="Sample Medical Supply",
        client_phone="5550100000",
        client_fax="5550100001",
        doctor_name="Dr. Pat Exampleson",
        doctor_fax="5550100199",
        doctor_npi="1999999984",
        reference="ABCDE12345",
        date="Nov 21, 2026",
        patient_initials="T.S.",
        patient_dob="03/04/1957",
        order_number="ORD-1",
        missing=("Chart notes",),
        ordered=[("CPAP device", "E0601")],
    )
    assert form.to_lines == ("To: Dr. Pat Exampleson", "NPI: 1999999984", "Fax: 5550100199")
    assert form.intro.startswith("We received your order for: CPAP device (E0601).")
    assert form.about_lines[0].startswith("Patient: T.S.")  # initials, as decided (P18)


async def test_the_faxed_form_carries_the_npi_and_the_item_codes() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    from connect.modules.intake.application.request_forms import request_form

    form = request_form(
        world.case(case),
        order,
        world.store.agents[TENANT].settings,
        "5550100199",
        rule_sets=list(world.store.rules.values()),
        note_template="",
        date="Nov 21, 2026",
    )
    assert "NPI: 1999999984" in form.to_lines
    assert form.intro.startswith("We received your order for: E0601, E0562.")
    assert "Testa" not in form.intro


# ---- W9 the compliance monitor ---------------------------------------------------------------

SOON: dict[ComplianceList, int] = {
    "authorization": 30,
    "prescription": 60,
    "notes": 30,
    "usage": 30,
}


def test_each_row_has_a_status_from_its_days_and_list() -> None:
    assert row_status("authorization", 13, 14) == "renewal_due"
    assert row_status("authorization", 20, 14) == "upcoming"
    assert row_status("prescription", 19, 30) == "expiring"
    assert row_status("prescription", 55, 30) == "upcoming"
    assert row_status("notes", -6, 14) == "overdue"
    assert row_status("usage", 27, 14) == "scheduled"
    assert row_status("prescription", 1, 1) == "expiring"
    order = OrderFacts(
        case_id=UUID(int=1),
        order_id=UUID(int=2),
        order_number="ORD-1",
        patient_id=UUID(int=3),
        patient="T.S.",
        codes=("E0601",),
        made_on=date(2025, 1, 1),
        authorization_number="AV-1",
        authorization_ends="2026-12-06",
        signed_date="2025-12-10",
        length_of_need=12,
    )
    lists = compliance_rows(
        [order],
        ComplianceRules(soon_days=SOON, due_days=20),
        date(2026, 11, 23),
        notes_seen={},
        last_sent={},
        queued=frozenset({"authorization:00000000-0000-0000-0000-000000000002:2026-12-06"}),
    )
    [auth] = lists["authorization"]
    [rx] = lists["prescription"]
    assert (auth.status, auth.queued) == ("renewal_due", True)
    assert (rx.status, rx.queued) == ("expiring", False)


async def test_rows_are_queued_and_sent_in_one_go() -> None:
    from connect.modules.intake.tests.test_compliance import (
        _finished,  # pyright: ignore[reportPrivateUsage]
    )

    world = World()
    await _finished(world)
    desk = world.compliance()
    monitor = await desk.monitor(TENANT)
    keys = [monitor.lists["authorization"][0].key, monitor.lists["prescription"][0].key]
    assert await desk.queue(TENANT, keys) == 2
    assert await desk.queue(TENANT, keys) == 0  # already in the queue
    assert sorted(await desk.queued_keys(TENANT)) == sorted(keys)
    before = len(world.outbox.all("fax"))
    result = await desk.ask(TENANT, ACTOR, await desk.queued_keys(TENANT))
    assert result.sent == 1 and len(world.outbox.all("fax")) == before + 1
    assert await desk.queued_keys(TENANT) == []  # sent rows leave the queue
    assert await desk.queue(TENANT, keys[:1], queued=False) == 0
    with pytest.raises(ValidationError):
        await desk.queue(TENANT, ["authorization:nope:2026-01-01"])


# ---- W10 payer matching ----------------------------------------------------------------------


def test_the_member_id_prefix_is_its_leading_letters() -> None:
    assert member_prefix("XQB123456789") == "XQB"
    assert member_prefix("xqb-1234") == "XQB"
    assert member_prefix("1EG4TE5MK73") == ""
    assert member_prefix("W1234") == ""


def test_state_and_member_prefix_move_the_match_and_say_why() -> None:
    blue = Payer("BCBS1", "Blue Advantage HMO", states=("TX",), member_prefixes=("XQB",))
    anthem = Payer("ANT01", "Anthem Blue Advantage", states=("CA",), member_prefixes=("ZZQ",))
    plain = Payer("BLU02", "Blue Advantage Plan")
    found = match_payers(
        "Blue Advantage HMO", [anthem, plain, blue], 3, state="TX", member_id="XQB123456789"
    )
    assert found[0].payer.payer_id == "BCBS1"
    first = found[0]
    assert first.reasons == ("name", "state", "member ID prefix XQB")
    assert first.reason_words == "Name + state + member ID prefix XQB"
    assert [g.payer.payer_id for g in found] == ["BCBS1", "BLU02", "ANT01"]
    # Anthem's name alone matches well; its state and prefix disagree and move it down.
    assert match_payers("Anthem Blue Advantage", [anthem])[0].score == 1.0
    assert found[2].score < 0.6 and found[2].reasons == ("name",)
    # Without the signals, as before.
    assert match_payers("Blue Advantage HMO", [blue])[0].reasons == ("name",)
    # A weaker name counts when the prefix is the payer's own.
    weak = match_payers("BA HMO plan", [blue], member_id="XQB1")
    assert [(g.payer.payer_id, g.reasons) for g in weak] == [
        ("BCBS1", ("name", "member ID prefix XQB"))
    ]
    assert match_payers("BA HMO plan", [blue]) == ()


def test_a_payers_states_and_prefixes_are_checked() -> None:
    payer = clean_payer(Payer("P1", "Sample", states=(" tx", "TX"), member_prefixes=("xqb",)))
    assert (payer.states, payer.member_prefixes) == (("TX",), ("XQB",))
    with pytest.raises(ValidationError, match="two letters"):
        clean_payer(Payer("P1", "Sample", states=("Texas",)))
    with pytest.raises(ValidationError, match="prefix"):
        clean_payer(Payer("P1", "Sample", member_prefixes=("X",)))


async def test_the_eligibility_tries_keep_why_each_payer_matched() -> None:
    world = World()
    world.payer_list = [
        replace(p, states=("TX",), member_prefixes=("ZZT",)) if p.payer_id == "SHP01" else p
        for p in world.payer_list
    ]
    case = await world.one()
    tries = world.case(case).eligibility_tries
    assert tries and tries[0].reasons == "Name + state + member ID prefix ZZT"


async def test_member_id_and_group_from_the_panel_follow_to_the_patient() -> None:
    world = World()
    case = await world.one()
    desk = _desk(world)
    saved = await desk.save_member(
        TENANT, ACTOR, case.id, member_id=" ZZT0005555 ", group_number="GRP7"
    )
    assert (saved.value("member_id"), saved.value("group_number")) == ("ZZT0005555", "GRP7")
    assert saved.ahead == ()
    patient = world.patient(saved.patient_id)  # pyright: ignore[reportArgumentType]
    assert (patient.details.member_id, patient.details.group_number) == ("ZZT0005555", "GRP7")
    with pytest.raises(ValidationError):
        await desk.save_member(TENANT, ACTOR, case.id, member_id="  ", group_number="")

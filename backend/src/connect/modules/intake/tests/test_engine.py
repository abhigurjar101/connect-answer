"""Whole orders through the engine, from fax to hand-over, with simulated outside systems."""

from __future__ import annotations

from dataclasses import replace

import pytest

from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at
from connect.platform.common.errors import ConflictError, ValidationError

CONSENT = Consent(text=True, phone="5550100142")


async def _settle(world: World, case: Case, action: str, note: str = "", **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values, note), by=USER)


async def _to_registration(world: World, text: str = CPAP_FAX) -> Case:
    case = await world.one(text)
    assert (case.stage, case.state, case.waiting_for) == (
        "authorization",
        "waiting",
        "authorization",
    )
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    return world.case(case)


async def test_a_clean_order_goes_from_fax_to_the_clients_system() -> None:
    world = World()
    case = await _to_registration(world)
    assert case.stage == "registration"
    assert case.reason == "patient_not_responding"  # no consent on file yet

    patient = world.patient(case.patient_id)  # pyright: ignore[reportArgumentType]
    assert patient.details.last_name == "Sampleton"
    await world.patients.save_consent(TENANT, patient.id, CONSENT)
    case = await _settle(world, case, "retry", phone="5550100142")
    assert (case.stage, case.waiting_for) == ("registration", "patient")
    assert "sign your forms here" in world.outbox.all("text")[0].body

    case = await world.engine.event(TENANT, case.id, "registered")
    assert (case.stage, case.state, case.waiting_for) == ("schedule", "waiting", "setup")
    case = await world.engine.event(TENANT, case.id, "setup_done")
    assert (case.stage, case.state) == ("done", "done")

    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.state == "done"
    assert order.authorization_number.startswith("AUTH")
    assert order.same_similar == "None found."
    entered = world.dme.orders[order.external_id]
    assert [line.hcpcs for line in entered.lines] == ["E0601", "E0562"]
    assert entered.authorization_number == order.authorization_number
    assert case.share_cents == 24000  # 20% of $1,200
    assert not any("Needs you: Ready for review" in line for line in world.said(case))

    world.later(days=3)
    await world.engine.run_due(TENANT)
    assert "how is your new equipment" in world.outbox.all("text")[-1].body
    assert world.case(case).wait_until is None


async def test_activity_lines_carry_no_patient_detail() -> None:
    world = World()
    await _to_registration(world)
    said = " ".join(world.said()).casefold()
    for secret in ("testa", "sampleton", "1957", "zzt0001234", "g47"):
        assert secret not in said


async def test_missing_documents_are_asked_for_once_and_the_reply_resumes_the_order() -> None:
    world = World()
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.stage, case.state, case.waiting_for) == ("documents", "waiting", "doctor")
    assert case.missing == ("The sleep study", "AHI")
    request = world.outbox.all("fax")[0]
    assert request.to == "5550100199"
    assert "1. The sleep study" in request.body and "2. AHI" in request.body
    assert "T.S." in request.body and "Sampleton" not in request.body

    reply = (
        "SLEEP STUDY\nPatient: Testa Sampleton\nDOB: 03/04/1957\n"
        "Member ID: ZZT0001234\nAHI: 22\nHCPCS: E0601, E0562\n"
    )
    filed = await world.one(reply)
    assert filed.state == "closed" and filed.filed_on == case.order_id
    resumed = world.case(case)
    assert resumed.stage == "authorization"
    assert len(world.store.orders) == 1
    assert any("filed on it" in line for line in world.said(case))


async def test_the_doctor_is_reminded_then_a_person_is_asked() -> None:
    world = World()
    case = await world.one(CPAP_FAX.split("\f")[0])
    for _ in range(2):
        world.later(days=4)
        await world.engine.run_due(TENANT)
    assert len(world.outbox.all("fax")) == 3
    faxes = world.outbox.all("fax")
    assert faxes[1].subject.startswith("REMINDER")
    # The last reminder says it is the last.
    assert faxes[-1].subject.startswith("FINAL REMINDER")
    world.later(days=4)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "doctor_not_responding"
    assert len(world.outbox.all("fax")) == 3


async def test_readings_that_disagree_wait_for_a_person_and_keep_the_persons_answer() -> None:
    world = World()

    class OffByOne:
        def propose(self, **kwargs: object):  # type: ignore[no-untyped-def]
            values = world.outside.first.propose(**kwargs)  # pyright: ignore
            return [
                replace(v, value="1957-03-05", quote="Order date: 11/02/2026")
                if v.name == "patient_dob"
                else v
                for v in values
            ]

    world.engine._outside = replace(world.outside, second=OffByOne())  # pyright: ignore
    case = await world.one()
    assert (case.stage, case.reason) == ("read", "confirm_field")
    item = world.open_item(case)
    assert [choice.key for choice in item.choices] == ["patient_dob"]
    with pytest.raises(ValidationError):
        await _settle(world, case, "values", patient_dob="5/6/49")
    case = await _settle(world, case, "values", patient_dob="03/04/1957")
    assert case.stage == "authorization"
    dob = next(value for value in case.values if value.name == "patient_dob")
    assert (dob.value, dob.source) == ("1957-03-04", "person")
    with pytest.raises(ConflictError):
        await world.engine.resolve(TENANT, item.id, Resolution("values"), by=USER)


async def test_a_second_fax_for_the_same_person_links_to_the_patient_on_file() -> None:
    world = World()
    first = await world.one()
    other_product = CPAP_FAX.split("\f")[0].replace("E0601, E0562", "E0570")
    second = await world.one(other_product)
    assert second.patient_id == first.patient_id
    assert "patient:existing" in second.marks
    assert len(world.contact_store.rows) == 1
    assert len(world.store.orders) == 2


async def test_same_name_and_birth_date_without_a_third_identifier_goes_to_a_person() -> None:
    world = World()
    first = await world.one()
    lookalike = (
        CPAP_FAX.replace("ZZT0001234", "OTHER777")
        .replace("(555) 010-0142", "(555) 010-0177")
        .replace("75001", "75999")
    )
    second = await world.one(lookalike)
    assert second.reason == "which_patient"
    second = await _settle(world, second, str(first.patient_id))
    assert second.patient_id == first.patient_id
    # The same products are already on an open order, so the fax is filed there.
    assert second.state == "closed" and second.filed_on == first.order_id


async def test_a_fax_with_two_patients_becomes_two_cases() -> None:
    world = World()
    other = (
        CPAP_FAX.split("\f")[0]
        .replace("Testa Sampleton", "Riley Fixture")
        .replace("ZZT0001234", "TEST555000")
        .replace("03/04/1957", "07/21/1962")
    )
    cases = await world.fax(CPAP_FAX + "\f" + other)
    assert [case.part for case in cases] == [1, 2]
    assert len({case.patient_id for case in cases}) == 2
    assert [len(case.documents) for case in cases] == [2, 1]


async def test_a_product_without_rules_is_qualified_by_a_person() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("E0601, E0562", "K0001"))
    assert case.reason == "qualify_by_hand"
    assert "K0001" in case.detail
    case = await _settle(world, case, "qualifies")
    assert case.reason == "confirm_no_authorization"  # no fee line for K0001
    case = await _settle(world, case, "not_needed")
    assert case.stage == "registration"


async def test_an_unknown_member_tries_the_closest_payers_then_asks() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "UNKNOWN42"))
    assert case.reason == "insurance_problem"
    assert "did not know this member" in case.detail
    case = await _settle(
        world,
        case,
        "phone_verified",
        spoke_to="Rep at the payer",
        reference="CALL-1",
        date="11/23/2026",
        active="yes",
    )
    assert case.stage == "authorization"


async def test_inactive_coverage_and_a_similar_item_each_stop_for_a_person() -> None:
    world = World()
    lapsed = await world.one(CPAP_FAX.replace("ZZT0001234", "LAPSED0001"))
    assert (lapsed.reason, lapsed.detail) == ("insurance_problem", "The coverage is not active.")
    similar = await World().one(CPAP_FAX.replace("ZZT0001234", "ZZT00012SS"))
    assert similar.reason == "same_similar"


async def test_a_denial_goes_to_a_person_with_the_answers() -> None:
    # Batch 5: a denial is answered by resubmitting, appealing or closing (see
    # test_authorization.py); recording an approval on it is no longer offered.
    world = World()
    case = await _to_registration(world, CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    assert (case.stage, case.reason) == ("authorization", "denial")
    item = world.open_item(case)
    assert [choice.key for choice in item.choices] == ["resubmit", "appeal", "close"]
    assert "Not medically necessary" not in item.detail  # the payer's words stay sealed


async def test_suggest_asks_before_a_submission_but_sends_the_doctor_request_itself() -> None:
    world = World(level="suggest")
    chasing = await world.one(CPAP_FAX.split("\f")[0])
    assert chasing.waiting_for == "doctor"  # sent without asking

    case = await World(level="suggest").one()
    assert (case.stage, case.reason) == ("authorization", "approve_step")


async def test_suggest_stops_every_order_at_review_and_approval_moves_it_on() -> None:
    world = World(level="suggest")
    case = await world.one()
    case = await _settle(world, case, "approve")
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = await _settle(world, world.case(case), "registered")
    assert (case.stage, case.reason) == ("review", "ready_for_review")
    case = await _settle(world, case, "approve")
    assert case.stage == "schedule"
    case = await world.engine.event(TENANT, case.id, "setup_done")
    assert (case.stage, case.reason) == ("handover", "approve_step")
    case = await _settle(world, case, "approve")
    assert case.state == "done" and len(world.dme.orders) == 1


async def test_shadow_reads_and_checks_but_never_writes_outside() -> None:
    world = World(level="shadow")
    case = await world.one()
    assert case.state == "done" and case.shadow
    assert case.stage == "authorization"
    assert world.outbox.sent == {} and world.dme.orders == {}
    assert world.authorization.submitted == {}
    assert any(line.startswith("Shadow: would now") for line in world.said(case))


async def test_a_system_that_is_not_connected_becomes_a_task_not_a_failure() -> None:
    world = World()
    world.engine._outside = replace(world.outside, eligibility=None)  # pyright: ignore
    case = await world.one()
    assert (case.stage, case.reason) == ("eligibility", "not_connected")
    assert case.detail == "Eligibility is not connected yet"
    case = await _settle(world, case, "done_by_hand")
    assert "by_hand:eligibility" in case.marks
    assert case.stage == "authorization"


async def test_a_step_done_by_hand_always_stops_at_review() -> None:
    world = World()
    world.engine._outside = replace(world.outside, same_similar=None)  # pyright: ignore
    case = await world.one()
    case = await _settle(world, case, "done_by_hand")
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = await _settle(world, world.case(case), "registered")
    assert case.reason == "ready_for_review"
    assert "done by a person" in case.detail


async def test_a_handover_is_entered_once_even_when_it_is_run_twice() -> None:
    world = World()
    case = await _to_registration(world)
    case = await _settle(world, case, "registered")
    case = await world.engine.event(TENANT, case.id, "setup_done")
    assert len(world.dme.orders) == 1
    await world.store.save_case(replace(world.case(case), stage="handover", state="running"))
    await world.engine.advance(TENANT, case.id)
    assert len(world.dme.orders) == 1


async def test_an_expiring_authorization_is_flagged_once() -> None:
    world = World()
    case = await _to_registration(world)
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    await world.store.save_order(replace(order, authorization_expires="2026-12-20"))
    assert await world.engine.monitor(TENANT) == 1
    assert await world.engine.monitor(TENANT) == 0
    assert any("runs out on 2026-12-20" in line for line in world.said())


async def test_a_client_can_switch_off_optional_stages() -> None:
    world = World()
    world.set_settings(
        off=frozenset({"same_similar", "authorization", "registration"}),
        autonomy=all_at("automatic"),
    )
    case = await world.one()
    assert (case.stage, case.waiting_for) == ("schedule", "setup")

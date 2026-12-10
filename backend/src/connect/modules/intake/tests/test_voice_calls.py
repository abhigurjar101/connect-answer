# pyright: reportPrivateUsage=false
"""Voice AI calls to patients and payers: the gates (consent, hours, identity, Shadow, the
daily limit), the words of the patient script, what a transcript proves, Suggest against
Automatic, retries, and the simulator end to end. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from connect.integrations.ports import CallLine, CallReport, OutboundCall
from connect.modules.intake.domain.calls import (
    PATIENT_SCRIPT,
    SCRIPTS,
    CallSettings,
    PayerCallFacts,
    Proposed,
    SlotOption,
    Turn,
    call_opens,
    check_result,
    clean_call_settings,
    identity_matches,
    masked,
    number_key,
    patient_call_words,
    patient_words_ok,
    payer_call_words,
    retry_at,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.workflow import may
from connect.modules.intake.tests.call_fakes import HeldVoice, phone_consent, with_calls
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World, all_at
from connect.platform.common.errors import ValidationError

# ---- the scripts ---------------------------------------------------------------------


def _options() -> tuple[SlotOption, ...]:
    start = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    return (
        SlotOption(start, start + timedelta(hours=2), "Tuesday, November 24, 10:00 AM to 12:00 PM"),
    )


def test_the_patient_script_holds_nothing_clinical() -> None:
    assert patient_words_ok(PATIENT_SCRIPT.first_message)
    assert patient_words_ok(PATIENT_SCRIPT.instructions)
    first, told = patient_call_words(
        practice="Sample Medical Supply", callback="555-010-0100", options=_options()
    )
    for text in (first, told):
        assert patient_words_ok(text)
        lowered = text.casefold()
        for word in ("cpap", "oxygen", "medicare", "diagnosis", "e0601", "member id"):
            assert word not in lowered
    # The identity question comes before anything else is said.
    assert "full name" in first and "date of birth" in first
    assert "Tuesday, November 24, 10:00 AM to 12:00 PM" in told


def test_a_practice_name_that_names_a_product_is_refused_for_patients() -> None:
    with pytest.raises(ValidationError, match="nothing clinical"):
        patient_call_words(practice="Oxygen Plus", callback="", options=_options())


def test_payer_scripts_carry_what_a_phone_menu_needs() -> None:
    facts = PayerCallFacts(
        practice="Sample Medical Supply",
        npi="1444444440",
        tax_id="",
        member_id="ZZT0001234",
        member_name="Testa Sampleton",
        member_dob="1957-03-04",
        hcpcs=("E0601",),
        reference="REF-1",
        ivr_notes="Press 2 for providers.",
    )
    first, told = payer_call_words("payer_auth_status", facts)
    assert "NPI 1444444440" in first
    for part in ("ZZT0001234", "1957-03-04", "REF-1", "E0601", "Press 2"):
        assert part in told
    assert not patient_words_ok(told)  # never a patient script
    every = {script.version for script in SCRIPTS.values()}
    assert every == {"patient_schedule.v1", "payer_benefits.v1", "payer_auth_status.v1"}


# ---- hours, limits and settings ----------------------------------------------------


def test_calls_go_only_inside_the_hours() -> None:
    settings = CallSettings(call_start="09:00", call_end="17:00")
    tz = "America/New_York"
    assert call_opens(NOW, settings, tz) is None  # 10:00 in New York
    late = datetime(2026, 11, 23, 23, 30, tzinfo=UTC)  # 18:30 in New York
    opens = call_opens(late, settings, tz)
    assert opens == datetime(2026, 11, 24, 14, 0, tzinfo=UTC)
    # A patient call also keeps to the contact hours: the later start wins.
    early = datetime(2026, 11, 23, 14, 30, tzinfo=UTC)  # 09:30
    assert call_opens(early, settings, tz, patient_hours=("10:00", "20:00")) == datetime(
        2026, 11, 23, 15, 0, tzinfo=UTC
    )


def test_settings_are_off_by_default_and_checked() -> None:
    assert not any(CallSettings().on(p) for p in SCRIPTS)
    with pytest.raises(ValidationError):
        clean_call_settings(CallSettings(per_day=9))
    with pytest.raises(ValidationError):
        clean_call_settings(CallSettings(call_start="18:00", call_end="09:00"))
    assert retry_at(1, CallSettings(retries=2), NOW) == NOW + timedelta(minutes=60)
    assert retry_at(3, CallSettings(retries=2), NOW) is None


def test_a_patient_number_is_masked_and_never_kept_plain() -> None:
    assert masked("+15550100142") == "***-***-0142"
    key = number_key(TENANT, "(555) 010-0142")
    assert "0142" not in key and key == number_key(TENANT, "+1 555 010 0142")


def test_a_call_acts_by_itself_only_at_automatic() -> None:
    assert may("shadow", "voice_call") == "stop"
    assert may("suggest", "voice_call") == "ask"
    assert may("automatic", "voice_call") == "act"


# ---- what a transcript proves ------------------------------------------------------

AUTH_TURNS = (
    Turn("callee", "Provider services, this is Dana."),
    Turn("assistant", "Is the request approved?"),
    Turn("callee", "Yes, it was approved. The approval number is AUTH778812."),
    Turn("callee", "Your call reference number is CALL55120."),
)


def test_a_value_counts_only_when_the_person_called_said_it() -> None:
    result = check_result(
        "payer_auth_status",
        AUTH_TURNS,
        [
            Proposed("spoke_to", "Dana", "Provider services, this is Dana."),
            Proposed("outcome", "approved", "Yes, it was approved."),
            Proposed("number", "AUTH778812", "The approval number is AUTH778812."),
            Proposed("reference", "CALL55120", "reference number is CALL55120"),
        ],
    )
    assert result.proven, result.problems
    assert result.value("number") == "AUTH778812"


def test_unproven_values_are_left_empty_and_go_to_a_person() -> None:
    result = check_result(
        "payer_auth_status",
        AUTH_TURNS,
        [
            Proposed("spoke_to", "Dana", "Provider services, this is Dana."),
            # The assistant said it, not the payer.
            Proposed("outcome", "approved", "Is the request approved?"),
            # The quote is real but does not hold this number.
            Proposed("number", "AUTH000001", "The approval number is AUTH778812."),
            # Words never said.
            Proposed("ends", "2027-05-31", "It ends on 05/31/2027."),
        ],
    )
    assert not result.proven
    assert result.value("outcome") == "" and result.value("number") == ""
    assert result.value("ends") == "" and result.value("spoke_to") == "Dana"
    assert any("not said by the person called" in p for p in result.problems)


def test_a_chosen_time_needs_a_read_back_and_a_yes() -> None:
    words = "Tuesday, November 24, 10:00 AM to 12:00 PM"
    turns = (
        Turn("callee", "This is Testa Sampleton, born 03/04/1957."),
        Turn("assistant", f"You chose {words}. Is that right?"),
        Turn("callee", "No, the other one."),
    )
    proposed = [
        Proposed("spoken_name", "Testa Sampleton", "This is Testa Sampleton, born 03/04/1957."),
        Proposed("spoken_dob", "03/04/1957", "This is Testa Sampleton, born 03/04/1957."),
        Proposed("chosen_time", words, f"You chose {words}"),
    ]
    refused = check_result("patient_schedule", turns, proposed)
    assert refused.value("chosen_time") == ""
    agreed = check_result(
        "patient_schedule", (*turns[:2], Turn("callee", "Yes, that's right.")), proposed
    )
    assert agreed.value("chosen_time") == words
    assert identity_matches(agreed, first="Testa", last="Sampleton", dob="1957-03-04")
    assert not identity_matches(agreed, first="Testa", last="Sampleton", dob="1957-03-05")
    assert not identity_matches(agreed, first="Other", last="Sampleton", dob="1957-03-04")


# ---- payer status calls through the engine ----------------------------------------


async def _no_answer_case(world: World) -> Case:
    world.set_settings(auth_check_limit=2)
    world.payer_list = [
        replace(p, phone="5550100111", notes="Press 2 for providers.")
        if p.payer_id == "SHP01"
        else p
        for p in world.payer_list
    ]
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "PEND000001"))
    if case.reason == "approve_step":  # Suggest: a person approves the submission
        item = world.open_item(case)
        case = await world.engine.resolve(TENANT, item.id, Resolution("approve"), by=USER)
    for _ in range(2):
        world.later(hours=25)
        await world.engine.run_due(TENANT)
    return world.case(case)


async def test_suggest_offers_the_call_and_a_person_confirms_the_result() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="suggest"))
    service, store, voice = with_calls(world)
    case = await _no_answer_case(world)
    assert case.reason == "authorization_no_answer"
    item = world.open_item(case)
    assert [c.key for c in item.choices] == [
        "record_call",
        "ai_call:payer_auth_status",
        "check_again",
        "close",
    ]
    assert store.rows == {}  # Suggest never calls by itself
    await world.engine.resolve(TENANT, item.id, Resolution("ai_call:payer_auth_status"), by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert (call.state, call.review, call.attempt) == ("answered", "open", 1)
    assert call.result.proven and call.result.value("number") == "AUTH778812"
    assert call.to_label == "Sample Health Plan 5550100111"
    placed = voice.placed[0]  # type: ignore[union-attr]
    assert placed.to == "+15550100111" and "PEND000001" in placed.instructions
    # Nothing changed on the order until a person confirms.
    assert world.case(case).reason == "authorization_no_answer"
    await service.confirm(TENANT, call.id, by=USER, values={})
    case = world.case(case)
    assert case.stage == "registration"
    auths = [a for a in world.auth_store.rows.values() if a.case_id == case.id]
    assert [(a.status, a.number, a.starts, a.ends, a.units) for a in auths] == [
        ("approved", "AUTH778812", "2026-12-01", "2027-05-31", 1)
    ]
    assert (await store.get(TENANT, call.id)).review == "confirmed"  # type: ignore[union-attr]


async def test_automatic_calls_by_itself_and_applies_only_a_proven_result() -> None:
    world = World()
    service, _store, _voice = with_calls(world)
    case = await _no_answer_case(world)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "queued"  # the engine only queues; the pass places it
    await service.collect(TENANT)
    [call] = await service.for_case(TENANT, case.id)
    assert (call.state, call.review) == ("answered", "applied")
    assert world.case(case).stage == "registration"


async def test_an_unproven_result_waits_for_a_person_even_at_automatic() -> None:
    world = World()
    held = HeldVoice()
    service, _store, _voice = with_calls(world, voice=held)
    case = await _no_answer_case(world)
    await service.collect(TENANT)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "placed"
    held.reports["held-1"] = CallReport(
        "ended",
        (
            CallLine("callee", "This is Dana."),
            CallLine("callee", "I think it might be approved, let me check."),
        ),
    )
    await service.collect(TENANT)
    [call] = await service.for_case(TENANT, case.id)
    assert call.review == "open" and call.result.value("number") == ""
    assert world.case(case).reason == "authorization_no_answer"
    # A person corrects the missing approval number and confirms.
    await service.confirm(
        TENANT,
        call.id,
        by=USER,
        values={"number": "A-1", "outcome": "approved", "spoke_to": "Dana"},
    )
    assert world.case(case).stage == "registration"
    [call] = await service.for_case(TENANT, case.id)
    assert call.review == "corrected" and call.corrected["number"] == "A-1"


async def test_shadow_never_calls_and_off_or_unconnected_offers_nothing() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="suggest"))
    service, store, _voice = with_calls(world)
    case = await _no_answer_case(world)
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="shadow"))
    item = world.open_item(case)
    with pytest.raises(ValidationError, match="Shadow"):
        await world.engine.resolve(
            TENANT, item.id, Resolution("ai_call:payer_auth_status"), by=USER
        )
    assert store.rows == {}
    off = World()
    with_calls(off, settings=CallSettings())
    off_case = await _no_answer_case(off)
    assert [c.key for c in off.open_item(off_case).choices] == [
        "record_call",
        "check_again",
        "close",
    ]
    assert service.connected


async def test_an_unanswered_call_is_tried_again_then_left_to_a_person() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="suggest"))
    service, store, _voice = with_calls(
        world, settings=CallSettings(payer_auth_status=True, retries=1, per_day=2)
    )
    case = await _no_answer_case(world)
    world.payer_list = [
        replace(p, phone="5550100110") if p.payer_id == "SHP01" else p for p in world.payer_list
    ]  # the simulator does not answer a number ending in 0
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("ai_call:payer_auth_status"), by=USER)
    calls = await service.for_case(TENANT, case.id)
    assert [(c.attempt, c.state) for c in calls] == [(2, "queued"), (1, "no_answer")]
    world.later(minutes=61)
    await service.collect(TENANT)
    calls = await service.for_case(TENANT, case.id)
    assert [(c.attempt, c.state) for c in calls] == [(2, "no_answer"), (1, "no_answer")]
    assert any("A person needs to call" in line for line in world.said(case))
    assert world.case(case).reason == "authorization_no_answer"  # the item is still there
    assert len(store.rows) == 2


async def test_the_daily_limit_moves_a_call_to_the_next_day() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="suggest"))
    service, _store, _voice = with_calls(
        world, settings=CallSettings(payer_auth_status=True, retries=3, per_day=1)
    )
    case = await _no_answer_case(world)
    world.payer_list = [
        replace(p, phone="5550100110") if p.payer_id == "SHP01" else p for p in world.payer_list
    ]
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("ai_call:payer_auth_status"), by=USER)
    world.later(minutes=61)
    await service.collect(TENANT)
    calls = await service.for_case(TENANT, case.id)
    retry = calls[0]
    assert retry.state == "queued" and retry.due_at is not None
    assert retry.due_at.astimezone(UTC).date() > world.clock.date()  # tomorrow, in hours


# ---- patient scheduling calls -----------------------------------------------------


async def _patient_case(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    from connect.modules.intake.domain.messages import Consent

    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
    for _ in range(3):
        world.later(days=2)
        await world.engine.run_due(TENANT)
    world.clock = world.clock.replace(hour=15)  # 10:00 in New York
    return world.case(case)


async def test_a_scheduling_call_needs_phone_consent() -> None:
    world = World()
    service, store, _voice = with_calls(world)
    case = await _patient_case(world)
    assert case.reason == "patient_not_responding"
    with pytest.raises(ValidationError, match="phone consent"):
        await service.request(TENANT, case.id, "patient_schedule", by=USER)
    assert store.rows == {}


async def test_a_scheduling_call_books_through_the_link_path_when_the_patient_is_known() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", scheduling_assistant="suggest"))
    service, _store, voice = with_calls(world)
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.to_label == "Patient ***-***-0142"
    placed: OutboundCall = voice.placed[0]  # type: ignore[union-attr]
    for word in ("Testa", "Sampleton", "1957", "Example Street", "E0601", "Sample Health"):
        assert word not in placed.instructions and word not in placed.first_message
    assert "Testa" not in str(placed.metadata)
    assert call.result.proven, call.result.problems
    assert call.review == "applied"  # a request only, as from the link
    [booked] = await world.store.appointments(TENANT, case.id)
    assert booked.status == "requested" and booked.starts_at == call.options[0].starts_at


async def test_a_wrong_name_or_birth_date_books_nothing_and_goes_to_a_person() -> None:
    world = World()
    service, _store, _voice = with_calls(world)
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id, number="5550100148")  # the simulator: wrong name
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.review == "open"
    assert "does not match the record" in call.result.problems[0]
    assert await world.store.appointments(TENANT, case.id) == []
    with pytest.raises(ValidationError, match="identity"):
        await service.confirm(TENANT, call.id, by=USER, values={})


async def test_a_patient_is_not_called_outside_the_contact_hours() -> None:
    world = World()
    service, _store, voice = with_calls(world)
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    world.clock = world.clock.replace(hour=2)  # 21:00 the evening before in New York
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "queued" and call.due_at is not None and call.due_at > world.clock
    assert voice.placed == []  # type: ignore[union-attr]


# ---- payer benefits calls -----------------------------------------------------------


async def test_a_benefits_call_becomes_a_phone_verification_after_a_person_confirms() -> None:
    from connect.modules.intake.tests.test_eligibility import BLUE_FAX, FAILING, _world

    world, _checker = _world(FAILING)
    world.payer_list = [replace(p, phone="5550100121") for p in world.payer_list]
    world.set_settings(autonomy=all_at("automatic", eligibility_checker="suggest"))
    service, _store, _voice = with_calls(world)
    case = await world.one(BLUE_FAX)
    assert case.reason == "insurance_problem"
    await service.chosen(case, "payer_benefits", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.review == "open" and call.result.proven
    assert call.result.value("coinsurance") == "20"
    await service.confirm(TENANT, call.id, by=USER, values={})
    case = world.case(case)
    assert case.coverage is not None and case.coverage.source == "phone"
    assert case.coverage.call_reference == "CALL55121"
    assert case.stage != "eligibility"

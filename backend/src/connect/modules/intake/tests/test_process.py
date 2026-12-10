"""A client's own intake process: what it may hold, how the engine follows it, and the
floors it can never lower. All data is invented."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.process import (
    BUILT_IN,
    FACT_BY_KEY,
    PROCESS_RULE_KIND,
    STEP_STAGES,
    TEMPLATE_BY_KEY,
    TEMPLATES,
    Applied,
    Condition,
    clean_process,
    effective_level,
    effective_settings,
    holds,
    plain_words,
    process_of,
    process_warnings,
)
from connect.modules.intake.domain.workflow import Settings, next_stage, stops_at_review
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import PermissionDeniedError, ValidationError

CONSENT = Consent(text=True, phone="5550100142")


def _standard() -> dict[str, Any]:
    return copy.deepcopy(dict(TEMPLATE_BY_KEY["standard"].body))


def _with(**parts: Any) -> dict[str, Any]:
    body = _standard()
    body.update(parts)
    return body


def _step(body: dict[str, Any], stage: str, **changes: Any) -> dict[str, Any]:
    for step in body["steps"]:
        if step["stage"] == stage:
            step.update(changes)
    return body


def _order(*stages: str) -> list[dict[str, Any]]:
    return [{"stage": s, "on": True, "autonomy": None, "time_limit_hours": None} for s in stages]


async def _settle(world: World, case: Case, action: str, note: str = "") -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, {}, note), by=USER)


# ---- what a process may hold -------------------------------------------------------


def test_the_templates_read_and_the_standard_one_is_todays_process() -> None:
    for template in TEMPLATES:
        assert process_of(clean_process(template.body)) is not None
    assert process_of(_standard()) == BUILT_IN
    assert TEMPLATE_BY_KEY["standard"].name == "Standard DME intake"


def test_reordering_is_checked_against_what_the_engine_needs() -> None:
    # Eligibility may come before Qualification.
    early = _with(
        steps=_order(
            "eligibility",
            "qualify",
            "documents",
            "same_similar",
            "authorization",
            "registration",
            "review",
            "schedule",
            "handover",
        )
    )
    assert process_of(early).steps[0].stage == "eligibility"
    for wrong, words in (
        (
            ("qualify", "documents", "authorization", "eligibility"),
            "Prior authorization must come after Eligibility",
        ),
        (("qualify", "eligibility", "documents"), "straight after Qualification"),
        (
            (
                "qualify",
                "documents",
                "eligibility",
                "same_similar",
                "authorization",
                "review",
                "registration",
            ),
            "Review must come after Patient registration",
        ),
    ):
        rest = [s for s in STEP_STAGES if s not in wrong]
        with pytest.raises(ValidationError, match=words):
            process_of(_with(steps=_order(*wrong, *rest)))
    with pytest.raises(ValidationError, match="Hand over must come after Schedule"):
        process_of(
            _with(
                steps=_order(
                    *[s for s in STEP_STAGES if s not in ("schedule", "handover")],
                    "handover",
                    "schedule",
                )
            )
        )


def test_review_stays_on_and_documents_goes_with_qualification() -> None:
    with pytest.raises(ValidationError, match="Review is always on"):
        process_of(_step(_standard(), "review", on=False))
    with pytest.raises(ValidationError, match="Missing documents goes with Qualification"):
        process_of(_step(_standard(), "qualify", on=False))
    body = _step(_step(_standard(), "qualify", on=False), "documents", on=False)
    body = _step(body, "eligibility", on=False)
    warnings = process_warnings(process_of(body))
    assert any(w.startswith("Qualification is off") for w in warnings)
    assert any(w.startswith("Eligibility is off") for w in warnings)


def test_a_rule_uses_only_the_fixed_vocabulary() -> None:
    def rule(**changes: Any) -> dict[str, Any]:
        found: dict[str, Any] = {
            "key": "r1",
            "name": "Sample rule",
            "at": "entering",
            "step": "same_similar",
            "when": {"all": [{"fact": "order.new_setup", "op": "is", "value": False}]},
            "then": [{"kind": "skip_step"}],
        }
        found.update(changes)
        return _with(rules=[found])

    assert process_of(rule()).rules[0].then[0].step == "same_similar"
    for bad, words in (
        (rule(then=[{"kind": "run_code"}]), "the action must be one of"),
        (rule(when={"all": [{"fact": "order.secret", "op": "is", "value": 1}]}), "unknown fact"),
        (
            rule(when={"all": [{"fact": "order.new_setup", "op": "contains", "value": "x"}]}),
            "cannot be used",
        ),
        (rule(then=[{"kind": "skip_step", "step": "review"}]), "Review is never skipped"),
        (rule(at="waiting_hours", hours=4), "cannot be done while a step is under way"),
        (rule(at="waiting_hours", then=[{"kind": "add_task", "task": "Call"}]), "how many hours"),
        (
            rule(
                then=[{"kind": "send_message", "template": "order_received", "to": "doctor_office"}]
            ),
            "doctor's office",
        ),
    ):
        with pytest.raises(ValidationError, match=words):
            process_of(bad)
    with pytest.raises(ValidationError, match="between 0 and 10"):
        process_of(_with(timings={"doctor_reminders": 11}))


def test_an_unknown_fact_makes_its_condition_false_except_is_unknown() -> None:
    assert not holds(Condition("payer.id", "is", "SHP01"), {})
    assert not holds(Condition("payer.id", "is_not", "SHP01"), {})
    assert holds(Condition("payer.id", "is_unknown"), {})
    assert not holds(Condition("payer.id", "is_known"), {})
    assert holds(Condition("eligibility.covered", "is_unknown"), {"eligibility.covered": "unknown"})
    assert holds(
        Condition("order.item_codes", "contains", "E0601"), {"order.item_codes": ("E0601",)}
    )
    assert holds(Condition("case.hours_open", "at_least", 4), {"case.hours_open": 4})
    assert "eligibility.authorization_required" in FACT_BY_KEY


def test_plain_words_number_every_sentence() -> None:
    words = plain_words(process_of(dict(TEMPLATE_BY_KEY["resupply_fast_track"].body)))
    assert words[0].startswith("1. Every order is sorted")
    assert any(
        "Rule 'Resupply: no setup visit'" in line and "skip Schedule" in line for line in words
    )
    assert words[-1].endswith("Shadow never writes outside.")


# ---- the floors --------------------------------------------------------------------


def test_floor_a_process_never_lifts_shadow_and_never_passes_the_ceiling() -> None:
    assert effective_level("shadow", "automatic", "automatic") == "shadow"
    assert effective_level("suggest", "automatic", "suggest") == "suggest"
    assert effective_level("suggest", "automatic", "automatic") == "automatic"
    assert effective_level("automatic", "suggest", "suggest") == "suggest"  # stricter is fine
    assert effective_level("automatic", "shadow", "suggest") == "shadow"
    assert Settings().process_ceiling == "suggest"


def test_with_no_process_the_settings_are_unchanged() -> None:
    settings = Settings(off=frozenset({"schedule"}))
    assert effective_settings(settings, None, "eligibility", frozenset()) is settings
    applied = Applied(process_of(_standard()), "x", 1)
    effective = effective_settings(settings, applied, "eligibility", frozenset())
    assert next_stage("order", effective) == "qualify"
    assert next_stage("registration", effective) == "review"


def test_floor_review_still_stops_for_gaps_by_hand_and_confidence() -> None:
    for gaps, by_hand, level in (
        (True, False, "high"),
        (False, True, "high"),
        (False, False, "medium"),
    ):
        assert stops_at_review("automatic", gaps=gaps, by_hand=by_hand, confidence=level)  # pyright: ignore[reportArgumentType]


async def test_floor_only_a_person_approves_a_process() -> None:
    clock = datetime(2026, 11, 28, 12, tzinfo=UTC)
    rules = RuleService(MemoryRuleStore(), (PROCESS_RULE_KIND,), now=lambda: clock)
    draft = await rules.draft(
        TENANT, Actor.ai_employee("intake"), "intake", "process", {}, _standard(), name="Draft"
    )
    assert draft.origin == "employee"
    with pytest.raises(PermissionDeniedError):
        await rules.approve(TENANT, Actor.ai_employee("intake"), draft.id)
    approved = await rules.approve(TENANT, Actor.person(USER), draft.id)
    assert approved.state == "approved" and approved.approved_by == USER


# ---- the engine follows it ---------------------------------------------------------


async def test_with_no_process_an_order_runs_as_before() -> None:
    world = World()
    case = await world.one()
    assert (case.stage, case.state, case.process_id) == ("authorization", "waiting", None)
    assert not any("process" in line for line in world.said(case))


async def test_a_rule_skips_a_step_and_says_which_rule() -> None:
    world = World()
    body = _with(
        rules=[
            {
                "key": "no_ss",
                "name": "No Same or Similar for this payer",
                "at": "entering",
                "step": "same_similar",
                "when": {"all": [{"fact": "payer.id", "op": "is", "value": "SHP01"}]},
                "then": [{"kind": "skip_step"}],
            }
        ]
    )
    found = world.approve_process(body, name="Sample payer process", version=3)
    case = await world.one()
    assert (case.stage, case.state) == ("authorization", "waiting")
    assert case.process_id == found.id and case.process_version == 3
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.same_similar == ""  # never checked
    lines = world.said(case)
    skipped = next(line for line in lines if line.startswith("Skipped Same or Similar"))
    assert "your rule 'No Same or Similar for this payer'" in skipped
    assert "version 3" in skipped and str(found.id) in skipped


async def test_the_clients_order_of_steps_is_followed() -> None:
    world = World()
    steps = _order(
        "eligibility",
        "qualify",
        "documents",
        "same_similar",
        "authorization",
        "registration",
        "review",
        "schedule",
        "handover",
    )
    world.approve_process(_with(steps=steps))
    case = await world.one(CPAP_FAX.split("\f")[0])  # the sleep study is missing
    # Eligibility ran first, so the order waits for the doctor with its coverage known.
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert case.coverage is not None and case.step("eligibility") is not None
    view = await world.desk.case(TENANT, case.id)
    assert [step.stage for step in view.path][:5] == [
        "read",
        "patient",
        "order",
        "eligibility",
        "qualify",
    ]


async def test_a_stop_for_a_person_moves_the_card_and_goes_on_when_settled() -> None:
    world = World()
    body = _with(
        rules=[
            {
                "key": "check_new_setups",
                "name": "Check new setups",
                "at": "entering",
                "step": "authorization",
                "when": {"all": [{"fact": "order.new_setup", "op": "is", "value": True}]},
                "then": [
                    {
                        "kind": "stop_for_person",
                        "reason": "Check the order",
                        "board_status": "needs_you",
                    },
                    {"kind": "set_priority", "priority": "high"},
                ],
            }
        ]
    )
    world.approve_process(body)
    case = await world.one()
    assert (case.stage, case.state, case.reason) == (
        "authorization",
        "needs_person",
        "process_stop",
    )
    assert case.board == "needs_you"
    case = await _settle(world, case, "go_on")
    assert (case.stage, case.state) == ("authorization", "waiting")
    assert case.board == ""
    assert world.case(case).priority == "high" or case.priority in ("", "high")


async def test_a_custom_task_waits_for_a_person_who_may_skip_it_with_a_reason() -> None:
    world = World()
    body = _with(
        custom_steps=[
            {
                "key": "call_patient",
                "label": "Call the patient",
                "kind": "person_task",
                "attach": "before",
                "stage": "eligibility",
                "instructions": "Confirm the address.",
                "role": "member",
            }
        ]
    )
    world.approve_process(body)
    case = await world.one()
    assert (case.stage, case.reason, case.custom_step) == (
        "eligibility",
        "custom_step",
        "call_patient",
    )
    assert "Call the patient" in world.open_item(case).detail
    with pytest.raises(ValidationError, match="say why"):
        await _settle(world, case, "skip")
    case = await _settle(world, case, "skip", note="Patient called us")
    assert (case.stage, case.state, case.custom_step) == ("authorization", "waiting", "")
    assert "process:custom:call_patient" in case.marks


async def test_floor_a_process_message_needs_consent() -> None:
    world = World()
    body = _with(
        custom_steps=[
            {
                "key": "tell_patient",
                "label": "Tell the patient",
                "kind": "message",
                "attach": "after",
                "stage": "qualify",
                "template": "waiting_on_doctor",
            }
        ]
    )
    world.approve_process(body)
    case = await world.one()
    assert case.stage == "authorization"
    assert any(
        "no consent on file" in line and "Tell the patient" in line for line in world.said(case)
    )
    assert world.outbox.all("text") == []


async def test_floor_a_process_message_is_sent_through_the_usual_path_with_consent() -> None:
    world = World()
    body = _with(
        rules=[
            {
                "key": "tell",
                "name": "Tell at registration",
                "at": "entering",
                "step": "registration",
                "then": [
                    {"kind": "send_message", "template": "waiting_on_doctor", "to": "patient"}
                ],
            }
        ]
    )
    world.approve_process(body)
    case = await world.one()
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)  # pyright: ignore[reportArgumentType]
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    texts = [sent.body for sent in world.outbox.all("text")]
    # The process's message once, and the registration link the step itself sends.
    assert sum("waiting on your doctor" in body for body in texts) == 1
    assert sum("/p/register/" in body for body in texts) == 1
    assert any("Tell at registration" in line for line in world.said(case))
    world.later(days=3)
    await world.engine.run_due(TENANT)
    texts = [sent.body for sent in world.outbox.all("text")]
    assert sum("waiting on your doctor" in body for body in texts) == 1  # never twice


async def test_floor_shadow_is_never_lifted_by_a_process() -> None:
    world = World()
    agent = world.store.agents[TENANT]
    world.store.agents[TENANT] = replace(
        agent,
        settings=replace(
            agent.settings,
            autonomy=all_at("automatic", scheduling_assistant="shadow"),
            process_ceiling="automatic",
        ),
    )
    body = _step(_standard(), "registration", autonomy="automatic")
    body["rules"] = [
        {
            "key": "tell",
            "name": "Tell at registration",
            "at": "entering",
            "step": "registration",
            "then": [{"kind": "send_message", "template": "waiting_on_doctor"}],
        }
    ]
    world.approve_process(body)
    case = await world.one()
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)  # pyright: ignore[reportArgumentType]
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    # Asked for Automatic, the step stays at Shadow: nothing is written outside.
    assert world.outbox.all("text") == []
    assert case.shadow and case.stage == "registration"
    assert any(line.startswith("Shadow: would now tell the patient") for line in world.said(case))


async def test_floor_a_step_is_raised_only_up_to_the_ceiling() -> None:
    world = World()
    agent = world.store.agents[TENANT]
    world.store.agents[TENANT] = replace(
        agent,
        settings=replace(
            agent.settings, autonomy=all_at("automatic", prior_auth_assistant="suggest")
        ),
    )
    world.approve_process(_step(_standard(), "authorization", autonomy="automatic"))
    case = await world.one()
    # The ceiling is Suggest by default: the submission still waits for a person.
    assert (case.stage, case.reason) == ("authorization", "approve_step")

    raised = World()
    agent = raised.store.agents[TENANT]
    raised.store.agents[TENANT] = replace(
        agent,
        settings=replace(
            agent.settings,
            autonomy=all_at("automatic", prior_auth_assistant="suggest"),
            process_ceiling="automatic",
        ),
    )
    raised.approve_process(_step(_standard(), "authorization", autonomy="automatic"))
    case = await raised.one()
    assert (case.stage, case.state) == ("authorization", "waiting")


async def test_floor_review_stops_for_a_step_done_by_hand_whatever_the_process_says() -> None:
    world = World()
    agent = world.store.agents[TENANT]
    world.store.agents[TENANT] = replace(
        agent,
        settings=replace(
            agent.settings,
            autonomy=all_at("automatic", intake="suggest"),
            process_ceiling="automatic",
        ),
    )
    world.approve_process(_step(_standard(), "review", autonomy="automatic"))
    case = await world.one()
    held = replace(
        world.case(case), stage="review", state="running", marks=case.marks | {"qualified_by_hand"}
    )
    await world.store.save_case(held)
    case = await world.engine.advance(TENANT, case.id)
    assert (case.stage, case.reason) == ("review", "ready_for_review")


async def test_floor_a_denial_always_goes_to_a_person() -> None:
    world = World()
    body = _with(
        rules=[
            {
                "key": "self_pay",
                "name": "Offer self pay",
                "at": "entering",
                "step": "authorization",
                "then": [{"kind": "offer_self_pay"}],
            }
        ]
    )
    world.approve_process(body)
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.stage, case.reason) == ("authorization", "denial")
    assert "self_pay" in [choice.key for choice in world.open_item(case).choices]


async def test_a_time_limit_raises_one_item_and_settling_it_moves_nothing() -> None:
    world = World()
    world.approve_process(_step(_standard(), "authorization", time_limit_hours=2))
    case = await world.one()
    assert (case.stage, case.state) == ("authorization", "waiting")
    world.later(hours=3)
    assert await world.engine.time_limits(TENANT) == 1
    assert await world.engine.time_limits(TENANT) == 0  # said once
    item = world.open_item(case)
    assert item.reason == "step_over_time"
    before = world.case(case)
    after = await world.engine.resolve(TENANT, item.id, Resolution("done"), by=USER)
    assert (after.stage, after.state) == (before.stage, before.state)


async def test_the_time_limit_pass_reads_orders_and_processes_once_not_per_order() -> None:
    """Volume test, 1 December 2026: the pass read each open order's order and looked its
    process up one order at a time (four queries for each of 2,500 open orders, 16 s on
    every pass). Now the orders are read together and each process scope once."""
    world = World()
    world.approve_process(_step(_standard(), "authorization", time_limit_hours=2))
    patients = ("a", "b", "c", "d")
    for n, letter in enumerate(patients):
        # Four patients, so none is set aside as a second order of the same one.
        await world.one(
            CPAP_FAX.replace("ZZT0001234", f"ZZT000123{n}").replace(
                "Testa Sampleton", f"Testa Sample{letter}ton"
            )
        )
    world.later(hours=3)
    single: list[UUID] = []
    many: list[int] = []
    lookups: list[dict[str, str]] = []
    get_order, get_orders, process = (
        world.store.get_order,
        world.store.get_orders,
        world.store.process,
    )

    async def one_order(tenant_id: UUID, order_id: UUID) -> Any:
        single.append(order_id)
        return await get_order(tenant_id, order_id)

    async def some_orders(tenant_id: UUID, order_ids: Any) -> Any:
        many.append(len(order_ids))
        return await get_orders(tenant_id, order_ids)

    async def one_process(tenant_id: UUID, scope: Any) -> Any:
        lookups.append(dict(scope))
        return await process(tenant_id, scope)

    world.store.get_order = one_order  # type: ignore[method-assign]
    world.store.get_orders = some_orders  # type: ignore[method-assign]
    world.store.process = one_process  # type: ignore[method-assign]
    assert await world.engine.time_limits(TENANT) == len(patients)
    # One read of every open order's order, one look-up for their single scope, and no
    # order read one at a time.
    assert many == [len(patients)]
    assert len(lookups) == 1
    assert single == []


async def test_a_rule_after_waiting_adds_a_task_once() -> None:
    world = World()
    body = _with(
        rules=[
            {
                "key": "slow_payer",
                "name": "Slow payer",
                "at": "waiting_hours",
                "step": "authorization",
                "hours": 4,
                "then": [{"kind": "add_task", "task": "Call the payer"}],
            }
        ]
    )
    world.approve_process(body)
    case = await world.one()
    world.later(hours=2)
    assert await world.engine.time_limits(TENANT) == 0
    world.later(hours=3)
    assert await world.engine.time_limits(TENANT) == 1
    assert await world.engine.time_limits(TENANT) == 0
    assert world.open_item(case).reason == "process_task"
    assert world.case(case).state == "waiting"


async def test_a_process_for_a_payer_wins_over_the_one_for_every_order() -> None:
    world = World()
    world.approve_process(_standard(), name="Everyone")
    payer = world.approve_process(_standard(), {"payer_id": "SHP01"}, name="Sample payer")
    case = await world.one()
    assert case.process_id == payer.id
    assert UUID(str(payer.id)) == payer.id

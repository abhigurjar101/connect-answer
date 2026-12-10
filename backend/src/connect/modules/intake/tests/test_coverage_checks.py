"""Intake checking eligibility through coverage's checks (its `EligibilityChecks` port), with
Eligibility Checker's level respected: Automatic uses a clear answer, Suggest waits for a
person to approve it, Shadow shows code's decision and goes on, and an unclear answer, a
check a person must do by hand, or one still with the payer go where they always went.
All names and numbers are invented."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from connect.integrations.ports import EligibilityAnswer
from connect.modules.intake.application.ports import EligibilityAsk, EligibilityOutcome
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.tests.fakes import TENANT, USER, World, all_at

ACTIVE = EligibilityAnswer(
    found=True,
    active=True,
    covered=True,
    in_network=True,
    coinsurance_percent=20.0,
    deductible_remaining_cents=0,
    plan_name="Sample plan",
    reference="SYN-1",
)
CHECK = UUID("88888888-8888-4888-8888-888888888881")


@dataclass
class ScriptedChecks:
    outcome: EligibilityOutcome
    asked: list[EligibilityAsk] = field(default_factory=list[EligibilityAsk])

    async def check(self, tenant_id: UUID, ask: EligibilityAsk) -> EligibilityOutcome:
        self.asked.append(ask)
        return self.outcome


def _world(outcome: EligibilityOutcome, level: str = "automatic") -> tuple[World, ScriptedChecks]:
    world = World()
    world.set_settings(autonomy=all_at("automatic", eligibility_checker=level))  # type: ignore[arg-type]
    checks = ScriptedChecks(outcome)
    world.engine._checks = checks  # pyright: ignore[reportPrivateUsage]
    return world, checks


def _eligibility_items(world: World, case: Case) -> list[str]:
    return [
        item.detail
        for item in world.store.needs.values()
        if item.case_id == case.id and item.state == "open" and item.reason == "insurance_problem"
    ]


async def test_automatic_uses_a_clear_answer() -> None:
    world, checks = _world(EligibilityOutcome("answered", ACTIVE, clear=True, check_id=CHECK))
    case = await world.one()
    assert checks.asked and checks.asked[0].case_id == case.id
    assert checks.asked[0].payer_id == "SHP01"
    assert case.coverage is not None and case.coverage.active
    # The case's coverage names the check it came from, for its page to show the verdict.
    assert case.coverage.check_id == CHECK
    assert _eligibility_items(world, case) == []


async def test_an_unclear_answer_goes_to_a_person_with_the_reasons() -> None:
    world, _checks = _world(
        EligibilityOutcome(
            "answered",
            ACTIVE,
            clear=False,
            reasons=("What the payer returned differs: first name.",),
            check_id=CHECK,
        )
    )
    case = await world.one()
    (detail,) = _eligibility_items(world, case)
    assert detail.startswith("The eligibility answer is not clear.") and "first name" in detail


async def test_suggest_waits_for_a_person_to_approve_a_clear_answer() -> None:
    world, _checks = _world(
        EligibilityOutcome("answered", ACTIVE, clear=True, check_id=CHECK), "suggest"
    )
    case = await world.one()
    (detail,) = _eligibility_items(world, case)
    assert "Approve the result" in detail
    item = next(i for i in world.store.needs.values() if i.case_id == case.id and i.state == "open")
    assert item.choices[0].key == "use_result"
    after = await world.engine.resolve(TENANT, item.id, Resolution("use_result", {}), by=USER)
    assert _eligibility_items(world, after) == []
    assert after.coverage is not None and after.coverage.active


async def test_shadow_shows_codes_decision_and_goes_on() -> None:
    world, _checks = _world(
        EligibilityOutcome("answered", ACTIVE, clear=False, reasons=("Stale.",), check_id=CHECK),
        "shadow",
    )
    case = await world.one()
    lines = [a.text for a in world.store.log if a.case_id == case.id and a.kind == "shadow"]
    assert any("checked by code: not clear" in line for line in lines)
    assert _eligibility_items(world, case) == []


async def test_a_check_a_person_must_do_by_hand_is_asked_of_a_person() -> None:
    world, _checks = _world(
        EligibilityOutcome(
            "needs_person", detail="The eligibility provider does not reach this payer."
        )
    )
    case = await world.one()
    (detail,) = _eligibility_items(world, case)
    assert (
        detail == "Check the coverage by hand: The eligibility provider does not reach this payer."
    )


async def test_a_check_still_with_the_payer_is_tried_again_later_not_asked_of_a_person() -> None:
    world, _checks = _world(EligibilityOutcome("pending", detail="The payer has not answered yet."))
    case = await world.one()
    assert _checks.asked and _eligibility_items(world, case) == []
    assert case.reason != "insurance_problem"


async def test_a_rejected_check_tells_a_person_why_once() -> None:
    words = (
        "The eligibility request was rejected: payer code 50 (Provider ineligible for inquiries)."
    )
    world, checks = _world(EligibilityOutcome("rejected", check_id=CHECK, detail=words))
    case = await world.one()
    # One item, with the payer's code in plain words, and the case says why.
    assert _eligibility_items(world, case) == [words]
    assert case.state == "needs_person" and case.detail == words
    # Another pass over the same stop raises nothing new.
    again = await world.engine.advance(TENANT, case.id)
    await world.engine.run_due(TENANT)
    again = world.case(case)
    assert _eligibility_items(world, again) == [words]
    assert len(checks.asked) == 1

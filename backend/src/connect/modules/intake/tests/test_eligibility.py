"""Eligibility: the payers tried, phone verification, a new insurance card, and the
patient's share."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace

import pytest

from connect.integrations.ports import (
    EligibilityAnswer,
    EligibilityRequest,
    NoAnswer,
    OutsideSystemError,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import Coverage, Payer, patient_share_cents
from connect.modules.intake.infrastructure.simulators import SimulatedEligibility
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ConflictError, ValidationError

PAYERS = [
    Payer("BLU01", "Blue Sample Advantage", route="availity"),
    Payer("BLU02", "Blue Sample Advantage Gold", route="availity"),
    Payer("BLU03", "Blue Sample Advantage Plus", route="availity"),
    Payer("BLU04", "Blue Sample Advantage Old", route="availity", active=False),
    Payer("SHP01", "Sample Health Plan", ("Sample Health",), route="availity"),
]
BLUE_FAX = CPAP_FAX.replace("Sample Health Plan", "Blue Sample Advantage HMO")
PHONE = {
    "spoke_to": "Rep at the payer",
    "reference": "CALL-0042",
    "date": "11/23/2026",
    "active": "yes",
    "coinsurance": "20",
    "deductible": "100",
    "out_of_pocket": "150",
}
CONSENT = Consent(text=True, phone="5550100142")


@dataclass
class ScriptedEligibility:
    """Answers by payer ID. A payer not in the script does not know the member."""

    script: dict[str, EligibilityAnswer | Exception]
    calls: list[str] = field(default_factory=list[str])

    def check(self, request: EligibilityRequest) -> EligibilityAnswer:
        self.calls.append(request.payer_id)
        answer = self.script.get(request.payer_id, EligibilityAnswer(found=False))
        if isinstance(answer, Exception):
            raise answer
        return answer


ACTIVE = EligibilityAnswer(
    found=True,
    active=True,
    covered=True,
    in_network=True,
    coinsurance_percent=20.0,
    deductible_remaining_cents=0,
    plan_name="Sample plan",
    reference="EB-1",
    raw='{"id": "EB-1", "plans": [{"status": "1"}]}',
)


def _world(script: dict[str, EligibilityAnswer | Exception]) -> tuple[World, ScriptedEligibility]:
    world = World()
    world.payer_list = list(PAYERS)
    checker = ScriptedEligibility(script)
    world.engine._outside = replace(world.outside, eligibility=checker)  # pyright: ignore[reportPrivateUsage]
    return world, checker


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


FAILING: dict[str, EligibilityAnswer | Exception] = {
    "BLU02": NoAnswer("The payer has not answered yet."),
    "BLU03": EligibilityAnswer(found=True, active=False),
}


async def test_every_attempt_is_recorded_and_all_failing_asks_a_person() -> None:
    world, checker = _world(FAILING)
    case = await world.one(BLUE_FAX)
    assert (case.stage, case.reason) == ("eligibility", "insurance_problem")
    assert checker.calls == ["BLU01", "BLU02", "BLU03"]
    assert [(t.payer_id, t.result) for t in case.eligibility_tries] == [
        ("BLU01", "not_found"),
        ("BLU02", "no_answer"),
        ("BLU03", "inactive"),
    ]
    scores = [t.score for t in case.eligibility_tries]
    assert scores == sorted(scores, reverse=True) and all(0.6 <= s < 1 for s in scores)
    item = world.open_item(case)
    assert item.detail == "No payer confirmed active coverage in 3 attempts."
    assert [choice.key for choice in item.choices] == [
        "choose_payer",
        "phone_verified",
        "new_card",
        "retry",
        "close",
    ]


async def test_the_number_of_payers_tried_is_the_clients_setting() -> None:
    world, checker = _world(FAILING)
    world.set_settings(eligibility_attempts=2)
    case = await world.one(BLUE_FAX)
    assert checker.calls == ["BLU01", "BLU02"]
    assert len(case.eligibility_tries) == 2


async def test_a_later_payer_with_active_coverage_is_used() -> None:
    world, _checker = _world({"BLU02": NoAnswer("timeout"), "BLU03": ACTIVE})
    case = await world.one(BLUE_FAX)
    assert case.stage == "authorization"
    assert [t.result for t in case.eligibility_tries] == ["not_found", "no_answer", "active"]
    assert case.payer_id == "BLU03" and case.coverage is not None
    assert case.coverage.raw.startswith('{"id": "EB-1"')
    step = case.step("eligibility")
    assert step is not None and step.level == "medium"  # matched by a close name


async def test_no_payer_answering_is_tried_again_later() -> None:
    down = OutsideSystemError("Availity could not be reached.")
    world, _checker = _world({"BLU01": down, "BLU02": down, "BLU03": down})
    case = await world.one(BLUE_FAX)
    assert (case.stage, case.state, case.retries) == ("eligibility", "waiting", 1)


async def test_a_person_chooses_a_payer_from_the_active_ones() -> None:
    world, checker = _world({**FAILING, "SHP01": ACTIVE})
    case = await world.one(BLUE_FAX)
    with pytest.raises(ValidationError, match="active payers"):
        await _settle(world, case, "choose_payer", payer_id="BLU04")
    case = await _settle(world, case, "choose_payer", payer_id="SHP01")
    assert checker.calls[-1] == "SHP01"
    assert case.stage == "authorization" and case.payer_id == "SHP01"


async def test_a_phone_verification_is_kept_with_who_recorded_it() -> None:
    world, _checker = _world(FAILING)
    case = await world.one(BLUE_FAX)
    with pytest.raises(ValidationError, match="who you spoke to"):
        await _settle(world, case, "phone_verified", **{**PHONE, "spoke_to": ""})
    with pytest.raises(ValidationError, match="future"):
        await _settle(world, case, "phone_verified", **{**PHONE, "date": "12/01/2026"})
    case = await _settle(world, case, "phone_verified", **PHONE)
    assert case.stage == "authorization"
    coverage = case.coverage
    assert coverage is not None
    assert (coverage.source, coverage.recorded_by, coverage.recorded_at) == ("phone", USER, NOW)
    assert (coverage.spoke_to, coverage.call_reference, coverage.call_date) == (
        "Rep at the payer",
        "CALL-0042",
        "2026-11-23",
    )
    assert (coverage.deductible_remaining_cents, coverage.out_of_pocket_remaining_cents) == (
        10000,
        15000,
    )
    step = case.step("eligibility")
    assert step is not None and step.level == "confirmed"
    # $1,200: $100 deductible plus 20% of $1,100 is $320, but only $150 of the
    # out-of-pocket limit is left.
    assert case.share_cents == 15000


async def test_a_phone_verification_that_the_coverage_is_not_active_asks_again() -> None:
    world, _checker = _world(FAILING)
    case = await world.one(BLUE_FAX)
    case = await _settle(world, case, "phone_verified", **{**PHONE, "active": "no"})
    assert (case.stage, case.reason) == ("eligibility", "insurance_problem")
    assert case.detail == "A person called the payer: the coverage is not active."
    assert "eligibility_phone" not in case.marks


async def test_a_new_insurance_card_needs_consent_and_leaves_the_item_open() -> None:
    world, _checker = _world(FAILING)
    case = await world.one(BLUE_FAX)
    item = world.open_item(case)
    with pytest.raises(ValidationError, match="no recorded consent"):
        await _settle(world, case, "new_card")
    assert world.outbox.all("text") == []

    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)  # pyright: ignore[reportArgumentType]
    await _settle(world, case, "new_card")
    sent = world.outbox.all("text")
    assert len(sent) == 1 and sent[0].to == "5550100142"
    body = sent[0].body
    assert "insurance card" in body
    for secret in ("Blue", "Sample Health", "E0601", "CPAP", "G47"):
        assert secret not in body
    assert world.store.needs[item.id].state == "open"
    assert world.case(case).state == "needs_person"
    assert "Asked the patient for a new insurance card." in world.said(case)
    # Asking again from the same item does not send a second message, and says so
    # instead of claiming a send.
    said = len(world.said(case))
    with pytest.raises(ConflictError, match="already asked"):
        await _settle(world, case, "new_card")
    assert len(world.outbox.all("text")) == 1
    assert len(world.said(case)) == said


async def test_no_card_request_is_sent_in_shadow() -> None:
    world, _checker = _world(FAILING)
    world.set_settings(autonomy={"eligibility_checker": "shadow"})
    case = await world.one(BLUE_FAX)
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError, match="Shadow"):
        await _settle(world, case, "new_card")
    assert world.outbox.all("text") == []


def test_the_simulator_gives_the_new_answers() -> None:
    simulator = SimulatedEligibility()

    def ask(member: str) -> EligibilityAnswer:
        return simulator.check(EligibilityRequest("SHP01", member, "Testa", "Sampleton", "", ()))

    plain = ask("ZZT0001234")
    assert (plain.in_network, plain.out_of_pocket_remaining_cents) == (True, None)
    assert json.loads(plain.raw)["simulated"] is True
    assert ask("OOP0001234").out_of_pocket_remaining_cents == 10000
    assert not ask("UNKNOWN1").found
    with pytest.raises(NoAnswer):
        ask("NOANSWER1")


async def test_a_payer_that_does_not_answer_ahead_leaves_the_check_for_its_stage() -> None:
    world = World()
    case = await world.one(CPAP_FAX.split("\f")[0].replace("ZZT0001234", "NOANSWER01"))
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    # Same or Similar is not asked ahead either: the payer has not confirmed the member.
    assert [check.stage for check in case.ahead] == ["authorization"]
    assert [t.result for t in case.eligibility_tries] == ["no_answer"]
    assert world.store.needs == {}


async def test_the_out_of_pocket_left_caps_the_patients_share() -> None:
    items = (OrderItem("E0601", charge_cents=100000),)
    coverage = Coverage("P1", True, True, coinsurance_percent=20.0, deductible_remaining_cents=0)
    assert patient_share_cents(items, coverage) == 20000
    capped = replace(coverage, out_of_pocket_remaining_cents=5000)
    assert patient_share_cents(items, capped) == 5000
    assert patient_share_cents(items, replace(coverage, out_of_pocket_remaining_cents=0)) == 0

    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "OOP0001234"))
    assert case.coverage is not None and case.coverage.out_of_pocket_remaining_cents == 10000
    assert case.share_cents == 10000  # 20% of $1,200 is $240; $100 is left

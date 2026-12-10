"""Checks run while the order waits for the doctor's documents."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from connect.integrations.ports import (
    EligibilityAnswer,
    EligibilityRequest,
    SameOrSimilarAnswer,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.infrastructure.simulators import SimulatedSameOrSimilar
from connect.modules.intake.tests.fakes import (
    CPAP_FAX,
    TENANT,
    USER,
    PayerEligibility,
    World,
    all_at,
)

FIRST_PAGE = CPAP_FAX.split("\f")[0]
REPLY = (
    "SLEEP STUDY\nPatient: Testa Sampleton\nDOB: 03/04/1957\n"
    "Member ID: {member}\nAHI: 22\nHCPCS: E0601, E0562\n"
)
PHONE = {
    "spoke_to": "Rep at the payer",
    "reference": "CALL-0001",
    "date": "11/23/2026",
    "active": "yes",
    "coinsurance": "20",
    "deductible": "0",
}


@dataclass
class CountingEligibility:
    inner: PayerEligibility = field(default_factory=PayerEligibility)
    calls: list[str] = field(default_factory=list[str])

    def check(self, request: EligibilityRequest) -> EligibilityAnswer:
        self.calls.append(request.payer_id)
        return self.inner.check(request)


@dataclass
class CountingSameOrSimilar:
    inner: SimulatedSameOrSimilar = field(default_factory=SimulatedSameOrSimilar)
    calls: int = 0

    def lookup(
        self, *, payer_id: str, member_id: str, birth_date: str, hcpcs: Sequence[str]
    ) -> SameOrSimilarAnswer:
        self.calls += 1
        return self.inner.lookup(
            payer_id=payer_id, member_id=member_id, birth_date=birth_date, hcpcs=hcpcs
        )


def _counting(world: World) -> tuple[CountingEligibility, CountingSameOrSimilar]:
    eligibility, similar = CountingEligibility(), CountingSameOrSimilar()
    world.engine._outside = replace(  # pyright: ignore[reportPrivateUsage]
        world.outside, eligibility=eligibility, same_similar=similar
    )
    return eligibility, similar


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


async def test_checks_run_ahead_and_are_used_when_the_documents_return() -> None:
    world = World()
    eligibility, similar = _counting(world)
    case = await world.one(FIRST_PAGE)
    assert (case.stage, case.state, case.waiting_for) == ("documents", "waiting", "doctor")
    assert [check.stage for check in case.ahead] == ["eligibility", "same_similar", "authorization"]
    assert all(check.ok for check in case.ahead)
    assert case.coverage is not None and case.coverage.active
    assert case.ahead[2].detail == "The fee schedule says prior authorization is needed."
    assert (
        "Checked ahead while waiting for documents: eligibility, Same or Similar and prior "
        "authorization need." in world.said(case)
    )
    # Only reads: no authorization request, no patient message, only the doctor's fax.
    assert world.authorization.submitted == {}
    assert [sent.channel for sent in world.outbox.sent.values()] == ["fax"]
    assert (len(eligibility.calls), similar.calls) == (1, 1)

    await world.one(REPLY.format(member="ZZT0001234"))
    resumed = world.case(case)
    assert resumed.stage == "authorization"
    # The results kept from ahead were used: neither check was asked again.
    assert (len(eligibility.calls), similar.calls) == (1, 1)
    said = world.said(case)
    assert "Eligibility was checked ahead while waiting for documents." in said
    assert "Same or Similar was checked ahead while waiting for documents." in said


async def test_a_check_run_ahead_more_than_30_days_ago_is_run_again() -> None:
    world = World()
    eligibility, _similar = _counting(world)
    world.set_settings(doctor_reminders=10, doctor_reminder_days=30)
    case = await world.one(FIRST_PAGE)
    world.later(days=31)
    await world.one(REPLY.format(member="ZZT0001234"))
    assert world.case(case).stage == "authorization"
    assert len(eligibility.calls) == 2


async def test_a_problem_found_ahead_asks_a_person_now_and_the_order_keeps_waiting() -> None:
    world = World()
    case = await world.one(FIRST_PAGE.replace("ZZT0001234", "LAPSED0001"))
    assert (case.stage, case.state, case.waiting_for) == ("documents", "waiting", "doctor")
    item = world.open_item(case)
    assert (item.reason, item.stage, item.sub) == (
        "insurance_problem",
        "eligibility",
        "eligibility_checker",
    )
    assert item.detail == "The coverage is not active."
    assert any("Found while waiting for documents" in line for line in world.said(case))
    waiting_until = case.wait_until
    faxes = len(world.outbox.all("fax"))

    settled = await _settle(world, case, "phone_verified", **PHONE)
    # The person's answer is kept, and the order still waits for the doctor.
    assert (settled.stage, settled.state, settled.waiting_for) == ("documents", "waiting", "doctor")
    assert settled.wait_until == waiting_until
    assert "eligibility_phone" in settled.marks
    assert len(world.outbox.all("fax")) == faxes
    assert world.store.needs[item.id].state == "resolved"

    await world.one(REPLY.format(member="LAPSED0001"))
    resumed = world.case(case)
    assert resumed.stage == "authorization"
    assert resumed.coverage is not None and resumed.coverage.source == "phone"
    step = resumed.step("eligibility")
    assert step is not None and step.level == "confirmed"


async def test_a_problem_still_open_when_the_documents_return_is_not_asked_twice() -> None:
    world = World()
    case = await world.one(FIRST_PAGE.replace("ZZT0001234", "LAPSED0001"))
    await world.one(REPLY.format(member="LAPSED0001"))
    resumed = world.case(case)
    assert (resumed.stage, resumed.reason) == ("eligibility", "insurance_problem")
    # The alert to the order's owner about the filed documents is not the order's question.
    open_items = [
        i
        for i in world.store.needs.values()
        if i.case_id == case.id and i.state == "open" and i.reason != "docs_filed"
    ]
    assert len(open_items) == 1
    # Now that the order is at eligibility, the answer moves it on.
    moved = await _settle(world, resumed, "phone_verified", **PHONE)
    assert moved.stage == "authorization"


async def test_choosing_a_payer_for_a_problem_found_ahead_runs_the_check_again_now() -> None:
    world = World()
    eligibility, _similar = _counting(world)
    case = await world.one(FIRST_PAGE.replace("Sample Health Plan", "Unheard Of Mutual"))
    item = world.open_item(case)
    assert item.detail == "The insurance on the fax was not recognised."
    settled = await _settle(world, case, "choose_payer", payer_id="SHP01")
    assert (settled.stage, settled.waiting_for) == ("documents", "doctor")
    assert eligibility.calls == ["SHP01"]
    check = settled.checked_ahead("eligibility", world.clock)
    assert check is not None and check.ok


async def test_a_similar_item_found_ahead_is_raised_early() -> None:
    world = World()
    case = await world.one(FIRST_PAGE.replace("ZZT0001234", "ZZT00012SS"))
    item = world.open_item(case)
    assert (item.reason, item.stage) == ("same_similar", "same_similar")
    assert world.case(case).state == "waiting"
    settled = await _settle(world, case, "proceed")
    assert "same_similar_ok" in settled.marks and settled.stage == "documents"


async def test_stages_switched_off_are_not_checked_ahead() -> None:
    world = World()
    _eligibility, similar = _counting(world)
    world.set_settings(off=frozenset({"same_similar", "authorization"}))
    case = await world.one(FIRST_PAGE)
    assert [check.stage for check in case.ahead] == ["eligibility"]
    assert similar.calls == 0


async def test_a_resupply_has_no_same_or_similar_check_ahead() -> None:
    world = World()
    first = await world.one()
    done = world.store.orders[first.order_id]  # pyright: ignore[reportArgumentType]
    await world.store.save_order(replace(done, state="done"))
    _eligibility, similar = _counting(world)
    case = await world.one(FIRST_PAGE)
    assert [check.stage for check in case.ahead] == ["eligibility", "authorization"]
    assert similar.calls == 0


async def test_shadow_checks_ahead_but_sends_nothing() -> None:
    world = World(level="shadow")
    case = await world.one(FIRST_PAGE)
    assert case.shadow and case.stage == "documents"
    assert [check.stage for check in case.ahead] == ["eligibility", "same_similar", "authorization"]
    assert world.outbox.sent == {} and world.authorization.submitted == {}


async def test_checks_ahead_follow_the_level_of_each_team_member() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", eligibility_checker="shadow"))
    case = await world.one(FIRST_PAGE)
    # Eligibility only reads, so Shadow runs it ahead too, as it does at its own stage.
    assert "eligibility" in [check.stage for check in case.ahead]

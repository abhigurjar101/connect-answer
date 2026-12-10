"""The insurance verification note on an Intake case, by Eligibility Checker's level:
Automatic saves it as soon as the answer is clear, Suggest saves it when a person approves
the eligibility result, Shadow saves nothing. A saved note goes to the order system with
the hand-over. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from connect.integrations.ports import EligibilityAnswer
from connect.modules.coverage.domain.verification_note import NOTE_KIND
from connect.modules.intake.application.ports import (
    EligibilityAsk,
    EligibilityNotes,
    EligibilityOutcome,
)
from connect.modules.intake.domain.case import Case, Note, Resolution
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
CHECK = UUID("88888888-8888-4888-8888-888888888882")
NOTE = "INSURANCE VERIFICATION\nResult: Coverage active\nMember ID: ending in 1234"


@dataclass
class NotedChecks:
    outcome: EligibilityOutcome
    asked: list[EligibilityAsk] = field(default_factory=list[EligibilityAsk])
    notes_asked: list[UUID] = field(default_factory=list[UUID])

    async def check(self, tenant_id: UUID, ask: EligibilityAsk) -> EligibilityOutcome:
        self.asked.append(ask)
        return self.outcome

    async def verification_note(self, tenant_id: UUID, check_id: UUID) -> str:
        self.notes_asked.append(check_id)
        return NOTE


def _world(level: str, *, clear: bool = True) -> tuple[World, NotedChecks]:
    world = World()
    world.set_settings(autonomy=all_at("automatic", eligibility_checker=level))  # type: ignore[arg-type]
    checks = NotedChecks(EligibilityOutcome("answered", ACTIVE, clear=clear, check_id=CHECK))
    world.engine._checks = checks  # pyright: ignore[reportPrivateUsage]
    return world, checks


def _saved(world: World, case: Case) -> list[Note]:
    return [
        note
        for note in world.store.note_rows.values()
        if note.case_id == case.id and note.kind == NOTE_KIND
    ]


def _said(world: World, case: Case) -> list[str]:
    return [a.text for a in world.store.log if a.case_id == case.id]


def test_the_scripted_checks_give_notes() -> None:
    world, checks = _world("automatic")
    assert isinstance(checks, EligibilityNotes) and world.engine is not None


async def test_automatic_saves_the_note_once_when_the_answer_is_clear() -> None:
    world, checks = _world("automatic")
    case = await world.one()
    (note,) = _saved(world, case)
    assert note.text == NOTE and note.state == "closed"
    # The AI employee saved it: nobody's id.
    assert note.created_by.int == 0
    assert checks.notes_asked == [CHECK]
    assert "Insurance verification note saved to the order." in _said(world, case)
    # The activity line names no patient detail.
    assert not any("1234" in line for line in _said(world, case))
    # Saved once: running the case again does not save it again.
    again = await world.engine.advance(TENANT, case.id)
    assert len(_saved(world, again)) == 1


async def test_the_saved_note_goes_to_the_order_system_with_the_hand_over() -> None:
    world, _checks = _world("automatic")
    case = await world.one()
    assert (case.stage, case.waiting_for) == ("authorization", "authorization")
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("registered", {}), by=USER)
    case = await world.engine.event(TENANT, case.id, "setup_done")
    (order,) = world.dme.orders.values()
    assert order.notes == (NOTE,)
    # The note is not part of the read-back compare: the order read back the same.
    assert case.state == "done"


async def test_an_unclear_answer_at_automatic_saves_nothing() -> None:
    world, checks = _world("automatic", clear=False)
    case = await world.one()
    assert _saved(world, case) == [] and checks.notes_asked == []


async def test_suggest_saves_the_note_when_a_person_approves() -> None:
    world, _checks = _world("suggest")
    case = await world.one()
    assert _saved(world, case) == []
    item = next(
        i
        for i in world.store.needs.values()
        if i.case_id == case.id and i.state == "open" and i.reason == "insurance_problem"
    )
    after = await world.engine.resolve(TENANT, item.id, Resolution("use_result", {}), by=USER)
    (note,) = _saved(world, after)
    assert note.created_by == USER and note.text == NOTE
    assert any("after a person approved" in line for line in _said(world, after))


async def test_suggest_saves_nothing_when_the_person_does_something_else() -> None:
    world, _checks = _world("suggest")
    case = await world.one()
    item = next(
        i
        for i in world.store.needs.values()
        if i.case_id == case.id and i.state == "open" and i.reason == "insurance_problem"
    )
    after = await world.engine.resolve(TENANT, item.id, Resolution("close", {}), by=USER)
    assert _saved(world, after) == []


async def test_shadow_saves_nothing() -> None:
    world, checks = _world("shadow")
    case = await world.one()
    assert _saved(world, case) == [] and checks.notes_asked == []


def test_intake_masks_the_member_id_with_coverages_helper() -> None:
    from connect.modules.coverage.domain.verification_note import masked_member_id
    from connect.modules.intake.domain.auth_progress import masked_member_id as intake_mask

    assert intake_mask is masked_member_id

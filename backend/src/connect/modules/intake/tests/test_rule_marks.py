"""A person marks a qualification requirement as met or not met. Intake keeps the mark and
uses it every time it qualifies the order again."""

from __future__ import annotations

from dataclasses import replace

import pytest

from connect.modules.intake.domain.case import Case, RuleCheck, RuleMark
from connect.modules.intake.domain.review import evidence, result_of
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ConflictError, ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
STUDY = "document:study"
AHI = "finding:ahi"
PRESCRIPTION = "document:prescription"
SIGNATURE = "signed_within_days:signature"


async def _mark(world: World, case: Case, requirement: str, result: bool | None) -> Case:
    return await world.engine.mark_requirement(
        TENANT, case.id, requirement, result, "Seen on the chart by phone", by=USER
    )


def test_a_mark_wins_over_intakes_own_result() -> None:
    check = RuleCheck("document", "study", "The sleep study", ("E0601",), False)
    assert result_of(check, ()) is False
    mark = RuleMark(STUDY, True, "Seen", USER, NOW)
    assert result_of(check, (mark,)) is True


async def test_the_last_qualification_is_kept_with_its_evidence() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert case.stage == "documents"
    results = {check.id: check.passed for check in case.checks}
    assert results == {PRESCRIPTION: True, STUDY: False, AHI: False, SIGNATURE: True}
    prescription = next(c for c in case.checks if c.id == PRESCRIPTION)
    assert prescription.hcpcs == ("E0601", "E0562")
    found = evidence(prescription, case)
    assert (found.page, found.pages, found.quote) == (1, (1,), "")
    signature = next(c for c in case.checks if c.id == SIGNATURE)
    signed = evidence(signature, case)
    assert (signed.page, signed.quote) == (1, "Signed: 11/02/2026")
    assert signed.box is not None
    assert evidence(next(c for c in case.checks if c.id == AHI), case).page == 0


async def test_marking_a_missing_requirement_met_asks_the_doctor_only_for_the_rest() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert case.missing == ("The sleep study", "AHI")
    case = await _mark(world, case, STUDY, True)
    assert (case.stage, case.state, case.waiting_for) == ("documents", "waiting", "doctor")
    assert case.missing == ("AHI",)
    # What is asked changed, so a new request went out with only what is still missing.
    faxes = world.outbox.all("fax")
    assert len(faxes) == 2
    assert "AHI" in faxes[-1].body and "The sleep study" not in faxes[-1].body
    mark = case.mark(STUDY)
    assert mark is not None and (mark.passed, mark.by, mark.note) == (
        True,
        USER,
        "Seen on the chart by phone",
    )
    assert 'A person marked "The sleep study" as met.' in world.said(case)

    # The last failing requirement marked met: the order moves on at once.
    case = await _mark(world, case, AHI, True)
    assert case.stage == "authorization"
    assert len(world.outbox.all("fax")) == 2
    step = case.step("qualify")
    assert step is not None and step.level == "high"


async def test_marks_survive_a_new_qualification_and_a_fail_sends_it_back() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    case = await _mark(world, case, STUDY, True)
    case = await _mark(world, case, AHI, True)
    assert case.stage == "authorization"

    # A person now says the prescription is not good enough: back to the doctor.
    case = await _mark(world, case, PRESCRIPTION, False)
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    # The earlier marks were used: only the prescription is asked for.
    assert case.missing == ("A signed prescription",)
    assert {mark.requirement for mark in case.rule_marks} == {STUDY, AHI, PRESCRIPTION}
    # Intake's own results are kept beside the marks.
    own = {check.id: check.passed for check in case.checks}
    assert own[STUDY] is False and own[PRESCRIPTION] is True
    assert "A signed prescription" in world.outbox.all("fax")[-1].body


async def test_clearing_a_mark_puts_intakes_own_result_back() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    case = await _mark(world, case, STUDY, True)
    assert case.missing == ("AHI",)
    case = await _mark(world, case, STUDY, None)
    assert case.mark(STUDY) is None
    assert set(case.missing) == {"The sleep study", "AHI"}
    assert any("cleared the mark" in line for line in world.said(case))
    # Clearing again changes nothing.
    assert (await _mark(world, case, STUDY, None)).rule_marks == ()


async def test_every_requirement_marked_counts_as_confirmed() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    # The ones that pass anyway first: the order keeps waiting until the last is marked.
    for requirement in (PRESCRIPTION, SIGNATURE, STUDY, AHI):
        case = await _mark(world, case, requirement, True)
    step = case.step("qualify")
    assert step is not None
    assert (step.level, step.reason) == ("confirmed", "A person marked every requirement as met.")


async def test_a_mark_needs_a_reason_a_known_requirement_and_an_open_order() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    with pytest.raises(ValidationError, match="say why"):
        await world.engine.mark_requirement(TENANT, case.id, STUDY, True, "  ", by=USER)
    with pytest.raises(ValidationError, match="not checked"):
        await _mark(world, case, "finding:epworth", True)
    await world.store.save_case(replace(world.case(case), state="closed"))
    with pytest.raises(ConflictError):
        await _mark(world, case, STUDY, True)


async def test_a_mark_before_qualification_waits_for_it() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    # Put the order back before qualification: the mark is kept and nothing moves yet.
    early = replace(world.case(case), stage="order", state="needs_person")
    await world.store.save_case(early)
    marked = await _mark(world, early, STUDY, True)
    assert (marked.stage, marked.state) == ("order", "needs_person")
    assert marked.mark(STUDY) is not None

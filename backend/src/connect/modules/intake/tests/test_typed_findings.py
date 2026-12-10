"""Findings compare values: pass, fail or needs review. Presence-only rules work as before."""

from __future__ import annotations

from dataclasses import replace

import pytest

from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.rules import (
    Criterion,
    Facts,
    Observed,
    Requirement,
    clean_requirements,
    judge,
    requirements_body,
    requirements_of,
    validate_requirements,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, TENANT, USER, World
from connect.platform.common.errors import ValidationError

AHI_15 = Requirement("finding", "ahi", "AHI", criterion=Criterion("number", "at_least", value=15))


def _facts(text: str, confidence: str = "high", **more: str) -> Facts:
    values = {"finding:ahi": Observed(text, confidence)}
    values.update({name: Observed(value, "high") for name, value in more.items()})
    return Facts(
        documents=frozenset(),
        fields=frozenset(),
        findings=frozenset({"ahi"}),
        signed_date="2026-11-02",
        order_date="2026-11-02",
        values=values,
    )


def test_a_quoted_ahi_of_4_fails_at_least_15() -> None:
    assert judge(AHI_15, _facts("4"))[0] == "fail"
    assert judge(AHI_15, _facts("22 events per hour"))[0] == "pass"


def test_words_in_place_of_a_number_need_review() -> None:
    result, why = judge(AHI_15, _facts("mild"))
    assert result == "needs_review"
    assert why.startswith("Is AHI at least 15?")


def test_weak_proof_missing_units_and_two_numbers_need_review() -> None:
    assert judge(AHI_15, _facts("22", confidence="medium"))[0] == "needs_review"
    with_units = replace(AHI_15, criterion=Criterion("number", "at_least", 15, units=("/hr",)))
    assert judge(with_units, _facts("22"))[0] == "needs_review"
    assert judge(with_units, _facts("22/hr"))[0] == "pass"
    assert judge(AHI_15, _facts("4 then 22"))[0] == "needs_review"


def test_missing_value_fails_and_presence_only_works_as_before() -> None:
    empty = replace(_facts("22"), values={})
    assert judge(AHI_15, empty)[0] == "fail"
    plain = Requirement("finding", "ahi", "AHI")
    assert judge(plain, _facts("mild")) == ("pass", "")


def test_dates_yes_no_and_one_of() -> None:
    within = Requirement(
        "finding",
        "ahi",
        "Visit",
        criterion=Criterion("date", "within_days", days=30, other="order_date"),
    )
    assert judge(within, _facts("10/20/2026"))[0] == "pass"
    assert judge(within, _facts("01/02/2026"))[0] == "fail"
    assert judge(within, _facts("last spring"))[0] == "needs_review"
    before = replace(within, criterion=Criterion("date", "before", other="order_date"))
    assert judge(before, _facts("10/20/2026"))[0] == "pass"
    yes = Requirement("finding", "ahi", "Tried", criterion=Criterion("yes_no", "is", expect=True))
    assert judge(yes, _facts("Yes"))[0] == "pass"
    assert judge(yes, _facts("no"))[0] == "fail"
    assert judge(yes, _facts("maybe"))[0] == "needs_review"
    pick = Requirement(
        "finding", "ahi", "Mask", criterion=Criterion("one_of", "one_of", options=("full", "nasal"))
    )
    assert judge(pick, _facts("Nasal"))[0] == "pass"
    assert judge(pick, _facts("pillows"))[0] == "needs_review"


def test_the_body_keeps_old_rule_sets_exactly_and_round_trips_criteria() -> None:
    old = {"requirements": [{"kind": "finding", "key": "ahi", "label": "AHI", "days": 0}]}
    assert validate_requirements(old) == old
    body = requirements_body((AHI_15,))
    assert body["requirements"][0]["criterion"] == {"type": "number", "op": "at_least", "value": 15}
    assert requirements_of(validate_requirements(body)) == (AHI_15,)
    with pytest.raises(ValidationError):
        clean_requirements((replace(AHI_15, criterion=Criterion("number", "at_least")),))
    with pytest.raises(ValidationError):
        clean_requirements((Requirement("document", "study", "Study", criterion=AHI_15.criterion),))


def _with_ahi_rule(world: World) -> None:
    rules = world.store.rules[RULES_CPAP]
    world.store.rules[RULES_CPAP] = replace(
        rules,
        requirements=tuple(AHI_15 if r.key == "ahi" else r for r in rules.requirements),
    )


async def test_an_ahi_of_4_on_the_fax_is_asked_of_the_doctor() -> None:
    world = World()
    _with_ahi_rule(world)
    case = await world.one(CPAP_FAX.replace("AHI: 22 events per hour", "AHI: 4"))
    assert case.stage == "documents"
    assert "AHI" in case.missing
    check = next(c for c in case.checks if c.key == "ahi")
    assert check.outcome == "fail"


async def test_ahi_mild_needs_review_and_a_persons_answer_is_kept_as_a_mark() -> None:
    world = World()
    _with_ahi_rule(world)
    case = await world.one(CPAP_FAX.replace("AHI: 22 events per hour", "AHI: mild"))
    assert (case.stage, case.reason) == ("qualify", "finding_needs_review")
    assert "Is AHI at least 15?" in case.detail
    item = world.open_item(case)
    assert [choice.key for choice in item.choices] == ["met", "not_met", "close"]
    case = await world.engine.resolve(TENANT, item.id, Resolution("met"), by=USER)
    assert case.stage != "qualify"
    mark = next(m for m in case.rule_marks if m.requirement == "finding:ahi")
    assert (mark.passed, mark.by) == (True, USER)


async def test_not_met_after_review_asks_the_doctor() -> None:
    world = World()
    _with_ahi_rule(world)
    case = await world.one(CPAP_FAX.replace("AHI: 22 events per hour", "AHI: mild"))
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("not_met"), by=USER)
    assert case.stage == "documents"
    assert "AHI" in case.missing

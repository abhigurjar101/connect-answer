"""Qualification rules as blocks: "all of these" and "any of these", nested, some limited to
HCPCS codes, with plain-English questions answered only from proof on the page. A set
written as a plain list works exactly as before. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.application.engine import specs_for
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.extraction import Box, Line, Page, Proposal, read
from connect.modules.intake.domain.lcd import LcdCitation
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import (
    GROUP_LABEL,
    MAX_DEPTH,
    CheckResult,
    Facts,
    Group,
    Observed,
    Requirement,
    RuleSet,
    applied_json,
    applied_of,
    blocking,
    clean_tree,
    combine,
    for_code,
    grade,
    judge,
    qualify,
    question_name,
    regrade,
    requirements_body,
    rule_set_body,
    rule_set_of,
    rules_for,
    tree_of,
    validate_requirements,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, TENANT, USER, World
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.platform.common.errors import ValidationError

SET = UUID("66666666-6666-4666-8666-666666666666")
OUTCOMES: tuple[CheckResult, ...] = ("pass", "fail", "needs_review")

PRESCRIPTION = Requirement("document", "prescription", "A signed prescription")
STUDY = Requirement("document", "study", "The sleep study")
AHI_15 = Requirement("question", "ahi_15", "Does the sleep test show an AHI of 15 or more?")
AHI_5 = Requirement("question", "ahi_5", "Does the sleep test show an AHI from 5 through 14?")
SYMPTOMS = Requirement("question", "symptoms", "Does the record document daytime sleepiness?")
CPAP_TRIED = Requirement(
    "question", "cpap_tried", "Was CPAP tried and not tolerated?", codes=("E0470",)
)


def _facts(
    documents: tuple[str, ...] = ("prescription", "study"),
    answers: dict[str, tuple[str, str]] | None = None,
) -> Facts:
    values = {
        question_name(key): Observed(text, level) for key, (text, level) in (answers or {}).items()
    }
    return Facts(
        documents=frozenset(documents),  # type: ignore[arg-type]
        fields=frozenset(values),
        findings=frozenset(),
        signed_date="2026-11-02",
        order_date="2026-11-02",
        values=values,
    )


def _pap_tree() -> Group:
    return Group(
        "all",
        (
            PRESCRIPTION,
            STUDY,
            Group(
                "any",
                (AHI_15, Group("all", (AHI_5, SYMPTOMS), "AHI 5 to 14 with a symptom")),
                "The sleep test result qualifies",
            ),
            Group("all", (CPAP_TRIED,), "Bilevel", ("E0470",)),
        ),
    )


def _pap(**more: Any) -> RuleSet:
    root = clean_tree(_pap_tree(), ("E0601", "E0470"))
    return RuleSet(
        id=SET,
        source="medicare",
        hcpcs="E0601",
        payer_id="",
        version=3,
        requirements=(),
        tree=root,
        codes=("E0601", "E0470"),
        lcd=LcdCitation("L33718", 12, "PAP"),
        **more,
    )


def _items(*codes: str) -> tuple[OrderItem, ...]:
    return tuple(OrderItem(code) for code in codes)


# ---- the truth table of a block ------------------------------------------------------------


@pytest.mark.parametrize("left,right", list(product(OUTCOMES, OUTCOMES)))
def test_every_pair_of_results_combines_as_written(left: CheckResult, right: CheckResult) -> None:
    both = (left, right)
    expected_all: CheckResult = (
        "fail" if "fail" in both else "needs_review" if "needs_review" in both else "pass"
    )
    expected_any: CheckResult = (
        "pass" if "pass" in both else "needs_review" if "needs_review" in both else "fail"
    )
    assert combine("all", both) == expected_all
    assert combine("any", both) == expected_any


def test_the_named_cases_of_review_spreading() -> None:
    # Any of these with one met is met, whatever the others are.
    assert combine("any", ["pass", "fail", "needs_review"]) == "pass"
    # All of these with one needing review and none not met needs review.
    assert combine("all", ["pass", "needs_review"]) == "needs_review"
    # One not met in all of these is not met, even beside one that needs review.
    assert combine("all", ["needs_review", "fail"]) == "fail"
    # Any of these with nothing met, one needing review, needs review.
    assert combine("any", ["fail", "needs_review"]) == "needs_review"
    assert combine("any", ["fail", "fail"]) == "fail"


def test_blocks_nest_three_deep_and_a_missing_result_needs_review() -> None:
    a, b, c = (Requirement("question", key, f"Question {key}?") for key in "abc")
    tree = Group(
        "all",
        (
            Group(
                "any",
                (a, Group("all", (b, Group("any", (c,))))),
            ),
        ),
    )
    node = grade(tree, {a.id: "fail", b.id: "pass", c.id: "pass"})
    assert node.outcome == "pass"
    assert node.children[0].children[1].children[1].mode == "any"
    assert grade(tree, {a.id: "fail", b.id: "pass"}).outcome == "needs_review"
    assert grade(tree, {a.id: "fail", b.id: "fail", c.id: "pass"}).outcome == "fail"
    assert GROUP_LABEL == {"all": "All of these", "any": "Any of these"}


def test_only_what_keeps_the_tree_from_being_met_blocks() -> None:
    root = _pap().root
    node = grade(root, {PRESCRIPTION.id: "pass", STUDY.id: "fail", AHI_15.id: "pass"})
    assert node.outcome == "fail"
    # AHI 5 and the symptoms have no result, but the "any" block is met by AHI 15.
    assert blocking(node) == {STUDY.id, CPAP_TRIED.id}


# ---- code-specific conditions -------------------------------------------------------------


def test_a_block_for_e0470_is_left_out_for_e0601() -> None:
    root = _pap().root
    for_cpap = for_code(root, "E0601")
    assert for_cpap is not None and len(for_cpap.children) == 3
    for_bilevel = for_code(root, "E0470")
    assert for_bilevel is not None and len(for_bilevel.children) == 4
    assert for_code(Group("all", (CPAP_TRIED,)), "E0601") is None


def test_qualify_asks_the_bilevel_question_only_for_the_bilevel() -> None:
    proven = {"ahi_15": ("yes", "high")}
    cpap = qualify(_items("E0601"), "", _facts(answers=proven), [_pap()])
    assert cpap.qualifies
    assert {check.requirement.key for check in cpap.checks} == {
        "prescription",
        "study",
        "ahi_15",
        "ahi_5",
        "symptoms",
    }
    bilevel = qualify(_items("E0470"), "", _facts(answers=proven), [_pap()])
    assert not bilevel.qualifies
    assert [check.requirement.key for check in bilevel.to_review] == ["cpap_tried"]
    tree = bilevel.trees[0]
    assert (tree.hcpcs, tree.rule_set_id, tree.rule_version, tree.lcd_id) == (
        "E0470",
        SET,
        3,
        "L33718",
    )


def test_a_set_that_lists_a_code_applies_to_it_and_its_own_code_wins() -> None:
    pap = _pap()
    own = RuleSet(UUID(int=9), "medicare", "E0470", "", 1, (PRESCRIPTION,))
    assert rules_for("E0470", "", [pap]) == (pap,)
    assert rules_for("E0470", "", [pap, own]) == (own,)
    assert rules_for("E0601", "", [pap, own]) == (pap,)
    assert rules_for("E0562", "", [pap]) == ()


def test_a_code_with_nothing_left_for_it_has_no_rules() -> None:
    only_bilevel = replace(_pap(), tree=Group("all", (CPAP_TRIED,)), codes=("E0601", "E0470"))
    result = qualify(_items("E0601"), "", _facts(), [only_bilevel])
    assert result.without_rules == ("E0601",)


def test_codes_outside_the_set_or_the_parent_block_are_refused() -> None:
    with pytest.raises(ValidationError, match="E0999"):
        clean_tree(Group("all", (replace(CPAP_TRIED, codes=("E0999",)),)), ("E0601", "E0470"))
    inner = Group("all", (replace(PRESCRIPTION, codes=("E0601",)),), codes=("E0470",))
    with pytest.raises(ValidationError, match="E0601"):
        clean_tree(Group("all", (inner,)), ())


# ---- missing and what counts ----------------------------------------------------------------


def test_any_of_these_met_another_way_does_not_count_against_the_order() -> None:
    result = qualify(
        _items("E0601"),
        "",
        _facts(answers={"ahi_15": ("yes", "high"), "ahi_5": ("no", "high")}),
        [_pap()],
    )
    assert result.qualifies and result.failed == () and result.to_review == ()
    ahi_5 = next(check for check in result.checks if check.requirement.key == "ahi_5")
    assert (ahi_5.passed, ahi_5.counts) == (False, False)


def test_an_any_block_not_met_asks_for_one_of_its_choices() -> None:
    answers = {key: ("no", "high") for key in ("ahi_15", "ahi_5", "symptoms")}
    result = qualify(
        _items("E0601"), "", _facts(documents=("prescription",), answers=answers), [_pap()]
    )
    assert result.missing == ("The sleep study", "The sleep test result qualifies")
    unnamed = replace(
        _pap(),
        tree=Group("all", (Group("any", (AHI_15, Group("all", (AHI_5, SYMPTOMS)))),)),
    )
    result = qualify(_items("E0601"), "", _facts(answers=answers), [unnamed])
    assert result.missing == (
        f"One of these: {AHI_15.label}; or {AHI_5.label} and {SYMPTOMS.label}",
    )


def test_a_mark_counts_in_the_blocks() -> None:
    marks = {SYMPTOMS.id: True, AHI_5.id: True}
    result = qualify(_items("E0601"), "", _facts(), [_pap()], marks)
    assert result.qualifies
    node = result.trees[0].root
    later = regrade(node, {AHI_5.id: "fail"})
    # AHI 15 has no proven answer, so with AHI 5 now not met the "any" block needs review.
    assert later.outcome == "needs_review" and node.outcome == "pass"


def test_a_tree_is_kept_and_read_back_the_same() -> None:
    result = qualify(_items("E0470"), "", _facts(), [_pap()])
    kept = applied_json(result.trees[0])
    assert applied_of(kept) == result.trees[0]
    assert applied_of({"rule_set_id": "nope"}) is None


# ---- a plain list works as before ----------------------------------------------------------


def test_a_plain_list_is_read_and_written_exactly_as_before() -> None:
    body = requirements_body((PRESCRIPTION, Requirement("finding", "ahi", "AHI")))
    assert validate_requirements(body) == body
    shared = SharedRuleSet(
        id=SET,
        tenant_id=TENANT,
        owner="intake",
        kind="qualification_client",
        scope={"item_code": "E0601"},
        version=1,
        state="approved",
        body=body,
        created_at=__import__("datetime").datetime(2026, 11, 1),
        updated_at=__import__("datetime").datetime(2026, 11, 1),
    )
    rule_set = rule_set_of(shared, current=True)
    assert rule_set.tree is None and rule_set.codes == () and rule_set.lcd is None
    assert rule_set_body(rule_set) == body
    result = qualify(_items("E0601"), "", _facts(documents=()), [rule_set])
    assert [check.counts for check in result.checks] == [True, True]
    assert result.missing == ("A signed prescription", "AHI")


async def test_the_sample_order_qualifies_as_before_with_a_plain_list() -> None:
    world = World()
    case = await world.one(CPAP_FAX)
    assert case.stage == "authorization"
    assert [tree.root.mode for tree in case.rule_trees] == ["all", "all"]
    assert all(check.counts for check in case.checks)


def test_a_body_with_blocks_is_cleaned_and_kept() -> None:
    body = rule_set_body(_pap(notice="Drafted"))
    cleaned = validate_requirements(body)
    assert cleaned == body
    assert cleaned["codes"] == ["E0601", "E0470"]
    assert cleaned["lcd"] == {"id": "L33718", "version": 12, "title": "PAP"}
    assert cleaned["requirements"][2]["group"] == "any"
    assert tree_of(cleaned).children[3].codes == ("E0470",)  # type: ignore[union-attr]


def test_blocks_too_deep_empty_or_unknown_are_refused() -> None:
    deep: dict[str, Any] = {"kind": "document", "key": "prescription", "label": "Rx", "days": 0}
    for _ in range(MAX_DEPTH):
        deep = {"group": "all", "children": [deep]}
    with pytest.raises(ValidationError, match="levels deep"):
        validate_requirements({"requirements": [deep]})
    with pytest.raises(ValidationError, match="at least one condition"):
        validate_requirements({"requirements": [{"group": "any", "children": []}]})
    with pytest.raises(ValidationError, match="all or any"):
        validate_requirements({"requirements": [{"group": "some", "children": []}]})
    with pytest.raises(ValidationError, match="at least one requirement"):
        validate_requirements({"requirements": []})


def test_a_question_gets_a_stable_key_and_a_length_limit() -> None:
    body = {"requirements": [{"kind": "question", "key": "", "label": " Is it  documented? "}]}
    cleaned = validate_requirements(body)
    entry = cleaned["requirements"][0]
    assert entry["label"] == "Is it documented?"
    assert entry["key"].startswith("is_it_documented_")
    assert validate_requirements(body) == cleaned
    with pytest.raises(ValidationError, match="at most"):
        validate_requirements({"requirements": [{"kind": "question", "label": "x" * 401}]})


# ---- questions: the model proposes, code decides ------------------------------------------


@pytest.mark.parametrize(
    "seen,expected",
    [
        (None, "needs_review"),
        (("yes", "medium"), "needs_review"),
        (("yes", "low"), "needs_review"),
        (("maybe", "high"), "needs_review"),
        (("yes", "high"), "pass"),
        (("no", "high"), "fail"),
        (("yes", "confirmed"), "pass"),
    ],
)
def test_a_question_is_met_only_with_a_proven_yes(
    seen: tuple[str, str] | None, expected: CheckResult
) -> None:
    facts = _facts(answers={"ahi_15": seen} if seen else {})
    result, why = judge(AHI_15, facts)
    assert result == expected
    assert why


def test_the_reader_is_asked_each_question_as_a_yes_or_no_with_proof() -> None:
    specs = {spec.name: spec for spec in specs_for([_pap()])}
    spec = specs[question_name("ahi_15")]
    assert spec.kind == "answer" and spec.label == AHI_15.label
    assert "Quote the exact words" in spec.description


def _reading(*proposals: Proposal, second: tuple[Proposal, ...] = ()) -> Any:
    page = Page(1, (Line("AHI: 22 events per hour", Box(0.1, 0.1, 0.5, 0.15)),))
    specs = [spec for spec in specs_for([_pap()]) if spec.name == question_name("ahi_15")]
    return read((page,), specs, proposals, second).fields[0]


def test_an_answer_is_kept_only_when_its_quote_is_on_the_page() -> None:
    name = question_name("ahi_15")
    on_page = Proposal(name, "yes", 1, "AHI: 22 events per hour")
    both = _reading(on_page, second=(on_page,))
    assert both.status == "accepted" and both.values[0].value == "yes"
    assert both.confidence == "high"
    once = _reading(on_page)
    assert once.confidence != "high"
    invented = _reading(Proposal(name, "yes", 1, "AHI: 40 events per hour"))
    assert invented.status == "missing" and invented.values == ()
    wrong_page = _reading(Proposal(name, "yes", 2, "AHI: 22 events per hour"))
    assert wrong_page.values == ()


async def test_without_a_model_answer_the_question_waits_for_a_person() -> None:
    world = World()
    world.store.rules[RULES_CPAP] = RuleSet(
        id=RULES_CPAP,
        source="client",
        hcpcs="E0601",
        payer_id="",
        version=2,
        requirements=(),
        tree=Group("all", (PRESCRIPTION, AHI_15)),
    )
    case = await world.one(CPAP_FAX)
    assert (case.state, case.reason) == ("needs_person", "finding_needs_review")
    assert AHI_15.label in case.detail
    check = next(c for c in case.checks if c.kind == "question")
    assert (check.outcome, check.passed) == ("needs_review", False)
    tree = next(t for t in case.rule_trees if t.hcpcs == "E0601")
    assert tree.root.outcome == "needs_review" and tree.rule_version == 2
    item = next(item for item in await world.store.items(TENANT) if item.case_id == case.id)
    case = await world.engine.resolve(
        TENANT, item.id, Resolution("met", note="AHI 22 on the study"), by=USER
    )
    assert case.stage == "authorization"
    mark = case.mark(check.id)
    assert mark is not None and mark.passed

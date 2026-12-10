"""Rules that code decides: qualification, the fee schedule, coverage and whether an order
carries everything a claim needs.

The payer and matching the payer written on a fax belong to the shared `coverage` module
since wave 1, step 4; they are named here as Intake's code always has. The qualification
rule sets are kept by the shared `rules` module since wave 2, step 2, as two kinds Intake
registers (`RULE_KINDS`): the base rules (Medicare's) and the client's own, each scoped by
item code and, when it is for one payer, the payer id. A rule set's body is its
requirements, checked here.

Since the Harmony comparison (rows 11 and 12) the requirements are a tree: a block is "all
of these" or "any of these" over requirements and other blocks, nested up to `MAX_DEPTH`
levels, and a block or a requirement may apply only to some of the set's HCPCS codes
("code-specific conditions"). A body whose list holds only requirements is one "all of
these" block, read and written exactly as before. A rule set may name more codes than its
scope's item code (`codes`) and cite the Medicare LCD it was written from (`lcd`).

A requirement may be a plain-English yes or no question about the documents. The model
proposes an answer with a quote and a page; the reading code keeps it only when the quote
is on that page (as for every value); an answer not proven, or proven by one reading only,
is "Needs review" for a person, never "Met".
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.coverage.domain.payers import MIN_PAYER_SCORE as MIN_PAYER_SCORE
from connect.modules.coverage.domain.payers import PAYER_TRIES as PAYER_TRIES
from connect.modules.coverage.domain.payers import Payer as Payer
from connect.modules.coverage.domain.payers import PayerGuess as PayerGuess
from connect.modules.coverage.domain.payers import match_payers as match_payers
from connect.modules.intake.domain.fields import ANSWER_NO, ANSWER_YES, normalise, words
from connect.modules.intake.domain.lcd import LcdCitation, citation_body, citation_of, clean_codes
from connect.modules.intake.domain.order_type import KIND_LABEL as ORDER_TYPE_LABEL
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, DocumentKind, Order, OrderItem
from connect.modules.rules.domain.rules import RuleKind
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.modules.rules.domain.scope_keys import (
    SHARED_LABEL,
    SHARED_SCOPE_KEYS,
    shared_fit,
    unknown_keys,
    with_shared,
)
from connect.platform.common.errors import ValidationError

RequirementKind = Literal["document", "field", "finding", "signed_within_days", "question"]
REQUIREMENT_KINDS: tuple[RequirementKind, ...] = get_args(RequirementKind)

GroupMode = Literal["all", "any"]
GROUP_MODES: tuple[GroupMode, ...] = get_args(GroupMode)
GROUP_LABEL: dict[str, str] = {"all": "All of these", "any": "Any of these"}
MAX_DEPTH = 5
"""Levels of blocks, the whole set's own block counting as the first."""
MAX_NODES = 400
MAX_QUESTION = 400
MAX_NOTICE = 500
QUESTION_PREFIX = "question:"
ORDER_TYPES: tuple[str, ...] = tuple(ORDER_TYPE_LABEL)
"""The order types a rule set, a block or a requirement may be limited to: the words of
`domain/order_type.py` (new setup, resupply, replacement, recertification)."""

CriterionType = Literal["number", "date", "yes_no", "one_of"]
CRITERION_TYPES: tuple[CriterionType, ...] = get_args(CriterionType)
CriterionOp = Literal[
    "at_least", "at_most", "equals", "between", "within_days", "before", "after", "is", "one_of"
]
CRITERION_OPS: dict[CriterionType, tuple[CriterionOp, ...]] = {
    "number": ("at_least", "at_most", "equals", "between"),
    "date": ("within_days", "before", "after"),
    "yes_no": ("is",),
    "one_of": ("one_of",),
}
DATE_OTHERS: tuple[str, ...] = ("order_date", "signed_date")
"""The dates a date criterion may be compared with, besides another finding."""

CheckResult = Literal["pass", "fail", "needs_review"]
RESULT_LABEL: dict[str, str] = {
    "pass": "Met",
    "fail": "Not met",
    "needs_review": "Needs review",
}


@dataclass(frozen=True, slots=True)
class Criterion:
    """What a finding's value must be, not only that it is there.

    `number`: at least, at most, equals or between `value` (and `high`), optionally in one
    of `units`. `date`: within `days` of, before or after `other` (`order_date`,
    `signed_date` or `finding:<key>`). `yes_no`: is `expect`. `one_of`: one of `options`.
    """

    type: CriterionType
    op: CriterionOp
    value: float | None = None
    high: float | None = None
    """The top of a `between`."""
    units: tuple[str, ...] = ()
    """For a number: the units it must be stated in. Empty: no unit is checked."""
    days: int = 0
    other: str = ""
    expect: bool = True
    options: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Requirement:
    """One thing an order must have to qualify."""

    kind: RequirementKind
    key: str
    """A document kind, a field name, or the name of a clinical finding."""
    label: str
    days: int = 0
    """For `signed_within_days`: how old the signature may be on the order date."""
    criterion: Criterion | None = None
    """For a field or a finding: what its value must be. None: being there is enough, as
    every rule set before typed criteria."""
    codes: tuple[str, ...] = ()
    """The HCPCS codes it applies to. Empty: every code of the rule set."""
    order_types: tuple[str, ...] = ()
    """The order types it applies to (`ORDER_TYPES`). Empty: every order type."""
    evidence: tuple[str, ...] = ()
    """The evidence scope: the document kinds whose pages may satisfy a field, a finding
    or a question (such as only the prescription for "NPI on the prescription"). Empty:
    any document, as before. A value typed by a person with no page, or one known from a
    registry or our list, never satisfies a scoped requirement."""

    @property
    def id(self) -> str:
        """`kind:key`, the same for every product that asks for it."""
        return f"{self.kind}:{self.key}"


@dataclass(frozen=True, slots=True)
class Group:
    """A block of requirements: all of them, or any one of them, must be met."""

    mode: GroupMode
    children: tuple[Node, ...]
    label: str = ""
    """What the block is about, in a few words. Empty: "All of these" or "Any of these"."""
    codes: tuple[str, ...] = ()
    """The HCPCS codes it applies to. Empty: every code its parent applies to."""
    order_types: tuple[str, ...] = ()
    """The order types it applies to. Empty: every order type its parent applies to."""


type Node = Requirement | Group


def question_name(key: str) -> str:
    """The name the answer to a question is read under, beside the fields."""
    return f"{QUESTION_PREFIX}{key}"


def question_key(text: str) -> str:
    """A short, stable key for a question, made from its words."""
    said = words(text)
    slug = "_".join(said.split())[:48].strip("_") or "question"
    digest = hashlib.sha1(said.encode()).hexdigest()[:6]
    return f"{slug}_{digest}"


def _number(value: object, what: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValidationError(f"{what} must be a number")
    return float(value)


def criterion_of(raw: object) -> Criterion | None:
    """A criterion from a rule set's body. None when there is none."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValidationError("a criterion has a type and a comparison")
    item = cast(dict[str, Any], raw)
    kind: CriterionType | None = next((t for t in CRITERION_TYPES if t == item.get("type")), None)
    if kind is None:
        raise ValidationError(f"unknown criterion type: {item.get('type')}")
    op: CriterionOp | None = next((o for o in CRITERION_OPS[kind] if o == item.get("op")), None)
    if op is None:
        raise ValidationError(f"unknown comparison for a {kind} criterion: {item.get('op')}")
    days = item.get("days", 0)
    if not isinstance(days, int) or isinstance(days, bool):
        raise ValidationError("days for a criterion must be a whole number")
    units = item.get("units", [])
    options = item.get("options", [])
    if not isinstance(units, list) or not isinstance(options, list):
        raise ValidationError("units and options are lists of words")
    expect = item.get("expect", True)
    if not isinstance(expect, bool):
        raise ValidationError("a yes or no criterion expects true or false")
    return Criterion(
        type=kind,
        op=op,
        value=_number(item.get("value"), "the value to compare with"),
        high=_number(item.get("high"), "the top of the range"),
        units=tuple(str(unit) for unit in cast(list[Any], units)),
        days=days,
        other=str(item.get("other") or ""),
        expect=expect,
        options=tuple(str(option) for option in cast(list[Any], options)),
    )


def clean_criterion(criterion: Criterion) -> Criterion:
    """Refuse a criterion that could not be checked."""
    if criterion.type == "number":
        if criterion.value is None:
            raise ValidationError("a number criterion needs the value to compare with")
        if criterion.op == "between" and (
            criterion.high is None or criterion.high < criterion.value
        ):
            raise ValidationError("a range needs a top at least as big as its bottom")
    if criterion.type == "date":
        other = criterion.other.strip()
        if other not in DATE_OTHERS and not other.startswith("finding:"):
            raise ValidationError(
                "a date is compared with the order date, the signed date or a finding"
            )
        if criterion.op == "within_days" and not 1 <= criterion.days <= 3650:
            raise ValidationError("days for a date criterion must be between 1 and 3650")
    if criterion.type == "one_of":
        options = tuple(o.strip() for o in criterion.options if o.strip())
        if not options:
            raise ValidationError("a one-of criterion needs at least one option")
        criterion = replace(criterion, options=options)
    units = tuple(u.strip() for u in criterion.units if u.strip())
    return replace(criterion, units=units, other=criterion.other.strip())


def criterion_body(criterion: Criterion) -> dict[str, Any]:
    """A criterion as it is kept in a rule set's body. Only what it uses is written."""
    body: dict[str, Any] = {"type": criterion.type, "op": criterion.op}
    if criterion.type == "number":
        body["value"] = criterion.value
        if criterion.op == "between":
            body["high"] = criterion.high
        if criterion.units:
            body["units"] = list(criterion.units)
    elif criterion.type == "date":
        body["other"] = criterion.other
        if criterion.op == "within_days":
            body["days"] = criterion.days
    elif criterion.type == "yes_no":
        body["expect"] = criterion.expect
    else:
        body["options"] = list(criterion.options)
    return body


def criterion_words(criterion: Criterion) -> str:
    """The criterion in plain words, for the question a person is asked."""

    def amount(value: float | None) -> str:
        return f"{value:g}" if value is not None else ""

    unit = f" {criterion.units[0]}" if criterion.units else ""
    if criterion.type == "number":
        if criterion.op == "between":
            return f"between {amount(criterion.value)} and {amount(criterion.high)}{unit}"
        words = {"at_least": "at least", "at_most": "at most", "equals": "exactly"}
        return f"{words.get(criterion.op, criterion.op)} {amount(criterion.value)}{unit}"
    if criterion.type == "date":
        other = criterion.other.removeprefix("finding:").replace("_", " ")
        if criterion.op == "within_days":
            return f"within {criterion.days} days of the {other}"
        return f"{criterion.op} the {other}"
    if criterion.type == "yes_no":
        return "yes" if criterion.expect else "no"
    return "one of " + ", ".join(criterion.options)


RuleSource = Literal["medicare", "client"]


@dataclass(frozen=True, slots=True)
class RuleSet:
    """The requirements for one product, for every payer or for one."""

    id: UUID
    source: RuleSource
    hcpcs: str
    payer_id: str
    """Empty for every payer."""
    version: int
    requirements: tuple[Requirement, ...]
    """Every requirement of the set, in order, whatever block it is in."""
    name: str = ""
    current: bool = True
    """Whether this version applies today. A past version listed with the rest is not."""
    tree: Group | None = None
    """The blocks the requirements are in. None: one "all of these" block, as before."""
    codes: tuple[str, ...] = ()
    """More HCPCS codes the set applies to, besides `hcpcs`."""
    lcd: LcdCitation | None = None
    """The Medicare LCD the set was written from, when it names one."""
    notice: str = ""
    """A note shown with the set, such as that Connect Answer drafted it from the LCD."""
    needs_cmn: bool = False
    """True when the product needs a certificate of medical necessity (or a DME information
    form): the request to the doctor then carries a CMN page to complete and sign."""
    order_types: tuple[str, ...] = ()
    """The order types the whole set is for (the matrix "order type x payer x HCPCS").
    Empty: every order type, as every set before order types."""
    plan_id: str = ""
    """The payer's plan (its number, spaces and case ignored) the set is for (wave 3).
    Empty: every plan, as every set before plans."""
    conditions: tuple[tuple[str, str], ...] = ()
    """GF1: the shared scope keys the set names (payer class, the patient's home state or
    county, the delivery type) as (key, value) pairs, only on the client's own sets. Empty:
    none, as every set before them."""

    def __post_init__(self) -> None:
        if self.tree is not None and not self.requirements:
            # Given only as blocks: the list is every requirement in them.
            object.__setattr__(self, "requirements", leaves(self.tree))

    @property
    def root(self) -> Group:
        return self.tree if self.tree is not None else Group("all", self.requirements)

    def covers(self, hcpcs: str) -> bool:
        return hcpcs == self.hcpcs or hcpcs in self.codes

    def for_type(self, order_type: str) -> bool:
        """Whether the set applies to this order type. An order of no known type is
        checked by every set."""
        return not self.order_types or not order_type or order_type in self.order_types


def clean_order_types(raw: object) -> tuple[str, ...]:
    """Order types from a body, each known and once. Refused when one is not known."""
    if raw is None or raw == "":
        return ()
    if not isinstance(raw, (list, tuple)):
        raise ValidationError("order types are a list")
    found: list[str] = []
    for value in cast(Sequence[object], raw):
        text = str(value).strip()
        if text not in ORDER_TYPES:
            raise ValidationError(f"unknown order type: {text}. Use {', '.join(ORDER_TYPES)}")
        if text not in found:
            found.append(text)
    return tuple(found)


def clean_requirement(item: Requirement) -> Requirement:
    """One requirement, refused when it could not be checked."""
    key, label = item.key.strip(), item.label.strip()
    if item.kind == "question":
        label = " ".join(label.split())
        if not label:
            raise ValidationError("write the question")
        if len(label) > MAX_QUESTION:
            raise ValidationError(f"a question can be at most {MAX_QUESTION} characters")
        key = key or question_key(label)
        if not re.fullmatch(r"[a-z0-9_]{1,80}", key):
            raise ValidationError("a question's key is lower case letters, digits and _")
    if not key or not label:
        raise ValidationError("each requirement needs a name and what it checks")
    if item.kind == "document" and key not in DOCUMENT_LABEL:
        raise ValidationError(f"unknown document type: {key}")
    if item.kind == "signed_within_days" and not 1 <= item.days <= 3650:
        raise ValidationError("days for a signature must be between 1 and 3650")
    criterion = item.criterion
    if criterion is not None:
        if item.kind not in ("field", "finding"):
            raise ValidationError("only a field or a finding can have a criterion")
        criterion = clean_criterion(criterion)
    evidence = clean_evidence(list(item.evidence))
    if evidence and item.kind not in SCOPED_KINDS:
        raise ValidationError("only a field, a finding or a question can have an evidence scope")
    return Requirement(
        item.kind,
        key,
        label,
        item.days,
        criterion,
        clean_codes(list(item.codes)),
        clean_order_types(list(item.order_types)),
        evidence,
    )


SCOPED_KINDS: frozenset[str] = frozenset({"field", "finding", "question"})
"""The requirements an evidence scope may limit: those met by a value read on a page."""


def clean_evidence(raw: object) -> tuple[str, ...]:
    """The document kinds of an evidence scope, each known, in order, once."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ValidationError("the evidence scope is a list of document types")
    kinds: list[str] = []
    for item in cast(list[Any], raw):
        kind = str(item).strip()
        if kind not in DOCUMENT_LABEL:
            raise ValidationError(f"unknown document type in the evidence scope: {kind}")
        kinds.append(kind)
    return tuple(dict.fromkeys(kinds))


def clean_requirements(requirements: Sequence[Requirement]) -> tuple[Requirement, ...]:
    cleaned = tuple(clean_requirement(item) for item in requirements)
    if not cleaned:
        raise ValidationError("a rule set needs at least one requirement")
    return cleaned


def leaves(group: Group) -> tuple[Requirement, ...]:
    """Every requirement in the block and the blocks inside it, in order."""
    found: list[Requirement] = []
    for child in group.children:
        if isinstance(child, Group):
            found.extend(leaves(child))
        else:
            found.append(child)
    return tuple(found)


def is_flat(group: Group) -> bool:
    """One "all of these" block of requirements that apply to every code: a rule set as it
    was before blocks."""
    return (
        group.mode == "all"
        and not group.codes
        and not group.label
        and not group.order_types
        and all(
            isinstance(child, Requirement) and not child.codes and not child.order_types
            for child in group.children
        )
    )


def clean_tree(root: Group, codes: Sequence[str] = ()) -> Group:
    """The blocks as they are kept: each block has something in it, is at most `MAX_DEPTH`
    levels deep, and names only codes its parent applies to (and, when the set lists its
    codes, codes of the set)."""
    count = 0

    def clean(group: Group, depth: int, allowed: tuple[str, ...]) -> Group:
        nonlocal count
        if depth > MAX_DEPTH:
            raise ValidationError(f"blocks can be at most {MAX_DEPTH} levels deep")
        if group.mode not in GROUP_MODES:
            raise ValidationError(f"a block is all or any, not {group.mode}")
        own = _codes_within(group.codes, allowed)
        inside = own or allowed
        children: list[Node] = []
        for child in group.children:
            count += 1
            if count > MAX_NODES:
                raise ValidationError(f"a rule set can hold at most {MAX_NODES} conditions")
            if isinstance(child, Group):
                children.append(clean(child, depth + 1, inside))
            else:
                requirement = clean_requirement(child)
                children.append(
                    replace(requirement, codes=_codes_within(requirement.codes, inside))
                )
        if not children:
            raise ValidationError("a block needs at least one condition in it")
        return Group(
            group.mode,
            tuple(children),
            " ".join(group.label.split())[:200],
            own,
            clean_order_types(list(group.order_types)),
        )

    if not root.children:
        raise ValidationError("a rule set needs at least one requirement")
    cleaned = clean(root, 1, tuple(codes))
    if not leaves(cleaned):
        raise ValidationError("a rule set needs at least one requirement")
    return cleaned


def _codes_within(codes: Sequence[str], allowed: Sequence[str]) -> tuple[str, ...]:
    found = clean_codes(list(codes))
    if allowed:
        outside = [code for code in found if code not in allowed]
        if outside:
            raise ValidationError(
                f"{', '.join(outside)} is not a code this block can apply to: "
                f"use {', '.join(allowed)}"
            )
    return found


def applies_to(node: Node, hcpcs: str, order_type: str = "") -> bool:
    if node.codes and hcpcs not in node.codes:
        return False
    return not node.order_types or not order_type or order_type in node.order_types


def for_code(group: Group, hcpcs: str, order_type: str = "") -> Group | None:
    """The block as it applies to one code (and, when given, one order type): what names
    other codes or other order types is left out, and a block left empty with it. None
    when nothing applies."""
    if not applies_to(group, hcpcs, order_type):
        return None
    kept: list[Node] = []
    for child in group.children:
        if isinstance(child, Group):
            found = for_code(child, hcpcs, order_type)
            if found is not None:
                kept.append(found)
        elif applies_to(child, hcpcs, order_type):
            kept.append(child)
    return replace(group, children=tuple(kept)) if kept else None


def rules_for(
    hcpcs: str,
    payer_id: str,
    rule_sets: Sequence[RuleSet],
    order_type: str = "",
    plan_id: str = "",
    known: Mapping[str, str] | None = None,
) -> tuple[RuleSet, ...]:
    """The rule sets that apply to one product for one payer (and order type): Medicare's
    base rules and the client's own. The client's add to the base; they never remove a
    requirement.

    For each source one set applies: one for this payer wins over one for every payer, then
    one limited to this order type over one for every type, then one whose item code is
    this code over one that lists it among its codes, then the newest version. A set
    limited to other order types does not apply.

    Wave 3: a set for the order's plan wins over one for the payer; a set for another plan
    (or for a plan when the order's is not known) does not apply.

    GF1: a client set naming shared keys (`conditions`: payer class, the patient's home
    state or county, the delivery type) applies only when each has the order's value in
    `known`; between sets otherwise alike, the one naming more of them wins, just before
    the newest version. A set naming none ranks exactly as before. A key whose value is not
    known never matches (`unsure_for` lists such sets for a person).
    """
    return _choose(hcpcs, payer_id, rule_sets, order_type, plan_id, known or {})[0]


def unsure_for(
    hcpcs: str,
    payer_id: str,
    rule_sets: Sequence[RuleSet],
    order_type: str = "",
    plan_id: str = "",
    known: Mapping[str, str] | None = None,
) -> tuple[tuple[RuleSet, tuple[str, ...]], ...]:
    """GF1: the client sets that would apply in place of the chosen one if a shared key
    they name were known for the order, with those keys. Which rules apply then depends on
    a value nobody has: a person decides, it is never a pass."""
    return _choose(hcpcs, payer_id, rule_sets, order_type, plan_id, known or {})[1]


def _choose(
    hcpcs: str,
    payer_id: str,
    rule_sets: Sequence[RuleSet],
    order_type: str,
    plan_id: str,
    known: Mapping[str, str],
) -> tuple[tuple[RuleSet, ...], tuple[tuple[RuleSet, tuple[str, ...]], ...]]:
    chosen: dict[RuleSource, RuleSet] = {}
    waiting: list[tuple[RuleSet, tuple[str, ...]]] = []
    plan = plan_key(plan_id)

    def rank(rule_set: RuleSet) -> tuple[bool, bool, bool, bool, int, int]:
        return (
            bool(rule_set.plan_id),
            bool(rule_set.payer_id),
            bool(rule_set.order_types),
            rule_set.hcpcs == hcpcs,
            len(rule_set.conditions),
            rule_set.version,
        )

    for rule_set in rule_sets:
        if not rule_set.covers(hcpcs) or rule_set.payer_id not in ("", payer_id):
            continue
        if rule_set.plan_id and plan_key(rule_set.plan_id) != plan:
            continue
        if not rule_set.for_type(order_type):
            continue
        if rule_set.conditions:
            conditions = dict(rule_set.conditions)
            fit = shared_fit(conditions, known)
            if fit == "no":
                continue
            if fit == "unknown":
                waiting.append((rule_set, unknown_keys(conditions, known)))
                continue
        current = chosen.get(rule_set.source)
        if current is None or rank(rule_set) > rank(current):
            chosen[rule_set.source] = rule_set
    unsure = tuple(
        (rule_set, keys)
        for rule_set, keys in waiting
        if (current := chosen.get(rule_set.source)) is None or rank(rule_set) > rank(current)
    )
    return tuple(chosen[source] for source in ("medicare", "client") if source in chosen), unsure


RULES_OWNER = "intake"
"""The owner of Intake's kinds of rule set in the shared `rules` module."""
KIND_OF_SOURCE: dict[RuleSource, str] = {
    "medicare": "qualification_base",
    "client": "qualification_client",
}
SOURCE_OF_KIND: dict[str, RuleSource] = {kind: source for source, kind in KIND_OF_SOURCE.items()}
ITEM_CODE = "item_code"
PAYER_ID = "payer_id"
PLAN_ID = "plan_id"
"""Wave 3: a rule set for one plan of a payer (its number, spaces and case ignored)."""


def plan_key(value: str) -> str:
    """A plan number as it is matched: spaces and case ignored (as billing's routing)."""
    return "".join(value.split()).upper()


def _requirement_entry(r: Requirement) -> dict[str, Any]:
    entry: dict[str, Any] = {"kind": r.kind, "key": r.key, "label": r.label, "days": r.days}
    if r.criterion is not None:
        entry["criterion"] = criterion_body(r.criterion)
    if r.codes:
        entry["codes"] = list(r.codes)
    if r.order_types:
        entry["order_types"] = list(r.order_types)
    if r.evidence:
        entry["evidence"] = list(r.evidence)
    return entry


def requirements_body(requirements: Sequence[Requirement]) -> dict[str, Any]:
    """A rule set's body: its requirements, in order. A requirement with no criterion is
    written as it always was."""
    return {"requirements": [_requirement_entry(r) for r in requirements]}


def _node_entry(node: Node) -> dict[str, Any]:
    if isinstance(node, Requirement):
        return _requirement_entry(node)
    entry: dict[str, Any] = {
        "group": node.mode,
        "children": [_node_entry(child) for child in node.children],
    }
    if node.label:
        entry["label"] = node.label
    if node.codes:
        entry["codes"] = list(node.codes)
    if node.order_types:
        entry["order_types"] = list(node.order_types)
    return entry


def rule_body(
    root: Group,
    *,
    codes: Sequence[str] = (),
    lcd: LcdCitation | None = None,
    notice: str = "",
    needs_cmn: bool = False,
    order_types: Sequence[str] = (),
) -> dict[str, Any]:
    """A rule set's body with its blocks. A set of one "all of these" block with nothing
    else is written exactly as before blocks. `cmn` and `order_types` are written only
    when set."""
    if root.mode != "all" or root.codes or root.label or root.order_types:
        # The whole set's own block is always "all of these": anything else is one block
        # inside it.
        root = Group("all", (root,))
    body: dict[str, Any] = {"requirements": [_node_entry(child) for child in root.children]}
    if codes:
        body["codes"] = list(codes)
    if lcd is not None:
        body["lcd"] = citation_body(lcd)
    if notice:
        body["notice"] = notice
    if needs_cmn:
        body["cmn"] = True
    if order_types:
        body["order_types"] = list(order_types)
    return body


def rule_set_body(rule_set: RuleSet) -> dict[str, Any]:
    return rule_body(
        rule_set.root,
        codes=rule_set.codes,
        lcd=rule_set.lcd,
        notice=rule_set.notice,
        needs_cmn=rule_set.needs_cmn,
        order_types=rule_set.order_types,
    )


def _requirement_kind(value: object) -> RequirementKind | None:
    for kind in REQUIREMENT_KINDS:
        if kind == value:
            return kind
    return None


def _codes_of(item: Mapping[str, Any]) -> tuple[str, ...]:
    return clean_codes(item.get("codes"))


def _node_of(entry: object, depth: int) -> Node:
    if not isinstance(entry, dict):
        raise ValidationError("each requirement has a kind, a key, a label and days")
    item = cast(dict[str, Any], entry)
    if "group" in item:
        if depth >= MAX_DEPTH:
            raise ValidationError(f"blocks can be at most {MAX_DEPTH} levels deep")
        mode: GroupMode | None = next((m for m in GROUP_MODES if m == item.get("group")), None)
        if mode is None:
            raise ValidationError(f"a block is all or any, not {item.get('group')}")
        children = item.get("children")
        if not isinstance(children, list):
            raise ValidationError("a block holds a list of conditions")
        return Group(
            mode,
            tuple(_node_of(child, depth + 1) for child in cast(list[Any], children)),
            str(item.get("label") or ""),
            _codes_of(item),
            clean_order_types(item.get("order_types")),
        )
    kind = _requirement_kind(item.get("kind"))
    if kind is None:
        raise ValidationError(f"unknown requirement type: {item.get('kind')}")
    days = item.get("days", 0)
    if not isinstance(days, int) or isinstance(days, bool):
        raise ValidationError("days for a requirement must be a whole number")
    return Requirement(
        kind,
        str(item.get("key") or ""),
        str(item.get("label") or ""),
        days,
        criterion_of(item.get("criterion")),
        _codes_of(item),
        clean_order_types(item.get("order_types")),
        clean_evidence(item.get("evidence")),
    )


def tree_of(body: Mapping[str, Any]) -> Group:
    """The blocks a body holds, as one "all of these" block over its list."""
    listed = body.get("requirements")
    if not isinstance(listed, list):
        raise ValidationError("the rules need a list of requirements")
    return Group("all", tuple(_node_of(entry, 1) for entry in cast(list[Any], listed)))


def requirements_of(body: Mapping[str, Any]) -> tuple[Requirement, ...]:
    """The requirements a body holds, whatever block each is in. A requirement that does
    not read is refused."""
    return leaves(tree_of(body))


def notice_of(body: Mapping[str, Any]) -> str:
    text = " ".join(str(body.get("notice") or "").split())
    if len(text) > MAX_NOTICE:
        raise ValidationError(f"the note on a rule set can be at most {MAX_NOTICE} characters")
    return text


def validate_requirements(body: Mapping[str, Any]) -> Mapping[str, Any]:
    """The check Intake gives the rules module for its kinds. A body of a plain list comes
    back as it always did."""
    codes = clean_codes(body.get("codes"))
    root = clean_tree(tree_of(body), codes)
    return rule_body(
        root,
        codes=codes,
        lcd=citation_of(body.get("lcd")),
        notice=notice_of(body),
        needs_cmn=body.get("cmn") is True,
        order_types=clean_order_types(body.get("order_types")),
    )


def _scope_value(key: str, value: str) -> str:
    if key == PLAN_ID:
        return plan_key(value)
    return normalise("code", value) if key == ITEM_CODE else value


_CODES_SCHEMA: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
_ORDER_TYPES_SCHEMA: dict[str, Any] = {"type": "array", "items": {"enum": list(ORDER_TYPES)}}

_REQUIREMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["requirements"],
    "$defs": {
        "requirement": {
            "type": "object",
            "required": ["kind", "key", "label"],
            "properties": {
                "kind": {"enum": list(REQUIREMENT_KINDS)},
                "key": {"type": "string"},
                "label": {"type": "string"},
                "days": {"type": "integer", "minimum": 0, "maximum": 3650},
                "codes": _CODES_SCHEMA,
                "order_types": _ORDER_TYPES_SCHEMA,
                "evidence": {"type": "array", "items": {"enum": list(DOCUMENT_LABEL)}},
                "criterion": {
                    "type": "object",
                    "required": ["type", "op"],
                    "properties": {
                        "type": {"enum": list(CRITERION_TYPES)},
                        "op": {"enum": list(get_args(CriterionOp))},
                        "value": {"type": "number"},
                        "high": {"type": "number"},
                        "units": {"type": "array", "items": {"type": "string"}},
                        "days": {"type": "integer", "minimum": 0, "maximum": 3650},
                        "other": {"type": "string"},
                        "expect": {"type": "boolean"},
                        "options": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
        "group": {
            "type": "object",
            "required": ["group", "children"],
            "properties": {
                "group": {"enum": list(GROUP_MODES)},
                "label": {"type": "string"},
                "codes": _CODES_SCHEMA,
                "order_types": _ORDER_TYPES_SCHEMA,
                "children": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/node"}},
            },
        },
        "node": {"oneOf": [{"$ref": "#/$defs/requirement"}, {"$ref": "#/$defs/group"}]},
    },
    "properties": {
        "requirements": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/node"}},
        "codes": _CODES_SCHEMA,
        "lcd": {
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {"type": "string"},
                "version": {"type": ["integer", "null"]},
                "title": {"type": "string"},
            },
        },
        "notice": {"type": "string"},
        "cmn": {"type": "boolean"},
        "order_types": _ORDER_TYPES_SCHEMA,
    },
}

RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=RULES_OWNER,
        key=KIND_OF_SOURCE["medicare"],
        label="Base qualification rules (Medicare)",
        scope_keys=(ITEM_CODE, PAYER_ID, PLAN_ID),
        validate=validate_requirements,
        required=(ITEM_CODE,),
        schema=_REQUIREMENTS_SCHEMA,
        description="What an order for this item must have to qualify, before the client's own"
        " rules add to it.",
        clean_value=_scope_value,
    ),
    RuleKind(
        owner=RULES_OWNER,
        key=KIND_OF_SOURCE["client"],
        label="The client's qualification rules",
        # GF1: the client's own sets may also name the shared keys, after their own. The
        # base (Medicare) sets do not: they apply to every payer, as decided (D3, Q10).
        scope_keys=with_shared((ITEM_CODE, PAYER_ID, PLAN_ID)),
        validate=validate_requirements,
        required=(ITEM_CODE,),
        schema=_REQUIREMENTS_SCHEMA,
        description="What the client adds to the base rules for this item, for every payer or one.",
        clean_value=_scope_value,
    ),
)


def rule_scope(rule_set: RuleSet) -> dict[str, str]:
    scope = {ITEM_CODE: rule_set.hcpcs}
    if rule_set.payer_id:
        scope[PAYER_ID] = rule_set.payer_id
    if rule_set.plan_id:
        scope[PLAN_ID] = rule_set.plan_id
    scope.update(rule_set.conditions)
    return scope


def rule_set_of(shared: SharedRuleSet, *, current: bool) -> RuleSet:
    """Intake's view of a rule set the rules module keeps."""
    tree = tree_of(shared.body)
    return RuleSet(
        id=shared.id,
        source=SOURCE_OF_KIND.get(shared.kind, "client"),
        hcpcs=shared.scope.get(ITEM_CODE, ""),
        payer_id=shared.scope.get(PAYER_ID, ""),
        plan_id=shared.scope.get(PLAN_ID, ""),
        conditions=tuple(
            (key, shared.scope[key]) for key in SHARED_SCOPE_KEYS if shared.scope.get(key)
        ),
        version=shared.version,
        requirements=leaves(tree),
        name=shared.name,
        current=current,
        tree=None if is_flat(tree) else tree,
        codes=clean_codes(shared.body.get("codes")),
        lcd=citation_of(shared.body.get("lcd")),
        notice=str(shared.body.get("notice") or ""),
        needs_cmn=shared.body.get("cmn") is True,
        order_types=clean_order_types(shared.body.get("order_types")),
    )


@dataclass(frozen=True, slots=True)
class Observed:
    """A value as it was read, and how sure code is of it."""

    text: str
    confidence: str
    """high, medium, low or confirmed."""
    documents: frozenset[str] = frozenset()
    """The kinds of the documents the value was read on. Empty: on no page known (typed
    by a person, or kept before this was recorded)."""


@dataclass(frozen=True, slots=True)
class Facts:
    """What is known about an order when it is qualified."""

    documents: frozenset[DocumentKind]
    fields: frozenset[str]
    """Names of the fields that were read and accepted."""
    findings: frozenset[str]
    signed_date: str
    order_date: str
    values: Mapping[str, Observed] = field(default_factory=dict[str, Observed])
    """What was read for each field and finding (`finding:<key>`), with how sure it is.
    Only a requirement with a criterion looks at it."""


@dataclass(frozen=True, slots=True)
class Check:
    hcpcs: str
    requirement: Requirement
    passed: bool
    rule_set_id: UUID
    rule_version: int
    source: RuleSource
    own: bool | None = None
    """Intake's own result when a person's mark decided `passed`. None when no mark did."""
    result: CheckResult | None = None
    """Intake's own pass, fail or needs review, before any mark. None on a check made
    before results had three values: then `passed` says pass or fail."""
    why: str = ""
    """For a criterion: what the value was compared with, or the question for a person."""
    counts: bool = True
    """False when the order does not need this requirement although it is not met: an "any
    of these" block it is in is met another way. Always true in a set without blocks."""

    @property
    def marked(self) -> bool:
        return self.own is not None

    @property
    def outcome(self) -> CheckResult:
        """The result that counts: a person's mark is pass or fail; otherwise Intake's."""
        if self.marked or self.result is None:
            return "pass" if self.passed else "fail"
        return self.result


@dataclass(frozen=True, slots=True)
class ResultNode:
    """A block or a requirement of a rule set as it came out for one product."""

    outcome: CheckResult
    mode: GroupMode | None = None
    """All or any for a block. None for a requirement."""
    label: str = ""
    codes: tuple[str, ...] = ()
    requirement: str = ""
    """For a requirement: its id (`kind:key`)."""
    children: tuple[ResultNode, ...] = ()


@dataclass(frozen=True, slots=True)
class AppliedTree:
    """One rule set's blocks as they came out for one product, with the version used."""

    hcpcs: str
    rule_set_id: UUID
    rule_version: int
    source: RuleSource
    name: str
    lcd_id: str
    root: ResultNode


def combine(mode: GroupMode, outcomes: Sequence[CheckResult]) -> CheckResult:
    """A block's result from its conditions' results.

    All of these: met when every one is met; not met when any is not met; otherwise (some
    need review, none is not met) it needs review. Any of these: met when one is met; not
    met when every one is not met; otherwise it needs review."""
    if mode == "all":
        if "fail" in outcomes:
            return "fail"
        return "needs_review" if "needs_review" in outcomes else "pass"
    if "pass" in outcomes:
        return "pass"
    return "needs_review" if "needs_review" in outcomes else "fail"


def grade(group: Group, outcomes: Mapping[str, CheckResult]) -> ResultNode:
    """The block's results from each requirement's result (by id). A requirement with no
    result needs review."""
    children: list[ResultNode] = []
    for child in group.children:
        if isinstance(child, Group):
            children.append(grade(child, outcomes))
        else:
            children.append(
                ResultNode(
                    outcomes.get(child.id, "needs_review"),
                    label=child.label,
                    codes=child.codes,
                    requirement=child.id,
                )
            )
    found = tuple(children)
    return ResultNode(
        combine(group.mode, [c.outcome for c in found]),
        group.mode,
        group.label,
        group.codes,
        children=found,
    )


def regrade(node: ResultNode, outcomes: Mapping[str, CheckResult]) -> ResultNode:
    """The same tree with each requirement's result as it is now (after a person's mark)."""
    if node.mode is None:
        return replace(node, outcome=outcomes.get(node.requirement, node.outcome))
    children = tuple(regrade(child, outcomes) for child in node.children)
    return replace(
        node, outcome=combine(node.mode, [c.outcome for c in children]), children=children
    )


def blocking(node: ResultNode) -> set[str]:
    """The requirements that keep a tree from being met: those not met under blocks that
    are not met. Under a block met anyway, none."""
    if node.outcome == "pass":
        return set()
    if node.mode is None:
        return {node.requirement}
    found: set[str] = set()
    for child in node.children:
        found |= blocking(child)
    return found


def missing_of(node: ResultNode, labels: Mapping[str, str]) -> list[str]:
    """What to ask the doctor for so the tree is met. A block or requirement that needs
    review is asked of a person first. For "any of these", one entry naming the choices."""
    if node.outcome != "fail":
        return []
    if node.mode is None:
        return [labels.get(node.requirement, node.requirement)]
    parts = [missing_of(child, labels) for child in node.children]
    if node.mode == "all":
        return [label for part in parts for label in part]
    if node.label:
        return [node.label]
    options = [" and ".join(part) for part in parts if part]
    if len(options) == 1:
        return [options[0]]
    return ["One of these: " + "; or ".join(options)]


def _labels_of(node: ResultNode) -> dict[str, str]:
    if node.mode is None:
        return {node.requirement: node.label}
    found: dict[str, str] = {}
    for child in node.children:
        found.update(_labels_of(child))
    return found


def _node_json(node: ResultNode) -> dict[str, Any]:
    if node.mode is None:
        return {"r": node.requirement, "o": node.outcome, "l": node.label, "c": list(node.codes)}
    return {
        "g": node.mode,
        "o": node.outcome,
        "l": node.label,
        "c": list(node.codes),
        "k": [_node_json(child) for child in node.children],
    }


_OUTCOMES: dict[str, CheckResult] = {"pass": "pass", "fail": "fail", "needs_review": "needs_review"}


def _result_node(raw: Mapping[str, Any]) -> ResultNode:
    outcome = _OUTCOMES.get(str(raw.get("o")), "needs_review")
    codes = tuple(str(code) for code in cast(list[Any], raw.get("c") or []))
    mode: GroupMode | None = next((m for m in GROUP_MODES if m == raw.get("g")), None)
    if mode is None:
        return ResultNode(outcome, None, str(raw.get("l") or ""), codes, str(raw.get("r") or ""))
    children = tuple(
        _result_node(cast(dict[str, Any], child))
        for child in cast(list[Any], raw.get("k") or [])
        if isinstance(child, dict)
    )
    return ResultNode(outcome, mode, str(raw.get("l") or ""), codes, "", children)


def applied_json(tree: AppliedTree) -> dict[str, Any]:
    """A tree as a case keeps it (sealed with the rest of what the case holds)."""
    return {
        "hcpcs": tree.hcpcs,
        "rule_set_id": str(tree.rule_set_id),
        "version": tree.rule_version,
        "source": tree.source,
        "name": tree.name,
        "lcd": tree.lcd_id,
        "root": _node_json(tree.root),
    }


def applied_of(raw: object) -> AppliedTree | None:
    """A tree a case kept. None when it does not read."""
    if not isinstance(raw, dict):
        return None
    item = cast(dict[str, Any], raw)
    try:
        rule_set_id = UUID(str(item.get("rule_set_id")))
    except ValueError:
        return None
    root = item.get("root")
    if not isinstance(root, dict):
        return None
    return AppliedTree(
        hcpcs=str(item.get("hcpcs") or ""),
        rule_set_id=rule_set_id,
        rule_version=int(item.get("version") or 0),
        source="medicare" if item.get("source") == "medicare" else "client",
        name=str(item.get("name") or ""),
        lcd_id=str(item.get("lcd") or ""),
        root=_result_node(cast(dict[str, Any], root)),
    )


@dataclass(frozen=True, slots=True)
class Qualification:
    checks: tuple[Check, ...]
    without_rules: tuple[str, ...]
    """Products with no rules loaded. A person qualifies these."""
    trees: tuple[AppliedTree, ...] = ()
    """Each rule set's blocks as they came out, per product."""

    @property
    def failed(self) -> tuple[Check, ...]:
        """Checks not met that the order needs: one in an "any of these" block met another
        way is not counted."""
        return tuple(check for check in self.checks if not check.passed and check.counts)

    @property
    def qualifies(self) -> bool:
        return not self.failed and not self.without_rules

    @property
    def to_review(self) -> tuple[Check, ...]:
        """Checks a person must answer: a value that is there but could not be judged.
        They block like a failure, but they are a question for a person, not for the
        doctor."""
        return tuple(
            check for check in self.checks if check.outcome == "needs_review" and check.counts
        )

    @property
    def missing(self) -> tuple[str, ...]:
        """What to ask the doctor for, each thing once. A check that needs review is asked
        of a person first, not of the doctor."""
        if not self.trees:
            return tuple(
                dict.fromkeys(
                    check.requirement.label
                    for check in self.failed
                    if check.outcome != "needs_review"
                )
            )
        found: list[str] = []
        for tree in self.trees:
            found.extend(missing_of(tree.root, _labels_of(tree.root)))
        return tuple(dict.fromkeys(found))


def _days_between(earlier: str, later: str) -> int | None:
    try:
        return (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    except ValueError:
        return None


def _passes(requirement: Requirement, facts: Facts) -> bool:
    if requirement.kind == "document":
        return requirement.key in facts.documents
    if requirement.kind == "field":
        return requirement.key in facts.fields
    if requirement.kind == "finding":
        return requirement.key in facts.findings
    age = _days_between(facts.signed_date, facts.order_date or facts.signed_date)
    return age is not None and 0 <= age <= requirement.days


_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")
_YES = frozenset({"yes", "y", "true", "present", "positive", "checked", "done", "x"})
_NO = frozenset({"no", "n", "false", "absent", "negative", "none", "not done"})


def _sure(confidence: str) -> bool:
    return confidence in ("high", "confirmed")


def _value_name(requirement: Requirement) -> str:
    return f"finding:{requirement.key}" if requirement.kind == "finding" else requirement.key


def answer(requirement: Requirement, facts: Facts) -> tuple[CheckResult, str]:
    """A question's result. The model proposed an answer with a quote and a page, and the
    reading kept it only when the quote is on that page. Code decides:

    - no answer kept (none proposed, none proven, or no model connected): needs review;
    - an answer that is not plainly yes or no: needs review;
    - an answer proven by one reading only, or by two that used the same method (below
      high): needs review;
    - a proven yes: met; a proven no: not met.

    So an answer without proof is never "Met"."""
    seen = facts.values.get(question_name(requirement.key))
    if seen is None or not seen.text.strip():
        return "needs_review", (
            "No answer with proof on a page was found. A person answers it from the documents."
        )
    said = words(seen.text)
    yes = True if said in ANSWER_YES else False if said in ANSWER_NO else None
    if yes is None:
        return "needs_review", f'The answer read was "{seen.text.strip()[:80]}". A person answers.'
    word = "yes" if yes else "no"
    if not _sure(seen.confidence):
        return "needs_review", (
            f"The documents seem to say {word}, but the proof was not read with high "
            "confidence. A person checks the quote."
        )
    if yes:
        return "pass", "Yes. The quote below is on the page."
    return "fail", "No. The quote below is on the page."


def judge(requirement: Requirement, facts: Facts) -> tuple[CheckResult, str]:
    """Pass, fail or needs review for one requirement, and why in plain words.

    Without a criterion a requirement passes when what it names is there, exactly as
    before. With one, the value is compared: it fails when it is missing or does not meet
    the criterion, and needs review when it cannot be read as the criterion needs (no
    number, no unit, not a date), or the proof behind it is weak (below high).

    A question is answered by `answer`.

    A requirement with an evidence scope is judged only on a value read on a page of one
    of its documents (`in_scope`); outside the scope it is not met, or needs review when
    the value's page is not known."""
    out = in_scope(requirement, facts)
    if out is not None:
        return out
    if requirement.kind == "question":
        return answer(requirement, facts)
    criterion = requirement.criterion
    if criterion is None or requirement.kind not in ("field", "finding"):
        passed = _passes(requirement, facts)
        return ("pass" if passed else "fail"), ""
    name = _value_name(requirement)
    seen = facts.values.get(name)
    if seen is None or not seen.text.strip():
        return "fail", f"{requirement.label} was not found."
    wanted = criterion_words(criterion)
    question = f'Is {requirement.label} {wanted}? The fax says "{seen.text.strip()[:80]}".'
    outcome = _compare(criterion, seen.text, facts)
    if outcome is None:
        return "needs_review", question
    if not _sure(seen.confidence):
        return "needs_review", f"{question} It was not read with high confidence."
    if outcome:
        return "pass", f"{requirement.label} is {wanted}."
    return "fail", f"{requirement.label} is not {wanted}."


def _document_label(kind: str) -> str:
    return next((label for key, label in DOCUMENT_LABEL.items() if key == kind), kind)


def in_scope(requirement: Requirement, facts: Facts) -> tuple[CheckResult, str] | None:
    """None when the evidence scope lets the requirement be judged as usual: it has no
    scope, nothing was read for it, or what was read is on a document in its scope.
    Otherwise its result: not met when the value is only on other documents, needs review
    when the value is on no page known (a person shows the page)."""
    if not requirement.evidence or requirement.kind not in SCOPED_KINDS:
        return None
    name = (
        question_name(requirement.key)
        if requirement.kind == "question"
        else _value_name(requirement)
    )
    seen = facts.values.get(name)
    if seen is None or not seen.text.strip():
        return None
    allowed = ", ".join(_document_label(kind) for kind in requirement.evidence)
    if seen.documents & set(requirement.evidence):
        return None
    if not seen.documents:
        return "needs_review", (
            f"{requirement.label} is not shown on a page of: {allowed}. Only those documents "
            "may satisfy it; a registry or our records never do. A person shows the page."
        )
    found_on = ", ".join(sorted(_document_label(kind) for kind in seen.documents))
    return "fail", (
        f"{requirement.label} was found only on {found_on}. Only these may satisfy it: {allowed}."
    )


def _compare(criterion: Criterion, text: str, facts: Facts) -> bool | None:
    """Whether the value meets the criterion. None when it cannot be told from the value."""
    words = " ".join(text.casefold().split())
    if criterion.type == "number":
        numbers = {float(found) for found in _NUMBER.findall(words)}
        if len(numbers) != 1:
            return None
        if criterion.units and not any(unit.casefold() in words for unit in criterion.units):
            return None
        number = numbers.pop()
        low = criterion.value if criterion.value is not None else 0.0
        if criterion.op == "at_least":
            return number >= low
        if criterion.op == "at_most":
            return number <= low
        if criterion.op == "equals":
            return number == low
        high = criterion.high if criterion.high is not None else low
        return low <= number <= high
    if criterion.type == "date":
        day = normalise("date", text)
        if criterion.other.startswith("finding:"):
            found = facts.values.get(criterion.other)
            other = normalise("date", found.text) if found else ""
        else:
            other = facts.signed_date if criterion.other == "signed_date" else facts.order_date
        between = _days_between(other, day) if day and other else None
        if between is None:
            return None
        if criterion.op == "within_days":
            return abs(between) <= criterion.days
        if criterion.op == "before":
            return between < 0
        return between > 0
    if criterion.type == "yes_no":
        answer = True if words in _YES else False if words in _NO else None
        return None if answer is None else answer == criterion.expect
    options = {option.casefold() for option in criterion.options}
    return True if words in options else None


SCOPE_KEY_PREFIX = "scope_"
"""The key of the check `scope_check` adds: `question:scope_<shared key>`."""


def scope_check(
    hcpcs: str, rule_set: RuleSet, keys: Sequence[str], marks: Mapping[str, bool]
) -> Check:
    """GF1: the check a product gets when a client set would apply but a shared key it
    names is not known for the order. It needs a person's review: they set the missing
    value (the payer's class, the patient's address) and re-run the checks, or mark it met
    after checking the set's requirements by hand. Its id is `question:scope_<key>`, so a
    person's mark is kept like any other."""
    names = ", ".join(SHARED_LABEL.get(key, key).lower() for key in keys)
    requirement = Requirement(
        "question",
        f"{SCOPE_KEY_PREFIX}{keys[0] if keys else 'unknown'}",
        f"Which {hcpcs} rules apply is not known: the {names} is not known",
    )
    why = (
        f"The rule set {rule_set.name or rule_set.id} applies only for a known {names}."
        " Set it and re-run the checks, or confirm its requirements by hand."
    )
    mark = marks.get(requirement.id)
    return Check(
        hcpcs,
        requirement,
        False if mark is None else mark,
        rule_set.id,
        rule_set.version,
        rule_set.source,
        own=None if mark is None else False,
        result="needs_review",
        why=why,
    )


def qualify(
    items: Sequence[OrderItem],
    payer_id: str,
    facts: Facts,
    rule_sets: Sequence[RuleSet],
    marks: Mapping[str, bool] | None = None,
    order_type: str = "",
    plan_id: str = "",
    known: Mapping[str, str] | None = None,
) -> Qualification:
    """Check every requirement of every product. A requirement a person marked as met or
    not met, keyed `kind:key`, takes the person's word; Intake's own result is kept beside
    it.

    GF1: `known` holds what is known of the order for the shared scope keys (payer class,
    the patient's home state and county, the delivery type). A client set naming one of
    them applies only where it has the order's value. When such a set would apply in place
    of the chosen one but a key it names is not known, the product gets one check that
    needs a person's review (`scope_check`), never a pass. Without `known`, and for sets
    naming none of them, nothing changes.

    Each rule set's blocks are taken as they apply to the product's code (`for_code`), and
    worked out from the requirements' results (`grade`). A requirement not met under a
    block met anyway does not count against the order (`Check.counts`). A product whose
    rule sets have nothing for its code counts as having no rules.

    With an `order_type`, a rule set, block or requirement limited to other order types is
    left out (the matrix "order type x payer x HCPCS"). Without one, nothing is left out
    for its order type, as before order types."""
    marked = marks or {}
    checks: list[Check] = []
    trees: list[AppliedTree] = []
    without: list[str] = []
    found_known = known or {}
    for item in items:
        applying = rules_for(item.hcpcs, payer_id, rule_sets, order_type, plan_id, found_known)
        for rule_set, keys in unsure_for(
            item.hcpcs, payer_id, rule_sets, order_type, plan_id, found_known
        )[:1]:
            checks.append(scope_check(item.hcpcs, rule_set, keys, marked))
        used = False
        for rule_set in applying:
            root = for_code(rule_set.root, item.hcpcs, order_type)
            if root is None:
                continue
            used = True
            made: dict[str, Check] = {}
            for requirement in leaves(root):
                if requirement.id in made:
                    continue
                result, why = judge(requirement, facts)
                own = result == "pass"
                mark = marked.get(requirement.id)
                made[requirement.id] = Check(
                    item.hcpcs,
                    requirement,
                    own if mark is None else mark,
                    rule_set.id,
                    rule_set.version,
                    rule_set.source,
                    own=None if mark is None else own,
                    result=result,
                    why=why,
                )
            node = grade(root, {rid: check.outcome for rid, check in made.items()})
            stops = blocking(node)
            checks.extend(
                replace(check, counts=check.outcome == "pass" or rid in stops)
                for rid, check in made.items()
            )
            trees.append(
                AppliedTree(
                    item.hcpcs,
                    rule_set.id,
                    rule_set.version,
                    rule_set.source,
                    rule_set.name,
                    rule_set.lcd.id if rule_set.lcd else "",
                    node,
                )
            )
        if not used:
            without.append(item.hcpcs)
    return Qualification(tuple(checks), tuple(without), tuple(trees))


@dataclass(frozen=True, slots=True)
class FeeLine:
    """One HCPCS line of a payer's fee schedule."""

    payer_id: str
    """Empty for the client's default schedule."""
    hcpcs: str
    charge_cents: int
    authorization_required: bool
    begins: str = ""
    ends: str = ""
    max_units: int = 0
    price_type: str = ""
    """Rental or purchase, a code from the `price_type` list. Empty when not set."""
    allowed_cents: int | None = None
    """What the payer allows for one unit, when the schedule holds it. None: not known."""
    rental_months: int | None = None
    """For a rental line: the last rental month the client's schedule prices (billing's
    `rental_month_to`). It sets the item's rental months over the HCPCS file (P30). None:
    the schedule does not say."""


def allowed_amounts(
    items: Sequence[OrderItem], payer_id: str, on: str, lines: Sequence[FeeLine]
) -> dict[str, int]:
    """The payer's allowed amount for one unit of each item, where the schedule has it."""
    found: dict[str, int] = {}
    for item in items:
        line = fee_line(item.hcpcs, payer_id, on, lines)
        if line is not None and line.allowed_cents is not None:
            found[item.hcpcs] = line.allowed_cents
    return found


def fee_line(hcpcs: str, payer_id: str, on: str, lines: Sequence[FeeLine]) -> FeeLine | None:
    """The line in force for this product, payer and day. The payer's own line wins over
    the default schedule."""
    in_force = [
        line
        for line in lines
        if line.hcpcs == hcpcs
        and line.payer_id in ("", payer_id)
        and (not line.begins or not on or line.begins <= on)
        and (not line.ends or not on or on <= line.ends)
    ]
    in_force.sort(key=lambda line: (bool(line.payer_id), line.begins), reverse=True)
    return in_force[0] if in_force else None


def price(
    items: Sequence[OrderItem], payer_id: str, on: str, lines: Sequence[FeeLine]
) -> tuple[OrderItem, ...]:
    """Put the charge and the authorization flag on each item from the fee schedule. Rental
    or purchase comes from the fee schedule only when the item has none yet, so a person's
    choice stays."""
    priced: list[OrderItem] = []
    for item in items:
        line = fee_line(item.hcpcs, payer_id, on, lines)
        priced.append(
            replace(
                item,
                charge_cents=line.charge_cents if line else None,
                authorization_required=line.authorization_required if line else None,
                price_type=item.price_type or (line.price_type if line else ""),
            )
        )
    return tuple(priced)


AuthorizationNeed = Literal["needed", "not_needed", "confirm"]


def authorization_need(items: Sequence[OrderItem], confirm_over_dollars: int) -> AuthorizationNeed:
    """Whether to get prior authorization.

    The flag on the fee schedule decides. An item with no line, or one charged over the
    client's limit with no flag set, is shown to a person before anyone assumes "no".
    """
    if any(item.authorization_required for item in items):
        return "needed"
    for item in items:
        if item.authorization_required is None or item.charge_cents is None:
            return "confirm"
        if item.charge_cents * item.units > confirm_over_dollars * 100:
            return "confirm"
    return "not_needed"


_STRICT: dict[AuthorizationNeed, int] = {"not_needed": 0, "confirm": 1, "needed": 2}


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    """Whether to get prior authorization, and why, in plain words."""

    need: AuthorizationNeed
    why: str
    payer_said: str
    """yes, no or unknown: what the payer's eligibility answer said."""

    @property
    def disagree(self) -> bool:
        """The payer's answer and the fee schedule said different things."""
        return "stricter" in self.why


def decide_authorization(
    items: Sequence[OrderItem],
    confirm_over_dollars: int,
    payer_says: object = "unknown",
    vendor: str = "",
    vendor_phone: str = "",
) -> AuthorizationDecision:
    """The one decision on prior authorization.

    The payer's own eligibility answer comes first. When it is not known, the fee schedule
    and the client's charge guard decide (`authorization_need`). When the two disagree,
    the stricter wins: needed, then a person confirms, then not needed."""
    fee = authorization_need(items, confirm_over_dollars)
    said = payer_says if payer_says in ("yes", "no") else "unknown"
    handled = ""
    if vendor:
        handled = f" The payer names {vendor}{f' ({vendor_phone})' if vendor_phone else ''} for it."
    if said == "unknown":
        return AuthorizationDecision(fee, "", "unknown")
    payer: AuthorizationNeed = "needed" if said == "yes" else "not_needed"
    need = max(payer, fee, key=_STRICT.__getitem__)
    if said == "yes":
        why = "The payer's eligibility answer says authorization is needed."
        if fee != "needed":
            why += " The fee schedule does not say so; the stricter answer wins."
        return AuthorizationDecision(need, why + handled, said)
    if fee == "not_needed":
        why = "The payer's eligibility answer and the fee schedule both say none is needed."
    elif fee == "needed":
        why = (
            "The payer's eligibility answer says no authorization is needed, but the fee "
            "schedule says it is; the stricter answer wins."
        )
    else:
        why = (
            "The payer's eligibility answer says no authorization is needed, but an item has "
            f"no fee line or is charged over ${confirm_over_dollars}; the stricter answer wins: "
            "a person confirms."
        )
    return AuthorizationDecision(need, why + handled, said)


CoverageSource = Literal["payer", "phone"]


@dataclass(frozen=True, slots=True)
class Coverage:
    """What the payer said about one patient's coverage."""

    payer_id: str
    active: bool
    covered: bool | None
    """Whether the product is covered. None when the payer did not say."""
    in_network: bool | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    plan_name: str = ""
    reference: str = ""
    out_of_pocket_remaining_cents: int | None = None
    """What is left of the patient's out-of-pocket limit. None when not known."""
    source: CoverageSource = "payer"
    """`payer` when the payer's system answered, `phone` when a person called the payer."""
    raw: str = ""
    """The payer's whole answer as it came. Patient data: it is stored sealed."""
    recorded_by: UUID | None = None
    """For a phone verification: the person who recorded it."""
    recorded_at: datetime | None = None
    spoke_to: str = ""
    """For a phone verification: who at the payer gave the answer."""
    call_reference: str = ""
    call_date: str = ""
    """ISO date of the call."""
    result_id: UUID | None = field(default=None, compare=False)
    """The eligibility result `coverage` keeps this as, once it is kept. Not part of what
    the payer said, so two answers alike are the same coverage whatever their ids."""
    check_id: UUID | None = field(default=None, compare=False)
    """The eligibility check in `coverage` the answer came from, when one did: its verdict
    is shown on the case and linked to."""


def coverage_problem(coverage: Coverage) -> str:
    """Why this coverage needs a person. Empty when it is good to go."""
    if not coverage.active:
        return "the coverage is not active"
    if coverage.covered is False:
        return "the product is not covered"
    if coverage.covered is None:
        return "the payer did not say whether the product is covered"
    return ""


EstimateBasis = Literal["allowed", "billed"]
BASIS_LABEL: dict[str, str] = {
    "allowed": "Based on the amount the payer allows.",
    "billed": "Based on the billed charge: the amount the payer allows is not known, so "
    "the real share may be lower.",
}


@dataclass(frozen=True, slots=True)
class PatientEstimate:
    """What the patient is estimated to owe, and what it was worked out from."""

    patient_cents: int
    insurance_cents: int
    total_cents: int
    lines: tuple[tuple[str, int], ...]
    """Each item and its amount, on the basis used."""
    basis: EstimateBasis
    basis_label: str
    capped: bool
    """The share was cut to what is left of the out-of-pocket limit."""


def patient_estimate(
    items: Sequence[OrderItem],
    coverage: Coverage,
    allowed: Mapping[str, int] | None = None,
) -> PatientEstimate | None:
    """The one estimate of what the patient owes. It uses the payer's allowed amount when it
    is known for every item, otherwise the billed charge, and says which. None when the fee
    schedule and the payer do not give enough: a person works it out. The share is never
    more than what is left of the out-of-pocket limit, when that is known."""
    if any(item.charge_cents is None for item in items):
        return None
    if coverage.coinsurance_percent is None and coverage.copay_cents is None:
        return None
    known = allowed or {}
    basis: EstimateBasis = (
        "allowed" if items and all(item.hcpcs in known for item in items) else "billed"
    )

    def unit(item: OrderItem) -> int:
        return known[item.hcpcs] if basis == "allowed" else item.charge_cents or 0

    lines = tuple(
        (f"{item.hcpcs}{f' x {item.units}' if item.units > 1 else ''}", unit(item) * item.units)
        for item in items
    )
    total = sum(cents for _label, cents in lines)
    deductible = min(coverage.deductible_remaining_cents or 0, total)
    share = deductible + round((total - deductible) * (coverage.coinsurance_percent or 0) / 100)
    owed = min(total, share + (coverage.copay_cents or 0))
    left = coverage.out_of_pocket_remaining_cents
    if left is not None:
        owed = min(owed, left)
    return PatientEstimate(
        patient_cents=owed,
        insurance_cents=max(total - owed, 0),
        total_cents=total,
        lines=lines,
        basis=basis,
        basis_label=BASIS_LABEL[basis],
        capped=left is not None and owed == left and owed < total,
    )


def patient_share_cents(
    items: Sequence[OrderItem], coverage: Coverage, allowed: Mapping[str, int] | None = None
) -> int | None:
    """What the patient owes at setup: `patient_estimate`'s amount. None means a person
    works it out."""
    found = patient_estimate(items, coverage, allowed)
    return found.patient_cents if found else None


def _dollars(value: str, what: str) -> int | None:
    text = value.strip().replace("$", "").replace(",", "")
    if not text:
        return None
    try:
        amount = float(text)
    except ValueError:
        raise ValidationError(f"{what} is not an amount") from None
    if amount < 0:
        raise ValidationError(f"{what} cannot be negative")
    return round(amount * 100)


def phone_coverage(
    values: Mapping[str, str],
    *,
    payer_id: str,
    plan_name: str,
    by: UUID,
    at: datetime,
) -> Coverage:
    """The coverage a person confirmed by calling the payer. Who they spoke to, the call's
    reference, its date and whether the coverage is active are needed; the amounts are not.
    """
    spoke_to = " ".join(values.get("spoke_to", "").split())[:120]
    reference = " ".join(values.get("reference", "").split())[:80]
    day = normalise("date", values.get("date", ""))
    active = values.get("active", "").strip().casefold()
    if not spoke_to:
        raise ValidationError("say who you spoke to at the payer")
    if not reference:
        raise ValidationError("give the call's reference number")
    if not day:
        raise ValidationError("give the date of the call, for example 11/23/2026")
    if day > at.date().isoformat():
        raise ValidationError("the date of the call cannot be in the future")
    if active not in ("yes", "no"):
        raise ValidationError("say whether the coverage is active")
    coinsurance: float | None = None
    percent = values.get("coinsurance", "").strip().rstrip("%")
    if percent:
        try:
            coinsurance = round(float(percent), 2)
        except ValueError:
            raise ValidationError("the coinsurance is not a number") from None
        if not 0 <= coinsurance <= 100:
            raise ValidationError("the coinsurance must be between 0 and 100")
    return Coverage(
        payer_id=payer_id,
        active=active == "yes",
        covered=True if active == "yes" else None,
        coinsurance_percent=coinsurance,
        deductible_remaining_cents=_dollars(values.get("deductible", ""), "the deductible left"),
        out_of_pocket_remaining_cents=_dollars(
            values.get("out_of_pocket", ""), "the out-of-pocket left"
        ),
        plan_name=plan_name,
        reference=reference,
        source="phone",
        recorded_by=by,
        recorded_at=at,
        spoke_to=spoke_to,
        call_reference=reference,
        call_date=day,
    )


@dataclass(frozen=True, slots=True)
class Branch:
    """Who is paid for an order: the billing provider on the claim."""

    name: str = ""
    npi: str = ""
    tax_id: str = ""


def claim_gaps(
    order: Order,
    *,
    has_name_and_dob: bool,
    has_address: bool,
    has_member_id: bool,
    branch: Branch,
) -> tuple[str, ...]:
    """What a claim would still be missing. An order with any of these is not finished."""
    gaps: list[str] = []
    if not has_name_and_dob:
        gaps.append("patient name and date of birth")
    if not has_address:
        gaps.append("patient address")
    if not order.payer_id or not has_member_id:
        gaps.append("insurance payer and member ID")
    if not order.physician_npi:
        gaps.append("ordering doctor's NPI")
    if not order.items:
        gaps.append("at least one HCPCS code")
    for item in order.items:
        if not item.diagnoses:
            gaps.append(f"a diagnosis for {item.hcpcs}")
        if item.charge_cents is None:
            gaps.append(f"a charge for {item.hcpcs}")
    if not branch.npi or not branch.tax_id:
        gaps.append("the billing provider's NPI and tax ID")
    return tuple(gaps)

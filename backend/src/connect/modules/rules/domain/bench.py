"""GF4, the rule test bench: try any rule set version on test cases before it goes live.

A bench case is a set of structured facts about one order (its scope values, item codes,
field values, document kinds and readings), from a golden case a client or staff keep, a
policy golden case of the knowledge module, or a past order read as it is now. For each
case and each rule set tried, the bench says what the rule would say three times:

- **alone**: the version on its own, as if it were the only one (not applicable, and why,
  when its scope does not fit the case);
- **before**: what the versions live today say;
- **after**: what they would say once this version goes live (the draft approved from
  today, replacing the version of its scope).

`changed` compares before and after. Which scope keys of the version matched the case, which
the case does not know and which have another value are listed. Each judgement names the
versions it used.

How a kind's rules are judged belongs to its owner. `rules` judges its custom checks itself
(`custom.judge`); every other kind is judged by a `KindJudge` the host registers from the
owner's own domain (Intake's qualification and process, the knowledge module's policy
checks). A kind with none is judged by which version applies (`ResolveJudge`): it shapes how
its module works rather than passing or failing an order, so its result is "applies".

Pure: nothing here reads or writes anything. A fact that is not known is never a pass.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, Protocol, get_args
from uuid import UUID

from connect.modules.rules.domain.custom import CUSTOM_CHECK, block_fields, blocks_of
from connect.modules.rules.domain.custom import OWNER as RULES_OWNER
from connect.modules.rules.domain.custom import judge as judge_custom
from connect.modules.rules.domain.effective import OrderScope, fit_kind
from connect.modules.rules.domain.results import result_of
from connect.modules.rules.domain.rules import (
    RuleKind,
    RuleSet,
    clean_lookup,
    current_versions,
)
from connect.modules.rules.domain.runs import affected
from connect.modules.rules.domain.scope_keys import (
    DELIVERY_TYPE,
    PATIENT_COUNTY,
    PATIENT_STATE,
    PAYER_CLASS,
    SHARED_SCOPE_KEYS,
    normal_shared,
    shared_fit,
)

Outcome = Literal["pass", "fail", "review", "not_applicable", "applies", "not_run"]
"""The shared result vocabulary (`results.py`), and `applies` for a kind that shapes how its
module works rather than passing or failing a case."""
OUTCOMES: tuple[Outcome, ...] = get_args(Outcome)
OUTCOME_LABEL: dict[str, str] = {
    "pass": "Pass",
    "fail": "Fail",
    "review": "Needs review",
    "not_applicable": "Not applicable",
    "applies": "Applies",
    "not_run": "Not run",
}

Source = Literal["golden", "knowledge", "order"]
"""Where a case came from: the bench's own golden cases, the knowledge module's policy
golden cases, or a past order of the organization read now."""
SOURCES: tuple[Source, ...] = get_args(Source)

FactValue = str | int | float | bool | date | tuple[str, ...] | None

ITEM_KEYS: tuple[str, ...] = ("item_code", "code", "hcpcs")
"""The scope keys an item code is looked up by, as `effective.lookups` names them."""

MAX_TARGETS = 10
MAX_ORDERS = 200
DEFAULT_ORDERS = 50
MAX_CASES = 500


def kind_key(owner: str, kind: str) -> str:
    return f"{owner}/{kind}"


@dataclass(frozen=True, slots=True)
class Reading:
    """A value as Intake read it, for a qualification requirement."""

    text: str
    confidence: str = "high"
    """high, medium, low or confirmed."""
    documents: tuple[str, ...] = ()
    """The kinds of the documents it was read on."""


@dataclass(frozen=True, slots=True)
class CaseFacts:
    """What is known of one order, as every judge reads it."""

    scope: Mapping[str, str] = field(default_factory=dict[str, str])
    """Lookup values by scope key: payer, plan, order type, contract, branch, the shared
    keys (payer class, the patient's home state and county, the delivery type) and any
    other key a kind names (a jurisdiction, a questionnaire)."""
    items: tuple[str, ...] = ()
    """The order's item codes."""
    values: Mapping[str, FactValue] = field(default_factory=dict[str, FactValue])
    """Named facts: a custom check's fields (`order.order_date`), a policy check's facts
    (`ahi`) and a process's facts (`payer.class`)."""
    documents: tuple[str, ...] = ()
    """The kinds of the documents on file."""
    read: tuple[str, ...] = ()
    """The fields Intake read and accepted (`signed_date`, `finding:<key>`)."""
    readings: Mapping[str, Reading] = field(default_factory=dict[str, Reading])

    def known(self) -> dict[str, str]:
        """The shared scope keys with a known value."""
        found = {key: normal_shared(key, self.scope.get(key, "")) for key in SHARED_SCOPE_KEYS}
        return {key: value for key, value in found.items() if value}

    def lookups(self) -> list[dict[str, str]]:
        """One lookup per item code (or one with no code), as an order's rules are looked
        up (`effective.lookups`)."""
        base = {key: value for key, value in self.scope.items() if value}
        base |= self.known()
        if not self.items:
            return [base]
        return [base | {key: code for key in ITEM_KEYS} for code in self.items]

    def order_scope(self) -> OrderScope:
        """The case as an order's scope, for the custom checks' fit."""
        known = self.known()
        return OrderScope(
            order_id="",
            order_type=self.scope.get("order_type", ""),
            payer_id=self.scope.get("payer_id", ""),
            hcpcs=tuple(code.upper() for code in self.items),
            self_pay=not self.scope.get("payer_id"),
            status="",
            plan_id=self.scope.get("plan_id", ""),
            contract_id=self.scope.get("contract_id", ""),
            branch_id=self.scope.get("branch_id", ""),
            payer_class=known.get(PAYER_CLASS, ""),
            patient_state=known.get(PATIENT_STATE, ""),
            patient_county=known.get(PATIENT_COUNTY, ""),
            delivery_type=known.get(DELIVERY_TYPE, ""),
        )

    def check_values(self) -> dict[str, Any]:
        """The values a custom check reads, with the lists its counts read."""
        found: dict[str, Any] = {
            key: value for key, value in self.values.items() if value is not None
        }
        found.setdefault("order.items", tuple(self.items))
        found.setdefault("documents", tuple(self.documents))
        return found


@dataclass(frozen=True, slots=True)
class BenchCase:
    ref: str
    """The golden case's id, or the order's id."""
    source: Source
    label: str
    facts: CaseFacts
    expected: Mapping[str, Outcome] = field(default_factory=dict[str, Outcome])
    """By kind (`owner/kind`), the result a person expects once the rule is live. `*` for
    every kind."""
    kinds: tuple[str, ...] = ()
    """The kinds (`owner/kind`) the case is for. Empty: every kind."""
    order_id: UUID | None = None

    def for_kind(self, key: str) -> bool:
        return not self.kinds or key in self.kinds

    def expects(self, key: str) -> Outcome | None:
        return self.expected.get(key) or self.expected.get("*")


@dataclass(frozen=True, slots=True)
class UsedSet:
    """A version a judgement used."""

    id: str
    owner: str
    kind: str
    version: int
    state: str
    scope: Mapping[str, str]


def used(rule_set: RuleSet) -> UsedSet:
    return UsedSet(
        id=str(rule_set.id),
        owner=rule_set.owner,
        kind=rule_set.kind,
        version=rule_set.version,
        state=rule_set.state,
        scope=dict(rule_set.scope),
    )


@dataclass(frozen=True, slots=True)
class Judgement:
    outcome: Outcome
    why: str
    evidence: tuple[str, ...] = ()
    used: tuple[UsedSet, ...] = ()
    own: str = ""
    """The engine's own word (`needs_review`, `review`, `failed`), when it has one."""
    digest: str = ""
    """What decides the result beyond its outcome (the rules of a kind that only applies,
    the requirements not met): before and after differ when the outcome or this does. The
    wording of the evidence and the version numbers do not count: a new version saying the
    same thing changes nothing."""

    def signature(self) -> tuple[str, str]:
        return self.outcome, self.digest


@dataclass(frozen=True, slots=True)
class Needs:
    """The facts a kind's rules read: what a golden case made from an order keeps."""

    scope: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    documents: bool = False
    read: tuple[str, ...] = ()


class KindJudge(Protocol):
    """How an owner judges its kind's rules on a case. Pure: the sets and the case are
    given."""

    label: str
    """What judges it, in a few words (`Intake qualification`)."""

    def family(self, kind: RuleKind) -> tuple[tuple[str, str], ...]:
        """The kinds whose versions in force the judgement reads (`intake`'s base and
        client qualification rules together)."""
        ...

    def judge(
        self,
        kind: RuleKind,
        target: RuleSet,
        case: BenchCase,
        sets: Sequence[RuleSet],
        day: date,
        *,
        alone: bool,
    ) -> Judgement: ...

    def needs(self, kind: RuleKind, target: RuleSet) -> Needs: ...


# ---- which versions are live -----------------------------------------------------------


def as_live(rule_set: RuleSet, day: date) -> RuleSet:
    """The version as if approved today, with no last day: what going live means."""
    return replace(rule_set, state="approved", effective_from=day, effective_to=None)


def in_force(sets: Sequence[RuleSet], day: date) -> list[RuleSet]:
    """Each kind's and scope's version in force on the day."""
    by_kind: dict[tuple[str, str], list[RuleSet]] = {}
    for rule_set in sets:
        by_kind.setdefault((rule_set.owner, rule_set.kind), []).append(rule_set)
    found: list[RuleSet] = []
    for group in by_kind.values():
        found.extend(current_versions(group, day).values())
    return sorted(found, key=lambda s: (s.owner, s.kind, s.scope_key, s.version))


def chosen_sets(
    kind: RuleKind, sets: Sequence[RuleSet], case: BenchCase, day: date
) -> list[RuleSet]:
    """The most specific version of the kind that fits each of the case's lookups, each
    once (`effective.fit_kind`, as the Check Studio's simulation finds them)."""
    by_id = {str(s.id): s for s in sets}
    found: dict[str, RuleSet] = {}
    for lookup in case.facts.lookups():
        applies = fit_kind(kind, sets, lookup, day)
        if applies.chosen is not None and applies.chosen.id in by_id:
            found[applies.chosen.id] = by_id[applies.chosen.id]
    return list(found.values())


@dataclass(frozen=True, slots=True)
class Fit:
    """How a version's scope meets the case: each key it names matched, not known for the
    case, or with another value."""

    matched: Mapping[str, str] = field(default_factory=dict[str, str])
    unknown: tuple[str, ...] = ()
    differs: Mapping[str, str] = field(default_factory=dict[str, str])
    """By key, the version's value and the case's: "medicare, the case has medicaid"."""

    @property
    def fits(self) -> bool:
        return not self.unknown and not self.differs


def explain_fit(kind: RuleKind, scope: Mapping[str, str], case: CaseFacts) -> Fit:
    """Which of the version's scope keys the case matches, does not know, or has another
    value for. An item code key matches when the case has that code."""
    lookup = clean_lookup(kind, {**case.scope, **case.known()})
    codes = {code.upper() for code in case.items}
    matched: dict[str, str] = {}
    unknown: list[str] = []
    differs: dict[str, str] = {}
    for key, wanted in scope.items():
        if key == "check":
            # A custom check's own key names the check, not where it applies.
            continue
        if key in ITEM_KEYS:
            if not codes:
                unknown.append(key)
            elif wanted.upper() in codes:
                matched[key] = wanted
            else:
                differs[key] = f"{wanted}, the case has {', '.join(sorted(codes))}"
            continue
        have = lookup.get(key, "")
        if key in SHARED_SCOPE_KEYS:
            want = normal_shared(key, wanted)
        else:
            want = clean_lookup(kind, {key: wanted}).get(key, wanted)
        if not have:
            unknown.append(key)
        elif have == want:
            matched[key] = wanted
        else:
            differs[key] = f"{wanted}, the case has {have}"
    return Fit(matched, tuple(unknown), differs)


def fit_words(fit: Fit) -> str:
    parts: list[str] = []
    if fit.differs:
        parts.append(
            "its scope does not fit: " + "; ".join(f"{k} is {v}" for k, v in fit.differs.items())
        )
    if fit.unknown:
        parts.append("not known for the case: " + ", ".join(fit.unknown))
    return "; ".join(parts) or "its scope fits the case"


def digest_of(body: Mapping[str, Any]) -> str:
    """A short digest of a body, the same for the same rules whatever the key order."""
    text = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def body_words(body: Mapping[str, Any], limit: int = 240) -> str:
    text = json.dumps(body, sort_keys=True, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def scope_words(scope: Mapping[str, str]) -> str:
    return ", ".join(f"{k} {v}" for k, v in scope.items()) or "every case"


# ---- the judges rules holds itself -----------------------------------------------------


class ResolveJudge:
    """A kind with no judge of its own: which version applies to the case. It shapes how
    its module works (a questionnaire, a claim route, a payer's paperwork) rather than
    passing or failing an order, so the result is `applies`, with what the version says."""

    label = "Which version applies"

    def family(self, kind: RuleKind) -> tuple[tuple[str, str], ...]:
        return ((kind.owner, kind.key),)

    def judge(
        self,
        kind: RuleKind,
        target: RuleSet,
        case: BenchCase,
        sets: Sequence[RuleSet],
        day: date,
        *,
        alone: bool,
    ) -> Judgement:
        found = chosen_sets(kind, sets, case, day)
        if not found:
            if alone:
                why = fit_words(explain_fit(kind, target.scope, case.facts))
                return Judgement("not_applicable", f"This version does not apply: {why}.")
            return Judgement(
                "not_applicable",
                f"No {kind.label.lower()} applies to this case: its module's own default applies.",
                digest="default",
            )
        found.sort(key=lambda s: (s.scope_key, s.version))
        return Judgement(
            "applies",
            f"{kind.label} applies. It sets how its module works; it does not pass or fail a case.",
            evidence=tuple(f"For {scope_words(s.scope)}: {body_words(s.body)}" for s in found),
            used=tuple(used(s) for s in found),
            digest=",".join(digest_of(s.body) for s in found),
        )

    def needs(self, kind: RuleKind, target: RuleSet) -> Needs:
        return Needs(scope=tuple(target.scope))


class CustomJudge:
    """A custom check (`rules.custom_check`) judged as the order checks judge it: the most
    specific version of the same check whose scope fits the case (`runs.affected`, and the
    shared keys: a key not known fits, and the check then needs review), by `custom.judge`."""

    label = "Custom check engine"

    def family(self, kind: RuleKind) -> tuple[tuple[str, str], ...]:
        return ((kind.owner, kind.key),)

    def judge(
        self,
        kind: RuleKind,
        target: RuleSet,
        case: BenchCase,
        sets: Sequence[RuleSet],
        day: date,
        *,
        alone: bool,
    ) -> Judgement:
        del day
        key = target.scope.get("check", "")
        scope = case.facts.order_scope()
        fitting = [
            s
            for s in sets
            if s.scope.get("check", "") == key
            and affected(s.scope, scope)
            and shared_fit(s.scope, scope.shared()) != "no"
        ]
        if not fitting:
            if alone:
                why = fit_words(explain_fit(kind, target.scope, case.facts))
                return Judgement("not_applicable", f"This check does not apply: {why}.")
            return Judgement("not_applicable", "No version of this check applies to the case.")
        chosen = max(fitting, key=lambda s: (len(s.scope), s.version))
        result = judge_custom(chosen.scope, chosen.body, scope.shared(), case.facts.check_values())
        return Judgement(
            result_of("custom", result.outcome),
            result.detail or result.label,
            evidence=(
                f"{result.label} ({result.severity}): {result.detail}",
                *(f"reads {name}" for name in result.fields),
            ),
            used=(used(chosen),),
            own=result.outcome,
        )

    def needs(self, kind: RuleKind, target: RuleSet) -> Needs:
        names: list[str] = []
        for block in blocks_of(target.body):
            names.extend(block_fields(block))
        scope = tuple(key for key in target.scope if key != "check")
        return Needs(scope=scope, values=tuple(dict.fromkeys(names)))


CUSTOM_JUDGE = CustomJudge()
RESOLVE_JUDGE = ResolveJudge()
BUILT_IN_JUDGES: dict[tuple[str, str], KindJudge] = {(RULES_OWNER, CUSTOM_CHECK): CUSTOM_JUDGE}


# ---- a run ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TargetPin:
    """A version tried, pinned: its id, number and a digest of its rules."""

    id: str
    owner: str
    kind: str
    label: str
    version: int
    state: str
    name: str
    scope: Mapping[str, str]
    digest: str
    judged_by: str


def pin(rule_set: RuleSet, kind: RuleKind, judge: KindJudge) -> TargetPin:
    return TargetPin(
        id=str(rule_set.id),
        owner=rule_set.owner,
        kind=rule_set.kind,
        label=kind.label,
        version=rule_set.version,
        state=rule_set.state,
        name=rule_set.name,
        scope=dict(rule_set.scope),
        digest=digest_of(rule_set.body),
        judged_by=judge.label,
    )


@dataclass(frozen=True, slots=True)
class BenchRow:
    case_ref: str
    source: Source
    label: str
    target_id: str
    owner: str
    kind: str
    version: int
    alone: Judgement
    before: Judgement
    after: Judgement
    fit: Fit
    expected: Outcome | None = None
    order_id: str = ""

    @property
    def changed(self) -> bool:
        """What the live rules say would change once this version goes live."""
        return self.before.signature() != self.after.signature()

    @property
    def expected_met(self) -> bool | None:
        return None if self.expected is None else self.after.outcome == self.expected


@dataclass(frozen=True, slots=True)
class Totals:
    cases: int = 0
    rows: int = 0
    changed: int = 0
    after: Mapping[str, int] = field(default_factory=dict[str, int])
    """How many rows give each result once live."""
    expected_met: int = 0
    expected_missed: int = 0


def totals_of(cases: int, rows: Sequence[BenchRow]) -> Totals:
    after: dict[str, int] = {}
    for row in rows:
        after[row.after.outcome] = after.get(row.after.outcome, 0) + 1
    return Totals(
        cases=cases,
        rows=len(rows),
        changed=sum(1 for r in rows if r.changed),
        after=after,
        expected_met=sum(1 for r in rows if r.expected_met is True),
        expected_missed=sum(1 for r in rows if r.expected_met is False),
    )


@dataclass(frozen=True, slots=True)
class Sources:
    golden: bool = True
    orders: int = 0
    """How many past orders, newest first. 0: none."""
    statuses: tuple[str, ...] = ()
    """The order statuses read. Empty: every status."""
    order_ids: tuple[str, ...] = ()
    case_ids: tuple[str, ...] = ()
    """Only these golden cases. Empty: every active one."""


@dataclass(frozen=True, slots=True)
class BenchRun:
    id: UUID
    tenant_id: UUID
    at: datetime
    targets: tuple[TargetPin, ...]
    sources: Sources
    rows: tuple[BenchRow, ...]
    totals: Totals
    notes: tuple[str, ...] = ()
    by_user: UUID | None = None
    note: str = ""
    saved: bool = False


_QUOTED = re.compile(r"\"[^\"]*\"")


def scrubbed(text: str) -> str:
    """Words read from a past order's pages, left out of what the bench shows and keeps."""
    return _QUOTED.sub('"…"', text)


def scrub_judgement(judgement: Judgement) -> Judgement:
    return replace(
        judgement,
        why=scrubbed(judgement.why),
        evidence=tuple(scrubbed(line) for line in judgement.evidence),
    )


def outcome_of(value: object) -> Outcome | None:
    for outcome in OUTCOMES:
        if outcome == value:
            return outcome
    return None

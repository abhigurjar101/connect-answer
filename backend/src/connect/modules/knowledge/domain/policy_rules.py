"""Policy checks proposed from a policy: requirements with exact quoted passages, the kind of
rule set they become, their evaluation over structured facts, golden cases and the
regression run.

The assistant reads an approved policy (a published library item) or an organization's
approved source and proposes requirements. Each one quotes the passage it comes from word
for word; a requirement whose quote is not in the text is dropped and listed, never kept.
Before the proposal goes to `rules` as a draft, it is run over the organization's golden
cases (facts with the verdict a person expects), and only a run where every case gives the
expected verdict may be submitted. A person then approves the draft in `rules`, by
`rules.approve`. Nothing is activated by the assistant.

Evaluation follows the safety rules: PASS, FAIL or REVIEW; a fact that is not known is
never a pass.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

OWNER = "knowledge"
POLICY_CHECKS = "policy_checks"
POLICY_SCOPE: tuple[str, ...] = ("payer_id", "hcpcs", "jurisdiction")
ASSISTANT = "knowledge"
"""The AI employee key a proposal is drafted under in `rules`."""

Operator = Literal[
    "present", "absent", "yes", "no", "equals", "not_equals", "one_of", "at_least", "at_most"
]
OPERATORS: tuple[Operator, ...] = (
    "present",
    "absent",
    "yes",
    "no",
    "equals",
    "not_equals",
    "one_of",
    "at_least",
    "at_most",
)
OPERATOR_LABELS: dict[str, str] = {
    "present": "is on file",
    "absent": "is not on file",
    "yes": "is yes",
    "no": "is no",
    "equals": "equals",
    "not_equals": "does not equal",
    "one_of": "is one of",
    "at_least": "is at least",
    "at_most": "is at most",
}
Severity = Literal["block", "review"]
Verdict = Literal["pass", "fail", "review"]
Outcome = Literal["pass", "fail", "unknown"]
VERDICTS: tuple[Verdict, ...] = ("pass", "fail", "review")

MAX_REQUIREMENTS = 60
MAX_QUOTE = 2000
MAX_LABEL = 300
MAX_FACTS = 100

_FACT = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")


@dataclass(frozen=True, slots=True)
class Requirement:
    key: str
    label: str
    fact: str
    """The structured fact it reads, such as `ahi` or `face_to_face_within_6_months`."""
    operator: Operator
    quote: str
    """The policy's own words this requirement comes from, exactly as written."""
    value: str | float | tuple[str, ...] | None = None
    severity: Severity = "block"


@dataclass(frozen=True, slots=True)
class PolicyOrigin:
    kind: Literal["library", "organization"]
    ref: str
    """`release_id:item_key` for the library, the source's id for the organization's own."""
    title: str
    version: str


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def normalized(text: str) -> str:
    """Whitespace folded, and typographic quotes and dashes made plain, so a quote copied
    from a PDF still matches. Letters and their case are kept: the quote is exact."""
    plain = (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u00a0", " ")
    )
    return " ".join(plain.split())


def quote_found(source_text: str, quote: str) -> bool:
    wanted = normalized(quote)
    return len(wanted) >= 8 and wanted in normalized(source_text)


def requirement_of(raw: Mapping[str, Any], index: int = 0) -> Requirement:
    """One requirement from plain values (a body, a model's answer, a person's edit)."""
    fact = str(raw.get("fact", "")).strip().lower().replace(" ", "_")
    if not _FACT.match(fact):
        raise ValidationError(f"requirement {index + 1}: name the fact it reads in snake_case")
    operator = str(raw.get("operator", "")).strip()
    if operator not in OPERATORS:
        raise ValidationError(f"requirement {index + 1}: that is not a known comparison")
    label = " ".join(str(raw.get("label", "")).split())[:MAX_LABEL]
    if not label:
        raise ValidationError(f"requirement {index + 1}: say what it requires")
    quote = " ".join(str(raw.get("quote", "")).split())
    if not quote:
        raise ValidationError(f"requirement {index + 1}: quote the policy's own words")
    if len(quote) > MAX_QUOTE:
        raise ValidationError(f"requirement {index + 1}: the quote is too long")
    key = str(raw.get("key", "")).strip().lower() or f"r{index + 1}"
    if not _KEY.match(key):
        raise ValidationError(f"requirement {index + 1}: its key is not valid")
    severity = str(raw.get("severity", "block")).strip() or "block"
    if severity not in ("block", "review"):
        raise ValidationError(f"requirement {index + 1}: severity is block or review")
    raw_value = raw.get("value")
    value: str | float | tuple[str, ...] | None
    if operator in ("present", "absent", "yes", "no"):
        value = None
    elif operator in ("at_least", "at_most"):
        value = _number(raw_value)
        if value is None:
            raise ValidationError(f"requirement {index + 1}: give the number to compare with")
    elif operator == "one_of":
        items = (
            raw_value if isinstance(raw_value, list | tuple) else str(raw_value or "").split(",")
        )
        value = tuple(str(v).strip() for v in items if str(v).strip())
        if not value:
            raise ValidationError(f"requirement {index + 1}: list the values allowed")
    else:
        if raw_value is None or str(raw_value).strip() == "":
            raise ValidationError(f"requirement {index + 1}: give the value to compare with")
        value = str(raw_value).strip()[:200]
    return Requirement(
        key=key,
        label=label,
        fact=fact,
        operator=operator,  # type: ignore[arg-type]
        quote=quote,
        value=value,
        severity=severity,  # type: ignore[arg-type]
    )


def requirements_of(raw: object) -> tuple[Requirement, ...]:
    if not isinstance(raw, list | tuple):
        raise ValidationError("the requirements are a list")
    entries: list[object] = list(raw)
    if not entries:
        raise ValidationError("a policy check set needs at least one requirement")
    if len(entries) > MAX_REQUIREMENTS:
        raise ValidationError(f"at most {MAX_REQUIREMENTS} requirements")
    found: list[Requirement] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise ValidationError(f"requirement {index + 1} is not an object")
        found.append(requirement_of(entry, index))  # pyright: ignore[reportUnknownArgumentType]
    keys = [r.key for r in found]
    if len(set(keys)) != len(keys):
        raise ValidationError("two requirements have the same key")
    return tuple(found)


def requirement_body(item: Requirement) -> dict[str, Any]:
    value: Any = list(item.value) if isinstance(item.value, tuple) else item.value
    return {
        "key": item.key,
        "label": item.label,
        "fact": item.fact,
        "operator": item.operator,
        "value": value,
        "quote": item.quote,
        "severity": item.severity,
    }


def policy_body(origin: PolicyOrigin, requirements: Sequence[Requirement]) -> dict[str, Any]:
    return {
        "source": {
            "kind": origin.kind,
            "ref": origin.ref,
            "title": origin.title,
            "version": origin.version,
        },
        "requirements": [requirement_body(r) for r in requirements],
    }


def clean_policy_checks(body: Mapping[str, Any]) -> dict[str, Any]:
    """The validator `rules` runs on a body of the kind `policy_checks`."""
    source = body.get("source")
    if not isinstance(source, Mapping):
        raise ValidationError("name the policy the checks come from")
    kind = str(source.get("kind", ""))  # pyright: ignore[reportUnknownArgumentType]
    if kind not in ("library", "organization"):
        raise ValidationError("the policy is from the library or the organization's own")
    origin = PolicyOrigin(
        kind=kind,  # type: ignore[arg-type]
        ref=str(source.get("ref", ""))[:300],  # pyright: ignore[reportUnknownArgumentType]
        title=" ".join(str(source.get("title", "")).split())[:300],  # pyright: ignore[reportUnknownArgumentType]
        version=str(source.get("version", ""))[:100],  # pyright: ignore[reportUnknownArgumentType]
    )
    if not origin.ref or not origin.title:
        raise ValidationError("name the policy the checks come from")
    return policy_body(origin, requirements_of(body.get("requirements")))


POLICY_CHECKS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["source", "requirements"],
    "properties": {
        "source": {
            "type": "object",
            "properties": {
                "kind": {"enum": ["library", "organization"]},
                "ref": {"type": "string"},
                "title": {"type": "string"},
                "version": {"type": "string"},
            },
        },
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["key", "label", "fact", "operator", "quote"],
                "properties": {
                    "key": {"type": "string"},
                    "label": {"type": "string"},
                    "fact": {"type": "string"},
                    "operator": {"enum": list(OPERATORS)},
                    "value": {},
                    "quote": {"type": "string"},
                    "severity": {"enum": ["block", "review"]},
                },
            },
        },
    },
}


# ---- evaluation ------------------------------------------------------------------------


def _truthy(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("yes", "y", "true", "1"):
            return True
        if text in ("no", "n", "false", "0"):
            return False
    if isinstance(value, int | float):
        return bool(value)
    return None


def _known(value: object) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


def outcome(requirement: Requirement, facts: Mapping[str, object]) -> Outcome:
    """One requirement over the facts. A fact that is missing or cannot be compared is
    unknown, never a pass."""
    has = requirement.fact in facts and _known(facts[requirement.fact])
    value = facts.get(requirement.fact)
    match requirement.operator:
        case "present":
            if requirement.fact not in facts:
                return "unknown"
            return "pass" if has else "fail"
        case "absent":
            if requirement.fact not in facts:
                return "unknown"
            return "fail" if has else "pass"
        case "yes" | "no":
            flag = _truthy(value) if has else None
            if flag is None:
                return "unknown"
            return "pass" if flag == (requirement.operator == "yes") else "fail"
        case "at_least" | "at_most":
            number = _number(value) if has else None
            limit = requirement.value
            if number is None or not isinstance(limit, float):
                return "unknown"
            ok = number >= limit if requirement.operator == "at_least" else number <= limit
            return "pass" if ok else "fail"
        case "equals" | "not_equals":
            if not has:
                return "unknown"
            same = str(value).strip().lower() == str(requirement.value).strip().lower()
            return "pass" if same == (requirement.operator == "equals") else "fail"
        case "one_of":
            if not has or not isinstance(requirement.value, tuple):
                return "unknown"
            allowed = {v.lower() for v in requirement.value}
            return "pass" if str(value).strip().lower() in allowed else "fail"


@dataclass(frozen=True, slots=True)
class Evaluation:
    verdict: Verdict
    outcomes: tuple[tuple[str, Outcome], ...]


def evaluate(requirements: Sequence[Requirement], facts: Mapping[str, object]) -> Evaluation:
    """FAIL when a blocking requirement fails; REVIEW when one is unknown or a review
    requirement fails; PASS only when every requirement passes."""
    found: tuple[tuple[str, Outcome], ...] = tuple((r.key, outcome(r, facts)) for r in requirements)
    by_key = {r.key: r for r in requirements}
    if any(o == "fail" and by_key[k].severity == "block" for k, o in found):
        return Evaluation("fail", found)
    if any(o != "pass" for _, o in found):
        return Evaluation("review", found)
    return Evaluation("pass", found)


# ---- golden cases and regression -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GoldenCase:
    """Facts and the verdict a person expects. Synthetic or de-identified: facts only, no
    names, dates of birth or member ids."""

    id: UUID
    tenant_id: UUID
    name: str
    facts: Mapping[str, object]
    expected: Verdict
    created_at: datetime
    created_by: UUID
    hcpcs: str = ""
    payer: str = ""
    active: bool = True
    note: str = ""


def clean_facts(raw: object) -> dict[str, object]:
    if not isinstance(raw, Mapping):
        raise ValidationError("the facts are an object of names and values")
    entries: dict[object, object] = dict(raw)  # pyright: ignore[reportUnknownArgumentType]
    if len(entries) > MAX_FACTS:
        raise ValidationError(f"at most {MAX_FACTS} facts")
    found: dict[str, object] = {}
    for name, value in entries.items():
        key = str(name).strip().lower()
        if not _FACT.match(key):
            raise ValidationError(f"'{name}' is not a fact name (snake_case)")
        if value is not None and not isinstance(value, str | int | float | bool):
            raise ValidationError(f"the fact '{key}' must be text, a number, yes/no or empty")
        found[key] = value[:200] if isinstance(value, str) else value
    return found


@dataclass(frozen=True, slots=True)
class CaseResult:
    case_id: UUID
    name: str
    expected: Verdict
    got: Verdict
    outcomes: tuple[tuple[str, Outcome], ...] = ()

    @property
    def matched(self) -> bool:
        return self.expected == self.got


@dataclass(frozen=True, slots=True)
class RegressionRun:
    ran_at: datetime
    results: tuple[CaseResult, ...] = field(default_factory=tuple[CaseResult, ...])

    @property
    def passed(self) -> bool:
        """At least one case ran and every case gave the verdict expected."""
        return bool(self.results) and all(r.matched for r in self.results)

    @property
    def mismatches(self) -> int:
        return sum(1 for r in self.results if not r.matched)


def cases_for(cases: Sequence[GoldenCase], scope: Mapping[str, str]) -> list[GoldenCase]:
    """The active cases that fit the proposal's scope: a case naming a code or payer runs
    only for that code or payer; a case naming neither runs for every proposal."""
    hcpcs = scope.get("hcpcs", "").upper()
    payer = scope.get("payer_id", "")
    return [
        c
        for c in cases
        if c.active and (not c.hcpcs or c.hcpcs == hcpcs) and (not c.payer or c.payer == payer)
    ]


def regression(
    requirements: Sequence[Requirement], cases: Sequence[GoldenCase], at: datetime
) -> RegressionRun:
    results = []
    for case in cases:
        found = evaluate(requirements, case.facts)
        results.append(CaseResult(case.id, case.name, case.expected, found.verdict, found.outcomes))
    return RegressionRun(at, tuple(results))


def unquoted(requirements: Sequence[Requirement], source_text: str) -> list[str]:
    """The keys of requirements whose quote is not in the policy's text."""
    return [r.key for r in requirements if not quote_found(source_text, r.quote)]


def clean_scope(raw: Mapping[str, object]) -> dict[str, str]:
    found: dict[str, str] = {}
    for key in POLICY_SCOPE:
        value = " ".join(str(raw.get(key, "") or "").split())[:100]
        if value:
            found[key] = value.upper() if key == "hcpcs" else value
    return found

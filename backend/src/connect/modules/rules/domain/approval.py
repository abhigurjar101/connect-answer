"""Conflicts between rule sets, found when a version is approved and listed on request
(master prompt v4, sections 5A, 5B and 7B).

More specific is not automatically authoritative. The lookup still picks the most specific
set that fits (nothing here changes what applies); what is found is shown to a person and
raised for the organization's rule approver to settle:

- `tie`: two current sets fit the same records equally (as many scope keys, different
  ones): the lookup picks one by key order;
- `loosens`: a more specific set makes a check of a broader one weaker (a lower severity,
  switched off, or left out of a list that replaces the broader one);
- `mandatory_lowered`: a set makes a mandatory check of the catalog less than an error on
  completing an order;
- `disagrees`: two sets that fit the same records name the same fact with a different
  requirement (for example two policies for one item code, a public policy and a
  contract).

The comparisons know each kind's body by its owner's documented shape (`payer_checks`,
`claim_scrub`, `custom_check`, `policy_checks`); a kind without one is compared for ties
only. Pure: reads nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

from connect.modules.rules.domain.catalog import mandatory_order_checks
from connect.modules.rules.domain.rules import RuleKind, RuleSet

ApprovalConflictKind = Literal["tie", "loosens", "mandatory_lowered", "disagrees"]

RANK: dict[str, int] = {"off": 0, "information": 1, "warning": 2, "error": 3}

Loosens = Callable[[Mapping[str, Any], Mapping[str, Any]], list[str]]
"""(specific body, broader body) -> each check the specific one makes weaker, in words."""
Disagrees = Callable[[Mapping[str, Any], Mapping[str, Any]], list[str]]
"""(one body, another body) -> each requirement they state differently, in words."""
Lowered = Callable[[Mapping[str, Any]], list[str]]
"""(body) -> each mandatory check it makes less than an error on completion."""


@dataclass(frozen=True, slots=True)
class Comparison:
    loosens: Loosens | None = None
    disagrees: Disagrees | None = None
    lowered: Lowered | None = None


@dataclass(frozen=True, slots=True)
class ApprovalConflict:
    kind: ApprovalConflictKind
    rule_set_id: str
    other_id: str
    other_version: int
    other_scope: Mapping[str, str]
    summary: str

    @property
    def fingerprint(self) -> str:
        ids = sorted([self.rule_set_id, self.other_id])
        return f"{self.kind}:{','.join(ids)}"


# ---- the kinds' bodies ---------------------------------------------------------------


def _level(value: object) -> int:
    return RANK.get(str(value or "off"), 0)


def _status_map(body: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    statuses = cast(dict[str, Any], body.get("statuses") or {})
    found: dict[str, dict[str, str]] = {}
    for status, entries in statuses.items():
        found[str(status)] = {
            str(e.get("key")): str(e.get("severity"))
            for e in cast(
                list[dict[str, Any]],
                [x for x in cast(list[object], entries or []) if isinstance(x, dict)],
            )
        }
    return found


def payer_checks_loosens(specific: Mapping[str, Any], broad: Mapping[str, Any]) -> list[str]:
    """For each status both name: a check the broader set has that the specific one sets
    lower or leaves out (a payer's list replaces the type's unless the organization has
    switched on 'payer checks add')."""
    found: list[str] = []
    narrow, wide = _status_map(specific), _status_map(broad)
    for status, checks in wide.items():
        if status not in narrow:
            continue
        for key, severity in checks.items():
            mine = narrow[status].get(key, "off")
            if _level(mine) < _level(severity):
                found.append(f"{key} on {status}: {severity} becomes {mine}")
    return found


def payer_checks_lowered(body: Mapping[str, Any]) -> list[str]:
    """Each mandatory order check the set names below an error on completing an order."""
    done = _status_map(body).get("done", {})
    return [
        f"{key} on done: {severity}"
        for key, severity in done.items()
        if key in mandatory_order_checks() and severity != "error"
    ]


def scrub_loosens(specific: Mapping[str, Any], broad: Mapping[str, Any]) -> list[str]:
    narrow = cast(dict[str, Any], specific.get("checks") or {})
    wide = cast(dict[str, Any], broad.get("checks") or {})
    return [
        f"{key}: {severity} becomes {narrow[key]}"
        for key, severity in wide.items()
        if key in narrow and _level(narrow[key]) < _level(severity)
    ]


def custom_loosens(specific: Mapping[str, Any], broad: Mapping[str, Any]) -> list[str]:
    if broad.get("key") != specific.get("key"):
        return []
    if _level(specific.get("severity", "warning")) < _level(broad.get("severity", "warning")):
        return [
            f"{specific.get('key')}: {broad.get('severity')} becomes {specific.get('severity')}"
        ]
    return []


def _requirements(body: Mapping[str, Any]) -> dict[str, tuple[str, str, str]]:
    found: dict[str, tuple[str, str, str]] = {}
    raw = cast(list[object], body.get("requirements") or [])
    for item in cast(list[dict[str, Any]], [x for x in raw if isinstance(x, dict)]):
        value = item.get("value")
        text = ",".join(str(v) for v in value) if isinstance(value, list) else str(value or "")
        found[str(item.get("fact"))] = (
            str(item.get("operator")),
            text,
            str(item.get("severity") or "block"),
        )
    return found


def _source(body: Mapping[str, Any]) -> str:
    source = cast(dict[str, Any], body.get("source") or {})
    return str(source.get("title") or source.get("ref") or "a policy")


def policy_disagrees(one: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    """Each fact both sets read with a different comparison, value or severity."""
    mine, theirs = _requirements(one), _requirements(other)
    found: list[str] = []
    for fact, (op, value, severity) in mine.items():
        if fact not in theirs:
            continue
        their_op, their_value, their_severity = theirs[fact]
        if (op, value.lower()) != (their_op, their_value.lower()) or severity != their_severity:
            found.append(
                f"{fact}: {_source(one)} says {op} {value} ({severity}); {_source(other)} says"
                f" {their_op} {their_value} ({their_severity})"
            )
    return found


def policy_loosens(specific: Mapping[str, Any], broad: Mapping[str, Any]) -> list[str]:
    """A requirement the broader set blocks on that the specific set only reviews."""
    narrow, wide = _requirements(specific), _requirements(broad)
    return [
        f"{fact}: block becomes review"
        for fact, (_op, _value, severity) in wide.items()
        if fact in narrow and severity == "block" and narrow[fact][2] == "review"
    ]


COMPARISONS: dict[tuple[str, str], Comparison] = {
    ("orders", "payer_checks"): Comparison(
        loosens=payer_checks_loosens, lowered=payer_checks_lowered
    ),
    ("billing", "claim_scrub"): Comparison(loosens=scrub_loosens),
    ("rules", "custom_check"): Comparison(loosens=custom_loosens),
    ("knowledge", "policy_checks"): Comparison(loosens=policy_loosens, disagrees=policy_disagrees),
}
"""The kinds whose bodies are compared, by owner and key."""


# ---- finding them --------------------------------------------------------------------


def overlaps(one: Mapping[str, str], other: Mapping[str, str]) -> bool:
    """Some record fits both: no key both name has different values."""
    return all(other[key] == value for key, value in one.items() if key in other)


def broader(one: Mapping[str, str], other: Mapping[str, str]) -> bool:
    """`one` fits every record `other` fits, and more."""
    return len(one) < len(other) and all(other.get(k) == v for k, v in one.items())


def _scope_words(scope: Mapping[str, str]) -> str:
    return ", ".join(f"{k} {v}" for k, v in scope.items()) or "every record"


def _conflict(
    kind: ApprovalConflictKind, mine: RuleSet, other: RuleSet, summary: str
) -> ApprovalConflict:
    return ApprovalConflict(
        kind=kind,
        rule_set_id=str(mine.id),
        other_id=str(other.id),
        other_version=other.version,
        other_scope=dict(other.scope),
        summary=summary[:500],
    )


def conflicts_of(
    kind: RuleKind,
    mine: RuleSet,
    current: Sequence[RuleSet],
    comparison: Comparison | None = None,
) -> list[ApprovalConflict]:
    """What a set (being approved, or approved) conflicts with among the current sets of
    its kind. A set of the same scope is a version of it, never a conflict."""
    found: list[ApprovalConflict] = []
    compare = comparison or Comparison()
    label = kind.label
    if compare.lowered is not None:
        for line in compare.lowered(mine.body):
            found.append(
                _conflict(
                    "mandatory_lowered",
                    mine,
                    mine,
                    f"{label} for {_scope_words(mine.scope)} makes a mandatory check less than"
                    f" an error on completion: {line}",
                )
            )
    for other in current:
        if other.id == mine.id or other.scope_key == mine.scope_key:
            continue
        if not overlaps(mine.scope, other.scope):
            continue
        if len(other.scope) == len(mine.scope):
            found.append(
                _conflict(
                    "tie",
                    mine,
                    other,
                    f"{label}: {_scope_words(mine.scope)} and {_scope_words(other.scope)} fit"
                    " the same records equally; the lookup picks one by key order. Decide"
                    " which applies.",
                )
            )
        if compare.loosens is not None:
            if broader(other.scope, mine.scope):
                specific, wide = mine, other
            elif broader(mine.scope, other.scope):
                specific, wide = other, mine
            else:
                specific = wide = None
            if specific is not None and wide is not None:
                for line in compare.loosens(specific.body, wide.body):
                    found.append(
                        _conflict(
                            "loosens",
                            mine,
                            other,
                            f"{label} for {_scope_words(specific.scope)} is more specific than"
                            f" {_scope_words(wide.scope)} and makes it weaker: {line}. More"
                            " specific is not automatically right: confirm it.",
                        )
                    )
        if compare.disagrees is not None:
            for line in compare.disagrees(mine.body, other.body):
                found.append(
                    _conflict(
                        "disagrees",
                        mine,
                        other,
                        f"{label} for {_scope_words(mine.scope)} and for"
                        f" {_scope_words(other.scope)} disagree: {line}",
                    )
                )
    return found


def every_conflict(
    kind: RuleKind, current: Sequence[RuleSet], comparison: Comparison | None = None
) -> list[ApprovalConflict]:
    """Every conflict among the current sets of a kind, each pair once."""
    done: set[str] = set()
    found: list[ApprovalConflict] = []
    for rule_set in current:
        mine = [
            c
            for c in conflicts_of(kind, rule_set, current, comparison)
            if c.fingerprint not in done
        ]
        found.extend(mine)
        done.update(c.fingerprint for c in mine)
    return found

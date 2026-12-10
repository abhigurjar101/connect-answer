"""Check runs with their pinned versions, re-evaluations of open orders, and monitoring
(master prompt v4, sections 4B and 5).

A check run is what the checks said of one order at one moment, kept with the versions that
said it: the rule sets that applied (each by id and version), the order check and claim
check settings (each by when it last changed), the fee schedule and contract that priced
it, and the claim route. It is written when an order is completed, when a claim of it is
made ready, when a re-evaluation reads it, and when a custom check runs on an event or a
schedule. A run is only ever added; it changes nothing on the order.

A re-evaluation is a job a person starts after a rule or a setting changed: it reads the
open orders the change can touch and lists, per order, the checks that fail or need review
now. It reports; it never moves an order or changes a status.

Monitoring counts the results of the runs kept, per check, over a number of days.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.results import RESULTS, Result
from connect.platform.common.errors import ValidationError

Trigger = Literal["completion", "claim", "reevaluation", "event", "schedule", "request"]
TRIGGERS: tuple[Trigger, ...] = get_args(Trigger)
TRIGGER_LABEL: dict[str, str] = {
    "completion": "Order completed",
    "claim": "Claim made ready",
    "reevaluation": "Re-evaluation",
    "event": "On an event",
    "schedule": "On a schedule",
    "request": "Asked by a person",
}

JobState = Literal["running", "done", "failed"]

MAX_REEVALUATE = 500
"""Open orders one re-evaluation reads at most."""
MAX_MONITOR_DAYS = 365


@dataclass(frozen=True, slots=True)
class RunLine:
    """One check's answer in a run: the engine's own word and the shared result."""

    key: str
    label: str
    engine: str
    result: Result
    severity: str
    own: str
    """The engine's own word (passed, needs_review, ...)."""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class PinnedSet:
    owner: str
    kind: str
    id: str
    version: int


@dataclass(frozen=True, slots=True)
class Pins:
    """The versions a run used. A part that could not be read is left empty."""

    rule_sets: tuple[PinnedSet, ...] = ()
    settings: Mapping[str, str] = field(default_factory=dict[str, str])
    """Each setting by name, with when it last changed (or "default")."""
    fee: Mapping[str, str] = field(default_factory=dict[str, str])
    """The fee schedule (id, last change) and the contract (id, version) that priced it."""
    route: Mapping[str, str] = field(default_factory=dict[str, str])
    """The claim routing matrix's version (id, version), when one is approved."""

    def data(self) -> dict[str, Any]:
        return {
            "rule_sets": [
                {"owner": p.owner, "kind": p.kind, "id": p.id, "version": p.version}
                for p in self.rule_sets
            ],
            "settings": dict(self.settings),
            "fee": dict(self.fee),
            "route": dict(self.route),
        }


def pins_of(data: Mapping[str, Any]) -> Pins:
    sets = data.get("rule_sets") or []
    return Pins(
        rule_sets=tuple(
            PinnedSet(str(p["owner"]), str(p["kind"]), str(p["id"]), int(p["version"]))
            for p in sets
            if isinstance(p, dict)
        ),
        settings={str(k): str(v) for k, v in dict(data.get("settings") or {}).items()},
        fee={str(k): str(v) for k, v in dict(data.get("fee") or {}).items()},
        route={str(k): str(v) for k, v in dict(data.get("route") or {}).items()},
    )


@dataclass(frozen=True, slots=True)
class CheckRun:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    trigger: Trigger
    at: datetime
    lines: tuple[RunLine, ...]
    pins: Pins
    claim_id: UUID | None = None
    status: str = ""
    """The order's status the run was for (the move's target on completion)."""
    by_user: UUID | None = None
    reevaluation_id: UUID | None = None
    note: str = ""

    @property
    def counts(self) -> dict[str, int]:
        found: dict[str, int] = dict.fromkeys(RESULTS, 0)
        for line in self.lines:
            found[line.result] += 1
        return found


def trigger_of(value: object) -> Trigger:
    for trigger in TRIGGERS:
        if trigger == value:
            return trigger
    raise ValidationError("that is not what started a check run")


@dataclass(frozen=True, slots=True)
class ReevaluatedOrder:
    order_id: UUID
    failing: tuple[str, ...]
    """Checks that fail now."""
    blocking: tuple[str, ...]
    """Of those, the errors: they would stop the order's next move."""
    review: tuple[str, ...]
    """Checks a person must decide."""


@dataclass(frozen=True, slots=True)
class Reevaluation:
    id: UUID
    tenant_id: UUID
    state: JobState
    reason: str
    scope: Mapping[str, str]
    """What the change touched (payer_id, order_type, hcpcs, plan_id...): an order is read
    when it fits. Empty: every open order."""
    started_at: datetime
    by_user: UUID | None = None
    rule_set_id: UUID | None = None
    check_key: str = ""
    finished_at: datetime | None = None
    scanned: int = 0
    limited: bool = False
    orders: tuple[ReevaluatedOrder, ...] = ()
    error: str = ""


def affected(scope: Mapping[str, str], order: OrderScope) -> bool:
    """Whether a change for `scope` can touch the order: every key it names fits."""
    for key, value in scope.items():
        if not value:
            continue
        if key == "payer_id" and value != order.payer_id:
            return False
        if key == "order_type" and value != order.order_type:
            return False
        if key in ("hcpcs", "item_code", "code") and value.upper() not in order.hcpcs:
            return False
        if key == "plan_id" and value != order.plan_id:
            return False
        if key == "contract_id" and value != order.contract_id:
            return False
        if key == "branch_id" and value.lower() != order.branch_id.lower():
            return False
    return True


def reevaluated(order_id: UUID, lines: Sequence[RunLine]) -> ReevaluatedOrder:
    return ReevaluatedOrder(
        order_id=order_id,
        failing=tuple(line.key for line in lines if line.result == "fail"),
        blocking=tuple(
            line.key for line in lines if line.result == "fail" and line.severity == "error"
        ),
        review=tuple(line.key for line in lines if line.result == "review"),
    )


@dataclass(frozen=True, slots=True)
class CheckTrend:
    key: str
    label: str
    counts: Mapping[str, int]
    runs: int
    fail_rate: float
    """Failures over the runs that ran it (not counting not applicable or not run)."""


def trends(runs: Iterable[CheckRun]) -> list[CheckTrend]:
    """Per check, how its results fell across the runs, the most failing first."""
    counts: dict[str, dict[str, int]] = {}
    labels: dict[str, str] = {}
    for run in runs:
        for line in run.lines:
            found = counts.setdefault(line.key, dict.fromkeys(RESULTS, 0))
            found[line.result] += 1
            labels.setdefault(line.key, line.label)
    rows: list[CheckTrend] = []
    for key, found in counts.items():
        ran = found["pass"] + found["fail"] + found["review"]
        rows.append(
            CheckTrend(
                key=key,
                label=labels[key],
                counts=found,
                runs=sum(found.values()),
                fail_rate=round(found["fail"] / ran, 4) if ran else 0.0,
            )
        )
    return sorted(rows, key=lambda r: (-r.fail_rate, -r.counts["fail"], r.key))


@dataclass(frozen=True, slots=True)
class PolicyCheckResult:
    """An approved policy check set judged on one order (wave 3): review only. It is shown
    and kept with a run; it never stops a move or changes a status."""

    rule_set_id: str
    version: int
    title: str
    verdict: str
    """pass, fail or review, as the knowledge module judges it."""
    result: Result
    failing: tuple[str, ...] = ()
    """Labels of the requirements that failed."""
    unknown: tuple[str, ...] = ()
    """Labels of the requirements whose fact is not known."""


def policy_line(found: PolicyCheckResult) -> RunLine:
    parts = [
        ("failed: " + ", ".join(found.failing)) if found.failing else "",
        ("not known: " + ", ".join(found.unknown)) if found.unknown else "",
    ]
    return RunLine(
        key=f"policy:{found.rule_set_id}",
        label=found.title,
        engine="policy",
        result=found.result,
        severity="information",
        own=found.verdict,
        detail="; ".join(p for p in parts if p)[:500],
    )

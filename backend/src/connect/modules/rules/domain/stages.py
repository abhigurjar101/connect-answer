"""The seven-stage map of one order and its four milestones, worked out from today's facts.

Read only: nothing here moves an order or a case. The stages are not a rigid pipeline;
each is judged on its own facts, so several may be in progress at once (eligibility early,
billing synchronized before the claim). Intake's 14 stages are kept and mapped, not
replaced (`INTAKE_STAGE_MAP`).

The milestones are kept apart, as the owner's master prompt asks: intake complete,
qualification resolved, fulfillment complete, billing ready and claim paid. A completed
delivery does not make an order billing ready, and a qualified order is not a paid one. A
high score never resolves qualification while a mandatory check has failed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from connect.modules.rules.domain.catalog import STAGE_NAMES

StageState = Literal["done", "in_progress", "not_started", "not_tracked", "stopped"]
STAGE_STATE_LABEL: dict[str, str] = {
    "done": "Done",
    "in_progress": "In progress",
    "not_started": "Not started",
    "not_tracked": "Not tracked for this order",
    "stopped": "Stopped",
}
MilestoneState = Literal["reached", "partly", "not_reached", "unknown"]

INTAKE_STAGE_MAP: dict[str, int] = {
    "sort": 1,
    "read": 1,
    "patient": 2,
    "order": 2,
    "qualify": 3,
    "documents": 4,
    "eligibility": 3,
    "same_similar": 3,
    "authorization": 4,
    "registration": 5,
    "checks": 5,
    "review": 5,
    "schedule": 6,
    "handover": 7,
    "done": 7,
}
"""Each of Intake's 15 stages (GF11 added `checks`, the Configured checks stage), in its
own order, and the stage of the seven it belongs to.
The hand-over to the billing system is the first step of the revenue cycle."""
INTAKE_ORDER: tuple[str, ...] = tuple(INTAKE_STAGE_MAP)

Qualification = Literal["met", "not_met", "needs_review", "unknown"]
Delivery = Literal["none", "planned", "delivered"]

BILLING_READY_CLAIMS = frozenset(
    {"ready", "submitted", "accepted", "paid", "partly_paid", "denied", "appealed", "closed"}
)
PAID_CLAIMS = frozenset({"paid"})
PARTLY_PAID_CLAIMS = frozenset({"partly_paid"})
DEAD_CLAIMS = frozenset({"void", "corrected"})


@dataclass(frozen=True, slots=True)
class StageFacts:
    """What the map reads, gathered by the host from orders, Intake, delivery and billing.
    Ids and states only: no PHI."""

    order_status: str
    """open, on_hold, done or cancelled."""
    order_source: str = "person"
    has_items: bool = False
    intake_stage: str = ""
    """Intake's stage of the case that made the order; empty when no case did."""
    intake_state: str = ""
    """open, done or cancelled."""
    qualification: Qualification = "unknown"
    mandatory_failed: tuple[str, ...] = ()
    """Mandatory checks that apply and fail, by catalog key."""
    score: float | None = None
    """An aggregate score (Intake's confidence, a legacy minimum percent). Shown, never
    deciding."""
    authorization_needed: bool = False
    authorization_ok: bool | None = None
    delivery: Delivery = "none"
    claim_statuses: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StageView:
    number: int
    name: str
    state: StageState
    detail: str = ""
    intake_stages: tuple[str, ...] = ()
    """Intake's stages mapped to it."""


@dataclass(frozen=True, slots=True)
class Milestone:
    key: str
    label: str
    state: MilestoneState
    detail: str = ""


@dataclass(frozen=True, slots=True)
class StageMap:
    stages: tuple[StageView, ...]
    milestones: tuple[Milestone, ...]
    current: tuple[int, ...]
    """The stages in progress now (more than one when work runs in parallel)."""


def _intake_index(stage: str) -> int:
    return INTAKE_ORDER.index(stage) if stage in INTAKE_STAGE_MAP else -1


def _from_intake(facts: StageFacts, number: int) -> StageState | None:
    """The stage's state as Intake's case says, or None when Intake has no case."""
    if not facts.intake_stage:
        return None
    mine = [s for s, n in INTAKE_STAGE_MAP.items() if n == number]
    at = _intake_index(facts.intake_stage)
    if facts.intake_state == "done":
        return "done"
    first, last = _intake_index(mine[0]), _intake_index(mine[-1])
    if at > last:
        return "done"
    if at >= first:
        return "in_progress"
    return "not_started"


def live_claims(facts: StageFacts) -> tuple[str, ...]:
    return tuple(s for s in facts.claim_statuses if s not in DEAD_CLAIMS)


def qualification_resolved(facts: StageFacts) -> Milestone:
    label = "Qualification resolved"
    if facts.mandatory_failed:
        score = f" (score {facts.score:g})" if facts.score is not None else ""
        return Milestone(
            "qualification_resolved",
            label,
            "not_reached",
            f"a mandatory check failed{score}: "
            + ", ".join(facts.mandatory_failed)
            + "; no score overrides it",
        )
    match facts.qualification:
        case "met":
            return Milestone("qualification_resolved", label, "reached", "every rule is met")
        case "not_met":
            return Milestone("qualification_resolved", label, "not_reached", "a rule is not met")
        case "needs_review":
            return Milestone(
                "qualification_resolved", label, "not_reached", "waiting for a person's review"
            )
        case _:
            return Milestone(
                "qualification_resolved", label, "unknown", "not checked by Intake for this order"
            )


def fulfillment_complete(facts: StageFacts) -> Milestone:
    """Delivered to the patient (audit C0109). Apart from billing ready: a delivered order is
    not yet a claim, and a completed order that was never delivered (a cancelled one, one
    closed by hand) has not reached it."""
    label = "Fulfillment complete"
    if facts.delivery == "delivered":
        return Milestone("fulfillment_complete", label, "reached", "the order was delivered")
    if facts.order_status == "cancelled":
        return Milestone("fulfillment_complete", label, "not_reached", "the order was cancelled")
    if facts.delivery == "planned":
        return Milestone("fulfillment_complete", label, "partly", "a delivery is planned")
    if facts.order_status == "done":
        return Milestone(
            "fulfillment_complete",
            label,
            "unknown",
            "the order was completed with no delivery recorded",
        )
    return Milestone("fulfillment_complete", label, "not_reached", "not delivered yet")


def milestones(facts: StageFacts) -> tuple[Milestone, ...]:
    claims = live_claims(facts)
    if facts.intake_stage:
        done = facts.intake_state == "done" or INTAKE_STAGE_MAP.get(facts.intake_stage, 0) >= 7
        intake = Milestone(
            "intake_complete",
            "Intake complete",
            "reached" if done else "not_reached",
            f"Intake is at {facts.intake_stage}" if not done else "handed over",
        )
    elif facts.has_items:
        intake = Milestone(
            "intake_complete", "Intake complete", "reached", "the order was entered by a person"
        )
    else:
        intake = Milestone("intake_complete", "Intake complete", "not_reached", "no item yet")
    if any(s in BILLING_READY_CLAIMS for s in claims):
        billing = Milestone("billing_ready", "Billing ready", "reached", "a claim passed the scrub")
    elif facts.delivery == "delivered":
        billing = Milestone(
            "billing_ready",
            "Billing ready",
            "not_reached",
            "delivered; a delivery alone does not make the order billing ready",
        )
    else:
        billing = Milestone("billing_ready", "Billing ready", "not_reached", "not delivered yet")
    if any(s in PAID_CLAIMS for s in claims):
        paid = Milestone("claim_paid", "Claim paid", "reached", "the payer paid")
    elif any(s in PARTLY_PAID_CLAIMS for s in claims):
        paid = Milestone("claim_paid", "Claim paid", "partly", "the payer paid part")
    else:
        paid = Milestone("claim_paid", "Claim paid", "not_reached", "")
    return (intake, qualification_resolved(facts), fulfillment_complete(facts), billing, paid)


def stage_map(facts: StageFacts) -> StageMap:
    claims = live_claims(facts)
    cancelled = facts.order_status == "cancelled"
    views: list[StageView] = []
    for number, name in STAGE_NAMES.items():
        mapped = tuple(s for s, n in INTAKE_STAGE_MAP.items() if n == number)
        state: StageState
        detail = ""
        intake = _from_intake(facts, number)
        if number in (1, 2):
            if intake is not None:
                state = intake
            elif facts.has_items:
                state, detail = "done", "entered by a person"
            else:
                state = "in_progress" if number == 2 else "done"
        elif number in (3, 4, 5):
            if intake is not None:
                state = intake
            elif number == 3 and facts.qualification != "unknown":
                state = "done" if facts.qualification == "met" else "in_progress"
            elif number == 4 and facts.authorization_needed:
                state = "done" if facts.authorization_ok else "in_progress"
                detail = "authorization in force" if facts.authorization_ok else "authorization"
            else:
                state = "not_tracked"
            completed = facts.delivery == "delivered" or facts.order_status == "done"
            if completed and state in ("not_started", "in_progress", "not_tracked"):
                detail = detail or "passed when the order was completed"
                state = "done"
        elif number == 6:
            if facts.delivery == "delivered" or facts.order_status == "done":
                state, detail = "done", "fulfillment complete"
            elif facts.delivery == "planned" or intake == "in_progress":
                state, detail = "in_progress", "delivery planned" if facts.delivery else ""
            else:
                state = "not_started"
        else:
            if claims and all(s in PAID_CLAIMS or s == "closed" for s in claims):
                state, detail = "done", "claims settled"
            elif claims or intake == "in_progress":
                state, detail = "in_progress", ", ".join(sorted(set(claims)))
            elif intake == "done":
                state, detail = "in_progress", "handed over"
            else:
                state = "not_started"
        if cancelled and state in ("in_progress", "not_started"):
            state, detail = "stopped", "the order was cancelled"
        views.append(StageView(number, name, state, detail, mapped))
    current = tuple(v.number for v in views if v.state == "in_progress")
    return StageMap(tuple(views), milestones(facts), current)


def gate(mandatory_failed: Sequence[str], score: float | None, threshold: float | None) -> bool:
    """Whether an order may pass: never while a mandatory check fails, whatever the score.
    A threshold only adds a stop; it never lifts one."""
    if mandatory_failed:
        return False
    return not (threshold is not None and score is not None and score < threshold)

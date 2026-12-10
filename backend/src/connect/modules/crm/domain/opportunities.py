"""Opportunities: a chance of new business with an account, its stage, the products it is
for, the competitors in it and its approval; and what a rep adds to a CRM task (comments,
documents are linked through `documents`) and to a visit (where they checked in).

The stages are the organization's own list, in order, each open, won or lost. Every change
of an opportunity is a history line naming the fields. An opportunity is approved or
rejected only by a person with the approve permission, never by the person who submitted
it, and never by an AI. A won or lost opportunity is closed; it opens again only with a
reason.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

StageOutcome = Literal["open", "won", "lost"]
STAGE_OUTCOMES: tuple[StageOutcome, ...] = get_args(StageOutcome)
Approval = Literal["none", "pending", "approved", "rejected"]
LeadSource = Literal[
    "referral", "event", "cold_call", "website", "existing_account", "marketing", "other"
]
LEAD_SOURCES: tuple[LeadSource, ...] = get_args(LeadSource)
BusinessType = Literal["new", "expansion", "renewal", "replacement"]
BUSINESS_TYPES: tuple[BusinessType, ...] = get_args(BusinessType)

MAX_NAME = 160
MAX_TEXT = 500
MAX_LIST = 20
MAX_COMMENT = 2000

DEFAULT_STAGES: tuple[tuple[str, str, StageOutcome, int], ...] = (
    ("qualify", "Qualify", "open", 10),
    ("meet", "Meeting held", "open", 25),
    ("propose", "Proposal", "open", 50),
    ("negotiate", "Negotiation", "open", 75),
    ("won", "Won", "won", 100),
    ("lost", "Lost", "lost", 0),
)
"""Where an organization's stage list starts; it may change the names, order and chances."""


@dataclass(frozen=True, slots=True)
class Stage:
    key: str
    label: str
    outcome: StageOutcome
    probability: int
    """The usual chance, in percent, an opportunity at this stage starts with."""
    position: int


@dataclass(frozen=True, slots=True)
class Opportunity:
    id: UUID
    tenant_id: UUID
    account_id: UUID
    name: str
    stage: str
    created_at: datetime
    updated_at: datetime
    owner_user_id: UUID | None = None
    lead_source: LeadSource = "other"
    business_type: BusinessType = "new"
    probability: int = 0
    amount: Decimal = Decimal("0")
    expected_close: date | None = None
    next_step: str = ""
    competitors: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    """Inventory item codes or names the opportunity is for."""
    approval: Approval = "none"
    submitted_by: UUID | None = None
    submitted_at: datetime | None = None
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    decision_reason: str = ""
    closed_at: datetime | None = None
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class OpportunityChange:
    """One line of an opportunity's history. Only added."""

    id: UUID
    tenant_id: UUID
    opportunity_id: UUID
    at: datetime
    by: UUID | None
    action: str
    """added, changed, moved, submitted, approved, rejected, reopened"""
    fields: tuple[str, ...] = ()
    from_stage: str = ""
    to_stage: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class TaskComment:
    id: UUID
    tenant_id: UUID
    task_id: UUID
    account_id: UUID
    text: str
    by: UUID
    at: datetime


@dataclass(frozen=True, slots=True)
class CheckIn:
    """Where a rep was when they checked in at a visit stop: recorded only after the rep
    pressed the button and the browser shared its position."""

    id: UUID
    tenant_id: UUID
    plan_id: UUID
    stop_id: UUID
    latitude: float
    longitude: float
    accuracy_m: int
    at: datetime
    by: UUID


@dataclass(frozen=True, slots=True)
class Place:
    """An account's stored map position (from a geocode a person asked for)."""

    tenant_id: UUID
    account_id: UUID
    latitude: float
    longitude: float
    label: str
    at: datetime


def clean_text(value: object, limit: int, what: str, *, required: bool = False) -> str:
    text = " ".join(str(value or "").split())
    if required and not text:
        raise ValidationError(f"give the {what}")
    if len(text) > limit:
        raise ValidationError(f"the {what} is at most {limit} characters")
    return text


def clean_list(values: Sequence[object], what: str) -> tuple[str, ...]:
    cleaned = tuple(dict.fromkeys(clean_text(v, 120, what) for v in values if str(v or "").strip()))
    if len(cleaned) > MAX_LIST:
        raise ValidationError(f"list at most {MAX_LIST} {what}s")
    return cleaned


def clean_amount(value: object) -> Decimal:
    try:
        amount = Decimal(str(value or "0")).quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise ValidationError("the amount is a number of dollars") from error
    if amount < 0 or amount > Decimal("100000000"):
        raise ValidationError("the amount is between 0 and 100,000,000")
    return amount


def clean_probability(value: int) -> int:
    if not 0 <= value <= 100:
        raise ValidationError("the chance is between 0 and 100 percent")
    return value


def one_of[T: str](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"choose {what}")


def clean_stages(stages: Sequence[Stage]) -> tuple[Stage, ...]:
    """An organization's stage list: keys once, at least one open, one won and one lost."""
    seen: set[str] = set()
    cleaned: list[Stage] = []
    for position, stage in enumerate(stages):
        key = stage.key.strip().lower()
        if not key or len(key) > 40 or not all(c.isalnum() or c in "_-" for c in key):
            raise ValidationError("a stage key is up to 40 letters, digits, - or _")
        if key in seen:
            raise ValidationError(f"the stage {key} is listed twice")
        seen.add(key)
        cleaned.append(
            Stage(
                key=key,
                label=clean_text(stage.label, 60, "stage name", required=True),
                outcome=one_of(stage.outcome, STAGE_OUTCOMES, "open, won or lost"),
                probability=clean_probability(stage.probability),
                position=position,
            )
        )
    outcomes = {stage.outcome for stage in cleaned}
    if outcomes != set(STAGE_OUTCOMES):
        raise ValidationError("keep at least one open, one won and one lost stage")
    return tuple(cleaned)


def default_stages() -> tuple[Stage, ...]:
    return tuple(
        Stage(key, label, outcome, chance, position)
        for position, (key, label, outcome, chance) in enumerate(DEFAULT_STAGES)
    )


def stage_of(stages: Sequence[Stage], key: str) -> Stage:
    for stage in stages:
        if stage.key == key:
            return stage
    raise ValidationError("choose a stage from your list")


def changed_fields(before: Opportunity, after: Opportunity) -> tuple[str, ...]:
    names = (
        "name",
        "owner_user_id",
        "lead_source",
        "business_type",
        "probability",
        "amount",
        "expected_close",
        "next_step",
        "competitors",
        "products",
    )
    return tuple(n for n in names if getattr(before, n) != getattr(after, n))


def pipeline(
    opportunities: Sequence[Opportunity], stages: Sequence[Stage]
) -> Mapping[str, tuple[int, Decimal, Decimal]]:
    """Per stage: how many, their amount, and the amount weighted by each one's chance."""
    found: dict[str, tuple[int, Decimal, Decimal]] = {
        s.key: (0, Decimal(0), Decimal(0)) for s in stages
    }
    for opp in opportunities:
        count, amount, weighted = found.get(opp.stage, (0, Decimal(0), Decimal(0)))
        found[opp.stage] = (
            count + 1,
            amount + opp.amount,
            weighted + (opp.amount * opp.probability / 100).quantize(Decimal("0.01")),
        )
    return found


def check_coordinates(latitude: float, longitude: float) -> None:
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValidationError("that is not a place on the map")

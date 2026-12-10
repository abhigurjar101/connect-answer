"""Visit plans (a rep's stops for one day), goals per rep and period, the settings, and
the "gone quiet" rule.

A visit plan is planned, done or cancelled; cancelling needs a reason, and every move is
a history line. A stop is planned, visited (an activity was recorded) or skipped (with a
reason). A goal is a target for one rep, one measure and one period; its progress is
worked out when asked, never stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.crm.domain.accounts import MAX_REASON, RecordSource, clean_line
from connect.platform.common.errors import ConflictError, ValidationError

PlanStatus = Literal["planned", "done", "cancelled"]
PLAN_STATUSES: tuple[PlanStatus, ...] = get_args(PlanStatus)
PLAN_MOVES: dict[PlanStatus, frozenset[PlanStatus]] = {
    "planned": frozenset({"done", "cancelled"}),
    "done": frozenset(),
    "cancelled": frozenset(),
}
StopStatus = Literal["planned", "visited", "skipped"]
STOP_STATUSES: tuple[StopStatus, ...] = get_args(StopStatus)
GoalMetric = Literal["referrals", "visits", "activities", "new_accounts"]
GOAL_METRICS: tuple[GoalMetric, ...] = get_args(GoalMetric)

MAX_STOPS = 40
MAX_TARGET = 1_000_000
MAX_PERIOD_DAYS = 366


def plan_status_of(value: object) -> PlanStatus:
    for status in PLAN_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{str(value)[:30]} is not a visit plan status")


def stop_status_of(value: object) -> StopStatus:
    for status in STOP_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{str(value)[:30]} is not a stop status")


def goal_metric_of(value: object) -> GoalMetric:
    for metric in GOAL_METRICS:
        if metric == value:
            return metric
    raise ValidationError(f"{str(value)[:30]} is not a goal measure")


@dataclass(frozen=True, slots=True)
class VisitPlan:
    id: UUID
    tenant_id: UUID
    rep_user_id: UUID
    day: date
    status: PlanStatus
    created_at: datetime
    updated_at: datetime
    notes: str = ""
    status_reason: str = ""
    created_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class Stop:
    id: UUID
    tenant_id: UUID
    plan_id: UUID
    account_id: UUID
    position: int
    created_at: datetime
    updated_at: datetime
    planned_at: time | None = None
    """The local time of day the rep means to be there."""
    minutes: int = 30
    status: StopStatus = "planned"
    reason: str = ""
    appointment_id: UUID | None = None
    """The appointment booked through scheduling, when one was."""
    activity_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Goal:
    id: UUID
    tenant_id: UUID
    rep_user_id: UUID
    metric: GoalMetric
    period_start: date
    period_end: date
    target: int
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    tenant_id: UUID
    quiet_days: int = 60
    """No referral for this many days makes an account that used to refer quiet."""
    history_days: int = 180
    """How far back, before the quiet days, "used to refer" looks."""
    min_referrals: int = 2
    """How many referrals in that time make an account one that used to refer."""
    alerts: bool = True
    """Raise a "Needs you" item when an account goes quiet."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def check_settings(settings: Settings) -> Settings:
    if not 7 <= settings.quiet_days <= 365:
        raise ValidationError("the quiet days are 7 to 365")
    if not 30 <= settings.history_days <= 730:
        raise ValidationError("the days looked back are 30 to 730")
    if not 1 <= settings.min_referrals <= 1000:
        raise ValidationError("the referrals that make an account one that refers are 1 to 1000")
    return settings


def check_plan_move(current: PlanStatus, to: PlanStatus, reason: str) -> str:
    if to == current:
        raise ConflictError(f"the visit plan is already {to}")
    if to not in PLAN_MOVES[current]:
        raise ConflictError(f"a visit plan that is {current} cannot be made {to}")
    cleaned = clean_line(reason, MAX_REASON, "a reason")
    if to == "cancelled" and not cleaned:
        raise ValidationError("say why")
    return cleaned


def check_goal(start: date, end: date, target: int) -> None:
    if end < start:
        raise ValidationError("the end of the period is before its start")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ValidationError(f"a period is at most {MAX_PERIOD_DAYS} days")
    if isinstance(target, bool) or not 1 <= target <= MAX_TARGET:
        raise ValidationError(f"a target is 1 to {MAX_TARGET:,}")


def check_stop(minutes: int) -> int:
    if isinstance(minutes, bool) or not 5 <= minutes <= 480:
        raise ValidationError("a stop is 5 to 480 minutes")
    return minutes


@dataclass(frozen=True, slots=True)
class QuietWindows:
    """The two periods the "gone quiet" rule compares, both ending before `today`."""

    recent_start: date
    before_start: date
    before_end: date
    today: date


def quiet_windows(settings: Settings, today: date) -> QuietWindows:
    recent_start = today - timedelta(days=settings.quiet_days)
    return QuietWindows(
        recent_start=recent_start,
        before_start=recent_start - timedelta(days=settings.history_days),
        before_end=recent_start - timedelta(days=1),
        today=today,
    )


def gone_quiet(settings: Settings, recent: int, before: int) -> bool:
    """No referral in the quiet days, from an account that sent at least the minimum in
    the days before them."""
    return recent == 0 and before >= settings.min_referrals

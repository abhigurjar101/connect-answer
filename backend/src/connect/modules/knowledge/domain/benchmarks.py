"""Operational benchmarks: the shell of the dataset (master prompt section 7).

The metrics are defined here; their values come once Intelligence events flow (an owner
decision on which ones to compute first). A value is kept per organization and period with
its sample size, so a benchmark is never shown without how many cases it rests on. Ids and
counts only: no patient data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

Direction = Literal["lower_is_better", "higher_is_better"]


@dataclass(frozen=True, slots=True)
class Metric:
    key: str
    name: str
    unit: str
    direction: Direction
    from_events: str
    """The Intelligence events it is computed from."""


METRICS: Final[tuple[Metric, ...]] = (
    Metric("referral_to_delivery_days", "Referral to delivery", "days", "lower_is_better",
           "order created, order delivered"),
    Metric("doctor_response_days", "Doctor response time", "days", "lower_is_better",
           "doctor request sent, document received"),
    Metric("intake_first_pass_rate", "Intake first-pass accuracy", "percent",
           "higher_is_better", "fields read, fields corrected"),
    Metric("clean_claim_rate", "Clean claim rate", "percent", "higher_is_better",
           "claim sent, claim accepted"),
    Metric("denial_rate", "Denial rate", "percent", "lower_is_better",
           "claim paid, claim denied"),
    Metric("days_to_payment", "Days to payment", "days", "lower_is_better",
           "claim sent, remittance posted"),
    Metric("resupply_reorder_rate", "Resupply reorder rate", "percent", "higher_is_better",
           "resupply due, resupply ordered"),
)  # fmt: skip
METRICS_BY_KEY: Final[dict[str, Metric]] = {m.key: m for m in METRICS}
MIN_SAMPLE = 1


@dataclass(frozen=True, slots=True)
class BenchmarkValue:
    id: UUID
    tenant_id: UUID
    metric: str
    period_start: date
    period_end: date
    value: float
    sample_size: int
    computed_at: datetime
    computed_by: str


def check_value(value: BenchmarkValue) -> BenchmarkValue:
    metric = METRICS_BY_KEY.get(value.metric)
    if metric is None:
        raise ValidationError("that is not a benchmark metric")
    if value.period_end < value.period_start:
        raise ValidationError("the period ends before it starts")
    if value.sample_size < MIN_SAMPLE:
        raise ValidationError("a benchmark rests on at least one case")
    if metric.unit == "percent" and not 0 <= value.value <= 100:
        raise ValidationError("a percentage is between 0 and 100")
    if value.value < 0:
        raise ValidationError("a benchmark is not negative")
    return value

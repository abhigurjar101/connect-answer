"""Whether a device's daily usage meets a usage pattern. Pure code, no model.

Days are the branch's local days. The period is the setup day and the `within_days - 1`
days after it. A window is `window_days` consecutive days inside the period; a day counts
when its usage is at least `min_minutes`. The pattern is met when any window has
`days_required` counting days.

What is known: every day up to the last day data was received for (and never today or
later). A known day with no row is a gap and counts as no use. A later day is unknown: it
may still count. So:

- met: some window already has enough counting days (the earliest such window is kept);
- not met: no window can reach enough even if every unknown day counts, or the period
  ended more than `grace_days` ago (then unknown days count as no use);
- at risk: still possible, but the best window has fewer spare days than
  `at_risk_slack_days`;
- monitoring: otherwise.

Data that arrives late, or a corrected day, is simply part of the next evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from connect.modules.compliance.domain.rules import UsageRule

Result = Literal["monitoring", "at_risk", "met", "not_met"]


@dataclass(frozen=True, slots=True)
class Evaluation:
    result: Result
    window_start: date
    window_end: date
    days_required: int
    days_met: int
    """Counting days in the window kept."""
    inputs: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """Everything the answer was worked out from, to show a person."""


def period_end(rule: UsageRule, setup_on: date) -> date:
    return setup_on + timedelta(days=rule.within_days - 1)


def evaluate(
    rule: UsageRule,
    setup_on: date,
    today: date,
    usage: Mapping[date, int],
    data_through: date | None,
) -> Evaluation:
    """The answer on `today` for the usage received (minutes by local day)."""
    last = period_end(rule, setup_on)
    required = rule.days_required
    known = min(data_through or setup_on - timedelta(days=1), today - timedelta(days=1), last)
    closed = today > last + timedelta(days=rule.grace_days)
    if closed:
        known = last

    def counts(day: date) -> bool:
        return usage.get(day, 0) >= rule.min_minutes

    starts = [
        setup_on + timedelta(days=offset)
        for offset in range((last - setup_on).days - rule.window_days + 2)
    ]
    best: tuple[int, int, date] | None = None  # (possible, met, start): the most reachable
    most: tuple[int, date] | None = None  # (met, start): the most days already counting
    met_at: tuple[int, date] | None = None
    for start in starts:
        days = [start + timedelta(days=i) for i in range(rule.window_days)]
        met = sum(1 for d in days if d <= known and counts(d))
        unknown = sum(1 for d in days if d > known)
        if met >= required and met_at is None:
            met_at = (met, start)
        if most is None or met > most[0]:
            most = (met, start)
        possible = met + unknown
        if best is None or possible > best[0] or (possible == best[0] and met > best[1]):
            best = (possible, met, start)
    in_period = [setup_on + timedelta(days=i) for i in range((known - setup_on).days + 1)]
    inputs: dict[str, Any] = {
        "min_minutes": rule.min_minutes,
        "percent": rule.percent,
        "window_days": rule.window_days,
        "within_days": rule.within_days,
        "days_required": required,
        "at_risk_slack_days": rule.at_risk_slack_days,
        "grace_days": rule.grace_days,
        "setup_on": setup_on.isoformat(),
        "period_end": last.isoformat(),
        "evaluated_on": today.isoformat(),
        "known_through": known.isoformat() if known >= setup_on else None,
        "days_known": len(in_period),
        "days_counting": sum(1 for d in in_period if counts(d)),
        "days_missing": sum(1 for d in in_period if d not in usage),
        "period_closed": closed,
        "rule_version": rule.version,
    }
    if met_at is not None:
        met, start = met_at
        result: Result = "met"
    else:
        assert best is not None and most is not None
        possible = best[0]
        met, start = most
        slack = possible - required
        inputs["spare_days"] = slack
        if slack < 0 or closed:
            result = "not_met"
        elif slack < rule.at_risk_slack_days:
            result = "at_risk"
        else:
            result = "monitoring"
    return Evaluation(
        result=result,
        window_start=start,
        window_end=start + timedelta(days=rule.window_days - 1),
        days_required=required,
        days_met=met,
        inputs=inputs,
    )

"""What the AI usage meter keeps and how cost and limits are worked out. No frameworks.

A call is one model turn: when, for which organization (None for the public website),
which AI employee and feature, which vendor and model, and the tokens. Never any text
of the prompt or the answer: they can hold a patient's details.

A price is what a model costs per million tokens from a day on. Prices are data staff keep;
the meter never treats a number in code as the vendor's price. A new price is added with a
later date and never changes an older one. The price for a call is the newest one in force
on the day of the call whose model is the call's model or the start of it, the longest
such name winning ("claude-sonnet" prices "claude-sonnet-5-5"). A call with no price is
counted and shown as not priced, never as free.

A limit is an organization's optional monthly amount in US dollars. At 80% the
organization and staff are warned; at 100% what happens is what a person chose: `warn`
(the default) only warns, `pause_new_work` lets work already started finish and holds new
AI work until the month ends or a person raises the limit. Nothing stops an AI employee in
the middle of a task.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

Outcome = Literal["answered", "refused", "truncated", "failed"]
AtLimit = Literal["warn", "pause_new_work"]
AT_LIMIT: tuple[AtLimit, ...] = get_args(AtLimit)
LimitState = Literal["no_limit", "under", "near", "reached"]

NEAR_SHARE = Decimal("0.8")
"""The share of the limit at which the organization and staff are warned."""
MILLION = Decimal(1_000_000)
CENT = Decimal("0.01")
_MAX_PRICE = Decimal(100_000)
_MAX_LIMIT = Decimal(10_000_000)

EMPLOYEE_LABELS: Mapping[str, str] = {
    "concierge": "Website concierge",
    "sam": "Sam, the Sales employee",
    "intake": "Intake",
    "scribe": "Scribe",
    "copilot": "Copilot",
}
FEATURE_LABELS: Mapping[str, str] = {
    "website_chat": "Website chat",
    "writing": "Writing emails",
    "documents": "Reading documents",
    "calls": "Reading calls",
    "browser_agents": "Website robots",
    "notes": "Drafting notes",
    "questions": "Answering questions",
}
AT_LIMIT_LABELS: Mapping[AtLimit, str] = {
    "warn": "Warn only. AI employees keep working.",
    "pause_new_work": "Hold new AI work. Work already started finishes.",
}


@dataclass(frozen=True, slots=True)
class UsageCall:
    id: UUID
    called_at: datetime
    tenant_id: UUID | None
    employee: str
    feature: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0
    outcome: Outcome = "answered"
    measured: bool = True
    """False when the vendor did not say how many tokens were used."""
    prompt_version: str = ""
    """Which version of the prompt made the call (D45); empty when the caller gives none."""


@dataclass(frozen=True, slots=True)
class Price:
    id: UUID
    provider: str
    model: str
    effective_from: date
    input_per_million: Decimal
    cached_input_per_million: Decimal
    output_per_million: Decimal
    currency: str = "USD"
    starter: bool = False
    """A placeholder shipped with the product, not checked against the vendor's list."""
    note: str = ""
    created_at: datetime | None = None
    created_by: str = ""


@dataclass(frozen=True, slots=True)
class UsageGroup:
    """Calls of one employee, feature, vendor and model on one day, added up."""

    day: date
    tenant_id: UUID | None
    employee: str
    feature: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    unmeasured: int = 0


@dataclass(frozen=True, slots=True)
class UsageLine:
    """One line of a monthly report: an employee, feature and model over the month."""

    employee: str
    feature: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    cost: Decimal
    """What the priced calls cost, in US dollars."""
    unpriced_calls: int
    starter_priced: bool
    """At least one call was priced with a starter value."""
    unmeasured: int = 0


@dataclass(frozen=True, slots=True)
class Limit:
    tenant_id: UUID
    monthly_limit: Decimal | None
    at_limit: AtLimit = "warn"
    changed_at: datetime | None = None
    changed_by: str = ""


@dataclass(frozen=True, slots=True)
class MonthReport:
    tenant_id: UUID | None
    month: date
    """The first day of the month."""
    lines: tuple[UsageLine, ...]
    cost: Decimal
    calls: int
    unpriced_calls: int
    limit: Limit | None
    state: LimitState

    @property
    def share(self) -> Decimal | None:
        """How much of the limit is used, 0 to 1 and over; None without a limit."""
        if self.limit is None or self.limit.monthly_limit is None:
            return None
        return self.cost / self.limit.monthly_limit


def month_of(value: str | None, today: date) -> date:
    """The first day of a month written `YYYY-MM`; this month when empty."""
    if not value:
        return today.replace(day=1)
    try:
        year, month = (int(part) for part in value.split("-", 1))
        return date(year, month, 1)
    except ValueError as exc:
        raise ValidationError("write the month as YYYY-MM") from exc


def next_month(month: date) -> date:
    return date(month.year + (month.month == 12), month.month % 12 + 1, 1)


def month_bounds(month: date) -> tuple[datetime, datetime]:
    start = datetime(month.year, month.month, 1, tzinfo=UTC)
    end_day = next_month(month)
    return start, datetime(end_day.year, end_day.month, 1, tzinfo=UTC)


def _matches(price: Price, provider: str, model: str) -> bool:
    if price.provider != provider:
        return False
    return model == price.model or model.startswith(f"{price.model}-")


def price_for(prices: Iterable[Price], provider: str, model: str, on: date) -> Price | None:
    """The price in force for a model on a day: the longest matching model name, then the
    newest date not after the day."""
    best: Price | None = None
    for price in prices:
        if price.effective_from > on or not _matches(price, provider, model):
            continue
        if (
            best is None
            or len(price.model) > len(best.model)
            or (len(price.model) == len(best.model) and price.effective_from > best.effective_from)
        ):
            best = price
    return best


def cost_of(price: Price, *, input_tokens: int, cached_tokens: int, output_tokens: int) -> Decimal:
    """What tokens cost at a price, in dollars, unrounded."""
    cached = min(cached_tokens, input_tokens)
    fresh = input_tokens - cached
    return (
        Decimal(fresh) * price.input_per_million
        + Decimal(cached) * price.cached_input_per_million
        + Decimal(output_tokens) * price.output_per_million
    ) / MILLION


def lines_of(groups: Iterable[UsageGroup], prices: Iterable[Price]) -> tuple[UsageLine, ...]:
    """Add up a month's daily groups by employee, feature and model, each day priced with
    the price in force that day. Largest cost first."""
    catalog = tuple(prices)
    totals: dict[tuple[str, str, str, str], UsageLine] = {}
    for group in groups:
        key = (group.employee, group.feature, group.provider, group.model)
        price = price_for(catalog, group.provider, group.model, group.day)
        cost = (
            Decimal(0)
            if price is None
            else cost_of(
                price,
                input_tokens=group.input_tokens,
                cached_tokens=group.cached_tokens,
                output_tokens=group.output_tokens,
            )
        )
        before = totals.get(key) or UsageLine(*key, 0, 0, 0, 0, Decimal(0), 0, False, 0)
        totals[key] = replace(
            before,
            calls=before.calls + group.calls,
            input_tokens=before.input_tokens + group.input_tokens,
            cached_tokens=before.cached_tokens + group.cached_tokens,
            output_tokens=before.output_tokens + group.output_tokens,
            cost=before.cost + cost,
            unpriced_calls=before.unpriced_calls + (group.calls if price is None else 0),
            starter_priced=before.starter_priced or (price is not None and price.starter),
            unmeasured=before.unmeasured + group.unmeasured,
        )
    lines = [
        replace(line, cost=line.cost.quantize(Decimal("0.000001"), ROUND_HALF_UP))
        for line in totals.values()
    ]
    lines.sort(key=lambda line: (-line.cost, line.employee, line.feature, line.model))
    return tuple(lines)


def limit_state(cost: Decimal, limit: Limit | None) -> LimitState:
    if limit is None or limit.monthly_limit is None:
        return "no_limit"
    if cost >= limit.monthly_limit:
        return "reached"
    if cost >= limit.monthly_limit * NEAR_SHARE:
        return "near"
    return "under"


def report_of(
    tenant_id: UUID | None,
    month: date,
    groups: Iterable[UsageGroup],
    prices: Iterable[Price],
    limit: Limit | None,
) -> MonthReport:
    lines = lines_of(groups, prices)
    cost = sum((line.cost for line in lines), Decimal(0))
    return MonthReport(
        tenant_id=tenant_id,
        month=month,
        lines=lines,
        cost=cost,
        calls=sum(line.calls for line in lines),
        unpriced_calls=sum(line.unpriced_calls for line in lines),
        limit=limit,
        state=limit_state(cost, limit),
    )


def pauses_new_work(report: MonthReport) -> bool:
    """New AI work waits only when the limit is reached and a person chose to hold it."""
    return (
        report.state == "reached"
        and report.limit is not None
        and report.limit.at_limit == "pause_new_work"
    )


def clean_price(
    *,
    provider: str,
    model: str,
    input_per_million: Decimal,
    cached_input_per_million: Decimal,
    output_per_million: Decimal,
) -> tuple[str, str]:
    provider_name = provider.strip().lower()
    model_name = model.strip()
    if provider_name not in ("anthropic", "azure"):
        raise ValidationError("the vendor is anthropic or azure")
    if not model_name or len(model_name) > 128 or any(c.isspace() for c in model_name):
        raise ValidationError("name the model as the vendor does, without spaces")
    for amount in (input_per_million, cached_input_per_million, output_per_million):
        if amount < 0 or amount > _MAX_PRICE:
            raise ValidationError("a price per million tokens is between 0 and 100,000 dollars")
    return provider_name, model_name


def clean_limit(amount: Decimal | None, at_limit: str) -> tuple[Decimal | None, AtLimit]:
    chosen: AtLimit | None = next((item for item in AT_LIMIT if item == at_limit), None)
    if chosen is None:
        raise ValidationError("choose what happens at the limit: warn or pause_new_work")
    if amount is None:
        return None, chosen
    if amount <= 0 or amount > _MAX_LIMIT:
        raise ValidationError("a monthly limit is more than 0 and at most 10,000,000 dollars")
    return amount.quantize(CENT, ROUND_HALF_UP), chosen

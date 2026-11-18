"""Plans, subscriptions, the card on file, and invoices.

Money is whole cents in US dollars. We never hold a card number: FluidPay keeps the card
and gives us ids for it, with the brand and last four digits to show the customer.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

CURRENCY = "USD"
MAX_PRICE_CENTS = 10_000_000
MAX_TRIAL_DAYS = 90

SubscriptionStatus = Literal["trialing", "active", "past_due", "canceled"]
# `charging` is set and saved before FluidPay is called, so a crash can never lead to a
# second charge. `uncertain` means we do not know whether FluidPay took the money.
InvoiceStatus = Literal["charging", "paid", "failed", "uncertain", "void"]

# Days to wait before each new try after a declined charge. After the last one we stop
# until the customer saves a card or staff ask for a retry.
RETRY_DELAYS_DAYS: tuple[int, ...] = (1, 3, 5)


# An `organization` plan is what staff put a whole organization on. An `employee` plan is
# the monthly price of one AI employee, which the organization hires for itself. Its key
# is the employee's key.
PlanKind = Literal["organization", "employee"]

# The `item` of the organization's own subscription and of its invoices.
ORGANIZATION = ""


@dataclass(frozen=True, slots=True)
class Plan:
    id: UUID
    key: str
    name: str
    description: str
    monthly_price_cents: int
    trial_days: int
    active: bool
    sort: int
    kind: PlanKind = "organization"


@dataclass(frozen=True, slots=True)
class Subscription:
    """One thing an organization pays for each month: its plan (`item` is empty) or one
    AI employee (`item` is the employee's key). Each is charged on its own."""

    tenant_id: UUID
    plan_id: UUID
    plan_name: str
    status: SubscriptionStatus
    # Fixed when the plan is set, so editing a plan's price never changes what an
    # existing customer pays.
    monthly_price_cents: int
    started_at: datetime
    trial_ends_at: datetime | None
    # Start of the next period to bill.
    next_charge_at: datetime
    retry_at: datetime | None
    failed_attempts: int
    last_attempt_at: datetime | None
    canceled_at: datetime | None
    item: str = ORGANIZATION

    @property
    def gives_access(self) -> bool:
        """Whether what was bought can be used. A missed monthly payment keeps access
        while retries are still scheduled, and loses it when they run out."""
        return self.status in ("trialing", "active") or (
            self.status == "past_due" and self.retry_at is not None
        )


@dataclass(frozen=True, slots=True)
class Card:
    tenant_id: UUID
    customer_id: str
    payment_method_id: str
    brand: str
    last4: str
    expires: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Invoice:
    id: UUID
    tenant_id: UUID
    plan_name: str
    amount_cents: int
    period_start: datetime
    period_end: datetime
    status: InvoiceStatus
    attempts: int
    transaction_id: str
    failure: str
    created_at: datetime
    last_attempt_at: datetime | None
    paid_at: datetime | None
    item: str = ORGANIZATION


def add_month(moment: datetime) -> datetime:
    """The same day next month, or that month's last day when it is shorter."""
    year = moment.year + (1 if moment.month == 12 else 0)
    month = 1 if moment.month == 12 else moment.month + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def retry_after(failed_attempts: int, *, now: datetime) -> datetime | None:
    """When to try again after this many failures in a row. None means stop trying."""
    if failed_attempts < 1 or failed_attempts > len(RETRY_DELAYS_DAYS):
        return None
    return now + timedelta(days=RETRY_DELAYS_DAYS[failed_attempts - 1])


def validate_plan(*, name: str, description: str, monthly_price_cents: int, trial_days: int) -> str:
    """Returns the cleaned name."""
    cleaned = " ".join(name.split())
    if not 2 <= len(cleaned) <= 60:
        raise ValidationError("a plan name is 2 to 60 characters")
    if len(description) > 300:
        raise ValidationError("a plan description is at most 300 characters")
    if not 0 <= monthly_price_cents <= MAX_PRICE_CENTS:
        raise ValidationError("the monthly price is between $0 and $100,000")
    if not 0 <= trial_days <= MAX_TRIAL_DAYS:
        raise ValidationError(f"a trial is 0 to {MAX_TRIAL_DAYS} days")
    return cleaned


def clean_reason(reason: str) -> str:
    cleaned = " ".join(reason.split())
    if not 5 <= len(cleaned) <= 500:
        raise ValidationError("give a reason of 5 to 500 characters")
    return cleaned


def decline_message(code: int) -> str:
    """What we tell the customer and staff about a charge that was not approved. FluidPay
    codes: 200s are the card issuer, 300s the gateway, 400s the processor."""
    if code == 202:
        return "The card was declined: insufficient funds."
    if 200 <= code <= 299:
        return "The card was declined by the bank that issued it."
    if 300 <= code <= 399:
        return "The payment was refused by the payment gateway."
    return "The payment could not be processed."


def format_money(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"

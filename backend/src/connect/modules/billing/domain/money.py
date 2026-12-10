"""Money in billing: whole minor units (cents) and a currency code, never a float.

Every amount is an `int` of the currency's minor unit. A percentage is kept as basis points
(1 % is 100), so a share of an amount is computed with whole numbers and rounded half up
once, at the end.
"""

from __future__ import annotations

import re

from connect.platform.common.errors import ValidationError

CURRENCY = "USD"
MAX_CENTS = 10_000_000_000
"""The largest amount billing takes on one line: one hundred million in the major unit."""

_CURRENCY = re.compile(r"^[A-Z]{3}$")


def clean_currency(value: str) -> str:
    code = (value or CURRENCY).strip().upper()
    if not _CURRENCY.match(code):
        raise ValidationError("a currency is a three-letter code such as USD")
    return code


def clean_cents(value: int, what: str, *, allow_zero: bool = True) -> int:
    if value < 0:
        raise ValidationError(f"{what} cannot be negative")
    if value == 0 and not allow_zero:
        raise ValidationError(f"{what} must be more than zero")
    if value > MAX_CENTS:
        raise ValidationError(f"{what} is too large")
    return value


def basis_points(percent: float | None) -> int | None:
    """A percentage as whole basis points, or None. 20 % is 2000."""
    if percent is None:
        return None
    points = round(percent * 100)
    if not 0 <= points <= 10_000:
        raise ValidationError("a percentage is between 0 and 100")
    return points


def share(amount: int, points: int) -> int:
    """`points` basis points of `amount`, rounded half up."""
    return (amount * points + 5_000) // 10_000


def words(cents: int, currency: str = CURRENCY) -> str:
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{sign}{symbol}{whole:,}.{part:02d}"

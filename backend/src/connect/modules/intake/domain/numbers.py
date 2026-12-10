"""Intake's numbers: what each one means, in one plain sentence, and the code that works
them out from counts the database already added up.

Nothing here reads storage. The counts come from `application/numbers.py`; this file
turns them into shares, buckets and money, and says why a payer turned a prior
authorization down, by keyword rules, never by a model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args

from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import FeeLine, price

# ---- what each number means ---------------------------------------------------------

MEANS: dict[str, str] = {
    "faxes_received": (
        "Faxes that arrived by email or were added by hand in the period. A fax split into "
        "parts counts once."
    ),
    "pages": "Pages in the faxes received in the period, as the fax is now.",
    "fax_kinds": (
        "What each order opened in the period came in as, and the faxes that could not be "
        "read, were rejected or were set aside as copies."
    ),
    "document_kinds": "Documents the Document Sorter named on the orders opened in the period.",
    "eligibility": (
        "Eligibility checks Intake ran in the period, by payer and by week. An issue is an "
        "answer that was not active coverage, or a check a person had to finish."
    ),
    "stage_times": (
        "How long orders stayed at each step before moving on, for stays that ended in the "
        "period. The middle value and the value 9 in 10 stays are under."
    ),
    "pipeline": (
        "In the period: faxes received, faxes read and sorted, orders opened, orders with an "
        "order record, and orders finished."
    ),
    "turnaround": (
        "Hours from the fax arriving to the order being finished, for orders finished in "
        "the period."
    ),
    "exception_rate": (
        "Share of the faxes received in the period that could not be read or were rejected."
    ),
    "ready_days": (
        "Days from the fax arriving to the order first reaching Schedule, ready to ship, "
        "for orders that reached it in the period."
    ),
    "touchless": (
        "Share of the orders finished in the period that never raised a Needs you item for "
        "a person."
    ),
    "first_time_approval": (
        "Share of first prior authorization requests sent in the period and decided that "
        "the payer approved."
    ),
    "revenue_waiting": (
        "An estimate: the fee schedule value of open orders now waiting at documents, "
        "eligibility or prior authorization. Items with no fee schedule line add nothing."
    ),
    "sources": (
        "For each ordering doctor, the orders opened in the period and the share that had "
        "to wait for documents."
    ),
    "stuck": "Open orders now, by how many days they have waited at the step they are at.",
    "orders_now": "Every open order now: where it is and how long it has waited there.",
    "payers": (
        "For each payer: prior authorizations sent in the period, the share approved and "
        "denied, the middle number of days to a decision, and eligibility issues."
    ),
    "rejections": (
        "Why payers denied the prior authorizations sent in the period, sorted by keyword "
        "rules on the payer's words. Words no rule knows go to Other."
    ),
}
"""Each number's meaning, shown beside it so nobody misreads it."""


def percent(part: int, whole: int) -> int | None:
    """`part` of `whole` as a whole percent. None when there is nothing to divide by."""
    if whole <= 0:
        return None
    return round(100 * part / whole)


# ---- why a prior authorization was denied -------------------------------------------

Rejection = Literal["missing_notes", "not_necessary", "wrong_form", "same_similar", "other"]
REJECTIONS: tuple[Rejection, ...] = get_args(Rejection)
REJECTION_LABEL: dict[Rejection, str] = {
    "missing_notes": "Missing notes or records",
    "not_necessary": "Not medically necessary",
    "wrong_form": "Wrong form or code",
    "same_similar": "Same or similar equipment",
    "other": "Other",
}

_RULES: tuple[tuple[Rejection, tuple[str, ...]], ...] = (
    # Most specific first: a denial naming same or similar equipment is that, whatever
    # else it says.
    (
        "same_similar",
        (
            r"same or similar",
            r"same/similar",
            r"similar equipment",
            r"duplicate",
            r"already (has|have|received|owns|issued)",
            r"useful lifetime",
        ),
    ),
    (
        "wrong_form",
        (
            r"wrong (form|code)",
            r"(invalid|incorrect) (form|code|hcpcs|cpt|modifier|diagnosis)",
            r"(hcpcs|cpt|procedure|billing) code",
            r"modifier",
            r"coding",
            r"not (a )?valid code",
        ),
    ),
    (
        "missing_notes",
        (
            r"missing",
            r"not (received|submitted|provided|included|attached)",
            r"insufficient",
            r"incomplete",
            r"no (documentation|records|notes|clinical)",
            r"lack of",
            r"absent",
            r"face[ -]to[ -]face",
        ),
    ),
    (
        "not_necessary",
        (
            r"medically necessary",
            r"medical necessity",
            r"criteria (not|were not|was not) met",
            r"does not meet",
            r"did not meet",
            r"not (indicated|necessary)",
        ),
    ),
)
_COMPILED: tuple[tuple[Rejection, tuple[re.Pattern[str], ...]], ...] = tuple(
    (bucket, tuple(re.compile(rf"\b{rule}\b") for rule in rules)) for bucket, rules in _RULES
)


def rejection_of(reason: str) -> Rejection:
    """Which of the five reasons a payer's denial words are, by the first rule that
    matches. Empty or unknown words are Other. Code decides; no model is asked."""
    words = " ".join(reason.lower().split())
    if not words:
        return "other"
    for bucket, rules in _COMPILED:
        if any(rule.search(words) for rule in rules):
            return bucket
    return "other"


# ---- how long an open order has waited ----------------------------------------------

AGES: tuple[tuple[str, int, int | None], ...] = (
    ("0-2 days", 0, 2),
    ("3-5 days", 3, 5),
    ("6-10 days", 6, 10),
    ("More than 10 days", 11, None),
)


def age_bucket(days: int) -> str:
    """The bucket of an open order that has waited `days` whole days at its step."""
    for label, low, high in AGES:
        if days >= low and (high is None or days <= high):
            return label
    return AGES[0][0]


def by_age(days: Iterable[int]) -> list[tuple[str, int]]:
    """Every bucket in order, with how many orders are in it. Empty buckets show 0."""
    counts = dict.fromkeys((label for label, _low, _high in AGES), 0)
    for value in days:
        counts[age_bucket(value)] += 1
    return list(counts.items())


# ---- the value of an order ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Value:
    cents: int
    """The fee schedule value of the items that have a line."""
    priced: bool
    """False when no item had a fee schedule line."""


def order_value(
    items: Sequence[OrderItem], payer_id: str, on: str, lines: Sequence[FeeLine]
) -> Value:
    """The fee schedule value of an order's items for its payer on a day: the charge times
    the units, for each item with a line. An estimate; the claim is not this."""
    priced = price(items, payer_id, on, lines)
    known = [item for item in priced if item.charge_cents is not None]
    return Value(sum((item.charge_cents or 0) * max(1, item.units) for item in known), bool(known))


# ---- usage, as Intake could be priced by it ------------------------------------------

Unit = Literal[
    "faxes_received",
    "pages_read",
    "orders_created",
    "eligibility_checks",
    "authorization_requests",
    "outgoing_faxes",
    "patient_messages",
    "ai_calls",
]
UNITS: tuple[Unit, ...] = get_args(Unit)
UNIT_LABEL: dict[Unit, str] = {
    "faxes_received": "Faxes received",
    "pages_read": "Pages read",
    "orders_created": "New orders created",
    "eligibility_checks": "Eligibility checks run",
    "authorization_requests": "Prior authorization requests submitted",
    "outgoing_faxes": "Faxes sent",
    "patient_messages": "Patient messages sent",
    "ai_calls": "AI phone calls",
}
UNIT_MEANS: dict[Unit, str] = {
    "faxes_received": "Faxes that arrived or were added by hand. A split fax counts once.",
    "pages_read": "Pages of those faxes, as each fax is now.",
    "orders_created": "Orders Intake created in the order records.",
    "eligibility_checks": "Eligibility checks Intake asked for, not simulated ones.",
    "authorization_requests": (
        "Prior authorization requests Intake submitted. A request counts once, on the day "
        "it was first submitted."
    ),
    "outgoing_faxes": "Faxes Intake sent to doctors and payers.",
    "patient_messages": "Texts and emails Intake sent to patients.",
    "ai_calls": "Phone calls made by AI. Zero until the voice employee exists.",
}


@dataclass(frozen=True, slots=True)
class UsageDay:
    day: date
    counts: Mapping[Unit, int]

    def count(self, unit: Unit) -> int:
        return self.counts.get(unit, 0)


def usage_days(
    rows: Iterable[tuple[date, str, int]], start: date, end: date
) -> tuple[UsageDay, ...]:
    """One line per day from `start` to `end` inclusive, every unit on each, from counts by
    day and unit. Counts for the same day and unit add; unknown units and days outside the
    range are left out. The same rows always give the same days."""
    known = frozenset(UNITS)
    found: dict[date, dict[Unit, int]] = {}
    for day, unit, count in rows:
        if unit not in known or not start <= day <= end:
            continue
        key: Unit = next(u for u in UNITS if u == unit)
        line = found.setdefault(day, {})
        line[key] = line.get(key, 0) + max(0, int(count))
    days: list[UsageDay] = []
    day = start
    while day <= end:
        line = found.get(day, {})
        days.append(UsageDay(day, {unit: line.get(unit, 0) for unit in UNITS}))
        day = date.fromordinal(day.toordinal() + 1)
    return tuple(days)


def month_totals(days: Iterable[UsageDay]) -> tuple[tuple[str, dict[Unit, int]], ...]:
    """Each calendar month in the days (`YYYY-MM`), with every unit added up."""
    months: dict[str, dict[Unit, int]] = {}
    for line in days:
        month = months.setdefault(f"{line.day:%Y-%m}", dict.fromkeys(UNITS, 0))
        for unit in UNITS:
            month[unit] += line.count(unit)
    return tuple(sorted(months.items()))

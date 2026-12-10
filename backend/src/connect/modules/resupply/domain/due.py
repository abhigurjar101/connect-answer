"""When each item of an enrolment is next due. Pure code, no model.

An item is eligible a schedule's number of days after it was last delivered. The schedule
is the program's; a payer's own schedule (an approved rule set) can only make it later:
the later of the two wins, so an item is never due earlier than either allows. An item
that was never delivered is not due: the first delivery is an ordinary order. A date a
person or the contact set ("not now", a decline, the order a cycle made) can move it later,
never earlier. Items of one bundle share the latest of their dates. The contact is first
asked `lead_days` before.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from connect.modules.resupply.domain.enrolments import EnrolmentItem
from connect.modules.resupply.domain.programs import PayerSchedule, ProgramItem


@dataclass(frozen=True, slots=True)
class DueItem:
    code: str
    label: str
    last_delivered: date | None
    every_days: int
    """The days used: the program's, or the payer's when longer."""
    eligible_on: date | None
    """The first day it may be sent again; None when it was never delivered."""
    due_on: date | None
    """The eligible day, or a later day someone set."""
    quantity: int
    max_quantity: int
    payer_rule: bool = False
    """The payer's schedule decided the days or the most."""
    bundle: str = ""
    """Its bundle: items of one bundle share one date."""


def every_days(item: ProgramItem, payer: PayerSchedule | None) -> int:
    return max(item.every_days, payer.every_days) if payer is not None else item.every_days


def max_quantity(item: ProgramItem, payer: PayerSchedule | None) -> int:
    if payer is None or payer.max_quantity is None:
        return item.max_quantity
    return min(item.max_quantity, payer.max_quantity)


def due_item(
    item: ProgramItem,
    state: EnrolmentItem | None,
    last_delivered: date | None,
    payer: PayerSchedule | None,
) -> DueItem:
    days = every_days(item, payer)
    most = max_quantity(item, payer)
    eligible = last_delivered + timedelta(days=days) if last_delivered is not None else None
    due = eligible
    if due is not None and state is not None and state.not_before is not None:
        due = max(due, state.not_before)
    return DueItem(
        code=item.code,
        label=item.label,
        last_delivered=last_delivered,
        every_days=days,
        eligible_on=eligible,
        due_on=due,
        quantity=min(item.quantity, most),
        max_quantity=most,
        payer_rule=payer is not None and (days != item.every_days or most != item.max_quantity),
        bundle=item.bundle,
    )


def due_items(
    items: Sequence[ProgramItem],
    states: Sequence[EnrolmentItem],
    delivered: Mapping[str, date],
    payers: Mapping[str, PayerSchedule],
) -> list[DueItem]:
    """Every item of an enrolment with its dates, in the program's order."""
    by_code = {s.code: s for s in states}
    return bundled(
        [due_item(i, by_code.get(i.code), delivered.get(i.code), payers.get(i.code)) for i in items]
    )


def bundled(items: Sequence[DueItem]) -> list[DueItem]:
    """Items of one bundle share one date: the latest of their dates, so none is ever sent
    earlier than it may be. An item never delivered keeps no date."""
    latest: dict[str, date] = {}
    for item in items:
        if item.bundle and item.due_on is not None:
            latest[item.bundle] = max(item.due_on, latest.get(item.bundle, item.due_on))
    return [
        replace(item, due_on=latest[item.bundle])
        if item.bundle in latest and item.due_on is not None
        else item
        for item in items
    ]


def asks_by(item: DueItem, lead_days: int) -> date | None:
    """The first day the contact may be asked about the item."""
    return item.due_on - timedelta(days=lead_days) if item.due_on is not None else None


def due_now(items: Sequence[DueItem], today: date, lead_days: int) -> list[DueItem]:
    """The items to ask about today: those whose date is within the lead days."""
    found: list[DueItem] = []
    for item in items:
        first = asks_by(item, lead_days)
        if first is not None and first <= today:
            found.append(item)
    return found


def next_due(items: Sequence[DueItem]) -> date | None:
    dates = [i.due_on for i in items if i.due_on is not None]
    return min(dates) if dates else None

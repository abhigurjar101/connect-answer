"""The three-way match of a bill against its purchase order and what was received, and
the aging of what is owed. Pure code: the service gives it the records.

A bill line matches when it names a line of the bill's purchase order, the quantity
billed for that line on every bill not void (this one included) is no more than what was
received plus the quantity tolerance, and its price is no more than the ordered price
plus the price tolerances. Anything else is an issue, in words a person can act on.
Tolerances only ever allow more than ordered within limits; a lower price always matches.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from connect.modules.payables.domain.records import Bill, PoLine, PurchaseOrder, Settings

BUCKETS: tuple[str, ...] = ("current", "days_1_30", "days_31_60", "days_61_90", "days_over_90")


def _money(minor: int) -> str:
    return f"{minor / 100:,.2f}"


def match(
    bill: Bill,
    po: PurchaseOrder | None,
    billed_elsewhere: Mapping[UUID, int],
    settings: Settings,
) -> list[str]:
    """What is wrong, line by line; an empty list is a match. `billed_elsewhere` is the
    quantity of each purchase order line on the vendor's other bills that are not void."""
    if po is None:
        return ["the bill names no purchase order"]
    issues: list[str] = []
    if po.vendor_id != bill.vendor_id:
        issues.append("the purchase order is another vendor's")
    if po.currency != bill.currency:
        issues.append(f"the bill is in {bill.currency}, the purchase order in {po.currency}")
    lines: dict[UUID, PoLine] = {line.id: line for line in po.lines}
    billed: dict[UUID, int] = {}
    for line in bill.lines:
        ordered = lines.get(line.po_line_id) if line.po_line_id else None
        if ordered is None:
            issues.append(f"line {line.line_no} is not on purchase order {po.number}")
            continue
        billed[ordered.id] = billed.get(ordered.id, 0) + line.quantity
        most = (
            ordered.unit_cost
            + ordered.unit_cost * settings.price_tolerance_percent // 100
            + settings.price_tolerance_amount
        )
        if line.unit_cost > most:
            issues.append(
                f"line {line.line_no} costs {_money(line.unit_cost)} each;"
                f" {_money(ordered.unit_cost)} was ordered"
            )
    for po_line_id, quantity in billed.items():
        ordered = lines[po_line_id]
        total = quantity + billed_elsewhere.get(po_line_id, 0)
        allowed = ordered.received + ordered.received * settings.quantity_tolerance_percent // 100
        if total > allowed:
            issues.append(
                f"order line {ordered.line_no} is billed for {total}; {ordered.received}"
                " were received"
            )
    return issues


@dataclass(frozen=True, slots=True)
class OpenBill:
    bill_id: UUID
    vendor_id: UUID
    due_date: date
    balance: int


def bucket_of(due_date: date, as_of: date) -> str:
    late = (as_of - due_date).days
    if late <= 0:
        return "current"
    if late <= 30:
        return "days_1_30"
    if late <= 60:
        return "days_31_60"
    if late <= 90:
        return "days_61_90"
    return "days_over_90"


def aging(bills: Sequence[OpenBill], as_of: date) -> dict[UUID, dict[str, int]]:
    """By vendor, the open balance of bills in each bucket of days past due."""
    found: dict[UUID, dict[str, int]] = {}
    for bill in bills:
        if bill.balance == 0:
            continue
        row = found.setdefault(bill.vendor_id, dict.fromkeys(BUCKETS, 0))
        row[bucket_of(bill.due_date, as_of)] += bill.balance
    return found

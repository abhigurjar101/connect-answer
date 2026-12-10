"""What a person does to a whole order besides changing it: copy it, split items off into
a child order, make a pickup or exchange order from a completed one, approve it, and the
limits of doing one thing to many orders at once.

A split child is numbered from the first order of its family: `ORD-000042-1`, `-2`, and so
on, counted on that first order, so splitting a child again carries on the same series. A
pickup or exchange order is made from a completed order, whose equipment the contact has.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from connect.modules.orders.domain.orders import (
    MAX_REASON,
    Item,
    MadeFrom,
    Order,
    OrderPurpose,
)
from connect.platform.common.errors import ConflictError, ValidationError

MAX_BULK = 100
"""The most orders one bulk action changes."""

MAX_APPROVAL_NOTE = 500

Decision = Literal["approve", "reject"]

PickupKind = Literal["pickup", "exchange"]


def child_number(base: str, count: int) -> str:
    """The number of the `count`th child split from the order numbered `base`."""
    return f"{base}-{count}"


def family_root(order: Order) -> UUID:
    """The first order of the family: a split child points at it, any other order is it."""
    if order.made_from == "split" and order.from_order_id is not None:
        return order.from_order_id
    return order.id


def items_to_split(order: Order, item_ids: Sequence[UUID]) -> tuple[Item, ...]:
    """The items that leave the order. Each must be on it, and one must stay."""
    if order.closed:
        raise ConflictError("a completed or cancelled order is not split")
    wanted = list(dict.fromkeys(item_ids))
    if not wanted:
        raise ValidationError("choose the items that go to the new order")
    by_id = {item.id: item for item in order.items}
    if any(item_id not in by_id for item_id in wanted):
        raise ValidationError("an item chosen is not on this order")
    if len(wanted) >= len(order.items):
        raise ValidationError("leave at least one item on the order")
    return tuple(by_id[item_id] for item_id in wanted)


def items_to_pick_up(order: Order, item_ids: Sequence[UUID]) -> tuple[Item, ...]:
    """The items a pickup or exchange order takes back: those chosen, or every item."""
    if order.status != "done":
        raise ConflictError("a pickup or exchange is made from a completed order")
    if order.purpose == "pickup":
        raise ConflictError("a pickup order has nothing left to pick up")
    by_id = {item.id: item for item in order.items}
    wanted = list(dict.fromkeys(item_ids)) or list(by_id)
    if not wanted:
        raise ValidationError("the order has no items to pick up")
    if any(item_id not in by_id for item_id in wanted):
        raise ValidationError("an item chosen is not on this order")
    return tuple(by_id[item_id] for item_id in wanted)


def purpose_for(kind: PickupKind) -> OrderPurpose:
    return "pickup" if kind == "pickup" else "exchange"


def made_from_for(kind: PickupKind) -> MadeFrom:
    return "pickup" if kind == "pickup" else "exchange"


def pickup_kind(value: object) -> PickupKind:
    if value == "pickup":
        return "pickup"
    if value == "exchange":
        return "exchange"
    raise ValidationError("choose a pickup or an exchange")


def decision_of(value: object) -> Decision:
    if value == "approve":
        return "approve"
    if value == "reject":
        return "reject"
    raise ValidationError("approve or reject the order")


def check_decision(order: Order, decision: Decision, note: str) -> str:
    """The note, cleaned, when the order waits for a decision. A rejection needs a reason;
    a rejected order can be approved later, an approved one is final."""
    if order.approval == "":
        raise ConflictError("this order needs no approval")
    if order.approval == "approved":
        raise ConflictError("this order is approved already")
    if order.closed:
        raise ConflictError("a completed or cancelled order is not approved")
    cleaned = " ".join(note.split())
    if len(cleaned) > MAX_APPROVAL_NOTE:
        raise ValidationError(f"the note can be at most {MAX_APPROVAL_NOTE} characters")
    if decision == "reject" and not cleaned:
        raise ValidationError("say why the order is rejected")
    return cleaned


def approval_refusal(order: Order) -> str:
    """Why the order may not be completed yet, or empty when its approval allows it."""
    if order.approval == "pending":
        return "the order waits for approval"
    if order.approval == "rejected":
        return "the order's approval was rejected; approve it first"
    return ""


def bulk_ids(order_ids: Sequence[UUID]) -> tuple[UUID, ...]:
    """Each order once, at least one and at most `MAX_BULK`."""
    found = tuple(dict.fromkeys(order_ids))
    if not found:
        raise ValidationError("choose at least one order")
    if len(found) > MAX_BULK:
        raise ValidationError(f"choose at most {MAX_BULK} orders at a time")
    return found


def clean_reason(text: str) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) > MAX_REASON:
        raise ValidationError(f"the reason can be at most {MAX_REASON} characters")
    return cleaned

"""How an order reaches its contact: the stock held for its items, and its delivery.

Stock is kept by the shared `inventory` module; orders holds it for an item, gives it back
and has it consumed through its `Stock` port, and never reads inventory's tables. An order
has one delivery: planned by a method (a courier appointment, a shipment, a pickup or
another way), then delivered once. Delivering consumes the stock held for the order;
cancelling the order gives it back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

DeliveryMethod = Literal["courier", "shipment", "pickup", "other"]
DELIVERY_METHODS: tuple[DeliveryMethod, ...] = get_args(DeliveryMethod)
DeliveryStatus = Literal["planned", "delivered"]
MAX_NOTE = 500


def method_of(value: str) -> DeliveryMethod:
    for method in DELIVERY_METHODS:
        if method == value:
            return method
    raise ValidationError("deliver by courier, shipment, pickup or another way")


def clean_note(text: str) -> str:
    note = " ".join(text.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return note


@dataclass(frozen=True, slots=True)
class StockHold:
    """Stock held for one order item, as inventory reports it."""

    order_item_id: UUID
    item_id: UUID
    location_id: UUID
    quantity: int
    status: str
    """held, consumed or released."""
    lot_id: UUID | None = None
    serial_id: UUID | None = None


def swapped_units(
    exchange_items: Sequence[tuple[str, int]],
    source_items: Mapping[UUID, str],
    source_holds: Sequence[StockHold],
) -> list[tuple[UUID, UUID]]:
    """The serial units an exchange takes back: for each item code exchanged, as many of
    the units delivered on the order it came from (consumed, with a serial) as it
    exchanges, oldest first. Each is a serial id and the location it left from."""
    wanted: dict[str, int] = {}
    for code, quantity in exchange_items:
        wanted[code] = wanted.get(code, 0) + quantity
    out: list[tuple[UUID, UUID]] = []
    for hold in source_holds:
        if hold.status != "consumed" or hold.serial_id is None:
            continue
        code = source_items.get(hold.order_item_id, "")
        if wanted.get(code, 0) <= 0:
            continue
        wanted[code] -= 1
        out.append((hold.serial_id, hold.location_id))
    return out


@dataclass(frozen=True, slots=True)
class Delivery:
    tenant_id: UUID
    order_id: UUID
    method: DeliveryMethod
    status: DeliveryStatus
    planned_at: datetime
    updated_at: datetime
    appointment_id: UUID | None = None
    """For a courier: the delivery appointment, kept by `scheduling`."""
    shipment_id: UUID | None = None
    """For a shipment: the shipment, kept by orders."""
    proof_document_id: UUID | None = None
    """The signed delivery ticket or the carrier's proof, kept by `documents`."""
    note: str = ""
    planned_by: UUID | None = None
    delivered_at: datetime | None = None
    delivered_by: UUID | None = None
    by_module: str = ""

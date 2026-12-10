"""Two-step transfers, par levels, restock suggestions, an item's figures and the change
history of the catalog.

A transfer is requested (its stock is held at the source), shipped (the stock leaves the
source and is in transit, at no location) and received at the destination; or cancelled
while requested (the stock held is given back). What did not arrive is written off with a
reason when the transfer is received.

A par level is the least and the most of an item a person wants at one location. Below
the least, a restock suggestion says how many would bring it back to the most; a person
turns it into a transfer or a purchase order. Nothing is ordered or moved by itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.inventory.domain.stock import MAX_QUANTITY, Item
from connect.platform.common.errors import ConflictError, ValidationError

TransferStatus = Literal["requested", "shipped", "received", "cancelled"]
TRANSFER_STATUSES: tuple[TransferStatus, ...] = get_args(TransferStatus)
TRANSFER_MOVES: dict[TransferStatus, frozenset[TransferStatus]] = {
    "requested": frozenset({"shipped", "cancelled"}),
    "shipped": frozenset({"received"}),
    "received": frozenset(),
    "cancelled": frozenset(),
}
"""A shipped transfer is not cancelled: it is received, and what did not arrive is
written off with a reason."""
OPEN_TRANSFER: frozenset[TransferStatus] = frozenset({"requested", "shipped"})

ChangeKind = Literal["item", "location", "par_level"]
CHANGE_KINDS: tuple[ChangeKind, ...] = get_args(ChangeKind)
ChangeAction = Literal["added", "changed", "removed"]
CHANGE_ACTIONS: tuple[ChangeAction, ...] = get_args(ChangeAction)
MAX_TRANSFER_LINES = 100


def transfer_status_of(value: str) -> TransferStatus:
    for status in TRANSFER_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value[:30]} is not a transfer status")


def change_kind_of(value: str) -> ChangeKind:
    for kind in CHANGE_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{value[:30]} is not a kind of record")


def change_action_of(value: str) -> ChangeAction:
    for action in CHANGE_ACTIONS:
        if action == value:
            return action
    raise ValidationError(f"{value[:30]} is not a change")


def check_transfer_move(current: TransferStatus, to: TransferStatus) -> None:
    if to == current:
        raise ConflictError(f"the transfer is already {to}")
    if to not in TRANSFER_MOVES[current]:
        raise ConflictError(f"a transfer that is {current} cannot be made {to}")


@dataclass(frozen=True, slots=True)
class TransferLine:
    id: UUID
    line_no: int
    item_id: UUID
    quantity: int
    lot_id: UUID | None = None
    serials: tuple[str, ...] = ()
    """The serial numbers of the units moved, for a serialized item."""
    received: int = 0
    """How many arrived; the rest were written off when the transfer was received."""


@dataclass(frozen=True, slots=True)
class Transfer:
    """Stock moving from one location to another in two steps."""

    id: UUID
    tenant_id: UUID
    number: str
    from_location_id: UUID
    to_location_id: UUID
    status: TransferStatus
    created_at: datetime
    updated_at: datetime
    lines: tuple[TransferLine, ...] = ()
    note: str = ""
    tracking: str = ""
    """A carrier's tracking number or the vehicle carrying it, in words."""
    reason: str = ""
    """Why it was cancelled, or why some of it did not arrive."""
    requested_by: UUID | None = None
    shipped_at: datetime | None = None
    shipped_by: UUID | None = None
    received_at: datetime | None = None
    received_by: UUID | None = None
    cancelled_at: datetime | None = None
    cancelled_by: UUID | None = None
    by_module: str = ""
    kind: str = ""
    """The transfer type, a code of the client's `transfer_type` list; blank: none."""
    assigned_to: UUID | None = None
    """The scheduling resource (a driver or a vehicle) that is to carry it."""
    route_on: date | None = None
    """The day it is to be carried."""

    @property
    def units(self) -> int:
        return sum(line.quantity for line in self.lines)


@dataclass(frozen=True, slots=True)
class ParLevel:
    """The least and the most of an item wanted at one location."""

    id: UUID
    tenant_id: UUID
    item_id: UUID
    location_id: UUID
    minimum: int
    maximum: int
    created_at: datetime
    updated_at: datetime
    alerted_at: datetime | None = None
    """When a "Needs you" item was raised for it being below the least; cleared once it is
    back at or above it."""


def check_par(minimum: int, maximum: int) -> None:
    if not 0 <= minimum <= MAX_QUANTITY or not 1 <= maximum <= MAX_QUANTITY:
        raise ValidationError(f"a par level is 0 to {MAX_QUANTITY}, and the most at least 1")
    if maximum < minimum:
        raise ValidationError("the most is at least the least")


@dataclass(frozen=True, slots=True)
class Source:
    """A location that could send stock for a restock: what is available there above its
    own least."""

    location_id: UUID
    spare: int


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A par level below its least: how many to bring it back to the most. A person turns
    it into a transfer from a source, or a purchase order."""

    par: ParLevel
    item: Item
    available: int
    """Available at the location now."""
    inbound: int
    """On transfers to the location, requested or shipped."""
    quantity: int
    sources: tuple[Source, ...] = ()


def suggest(par: ParLevel, available: int, inbound: int) -> int:
    """How many to ask for: none while available and inbound reach the least; else enough
    to reach the most."""
    have = available + inbound
    if have >= par.minimum:
        return 0
    return max(0, par.maximum - have)


@dataclass(frozen=True, slots=True)
class Figures:
    """One item's figures across active locations."""

    item: Item
    on_hand: int = 0
    held_for_orders: int = 0
    held_for_transfers: int = 0
    in_transit: int = 0
    on_order: int = 0
    """Ordered from vendors on purchase orders approved or sent, not yet received."""
    on_rent: int = 0
    """Delivered on a rental that is still running."""

    @property
    def available(self) -> int:
        return self.on_hand - self.held_for_orders - self.held_for_transfers


@dataclass(frozen=True, slots=True)
class Change:
    """One change of a catalog record: what each field was and became. Only ever added."""

    id: UUID
    tenant_id: UUID
    record_kind: ChangeKind
    record_id: UUID
    at: datetime
    action: ChangeAction
    fields: Mapping[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    by_user: UUID | None = None
    by_module: str = ""


def differences(
    before: Mapping[str, object], after: Mapping[str, object]
) -> dict[str, tuple[str, str]]:
    """The fields whose value changed, as text."""

    def text(value: object) -> str:
        return "" if value is None else str(value)

    return {
        name: (text(before.get(name)), text(value))
        for name, value in after.items()
        if text(before.get(name)) != text(value)
    }

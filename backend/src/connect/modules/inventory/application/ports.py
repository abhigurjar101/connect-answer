"""What the inventory use cases need from storage and from the modules around them.

A branch is kept by `tenants` and a "Needs you" item by `workqueue`; what is on order is
asked of `payables` and which order items are on a running rental of `billing`. The host
wires each port, so inventory imports no other module. Orders reach inventory through a
port of their own; inventory never imports orders.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.inventory.domain.areas import ServiceArea
from connect.modules.inventory.domain.insight import Photo, PurchasingCounts
from connect.modules.inventory.domain.stock import (
    Allocation,
    Count,
    Item,
    Location,
    Lot,
    Movement,
    MovementKind,
    Serial,
    SerialStatus,
    Settings,
    Stock,
)
from connect.modules.inventory.domain.transfers import (
    Change,
    ChangeKind,
    ParLevel,
    Transfer,
    TransferStatus,
)


class InventoryStore(Protocol):
    # ---- items
    async def add_item(self, item: Item) -> None:
        """A code already used is refused (`ConflictError`)."""
        ...

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None: ...

    async def save_item(self, item: Item) -> None: ...

    async def items(
        self, tenant_id: UUID, *, search: str, active_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Item], int]:
        """By code, and how many fit in all."""
        ...

    # ---- locations
    async def add_location(self, location: Location) -> None:
        """A code already used is refused (`ConflictError`)."""
        ...

    async def get_location(self, tenant_id: UUID, location_id: UUID) -> Location | None: ...

    async def save_location(self, location: Location) -> None: ...

    async def locations(
        self, tenant_id: UUID, *, branch_id: UUID | None, active_only: bool
    ) -> builtins.list[Location]:
        """By code."""
        ...

    # ---- lots
    async def get_lot(self, tenant_id: UUID, lot_id: UUID) -> Lot | None: ...

    async def lot_by_number(self, tenant_id: UUID, item_id: UUID, number: str) -> Lot | None: ...

    async def add_lot(self, lot: Lot) -> None: ...

    async def save_lot(self, lot: Lot) -> None: ...

    async def lots(self, tenant_id: UUID, item_id: UUID) -> builtins.list[Lot]:
        """Soonest expiry first."""
        ...

    async def expiring_lots(self, tenant_id: UUID, by: date) -> builtins.list[Lot]:
        """Lots expiring by this day with stock on hand, not flagged yet."""
        ...

    # ---- stock
    async def lock_stock(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID, lot_id: UUID | None
    ) -> Stock:
        """The row, made at zero when there is none, held until the transaction ends."""
        ...

    async def save_stock(self, stock: Stock) -> None:
        """The database refuses on hand below zero and allocated above on hand."""
        ...

    async def stock(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Stock], int]:
        """Rows with stock on hand, by item and location."""
        ...

    async def sources(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID | None, today: date
    ) -> builtins.list[Stock]:
        """Rows with stock available at active locations, of lots not expired: the lot that
        expires first, then the location's code."""
        ...

    async def available(self, tenant_id: UUID, item_id: UUID) -> int:
        """On hand less allocated, at every active location."""
        ...

    async def reorder_levels(self, tenant_id: UUID) -> builtins.list[tuple[Item, int]]:
        """Every active item with a reorder point, and what is available of it."""
        ...

    # ---- serials
    async def add_serial(self, serial: Serial) -> None:
        """A serial number already on file for the item is refused (`ConflictError`)."""
        ...

    async def serial_by_number(self, tenant_id: UUID, item_id: UUID, serial: str) -> Serial | None:
        """Held until the transaction ends."""
        ...

    async def lock_serial(self, tenant_id: UUID, serial_id: UUID) -> Serial | None:
        """Held until the transaction ends."""
        ...

    async def save_serial(self, serial: Serial) -> None: ...

    async def serials(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        status: SerialStatus | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Serial], int]: ...

    async def free_serial(self, tenant_id: UUID, item_id: UUID, location_id: UUID) -> Serial | None:
        """One serial in stock at the location, held until the transaction ends."""
        ...

    # ---- movements
    async def add_movement(self, movement: Movement) -> None: ...

    async def movements(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        location_id: UUID | None,
        order_id: UUID | None,
        kind: MovementKind | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Movement], int]:
        """Newest first."""
        ...

    # ---- allocations
    async def add_allocation(self, allocation: Allocation) -> None: ...

    async def save_allocation(self, allocation: Allocation) -> None: ...

    async def allocations(
        self, tenant_id: UUID, order_id: UUID, *, held_only: bool
    ) -> builtins.list[Allocation]:
        """Oldest first; held only are locked until the transaction ends."""
        ...

    # ---- counts and settings
    async def add_count(self, count: Count) -> None: ...

    async def settings(self, tenant_id: UUID) -> Settings | None: ...

    async def save_settings(self, settings: Settings) -> None: ...

    # ---- numbers, figures ----------------------------------------------------------------
    async def next_number(self, tenant_id: UUID, series: str) -> int:
        """The next number of the series, from 1, never given twice."""
        ...

    async def stock_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        """On hand and allocated of each item, at active locations."""
        ...

    async def available_by_location(self, tenant_id: UUID, item_id: UUID) -> dict[UUID, int]:
        """What is available of the item at each active location that has some."""
        ...

    async def delivered_on(
        self, tenant_id: UUID, item_ids: Collection[UUID], order_item_ids: Collection[UUID]
    ) -> dict[UUID, int]:
        """How many units of each item were delivered for these order items and are not back:
        serial units delivered, and stock consumed for items without serial numbers."""
        ...

    # ---- transfers -----------------------------------------------------------------------
    async def add_transfer(self, transfer: Transfer) -> None: ...

    async def get_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None: ...

    async def lock_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None:
        """Held until the transaction ends."""
        ...

    async def save_transfer(self, transfer: Transfer) -> None:
        """The header and how many of each line arrived."""
        ...

    async def transfers(
        self,
        tenant_id: UUID,
        *,
        statuses: Collection[TransferStatus],
        location_id: UUID | None,
        item_id: UUID | None,
        search: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Transfer], int]:
        """Newest first. A location matches the source or the destination."""
        ...

    async def transfer_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        """Of each item: held at a source on requested transfers, and in transit on shipped
        ones."""
        ...

    async def inbound(self, tenant_id: UUID) -> dict[tuple[UUID, UUID], int]:
        """By item and destination: what is on requested or shipped transfers."""
        ...

    # ---- par levels ----------------------------------------------------------------------
    async def add_par(self, par: ParLevel) -> None:
        """A second par level of one item at one location is refused (`ConflictError`)."""
        ...

    async def get_par(self, tenant_id: UUID, par_id: UUID) -> ParLevel | None: ...

    async def par_for(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID
    ) -> ParLevel | None: ...

    async def save_par(self, par: ParLevel) -> None: ...

    async def remove_par(self, tenant_id: UUID, par_id: UUID) -> None: ...

    async def par_levels(
        self, tenant_id: UUID, *, item_id: UUID | None, location_id: UUID | None
    ) -> builtins.list[ParLevel]: ...

    # ---- change history ------------------------------------------------------------------
    async def add_change(self, change: Change) -> None: ...

    async def changes(
        self,
        tenant_id: UUID,
        kinds: Collection[ChangeKind],
        record_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Change], int]:
        """Newest first."""
        ...

    # ---- service areas -------------------------------------------------------------------
    async def add_area(self, area: ServiceArea) -> None:
        """The same ZIP and city twice at one location is refused (`ConflictError`)."""
        ...

    async def get_area(self, tenant_id: UUID, area_id: UUID) -> ServiceArea | None: ...

    async def save_area(self, area: ServiceArea) -> None:
        """The same ZIP and city twice at one location is refused (`ConflictError`)."""
        ...

    async def remove_area(self, tenant_id: UUID, area_id: UUID) -> None: ...

    async def areas_of(self, tenant_id: UUID, location_id: UUID) -> builtins.list[ServiceArea]:
        """By ZIP, then city."""
        ...

    async def areas_for(self, tenant_id: UUID, postal_code: str) -> builtins.list[ServiceArea]:
        """Every area of this ZIP, at active locations."""
        ...

    # ---- the dashboard -------------------------------------------------------------------
    async def transfer_counts(self, tenant_id: UUID) -> dict[TransferStatus, int]: ...

    async def serial_counts(self, tenant_id: UUID) -> dict[SerialStatus, int]: ...

    async def stock_by_location(self, tenant_id: UUID) -> dict[UUID, tuple[int, int]]:
        """On hand and allocated at each active location with stock."""
        ...

    async def most_moved(
        self,
        tenant_id: UUID,
        since: datetime,
        kinds: Collection[MovementKind],
        limit: int,
        *,
        until: datetime | None = None,
    ) -> builtins.list[tuple[UUID, int, int]]:
        """Items by units moved since then (and before `until`, when given; movements of
        these kinds): item, units, how many movements; most first."""
        ...


class Photos(Protocol):
    """An item's photos, kept by `documents` as documents owned by the item."""

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        item_id: UUID,
        *,
        title: str,
        data: bytes,
        content_type: str,
    ) -> Photo: ...

    async def of_item(self, tenant_id: UUID, item_id: UUID) -> builtins.list[Photo]:
        """Its photos still in use, oldest first."""
        ...

    async def file(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> tuple[bytes, str]:
        """The bytes and their type. A photo of another item is not found."""
        ...

    async def remove(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> None:
        """Switch the photo's document off; it is never deleted."""
        ...


class Branches(Protocol):
    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool: ...


class WorkQueue(Protocol):
    """A "Needs you" item kept by `workqueue`."""

    async def raise_low_stock(self, item: Item, available: int, summary: str) -> None: ...

    async def raise_expiring(self, item: Item, lot: Lot, summary: str) -> None: ...

    async def raise_below_par(
        self, item: Item, location: Location, par: ParLevel, summary: str
    ) -> None: ...


class Purchasing(Protocol):
    """What is on order from vendors, kept by `payables`."""

    async def on_order(self, tenant_id: UUID, item_ids: Collection[UUID]) -> dict[UUID, int]:
        """Of each item: ordered on purchase orders approved, sent or partly received, less
        what was received."""
        ...

    async def counts(self, tenant_id: UUID) -> PurchasingCounts:
        """Active vendors, open purchase orders and direct purchases not yet received."""
        ...


class Rentals(Protocol):
    """Which order items are on a rental still running, kept by `billing`."""

    async def running(self, tenant_id: UUID) -> set[UUID]: ...

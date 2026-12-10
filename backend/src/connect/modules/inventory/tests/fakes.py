"""In-memory stand-ins for inventory's ports. The store refuses on hand below zero and
allocated above on hand, as the database's checks do."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime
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
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow

Place = tuple[UUID, UUID, UUID, UUID | None]


@dataclass
class MemoryInventoryStore:
    items_by_id: dict[UUID, Item] = field(default_factory=dict[UUID, Item])
    locations_by_id: dict[UUID, Location] = field(default_factory=dict[UUID, Location])
    lots_by_id: dict[UUID, Lot] = field(default_factory=dict[UUID, Lot])
    rows: dict[Place, Stock] = field(default_factory=dict[Place, Stock])
    units: dict[UUID, Serial] = field(default_factory=dict[UUID, Serial])
    lines: list[Movement] = field(default_factory=list[Movement])
    held: dict[UUID, Allocation] = field(default_factory=dict[UUID, Allocation])
    counts: list[Count] = field(default_factory=list[Count])
    saved: dict[UUID, Settings] = field(default_factory=dict[UUID, Settings])
    counters: dict[tuple[UUID, str], int] = field(default_factory=dict[tuple[UUID, str], int])
    moves: dict[UUID, Transfer] = field(default_factory=dict[UUID, Transfer])
    pars: dict[UUID, ParLevel] = field(default_factory=dict[UUID, ParLevel])
    history: list[Change] = field(default_factory=list[Change])
    service_areas: dict[UUID, ServiceArea] = field(default_factory=dict[UUID, ServiceArea])

    async def next_number(self, tenant_id: UUID, series: str) -> int:
        key = (tenant_id, series)
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def _active(self, location_id: UUID) -> bool:
        return self.locations_by_id[location_id].active

    async def stock_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        found: dict[UUID, tuple[int, int]] = {}
        for s in self.rows.values():
            if s.tenant_id == tenant_id and s.item_id in item_ids and self._active(s.location_id):
                on, held = found.get(s.item_id, (0, 0))
                found[s.item_id] = (on + s.on_hand, held + s.allocated)
        return found

    async def available_by_location(self, tenant_id: UUID, item_id: UUID) -> dict[UUID, int]:
        found: dict[UUID, int] = {}
        for s in self.rows.values():
            if s.tenant_id == tenant_id and s.item_id == item_id and self._active(s.location_id):
                found[s.location_id] = found.get(s.location_id, 0) + s.available
        return {k: v for k, v in found.items() if v > 0}

    async def delivered_on(
        self, tenant_id: UUID, item_ids: Collection[UUID], order_item_ids: Collection[UUID]
    ) -> dict[UUID, int]:
        found: dict[UUID, int] = {}
        for u in self.units.values():
            if (
                u.item_id in item_ids
                and u.status == "delivered"
                and u.order_item_id in order_item_ids
            ):
                found[u.item_id] = found.get(u.item_id, 0) + 1
        for a in self.held.values():
            if (
                a.item_id in item_ids
                and a.status == "consumed"
                and a.serial_id is None
                and a.order_item_id in order_item_ids
            ):
                found[a.item_id] = found.get(a.item_id, 0) + a.quantity
        return found

    async def add_transfer(self, transfer: Transfer) -> None:
        self.moves[transfer.id] = transfer

    async def get_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None:
        found = self.moves.get(transfer_id)
        return found if found and found.tenant_id == tenant_id else None

    async def lock_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None:
        return await self.get_transfer(tenant_id, transfer_id)

    async def save_transfer(self, transfer: Transfer) -> None:
        self.moves[transfer.id] = transfer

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
    ) -> tuple[list[Transfer], int]:
        found = sorted(
            (
                t
                for t in self.moves.values()
                if t.tenant_id == tenant_id
                and (not statuses or t.status in statuses)
                and (location_id is None or location_id in (t.from_location_id, t.to_location_id))
                and (item_id is None or any(line.item_id == item_id for line in t.lines))
                and (not search or search.lower() in f"{t.number} {t.note}".lower())
            ),
            key=lambda t: t.number,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def transfer_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        found: dict[UUID, tuple[int, int]] = {}
        for t in self.moves.values():
            if t.tenant_id != tenant_id or t.status not in ("requested", "shipped"):
                continue
            for line in t.lines:
                if line.item_id in item_ids:
                    held, moving = found.get(line.item_id, (0, 0))
                    if t.status == "requested":
                        held += line.quantity
                    else:
                        moving += line.quantity
                    found[line.item_id] = (held, moving)
        return found

    async def inbound(self, tenant_id: UUID) -> dict[tuple[UUID, UUID], int]:
        found: dict[tuple[UUID, UUID], int] = {}
        for t in self.moves.values():
            if t.tenant_id == tenant_id and t.status in ("requested", "shipped"):
                for line in t.lines:
                    key = (line.item_id, t.to_location_id)
                    found[key] = found.get(key, 0) + line.quantity
        return found

    async def add_par(self, par: ParLevel) -> None:
        if any(
            p.item_id == par.item_id and p.location_id == par.location_id
            for p in self.pars.values()
        ):
            raise ConflictError("the item already has a par level there")
        self.pars[par.id] = par

    async def get_par(self, tenant_id: UUID, par_id: UUID) -> ParLevel | None:
        found = self.pars.get(par_id)
        return found if found and found.tenant_id == tenant_id else None

    async def par_for(self, tenant_id: UUID, item_id: UUID, location_id: UUID) -> ParLevel | None:
        return next(
            (
                p
                for p in self.pars.values()
                if p.tenant_id == tenant_id
                and p.item_id == item_id
                and p.location_id == location_id
            ),
            None,
        )

    async def save_par(self, par: ParLevel) -> None:
        self.pars[par.id] = par

    async def remove_par(self, tenant_id: UUID, par_id: UUID) -> None:
        self.pars.pop(par_id, None)

    async def par_levels(
        self, tenant_id: UUID, *, item_id: UUID | None, location_id: UUID | None
    ) -> list[ParLevel]:
        return [
            p
            for p in self.pars.values()
            if p.tenant_id == tenant_id
            and (item_id is None or p.item_id == item_id)
            and (location_id is None or p.location_id == location_id)
        ]

    async def add_change(self, change: Change) -> None:
        self.history.append(change)

    async def changes(
        self,
        tenant_id: UUID,
        kinds: Collection[ChangeKind],
        record_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[Change], int]:
        found = [
            c
            for c in reversed(self.history)
            if c.tenant_id == tenant_id and c.record_kind in kinds and c.record_id == record_id
        ]
        return found[offset : offset + limit], len(found)

    async def add_item(self, item: Item) -> None:
        if any(
            i.tenant_id == item.tenant_id and i.code == item.code for i in self.items_by_id.values()
        ):
            raise ConflictError(f"the code {item.code} is already used")
        self.items_by_id[item.id] = item

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        found = self.items_by_id.get(item_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_item(self, item: Item) -> None:
        self.items_by_id[item.id] = item

    async def items(
        self, tenant_id: UUID, *, search: str, active_only: bool, limit: int, offset: int
    ) -> tuple[list[Item], int]:
        found = sorted(
            (
                i
                for i in self.items_by_id.values()
                if i.tenant_id == tenant_id
                and (i.active or not active_only)
                and (not search or search.lower() in f"{i.code} {i.name}".lower())
            ),
            key=lambda i: i.code,
        )
        return found[offset : offset + limit], len(found)

    async def add_location(self, location: Location) -> None:
        if any(
            x.tenant_id == location.tenant_id and x.code == location.code
            for x in self.locations_by_id.values()
        ):
            raise ConflictError(f"the code {location.code} is already used")
        self.locations_by_id[location.id] = location

    async def get_location(self, tenant_id: UUID, location_id: UUID) -> Location | None:
        found = self.locations_by_id.get(location_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_location(self, location: Location) -> None:
        self.locations_by_id[location.id] = location

    async def locations(
        self, tenant_id: UUID, *, branch_id: UUID | None, active_only: bool
    ) -> list[Location]:
        return sorted(
            (
                x
                for x in self.locations_by_id.values()
                if x.tenant_id == tenant_id
                and (branch_id is None or x.branch_id == branch_id)
                and (x.active or not active_only)
            ),
            key=lambda x: x.code,
        )

    async def get_lot(self, tenant_id: UUID, lot_id: UUID) -> Lot | None:
        return self.lots_by_id.get(lot_id)

    async def lot_by_number(self, tenant_id: UUID, item_id: UUID, number: str) -> Lot | None:
        return next(
            (
                lot
                for lot in self.lots_by_id.values()
                if lot.tenant_id == tenant_id and lot.item_id == item_id and lot.number == number
            ),
            None,
        )

    async def add_lot(self, lot: Lot) -> None:
        self.lots_by_id[lot.id] = lot

    async def save_lot(self, lot: Lot) -> None:
        self.lots_by_id[lot.id] = lot

    async def lots(self, tenant_id: UUID, item_id: UUID) -> list[Lot]:
        return sorted(
            (lot for lot in self.lots_by_id.values() if lot.item_id == item_id),
            key=lambda lot: (lot.expires_on or date.max, lot.number),
        )

    async def expiring_lots(self, tenant_id: UUID, by: date) -> list[Lot]:
        stocked = {s.lot_id for s in self.rows.values() if s.on_hand > 0}
        return [
            lot
            for lot in self.lots_by_id.values()
            if lot.tenant_id == tenant_id
            and lot.expires_on is not None
            and lot.expires_on <= by
            and lot.expiry_alerted_at is None
            and lot.id in stocked
        ]

    async def lock_stock(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID, lot_id: UUID | None
    ) -> Stock:
        key = (tenant_id, item_id, location_id, lot_id)
        if key not in self.rows:
            self.rows[key] = Stock(tenant_id, item_id, location_id, 0, 0, utcnow(), lot_id)
        return self.rows[key]

    async def save_stock(self, stock: Stock) -> None:
        if stock.on_hand < 0 or stock.allocated < 0 or stock.allocated > stock.on_hand:
            raise ConflictError("stock cannot go below zero or below what is allocated")
        self.rows[(stock.tenant_id, stock.item_id, stock.location_id, stock.lot_id)] = stock

    async def stock(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Stock], int]:
        found = [
            s
            for s in self.rows.values()
            if s.tenant_id == tenant_id
            and s.on_hand > 0
            and (item_id is None or s.item_id == item_id)
            and (location_id is None or s.location_id == location_id)
        ]
        return found[offset : offset + limit], len(found)

    def _expiry(self, stock: Stock) -> date:
        lot = self.lots_by_id.get(stock.lot_id) if stock.lot_id else None
        return lot.expires_on if lot and lot.expires_on else date.max

    async def sources(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID | None, today: date
    ) -> list[Stock]:
        found = [
            s
            for s in self.rows.values()
            if s.tenant_id == tenant_id
            and s.item_id == item_id
            and s.available > 0
            and self.locations_by_id[s.location_id].active
            and (location_id is None or s.location_id == location_id)
            and self._expiry(s) >= today
        ]
        return sorted(
            found, key=lambda s: (self._expiry(s), self.locations_by_id[s.location_id].code)
        )

    async def available(self, tenant_id: UUID, item_id: UUID) -> int:
        return sum(
            s.available
            for s in self.rows.values()
            if s.item_id == item_id and self.locations_by_id[s.location_id].active
        )

    async def reorder_levels(self, tenant_id: UUID) -> list[tuple[Item, int]]:
        return [
            (i, await self.available(tenant_id, i.id))
            for i in sorted(self.items_by_id.values(), key=lambda i: i.code)
            if i.tenant_id == tenant_id and i.active and i.reorder_point > 0
        ]

    async def add_serial(self, serial: Serial) -> None:
        self.units[serial.id] = serial

    async def serial_by_number(self, tenant_id: UUID, item_id: UUID, serial: str) -> Serial | None:
        return next(
            (
                u
                for u in self.units.values()
                if u.tenant_id == tenant_id and u.item_id == item_id and u.serial == serial
            ),
            None,
        )

    async def lock_serial(self, tenant_id: UUID, serial_id: UUID) -> Serial | None:
        found = self.units.get(serial_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_serial(self, serial: Serial) -> None:
        if (serial.status in ("in_stock", "allocated")) != (serial.location_id is not None):
            raise ConflictError("a serial is in one place while in stock")
        self.units[serial.id] = serial

    async def serials(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        status: SerialStatus | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Serial], int]:
        found = sorted(
            (
                u
                for u in self.units.values()
                if u.tenant_id == tenant_id
                and (item_id is None or u.item_id == item_id)
                and (status is None or u.status == status)
                and (location_id is None or u.location_id == location_id)
            ),
            key=lambda u: u.serial,
        )
        return found[offset : offset + limit], len(found)

    async def free_serial(self, tenant_id: UUID, item_id: UUID, location_id: UUID) -> Serial | None:
        return next(
            (
                u
                for u in sorted(self.units.values(), key=lambda u: u.serial)
                if u.item_id == item_id and u.location_id == location_id and u.status == "in_stock"
            ),
            None,
        )

    async def add_movement(self, movement: Movement) -> None:
        self.lines.append(movement)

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
    ) -> tuple[list[Movement], int]:
        found = [
            m
            for m in reversed(self.lines)
            if m.tenant_id == tenant_id
            and (item_id is None or m.item_id == item_id)
            and (order_id is None or m.order_id == order_id)
            and (kind is None or m.kind == kind)
            and (location_id is None or location_id in (m.from_location_id, m.to_location_id))
        ]
        return found[offset : offset + limit], len(found)

    async def add_allocation(self, allocation: Allocation) -> None:
        self.held[allocation.id] = allocation

    async def save_allocation(self, allocation: Allocation) -> None:
        self.held[allocation.id] = allocation

    async def allocations(
        self, tenant_id: UUID, order_id: UUID, *, held_only: bool
    ) -> list[Allocation]:
        return [
            a
            for a in self.held.values()
            if a.tenant_id == tenant_id
            and a.order_id == order_id
            and (a.status == "held" or not held_only)
        ]

    async def add_count(self, count: Count) -> None:
        self.counts.append(count)

    async def settings(self, tenant_id: UUID) -> Settings | None:
        return self.saved.get(tenant_id)

    async def save_settings(self, settings: Settings) -> None:
        self.saved[settings.tenant_id] = settings

    # ---- service areas
    async def add_area(self, area: ServiceArea) -> None:
        for kept in self.service_areas.values():
            if (kept.tenant_id, kept.location_id, kept.postal_code, kept.city) == (
                area.tenant_id,
                area.location_id,
                area.postal_code,
                area.city,
            ):
                raise ConflictError(f"the location already serves {area.label}")
        self.service_areas[area.id] = area

    async def get_area(self, tenant_id: UUID, area_id: UUID) -> ServiceArea | None:
        found = self.service_areas.get(area_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_area(self, area: ServiceArea) -> None:
        for kept in self.service_areas.values():
            if kept.id != area.id and (kept.location_id, kept.postal_code, kept.city) == (
                area.location_id,
                area.postal_code,
                area.city,
            ):
                raise ConflictError(f"the location already serves {area.label}")
        self.service_areas[area.id] = area

    async def remove_area(self, tenant_id: UUID, area_id: UUID) -> None:
        self.service_areas.pop(area_id, None)

    async def areas_of(self, tenant_id: UUID, location_id: UUID) -> list[ServiceArea]:
        return sorted(
            (
                a
                for a in self.service_areas.values()
                if a.tenant_id == tenant_id and a.location_id == location_id
            ),
            key=lambda a: (a.postal_code, a.city),
        )

    async def areas_for(self, tenant_id: UUID, postal_code: str) -> list[ServiceArea]:
        return [
            a
            for a in self.service_areas.values()
            if a.tenant_id == tenant_id
            and a.postal_code == postal_code
            and self.locations_by_id[a.location_id].active
        ]

    # ---- the dashboard
    async def transfer_counts(self, tenant_id: UUID) -> dict[TransferStatus, int]:
        found: dict[TransferStatus, int] = {}
        for t in self.moves.values():
            if t.tenant_id == tenant_id:
                found[t.status] = found.get(t.status, 0) + 1
        return found

    async def serial_counts(self, tenant_id: UUID) -> dict[SerialStatus, int]:
        found: dict[SerialStatus, int] = {}
        for u in self.units.values():
            if u.tenant_id == tenant_id:
                found[u.status] = found.get(u.status, 0) + 1
        return found

    async def stock_by_location(self, tenant_id: UUID) -> dict[UUID, tuple[int, int]]:
        found: dict[UUID, tuple[int, int]] = {}
        for row in self.rows.values():
            if row.tenant_id == tenant_id and self._active(row.location_id):
                on, held = found.get(row.location_id, (0, 0))
                found[row.location_id] = (on + row.on_hand, held + row.allocated)
        return {k: v for k, v in found.items() if v[0] > 0}

    async def most_moved(
        self,
        tenant_id: UUID,
        since: datetime,
        kinds: Collection[MovementKind],
        limit: int,
        *,
        until: datetime | None = None,
    ) -> list[tuple[UUID, int, int]]:
        found: dict[UUID, tuple[int, int]] = {}
        for m in self.lines:
            if until is not None and m.at >= until:
                continue
            if m.tenant_id == tenant_id and m.at >= since and m.kind in kinds:
                units, n = found.get(m.item_id, (0, 0))
                found[m.item_id] = (units + m.quantity, n + 1)
        ranked = sorted(found.items(), key=lambda kv: (-kv[1][0], str(kv[0])))
        return [(item, units, n) for item, (units, n) in ranked[:limit]]

    def on_hand(self, item_id: UUID, location_id: UUID) -> tuple[int, int]:
        rows = [
            s for s in self.rows.values() if s.item_id == item_id and s.location_id == location_id
        ]
        return sum(s.on_hand for s in rows), sum(s.allocated for s in rows)


@dataclass
class KnownBranches:
    known: set[UUID] = field(default_factory=set[UUID])

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        return branch_id in self.known


@dataclass
class RaisedItems:
    raised: list[str] = field(default_factory=list[str])

    async def raise_low_stock(self, item: Item, available: int, summary: str) -> None:
        self.raised.append(summary)

    async def raise_expiring(self, item: Item, lot: Lot, summary: str) -> None:
        self.raised.append(summary)

    async def raise_below_par(
        self, item: Item, location: Location, par: ParLevel, summary: str
    ) -> None:
        self.raised.append(summary)


@dataclass
class OnOrder:
    ordered: dict[UUID, int] = field(default_factory=dict[UUID, int])

    async def on_order(self, tenant_id: UUID, item_ids: Collection[UUID]) -> dict[UUID, int]:
        return {k: v for k, v in self.ordered.items() if k in item_ids}

    async def counts(self, tenant_id: UUID) -> PurchasingCounts:
        return PurchasingCounts(active_vendors=2, open_orders=len(self.ordered), open_purchases=1)


@dataclass
class RunningRentals:
    order_items: set[UUID] = field(default_factory=set[UUID])

    async def running(self, tenant_id: UUID) -> set[UUID]:
        return set(self.order_items)


@dataclass
class KeptPhotos:
    """Photos as `documents` would keep them: switched off, never deleted."""

    kept: dict[UUID, tuple[UUID, Photo, bytes, bool]] = field(
        default_factory=dict[UUID, tuple[UUID, Photo, bytes, bool]]
    )
    clock: list[int] = field(default_factory=lambda: [0])

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        item_id: UUID,
        *,
        title: str,
        data: bytes,
        content_type: str,
    ) -> Photo:
        from datetime import UTC, timedelta
        from uuid import uuid4

        self.clock[0] += 1
        photo = Photo(
            document_id=uuid4(),
            title=title,
            content_type=content_type,
            added_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=self.clock[0]),
            size_bytes=len(data),
            added_by=by,
        )
        self.kept[photo.document_id] = (item_id, photo, data, True)
        return photo

    async def of_item(self, tenant_id: UUID, item_id: UUID) -> list[Photo]:
        return sorted(
            (p for owner, p, _d, active in self.kept.values() if owner == item_id and active),
            key=lambda p: p.added_at,
        )

    async def file(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> tuple[bytes, str]:
        found = self.kept.get(document_id)
        if found is None or found[0] != item_id or not found[3]:
            raise NotFoundError("that photo is not on this item")
        return found[2], found[1].content_type

    async def remove(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> None:
        owner, photo, data, _active = self.kept[document_id]
        self.kept[document_id] = (owner, photo, data, False)

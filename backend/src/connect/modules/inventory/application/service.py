"""The inventory use cases: items, locations, and every change of stock as a movement.

Who may do it is decided before the call, by the route's permission or by the calling
module (orders, through its own port). Every call names the organization; a record of
another organization is answered as not found. Each change locks the stock rows it
touches, changes the quantities and adds its movement in one transaction; the database
refuses on hand below zero and allocated above on hand whatever the code does. Only
available stock (on hand less allocated) moves, is written off or is allocated.

A transfer holds its stock at the source when it is requested (the stock row's allocated,
a serial unit allocated to the transfer), takes it out of the source when it is shipped (in
transit, at no location) and puts it at the destination when it is received. Par levels
give restock suggestions a person turns into a transfer or a purchase order. Every change
of an item, a location or a par level is kept in the change history.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.inventory.application.ports import (
    Branches,
    InventoryStore,
    Photos,
    Purchasing,
    Rentals,
    WorkQueue,
)
from connect.modules.inventory.domain.areas import (
    MAX_AREAS_AT_ONCE,
    ServiceArea,
    check_daily_limit,
    check_window,
    clean_city,
    clean_region,
    clean_weekdays,
    clean_zip,
    ranked,
)
from connect.modules.inventory.domain.insight import (
    DASHBOARD_DAYS,
    MAX_PHOTOS,
    Dashboard,
    ItemActivity,
    LocationStock,
    Photo,
    check_photo,
)
from connect.modules.inventory.domain.location_details import (
    LocationDetails,
    clean_location_details,
)
from connect.modules.inventory.domain.stock import (
    MAX_SERIALS,
    Actor,
    Allocation,
    Count,
    CountLine,
    Item,
    ItemDetails,
    Location,
    LocationKind,
    Lot,
    Movement,
    MovementKind,
    Place,
    Serial,
    SerialStatus,
    Settings,
    Stock,
    check_item,
    check_quantity,
    check_settings,
    clean_asset_number,
    clean_code,
    clean_details,
    clean_name,
    clean_place,
    clean_reason,
    clean_serial,
    clean_text,
)
from connect.modules.inventory.domain.transfers import (
    MAX_TRANSFER_LINES,
    Change,
    ChangeAction,
    ChangeKind,
    Figures,
    ParLevel,
    Source,
    Suggestion,
    Transfer,
    TransferLine,
    TransferStatus,
    check_par,
    check_transfer_move,
    differences,
    suggest,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
LOW_STOCK = "inventory_low_stock"
LOT_EXPIRING = "inventory_lot_expiring"
BELOW_PAR = "inventory_below_par"
"""The kinds of "Needs you" item inventory raises."""
TRANSFER_SERIES = "transfer"
MOVED_KINDS: tuple[MovementKind, ...] = (
    "receive",
    "transfer",
    "transfer_out",
    "consume",
    "return",
    "adjust",
    "write_off",
)
"""The movements that count as an item moving on the dashboard (a two-step transfer is
counted once, as it leaves)."""


@dataclass(frozen=True, slots=True)
class TransferLineDraft:
    item_id: UUID
    quantity: int
    lot: str = ""
    serials: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ArrivalDraft:
    """What arrived of one line: a quantity, or the serial numbers that arrived."""

    line_id: UUID
    quantity: int
    serials: tuple[str, ...] = ()


def _item_fields(item: Item) -> dict[str, object]:
    return {
        "code": item.code,
        "name": item.name,
        "billing_code": item.billing_code,
        "manufacturer": item.manufacturer,
        "unit": item.unit,
        "serialized": item.serialized,
        "lot_tracked": item.lot_tracked,
        "reorder_point": item.reorder_point,
        "active": item.active,
        "unit_cost": item.unit_cost,
        "cost_currency": item.cost_currency,
        "purchase_unit": item.purchase_unit,
        "units_per_purchase": item.units_per_purchase,
        **_details_fields(item.details),
    }


def _details_fields(details: ItemDetails) -> dict[str, object]:
    return {
        "product_group": details.product_group,
        "product_category": details.product_category,
        "reference_id": details.reference_id,
        "retail_price": details.retail_price,
        "billing_unit": details.billing_unit,
        "billing_quantity": details.billing_quantity,
        "calculate_billing": details.calculate_billing,
        "reorder_quantity": details.reorder_quantity,
        "associated_items": ", ".join(str(i) for i in details.associated_item_ids),
        "maintenance_required": details.maintenance_required,
        "maintenance_frequency": details.maintenance_frequency,
        "description": details.description,
        "video_url": details.video_url,
        "video_description": details.video_description,
    }


def _location_fields(location: Location) -> dict[str, object]:
    place = location.place
    return {
        "code": location.code,
        "name": location.name,
        "kind": location.kind,
        "branch_id": location.branch_id,
        "active": location.active,
        "line1": place.line1,
        "line2": place.line2,
        "city": place.city,
        "region": place.region,
        "postal_code": place.postal_code,
        "contact_name": place.contact_name,
        "phone": place.phone,
        "email": place.email,
        "fax": place.fax,
    }


def _par_fields(par: ParLevel | None, location: Location) -> dict[str, object]:
    """A par level as fields of its item's history, named by the location's code."""
    return {
        f"par {location.code} least": par.minimum if par else None,
        f"par {location.code} most": par.maximum if par else None,
    }


class InventoryService:
    def __init__(
        self,
        store: InventoryStore,
        branches: Branches,
        *,
        queue: WorkQueue | None = None,
        purchasing: Purchasing | None = None,
        rentals: Rentals | None = None,
        photos: Photos | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._branches = branches
        self._queue = queue
        self._purchasing = purchasing
        self._rentals = rentals
        self._photos = photos
        self._now = now
        self._new_id = new_id

    # ---- change history ------------------------------------------------------------------

    async def _record(
        self,
        tenant_id: UUID,
        kind: ChangeKind,
        record_id: UUID,
        action: ChangeAction,
        before: Mapping[str, object],
        after: Mapping[str, object],
        by: Actor | None,
    ) -> None:
        fields = differences(before, after)
        if not fields and action == "changed":
            return
        await self._store.add_change(
            Change(
                id=self._new_id(),
                tenant_id=tenant_id,
                record_kind=kind,
                record_id=record_id,
                at=self._now(),
                action=action,
                fields=fields,
                by_user=by.user_id if by else None,
                by_module=by.module if by else "",
            )
        )

    async def changes(
        self,
        tenant_id: UUID,
        kind: ChangeKind,
        record_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Change], int]:
        """The change history of an item (with its par levels) or a location, newest
        first. A par level's changes are kept under its item."""
        kinds: tuple[ChangeKind, ...]
        if kind == "location":
            await self.location(tenant_id, record_id)
            kinds = ("location",)
        else:
            await self.item(tenant_id, record_id)
            kinds = ("item", "par_level")
        return await self._store.changes(
            tenant_id, kinds, record_id, limit=min(limit, MAX_PAGE), offset=max(0, offset)
        )

    # ---- items ---------------------------------------------------------------------------

    async def item(self, tenant_id: UUID, item_id: UUID) -> Item:
        found = await self._store.get_item(tenant_id, item_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("item not found")
        return found

    async def items(
        self,
        tenant_id: UUID,
        *,
        search: str = "",
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Item], int]:
        return await self._store.items(
            tenant_id,
            search=clean_text(search, 60),
            active_only=active_only,
            limit=min(limit, MAX_PAGE),
            offset=offset,
        )

    async def add_item(
        self,
        tenant_id: UUID,
        *,
        code: str,
        name: str,
        billing_code: str = "",
        manufacturer: str = "",
        unit: str = "each",
        serialized: bool = False,
        lot_tracked: bool = False,
        reorder_point: int = 0,
        unit_cost: int | None = None,
        cost_currency: str = "",
        purchase_unit: str = "",
        units_per_purchase: int = 1,
        details: ItemDetails | None = None,
        legacy_id: str | None = None,
        by: Actor | None = None,
    ) -> Item:
        now = self._now()
        item_id = self._new_id()
        kept = clean_details(details or ItemDetails(), item_id)
        await self._check_associated(tenant_id, kept)
        item = check_item(
            Item(
                id=item_id,
                tenant_id=tenant_id,
                code=clean_code(code),
                name=clean_name(name),
                billing_code=clean_code(billing_code) if billing_code.strip() else "",
                manufacturer=clean_text(manufacturer),
                unit=clean_text(unit, 20) or "each",
                serialized=serialized,
                lot_tracked=lot_tracked,
                reorder_point=reorder_point,
                unit_cost=unit_cost,
                cost_currency=cost_currency.strip().upper() if unit_cost is not None else "",
                purchase_unit=clean_text(purchase_unit, 20),
                units_per_purchase=units_per_purchase,
                details=kept,
                created_at=now,
                updated_at=now,
                source="legacy" if legacy_id else "person",
                legacy_id=legacy_id or None,
            )
        )
        await self._store.add_item(item)
        await self._record(tenant_id, "item", item.id, "added", {}, _item_fields(item), by)
        return item

    async def change_item(
        self,
        tenant_id: UUID,
        item_id: UUID,
        *,
        name: str,
        billing_code: str,
        manufacturer: str,
        unit: str,
        reorder_point: int,
        active: bool,
        cost: tuple[int | None, str] | None = None,
        buying: tuple[str, int] | None = None,
        details: ItemDetails | None = None,
        by: Actor | None = None,
    ) -> Item:
        """Whether an item is serialized or lot-tracked is fixed once it is made: its
        stock was counted that way. `cost` is the unit cost and its currency (None keeps
        what is there; a cost of None is "not known"). `buying` is the purchase unit and
        how many units it holds (None keeps what is there). `details` replaces the
        product's details (None keeps them)."""
        found = await self.item(tenant_id, item_id)
        kept = found.details
        if details is not None:
            kept = clean_details(details, item_id)
            await self._check_associated(tenant_id, kept)
        unit_cost, currency = cost if cost is not None else (found.unit_cost, found.cost_currency)
        purchase_unit, units_per = (
            buying if buying is not None else (found.purchase_unit, found.units_per_purchase)
        )
        changed = check_item(
            replace(
                found,
                name=clean_name(name),
                billing_code=clean_code(billing_code) if billing_code.strip() else "",
                manufacturer=clean_text(manufacturer),
                unit=clean_text(unit, 20) or "each",
                reorder_point=reorder_point,
                active=active,
                unit_cost=unit_cost,
                cost_currency=currency.strip().upper() if unit_cost is not None else "",
                purchase_unit=clean_text(purchase_unit, 20),
                units_per_purchase=units_per,
                details=kept,
                updated_at=self._now(),
            )
        )
        await self._store.save_item(changed)
        await self._record(
            tenant_id, "item", item_id, "changed", _item_fields(found), _item_fields(changed), by
        )
        return changed

    async def _check_associated(self, tenant_id: UUID, details: ItemDetails) -> None:
        for other in details.associated_item_ids:
            found = await self._store.get_item(tenant_id, other)
            if found is None or found.tenant_id != tenant_id:
                raise ValidationError("an associated product is not on file")

    async def set_cost(
        self, tenant_id: UUID, by: Actor, item_id: UUID, unit_cost: int, currency: str
    ) -> Item:
        """The cost of one unit, from a receipt against a purchase order (the last cost
        wins). Kept in the item's change history."""
        found = await self.item(tenant_id, item_id)
        changed = check_item(
            replace(
                found,
                unit_cost=unit_cost,
                cost_currency=currency.strip().upper(),
                updated_at=self._now(),
            )
        )
        if (changed.unit_cost, changed.cost_currency) == (found.unit_cost, found.cost_currency):
            return found
        await self._store.save_item(changed)
        await self._record(
            tenant_id, "item", item_id, "changed", _item_fields(found), _item_fields(changed), by
        )
        return changed

    # ---- locations -----------------------------------------------------------------------

    async def location(self, tenant_id: UUID, location_id: UUID) -> Location:
        found = await self._store.get_location(tenant_id, location_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("location not found")
        return found

    async def locations(
        self, tenant_id: UUID, *, branch_id: UUID | None = None, active_only: bool = True
    ) -> list[Location]:
        return await self._store.locations(tenant_id, branch_id=branch_id, active_only=active_only)

    async def _check_branch(self, tenant_id: UUID, branch_id: UUID | None) -> None:
        if branch_id is not None and not await self._branches.exists(tenant_id, branch_id):
            raise ValidationError("that branch is not one of the organization's")

    async def add_location(
        self,
        tenant_id: UUID,
        *,
        code: str,
        name: str,
        kind: LocationKind,
        branch_id: UUID | None,
        place: Place | None = None,
        legacy_id: str | None = None,
        by: Actor | None = None,
        details: LocationDetails | None = None,
    ) -> Location:
        await self._check_branch(tenant_id, branch_id)
        cleaned = await self._details(tenant_id, details or LocationDetails(), own_id=None)
        now = self._now()
        location = Location(
            details=cleaned,
            id=self._new_id(),
            tenant_id=tenant_id,
            code=clean_code(code),
            name=clean_name(name),
            kind=kind,
            branch_id=branch_id,
            place=clean_place(place or Place()),
            created_at=now,
            updated_at=now,
            source="legacy" if legacy_id else "person",
            legacy_id=legacy_id or None,
        )
        await self._store.add_location(location)
        await self._record(
            tenant_id, "location", location.id, "added", {}, _location_fields(location), by
        )
        return location

    async def _details(
        self, tenant_id: UUID, details: LocationDetails, *, own_id: UUID | None
    ) -> LocationDetails:
        cleaned = clean_location_details(details, own_id=own_id)
        servicing = cleaned.servicing_location_id
        if servicing is not None:
            found = await self._store.get_location(tenant_id, servicing)
            if found is None or found.tenant_id != tenant_id:
                raise ValidationError("the servicing warehouse is not one of the organization's")
        return cleaned

    async def change_location(
        self,
        tenant_id: UUID,
        location_id: UUID,
        *,
        name: str,
        branch_id: UUID | None,
        active: bool,
        place: Place | None = None,
        by: Actor | None = None,
        details: LocationDetails | None = None,
    ) -> Location:
        """A location with stock on hand is not switched off: move or write it off first.
        `place` and `details` None keep what the location has."""
        found = await self.location(tenant_id, location_id)
        await self._check_branch(tenant_id, branch_id)
        kept = (
            found.details
            if details is None
            else await self._details(tenant_id, details, own_id=found.id)
        )
        if found.active and not active:
            held, _total = await self._store.stock(
                tenant_id, item_id=None, location_id=location_id, limit=1, offset=0
            )
            if held:
                raise ConflictError("the location still has stock: move or write it off first")
            open_moves, _count = await self._store.transfers(
                tenant_id,
                statuses=("requested", "shipped"),
                location_id=location_id,
                item_id=None,
                search="",
                limit=1,
                offset=0,
            )
            if open_moves:
                raise ConflictError("a transfer to or from the location is still open")
        changed = replace(
            found,
            name=clean_name(name),
            branch_id=branch_id,
            active=active,
            place=clean_place(place) if place is not None else found.place,
            details=kept,
            updated_at=self._now(),
        )
        await self._store.save_location(changed)
        await self._record(
            tenant_id,
            "location",
            location_id,
            "changed",
            _location_fields(found),
            _location_fields(changed),
            by,
        )
        return changed

    async def _open_location(self, tenant_id: UUID, location_id: UUID) -> Location:
        found = await self.location(tenant_id, location_id)
        if not found.active:
            raise ValidationError(f"the location {found.code} is switched off")
        return found

    # ---- what there is -------------------------------------------------------------------

    async def stock(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None = None,
        location_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Stock], int]:
        return await self._store.stock(
            tenant_id,
            item_id=item_id,
            location_id=location_id,
            limit=min(limit, MAX_PAGE),
            offset=offset,
        )

    async def lots(self, tenant_id: UUID, item_id: UUID) -> list[Lot]:
        await self.item(tenant_id, item_id)
        return await self._store.lots(tenant_id, item_id)

    async def serials(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None = None,
        status: SerialStatus | None = None,
        location_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Serial], int]:
        return await self._store.serials(
            tenant_id,
            item_id=item_id,
            status=status,
            location_id=location_id,
            limit=min(limit, MAX_PAGE),
            offset=offset,
        )

    async def set_asset_numbers(
        self, tenant_id: UUID, item_id: UUID, numbers: Mapping[str, str]
    ) -> list[Serial]:
        """Give serial units of an item their asset numbers (blank clears one), by serial
        number. Every serial must be on file."""
        item = await self.item(tenant_id, item_id)
        if not item.serialized:
            raise ValidationError(f"{item.code} has no serial numbers")
        if len(numbers) > MAX_SERIALS:
            raise ValidationError(f"at most {MAX_SERIALS} serial numbers at once")
        saved: list[Serial] = []
        for number, asset in numbers.items():
            unit = await self._store.serial_by_number(tenant_id, item.id, clean_serial(number))
            if unit is None:
                raise NotFoundError(f"the serial {number} is not on file")
            changed = replace(unit, asset_number=clean_asset_number(asset), updated_at=self._now())
            if changed.asset_number != unit.asset_number:
                await self._store.save_serial(changed)
            saved.append(changed)
        return saved

    async def movements(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None = None,
        location_id: UUID | None = None,
        order_id: UUID | None = None,
        kind: MovementKind | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Movement], int]:
        return await self._store.movements(
            tenant_id,
            item_id=item_id,
            location_id=location_id,
            order_id=order_id,
            kind=kind,
            limit=min(limit, MAX_PAGE),
            offset=offset,
        )

    async def settings(self, tenant_id: UUID) -> Settings:
        return await self._store.settings(tenant_id) or Settings(tenant_id=tenant_id)

    async def save_settings(self, settings: Settings, by: UUID) -> Settings:
        saved = check_settings(replace(settings, updated_at=self._now(), updated_by=by))
        await self._store.save_settings(saved)
        return saved

    # ---- the parts of a change -----------------------------------------------------------

    async def _move(
        self,
        tenant_id: UUID,
        by: Actor,
        kind: MovementKind,
        item: Item,
        quantity: int,
        *,
        from_location_id: UUID | None = None,
        to_location_id: UUID | None = None,
        lot_id: UUID | None = None,
        serial_id: UUID | None = None,
        order_id: UUID | None = None,
        order_item_id: UUID | None = None,
        count_id: UUID | None = None,
        transfer_id: UUID | None = None,
        reason: str = "",
    ) -> Movement:
        movement = Movement(
            transfer_id=transfer_id,
            id=self._new_id(),
            tenant_id=tenant_id,
            at=self._now(),
            kind=kind,
            item_id=item.id,
            quantity=quantity,
            from_location_id=from_location_id,
            to_location_id=to_location_id,
            lot_id=lot_id,
            serial_id=serial_id,
            order_id=order_id,
            order_item_id=order_item_id,
            count_id=count_id,
            reason=reason,
            by_user=by.user_id,
            by_module=by.module,
        )
        await self._store.add_movement(movement)
        return movement

    async def _change(
        self,
        tenant_id: UUID,
        item_id: UUID,
        location_id: UUID,
        lot_id: UUID | None,
        *,
        on_hand: int = 0,
        allocated: int = 0,
        from_available: bool = False,
    ) -> Stock:
        """Change one stock row under its lock. Taking from available stock refuses to take
        what is allocated."""
        row = await self._store.lock_stock(tenant_id, item_id, location_id, lot_id)
        if from_available and row.available + on_hand < 0:
            raise ConflictError(f"only {row.available} available there")
        if row.on_hand + on_hand < 0:
            raise ConflictError(f"only {row.on_hand} on hand there")
        changed = replace(
            row,
            on_hand=row.on_hand + on_hand,
            allocated=row.allocated + allocated,
            updated_at=self._now(),
        )
        if changed.allocated < 0 or changed.allocated > changed.on_hand:
            raise ConflictError("that would allocate more than is on hand")
        await self._store.save_stock(changed)
        return changed

    async def _lot(
        self, tenant_id: UUID, item: Item, number: str, expires_on: date | None, *, make: bool
    ) -> Lot | None:
        if not item.lot_tracked:
            if number.strip():
                raise ValidationError(f"{item.code} is not tracked by lot")
            return None
        lot_number = clean_text(number, 60)
        if not lot_number:
            raise ValidationError(f"name the lot of {item.code}")
        found = await self._store.lot_by_number(tenant_id, item.id, lot_number)
        if found is not None:
            if expires_on is not None and found.expires_on not in (None, expires_on):
                raise ConflictError(f"the lot {lot_number} expires on {found.expires_on}")
            return found
        if not make:
            raise NotFoundError(f"the lot {lot_number} is not on file")
        lot = Lot(
            id=self._new_id(),
            tenant_id=tenant_id,
            item_id=item.id,
            number=lot_number,
            expires_on=expires_on,
            created_at=self._now(),
        )
        await self._store.add_lot(lot)
        return lot

    def _serials(self, item: Item, quantity: int, serials: Sequence[str]) -> list[str]:
        if not item.serialized:
            if serials:
                raise ValidationError(f"{item.code} has no serial numbers")
            return []
        cleaned = [clean_serial(s) for s in serials]
        if len(cleaned) != quantity:
            raise ValidationError(f"give one serial number for each of the {quantity}")
        if len(set(cleaned)) != len(cleaned) or len(cleaned) > MAX_SERIALS:
            raise ValidationError("each serial number once, at most 500 at a time")
        return cleaned

    async def _serial(self, tenant_id: UUID, item: Item, number: str) -> Serial:
        found = await self._store.serial_by_number(tenant_id, item.id, clean_serial(number))
        if found is None:
            raise NotFoundError(f"the serial {number} of {item.code} is not on file")
        return found

    # ---- receiving, moving, adjusting ----------------------------------------------------

    async def receive(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        location_id: UUID,
        quantity: int,
        lot: str = "",
        expires_on: date | None = None,
        serials: Sequence[str] = (),
        reason: str = "",
    ) -> list[Movement]:
        """Stock comes in: one movement, or one per serial unit."""
        item = await self.item(tenant_id, item_id)
        if not item.active:
            raise ValidationError(f"{item.code} is switched off")
        await self._open_location(tenant_id, location_id)
        check_quantity(quantity)
        numbers = self._serials(item, quantity, serials)
        found_lot = await self._lot(tenant_id, item, lot, expires_on, make=True)
        lot_id = found_lot.id if found_lot else None
        cleaned = clean_reason(reason, needed=False)
        for number in numbers:
            if await self._store.serial_by_number(tenant_id, item.id, number) is not None:
                raise ConflictError(f"the serial {number} of {item.code} is already on file")
        await self._change(tenant_id, item.id, location_id, lot_id, on_hand=quantity)
        if not numbers:
            return [
                await self._move(
                    tenant_id,
                    by,
                    "receive",
                    item,
                    quantity,
                    to_location_id=location_id,
                    lot_id=lot_id,
                    reason=cleaned,
                )
            ]
        moved: list[Movement] = []
        now = self._now()
        for number in numbers:
            unit = Serial(
                id=self._new_id(),
                tenant_id=tenant_id,
                item_id=item.id,
                serial=number,
                status="in_stock",
                location_id=location_id,
                created_at=now,
                updated_at=now,
            )
            await self._store.add_serial(unit)
            moved.append(
                await self._move(
                    tenant_id,
                    by,
                    "receive",
                    item,
                    1,
                    to_location_id=location_id,
                    serial_id=unit.id,
                    reason=cleaned,
                )
            )
        return moved

    async def transfer(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        from_location_id: UUID,
        to_location_id: UUID,
        quantity: int,
        lot: str = "",
        serials: Sequence[str] = (),
        reason: str = "",
    ) -> list[Movement]:
        """Available stock moves from one location to another."""
        if from_location_id == to_location_id:
            raise ValidationError("move stock to another location")
        item = await self.item(tenant_id, item_id)
        await self._open_location(tenant_id, from_location_id)
        await self._open_location(tenant_id, to_location_id)
        check_quantity(quantity)
        numbers = self._serials(item, quantity, serials)
        found_lot = await self._lot(tenant_id, item, lot, None, make=False)
        lot_id = found_lot.id if found_lot else None
        cleaned = clean_reason(reason, needed=False)
        for number in numbers:
            unit = await self._serial(tenant_id, item, number)
            if unit.status != "in_stock" or unit.location_id != from_location_id:
                raise ConflictError(f"the serial {number} is not in stock there")
        await self._change(
            tenant_id, item.id, from_location_id, lot_id, on_hand=-quantity, from_available=True
        )
        await self._change(tenant_id, item.id, to_location_id, lot_id, on_hand=quantity)
        if not numbers:
            return [
                await self._move(
                    tenant_id,
                    by,
                    "transfer",
                    item,
                    quantity,
                    from_location_id=from_location_id,
                    to_location_id=to_location_id,
                    lot_id=lot_id,
                    reason=cleaned,
                )
            ]
        moved: list[Movement] = []
        for number in numbers:
            unit = await self._serial(tenant_id, item, number)
            await self._store.save_serial(
                replace(unit, location_id=to_location_id, updated_at=self._now())
            )
            moved.append(
                await self._move(
                    tenant_id,
                    by,
                    "transfer",
                    item,
                    1,
                    from_location_id=from_location_id,
                    to_location_id=to_location_id,
                    serial_id=unit.id,
                    reason=cleaned,
                )
            )
        return moved

    async def adjust(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        location_id: UUID,
        change: int,
        reason: str,
        lot: str = "",
    ) -> Movement:
        """Correct what is on hand, up or down, with a reason. Not for serialized items:
        receive, return or write off each unit. Never below what is allocated."""
        item = await self.item(tenant_id, item_id)
        if item.serialized:
            raise ValidationError(f"{item.code} is serialized: receive or write off each unit")
        if change == 0:
            raise ValidationError("an adjustment changes the quantity")
        check_quantity(abs(change))
        await self._open_location(tenant_id, location_id)
        found_lot = await self._lot(tenant_id, item, lot, None, make=change > 0)
        lot_id = found_lot.id if found_lot else None
        cleaned = clean_reason(reason, needed=True)
        await self._change(
            tenant_id, item.id, location_id, lot_id, on_hand=change, from_available=change < 0
        )
        return await self._move(
            tenant_id,
            by,
            "adjust",
            item,
            abs(change),
            to_location_id=location_id if change > 0 else None,
            from_location_id=location_id if change < 0 else None,
            lot_id=lot_id,
            reason=cleaned,
        )

    async def write_off(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        location_id: UUID,
        quantity: int,
        reason: str,
        lot: str = "",
        serials: Sequence[str] = (),
    ) -> list[Movement]:
        """Available stock that is lost, broken or expired leaves, with a reason."""
        item = await self.item(tenant_id, item_id)
        check_quantity(quantity)
        numbers = self._serials(item, quantity, serials)
        found_lot = await self._lot(tenant_id, item, lot, None, make=False)
        lot_id = found_lot.id if found_lot else None
        cleaned = clean_reason(reason, needed=True)
        for number in numbers:
            unit = await self._serial(tenant_id, item, number)
            if unit.status != "in_stock" or unit.location_id != location_id:
                raise ConflictError(f"the serial {number} is not in stock there")
        await self._change(
            tenant_id, item.id, location_id, lot_id, on_hand=-quantity, from_available=True
        )
        if not numbers:
            return [
                await self._move(
                    tenant_id,
                    by,
                    "write_off",
                    item,
                    quantity,
                    from_location_id=location_id,
                    lot_id=lot_id,
                    reason=cleaned,
                )
            ]
        moved: list[Movement] = []
        for number in numbers:
            unit = await self._serial(tenant_id, item, number)
            await self._store.save_serial(
                replace(unit, status="written_off", location_id=None, updated_at=self._now())
            )
            moved.append(
                await self._move(
                    tenant_id,
                    by,
                    "write_off",
                    item,
                    1,
                    from_location_id=location_id,
                    serial_id=unit.id,
                    reason=cleaned,
                )
            )
        return moved

    async def return_stock(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        location_id: UUID,
        quantity: int,
        reason: str,
        lot: str = "",
        serials: Sequence[str] = (),
        order_id: UUID | None = None,
    ) -> list[Movement]:
        """Delivered stock comes back (a rental picked up, a return): a delivered serial is
        back in stock at the location."""
        item = await self.item(tenant_id, item_id)
        await self._open_location(tenant_id, location_id)
        check_quantity(quantity)
        numbers = self._serials(item, quantity, serials)
        found_lot = await self._lot(tenant_id, item, lot, None, make=False)
        lot_id = found_lot.id if found_lot else None
        cleaned = clean_reason(reason, needed=True)
        units = [await self._serial(tenant_id, item, n) for n in numbers]
        for unit in units:
            if unit.status != "delivered":
                raise ConflictError(f"the serial {unit.serial} was not delivered")
        await self._change(tenant_id, item.id, location_id, lot_id, on_hand=quantity)
        if not units:
            return [
                await self._move(
                    tenant_id,
                    by,
                    "return",
                    item,
                    quantity,
                    to_location_id=location_id,
                    lot_id=lot_id,
                    reason=cleaned,
                    order_id=order_id,
                )
            ]
        moved: list[Movement] = []
        for unit in units:
            await self._store.save_serial(
                replace(
                    unit,
                    status="in_stock",
                    location_id=location_id,
                    order_id=None,
                    order_item_id=None,
                    updated_at=self._now(),
                )
            )
            moved.append(
                await self._move(
                    tenant_id,
                    by,
                    "return",
                    item,
                    1,
                    to_location_id=location_id,
                    serial_id=unit.id,
                    reason=cleaned,
                    order_id=unit.order_id or order_id,
                )
            )
        return moved

    async def return_from_order(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        order_id: UUID,
        units: Sequence[tuple[UUID, UUID]],
        reason: str,
    ) -> int:
        """Serial units delivered on an order come back into stock (an exchange swapped
        them), each at the location given. A unit that is not out on that order (already
        back, or never delivered on it) is left as it is. Returns how many came back."""
        returned = 0
        for serial_id, location_id in dict.fromkeys(units):
            unit = await self._store.lock_serial(tenant_id, serial_id)
            if unit is None or unit.tenant_id != tenant_id or unit.status != "delivered":
                continue
            if unit.order_id not in (None, order_id):
                continue
            lot = ""
            if unit.lot_id is not None:
                lots = await self.lots(tenant_id, unit.item_id)
                lot = next((found.number for found in lots if found.id == unit.lot_id), "")
            await self.return_stock(
                tenant_id,
                by,
                item_id=unit.item_id,
                location_id=location_id,
                quantity=1,
                reason=reason,
                lot=lot,
                serials=[unit.serial],
                order_id=order_id,
            )
            returned += 1
        return returned

    async def count(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        location_id: UUID,
        reason: str,
        lines: Sequence[tuple[UUID, int, str]],
    ) -> Count:
        """A cycle count: for each item (and lot) at the location, what was counted. Each
        difference is an adjustment with the count's reason. A count below what is
        allocated is refused: release the allocation first. Serialized items are counted
        unit by unit (receive, write off)."""
        await self._open_location(tenant_id, location_id)
        cleaned = clean_reason(reason, needed=True)
        if not lines:
            raise ValidationError("count at least one item")
        if len(lines) > MAX_PAGE:
            raise ValidationError(f"at most {MAX_PAGE} lines a count")
        count_id = self._new_id()
        kept: list[CountLine] = []
        seen: set[tuple[UUID, UUID | None]] = set()
        for item_id, counted, lot in lines:
            item = await self.item(tenant_id, item_id)
            if item.serialized:
                raise ValidationError(f"{item.code} is serialized: count it unit by unit")
            if not 0 <= counted <= 100000:
                raise ValidationError("a count is 0 to 100000")
            found_lot = await self._lot(tenant_id, item, lot, None, make=counted > 0)
            lot_id = found_lot.id if found_lot else None
            if (item.id, lot_id) in seen:
                raise ValidationError(f"{item.code} is counted twice")
            seen.add((item.id, lot_id))
            row = await self._store.lock_stock(tenant_id, item.id, location_id, lot_id)
            if counted < row.allocated:
                raise ConflictError(
                    f"{row.allocated} of {item.code} are allocated there: release them first"
                )
            line = CountLine(item_id=item.id, lot_id=lot_id, counted=counted, expected=row.on_hand)
            kept.append(line)
            if line.variance:
                await self._change(tenant_id, item.id, location_id, lot_id, on_hand=line.variance)
                await self._move(
                    tenant_id,
                    by,
                    "adjust",
                    item,
                    abs(line.variance),
                    to_location_id=location_id if line.variance > 0 else None,
                    from_location_id=location_id if line.variance < 0 else None,
                    lot_id=lot_id,
                    reason=cleaned,
                    count_id=count_id,
                )
        count = Count(
            id=count_id,
            tenant_id=tenant_id,
            location_id=location_id,
            reason=cleaned,
            lines=tuple(kept),
            counted_at=self._now(),
            counted_by=by.user_id,
        )
        await self._store.add_count(count)
        return count

    # ---- orders --------------------------------------------------------------------------

    async def allocate(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        order_id: UUID,
        order_item_id: UUID,
        item_id: UUID,
        quantity: int,
        location_id: UUID | None = None,
        serial: str = "",
    ) -> list[Allocation]:
        """Hold stock for an order item: the named serial, else from the named location or
        any, taking the lot that expires first and never an expired one."""
        item = await self.item(tenant_id, item_id)
        check_quantity(quantity)
        today = self._now().date()
        made: list[Allocation] = []
        if item.serialized:
            if serial and quantity != 1:
                raise ValidationError("name one serial at a time")
            for _ in range(quantity):
                unit = await self._pick_serial(tenant_id, item, location_id, serial, today)
                if unit.location_id is None:
                    raise ConflictError(f"the serial {unit.serial} is not in stock")
                made.append(
                    await self._hold(
                        tenant_id,
                        by,
                        item,
                        order_id,
                        order_item_id,
                        unit.location_id,
                        None,
                        1,
                        unit,
                    )
                )
            return made
        if serial:
            raise ValidationError(f"{item.code} has no serial numbers")
        rows = await self._store.sources(tenant_id, item.id, location_id, today)
        have = sum(row.available for row in rows)
        if have < quantity:
            raise ConflictError(f"not enough {item.code} available: {have} of {quantity}")
        left = quantity
        for row in rows:
            take = min(left, row.available)
            if take <= 0:
                continue
            made.append(
                await self._hold(
                    tenant_id,
                    by,
                    item,
                    order_id,
                    order_item_id,
                    row.location_id,
                    row.lot_id,
                    take,
                    None,
                )
            )
            left -= take
            if left == 0:
                return made
        raise ConflictError(f"not enough {item.code} available: {quantity - left} of {quantity}")

    async def _pick_serial(
        self, tenant_id: UUID, item: Item, location_id: UUID | None, serial: str, today: date
    ) -> Serial:
        if serial:
            unit = await self._serial(tenant_id, item, serial)
            if unit.status != "in_stock" or (location_id and unit.location_id != location_id):
                raise ConflictError(f"the serial {unit.serial} is not in stock there")
            return unit
        for row in await self._store.sources(tenant_id, item.id, location_id, today):
            unit = await self._store.free_serial(tenant_id, item.id, row.location_id)
            if unit is not None:
                return unit
        raise ConflictError(f"no {item.code} in stock to allocate")

    async def _hold(
        self,
        tenant_id: UUID,
        by: Actor,
        item: Item,
        order_id: UUID,
        order_item_id: UUID,
        location_id: UUID,
        lot_id: UUID | None,
        quantity: int,
        unit: Serial | None,
    ) -> Allocation:
        await self._change(tenant_id, item.id, location_id, lot_id, allocated=quantity)
        if unit is not None:
            await self._store.save_serial(
                replace(
                    unit,
                    status="allocated",
                    order_id=order_id,
                    order_item_id=order_item_id,
                    updated_at=self._now(),
                )
            )
        now = self._now()
        allocation = Allocation(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            order_item_id=order_item_id,
            item_id=item.id,
            location_id=location_id,
            lot_id=lot_id,
            serial_id=unit.id if unit else None,
            quantity=quantity,
            status="held",
            created_at=now,
            updated_at=now,
            by_user=by.user_id,
        )
        await self._store.add_allocation(allocation)
        await self._move(
            tenant_id,
            by,
            "allocate",
            item,
            quantity,
            from_location_id=location_id,
            lot_id=lot_id,
            serial_id=allocation.serial_id,
            order_id=order_id,
            order_item_id=order_item_id,
        )
        return allocation

    async def allocations(self, tenant_id: UUID, order_id: UUID) -> list[Allocation]:
        return await self._store.allocations(tenant_id, order_id, held_only=False)

    async def release(
        self, tenant_id: UUID, by: Actor, order_id: UUID, order_item_id: UUID | None = None
    ) -> int:
        """Give back what is held for the order (or one of its items). Returns how many
        units."""
        return await self._settle(tenant_id, by, order_id, order_item_id, consume=False)

    async def consume(self, tenant_id: UUID, by: Actor, order_id: UUID) -> int:
        """The order is delivered: what is held for it leaves stock. Returns how many
        units."""
        return await self._settle(tenant_id, by, order_id, None, consume=True)

    async def _settle(
        self,
        tenant_id: UUID,
        by: Actor,
        order_id: UUID,
        order_item_id: UUID | None,
        *,
        consume: bool,
    ) -> int:
        units = 0
        for held in await self._store.allocations(tenant_id, order_id, held_only=True):
            if order_item_id is not None and held.order_item_id != order_item_id:
                continue
            item = await self.item(tenant_id, held.item_id)
            await self._change(
                tenant_id,
                held.item_id,
                held.location_id,
                held.lot_id,
                on_hand=-held.quantity if consume else 0,
                allocated=-held.quantity,
            )
            if held.serial_id is not None:
                unit = await self._serial_by_id(tenant_id, item, held.serial_id)
                await self._store.save_serial(
                    replace(
                        unit,
                        status="delivered" if consume else "in_stock",
                        location_id=None if consume else unit.location_id,
                        order_id=order_id if consume else None,
                        order_item_id=held.order_item_id if consume else None,
                        updated_at=self._now(),
                    )
                )
            await self._store.save_allocation(
                replace(held, status="consumed" if consume else "released", updated_at=self._now())
            )
            await self._move(
                tenant_id,
                by,
                "consume" if consume else "release",
                item,
                held.quantity,
                from_location_id=held.location_id,
                lot_id=held.lot_id,
                serial_id=held.serial_id,
                order_id=order_id,
                order_item_id=held.order_item_id,
            )
            units += held.quantity
        return units

    async def _serial_by_id(self, tenant_id: UUID, item: Item, serial_id: UUID) -> Serial:
        found = await self._store.lock_serial(tenant_id, serial_id)
        if found is None or found.item_id != item.id:
            raise NotFoundError("serial not found")
        return found

    # ---- what a job does -----------------------------------------------------------------

    async def watch(self, tenant_id: UUID) -> int:
        """Raise a "Needs you" item once for each item at or below its reorder point (again
        once it has been above it), and once for each lot expiring soon with stock on hand.
        Returns how many were raised."""
        if self._queue is None:
            return 0
        raised = 0
        now = self._now()
        for item, available in await self._store.reorder_levels(tenant_id):
            low = available <= item.reorder_point
            if low and item.low_alerted_at is None:
                await self._queue.raise_low_stock(
                    item,
                    available,
                    f"Low stock: {available} {item.unit} of {item.code} available"
                    f" (reorder at {item.reorder_point})",
                )
                await self._store.save_item(replace(item, low_alerted_at=now))
                raised += 1
            elif not low and item.low_alerted_at is not None:
                await self._store.save_item(replace(item, low_alerted_at=None))
        settings = await self.settings(tenant_id)
        if settings.expiry_warning_days > 0:
            by = now.date() + timedelta(days=settings.expiry_warning_days)
            for lot in await self._store.expiring_lots(tenant_id, by):
                item = await self.item(tenant_id, lot.item_id)
                await self._queue.raise_expiring(
                    item, lot, f"Lot {lot.number} of {item.code} expires on {lot.expires_on}"
                )
                await self._store.save_lot(replace(lot, expiry_alerted_at=now))
                raised += 1
        raised += await self._watch_par(tenant_id)
        return raised

    async def _watch_par(self, tenant_id: UUID) -> int:
        """One "Needs you" item for each par level below its least (counting what is on
        its way), again only after it was back at or above it. Nothing is ordered or
        moved: a person turns the suggestion into a transfer or a purchase order."""
        if self._queue is None:
            return 0
        raised = 0
        now = self._now()
        inbound = await self._store.inbound(tenant_id)
        for par in await self._store.par_levels(tenant_id, item_id=None, location_id=None):
            item = await self._store.get_item(tenant_id, par.item_id)
            location = await self._store.get_location(tenant_id, par.location_id)
            if item is None or location is None or not item.active or not location.active:
                continue
            here = (await self._store.available_by_location(tenant_id, item.id)).get(location.id, 0)
            on_way = inbound.get((item.id, location.id), 0)
            wanted = suggest(par, here, on_way)
            if wanted and par.alerted_at is None:
                await self._queue.raise_below_par(
                    item,
                    location,
                    par,
                    f"Below par: {here} {item.unit} of {item.code} available at {location.name}"
                    f" (least {par.minimum}); restock {wanted}",
                )
                await self._store.save_par(replace(par, alerted_at=now))
                raised += 1
            elif not wanted and par.alerted_at is not None:
                await self._store.save_par(replace(par, alerted_at=None))
        return raised

    # ---- par levels and restock ----------------------------------------------------------

    async def par_levels(
        self, tenant_id: UUID, *, item_id: UUID | None = None, location_id: UUID | None = None
    ) -> list[ParLevel]:
        return await self._store.par_levels(tenant_id, item_id=item_id, location_id=location_id)

    async def set_par(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        item_id: UUID,
        location_id: UUID,
        minimum: int,
        maximum: int,
    ) -> ParLevel:
        """The least and the most of an item wanted at a location: made, or changed."""
        item = await self.item(tenant_id, item_id)
        location = await self._open_location(tenant_id, location_id)
        check_par(minimum, maximum)
        found = await self._store.par_for(tenant_id, item.id, location.id)
        now = self._now()
        if found is None:
            par = ParLevel(
                id=self._new_id(),
                tenant_id=tenant_id,
                item_id=item.id,
                location_id=location.id,
                minimum=minimum,
                maximum=maximum,
                created_at=now,
                updated_at=now,
            )
            await self._store.add_par(par)
        else:
            par = replace(found, minimum=minimum, maximum=maximum, updated_at=now)
            await self._store.save_par(par)
        await self._record(
            tenant_id,
            "par_level",
            item.id,
            "added" if found is None else "changed",
            _par_fields(found, location),
            _par_fields(par, location),
            by,
        )
        return par

    async def remove_par(self, tenant_id: UUID, by: Actor, par_id: UUID) -> None:
        """A par level no longer wanted. Kept in its item's change history."""
        found = await self._store.get_par(tenant_id, par_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("par level not found")
        location = await self.location(tenant_id, found.location_id)
        await self._store.remove_par(tenant_id, par_id)
        await self._record(
            tenant_id,
            "par_level",
            found.item_id,
            "removed",
            _par_fields(found, location),
            _par_fields(None, location),
            by,
        )

    async def restock(
        self, tenant_id: UUID, *, location_id: UUID | None = None
    ) -> list[Suggestion]:
        """Each par level below its least, counting what is on its way to it, with how many
        would bring it to its most and the locations that could spare some."""
        inbound = await self._store.inbound(tenant_id)
        pars = await self._store.par_levels(tenant_id, item_id=None, location_id=location_id)
        all_pars = await self._store.par_levels(tenant_id, item_id=None, location_id=None)
        least = {(p.item_id, p.location_id): p.minimum for p in all_pars}
        found: list[Suggestion] = []
        for par in pars:
            item = await self._store.get_item(tenant_id, par.item_id)
            location = await self._store.get_location(tenant_id, par.location_id)
            if item is None or location is None or not item.active or not location.active:
                continue
            by_location = await self._store.available_by_location(tenant_id, item.id)
            here = by_location.get(location.id, 0)
            on_way = inbound.get((item.id, location.id), 0)
            wanted = suggest(par, here, on_way)
            if not wanted:
                continue
            sources = sorted(
                (
                    Source(location_id=other, spare=free - least.get((item.id, other), 0))
                    for other, free in by_location.items()
                    if other != location.id and free - least.get((item.id, other), 0) > 0
                ),
                key=lambda s: -s.spare,
            )
            found.append(
                Suggestion(
                    par=par,
                    item=item,
                    available=here,
                    inbound=on_way,
                    quantity=wanted,
                    sources=tuple(sources),
                )
            )
        return found

    # ---- figures -------------------------------------------------------------------------

    async def figures(
        self,
        tenant_id: UUID,
        *,
        search: str = "",
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Figures], int]:
        """Each item's on hand, held for orders, held for transfers, in transit, available,
        on order and on rent."""
        items, total = await self.items(
            tenant_id, search=search, active_only=active_only, limit=limit, offset=offset
        )
        return await self._figures(tenant_id, items), total

    async def item_figures(self, tenant_id: UUID, item_id: UUID) -> Figures:
        found = await self._figures(tenant_id, [await self.item(tenant_id, item_id)])
        return found[0]

    async def _figures(self, tenant_id: UUID, items: Sequence[Item]) -> list[Figures]:
        ids = [item.id for item in items]
        if not ids:
            return []
        stock = await self._store.stock_totals(tenant_id, ids)
        moving = await self._store.transfer_totals(tenant_id, ids)
        ordered = await self._purchasing.on_order(tenant_id, ids) if self._purchasing else {}
        rented: dict[UUID, int] = {}
        if self._rentals is not None:
            running = await self._rentals.running(tenant_id)
            if running:
                rented = await self._store.delivered_on(tenant_id, ids, running)
        found: list[Figures] = []
        for item in items:
            on_hand, allocated = stock.get(item.id, (0, 0))
            held, in_transit = moving.get(item.id, (0, 0))
            found.append(
                Figures(
                    item=item,
                    on_hand=on_hand,
                    held_for_orders=max(0, allocated - held),
                    held_for_transfers=held,
                    in_transit=in_transit,
                    on_order=ordered.get(item.id, 0),
                    on_rent=rented.get(item.id, 0),
                )
            )
        return found

    # ---- transfers -----------------------------------------------------------------------

    async def transfer_record(self, tenant_id: UUID, transfer_id: UUID) -> Transfer:
        found = await self._store.get_transfer(tenant_id, transfer_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("transfer not found")
        return found

    async def _locked_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer:
        found = await self._store.lock_transfer(tenant_id, transfer_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("transfer not found")
        return found

    async def transfers(
        self,
        tenant_id: UUID,
        *,
        statuses: Collection[TransferStatus] = (),
        location_id: UUID | None = None,
        item_id: UUID | None = None,
        search: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Transfer], int]:
        return await self._store.transfers(
            tenant_id,
            statuses=tuple(statuses),
            location_id=location_id,
            item_id=item_id,
            search=clean_text(search, 40),
            limit=min(limit, MAX_PAGE),
            offset=max(0, offset),
        )

    async def request_transfer(
        self,
        tenant_id: UUID,
        by: Actor,
        *,
        from_location_id: UUID,
        to_location_id: UUID,
        lines: Sequence[TransferLineDraft],
        note: str = "",
        kind: str = "",
        assigned_to: UUID | None = None,
        route_on: date | None = None,
    ) -> Transfer:
        """Ask for stock to move: what is asked for is held at the source (no longer
        available there) until the transfer is shipped or cancelled. `kind` is the
        transfer type, `assigned_to` the scheduling resource to carry it and `route_on` the
        day; they are kept as given."""
        if from_location_id == to_location_id:
            raise ValidationError("move stock to another location")
        await self._open_location(tenant_id, from_location_id)
        await self._open_location(tenant_id, to_location_id)
        if not lines:
            raise ValidationError("a transfer moves at least one item")
        if len(lines) > MAX_TRANSFER_LINES:
            raise ValidationError(f"at most {MAX_TRANSFER_LINES} lines a transfer")
        number = await self._store.next_number(tenant_id, TRANSFER_SERIES)
        transfer_id = self._new_id()
        label = f"TR-{number:06d}"
        seen: set[tuple[UUID, UUID | None]] = set()
        kept: list[TransferLine] = []
        plans: list[tuple[Item, TransferLine, list[Serial]]] = []
        for line_no, draft in enumerate(lines, start=1):
            item = await self.item(tenant_id, draft.item_id)
            if not item.active:
                raise ValidationError(f"{item.code} is switched off")
            check_quantity(draft.quantity)
            numbers = self._serials(item, draft.quantity, draft.serials)
            found_lot = await self._lot(tenant_id, item, draft.lot, None, make=False)
            lot_id = found_lot.id if found_lot else None
            if (item.id, lot_id) in seen:
                raise ValidationError(f"{item.code} is on two lines: put it on one")
            seen.add((item.id, lot_id))
            row = await self._store.lock_stock(tenant_id, item.id, from_location_id, lot_id)
            if row.available < draft.quantity:
                raise ConflictError(f"only {row.available} of {item.code} available at the source")
            units: list[Serial] = []
            for serial_number in numbers:
                unit = await self._serial(tenant_id, item, serial_number)
                if unit.status != "in_stock" or unit.location_id != from_location_id:
                    raise ConflictError(f"the serial {serial_number} is not in stock there")
                units.append(unit)
            line = TransferLine(
                id=self._new_id(),
                line_no=line_no,
                item_id=item.id,
                quantity=draft.quantity,
                lot_id=lot_id,
                serials=tuple(numbers),
            )
            kept.append(line)
            plans.append((item, line, units))
        now = self._now()
        transfer = Transfer(
            id=transfer_id,
            tenant_id=tenant_id,
            number=label,
            from_location_id=from_location_id,
            to_location_id=to_location_id,
            status="requested",
            created_at=now,
            updated_at=now,
            lines=tuple(kept),
            note=clean_text(note, 500),
            requested_by=by.user_id,
            by_module=by.module,
            kind=clean_text(kind, 40),
            assigned_to=assigned_to,
            route_on=route_on,
        )
        await self._store.add_transfer(transfer)
        reason = f"Held for transfer {label}"
        for item, line, units in plans:
            lot_id = line.lot_id
            await self._change(
                tenant_id, item.id, from_location_id, lot_id, allocated=line.quantity
            )
            for unit in units:
                await self._store.save_serial(
                    replace(
                        unit, status="allocated", transfer_id=transfer_id, updated_at=self._now()
                    )
                )
                await self._move(
                    tenant_id,
                    by,
                    "allocate",
                    item,
                    1,
                    from_location_id=from_location_id,
                    serial_id=unit.id,
                    transfer_id=transfer_id,
                    reason=reason,
                )
            if not units:
                await self._move(
                    tenant_id,
                    by,
                    "allocate",
                    item,
                    line.quantity,
                    from_location_id=from_location_id,
                    lot_id=lot_id,
                    transfer_id=transfer_id,
                    reason=reason,
                )
        return transfer

    async def ship_transfer(
        self, tenant_id: UUID, by: Actor, transfer_id: UUID, *, tracking: str = ""
    ) -> Transfer:
        """The stock leaves the source: it is in transit, at no location, until received."""
        transfer = await self._locked_transfer(tenant_id, transfer_id)
        check_transfer_move(transfer.status, "shipped")
        reason = f"Shipped on transfer {transfer.number}"
        for line in transfer.lines:
            item = await self.item(tenant_id, line.item_id)
            await self._change(
                tenant_id,
                item.id,
                transfer.from_location_id,
                line.lot_id,
                on_hand=-line.quantity,
                allocated=-line.quantity,
            )
            for number in line.serials:
                unit = await self._transfer_unit(tenant_id, item, number, transfer.id, "allocated")
                await self._store.save_serial(
                    replace(unit, status="in_transit", location_id=None, updated_at=self._now())
                )
                await self._move(
                    tenant_id,
                    by,
                    "transfer_out",
                    item,
                    1,
                    from_location_id=transfer.from_location_id,
                    serial_id=unit.id,
                    transfer_id=transfer.id,
                    reason=reason,
                )
            if not line.serials:
                await self._move(
                    tenant_id,
                    by,
                    "transfer_out",
                    item,
                    line.quantity,
                    from_location_id=transfer.from_location_id,
                    lot_id=line.lot_id,
                    transfer_id=transfer.id,
                    reason=reason,
                )
        now = self._now()
        shipped = replace(
            transfer,
            status="shipped",
            tracking=clean_text(tracking, 120),
            shipped_at=now,
            shipped_by=by.user_id,
            updated_at=now,
        )
        await self._store.save_transfer(shipped)
        return shipped

    async def receive_transfer(
        self,
        tenant_id: UUID,
        by: Actor,
        transfer_id: UUID,
        *,
        arrived: Sequence[ArrivalDraft] = (),
        reason: str = "",
    ) -> Transfer:
        """The stock arrives at the destination. With no lines given, everything arrived.
        What did not arrive is written off with the reason, which is then needed."""
        transfer = await self._locked_transfer(tenant_id, transfer_id)
        check_transfer_move(transfer.status, "received")
        await self._open_location(tenant_id, transfer.to_location_id)
        given = {draft.line_id: draft for draft in arrived}
        if len(given) != len(arrived):
            raise ValidationError("each line once")
        known = {line.id for line in transfer.lines}
        if any(line_id not in known for line_id in given):
            raise ValidationError("that line is not on the transfer")
        plan: list[tuple[TransferLine, int, tuple[str, ...]]] = []
        for line in transfer.lines:
            draft = given.get(line.id)
            got = line.quantity if draft is None else draft.quantity
            if not 0 <= got <= line.quantity:
                raise ValidationError(f"line {line.line_no}: 0 to {line.quantity} arrived")
            came: tuple[str, ...] = line.serials
            if line.serials and draft is not None:
                came = tuple(clean_serial(s) for s in draft.serials)
                if len(set(came)) != len(came) or not set(came) <= set(line.serials):
                    raise ValidationError(
                        f"line {line.line_no}: name only serial numbers on the line, once"
                    )
                if len(came) != got:
                    raise ValidationError(
                        f"line {line.line_no}: give one serial number for each that arrived"
                    )
            plan.append((line, got, came))
        short = any(got < line.quantity for line, got, _came in plan)
        why = clean_reason(reason, needed=short)
        arrived_reason = f"Received on transfer {transfer.number}"
        lost_reason = f"Did not arrive on transfer {transfer.number}: {why}"[:500]
        lines: list[TransferLine] = []
        for line, got, came in plan:
            item = await self.item(tenant_id, line.item_id)
            if got:
                await self._change(
                    tenant_id, item.id, transfer.to_location_id, line.lot_id, on_hand=got
                )
            if line.serials:
                for number in line.serials:
                    unit = await self._transfer_unit(
                        tenant_id, item, number, transfer.id, "in_transit"
                    )
                    here = number in came
                    await self._store.save_serial(
                        replace(
                            unit,
                            status="in_stock" if here else "written_off",
                            location_id=transfer.to_location_id if here else None,
                            transfer_id=None,
                            updated_at=self._now(),
                        )
                    )
                    await self._move(
                        tenant_id,
                        by,
                        "transfer_in" if here else "write_off",
                        item,
                        1,
                        to_location_id=transfer.to_location_id if here else None,
                        from_location_id=None if here else transfer.from_location_id,
                        serial_id=unit.id,
                        transfer_id=transfer.id,
                        reason=arrived_reason if here else lost_reason,
                    )
            else:
                if got:
                    await self._move(
                        tenant_id,
                        by,
                        "transfer_in",
                        item,
                        got,
                        to_location_id=transfer.to_location_id,
                        lot_id=line.lot_id,
                        transfer_id=transfer.id,
                        reason=arrived_reason,
                    )
                if got < line.quantity:
                    await self._move(
                        tenant_id,
                        by,
                        "write_off",
                        item,
                        line.quantity - got,
                        from_location_id=transfer.from_location_id,
                        lot_id=line.lot_id,
                        transfer_id=transfer.id,
                        reason=lost_reason,
                    )
            lines.append(replace(line, received=got))
        now = self._now()
        received = replace(
            transfer,
            status="received",
            lines=tuple(lines),
            reason=why,
            received_at=now,
            received_by=by.user_id,
            updated_at=now,
        )
        await self._store.save_transfer(received)
        return received

    async def cancel_transfer(
        self, tenant_id: UUID, by: Actor, transfer_id: UUID, *, reason: str
    ) -> Transfer:
        """A requested transfer is not wanted: what was held at the source is given back."""
        transfer = await self._locked_transfer(tenant_id, transfer_id)
        check_transfer_move(transfer.status, "cancelled")
        why = clean_reason(reason, needed=True)
        for line in transfer.lines:
            item = await self.item(tenant_id, line.item_id)
            await self._change(
                tenant_id,
                item.id,
                transfer.from_location_id,
                line.lot_id,
                allocated=-line.quantity,
            )
            for number in line.serials:
                unit = await self._transfer_unit(tenant_id, item, number, transfer.id, "allocated")
                await self._store.save_serial(
                    replace(unit, status="in_stock", transfer_id=None, updated_at=self._now())
                )
                await self._move(
                    tenant_id,
                    by,
                    "release",
                    item,
                    1,
                    from_location_id=transfer.from_location_id,
                    serial_id=unit.id,
                    transfer_id=transfer.id,
                    reason=f"Transfer {transfer.number} cancelled",
                )
            if not line.serials:
                await self._move(
                    tenant_id,
                    by,
                    "release",
                    item,
                    line.quantity,
                    from_location_id=transfer.from_location_id,
                    lot_id=line.lot_id,
                    transfer_id=transfer.id,
                    reason=f"Transfer {transfer.number} cancelled",
                )
        now = self._now()
        cancelled = replace(
            transfer,
            status="cancelled",
            reason=why,
            cancelled_at=now,
            cancelled_by=by.user_id,
            updated_at=now,
        )
        await self._store.save_transfer(cancelled)
        return cancelled

    async def _transfer_unit(
        self, tenant_id: UUID, item: Item, number: str, transfer_id: UUID, status: SerialStatus
    ) -> Serial:
        unit = await self._serial(tenant_id, item, number)
        if unit.transfer_id != transfer_id or unit.status != status:
            raise ConflictError(f"the serial {number} is no longer on this transfer")
        return unit

    # ---- many items at once --------------------------------------------------------------

    async def set_items_active(
        self, tenant_id: UUID, item_ids: Sequence[UUID], active: bool, by: Actor
    ) -> list[Item]:
        """Switch many items on or off at once, each kept in its history. An item of
        another organization is not found, and nothing is changed."""
        ids = list(dict.fromkeys(item_ids))
        if not ids:
            raise ValidationError("choose the items")
        if len(ids) > MAX_PAGE:
            raise ValidationError(f"at most {MAX_PAGE} items at once")
        found = [await self.item(tenant_id, item_id) for item_id in ids]
        changed: list[Item] = []
        for item in found:
            if item.active == active:
                changed.append(item)
                continue
            saved = replace(item, active=active, updated_at=self._now())
            await self._store.save_item(saved)
            await self._record(
                tenant_id, "item", item.id, "changed", _item_fields(item), _item_fields(saved), by
            )
            changed.append(saved)
        return changed

    # ---- photos --------------------------------------------------------------------------

    def _photo_store(self) -> Photos:
        if self._photos is None:
            raise ConflictError("photos are not set up here")
        return self._photos

    async def photos(self, tenant_id: UUID, item_id: UUID) -> list[Photo]:
        """The item's photos, the one shown first at the top."""
        item = await self.item(tenant_id, item_id)
        kept = await self._photo_store().of_item(tenant_id, item.id)
        main = item.photo_document_id
        if main is None or all(p.document_id != main for p in kept):
            main = kept[0].document_id if kept else None
        marked = [replace(p, main=p.document_id == main) for p in kept]
        return sorted(marked, key=lambda p: (not p.main, p.added_at))

    async def add_photo(
        self,
        tenant_id: UUID,
        by: UUID,
        item_id: UUID,
        *,
        data: bytes,
        content_type: str,
        title: str = "",
    ) -> Photo:
        item = await self.item(tenant_id, item_id)
        check_photo(data, content_type)
        store = self._photo_store()
        if len(await store.of_item(tenant_id, item.id)) >= MAX_PHOTOS:
            raise ConflictError(f"an item keeps at most {MAX_PHOTOS} photos: remove one first")
        name = clean_text(title, 120) or f"Photo of {item.code}"
        photo = await store.add(
            tenant_id, by, item.id, title=name, data=data, content_type=content_type
        )
        await self._record(
            tenant_id,
            "item",
            item.id,
            "changed",
            {"photo": None},
            {"photo": f"added {name}"},
            Actor(user_id=by),
        )
        return photo

    async def photo_file(
        self, tenant_id: UUID, item_id: UUID, document_id: UUID
    ) -> tuple[bytes, str]:
        await self.item(tenant_id, item_id)
        await self._known_photo(tenant_id, item_id, document_id)
        return await self._photo_store().file(tenant_id, item_id, document_id)

    async def _known_photo(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> Photo:
        for photo in await self._photo_store().of_item(tenant_id, item_id):
            if photo.document_id == document_id:
                return photo
        raise NotFoundError("that photo is not on this item")

    async def remove_photo(
        self, tenant_id: UUID, by: UUID, item_id: UUID, document_id: UUID
    ) -> None:
        """The photo's document is switched off (never deleted) and the removal kept in the
        item's history."""
        item = await self.item(tenant_id, item_id)
        photo = await self._known_photo(tenant_id, item.id, document_id)
        await self._photo_store().remove(tenant_id, item.id, document_id)
        if item.photo_document_id == document_id:
            await self._store.save_item(
                replace(item, photo_document_id=None, updated_at=self._now())
            )
        await self._record(
            tenant_id,
            "item",
            item.id,
            "changed",
            {"photo": f"had {photo.title}"},
            {"photo": f"removed {photo.title}"},
            Actor(user_id=by),
        )

    async def set_main_photo(
        self, tenant_id: UUID, by: UUID, item_id: UUID, document_id: UUID
    ) -> Item:
        """The photo shown first for the item."""
        item = await self.item(tenant_id, item_id)
        photo = await self._known_photo(tenant_id, item.id, document_id)
        changed = replace(item, photo_document_id=document_id, updated_at=self._now())
        await self._store.save_item(changed)
        await self._record(
            tenant_id,
            "item",
            item.id,
            "changed",
            {"main photo": None},
            {"main photo": photo.title},
            Actor(user_id=by),
        )
        return changed

    # ---- service areas -------------------------------------------------------------------

    async def service_areas(self, tenant_id: UUID, location_id: UUID) -> list[ServiceArea]:
        location = await self.location(tenant_id, location_id)
        return await self._store.areas_of(tenant_id, location.id)

    async def _area(self, tenant_id: UUID, area_id: UUID) -> ServiceArea:
        found = await self._store.get_area(tenant_id, area_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that service area is not on file")
        return found

    async def add_service_areas(
        self,
        tenant_id: UUID,
        by: UUID,
        location_id: UUID,
        *,
        postal_codes: Sequence[str],
        city: str = "",
        daily_limit: int | None = None,
        region: str = "",
        weekdays: Sequence[int] = (),
        starts_on: date | None = None,
        ends_on: date | None = None,
    ) -> list[ServiceArea]:
        """The location serves these ZIP codes (in this city, when given), on these days of
        the week and between these dates when given. A ZIP it already serves in that city is
        left as it is. Kept in the location's history."""
        location = await self.location(tenant_id, location_id)
        codes = list(dict.fromkeys(clean_zip(code) for code in postal_codes if code.strip()))
        if not codes:
            raise ValidationError("give at least one ZIP code")
        if len(codes) > MAX_AREAS_AT_ONCE:
            raise ValidationError(f"at most {MAX_AREAS_AT_ONCE} ZIP codes at once")
        place = clean_city(city)
        limit = check_daily_limit(daily_limit)
        state = clean_region(region)
        days = clean_weekdays(weekdays)
        first, last = check_window(starts_on, ends_on)
        kept = {
            (a.postal_code, a.city.casefold())
            for a in await self._store.areas_of(tenant_id, location.id)
        }
        added: list[ServiceArea] = []
        now = self._now()
        for code in codes:
            if (code, place.casefold()) in kept:
                continue
            area = ServiceArea(
                id=self._new_id(),
                tenant_id=tenant_id,
                location_id=location.id,
                postal_code=code,
                city=place,
                daily_limit=limit,
                created_at=now,
                updated_at=now,
                created_by=by,
                region=state,
                weekdays=days,
                starts_on=first,
                ends_on=last,
            )
            await self._store.add_area(area)
            added.append(area)
        if added:
            await self._record(
                tenant_id,
                "location",
                location.id,
                "changed",
                {"serves": None},
                {"serves": "added " + ", ".join(a.label for a in added)},
                Actor(user_id=by),
            )
        return added

    async def change_service_area(
        self,
        tenant_id: UUID,
        by: UUID,
        area_id: UUID,
        *,
        city: str,
        daily_limit: int | None,
        region: str | None = None,
        weekdays: Sequence[int] | None = None,
        window: tuple[date | None, date | None] | None = None,
    ) -> ServiceArea:
        """`region`, `weekdays` and `window` (the first and last day) left as None keep
        what the area has."""
        found = await self._area(tenant_id, area_id)
        first, last = (found.starts_on, found.ends_on) if window is None else check_window(*window)
        changed = replace(
            found,
            city=clean_city(city),
            daily_limit=check_daily_limit(daily_limit),
            region=found.region if region is None else clean_region(region),
            weekdays=found.weekdays if weekdays is None else clean_weekdays(weekdays),
            starts_on=first,
            ends_on=last,
            updated_at=self._now(),
        )
        await self._store.save_area(changed)

        def said(area: ServiceArea) -> str:
            return f"{area.label}, limit {area.daily_limit or 'none'}"

        await self._record(
            tenant_id,
            "location",
            found.location_id,
            "changed",
            {f"serves {found.postal_code}": said(found)},
            {f"serves {found.postal_code}": said(changed)},
            Actor(user_id=by),
        )
        return changed

    async def remove_service_area(self, tenant_id: UUID, by: UUID, area_id: UUID) -> None:
        found = await self._area(tenant_id, area_id)
        await self._store.remove_area(tenant_id, found.id)
        await self._record(
            tenant_id,
            "location",
            found.location_id,
            "changed",
            {"serves": None},
            {"serves": f"removed {found.label}"},
            Actor(user_id=by),
        )

    async def serving(
        self, tenant_id: UUID, postal_code: str, city: str = "", *, day: date | None = None
    ) -> list[tuple[ServiceArea, Location]]:
        """Which active locations serve this ZIP (and city), best first: the first serves
        it, the rest are fallbacks. Empty when none does. With a day, only areas served that
        day (inside their dates, on one of their days). For people, and for scheduling's
        route queue and booking through a port the host wires."""
        code = clean_zip(postal_code)
        areas = await self._store.areas_for(tenant_id, code)
        places: dict[UUID, Location] = {}
        for area in areas:
            if area.location_id not in places:
                found = await self._store.get_location(tenant_id, area.location_id)
                if found is not None and found.active:
                    places[found.id] = found
        usable = [a for a in areas if a.location_id in places and (day is None or a.serves_on(day))]
        codes = {key: value.code for key, value in places.items()}
        return [(area, places[area.location_id]) for area in ranked(usable, city, codes)]

    # ---- the dashboard -------------------------------------------------------------------

    async def top_items(
        self,
        tenant_id: UUID,
        kinds: Collection[MovementKind],
        start: date,
        end: date,
        limit: int = 10,
    ) -> list[ItemActivity]:
        """The items that moved most by these kinds of movement from `start` to `end`
        (both whole days, UTC), most units first."""
        if end < start:
            raise ValidationError("the end date is before the start date")
        if (end - start).days > 366:
            raise ValidationError("look at a year at most")
        since = datetime(start.year, start.month, start.day, tzinfo=UTC)
        until = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
        found: list[ItemActivity] = []
        for item_id, units, count in await self._store.most_moved(
            tenant_id, since, kinds, min(max(limit, 1), 50), until=until
        ):
            item = await self._store.get_item(tenant_id, item_id)
            if item is not None:
                found.append(ItemActivity(item_id, item.code, item.name, units, count))
        return found

    async def dashboard(self, tenant_id: UUID) -> Dashboard:
        """Counts of what needs looking at, stock by location, the items that moved most
        in the last days, and the latest movements. Read only."""
        purchasing = await self._purchasing.counts(tenant_id) if self._purchasing else None
        transfers = await self._store.transfer_counts(tenant_id)
        levels = await self._store.reorder_levels(tenant_id)
        low = sum(1 for item, available in levels if available <= item.reorder_point)
        below_par = len(await self.restock(tenant_id))
        places = {
            p.id: p
            for p in await self._store.locations(tenant_id, branch_id=None, active_only=True)
        }
        totals = await self._store.stock_by_location(tenant_id)
        by_location = [
            LocationStock(
                location_id=place_id,
                code=places[place_id].code,
                name=places[place_id].name,
                on_hand=on_hand,
                allocated=allocated,
            )
            for place_id, (on_hand, allocated) in totals.items()
            if place_id in places
        ]
        by_location.sort(key=lambda row: (-row.on_hand, row.code))
        since = self._now() - timedelta(days=DASHBOARD_DAYS)
        top: list[ItemActivity] = []
        for item_id, units, count in await self._store.most_moved(
            tenant_id, since, MOVED_KINDS, 10
        ):
            found = await self._store.get_item(tenant_id, item_id)
            if found is not None:
                top.append(ItemActivity(item_id, found.code, found.name, units, count))
        recent, _total = await self._store.movements(
            tenant_id, item_id=None, location_id=None, order_id=None, kind=None, limit=10, offset=0
        )
        return Dashboard(
            purchasing=purchasing,
            transfers_requested=transfers.get("requested", 0),
            transfers_shipped=transfers.get("shipped", 0),
            low_stock=low,
            below_par=below_par,
            serials=await self._store.serial_counts(tenant_id),
            by_location=by_location,
            top_items=top,
            recent=recent,
        )

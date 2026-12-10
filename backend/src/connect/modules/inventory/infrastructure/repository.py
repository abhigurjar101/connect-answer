"""Items, locations, lots, stock, serial units, movements, allocations and counts in the
tenant's database. A code or serial number used twice is a `ConflictError`; so is a
quantity the database refuses (below zero, or allocated above on hand)."""

from __future__ import annotations

import builtins
from collections.abc import Collection
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.inventory.domain.areas import ServiceArea
from connect.modules.inventory.domain.location_details import (
    location_details_of,
    stored_location_details,
)
from connect.modules.inventory.domain.stock import (
    Allocation,
    Count,
    Item,
    ItemDetails,
    Location,
    Lot,
    Movement,
    MovementKind,
    Place,
    RecordSource,
    Serial,
    SerialStatus,
    Settings,
    Stock,
    allocation_status_of,
    location_kind_of,
    movement_kind_of,
    serial_status_of,
)
from connect.modules.inventory.domain.transfers import (
    Change,
    ChangeKind,
    ParLevel,
    Transfer,
    TransferLine,
    TransferStatus,
    change_action_of,
    change_kind_of,
    transfer_status_of,
)
from connect.modules.inventory.infrastructure.models import (
    AllocationRow,
    ChangeRow,
    CounterRow,
    CountRow,
    ItemRow,
    LocationRow,
    LotRow,
    MovementRow,
    ParLevelRow,
    SerialRow,
    ServiceAreaRow,
    SettingsRow,
    StockRow,
    TransferLineRow,
    TransferRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow


def _source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def details_of(data: dict[str, Any] | None) -> ItemDetails:
    """The details as kept; a part missing or of the wrong type is its default."""
    raw = data or {}

    def text(key: str) -> str:
        value = raw.get(key)
        return value if isinstance(value, str) else ""

    def number(key: str, default: int) -> int:
        value = raw.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else default

    def flag(key: str) -> bool:
        return raw.get(key) is True

    price = raw.get("retail_price")
    associated: list[UUID] = []
    for value in raw.get("associated_item_ids") or []:
        try:
            associated.append(UUID(str(value)))
        except ValueError:
            continue
    return ItemDetails(
        product_group=text("product_group"),
        product_category=text("product_category"),
        reference_id=text("reference_id"),
        retail_price=price if isinstance(price, int) and not isinstance(price, bool) else None,
        billing_unit=text("billing_unit"),
        billing_quantity=number("billing_quantity", 1),
        calculate_billing=flag("calculate_billing"),
        reorder_quantity=number("reorder_quantity", 0),
        associated_item_ids=tuple(associated),
        maintenance_required=flag("maintenance_required"),
        maintenance_frequency=text("maintenance_frequency"),
        description=text("description"),
        video_url=text("video_url"),
        video_description=text("video_description"),
    )


def details_data(details: ItemDetails) -> dict[str, Any]:
    return {
        "product_group": details.product_group,
        "product_category": details.product_category,
        "reference_id": details.reference_id,
        "retail_price": details.retail_price,
        "billing_unit": details.billing_unit,
        "billing_quantity": details.billing_quantity,
        "calculate_billing": details.calculate_billing,
        "reorder_quantity": details.reorder_quantity,
        "associated_item_ids": [str(i) for i in details.associated_item_ids],
        "maintenance_required": details.maintenance_required,
        "maintenance_frequency": details.maintenance_frequency,
        "description": details.description,
        "video_url": details.video_url,
        "video_description": details.video_description,
    }


def _item(row: ItemRow) -> Item:
    return Item(
        id=row.id,
        tenant_id=row.tenant_id,
        code=row.code,
        name=row.name,
        billing_code=row.billing_code,
        manufacturer=row.manufacturer,
        unit=row.unit,
        serialized=row.serialized,
        lot_tracked=row.lot_tracked,
        reorder_point=row.reorder_point,
        active=row.active,
        unit_cost=row.unit_cost,
        cost_currency=row.cost_currency,
        purchase_unit=row.purchase_unit,
        units_per_purchase=row.units_per_purchase,
        photo_document_id=row.photo_document_id,
        details=details_of(row.details),
        low_alerted_at=row.low_alerted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _location(row: LocationRow) -> Location:
    return Location(
        id=row.id,
        tenant_id=row.tenant_id,
        code=row.code,
        name=row.name,
        kind=location_kind_of(row.kind),
        branch_id=row.branch_id,
        active=row.active,
        place=Place(
            line1=row.line1,
            line2=row.line2,
            city=row.city,
            region=row.region,
            postal_code=row.postal_code,
            contact_name=row.contact_name,
            phone=row.phone,
            email=row.email,
            fax=row.fax,
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        details=location_details_of(row.details),
    )


def _lot(row: LotRow) -> Lot:
    return Lot(
        id=row.id,
        tenant_id=row.tenant_id,
        item_id=row.item_id,
        number=row.number,
        expires_on=row.expires_on,
        expiry_alerted_at=row.expiry_alerted_at,
        created_at=row.created_at,
    )


def _stock(row: StockRow) -> Stock:
    return Stock(
        tenant_id=row.tenant_id,
        item_id=row.item_id,
        location_id=row.location_id,
        lot_id=row.lot_id,
        on_hand=row.on_hand,
        allocated=row.allocated,
        updated_at=row.updated_at,
    )


def _serial(row: SerialRow) -> Serial:
    return Serial(
        id=row.id,
        tenant_id=row.tenant_id,
        item_id=row.item_id,
        serial=row.serial,
        status=serial_status_of(row.status),
        location_id=row.location_id,
        lot_id=row.lot_id,
        order_id=row.order_id,
        order_item_id=row.order_item_id,
        transfer_id=row.transfer_id,
        asset_number=row.asset_number,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _place_values(place: Place) -> dict[str, str]:
    return {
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


def _transfer(row: TransferRow, lines: builtins.list[TransferLineRow]) -> Transfer:
    return Transfer(
        id=row.id,
        tenant_id=row.tenant_id,
        number=row.number,
        from_location_id=row.from_location_id,
        to_location_id=row.to_location_id,
        status=transfer_status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        lines=tuple(
            TransferLine(
                id=line.id,
                line_no=line.line_no,
                item_id=line.item_id,
                quantity=line.quantity,
                lot_id=line.lot_id,
                serials=tuple(str(s) for s in line.serials),
                received=line.received,
            )
            for line in sorted(lines, key=lambda x: x.line_no)
        ),
        note=row.note,
        tracking=row.tracking,
        reason=row.reason,
        requested_by=row.requested_by,
        shipped_at=row.shipped_at,
        shipped_by=row.shipped_by,
        received_at=row.received_at,
        received_by=row.received_by,
        cancelled_at=row.cancelled_at,
        cancelled_by=row.cancelled_by,
        by_module=row.by_module,
        kind=row.kind,
        assigned_to=row.assigned_to,
        route_on=row.route_on,
    )


def _par(row: ParLevelRow) -> ParLevel:
    return ParLevel(
        id=row.id,
        tenant_id=row.tenant_id,
        item_id=row.item_id,
        location_id=row.location_id,
        minimum=row.minimum,
        maximum=row.maximum,
        alerted_at=row.alerted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _change(row: ChangeRow) -> Change:
    fields: dict[str, tuple[str, str]] = {}
    for name, pair in row.fields.items():
        before, after = pair if isinstance(pair, list) else ("", "")
        fields[str(name)] = (str(before), str(after))
    return Change(
        id=row.id,
        tenant_id=row.tenant_id,
        record_kind=change_kind_of(row.record_kind),
        record_id=row.record_id,
        at=row.at,
        action=change_action_of(row.action),
        fields=fields,
        by_user=row.by_user,
        by_module=row.by_module,
    )


def _area(row: ServiceAreaRow) -> ServiceArea:
    return ServiceArea(
        id=row.id,
        tenant_id=row.tenant_id,
        location_id=row.location_id,
        postal_code=row.postal_code,
        city=row.city,
        daily_limit=row.daily_limit,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        region=row.region,
        weekdays=tuple(row.weekdays or ()),
        starts_on=row.starts_on,
        ends_on=row.ends_on,
    )


def _movement(row: MovementRow) -> Movement:
    return Movement(
        id=row.id,
        tenant_id=row.tenant_id,
        at=row.at,
        kind=movement_kind_of(row.kind),
        item_id=row.item_id,
        quantity=row.quantity,
        from_location_id=row.from_location_id,
        to_location_id=row.to_location_id,
        lot_id=row.lot_id,
        serial_id=row.serial_id,
        order_id=row.order_id,
        order_item_id=row.order_item_id,
        count_id=row.count_id,
        transfer_id=row.transfer_id,
        reason=row.reason,
        by_user=row.by_user,
        by_module=row.by_module,
    )


def _allocation(row: AllocationRow) -> Allocation:
    return Allocation(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        order_item_id=row.order_item_id,
        item_id=row.item_id,
        location_id=row.location_id,
        lot_id=row.lot_id,
        serial_id=row.serial_id,
        quantity=row.quantity,
        status=allocation_status_of(row.status),
        by_user=row.by_user,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlInventoryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _unique(self, row: Any, what: str) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError(what) from error

    # ---- items ---------------------------------------------------------------------------

    async def add_item(self, item: Item) -> None:
        await self._unique(
            ItemRow(
                id=item.id,
                tenant_id=item.tenant_id,
                code=item.code,
                name=item.name,
                billing_code=item.billing_code,
                manufacturer=item.manufacturer,
                unit=item.unit,
                serialized=item.serialized,
                lot_tracked=item.lot_tracked,
                reorder_point=item.reorder_point,
                active=item.active,
                unit_cost=item.unit_cost,
                cost_currency=item.cost_currency,
                purchase_unit=item.purchase_unit,
                units_per_purchase=item.units_per_purchase,
                photo_document_id=item.photo_document_id,
                details=details_data(item.details),
                created_at=item.created_at,
                updated_at=item.updated_at,
                source=item.source,
                legacy_id=item.legacy_id,
            ),
            f"the code {item.code} is already used",
        )

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        row = await self._session.scalar(
            select(ItemRow)
            .where(ItemRow.id == item_id, ItemRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _item(row) if row is not None else None

    async def save_item(self, item: Item) -> None:
        await self._session.execute(
            update(ItemRow)
            .where(ItemRow.id == item.id, ItemRow.tenant_id == item.tenant_id)
            .values(
                name=item.name,
                billing_code=item.billing_code,
                manufacturer=item.manufacturer,
                unit=item.unit,
                reorder_point=item.reorder_point,
                active=item.active,
                unit_cost=item.unit_cost,
                cost_currency=item.cost_currency,
                purchase_unit=item.purchase_unit,
                units_per_purchase=item.units_per_purchase,
                photo_document_id=item.photo_document_id,
                details=details_data(item.details),
                low_alerted_at=item.low_alerted_at,
                updated_at=item.updated_at,
            )
        )

    async def items(
        self, tenant_id: UUID, *, search: str, active_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Item], int]:
        where: list[Any] = [ItemRow.tenant_id == tenant_id]
        if active_only:
            where.append(ItemRow.active.is_(True))
        if search:
            like = f"%{search.replace('%', '').replace('_', '')}%"
            where.append(
                or_(
                    ItemRow.code.ilike(like),
                    ItemRow.name.ilike(like),
                    ItemRow.billing_code.ilike(like),
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(ItemRow).where(*where))
        rows = await self._session.scalars(
            select(ItemRow).where(*where).order_by(ItemRow.code).limit(limit).offset(offset)
        )
        return [_item(r) for r in rows], int(total or 0)

    # ---- locations -----------------------------------------------------------------------

    async def add_location(self, location: Location) -> None:
        await self._unique(
            LocationRow(
                id=location.id,
                tenant_id=location.tenant_id,
                code=location.code,
                name=location.name,
                kind=location.kind,
                branch_id=location.branch_id,
                active=location.active,
                **_place_values(location.place),
                created_at=location.created_at,
                updated_at=location.updated_at,
                source=location.source,
                legacy_id=location.legacy_id,
                details=stored_location_details(location.details),
            ),
            f"the code {location.code} is already used",
        )

    async def get_location(self, tenant_id: UUID, location_id: UUID) -> Location | None:
        row = await self._session.scalar(
            select(LocationRow)
            .where(LocationRow.id == location_id, LocationRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _location(row) if row is not None else None

    async def save_location(self, location: Location) -> None:
        await self._session.execute(
            update(LocationRow)
            .where(LocationRow.id == location.id, LocationRow.tenant_id == location.tenant_id)
            .values(
                name=location.name,
                branch_id=location.branch_id,
                active=location.active,
                updated_at=location.updated_at,
                details=stored_location_details(location.details),
                **_place_values(location.place),
            )
        )

    async def locations(
        self, tenant_id: UUID, *, branch_id: UUID | None, active_only: bool
    ) -> builtins.list[Location]:
        where: list[Any] = [LocationRow.tenant_id == tenant_id]
        if branch_id is not None:
            where.append(LocationRow.branch_id == branch_id)
        if active_only:
            where.append(LocationRow.active.is_(True))
        rows = await self._session.scalars(
            select(LocationRow).where(*where).order_by(LocationRow.code)
        )
        return [_location(r) for r in rows]

    # ---- lots ----------------------------------------------------------------------------

    async def get_lot(self, tenant_id: UUID, lot_id: UUID) -> Lot | None:
        row = await self._session.scalar(
            select(LotRow).where(LotRow.id == lot_id, LotRow.tenant_id == tenant_id)
        )
        return _lot(row) if row is not None else None

    async def lot_by_number(self, tenant_id: UUID, item_id: UUID, number: str) -> Lot | None:
        row = await self._session.scalar(
            select(LotRow)
            .where(
                LotRow.tenant_id == tenant_id, LotRow.item_id == item_id, LotRow.number == number
            )
            .execution_options(populate_existing=True)
        )
        return _lot(row) if row is not None else None

    async def add_lot(self, lot: Lot) -> None:
        await self._unique(
            LotRow(
                id=lot.id,
                tenant_id=lot.tenant_id,
                item_id=lot.item_id,
                number=lot.number,
                expires_on=lot.expires_on,
                created_at=lot.created_at,
            ),
            f"the lot {lot.number} is already on file",
        )

    async def save_lot(self, lot: Lot) -> None:
        await self._session.execute(
            update(LotRow)
            .where(LotRow.id == lot.id, LotRow.tenant_id == lot.tenant_id)
            .values(expires_on=lot.expires_on, expiry_alerted_at=lot.expiry_alerted_at)
        )

    async def lots(self, tenant_id: UUID, item_id: UUID) -> builtins.list[Lot]:
        rows = await self._session.scalars(
            select(LotRow)
            .where(LotRow.tenant_id == tenant_id, LotRow.item_id == item_id)
            .order_by(LotRow.expires_on.asc().nulls_last(), LotRow.number)
        )
        return [_lot(r) for r in rows]

    async def expiring_lots(self, tenant_id: UUID, by: date) -> builtins.list[Lot]:
        held = (
            select(StockRow.lot_id)
            .where(StockRow.tenant_id == tenant_id, StockRow.on_hand > 0)
            .scalar_subquery()
        )
        rows = await self._session.scalars(
            select(LotRow)
            .where(
                LotRow.tenant_id == tenant_id,
                LotRow.expires_on.is_not(None),
                LotRow.expires_on <= by,
                LotRow.expiry_alerted_at.is_(None),
                LotRow.id.in_(held),
            )
            .order_by(LotRow.expires_on)
            .limit(500)
        )
        return [_lot(r) for r in rows]

    # ---- stock ---------------------------------------------------------------------------

    def _place(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID, lot_id: UUID | None
    ) -> list[Any]:
        return [
            StockRow.tenant_id == tenant_id,
            StockRow.item_id == item_id,
            StockRow.location_id == location_id,
            StockRow.lot_id == lot_id if lot_id is not None else StockRow.lot_id.is_(None),
        ]

    async def lock_stock(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID, lot_id: UUID | None
    ) -> Stock:
        await self._session.execute(
            insert(StockRow)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                item_id=item_id,
                location_id=location_id,
                lot_id=lot_id,
                on_hand=0,
                allocated=0,
                updated_at=utcnow(),
            )
            .on_conflict_do_nothing(constraint="inventory_stock_place_unique")
        )
        row = await self._session.scalar(
            select(StockRow)
            .where(*self._place(tenant_id, item_id, location_id, lot_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise ConflictError("the stock row could not be held")
        return _stock(row)

    async def save_stock(self, stock: Stock) -> None:
        statement = (
            update(StockRow)
            .where(*self._place(stock.tenant_id, stock.item_id, stock.location_id, stock.lot_id))
            .values(on_hand=stock.on_hand, allocated=stock.allocated, updated_at=stock.updated_at)
        )
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                await self._session.execute(statement)
        except IntegrityError as error:
            raise ConflictError("stock cannot go below zero or below what is allocated") from error

    async def stock(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Stock], int]:
        where: list[Any] = [StockRow.tenant_id == tenant_id, StockRow.on_hand > 0]
        if item_id is not None:
            where.append(StockRow.item_id == item_id)
        if location_id is not None:
            where.append(StockRow.location_id == location_id)
        total = await self._session.scalar(select(func.count()).select_from(StockRow).where(*where))
        rows = await self._session.scalars(
            select(StockRow)
            .where(*where)
            .order_by(StockRow.item_id, StockRow.location_id, StockRow.lot_id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_stock(r) for r in rows], int(total or 0)

    async def sources(
        self, tenant_id: UUID, item_id: UUID, location_id: UUID | None, today: date
    ) -> builtins.list[Stock]:
        where: list[Any] = [
            StockRow.tenant_id == tenant_id,
            StockRow.item_id == item_id,
            StockRow.on_hand > StockRow.allocated,
            LocationRow.active.is_(True),
            or_(StockRow.lot_id.is_(None), LotRow.expires_on.is_(None), LotRow.expires_on >= today),
        ]
        if location_id is not None:
            where.append(StockRow.location_id == location_id)
        rows = await self._session.scalars(
            select(StockRow)
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .outerjoin(LotRow, LotRow.id == StockRow.lot_id)
            .where(*where)
            .order_by(LotRow.expires_on.asc().nulls_last(), LocationRow.code)
            .execution_options(populate_existing=True)
        )
        return [_stock(r) for r in rows]

    async def available(self, tenant_id: UUID, item_id: UUID) -> int:
        total = await self._session.scalar(
            select(func.coalesce(func.sum(StockRow.on_hand - StockRow.allocated), 0))
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .where(
                StockRow.tenant_id == tenant_id,
                StockRow.item_id == item_id,
                LocationRow.active.is_(True),
            )
        )
        return int(total or 0)

    async def reorder_levels(self, tenant_id: UUID) -> builtins.list[tuple[Item, int]]:
        free = (
            select(
                StockRow.item_id.label("item_id"),
                func.sum(StockRow.on_hand - StockRow.allocated).label("free"),
            )
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .where(StockRow.tenant_id == tenant_id, LocationRow.active.is_(True))
            .group_by(StockRow.item_id)
            .subquery()
        )
        rows = await self._session.execute(
            select(ItemRow, func.coalesce(free.c.free, 0))
            .outerjoin(free, free.c.item_id == ItemRow.id)
            .where(
                ItemRow.tenant_id == tenant_id,
                ItemRow.active.is_(True),
                ItemRow.reorder_point > 0,
            )
            .order_by(ItemRow.code)
            .execution_options(populate_existing=True)
        )
        return [(_item(row), int(left)) for row, left in rows.tuples()]

    # ---- serials -------------------------------------------------------------------------

    async def add_serial(self, serial: Serial) -> None:
        await self._unique(
            SerialRow(
                id=serial.id,
                tenant_id=serial.tenant_id,
                item_id=serial.item_id,
                serial=serial.serial,
                status=serial.status,
                location_id=serial.location_id,
                lot_id=serial.lot_id,
                order_id=serial.order_id,
                order_item_id=serial.order_item_id,
                transfer_id=serial.transfer_id,
                asset_number=serial.asset_number,
                created_at=serial.created_at,
                updated_at=serial.updated_at,
            ),
            f"the serial {serial.serial} is already on file",
        )

    async def serial_by_number(self, tenant_id: UUID, item_id: UUID, serial: str) -> Serial | None:
        row = await self._session.scalar(
            select(SerialRow)
            .where(
                SerialRow.tenant_id == tenant_id,
                SerialRow.item_id == item_id,
                SerialRow.serial == serial,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _serial(row) if row is not None else None

    async def lock_serial(self, tenant_id: UUID, serial_id: UUID) -> Serial | None:
        row = await self._session.scalar(
            select(SerialRow)
            .where(SerialRow.tenant_id == tenant_id, SerialRow.id == serial_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _serial(row) if row is not None else None

    async def save_serial(self, serial: Serial) -> None:
        await self._session.execute(
            update(SerialRow)
            .where(SerialRow.id == serial.id, SerialRow.tenant_id == serial.tenant_id)
            .values(
                status=serial.status,
                location_id=serial.location_id,
                lot_id=serial.lot_id,
                order_id=serial.order_id,
                order_item_id=serial.order_item_id,
                transfer_id=serial.transfer_id,
                asset_number=serial.asset_number,
                updated_at=serial.updated_at,
            )
        )

    async def serials(
        self,
        tenant_id: UUID,
        *,
        item_id: UUID | None,
        status: SerialStatus | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Serial], int]:
        where: list[Any] = [SerialRow.tenant_id == tenant_id]
        for column, value in (
            (SerialRow.item_id, item_id),
            (SerialRow.status, status),
            (SerialRow.location_id, location_id),
        ):
            if value is not None:
                where.append(column == value)
        total = await self._session.scalar(
            select(func.count()).select_from(SerialRow).where(*where)
        )
        rows = await self._session.scalars(
            select(SerialRow)
            .where(*where)
            .order_by(SerialRow.serial)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_serial(r) for r in rows], int(total or 0)

    async def free_serial(self, tenant_id: UUID, item_id: UUID, location_id: UUID) -> Serial | None:
        row = await self._session.scalar(
            select(SerialRow)
            .where(
                SerialRow.tenant_id == tenant_id,
                SerialRow.item_id == item_id,
                SerialRow.location_id == location_id,
                SerialRow.status == "in_stock",
            )
            .order_by(SerialRow.created_at, SerialRow.serial)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return _serial(row) if row is not None else None

    # ---- movements -----------------------------------------------------------------------

    async def add_movement(self, movement: Movement) -> None:
        self._session.add(
            MovementRow(
                id=movement.id,
                tenant_id=movement.tenant_id,
                at=movement.at,
                kind=movement.kind,
                item_id=movement.item_id,
                quantity=movement.quantity,
                from_location_id=movement.from_location_id,
                to_location_id=movement.to_location_id,
                lot_id=movement.lot_id,
                serial_id=movement.serial_id,
                order_id=movement.order_id,
                order_item_id=movement.order_item_id,
                count_id=movement.count_id,
                transfer_id=movement.transfer_id,
                reason=movement.reason,
                by_user=movement.by_user,
                by_module=movement.by_module,
            )
        )
        await self._session.flush()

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
        where: list[Any] = [MovementRow.tenant_id == tenant_id]
        if item_id is not None:
            where.append(MovementRow.item_id == item_id)
        if order_id is not None:
            where.append(MovementRow.order_id == order_id)
        if kind is not None:
            where.append(MovementRow.kind == kind)
        if location_id is not None:
            where.append(
                or_(
                    MovementRow.from_location_id == location_id,
                    MovementRow.to_location_id == location_id,
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(MovementRow).where(*where)
        )
        rows = await self._session.scalars(
            select(MovementRow)
            .where(*where)
            .order_by(MovementRow.at.desc(), MovementRow.seq.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_movement(r) for r in rows], int(total or 0)

    # ---- allocations ---------------------------------------------------------------------

    async def add_allocation(self, allocation: Allocation) -> None:
        await self._unique(
            AllocationRow(
                id=allocation.id,
                tenant_id=allocation.tenant_id,
                order_id=allocation.order_id,
                order_item_id=allocation.order_item_id,
                item_id=allocation.item_id,
                location_id=allocation.location_id,
                lot_id=allocation.lot_id,
                serial_id=allocation.serial_id,
                quantity=allocation.quantity,
                status=allocation.status,
                by_user=allocation.by_user,
                created_at=allocation.created_at,
                updated_at=allocation.updated_at,
            ),
            "that serial unit is already allocated",
        )

    async def save_allocation(self, allocation: Allocation) -> None:
        await self._session.execute(
            update(AllocationRow)
            .where(
                AllocationRow.id == allocation.id,
                AllocationRow.tenant_id == allocation.tenant_id,
            )
            .values(status=allocation.status, updated_at=allocation.updated_at)
        )

    async def allocations(
        self, tenant_id: UUID, order_id: UUID, *, held_only: bool
    ) -> builtins.list[Allocation]:
        query = (
            select(AllocationRow)
            .where(
                and_(AllocationRow.tenant_id == tenant_id, AllocationRow.order_id == order_id),
                AllocationRow.status == "held" if held_only else AllocationRow.id.is_not(None),
            )
            .order_by(AllocationRow.created_at, AllocationRow.id)
            .execution_options(populate_existing=True)
        )
        if held_only:
            query = query.with_for_update()
        rows = await self._session.scalars(query)
        return [_allocation(r) for r in rows]

    # ---- counts and settings -------------------------------------------------------------

    async def add_count(self, count: Count) -> None:
        self._session.add(
            CountRow(
                id=count.id,
                tenant_id=count.tenant_id,
                location_id=count.location_id,
                reason=count.reason,
                lines=[
                    {
                        "item_id": str(line.item_id),
                        "lot_id": str(line.lot_id) if line.lot_id else None,
                        "expected": line.expected,
                        "counted": line.counted,
                    }
                    for line in count.lines
                ],
                counted_at=count.counted_at,
                counted_by=count.counted_by,
            )
        )
        await self._session.flush()

    async def settings(self, tenant_id: UUID) -> Settings | None:
        row = await self._session.get(SettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Settings(
            tenant_id=row.tenant_id,
            expiry_warning_days=row.expiry_warning_days,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: Settings) -> None:
        values = {
            "expiry_warning_days": settings.expiry_warning_days,
            "updated_at": settings.updated_at or utcnow(),
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(SettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    # ---- numbers and figures -------------------------------------------------------------

    async def next_number(self, tenant_id: UUID, series: str) -> int:
        statement = (
            insert(CounterRow)
            .values(tenant_id=tenant_id, series=series, next_value=2)
            .on_conflict_do_update(
                index_elements=[CounterRow.tenant_id, CounterRow.series],
                set_={"next_value": CounterRow.next_value + 1},
            )
            .returning(CounterRow.next_value)
        )
        value = (await self._session.execute(statement)).scalar_one()
        return int(value) - 1

    async def stock_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        if not item_ids:
            return {}
        rows = await self._session.execute(
            select(StockRow.item_id, func.sum(StockRow.on_hand), func.sum(StockRow.allocated))
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .where(
                StockRow.tenant_id == tenant_id,
                StockRow.item_id.in_(list(item_ids)),
                LocationRow.active.is_(True),
            )
            .group_by(StockRow.item_id)
        )
        return {item: (int(on or 0), int(held or 0)) for item, on, held in rows.tuples()}

    async def available_by_location(self, tenant_id: UUID, item_id: UUID) -> dict[UUID, int]:
        rows = await self._session.execute(
            select(StockRow.location_id, func.sum(StockRow.on_hand - StockRow.allocated))
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .where(
                StockRow.tenant_id == tenant_id,
                StockRow.item_id == item_id,
                LocationRow.active.is_(True),
            )
            .group_by(StockRow.location_id)
        )
        return {where: int(free or 0) for where, free in rows.tuples() if int(free or 0) > 0}

    async def delivered_on(
        self, tenant_id: UUID, item_ids: Collection[UUID], order_item_ids: Collection[UUID]
    ) -> dict[UUID, int]:
        if not item_ids or not order_item_ids:
            return {}
        items, lines = list(item_ids), list(order_item_ids)
        found: dict[UUID, int] = {}
        units = await self._session.execute(
            select(SerialRow.item_id, func.count())
            .where(
                SerialRow.tenant_id == tenant_id,
                SerialRow.item_id.in_(items),
                SerialRow.status == "delivered",
                SerialRow.order_item_id.in_(lines),
            )
            .group_by(SerialRow.item_id)
        )
        for item, count in units.tuples():
            found[item] = found.get(item, 0) + int(count)
        bulk = await self._session.execute(
            select(AllocationRow.item_id, func.sum(AllocationRow.quantity))
            .where(
                AllocationRow.tenant_id == tenant_id,
                AllocationRow.item_id.in_(items),
                AllocationRow.status == "consumed",
                AllocationRow.serial_id.is_(None),
                AllocationRow.order_item_id.in_(lines),
            )
            .group_by(AllocationRow.item_id)
        )
        for item, quantity in bulk.tuples():
            found[item] = found.get(item, 0) + int(quantity or 0)
        return found

    # ---- transfers -----------------------------------------------------------------------

    async def add_transfer(self, transfer: Transfer) -> None:
        self._session.add(
            TransferRow(
                id=transfer.id,
                tenant_id=transfer.tenant_id,
                number=transfer.number,
                from_location_id=transfer.from_location_id,
                to_location_id=transfer.to_location_id,
                status=transfer.status,
                note=transfer.note,
                tracking=transfer.tracking,
                reason=transfer.reason,
                requested_by=transfer.requested_by,
                by_module=transfer.by_module,
                kind=transfer.kind,
                assigned_to=transfer.assigned_to,
                route_on=transfer.route_on,
                created_at=transfer.created_at,
                updated_at=transfer.updated_at,
            )
        )
        await self._session.flush()
        for line in transfer.lines:
            self._session.add(
                TransferLineRow(
                    id=line.id,
                    tenant_id=transfer.tenant_id,
                    transfer_id=transfer.id,
                    line_no=line.line_no,
                    item_id=line.item_id,
                    lot_id=line.lot_id,
                    quantity=line.quantity,
                    received=line.received,
                    serials=list(line.serials),
                )
            )
        await self._session.flush()

    async def _lines(self, transfer_ids: builtins.list[UUID]) -> dict[UUID, list[TransferLineRow]]:
        found: dict[UUID, list[TransferLineRow]] = {t: [] for t in transfer_ids}
        if not transfer_ids:
            return found
        rows = await self._session.scalars(
            select(TransferLineRow)
            .where(TransferLineRow.transfer_id.in_(transfer_ids))
            .execution_options(populate_existing=True)
        )
        for row in rows:
            found[row.transfer_id].append(row)
        return found

    async def _one_transfer(
        self, tenant_id: UUID, transfer_id: UUID, *, lock: bool
    ) -> Transfer | None:
        query = (
            select(TransferRow)
            .where(TransferRow.id == transfer_id, TransferRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        if row is None:
            return None
        return _transfer(row, (await self._lines([row.id]))[row.id])

    async def get_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None:
        return await self._one_transfer(tenant_id, transfer_id, lock=False)

    async def lock_transfer(self, tenant_id: UUID, transfer_id: UUID) -> Transfer | None:
        return await self._one_transfer(tenant_id, transfer_id, lock=True)

    async def save_transfer(self, transfer: Transfer) -> None:
        await self._session.execute(
            update(TransferRow)
            .where(TransferRow.id == transfer.id, TransferRow.tenant_id == transfer.tenant_id)
            .values(
                status=transfer.status,
                tracking=transfer.tracking,
                reason=transfer.reason,
                shipped_at=transfer.shipped_at,
                shipped_by=transfer.shipped_by,
                received_at=transfer.received_at,
                received_by=transfer.received_by,
                cancelled_at=transfer.cancelled_at,
                cancelled_by=transfer.cancelled_by,
                kind=transfer.kind,
                assigned_to=transfer.assigned_to,
                route_on=transfer.route_on,
                updated_at=transfer.updated_at,
            )
        )
        for line in transfer.lines:
            await self._session.execute(
                update(TransferLineRow)
                .where(
                    TransferLineRow.id == line.id,
                    TransferLineRow.tenant_id == transfer.tenant_id,
                )
                .values(received=line.received)
            )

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
        where: list[Any] = [TransferRow.tenant_id == tenant_id]
        if statuses:
            where.append(TransferRow.status.in_(list(statuses)))
        if location_id is not None:
            where.append(
                or_(
                    TransferRow.from_location_id == location_id,
                    TransferRow.to_location_id == location_id,
                )
            )
        if item_id is not None:
            where.append(
                TransferRow.id.in_(
                    select(TransferLineRow.transfer_id).where(
                        TransferLineRow.tenant_id == tenant_id, TransferLineRow.item_id == item_id
                    )
                )
            )
        if search:
            like = f"%{search.replace('%', '').replace('_', '')}%"
            where.append(or_(TransferRow.number.ilike(like), TransferRow.note.ilike(like)))
        total = await self._session.scalar(
            select(func.count()).select_from(TransferRow).where(*where)
        )
        rows = list(
            await self._session.scalars(
                select(TransferRow)
                .where(*where)
                .order_by(TransferRow.created_at.desc(), TransferRow.number.desc())
                .limit(limit)
                .offset(offset)
                .execution_options(populate_existing=True)
            )
        )
        lines = await self._lines([row.id for row in rows])
        return [_transfer(row, lines[row.id]) for row in rows], int(total or 0)

    async def transfer_totals(
        self, tenant_id: UUID, item_ids: Collection[UUID]
    ) -> dict[UUID, tuple[int, int]]:
        if not item_ids:
            return {}
        rows = await self._session.execute(
            select(TransferLineRow.item_id, TransferRow.status, func.sum(TransferLineRow.quantity))
            .join(TransferRow, TransferRow.id == TransferLineRow.transfer_id)
            .where(
                TransferRow.tenant_id == tenant_id,
                TransferRow.status.in_(["requested", "shipped"]),
                TransferLineRow.item_id.in_(list(item_ids)),
            )
            .group_by(TransferLineRow.item_id, TransferRow.status)
        )
        found: dict[UUID, tuple[int, int]] = {}
        for item, status, quantity in rows.tuples():
            held, moving = found.get(item, (0, 0))
            if status == "requested":
                held += int(quantity or 0)
            else:
                moving += int(quantity or 0)
            found[item] = (held, moving)
        return found

    async def inbound(self, tenant_id: UUID) -> dict[tuple[UUID, UUID], int]:
        rows = await self._session.execute(
            select(
                TransferLineRow.item_id,
                TransferRow.to_location_id,
                func.sum(TransferLineRow.quantity),
            )
            .join(TransferRow, TransferRow.id == TransferLineRow.transfer_id)
            .where(
                TransferRow.tenant_id == tenant_id,
                TransferRow.status.in_(["requested", "shipped"]),
            )
            .group_by(TransferLineRow.item_id, TransferRow.to_location_id)
        )
        return {(item, where): int(quantity or 0) for item, where, quantity in rows.tuples()}

    # ---- par levels ----------------------------------------------------------------------

    async def add_par(self, par: ParLevel) -> None:
        await self._unique(
            ParLevelRow(
                id=par.id,
                tenant_id=par.tenant_id,
                item_id=par.item_id,
                location_id=par.location_id,
                minimum=par.minimum,
                maximum=par.maximum,
                alerted_at=par.alerted_at,
                created_at=par.created_at,
                updated_at=par.updated_at,
            ),
            "the item already has a par level there",
        )

    async def get_par(self, tenant_id: UUID, par_id: UUID) -> ParLevel | None:
        row = await self._session.scalar(
            select(ParLevelRow)
            .where(ParLevelRow.id == par_id, ParLevelRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _par(row) if row is not None else None

    async def par_for(self, tenant_id: UUID, item_id: UUID, location_id: UUID) -> ParLevel | None:
        row = await self._session.scalar(
            select(ParLevelRow)
            .where(
                ParLevelRow.tenant_id == tenant_id,
                ParLevelRow.item_id == item_id,
                ParLevelRow.location_id == location_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _par(row) if row is not None else None

    async def save_par(self, par: ParLevel) -> None:
        await self._session.execute(
            update(ParLevelRow)
            .where(ParLevelRow.id == par.id, ParLevelRow.tenant_id == par.tenant_id)
            .values(
                minimum=par.minimum,
                maximum=par.maximum,
                alerted_at=par.alerted_at,
                updated_at=par.updated_at,
            )
        )

    async def remove_par(self, tenant_id: UUID, par_id: UUID) -> None:
        await self._session.execute(
            delete(ParLevelRow).where(ParLevelRow.id == par_id, ParLevelRow.tenant_id == tenant_id)
        )

    async def par_levels(
        self, tenant_id: UUID, *, item_id: UUID | None, location_id: UUID | None
    ) -> builtins.list[ParLevel]:
        where: list[Any] = [ParLevelRow.tenant_id == tenant_id]
        if item_id is not None:
            where.append(ParLevelRow.item_id == item_id)
        if location_id is not None:
            where.append(ParLevelRow.location_id == location_id)
        rows = await self._session.scalars(
            select(ParLevelRow)
            .join(ItemRow, ItemRow.id == ParLevelRow.item_id)
            .join(LocationRow, LocationRow.id == ParLevelRow.location_id)
            .where(*where)
            .order_by(ItemRow.code, LocationRow.code)
            .execution_options(populate_existing=True)
        )
        return [_par(r) for r in rows]

    # ---- change history ------------------------------------------------------------------

    async def add_change(self, change: Change) -> None:
        self._session.add(
            ChangeRow(
                id=change.id,
                tenant_id=change.tenant_id,
                record_kind=change.record_kind,
                record_id=change.record_id,
                at=change.at,
                action=change.action,
                fields={name: list(pair) for name, pair in change.fields.items()},
                by_user=change.by_user,
                by_module=change.by_module,
            )
        )
        await self._session.flush()

    async def changes(
        self,
        tenant_id: UUID,
        kinds: Collection[ChangeKind],
        record_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Change], int]:
        where: list[Any] = [
            ChangeRow.tenant_id == tenant_id,
            ChangeRow.record_kind.in_(list(kinds)),
            ChangeRow.record_id == record_id,
        ]
        total = await self._session.scalar(
            select(func.count()).select_from(ChangeRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ChangeRow)
            .where(*where)
            .order_by(ChangeRow.at.desc(), ChangeRow.seq.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_change(r) for r in rows], int(total or 0)

    # ---- service areas -------------------------------------------------------------------

    async def add_area(self, area: ServiceArea) -> None:
        await self._unique(
            ServiceAreaRow(
                id=area.id,
                tenant_id=area.tenant_id,
                location_id=area.location_id,
                postal_code=area.postal_code,
                city=area.city,
                daily_limit=area.daily_limit,
                created_at=area.created_at,
                updated_at=area.updated_at,
                created_by=area.created_by,
                region=area.region,
                weekdays=list(area.weekdays),
                starts_on=area.starts_on,
                ends_on=area.ends_on,
            ),
            f"the location already serves {area.label}",
        )

    async def get_area(self, tenant_id: UUID, area_id: UUID) -> ServiceArea | None:
        row = await self._session.scalar(
            select(ServiceAreaRow)
            .where(ServiceAreaRow.id == area_id, ServiceAreaRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _area(row) if row is not None else None

    async def save_area(self, area: ServiceArea) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    update(ServiceAreaRow)
                    .where(ServiceAreaRow.id == area.id, ServiceAreaRow.tenant_id == area.tenant_id)
                    .values(
                        city=area.city,
                        daily_limit=area.daily_limit,
                        updated_at=area.updated_at,
                        region=area.region,
                        weekdays=list(area.weekdays),
                        starts_on=area.starts_on,
                        ends_on=area.ends_on,
                    )
                )
        except IntegrityError as error:
            raise ConflictError(f"the location already serves {area.label}") from error

    async def remove_area(self, tenant_id: UUID, area_id: UUID) -> None:
        await self._session.execute(
            delete(ServiceAreaRow).where(
                ServiceAreaRow.id == area_id, ServiceAreaRow.tenant_id == tenant_id
            )
        )

    async def areas_of(self, tenant_id: UUID, location_id: UUID) -> builtins.list[ServiceArea]:
        rows = await self._session.scalars(
            select(ServiceAreaRow)
            .where(ServiceAreaRow.tenant_id == tenant_id, ServiceAreaRow.location_id == location_id)
            .order_by(ServiceAreaRow.postal_code, ServiceAreaRow.city)
            .execution_options(populate_existing=True)
        )
        return [_area(r) for r in rows]

    async def areas_for(self, tenant_id: UUID, postal_code: str) -> builtins.list[ServiceArea]:
        rows = await self._session.scalars(
            select(ServiceAreaRow)
            .join(LocationRow, LocationRow.id == ServiceAreaRow.location_id)
            .where(
                ServiceAreaRow.tenant_id == tenant_id,
                ServiceAreaRow.postal_code == postal_code,
                LocationRow.active.is_(True),
            )
            .order_by(LocationRow.code, ServiceAreaRow.city)
            .execution_options(populate_existing=True)
        )
        return [_area(r) for r in rows]

    # ---- the dashboard -------------------------------------------------------------------

    async def transfer_counts(self, tenant_id: UUID) -> dict[TransferStatus, int]:
        rows = await self._session.execute(
            select(TransferRow.status, func.count())
            .where(TransferRow.tenant_id == tenant_id)
            .group_by(TransferRow.status)
        )
        return {transfer_status_of(status): int(n) for status, n in rows.tuples()}

    async def serial_counts(self, tenant_id: UUID) -> dict[SerialStatus, int]:
        rows = await self._session.execute(
            select(SerialRow.status, func.count())
            .where(SerialRow.tenant_id == tenant_id)
            .group_by(SerialRow.status)
        )
        return {serial_status_of(status): int(n) for status, n in rows.tuples()}

    async def stock_by_location(self, tenant_id: UUID) -> dict[UUID, tuple[int, int]]:
        rows = await self._session.execute(
            select(StockRow.location_id, func.sum(StockRow.on_hand), func.sum(StockRow.allocated))
            .join(LocationRow, LocationRow.id == StockRow.location_id)
            .where(StockRow.tenant_id == tenant_id, LocationRow.active.is_(True))
            .group_by(StockRow.location_id)
            .having(func.sum(StockRow.on_hand) > 0)
        )
        return {where: (int(on or 0), int(held or 0)) for where, on, held in rows.tuples()}

    async def most_moved(
        self,
        tenant_id: UUID,
        since: datetime,
        kinds: Collection[MovementKind],
        limit: int,
        *,
        until: datetime | None = None,
    ) -> builtins.list[tuple[UUID, int, int]]:
        units = func.sum(MovementRow.quantity)
        where: list[Any] = [
            MovementRow.tenant_id == tenant_id,
            MovementRow.at >= since,
            MovementRow.kind.in_(list(kinds)),
        ]
        if until is not None:
            where.append(MovementRow.at < until)
        rows = await self._session.execute(
            select(MovementRow.item_id, units, func.count())
            .where(*where)
            .group_by(MovementRow.item_id)
            .order_by(units.desc(), MovementRow.item_id)
            .limit(limit)
        )
        return [(item, int(moved or 0), int(n)) for item, moved, n in rows.tuples()]

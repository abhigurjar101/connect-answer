"""Inventory, and the wiring from a module's port to it.

`inventory` imports no other module. Whether a branch is the organization's is asked of
`tenants`; a low-stock, expiring-lot or below-par item is raised in `workqueue`; what is on
order is read from `payables`' purchase orders and which order items are on a running
rental from `billing`'s rentals, both on the same tenant session. Orders hold, give back
and consume stock for their items, and take back the units an exchange swapped, through
orders' `Stock` port, wired here to `OrderStock`, so neither module imports the other.
An item's photos are kept by `documents` as documents owned by the item (`ItemPhotos`),
in the object store of the environment; the dashboard's purchasing counts are read from
`payables` on the same session.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import NoFiles, document_service, object_store
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.billing.infrastructure.models import RentalRow
from connect.modules.documents.application.ports import FileStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.inventory.api.dependencies import InventoryRuntime
from connect.modules.inventory.application.service import (
    BELOW_PAR,
    LOT_EXPIRING,
    LOW_STOCK,
    InventoryService,
)
from connect.modules.inventory.domain.insight import Photo, PurchasingCounts
from connect.modules.inventory.domain.stock import Actor, Allocation, Item, Location, Lot
from connect.modules.inventory.domain.transfers import ParLevel
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore
from connect.modules.orders.domain.delivery import StockHold
from connect.modules.payables.infrastructure.repository import SqlPayablesStore
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

OWNER = "inventory"
ITEM_RECORD = "inventory_item"
"""How an inventory item is named as the record of a "Needs you" item, and as the owner
of its photos in `documents`."""
PHOTO_KIND = "OT"
"""Other: the client's document list has no photo kind."""


class TenantBranches:
    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        found = await self._branches.get(tenant_id, branch_id)
        return found is not None and found.tenant_id == tenant_id


class StockNeedsYou:
    """A "Needs you" item on the inventory item, kept by `workqueue`. A person closes it
    once stock is ordered, moved or written off."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def _raise(self, item: Item, kind: str, summary: str, details: dict[str, str]) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=item.tenant_id,
                kind=kind,
                record_type=ITEM_RECORD,
                record_id=item.id,
                summary=summary,
                raised_by="stock",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details=details,
                source="inventory",
            )
        )

    async def raise_low_stock(self, item: Item, available: int, summary: str) -> None:
        await self._raise(item, LOW_STOCK, summary, {"available": str(available)})

    async def raise_expiring(self, item: Item, lot: Lot, summary: str) -> None:
        await self._raise(item, LOT_EXPIRING, summary, {"lot_id": str(lot.id)})

    async def raise_below_par(
        self, item: Item, location: Location, par: ParLevel, summary: str
    ) -> None:
        await self._raise(
            item,
            BELOW_PAR,
            summary,
            {"location_id": str(location.id), "par_level_id": str(par.id)},
        )


class PayablesOnOrder:
    """What is on order, read from payables' purchase orders on the same session."""

    def __init__(self, session: AsyncSession) -> None:
        self._orders = SqlPayablesStore(session)

    async def on_order(self, tenant_id: UUID, item_ids: Collection[UUID]) -> dict[UUID, int]:
        return await self._orders.on_order(tenant_id, list(item_ids))

    async def counts(self, tenant_id: UUID) -> PurchasingCounts:
        vendors, orders, purchases = await self._orders.counts(tenant_id)
        return PurchasingCounts(
            active_vendors=vendors, open_orders=orders, open_purchases=purchases
        )


class ItemPhotos:
    """Inventory's `Photos` port: an item's photos as documents owned by the item."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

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
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=ITEM_RECORD,
            owner_id=item_id,
            kind=PHOTO_KIND,
            title=title,
            data=data,
            content_type=content_type,
            page_count=1,
        )
        return Photo(
            document_id=document.id,
            title=document.title,
            content_type=document.content_type,
            added_at=document.received_at,
            size_bytes=document.size_bytes,
            added_by=document.created_by,
        )

    async def of_item(self, tenant_id: UUID, item_id: UUID) -> list[Photo]:
        found, _total = await self._documents.of_owner(tenant_id, ITEM_RECORD, item_id, limit=50)
        photos = [
            Photo(
                document_id=d.id,
                title=d.title,
                content_type=d.content_type,
                added_at=d.received_at,
                size_bytes=d.size_bytes,
                added_by=d.created_by,
            )
            for d in found
            if d.owner_type == ITEM_RECORD
            and d.owner_id == item_id
            and d.active
            and d.content_type.startswith("image/")
        ]
        return sorted(photos, key=lambda p: p.added_at)

    async def file(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> tuple[bytes, str]:
        found = await self._documents.download(tenant_id, document_id)
        if found.document.owner_type != ITEM_RECORD or found.document.owner_id != item_id:
            raise NotFoundError("that photo is not on this item")
        return found.data, found.version.content_type

    async def remove(self, tenant_id: UUID, item_id: UUID, document_id: UUID) -> None:
        found = await self._documents.existing(tenant_id, document_id)
        if found.owner_type != ITEM_RECORD or found.owner_id != item_id:
            raise NotFoundError("that photo is not on this item")
        await self._documents.set_active(tenant_id, document_id, False)


class BillingRentals:
    """The order items on a rental billing still charges for (status active)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def running(self, tenant_id: UUID) -> set[UUID]:
        rows = await self._session.scalars(
            select(RentalRow.order_item_id).where(
                RentalRow.tenant_id == tenant_id, RentalRow.status == "active"
            )
        )
        return set(rows)


def inventory_service(session: AsyncSession, files: FileStore | None = None) -> InventoryService:
    """Inventory on a tenant's session: what a module's own port is wired to. Photos are
    kept in `files` (none given: \"not connected\")."""
    return InventoryService(
        SqlInventoryStore(session),
        TenantBranches(session),
        queue=StockNeedsYou(session),
        purchasing=PayablesOnOrder(session),
        rentals=BillingRentals(session),
        photos=ItemPhotos(document_service(session, files or NoFiles())),
    )


def _hold(allocation: Allocation) -> StockHold:
    return StockHold(
        order_item_id=allocation.order_item_id,
        item_id=allocation.item_id,
        location_id=allocation.location_id,
        quantity=allocation.quantity,
        status=allocation.status,
        lot_id=allocation.lot_id,
        serial_id=allocation.serial_id,
    )


class OrderStock:
    """Orders' `Stock` port: an order's stock, kept by `inventory`."""

    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def allocate(
        self,
        tenant_id: UUID,
        order_id: UUID,
        order_item_id: UUID,
        item_id: UUID,
        quantity: int,
        *,
        location_id: UUID | None,
        serial: str,
        by: UUID | None,
        by_module: str,
    ) -> list[StockHold]:
        made = await self._inventory.allocate(
            tenant_id,
            Actor(user_id=by, module=by_module),
            order_id=order_id,
            order_item_id=order_item_id,
            item_id=item_id,
            quantity=quantity,
            location_id=location_id,
            serial=serial,
        )
        return [_hold(a) for a in made]

    async def holds(self, tenant_id: UUID, order_id: UUID) -> list[StockHold]:
        return [_hold(a) for a in await self._inventory.allocations(tenant_id, order_id)]

    async def release(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        order_item_id: UUID | None,
        by: UUID | None,
        by_module: str,
    ) -> int:
        return await self._inventory.release(
            tenant_id, Actor(user_id=by, module=by_module), order_id, order_item_id
        )

    async def consume(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, by_module: str
    ) -> int:
        return await self._inventory.consume(
            tenant_id, Actor(user_id=by, module=by_module), order_id
        )

    async def return_units(
        self,
        tenant_id: UUID,
        order_id: UUID,
        units: Sequence[tuple[UUID, UUID]],
        *,
        reason: str,
        by: UUID | None,
        by_module: str,
    ) -> int:
        return await self._inventory.return_from_order(
            tenant_id,
            Actor(user_id=by, module=by_module),
            order_id=order_id,
            units=units,
            reason=reason,
        )


def build_inventory_runtime(settings: Settings | None = None) -> InventoryRuntime:
    files = object_store(settings) if settings is not None else None
    return InventoryRuntime(service=lambda session: inventory_service(session, files))


class ServingLocations:
    """Which inventory location serves a ZIP, for another module's port (scheduling's
    route queue and booking): the location ids best first, with each one's daily limit
    there (None: no limit). Empty when no location serves it."""

    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def serving(
        self, tenant_id: UUID, postal_code: str, city: str = ""
    ) -> list[tuple[UUID, int | None]]:
        found = await self._inventory.serving(tenant_id, postal_code, city)
        return [(location.id, area.daily_limit) for area, location in found]

"""Intake's `StockHolds` port: an order's stock, held by `inventory` through `orders`; and
its `Deliveries` port: a patient's delivered orders, for Medicare's supplier call rule.

Intake never imports `inventory` or `orders`. Each line is held with orders' own delivery
service (which refuses a cancelled, completed or delivered order) and recorded by
inventory as a movement made by the module `intake`. Inventory picks the serial of a
serialised item and the lot that expires first. What is held is read back with each item's
code and name, its location, lot and serial: business data only.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.inventory.wiring import inventory_service
from connect.composition.orders.wiring import delivery_service
from connect.modules.intake.application.ports import HeldStock, StockLine, StockOutcome
from connect.modules.intake.domain.calls import Delivered
from connect.modules.inventory.application.service import InventoryService
from connect.modules.orders.infrastructure.delivery import DeliveryRow
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

BY = "intake"


class IntakeStock:
    def __init__(self, session: AsyncSession) -> None:
        self._orders = SqlOrderStore(session)
        self._delivery = delivery_service(session)
        self._inventory: InventoryService = inventory_service(session)

    async def hold(
        self, tenant_id: UUID, order_id: UUID, lines: Sequence[StockLine]
    ) -> StockOutcome:
        order = await self._orders.get(tenant_id, order_id)
        if order is None:
            raise NotFoundError("that order is not in your records")
        already = {
            h.order_item_id
            for h in await self._delivery.held(tenant_id, order_id)
            if h.status in ("held", "consumed")
        }
        used: set[UUID] = set()
        short: list[str] = []
        for line in lines:
            target = next(
                (
                    item
                    for item in order.items
                    if item.code.strip().upper() == line.hcpcs.upper() and item.id not in used
                ),
                None,
            )
            if target is None:
                continue
            used.add(target.id)
            if target.id in already:
                continue
            try:
                await self._delivery.allocate(
                    tenant_id,
                    order_id,
                    target.id,
                    inventory_item_id=line.item_id,
                    quantity=line.quantity,
                    by=None,
                    by_module=BY,
                )
            except ConflictError, ValidationError:
                short.append(line.label)
        return StockOutcome(tuple(await self.held(tenant_id, order_id)), tuple(short))

    async def held(self, tenant_id: UUID, order_id: UUID) -> list[HeldStock]:
        found: list[HeldStock] = []
        for hold in await self._delivery.held(tenant_id, order_id):
            item = await self._inventory.item(tenant_id, hold.item_id)
            location = await self._inventory.location(tenant_id, hold.location_id)
            lot = ""
            if hold.lot_id is not None:
                lots = await self._inventory.lots(tenant_id, item.id)
                lot = next((x.number for x in lots if x.id == hold.lot_id), "")
            serial = ""
            if hold.serial_id is not None:
                units, _total = await self._inventory.serials(tenant_id, item_id=item.id, limit=200)
                serial = next((u.serial for u in units if u.id == hold.serial_id), "")
            found.append(
                HeldStock(
                    item_id=item.id,
                    item=f"{item.code} {item.name}".strip(),
                    quantity=hold.quantity,
                    status=hold.status,
                    location=location.name,
                    lot=lot,
                    serial=serial,
                )
            )
        return found

    async def release(self, tenant_id: UUID, order_id: UUID) -> int:
        return await self._delivery.release(tenant_id, order_id, by=None, by_module=BY)


class IntakeDeliveries:
    """Intake's `Deliveries` port: a patient's delivered orders, read from orders' own
    tables (`orders_orders` and `orders_deliveries`) in one query. Ids and times only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def delivered(self, tenant_id: UUID, contact_id: UUID) -> list[Delivered]:
        rows = await self._session.execute(
            select(DeliveryRow.order_id, DeliveryRow.delivered_at)
            .join(
                OrderRow,
                (OrderRow.tenant_id == DeliveryRow.tenant_id)
                & (OrderRow.id == DeliveryRow.order_id),
            )
            .where(
                DeliveryRow.tenant_id == tenant_id,
                DeliveryRow.status == "delivered",
                DeliveryRow.delivered_at.is_not(None),
                OrderRow.contact_id == contact_id,
                OrderRow.self_pay.is_(False),
                OrderRow.status != "cancelled",
            )
        )
        return [Delivered(order_id, at) for order_id, at in rows.all() if at is not None]

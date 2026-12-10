"""An order's stock and delivery: holding stock for an order item, giving it back, and
delivering the order, which consumes what is held. Delivering an exchange also takes back
the serial units it swapped, from the order it was made from.

Stock is reached only through the `Stock` port, wired by the host to the shared
`inventory` module. Who may do it is decided before the call. An order of another
organization is answered as not found; a cancelled order holds no stock and is not
delivered; an order is delivered once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.orders.application.ports import DeliveryStore, OrderStore, ScanGate, Stock
from connect.modules.orders.domain.delivery import (
    Delivery,
    DeliveryMethod,
    StockHold,
    clean_note,
    swapped_units,
)
from connect.modules.orders.domain.orders import Order
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow


class DeliveryService:
    def __init__(
        self,
        store: DeliveryStore,
        orders: OrderStore,
        *,
        stock: Stock | None = None,
        scans: ScanGate | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._orders = orders
        self._stock = stock
        self._scans = scans
        self._now = now

    def _inventory(self) -> Stock:
        if self._stock is None:
            raise ServiceUnavailableError("inventory is not connected")
        return self._stock

    async def _order(self, tenant_id: UUID, order_id: UUID, *, lock: bool = False) -> Order:
        found = (
            await self._orders.lock(tenant_id, order_id)
            if lock
            else await self._orders.get(tenant_id, order_id)
        )
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    # ---- stock ---------------------------------------------------------------------------

    async def allocate(
        self,
        tenant_id: UUID,
        order_id: UUID,
        order_item_id: UUID,
        *,
        inventory_item_id: UUID,
        quantity: int | None = None,
        location_id: UUID | None = None,
        serial: str = "",
        by: UUID | None,
        by_module: str = "",
    ) -> list[StockHold]:
        """Hold stock for one item of the order, the item's quantity unless another is
        given."""
        order = await self._order(tenant_id, order_id, lock=True)
        if order.status in ("cancelled", "done"):
            raise ConflictError("a cancelled or completed order holds no new stock")
        item = next((i for i in order.items if i.id == order_item_id), None)
        if item is None:
            raise NotFoundError("that item is not on the order")
        delivered = await self._store.get(tenant_id, order_id)
        if delivered is not None and delivered.status == "delivered":
            raise ConflictError("the order is already delivered")
        return await self._inventory().allocate(
            tenant_id,
            order_id,
            order_item_id,
            inventory_item_id,
            quantity or item.quantity,
            # Without a location or a serial, stock comes from the order's warehouse.
            location_id=location_id if location_id is not None or serial else order.warehouse_id,
            serial=serial,
            by=by,
            by_module=by_module or "orders",
        )

    async def held(self, tenant_id: UUID, order_id: UUID) -> list[StockHold]:
        await self._order(tenant_id, order_id)
        return await self._inventory().holds(tenant_id, order_id)

    async def release(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        order_item_id: UUID | None = None,
        by: UUID | None,
        by_module: str = "",
    ) -> int:
        await self._order(tenant_id, order_id)
        return await self._inventory().release(
            tenant_id, order_id, order_item_id=order_item_id, by=by, by_module=by_module or "orders"
        )

    async def order_cancelled(self, tenant_id: UUID, order_id: UUID, *, by: UUID | None) -> int:
        """Called in the same transaction when the order is cancelled: what it held goes
        back. Nothing when inventory is not connected."""
        if self._stock is None:
            return 0
        return await self._stock.release(
            tenant_id, order_id, order_item_id=None, by=by, by_module="orders"
        )

    # ---- delivery ------------------------------------------------------------------------

    async def delivery(self, tenant_id: UUID, order_id: UUID) -> Delivery | None:
        await self._order(tenant_id, order_id)
        return await self._store.get(tenant_id, order_id)

    async def plan(
        self,
        tenant_id: UUID,
        order_id: UUID,
        method: DeliveryMethod,
        *,
        by: UUID | None,
        appointment_id: UUID | None = None,
        shipment_id: UUID | None = None,
        note: str = "",
        by_module: str = "",
    ) -> Delivery:
        """How the order will be delivered. A planned delivery may be planned again; a
        delivered one may not."""
        order = await self._order(tenant_id, order_id, lock=True)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order is not delivered")
        if method == "courier" and appointment_id is None:
            raise ValidationError("a courier delivery names its appointment")
        if method == "shipment" and shipment_id is None:
            raise ValidationError("a shipment delivery names its shipment")
        before = await self._store.get(tenant_id, order_id)
        if before is not None and before.status == "delivered":
            raise ConflictError("the order is already delivered")
        now = self._now()
        planned = Delivery(
            tenant_id=tenant_id,
            order_id=order_id,
            method=method,
            status="planned",
            appointment_id=appointment_id if method == "courier" else None,
            shipment_id=shipment_id if method == "shipment" else None,
            note=clean_note(note),
            planned_at=before.planned_at if before else now,
            planned_by=by,
            updated_at=now,
            by_module=by_module,
        )
        await self._store.save(planned)
        return planned

    async def deliver(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        by: UUID | None,
        method: DeliveryMethod | None = None,
        proof_document_id: UUID | None = None,
        note: str = "",
        by_module: str = "",
    ) -> tuple[Delivery, int]:
        """The order reached its contact: the stock held for it is consumed, once. Returns
        the delivery and how many units left stock."""
        order = await self._order(tenant_id, order_id, lock=True)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order is not delivered")
        before = await self._store.get(tenant_id, order_id)
        if before is not None and before.status == "delivered":
            raise ConflictError("the order is already delivered")
        now = self._now()
        chosen = method or (before.method if before else None)
        if chosen is None:
            raise ValidationError("say how the order was delivered")
        if self._scans is not None:
            waiting = await self._scans.missing(order)
            if waiting:
                raise ConflictError("scan before delivering: " + "; ".join(waiting))
        delivered = replace(
            before
            or Delivery(
                tenant_id=tenant_id,
                order_id=order_id,
                method=chosen,
                status="planned",
                planned_at=now,
                planned_by=by,
                updated_at=now,
            ),
            method=chosen,
            status="delivered",
            delivered_at=now,
            delivered_by=by,
            proof_document_id=proof_document_id or (before.proof_document_id if before else None),
            note=clean_note(note) or (before.note if before else ""),
            updated_at=now,
            by_module=by_module or (before.by_module if before else ""),
        )
        units = 0
        if self._stock is not None:
            units = await self._stock.consume(
                tenant_id, order_id, by=by, by_module=by_module or "orders"
            )
            await self._take_back(order, by=by, by_module=by_module or "orders")
        await self._store.save(delivered)
        return delivered, units

    async def _take_back(self, order: Order, *, by: UUID | None, by_module: str) -> int:
        """An exchange delivered: the units it swapped come back into stock from the order
        it was made from, through inventory. Returns how many came back."""
        if self._stock is None or order.made_from != "exchange" or order.from_order_id is None:
            return 0
        source = await self._orders.get(order.tenant_id, order.from_order_id)
        if source is None:
            return 0
        units = swapped_units(
            [(item.code, item.quantity) for item in order.items],
            {item.id: item.code for item in source.items},
            await self._stock.holds(order.tenant_id, source.id),
        )
        if not units:
            return 0
        return await self._stock.return_units(
            order.tenant_id,
            source.id,
            units,
            reason=f"Exchanged on order {order.number}",
            by=by,
            by_module=by_module,
        )

    async def attach_proof(
        self, tenant_id: UUID, order_id: UUID, document_id: UUID, *, by: UUID | None
    ) -> Delivery:
        """A delivered order gets its proof once."""
        await self._order(tenant_id, order_id, lock=True)
        found = await self._store.get(tenant_id, order_id)
        if found is None or found.status != "delivered":
            raise ConflictError("the order is not delivered yet")
        if found.proof_document_id is not None:
            raise ConflictError("the order already has its proof of delivery")
        kept = replace(found, proof_document_id=document_id, updated_at=self._now())
        await self._store.save(kept)
        return kept

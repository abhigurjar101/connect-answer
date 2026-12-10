"""An order's stock and delivery over HTTP: the stock held for its items, holding stock for
an item, giving it back, planning the delivery and recording it.

Looking needs `orders.see`; every change needs `orders.change`. Stock itself is kept by
`inventory` and reached through orders' `Stock` port. Every route names the organization in
the path, the signed-in person must belong to it, and an order of another organization is
answered as not found. Nothing is deleted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, SEE
from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.domain.delivery import Delivery, DeliveryMethod, StockHold
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]


def _delivery(client: OrdersClient) -> DeliveryService:
    if client.delivery is None:
        raise ServiceUnavailableError("deliveries are not configured")
    return client.delivery


class OrderStockHoldModel(BaseModel):
    order_item_id: UUID
    item_id: UUID
    """The inventory item."""
    location_id: UUID
    quantity: int
    status: str
    lot_id: UUID | None
    serial_id: UUID | None

    @classmethod
    def of(cls, hold: StockHold) -> OrderStockHoldModel:
        return cls(
            order_item_id=hold.order_item_id,
            item_id=hold.item_id,
            location_id=hold.location_id,
            quantity=hold.quantity,
            status=hold.status,
            lot_id=hold.lot_id,
            serial_id=hold.serial_id,
        )


class OrderStockResponse(BaseModel):
    holds: list[OrderStockHoldModel]
    """Oldest first: held, consumed and released."""


class OrderAllocateBody(BaseModel):
    inventory_item_id: UUID
    quantity: int | None = Field(default=None, ge=1, le=100000)
    """None: the order item's quantity."""
    location_id: UUID | None = None
    serial: str = Field(default="", max_length=60)


class OrderReleaseBody(BaseModel):
    order_item_id: UUID | None = None
    """None: everything held for the order."""


class OrderReleasedResponse(BaseModel):
    units: int


class OrderDeliveryModel(BaseModel):
    order_id: UUID
    method: str
    status: str
    appointment_id: UUID | None
    shipment_id: UUID | None
    proof_document_id: UUID | None
    note: str
    planned_at: datetime
    planned_by: UUID | None
    delivered_at: datetime | None
    delivered_by: UUID | None
    by_module: str

    @classmethod
    def of(cls, delivery: Delivery) -> OrderDeliveryModel:
        return cls(
            order_id=delivery.order_id,
            method=delivery.method,
            status=delivery.status,
            appointment_id=delivery.appointment_id,
            shipment_id=delivery.shipment_id,
            proof_document_id=delivery.proof_document_id,
            note=delivery.note,
            planned_at=delivery.planned_at,
            planned_by=delivery.planned_by,
            delivered_at=delivery.delivered_at,
            delivered_by=delivery.delivered_by,
            by_module=delivery.by_module,
        )


class OrderDeliveryResponse(BaseModel):
    delivery: OrderDeliveryModel | None


class OrderDeliverBody(BaseModel):
    method: DeliveryMethod | None = None
    """None: the planned method."""
    note: str = Field(default="", max_length=500)


class OrderDeliveredResponse(BaseModel):
    delivery: OrderDeliveryModel
    consumed: int
    """Units that left stock."""


@router.get("/{order_id}/stock", **SEE)
async def list_order_stock(order_id: UUID, client: Client) -> OrderStockResponse:
    found = await _delivery(client).held(client.tenant_id, order_id)
    return OrderStockResponse(holds=[OrderStockHoldModel.of(h) for h in found])


@router.post("/{order_id}/items/{item_id}/allocate", **CHANGE)
async def allocate_order_item(
    order_id: UUID, item_id: UUID, body: OrderAllocateBody, client: Client
) -> OrderStockResponse:
    """Hold stock for one item of the order: the serial named, else the lot that expires
    first, from the location named or any."""
    found = await _delivery(client).allocate(
        client.tenant_id,
        order_id,
        item_id,
        inventory_item_id=body.inventory_item_id,
        quantity=body.quantity,
        location_id=body.location_id,
        serial=body.serial,
        by=client.user_id,
    )
    return OrderStockResponse(holds=[OrderStockHoldModel.of(h) for h in found])


@router.post("/{order_id}/stock/release", **CHANGE)
async def release_order_stock(
    order_id: UUID, body: OrderReleaseBody, client: Client
) -> OrderReleasedResponse:
    units = await _delivery(client).release(
        client.tenant_id, order_id, order_item_id=body.order_item_id, by=client.user_id
    )
    return OrderReleasedResponse(units=units)


@router.get("/{order_id}/delivery", **SEE)
async def get_order_delivery(order_id: UUID, client: Client) -> OrderDeliveryResponse:
    found = await _delivery(client).delivery(client.tenant_id, order_id)
    return OrderDeliveryResponse(delivery=OrderDeliveryModel.of(found) if found else None)


@router.post("/{order_id}/deliver", **CHANGE)
async def deliver_order(
    order_id: UUID, body: OrderDeliverBody, client: Client
) -> OrderDeliveredResponse:
    """The order reached its contact: the stock held for it is consumed, once."""
    delivered, units = await _delivery(client).deliver(
        client.tenant_id, order_id, by=client.user_id, method=body.method, note=body.note
    )
    return OrderDeliveredResponse(delivery=OrderDeliveryModel.of(delivered), consumed=units)

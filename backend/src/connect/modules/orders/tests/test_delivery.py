"""An order's stock and delivery with the records in memory: holding stock for an item
through the `Stock` port, cancelling gives it back, delivering consumes it once. All names
are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.delivery import StockHold
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeStock,
    FixedLists,
    MemoryDeliveryStore,
    MemoryOrderStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
STOCK_ITEM = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


class Rig:
    def __init__(self) -> None:
        self.orders = MemoryOrderStore()
        self.stock = FakeStock(available=5)
        self.service = OrderService(
            self.orders, FixedLists(DEFAULT_LISTS), stock=self.stock, now=lambda: NOW
        )
        self.deliveries = DeliveryService(
            MemoryDeliveryStore(), self.orders, stock=self.stock, now=lambda: NOW
        )

    async def order(self, quantity: int) -> tuple[UUID, UUID]:
        order = await self.service.add(
            TENANT, USER, OrderDraft(contact_id=uuid4()), [ItemDraft("A7030", quantity)]
        )
        return order.id, order.items[0].id


async def test_hold_cancel_and_deliver() -> None:
    rig = Rig()
    first, first_item = await rig.order(2)
    second, second_item = await rig.order(3)
    held = await rig.deliveries.allocate(
        TENANT, first, first_item, inventory_item_id=STOCK_ITEM, by=USER
    )
    assert [h.quantity for h in held] == [2]
    await rig.deliveries.allocate(
        TENANT, second, second_item, inventory_item_id=STOCK_ITEM, by=USER
    )
    with pytest.raises(ConflictError):
        await rig.deliveries.allocate(
            TENANT, first, first_item, inventory_item_id=STOCK_ITEM, by=USER
        )
    with pytest.raises(NotFoundError):
        await rig.deliveries.allocate(TENANT, first, uuid4(), inventory_item_id=STOCK_ITEM, by=USER)
    await rig.service.move(TENANT, first, "cancelled", by=USER, reason="Fixture: not needed")
    assert rig.stock.available == 2
    assert [h.status for h in await rig.deliveries.held(TENANT, first)] == ["released"]
    with pytest.raises(ConflictError):
        await rig.deliveries.deliver(TENANT, first, by=USER, method="pickup")
    with pytest.raises(ValidationError, match="how"):
        await rig.deliveries.deliver(TENANT, second, by=USER)
    delivered, units = await rig.deliveries.deliver(TENANT, second, by=USER, method="pickup")
    assert units == 3 and delivered.status == "delivered" and delivered.delivered_by == USER
    with pytest.raises(ConflictError, match="already"):
        await rig.deliveries.deliver(TENANT, second, by=USER, method="pickup")
    with pytest.raises(ConflictError):
        await rig.deliveries.allocate(
            TENANT, second, second_item, inventory_item_id=STOCK_ITEM, by=USER
        )
    with pytest.raises(NotFoundError):
        await rig.deliveries.delivery(OTHER, second)


async def test_an_exchange_delivered_takes_back_the_serials_it_swapped() -> None:
    rig = Rig()
    source_id, source_item = await rig.order(1)
    swapped, other = UUID(int=71), UUID(int=72)
    location = UUID(int=80)
    rig.stock.kept += [
        (source_id, StockHold(source_item, STOCK_ITEM, location, 1, "consumed", serial_id=swapped)),
        (source_id, StockHold(source_item, STOCK_ITEM, location, 1, "consumed", serial_id=other)),
    ]
    exchange_id, _item = await rig.order(1)
    exchange = await rig.orders.get(TENANT, exchange_id)
    assert exchange is not None
    await rig.orders.save(replace(exchange, made_from="exchange", from_order_id=source_id))
    await rig.deliveries.deliver(TENANT, exchange_id, by=USER, method="pickup")
    assert rig.stock.returned == [(swapped, location)]

    # An order that is not an exchange takes nothing back.
    plain, _item = await rig.order(1)
    await rig.deliveries.deliver(TENANT, plain, by=USER, method="pickup")
    assert rig.stock.returned == [(swapped, location)]


async def test_a_planned_delivery_names_what_it_needs() -> None:
    rig = Rig()
    order, _item = await rig.order(1)
    with pytest.raises(ValidationError, match="appointment"):
        await rig.deliveries.plan(TENANT, order, "courier", by=USER)
    planned = await rig.deliveries.plan(TENANT, order, "pickup", by=USER, note="Front desk")
    assert planned.status == "planned"
    delivered, _units = await rig.deliveries.deliver(TENANT, order, by=USER)
    assert delivered.method == "pickup" and delivered.note == "Front desk"

"""Inventory with the records in memory: receiving, moving, allocating to an order item,
releasing and consuming; serial units in one place; lots taken soonest expiry first and
never expired; adjustments, write-offs and counts with a reason; the low-stock and
expiring-lot items. All names are invented.

Parity list (from the existing product's inventory notes, as tests):

- Stock never goes below zero (the old product never enforced it).
- Every change of stock is a movement with who and why (the old product wrote some stock as
  "system").
- A serial number is unique per item and in one place at a time; a delivered serial can be
  returned and used again.
- A transfer of serialized units names each unit; its quantity is the count of serials.
- Leaving the order (cancel) releases its stock and its serials; delivery consumes it.
- At or below the reorder point raises one item; it is raised again only after going above.
- An adjustment, a write-off and a count need a reason.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.inventory.application.service import InventoryService
from connect.modules.inventory.domain.stock import Actor, Settings
from connect.modules.inventory.tests.fakes import KnownBranches, MemoryInventoryStore, RaisedItems
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BRANCH = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=USER)
ORDERS = Actor(user_id=USER, module="orders")


class Rig:
    def __init__(self) -> None:
        self.store = MemoryInventoryStore()
        self.items = RaisedItems()
        self.service = InventoryService(
            self.store, KnownBranches({BRANCH}), queue=self.items, now=lambda: NOW
        )

    async def places(self) -> tuple[UUID, UUID]:
        main = await self.service.add_location(
            TENANT, code="main", name="Main warehouse", kind="warehouse", branch_id=BRANCH
        )
        van = await self.service.add_location(
            TENANT, code="van1", name="Van one", kind="vehicle", branch_id=BRANCH
        )
        return main.id, van.id


async def test_receive_transfer_and_never_below_zero() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="mask-m", name="Mask, medium", reorder_point=2)
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=10)
    await rig.service.transfer(
        TENANT, PERSON, item_id=item.id, from_location_id=main, to_location_id=van, quantity=4
    )
    assert rig.store.on_hand(item.id, main) == (6, 0)
    assert rig.store.on_hand(item.id, van) == (4, 0)
    with pytest.raises(ConflictError, match="available"):
        await rig.service.transfer(
            TENANT, PERSON, item_id=item.id, from_location_id=van, to_location_id=main, quantity=5
        )
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.adjust(
            TENANT, PERSON, item_id=item.id, location_id=van, change=-1, reason=""
        )
    with pytest.raises(ConflictError):
        await rig.service.adjust(
            TENANT, PERSON, item_id=item.id, location_id=van, change=-5, reason="Fixture"
        )
    moves, total = await rig.service.movements(TENANT, item_id=item.id)
    assert total == 2 and [m.kind for m in moves] == ["transfer", "receive"]
    assert all(m.by_user == USER for m in moves)
    with pytest.raises(NotFoundError):
        await rig.service.item(OTHER, item.id)


async def test_serial_units_are_in_one_place_and_follow_the_order() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="cpap", name="Fixture CPAP", serialized=True)
    with pytest.raises(ValidationError, match="serial"):
        await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=2)
    await rig.service.receive(
        TENANT, PERSON, item_id=item.id, location_id=main, quantity=2, serials=["SN-1", "SN-2"]
    )
    with pytest.raises(ConflictError, match="already"):
        await rig.service.receive(
            TENANT, PERSON, item_id=item.id, location_id=van, quantity=1, serials=["SN-1"]
        )
    await rig.service.transfer(
        TENANT,
        PERSON,
        item_id=item.id,
        from_location_id=main,
        to_location_id=van,
        quantity=1,
        serials=["SN-2"],
    )
    order, line = uuid4(), uuid4()
    [held] = await rig.service.allocate(
        TENANT,
        ORDERS,
        order_id=order,
        order_item_id=line,
        item_id=item.id,
        quantity=1,
        serial="SN-2",
    )
    assert held.location_id == van
    unit = await rig.store.serial_by_number(TENANT, item.id, "SN-2")
    assert unit is not None and unit.status == "allocated" and unit.order_id == order
    with pytest.raises(ConflictError):
        await rig.service.write_off(
            TENANT,
            PERSON,
            item_id=item.id,
            location_id=van,
            quantity=1,
            reason="Lost",
            serials=["SN-2"],
        )
    assert await rig.service.consume(TENANT, ORDERS, order) == 1
    unit = await rig.store.serial_by_number(TENANT, item.id, "SN-2")
    assert unit is not None and unit.status == "delivered" and unit.location_id is None
    assert rig.store.on_hand(item.id, van) == (0, 0)
    await rig.service.return_stock(
        TENANT,
        PERSON,
        item_id=item.id,
        location_id=main,
        quantity=1,
        reason="Picked up",
        serials=["SN-2"],
    )
    unit = await rig.store.serial_by_number(TENANT, item.id, "SN-2")
    assert unit is not None and unit.status == "in_stock" and unit.location_id == main
    assert rig.store.on_hand(item.id, main) == (2, 0)


async def test_allocation_takes_the_soonest_lot_never_an_expired_one_and_cancel_releases() -> None:
    rig = Rig()
    main, _van = await rig.places()
    item = await rig.service.add_item(TENANT, code="tube", name="Tubing", lot_tracked=True)
    with pytest.raises(ValidationError, match="lot"):
        await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=1)
    for lot, expires in (
        ("OLD", date(2026, 11, 1)),
        ("LATE", date(2027, 6, 1)),
        ("SOON", date(2026, 12, 10)),
    ):
        await rig.service.receive(
            TENANT,
            PERSON,
            item_id=item.id,
            location_id=main,
            quantity=3,
            lot=lot,
            expires_on=expires,
        )
    order = uuid4()
    held = await rig.service.allocate(
        TENANT, ORDERS, order_id=order, order_item_id=uuid4(), item_id=item.id, quantity=4
    )
    lots = {lot.id: lot.number for lot in await rig.service.lots(TENANT, item.id)}
    assert [(lots[h.lot_id], h.quantity) for h in held if h.lot_id] == [("SOON", 3), ("LATE", 1)]
    with pytest.raises(ConflictError, match="not enough"):
        await rig.service.allocate(
            TENANT, ORDERS, order_id=order, order_item_id=uuid4(), item_id=item.id, quantity=3
        )
    assert await rig.service.release(TENANT, ORDERS, order) == 4
    assert rig.store.on_hand(item.id, main) == (9, 0)
    assert await rig.service.release(TENANT, ORDERS, order) == 0
    kinds = [m.kind for m in (await rig.service.movements(TENANT, order_id=order))[0]]
    assert kinds.count("allocate") == 2 and kinds.count("release") == 2


async def test_counts_adjust_the_difference_with_a_reason() -> None:
    rig = Rig()
    main, _van = await rig.places()
    gloves = await rig.service.add_item(TENANT, code="glove", name="Gloves")
    pads = await rig.service.add_item(TENANT, code="pad", name="Pads")
    await rig.service.receive(TENANT, PERSON, item_id=gloves.id, location_id=main, quantity=10)
    await rig.service.allocate(
        TENANT, ORDERS, order_id=uuid4(), order_item_id=uuid4(), item_id=gloves.id, quantity=3
    )
    with pytest.raises(ConflictError, match="allocated"):
        await rig.service.count(
            TENANT, PERSON, location_id=main, reason="Monthly", lines=[(gloves.id, 2, "")]
        )
    count = await rig.service.count(
        TENANT,
        PERSON,
        location_id=main,
        reason="Monthly count",
        lines=[(gloves.id, 8, ""), (pads.id, 5, "")],
    )
    assert [(line.expected, line.counted, line.variance) for line in count.lines] == [
        (10, 8, -2),
        (0, 5, 5),
    ]
    assert rig.store.on_hand(gloves.id, main) == (8, 3)
    adjusts = (await rig.service.movements(TENANT, kind="adjust"))[0]
    assert {m.count_id for m in adjusts} == {count.id} and all(m.reason for m in adjusts)


async def test_low_stock_and_expiring_lots_raise_one_item_each() -> None:
    rig = Rig()
    main, _van = await rig.places()
    mask = await rig.service.add_item(TENANT, code="mask", name="Mask", reorder_point=5)
    tube = await rig.service.add_item(TENANT, code="tube", name="Tubing", lot_tracked=True)
    await rig.service.receive(TENANT, PERSON, item_id=mask.id, location_id=main, quantity=4)
    await rig.service.receive(
        TENANT,
        PERSON,
        item_id=tube.id,
        location_id=main,
        quantity=1,
        lot="L1",
        expires_on=date(2026, 12, 1),
    )
    assert await rig.service.watch(TENANT) == 2
    assert any("Low stock: 4 each of MASK" in s for s in rig.items.raised)
    assert await rig.service.watch(TENANT) == 0
    await rig.service.receive(TENANT, PERSON, item_id=mask.id, location_id=main, quantity=4)
    assert await rig.service.watch(TENANT) == 0  # above again: armed, nothing raised
    await rig.service.write_off(
        TENANT, PERSON, item_id=mask.id, location_id=main, quantity=6, reason="Damaged"
    )
    assert await rig.service.watch(TENANT) == 1
    await rig.service.save_settings(Settings(tenant_id=TENANT, expiry_warning_days=0), USER)


async def test_items_and_locations_are_checked() -> None:
    rig = Rig()
    main, _van = await rig.places()
    with pytest.raises(ValidationError):
        await rig.service.add_item(TENANT, code="x", name="X", serialized=True, lot_tracked=True)
    with pytest.raises(ConflictError):
        await rig.service.add_location(
            TENANT, code="MAIN", name="Again", kind="shelf", branch_id=None
        )
    with pytest.raises(ValidationError, match="branch"):
        await rig.service.add_location(TENANT, code="b", name="B", kind="shelf", branch_id=uuid4())
    item = await rig.service.add_item(TENANT, code="pad", name="Pads")
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=1)
    with pytest.raises(ConflictError, match="still has stock"):
        await rig.service.change_location(TENANT, main, name="Main", branch_id=None, active=False)

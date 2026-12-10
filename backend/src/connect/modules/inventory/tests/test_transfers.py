"""Two-step transfers, par levels and restock suggestions, an item's figures (on order, on
rent, in transit), item cost and the change history, with the records in memory. All names
are invented.

Parity list (from the existing product's purchasing and transfer screens, as tests):

- A transfer has a source and a destination, is held at the source, in transit, then
  received; a shipped transfer is not cancelled.
- Serial numbers are named when a transfer is made and checked when it arrives.
- Par levels (least and most) for each item and location; below the least, a restock
  suggestion a person turns into a transfer or a purchase order. Nothing is made up.
- On order and on rent figures for each item.
- Each change to an item's own fields is kept, with who and when.
- A location keeps its address and contact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.inventory.application.service import (
    ArrivalDraft,
    InventoryService,
    TransferLineDraft,
)
from connect.modules.inventory.domain.stock import Actor, Place
from connect.modules.inventory.tests.fakes import (
    KnownBranches,
    MemoryInventoryStore,
    OnOrder,
    RaisedItems,
    RunningRentals,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=USER)


class Rig:
    def __init__(self) -> None:
        self.store = MemoryInventoryStore()
        self.items = RaisedItems()
        self.ordered = OnOrder()
        self.rentals = RunningRentals()
        self.service = InventoryService(
            self.store,
            KnownBranches(),
            queue=self.items,
            purchasing=self.ordered,
            rentals=self.rentals,
            now=lambda: NOW,
        )

    async def places(self) -> tuple[UUID, UUID]:
        main = await self.service.add_location(
            TENANT, code="main", name="Main warehouse", kind="warehouse", branch_id=None
        )
        van = await self.service.add_location(
            TENANT, code="van1", name="Van one", kind="vehicle", branch_id=None
        )
        return main.id, van.id


async def test_a_transfer_holds_ships_and_arrives() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="tube", name="Tubing")
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=10)

    transfer = await rig.service.request_transfer(
        TENANT,
        PERSON,
        from_location_id=main,
        to_location_id=van,
        lines=[TransferLineDraft(item_id=item.id, quantity=4)],
        note="For tomorrow's route",
    )
    assert transfer.number == "TR-000001" and transfer.status == "requested"
    assert rig.store.on_hand(item.id, main) == (10, 4)
    figures = await rig.service.item_figures(TENANT, item.id)
    assert (figures.on_hand, figures.held_for_transfers, figures.available) == (10, 4, 6)
    with pytest.raises(ConflictError, match="available"):
        await rig.service.request_transfer(
            TENANT,
            PERSON,
            from_location_id=main,
            to_location_id=van,
            lines=[TransferLineDraft(item_id=item.id, quantity=7)],
        )

    shipped = await rig.service.ship_transfer(TENANT, PERSON, transfer.id, tracking="Van one")
    assert shipped.status == "shipped" and shipped.tracking == "Van one"
    assert rig.store.on_hand(item.id, main) == (6, 0)
    assert rig.store.on_hand(item.id, van) == (0, 0)
    figures = await rig.service.item_figures(TENANT, item.id)
    assert (figures.on_hand, figures.in_transit) == (6, 4)
    with pytest.raises(ConflictError, match="cannot be made cancelled"):
        await rig.service.cancel_transfer(TENANT, PERSON, transfer.id, reason="Not needed")

    received = await rig.service.receive_transfer(TENANT, PERSON, transfer.id)
    assert received.status == "received" and received.lines[0].received == 4
    assert rig.store.on_hand(item.id, van) == (4, 0)
    kinds = [m.kind for m in rig.store.lines if m.transfer_id == transfer.id]
    assert kinds == ["allocate", "transfer_out", "transfer_in"]
    with pytest.raises(ConflictError):
        await rig.service.receive_transfer(TENANT, PERSON, transfer.id)


async def test_serial_units_travel_and_a_missing_one_is_written_off_with_a_reason() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="pump", name="Pump", serialized=True)
    await rig.service.receive(
        TENANT, PERSON, item_id=item.id, location_id=main, quantity=2, serials=["P-1", "P-2"]
    )
    transfer = await rig.service.request_transfer(
        TENANT,
        PERSON,
        from_location_id=main,
        to_location_id=van,
        lines=[TransferLineDraft(item_id=item.id, quantity=2, serials=("P-1", "P-2"))],
    )
    units = {u.serial: u for u in rig.store.units.values()}
    assert units["P-1"].status == "allocated" and units["P-1"].transfer_id == transfer.id
    with pytest.raises(ConflictError, match="not in stock"):
        await rig.service.transfer(
            TENANT,
            PERSON,
            item_id=item.id,
            from_location_id=main,
            to_location_id=van,
            quantity=1,
            serials=["P-1"],
        )
    await rig.service.ship_transfer(TENANT, PERSON, transfer.id)
    units = {u.serial: u for u in rig.store.units.values()}
    assert units["P-2"].status == "in_transit" and units["P-2"].location_id is None

    line = transfer.lines[0]
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.receive_transfer(
            TENANT,
            PERSON,
            transfer.id,
            arrived=[ArrivalDraft(line_id=line.id, quantity=1, serials=("P-1",))],
        )
    with pytest.raises(ValidationError, match="serial numbers on the line"):
        await rig.service.receive_transfer(
            TENANT,
            PERSON,
            transfer.id,
            arrived=[ArrivalDraft(line_id=line.id, quantity=1, serials=("P-9",))],
            reason="Lost",
        )
    done = await rig.service.receive_transfer(
        TENANT,
        PERSON,
        transfer.id,
        arrived=[ArrivalDraft(line_id=line.id, quantity=1, serials=("P-1",))],
        reason="Fell off the van",
    )
    assert done.lines[0].received == 1 and done.reason == "Fell off the van"
    units = {u.serial: u for u in rig.store.units.values()}
    assert units["P-1"].status == "in_stock" and units["P-1"].location_id == van
    assert units["P-2"].status == "written_off" and units["P-2"].transfer_id is None
    assert rig.store.on_hand(item.id, van) == (1, 0)


async def test_cancelling_a_requested_transfer_gives_the_stock_back() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="mask", name="Mask")
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=3)
    transfer = await rig.service.request_transfer(
        TENANT,
        PERSON,
        from_location_id=main,
        to_location_id=van,
        lines=[TransferLineDraft(item_id=item.id, quantity=3)],
    )
    with pytest.raises(ConflictError, match="transfer"):
        await rig.service.change_location(TENANT, van, name="Van one", branch_id=None, active=False)
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.cancel_transfer(TENANT, PERSON, transfer.id, reason=" ")
    cancelled = await rig.service.cancel_transfer(TENANT, PERSON, transfer.id, reason="Not needed")
    assert cancelled.status == "cancelled"
    assert rig.store.on_hand(item.id, main) == (3, 0)


async def test_par_levels_suggest_a_restock_and_raise_one_item() -> None:
    rig = Rig()
    main, van = await rig.places()
    item = await rig.service.add_item(TENANT, code="filter", name="Filter")
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=main, quantity=20)
    await rig.service.receive(TENANT, PERSON, item_id=item.id, location_id=van, quantity=1)
    await rig.service.set_par(
        TENANT, PERSON, item_id=item.id, location_id=main, minimum=5, maximum=10
    )
    par = await rig.service.set_par(
        TENANT, PERSON, item_id=item.id, location_id=van, minimum=3, maximum=8
    )
    with pytest.raises(ValidationError, match="most"):
        await rig.service.set_par(
            TENANT, PERSON, item_id=item.id, location_id=van, minimum=9, maximum=8
        )

    found = await rig.service.restock(TENANT)
    assert len(found) == 1
    suggestion = found[0]
    assert suggestion.par.id == par.id and suggestion.quantity == 7
    assert [(s.location_id, s.spare) for s in suggestion.sources] == [(main, 15)]

    assert await rig.service.watch(TENANT) == 1
    assert await rig.service.watch(TENANT) == 0
    assert "Below par" in rig.items.raised[0]

    await rig.service.request_transfer(
        TENANT,
        PERSON,
        from_location_id=main,
        to_location_id=van,
        lines=[TransferLineDraft(item_id=item.id, quantity=7)],
    )
    assert await rig.service.restock(TENANT) == []
    await rig.service.watch(TENANT)
    assert rig.store.pars[par.id].alerted_at is None

    history, _total = await rig.service.changes(TENANT, "item", item.id)
    assert any("par VAN1 least" in change.fields for change in history)
    await rig.service.remove_par(TENANT, PERSON, par.id)
    assert await rig.service.par_levels(TENANT, location_id=van) == []


async def test_figures_show_on_order_and_on_rent() -> None:
    rig = Rig()
    main, _van = await rig.places()
    item = await rig.service.add_item(TENANT, code="cpap", name="CPAP", serialized=True)
    await rig.service.receive(
        TENANT, PERSON, item_id=item.id, location_id=main, quantity=2, serials=["C-1", "C-2"]
    )
    order, line = uuid4(), uuid4()
    await rig.service.allocate(
        TENANT, PERSON, order_id=order, order_item_id=line, item_id=item.id, quantity=1
    )
    await rig.service.consume(TENANT, PERSON, order)
    rig.ordered.ordered[item.id] = 5
    figures = await rig.service.item_figures(TENANT, item.id)
    assert (figures.on_hand, figures.on_order, figures.on_rent) == (1, 5, 0)
    rig.rentals.order_items.add(line)
    figures, _total = await rig.service.figures(TENANT)
    assert figures[0].on_rent == 1


async def test_item_cost_and_the_change_history() -> None:
    rig = Rig()
    item = await rig.service.add_item(
        TENANT, code="bag", name="Bag", unit_cost=250, cost_currency="usd", by=PERSON
    )
    assert (item.unit_cost, item.cost_currency) == (250, "USD")
    with pytest.raises(ValidationError, match="currency"):
        await rig.service.add_item(TENANT, code="box", name="Box", unit_cost=10)
    changed = await rig.service.change_item(
        TENANT,
        item.id,
        name="Travel bag",
        billing_code="",
        manufacturer="",
        unit="each",
        reorder_point=0,
        active=True,
        by=PERSON,
    )
    assert changed.unit_cost == 250
    await rig.service.set_cost(TENANT, Actor(user_id=USER, module="payables"), item.id, 275, "USD")
    await rig.service.set_cost(TENANT, PERSON, item.id, 275, "USD")
    history, total = await rig.service.changes(TENANT, "item", item.id)
    assert total == 3
    assert history[0].fields == {"unit_cost": ("250", "275")}
    assert history[0].by_module == "payables"
    assert history[1].fields == {"name": ("Bag", "Travel bag")}
    assert history[2].action == "added" and history[2].by_user == USER


async def test_a_location_keeps_its_address_and_contact() -> None:
    rig = Rig()
    location = await rig.service.add_location(
        TENANT,
        code="north",
        name="North warehouse",
        kind="warehouse",
        branch_id=None,
        place=Place(line1="1 Example Road", city="Springfield", email="Desk@Example.test"),
    )
    assert location.place.email == "desk@example.test"
    with pytest.raises(ValidationError, match="email"):
        await rig.service.change_location(
            TENANT,
            location.id,
            name="North",
            branch_id=None,
            active=True,
            place=Place(email="not an address"),
        )
    changed = await rig.service.change_location(
        TENANT,
        location.id,
        name="North",
        branch_id=None,
        active=True,
        place=Place(line1="1 Example Road", city="Springfield", phone="555-0100"),
    )
    assert changed.place.phone == "555-0100"
    history, total = await rig.service.changes(TENANT, "location", location.id)
    assert total == 2 and "phone" in history[0].fields

# pyright: reportPrivateUsage=false
"""Purchasing and transfers against PostgreSQL: a vendor's catalog with one preferred
vendor per item, an order costed from the catalog, sent through the local fake once per
order, tracking kept, received at cost (the item's cost follows), on order counted until
it arrives, a copy for ordering again; par levels with a restock suggestion; a transfer
held, shipped and received short with the shortfall written off; and the change history
the database will not let anyone rewrite. All names and numbers are invented."""

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_crm_db import _member
from test_outreach_send_db import TENANT, _tenants

from connect.composition.inventory.wiring import inventory_service
from connect.composition.payables.wiring import payables_with
from connect.integrations.purchasing.fake import FakeVendorOrdering
from connect.modules.inventory.application.service import ArrivalDraft, TransferLineDraft
from connect.modules.inventory.domain.stock import Actor, Place
from connect.modules.payables.application.service import (
    PoLineDraft,
    ReceiveDraft,
    VendorDraft,
    VendorItemDraft,
)
from connect.platform.common.errors import ConflictError, ValidationError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = Actor(user_id=OWNER, module="inventory")


@pytest.mark.isolation
async def test_vendor_catalog_send_receive_at_cost_and_on_order(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    ordering = FakeVendorOrdering()
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        item = await stock.add_item(TENANT, code="TUBE-6", name="Fixture tubing", by=PERSON)
        shelf = await stock.add_location(
            TENANT, code="MAIN", name="Main shelf", kind="warehouse", branch_id=None
        )
        payables = payables_with(session, ordering=ordering)
        vendor = await payables.add_vendor(
            TENANT, OWNER, VendorDraft("Fixture Supply Co", email="orders@example.test")
        )
        other = await payables.add_vendor(TENANT, OWNER, VendorDraft("Second Fixture Co"))
        listed = await payables.add_vendor_item(
            TENANT,
            OWNER,
            vendor.id,
            VendorItemDraft(item.id, 425, vendor_part_number="FX-TUBE-6", preferred=True),
        )
        with pytest.raises(ConflictError):
            await payables.add_vendor_item(TENANT, OWNER, vendor.id, VendorItemDraft(item.id, 1))
        with pytest.raises(ConflictError):
            await payables.add_vendor_item(
                TENANT, OWNER, other.id, VendorItemDraft(item.id, 400, preferred=True)
            )
        await payables.add_vendor_item(TENANT, OWNER, other.id, VendorItemDraft(item.id, 400))
        sellers = await payables.vendor_items(TENANT, item_id=item.id)
        assert sellers[0].id == listed.id and len(sellers) == 2

        po = await payables.add_po(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            lines=[PoLineDraft(quantity=10, unit_cost=425, item_id=item.id)],
        )
        assert po.lines[0].vendor_part_number == "FX-TUBE-6"
        with pytest.raises(ConflictError):
            await payables.send_po(TENANT, OWNER, po.id, via="email")
        await payables.approve_po(TENANT, OWNER, po.id)
        assert (await payables.on_order(TENANT, [item.id])) == {item.id: 10}
        sent = await payables.send_po(TENANT, OWNER, po.id, via="email")
        assert sent.status == "sent" and sent.sent_via == "email"
        assert sent.sent_to == "orders@example.test" and sent.sent_reference
        with pytest.raises(ConflictError):
            await payables.send_po(TENANT, OWNER, po.id, via="email")
        assert len(ordering.sent()) == 1
        tracked = await payables.set_tracking(TENANT, po.id, ["1Z-FIXTURE-1", "1Z-FIXTURE-1"])
        assert tracked.tracking == ("1Z-FIXTURE-1",)

        await payables.receive(
            TENANT,
            OWNER,
            po.id,
            key="receipt-tube-1",
            location_id=shelf.id,
            lines=[ReceiveDraft(po.lines[0].id, 4)],
        )
        figures = await stock.item_figures(TENANT, item.id)
        assert figures.on_hand == 4 and figures.on_order == 6
        costed = await stock.item(TENANT, item.id)
        assert costed.unit_cost == 425
        history, _ = await stock.changes(TENANT, "item", item.id)
        assert any("unit_cost" in c.fields for c in history)

        mine, total = await payables.pos(TENANT, item_id=item.id)
        assert total == 1 and mine[0].id == po.id
        again = await payables.copy_po(TENANT, OWNER, po.id)
        assert again.status == "draft" and again.copied_from == po.id
        assert again.lines[0].quantity == 10


@pytest.mark.isolation
async def test_par_restock_and_two_step_transfer(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        item = await stock.add_item(TENANT, code="MASK-S", name="Fixture mask small")
        main = await stock.add_location(
            TENANT,
            code="MAIN",
            name="Main warehouse",
            kind="warehouse",
            branch_id=None,
            place=Place(line1="1 Fixture Way", city="Testville", contact_name="Pat Example"),
            by=PERSON,
        )
        van = await stock.add_location(
            TENANT, code="VAN1", name="Van one", kind="vehicle", branch_id=None
        )
        assert main.place.city == "Testville"
        await stock.receive(TENANT, PERSON, item_id=item.id, location_id=main.id, quantity=20)
        await stock.set_par(
            TENANT, PERSON, item_id=item.id, location_id=van.id, minimum=3, maximum=8
        )
        with pytest.raises(ValidationError):
            await stock.set_par(
                TENANT, PERSON, item_id=item.id, location_id=main.id, minimum=9, maximum=2
            )
        suggested = await stock.restock(TENANT, location_id=van.id)
        assert len(suggested) == 1 and suggested[0].quantity == 8
        assert suggested[0].sources[0].location_id == main.id

        moving = await stock.request_transfer(
            TENANT,
            PERSON,
            from_location_id=main.id,
            to_location_id=van.id,
            lines=[TransferLineDraft(item.id, 8)],
        )
        assert moving.number == "TR-000001" and moving.status == "requested"
        held = await stock.item_figures(TENANT, item.id)
        assert held.held_for_transfers == 8 and held.available == 12
        assert await stock.restock(TENANT, location_id=van.id) == []
        with pytest.raises(ConflictError):
            await stock.receive_transfer(TENANT, PERSON, moving.id)

        shipped = await stock.ship_transfer(TENANT, PERSON, moving.id, tracking="Van one")
        assert shipped.status == "shipped"
        on_way = await stock.item_figures(TENANT, item.id)
        assert on_way.on_hand == 12 and on_way.in_transit == 8
        with pytest.raises(ConflictError):
            await stock.cancel_transfer(TENANT, PERSON, moving.id, reason="Changed mind")
        line = shipped.lines[0]
        with pytest.raises(ValidationError):
            await stock.receive_transfer(
                TENANT, PERSON, moving.id, arrived=[ArrivalDraft(line.id, 7)]
            )
        done = await stock.receive_transfer(
            TENANT, PERSON, moving.id, arrived=[ArrivalDraft(line.id, 7)], reason="One torn"
        )
        assert done.status == "received" and done.lines[0].received == 7
        after = await stock.item_figures(TENANT, item.id)
        assert after.on_hand == 19 and after.in_transit == 0

        changes, _ = await stock.changes(TENANT, "location", main.id)
        assert changes and changes[0].action == "added"
        with pytest.raises(DBAPIError):
            await session.execute(text("UPDATE inventory_changes SET action = 'removed'"))

"""Inventory and purchasing parity against PostgreSQL: buying in cases (a purchase unit of
ten each) on an order and on a direct purchase, received into stock as each at the cost of
one each; a direct purchase on its way counted as on order and asked of the carrier; the
ZIP codes each location serves and which serves a ZIP; an item's photos kept by
`documents`; and the dashboard's counts. All names and numbers are invented."""

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.engine import Engine
from test_crm_db import _member  # pyright: ignore[reportPrivateUsage]
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.inventory.wiring import inventory_service
from connect.composition.payables.wiring import payables_with
from connect.integrations.shipping.fake import FakeShipper
from connect.integrations.storage.local_fs import LocalFsObjectStore
from connect.modules.inventory.domain.stock import Actor
from connect.modules.payables.application.service import (
    PoLineDraft,
    PurchaseLineDraft,
    ReceiveDraft,
    VendorDraft,
    VendorItemDraft,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = Actor(user_id=OWNER)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.mark.isolation
async def test_cases_on_an_order_and_a_direct_purchase(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    shipper = FakeShipper()
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        item = await stock.add_item(
            TENANT,
            code="FILTER-1",
            name="Fixture filter",
            purchase_unit="case",
            units_per_purchase=10,
            by=PERSON,
        )
        with pytest.raises(ValidationError):
            await stock.add_item(TENANT, code="BAD", name="No unit", units_per_purchase=5)
        shelf = await stock.add_location(
            TENANT, code="MAIN", name="Main shelf", kind="warehouse", branch_id=None
        )
        payables = payables_with(session, shipper=shipper)
        vendor = await payables.add_vendor(TENANT, OWNER, VendorDraft("Fixture Supply Co"))

        po = await payables.add_po(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            lines=[PoLineDraft(quantity=2, unit_cost=1005, item_id=item.id)],
        )
        assert (po.lines[0].purchase_unit, po.lines[0].units_per) == ("case", 10)
        await payables.approve_po(TENANT, OWNER, po.id)
        assert await payables.on_order(TENANT, [item.id]) == {item.id: 20}
        await payables.move_po(TENANT, OWNER, po.id, "sent")
        await payables.receive(
            TENANT,
            OWNER,
            po.id,
            key="receipt-cases-1",
            location_id=shelf.id,
            lines=[ReceiveDraft(po.lines[0].id, 1)],
        )
        figures = await stock.item_figures(TENANT, item.id)
        assert figures.on_hand == 10 and figures.on_order == 10
        assert (await stock.item(TENANT, item.id)).unit_cost == 101

        # The vendor sells it in boxes of 4 from its own catalog.
        other = await payables.add_vendor(TENANT, OWNER, VendorDraft("Box Fixture Co"))
        await payables.add_vendor_item(
            TENANT,
            OWNER,
            other.id,
            VendorItemDraft(item.id, 400, purchase_unit="box", units_per_purchase=4),
        )
        bought = await payables.add_purchase(
            TENANT,
            OWNER,
            vendor_id=other.id,
            location_id=shelf.id,
            vendor_reference="RCPT-77",
            tracking=["1Z999AA10123456784", "FAKE-UNKNOWN"],
            lines=[
                PurchaseLineDraft(quantity=3, unit_cost=400, item_id=item.id),
                PurchaseLineDraft(quantity=1, unit_cost=900, description="Delivery charge"),
            ],
        )
        assert bought.number == "DP-000001" and bought.status == "draft"
        assert bought.lines[0].units_per == 4 and bought.lines[0].stock_quantity == 12
        assert bought.total == 2100
        assert (await stock.item_figures(TENANT, item.id)).on_order == 22
        mine, total = await payables.purchases(TENANT, item_id=item.id)
        assert total == 1 and mine[0].id == bought.id

        answers = await payables.track(TENANT, "purchase", bought.id)
        assert [a.carrier for a in answers] == ["ups", ""]
        assert all(a.problem == "the carrier does not know it yet" for a in answers)

        received = await payables.receive_purchase(TENANT, OWNER, bought.id)
        assert received.status == "received" and received.received_at is not None
        assert len(received.lines[0].movement_ids) == 1 and not received.lines[1].movement_ids
        again = await payables.receive_purchase(TENANT, OWNER, bought.id)
        assert again.received_at == received.received_at
        after = await stock.item_figures(TENANT, item.id)
        assert after.on_hand == 22 and after.on_order == 10
        assert (await stock.item(TENANT, item.id)).unit_cost == 100
        with pytest.raises(ConflictError):
            await payables.cancel_purchase(TENANT, OWNER, bought.id, "Never came")
        moves = await payables.history(TENANT, "purchase", bought.id)
        assert [m.to_status for m in moves] == ["draft", "received"]

        lost = await payables.add_purchase(
            TENANT,
            OWNER,
            vendor_id=other.id,
            lines=[PurchaseLineDraft(quantity=1, unit_cost=400, item_id=item.id)],
        )
        with pytest.raises(ValidationError):
            await payables.cancel_purchase(TENANT, OWNER, lost.id, "")
        with pytest.raises(ValidationError):
            await payables.receive_purchase(TENANT, OWNER, lost.id)
        cancelled = await payables.cancel_purchase(TENANT, OWNER, lost.id, "Never came")
        assert cancelled.status == "cancelled"


@pytest.mark.isolation
async def test_service_areas_photos_and_dashboard(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session, LocalFsObjectStore(tmp_path))
        north = await stock.add_location(
            TENANT, code="NORTH", name="North warehouse", kind="warehouse", branch_id=None
        )
        south = await stock.add_location(
            TENANT, code="SOUTH", name="South warehouse", kind="warehouse", branch_id=None
        )
        added = await stock.add_service_areas(
            TENANT, OWNER, north.id, postal_codes=["10001", "10002-1234", "10001"], daily_limit=8
        )
        assert [a.postal_code for a in added] == ["10001", "10002"]
        assert await stock.add_service_areas(TENANT, OWNER, north.id, postal_codes=["10001"]) == []
        await stock.add_service_areas(
            TENANT, OWNER, south.id, postal_codes=["10001"], city="Fixture Falls"
        )
        with pytest.raises(ValidationError):
            await stock.add_service_areas(TENANT, OWNER, south.id, postal_codes=["ABCDE"])

        found = await stock.serving(TENANT, "10001", "fixture falls")
        assert [loc.code for _area, loc in found] == ["SOUTH", "NORTH"]
        found = await stock.serving(TENANT, "10001")
        assert [loc.code for _area, loc in found] == ["NORTH", "SOUTH"]
        assert found[0][0].daily_limit == 8
        found = await stock.serving(TENANT, "10001", "Elsewhere")
        assert [loc.code for _area, loc in found] == ["NORTH"]
        assert await stock.serving(TENANT, "99999") == []

        area = added[1]
        changed = await stock.change_service_area(
            TENANT, OWNER, area.id, city="Testville", daily_limit=None
        )
        assert changed.city == "Testville" and changed.daily_limit is None
        await stock.remove_service_area(TENANT, OWNER, area.id)
        assert [a.postal_code for a in await stock.service_areas(TENANT, north.id)] == ["10001"]
        history, _ = await stock.changes(TENANT, "location", north.id)
        assert any("serves" in c.fields for c in history)

        item = await stock.add_item(TENANT, code="MASK-M", name="Fixture mask", reorder_point=5)
        first = await stock.add_photo(TENANT, OWNER, item.id, data=PNG, content_type="image/png")
        second = await stock.add_photo(
            TENANT, OWNER, item.id, data=PNG, content_type="image/png", title="Side"
        )
        with pytest.raises(ValidationError):
            await stock.add_photo(TENANT, OWNER, item.id, data=b"x", content_type="text/plain")
        photos = await stock.photos(TENANT, item.id)
        assert [p.document_id for p in photos] == [first.document_id, second.document_id]
        assert photos[0].main
        await stock.set_main_photo(TENANT, OWNER, item.id, second.document_id)
        assert (await stock.photos(TENANT, item.id))[0].document_id == second.document_id
        data, kind = await stock.photo_file(TENANT, item.id, first.document_id)
        assert data == PNG and kind == "image/png"
        await stock.remove_photo(TENANT, OWNER, item.id, second.document_id)
        left = await stock.photos(TENANT, item.id)
        assert [p.document_id for p in left] == [first.document_id] and left[0].main
        with pytest.raises(NotFoundError):
            await stock.photo_file(TENANT, item.id, second.document_id)

        await stock.receive(TENANT, PERSON, item_id=item.id, location_id=north.id, quantity=3)
        await stock.receive(
            TENANT,
            PERSON,
            item_id=(
                await stock.add_item(TENANT, code="CPAP", name="Fixture unit", serialized=True)
            ).id,
            location_id=south.id,
            quantity=2,
            serials=["SN-1", "SN-2"],
        )
        board = await stock.dashboard(TENANT)
        assert board.low_stock == 1
        assert board.serials == {"in_stock": 2}
        assert [row.code for row in board.by_location] == ["NORTH", "SOUTH"]
        assert board.top_items[0].code == "MASK-M" and board.top_items[0].units == 3
        assert len(board.recent) == 3
        assert board.purchasing is not None and board.purchasing.active_vendors == 0

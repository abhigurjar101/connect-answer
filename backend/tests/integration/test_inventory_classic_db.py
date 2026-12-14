"""The old Inventory screens' last fields against PostgreSQL (t_0087): a product's details,
a serial unit's asset number, a transfer's type, resource and day, the items moved most
between two days; a vendor's and a purchase order's details with their history, and notes
on an order and a purchase (kept sealed). All names and numbers are invented."""

from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from test_crm_db import _member  # pyright: ignore[reportPrivateUsage]
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.inventory.wiring import inventory_service
from connect.composition.payables.wiring import details_with, payables_with
from connect.modules.inventory.application.service import TransferLineDraft
from connect.modules.inventory.domain.stock import Actor, ItemDetails
from connect.modules.payables.application.service import (
    PoLineDraft,
    PurchaseLineDraft,
    VendorDraft,
)
from connect.modules.payables.domain.details import (
    BillingAddress,
    LineCounts,
    PoDetails,
    VendorDetails,
)
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = Actor(user_id=OWNER)


async def test_classic_inventory_fields_round_trip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        shelf = await stock.add_location(
            TENANT, code="MAIN", name="Main", kind="warehouse", branch_id=None
        )
        van = await stock.add_location(
            TENANT, code="VAN", name="Van", kind="vehicle", branch_id=None
        )
        extra = await stock.add_item(TENANT, code="HUM-1", name="Fixture humidifier")
        unit = await stock.add_item(
            TENANT,
            code="CPAP-1",
            name="Fixture machine",
            serialized=True,
            details=ItemDetails(
                product_group="SLEEP",
                retail_price=50000,
                reorder_quantity=4,
                associated_item_ids=(extra.id,),
                maintenance_required=True,
                maintenance_frequency="annual",
                video_url="https://video.example.test/x",
            ),
            by=PERSON,
        )
        await stock.receive(
            TENANT, PERSON, item_id=unit.id, location_id=shelf.id, quantity=1, serials=["SN-1"]
        )
        await stock.set_asset_numbers(TENANT, unit.id, {"SN-1": "TAG-1"})
        driver = uuid4()
        transfer = await stock.request_transfer(
            TENANT,
            PERSON,
            from_location_id=shelf.id,
            to_location_id=van.id,
            lines=[TransferLineDraft(item_id=unit.id, quantity=1, serials=("SN-1",))],
            kind="LOAD",
            assigned_to=driver,
            route_on=date(2026, 12, 7),
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        found = await stock.item(TENANT, unit.id)
        assert found.details.product_group == "SLEEP"
        assert found.details.associated_item_ids == (extra.id,)
        assert found.details.maintenance_frequency == "annual"
        serials, _ = await stock.serials(TENANT, item_id=unit.id)
        assert [s.asset_number for s in serials] == ["TAG-1"]
        again = await stock.transfer_record(TENANT, transfer.id)
        assert (again.kind, again.assigned_to, again.route_on) == (
            "LOAD",
            driver,
            date(2026, 12, 7),
        )
        today = utcnow().date()
        top = await stock.top_items(TENANT, ("receive",), today, today)
        assert [row.code for row in top] == ["CPAP-1"]


async def test_classic_purchasing_details_round_trip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        item = await stock.add_item(TENANT, code="MASK-1", name="Fixture mask")
        payables = payables_with(session)
        details = details_with(session, payables)
        vendor = await payables.add_vendor(TENANT, OWNER, VendorDraft("Fixture Supply Co"))
        saved = await details.save_vendor_details(
            TENANT,
            OWNER,
            vendor.id,
            VendorDetails(company_type="DIST", website="supply.example.test", fax="555-0101"),
        )
        assert saved.website == "supply.example.test"
        await details.save_vendor_details(
            TENANT, OWNER, vendor.id, VendorDetails(company_type="MFR", fax="555-0101")
        )
        with pytest.raises(ValidationError):
            await details.save_vendor_details(
                TENANT, OWNER, vendor.id, VendorDetails(website="not a site")
            )
        po = await payables.add_po(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            lines=[PoLineDraft(quantity=10, unit_cost=500, item_id=item.id)],
        )
        line = po.lines[0]
        with pytest.raises(ValidationError, match="return at most"):
            await details.save_po_details(
                TENANT, OWNER, po.id, PoDetails(lines=(LineCounts(line.id, returned=1),))
            )
        location = uuid4()
        await details.save_po_details(
            TENANT,
            OWNER,
            po.id,
            PoDetails(
                shipping_terms="FOB_DEST",
                shipping_cost=1500,
                location_id=location,
                billing=BillingAddress(line1="1 Fixture Way", city="Austin", region="TX"),
                lines=(LineCounts(line.id, cancelled=2),),
            ),
        )
        await details.add_note(TENANT, OWNER, "po", po.id, "Call before delivery")
        purchase = await payables.add_purchase(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            lines=[PurchaseLineDraft(quantity=1, unit_cost=100, description="Freight")],
        )
        await details.add_note(TENANT, OWNER, "purchase", purchase.id, "Paid by card")
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        payables = payables_with(session)
        details = details_with(session, payables)
        assert (await details.vendor_details(TENANT, vendor.id)).company_type == "MFR"
        vendor_history = await payables.history(TENANT, "vendor", vendor.id)
        reasons = [move.reason for move in vendor_history]
        assert "changed: company type, website, fax" in reasons
        assert "changed: company type, website" in reasons
        assert not any("555-0101" in reason for reason in reasons)
        many_vendors = await details.many_vendor_details(TENANT, [vendor.id, uuid4()])
        assert list(many_vendors) == [vendor.id]
        kept = await details.po_details(TENANT, po.id)
        assert kept.location_id == location and kept.shipping_cost == 1500
        assert kept.lines == (LineCounts(line.id, cancelled=2),)
        many = await details.many_po_details(TENANT, [po.id, uuid4()])
        assert list(many) == [po.id]
        assert [n.text for n in await details.notes(TENANT, "po", po.id)] == [
            "Call before delivery"
        ]
        assert [n.text for n in await details.notes(TENANT, "purchase", purchase.id)] == [
            "Paid by card"
        ]
        po_history = await details.changes(TENANT, po.id)
        assert po_history[0].fields["line 1 cancelled"] == ("", "2")

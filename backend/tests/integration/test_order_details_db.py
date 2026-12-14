"""An order's working details against PostgreSQL (t_0085): kept sealed in
`orders_details`, read back with each item's details, and named (never quoted) in the
order's change history. All names and codes are invented."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_order_desk_db import OWNER, _contact, _desk  # pyright: ignore[reportPrivateUsage]
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.orders.wiring import order_service
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]


@pytest.mark.isolation
async def test_order_details_are_sealed_and_named_in_the_history(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    technician = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        contact = await _contact(session)
        order = await order_service(session).add(
            TENANT, OWNER, OrderDraft(contact_id=contact, order_type="CP"), [ItemDraft("E0601")]
        )
        item = str(order.items[0].id)
        desk = _desk(session)
        saved = await desk.save_details(
            TENANT,
            OWNER,
            order.id,
            {"technician_id": str(technician), "voucher_instructions": "Fixture gate code"},
            {item: {"serial": "SN-FIXTURE", "billing_qty": "2"}},
        )
        assert saved.values["voucher_instructions"] == "Fixture gate code"
        again = await desk.details(TENANT, order.id)
        assert again.values["technician_id"] == str(technician)
        assert again.items == {item: {"serial": "SN-FIXTURE", "billing_qty": "2"}}
        changes, _ = await desk.changes(TENANT, order.id)
        line = next(c for c in changes if c.field == "details")
        assert "Technician" in line.after and "Fixture" not in line.after
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT details_sealed FROM orders_details WHERE order_id = :id"),
                {"id": order.id},
            )
        ).scalar_one()
        assert b"Fixture" not in bytes(sealed) and b"SN-" not in bytes(sealed)

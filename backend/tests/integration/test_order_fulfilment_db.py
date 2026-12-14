# pyright: reportPrivateUsage=false
"""Fulfilment against PostgreSQL (t_0098): a scan kept on a delivery and matched to the
stock item through inventory's serial units; "serial required" holds delivery back until
the unit is scanned, through orders' own delivery service; a serial delivered on one order
warns on the next; a removed scan stays in the record; the dispensed units read query; a
mask selection is kept, replaced and never changes the order's items. All names and
numbers are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.inventory.wiring import OrderStock, inventory_service
from connect.composition.orders.fulfilment import (
    InventoryStockItems,
    RecordMaskEvidence,
    dispensed_units,
)
from connect.composition.orders.wiring import delivery_service, order_lists
from connect.composition.workflows.wiring import order_status_flow
from connect.modules.inventory.domain.stock import Actor
from connect.modules.orders.application.fulfilment import FulfilmentService
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.infrastructure.fulfilment import SqlFulfilmentStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import ConflictError
from connect.platform.messaging.outbox import SqlOutbox
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=MEMBER)


def _fulfilment(session: object) -> FulfilmentService:
    return FulfilmentService(
        SqlFulfilmentStore(session),  # type: ignore[arg-type]
        SqlOrderStore(session),  # type: ignore[arg-type]
        stock=OrderStock(session),  # type: ignore[arg-type]
        items=InventoryStockItems(session),  # type: ignore[arg-type]
        evidence=RecordMaskEvidence(session),  # type: ignore[arg-type]
        events=SqlOutbox(session),  # type: ignore[arg-type]
    )


@pytest.mark.isolation
async def test_scans_hold_delivery_and_masks_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        inventory = inventory_service(session)
        main = await inventory.add_location(
            TENANT, code="main", name="Main", kind="warehouse", branch_id=None
        )
        machine = await inventory.add_item(
            TENANT, code="cpap", name="Fixture unit", serialized=True, billing_code="E0601"
        )
        mask = await inventory.add_item(
            TENANT, code="ff-m", name="Full face mask medium", billing_code="A7030"
        )
        await inventory.receive(
            TENANT,
            PERSON,
            item_id=machine.id,
            location_id=main.id,
            quantity=2,
            serials=["SN-1", "SN-2"],
        )
        orders = OrderService(
            SqlOrderStore(session),
            order_lists(session),
            flow=order_status_flow(session),
            stock=OrderStock(session),
        )
        first = await orders.add(
            TENANT, MEMBER, OrderDraft(contact_id=uuid4()), [ItemDraft("E0601")]
        )
        fulfilment = _fulfilment(session)
        await fulfilment.save_item_settings(
            TENANT,
            machine.id,
            by=MEMBER,
            serial_required=True,
            lot_required=False,
            device_identifiers=[],
        )
        deliveries = delivery_service(session)
        with pytest.raises(ConflictError, match="E0601 needs 1 more serial"):
            await deliveries.deliver(TENANT, first.id, by=MEMBER, method="pickup")

        checked, kept = await fulfilment.keep(TENANT, first.id, "SN-1", by=MEMBER, source="web")
        assert checked.inventory_item_id == machine.id and checked.matched_by == "serial"
        assert kept is not None and kept.order_item_id == first.items[0].id
        delivered, _units = await deliveries.deliver(TENANT, first.id, by=MEMBER, method="pickup")
        assert delivered.status == "delivered"
        units = await dispensed_units(session, TENANT, first.id)
        assert [(u.code, u.serial) for u in units] == [("E0601", "SN-1")]
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        fulfilment = _fulfilment(session)
        orders = OrderService(
            SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
        )
        second = await orders.add(
            TENANT, MEMBER, OrderDraft(contact_id=uuid4()), [ItemDraft("E0601"), ItemDraft("A7030")]
        )
        warned, nothing = await fulfilment.keep(TENANT, second.id, "SN-1", by=MEMBER, source="web")
        assert nothing is None and "serial_used" in warned.warnings
        _, forced = await fulfilment.keep(
            TENANT, second.id, "SN-1", by=MEMBER, source="mobile", accept_warnings=True
        )
        assert forced is not None and forced.warnings == ("serial_used",)
        removed = await fulfilment.remove(
            TENANT, second.id, forced.id, by=MEMBER, reason="Fixture: wrong unit"
        )
        assert removed.status == "removed"
        scans = await fulfilment.scans(TENANT, second.id)
        assert [s.status for s in scans] == ["removed"]

        view = await fulfilment.masks(TENANT, second.id)
        assert view.applies and view.prescribed == ("A7030",)
        assert view.candidates[0].style == "full_face"
        assert view.candidates[0].stock_item_ids == (mask.id,)
        await fulfilment.select(TENANT, second.id, by=MEMBER, style="nasal")
        picked = await fulfilment.select(
            TENANT,
            second.id,
            by=MEMBER,
            style="full_face",
            size="medium",
            inventory_item_id=mask.id,
        )
        assert picked.rank == 1
        again = await fulfilment.masks(TENANT, second.id)
        assert again.selection is not None and again.selection.style == "full_face"
        assert (await orders.existing(TENANT, second.id)).items == second.items
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        events = (
            await session.execute(
                text(
                    "SELECT event_type FROM messaging_outbox WHERE event_type IN"
                    " ('orders.check_overridden', 'intake.field_confirmed',"
                    " 'intake.field_corrected') ORDER BY occurred_at"
                )
            )
        ).scalars()
        assert sorted(events) == [
            "intake.field_confirmed",
            "intake.field_corrected",
            "orders.check_overridden",
        ]

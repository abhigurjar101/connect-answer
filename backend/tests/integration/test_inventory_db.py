# pyright: reportPrivateUsage=false
"""Inventory against PostgreSQL: the database refuses stock below zero, allocated above on
hand, a serial unit in two places and any change to a movement; orders hold stock for an
item, a cancelled order gives it back and a delivered one consumes it, through orders'
port; and over HTTP a member receives and moves stock but may not adjust it, and nothing of
one organization is found from another. All names are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.inventory.wiring import OrderStock, inventory_service
from connect.composition.orders.wiring import delivery_service, order_lists
from connect.composition.workflows.wiring import order_status_flow
from connect.hosts.api.app import create_app
from connect.modules.inventory.domain.stock import Actor
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=MEMBER)


@pytest.mark.isolation
async def test_the_database_keeps_stock_whole(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        inventory = inventory_service(session)
        main = await inventory.add_location(
            TENANT, code="main", name="Main", kind="warehouse", branch_id=None
        )
        item = await inventory.add_item(TENANT, code="cpap", name="Fixture unit", serialized=True)
        await inventory.receive(
            TENANT, PERSON, item_id=item.id, location_id=main.id, quantity=1, serials=["SN-1"]
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError, match=r"inventory_stock_(on_hand|allocated)"):
            await session.execute(text("UPDATE inventory_stock SET on_hand = -1"))
        await session.rollback()
        with pytest.raises(IntegrityError, match="inventory_stock_allocated"):
            await session.execute(text("UPDATE inventory_stock SET allocated = 2"))
        await session.rollback()
        with pytest.raises(IntegrityError, match="one_place"):
            await session.execute(text("UPDATE inventory_serials SET location_id = NULL"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("UPDATE inventory_movements SET quantity = 2"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("DELETE FROM inventory_movements"))
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        inventory = inventory_service(session)
        pads = await inventory.add_item(TENANT, code="pad", name="Pads")
        with pytest.raises(ConflictError):
            await inventory.adjust(
                TENANT, PERSON, item_id=pads.id, location_id=main.id, change=-1, reason="x"
            )
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await inventory_service(session).item(OTHER, item.id)


@pytest.mark.isolation
async def test_orders_hold_give_back_and_consume_stock(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        inventory = inventory_service(session)
        main = await inventory.add_location(
            TENANT, code="main", name="Main", kind="warehouse", branch_id=None
        )
        item = await inventory.add_item(TENANT, code="mask", name="Mask")
        await inventory.receive(TENANT, PERSON, item_id=item.id, location_id=main.id, quantity=5)
        # Orders with their stock wired, without the contact check (no contact is made here).
        orders = OrderService(
            SqlOrderStore(session),
            order_lists(session),
            flow=order_status_flow(session),
            stock=OrderStock(session),
        )
        first = await orders.add(
            TENANT, MEMBER, OrderDraft(contact_id=uuid4()), [ItemDraft("A7030", 2)]
        )
        second = await orders.add(
            TENANT, MEMBER, OrderDraft(contact_id=uuid4()), [ItemDraft("A7030", 3)]
        )
        deliveries = delivery_service(session)
        for order in (first, second):
            held = await deliveries.allocate(
                TENANT, order.id, order.items[0].id, inventory_item_id=item.id, by=MEMBER
            )
            assert sum(h.quantity for h in held) == order.items[0].quantity
        with pytest.raises(ConflictError, match="not enough"):
            await deliveries.allocate(
                TENANT, first.id, first.items[0].id, inventory_item_id=item.id, by=MEMBER
            )
        await orders.move(TENANT, first.id, "cancelled", by=MEMBER, reason="Fixture: not needed")
        delivered, units = await deliveries.deliver(TENANT, second.id, by=MEMBER, method="pickup")
        assert units == 3 and delivered.status == "delivered"
        with pytest.raises(ConflictError, match="already"):
            await deliveries.deliver(TENANT, second.id, by=MEMBER)
        stock, _total = await inventory.stock(TENANT, item_id=item.id)
        assert [(s.on_hand, s.allocated) for s in stock] == [(2, 0)]
        kinds = sorted(m.kind for m in (await inventory.movements(TENANT, item_id=item.id))[0])
        assert kinds == ["allocate", "allocate", "consume", "receive", "release"]
        await session.commit()


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/inventory{path}", json=body, headers=headers
        )


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_a_member_receives_and_moves_but_does_not_adjust(rig: Rig) -> None:
    assert rig.call(MEMBER, "POST", "/items", {"code": "pad", "name": "Pads"}).status_code == 403
    item = rig.call(OWNER, "POST", "/items", {"code": "pad", "name": "Pads", "reorder_point": 3})
    assert item.status_code == 200, item.text and "legacy_id" not in item.json()
    places = []
    for code in ("main", "van1"):
        made = rig.call(
            OWNER, "POST", "/locations", {"code": code, "name": code, "kind": "warehouse"}
        )
        assert made.status_code == 200, made.text
        places.append(made.json()["id"])
    body = {"item_id": item.json()["id"], "location_id": places[0], "quantity": 6}
    assert rig.call(MEMBER, "POST", "/receive", body).status_code == 200
    moved = rig.call(
        MEMBER,
        "POST",
        "/transfer",
        {
            "item_id": item.json()["id"],
            "from_location_id": places[0],
            "to_location_id": places[1],
            "quantity": 2,
        },
    )
    assert moved.status_code == 200, moved.text
    assert (
        rig.call(MEMBER, "POST", "/adjust", {**body, "change": -1, "reason": "x"}).status_code
        == 403
    )
    count = rig.call(
        OWNER,
        "POST",
        "/counts",
        {
            "location_id": places[0],
            "reason": "Monthly",
            "lines": [{"item_id": item.json()["id"], "counted": 3}],
        },
    )
    assert count.status_code == 200 and count.json()["lines"][0]["variance"] == -1
    stock = rig.call(MEMBER, "GET", f"/stock?item_id={item.json()['id']}").json()
    assert sorted(s["on_hand"] for s in stock["stock"]) == [2, 3]
    assert rig.call(MEMBER, "GET", "/movements").json()["total"] == 3
    assert rig.call(MEMBER, "GET", f"/items/{uuid4()}").status_code == 404

# pyright: reportPrivateUsage=false
"""Shipments against PostgreSQL, with the local fake carrier: a label is kept as a document
of the order and its address sealed; the database holds one live shipment per order;
tracking moves it on and delivered marks the order's delivery and consumes its stock; and a
member may not buy a label. All names are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.documents.wiring import document_service
from connect.composition.inventory.wiring import OrderStock, inventory_service
from connect.composition.orders.shipping import LabelDocuments, ShipmentNeedsYou
from connect.composition.orders.wiring import DocumentKnown, delivery_service, order_lists
from connect.composition.scheduling.wiring import OrderSchedule
from connect.composition.workflows.wiring import order_status_flow
from connect.hosts.api.app import create_app
from connect.integrations.ports import ShipAddress
from connect.integrations.shipping.fake import FakeFulfilment, FakeShipper
from connect.modules.documents.tests.fakes import MemoryFileStore
from connect.modules.inventory.domain.stock import Actor
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.application.shipments import ShipmentService
from connect.modules.orders.domain.shipments import Package, ShippingDefaults, ShipTo
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.shipments import (
    SqlShipmentStore,
    SqlShippingDefaultsStore,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.engine import dispose_engine
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

MEMBER = UUID("44444444-4444-4444-8444-444444444444")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
TO = ShipTo("Testa Sampleton", "1 Fixture Lane", "Springfield", "IL", "62701")
BOX = (Package(900),)


class From:
    async def address(self, tenant_id: UUID, branch_id: UUID | None = None) -> ShipAddress | None:
        return ShipAddress("Example Co", "9 Depot Road", "Springfield", "IL", "62702")


@pytest.mark.isolation
async def test_return_labels_partner_cancel_and_defaults_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        orders = OrderService(
            SqlOrderStore(session),
            order_lists(session),
            flow=order_status_flow(session),
            stock=OrderStock(session),
        )
        order = await orders.add(
            TENANT,
            MEMBER,
            OrderDraft(contact_id=uuid4(), order_type="EQ"),
            [ItemDraft("E0601", 1)],
        )
        documents = document_service(session, MemoryFileStore())
        shipments = ShipmentService(
            SqlShipmentStore(session),
            SqlOrderStore(session),
            delivery_service(session),
            shipper=FakeShipper(),
            fulfilment=FakeFulfilment(),
            labels=LabelDocuments(documents),
            ship_from=From(),
            documents=DocumentKnown(session),
            defaults=SqlShippingDefaultsStore(session),
            queue=ShipmentNeedsYou(session),
        )
        back = await shipments.create_label(
            TENANT,
            order.id,
            carrier="fake",
            service="ground",
            ship_to=TO,
            packages=BOX,
            by=MEMBER,
            direction="inbound",
            signature="adult",
        )
        found = await shipments.shipment(TENANT, back.id)
        assert (found.direction, found.signature) == ("inbound", "adult")
        assert found.tracking_number.startswith("FAKER")
        assert await shipments._deliveries.delivery(TENANT, order.id) is None
        await shipments.void(TENANT, back.id, by=MEMBER)

        sent = await shipments.send_to_partner(TENANT, order.id, ship_to=TO, by=MEMBER)
        outcome = await shipments.cancel_at_partner(
            TENANT, sent.id, reason="Patient changed their mind", by=MEMBER
        )
        assert outcome.cancelled and outcome.shipment.status == "cancelled"
        moves = await shipments.history(TENANT, sent.id)
        assert moves[-1].detail == "Cancelled: Patient changed their mind"

        every = await shipments.save_defaults(
            ShippingDefaults(TENANT, "", NOW, box_name="Small box", weight_grams=900),
            by=MEMBER,
        )
        assert every.updated_by == MEMBER
        await shipments.save_defaults(
            ShippingDefaults(
                TENANT, "EQ", NOW, carrier="fake", service="ground", signature="required"
            ),
            by=MEMBER,
        )
        await shipments.save_defaults(
            ShippingDefaults(TENANT, "EQ", NOW, carrier="fake", service="express"), by=MEMBER
        )
        assert [d.order_type for d in await shipments.list_defaults(TENANT)] == ["", "EQ"]
        mine = await shipments.defaults_of_order(TENANT, order.id)
        assert mine is not None and (mine.service, mine.signature) == ("express", "none")
        await shipments.remove_defaults(TENANT, "EQ")
        mine = await shipments.defaults_of_order(TENANT, order.id)
        assert mine is not None and mine.box_name == "Small box"
        await session.commit()


@pytest.mark.isolation
async def test_a_label_is_kept_tracked_and_delivers_the_order(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    carrier = FakeShipper()
    async with tenant_dbs.session(TENANT) as session:
        inventory = inventory_service(session)
        main = await inventory.add_location(
            TENANT, code="main", name="Main", kind="warehouse", branch_id=None
        )
        item = await inventory.add_item(TENANT, code="mask", name="Mask")
        await inventory.receive(
            TENANT, Actor(user_id=MEMBER), item_id=item.id, location_id=main.id, quantity=3
        )
        orders = OrderService(
            SqlOrderStore(session),
            order_lists(session),
            flow=order_status_flow(session),
            stock=OrderStock(session),
        )
        order = await orders.add(
            TENANT, MEMBER, OrderDraft(contact_id=uuid4()), [ItemDraft("A7030", 2)]
        )
        deliveries = delivery_service(session)
        await deliveries.allocate(
            TENANT, order.id, order.items[0].id, inventory_item_id=item.id, by=MEMBER
        )
        documents = document_service(session, MemoryFileStore())
        shipments = ShipmentService(
            SqlShipmentStore(session),
            SqlOrderStore(session),
            deliveries,
            shipper=carrier,
            labels=LabelDocuments(documents),
            ship_from=From(),
            documents=DocumentKnown(session),
            schedule=OrderSchedule(session),
        )
        shipment = await shipments.create_label(
            TENANT, order.id, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=MEMBER
        )
        assert shipment.label_document_id is not None
        label = await documents.get(TENANT, shipment.label_document_id)
        assert label is not None and label.owner_id == order.id
        with pytest.raises(ConflictError):
            await shipments.create_label(
                TENANT,
                order.id,
                carrier="fake",
                service="ground",
                ship_to=TO,
                packages=BOX,
                by=MEMBER,
            )
        statuses = [(await shipments.refresh(TENANT, shipment.id)).status for _ in range(3)]
        assert statuses == ["in_transit", "out_for_delivery", "delivered"]
        delivery = await deliveries.delivery(TENANT, order.id)
        assert delivery is not None and delivery.status == "delivered"
        stock, _total = await inventory.stock(TENANT, item_id=item.id)
        assert [(s.on_hand, s.allocated) for s in stock] == [(1, 0)]
        assert [s.packages for s in await shipments.of_order(TENANT, order.id)] == [BOX]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT ship_to_sealed FROM orders_shipments WHERE id = :id"),
                {"id": shipment.id},
            )
        ).scalar_one()
        assert b"Sampleton" not in bytes(sealed)
        cipher = await field_cipher(session)
        assert "Sampleton" in cipher.open(
            bytes(sealed), place("orders_shipments", "ship_to", shipment.id)
        )
        with pytest.raises(IntegrityError, match="one_live"):
            await session.execute(
                text(
                    "INSERT INTO orders_shipments (id, tenant_id, order_id, via, status,"
                    " partner_ref, ship_to_sealed, created_at, updated_at, source) VALUES"
                    " (:id, :tenant, :order, 'partner', 'sent_to_partner', 'x', 'x', now(),"
                    " now(), 'person'), (:other, :tenant, :order, 'partner', 'in_transit', 'y',"
                    " 'x', now(), now(), 'person')"
                ),
                {"id": uuid4(), "other": uuid4(), "tenant": TENANT, "order": order.id},
            )
        await session.rollback()


@pytest.mark.isolation
def test_a_member_may_not_buy_a_label(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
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
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    dispose_engine()
    client = TestClient(create_app(database_urls.settings(auth_dev_bypass=True)))
    try:
        body = {
            "carrier": "fake",
            "service": "ground",
            "ship_to": {
                "name": "Testa Sampleton",
                "line1": "1 Fixture Lane",
                "city": "Springfield",
                "state": "IL",
                "postal_code": "62701",
            },
            "packages": [{"weight_grams": 900}],
        }

        def call(who: UUID) -> int:
            headers = {
                "x-connect-dev-kind": "client",
                "x-connect-dev-user-id": str(who),
                "x-connect-dev-email": f"{who.hex[:12]}@example.test",
                "x-connect-dev-tenant-ids": str(TENANT),
            }
            return client.post(
                f"/api/v1/tenants/{TENANT}/orders/{uuid4()}/shipments/label",
                json=body,
                headers=headers,
            ).status_code

        assert call(MEMBER) == 403
        assert call(OWNER) == 404
    finally:
        dispose_engine()

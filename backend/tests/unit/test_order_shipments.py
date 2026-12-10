"""An order's shipments with the records in memory and the local fake carrier and partner:
a label kept as a document, one live shipment per order, voiding before a scan, tracking
moves it on and delivered marks the order's delivery (consuming its stock), the partner's
flow, proof of delivery, and the tracking job's limit on failures. All names are
invented.

Parity list (from the existing product's shipping notes, as tests):

- One active shipment per order; a new one waits until the old is voided.
- A label needs a carrier and a ship-from address; it is kept on the order.
- Voiding marks the shipment voided and keeps it; a scanned label is not voided.
- A delivered scan marks the order delivered.
- Tracking stops asking after three failures in a row (the old product never stopped).
- The partner gets no health detail: the order number, the address, codes and quantities.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import FulfilmentOrder, ShipAddress
from connect.integrations.shipping.fake import FakeFulfilment, FakeShipper
from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.application.shipments import ShipmentService
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.shipments import Package, ShipTo
from connect.modules.orders.tests.fakes import (
    FakeStock,
    FixedLists,
    MemoryDeliveryStore,
    MemoryOrderStore,
    MemoryShipmentStore,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
TO = ShipTo("Testa Sampleton", "1 Fixture Lane", "Springfield", "IL", "62701")
BOX = (Package(1200, 300, 200, 100),)
HOME = ShipAddress("Example Co", "9 Depot Road", "Springfield", "IL", "62702")


class Labels:
    def __init__(self) -> None:
        self.kept: list[tuple[UUID, str, bytes]] = []

    async def keep(
        self, tenant_id: UUID, order_id: UUID, title: str, data: bytes, *, by: UUID
    ) -> UUID:
        self.kept.append((order_id, title, data))
        return uuid4()


class From:
    async def address(self, tenant_id: UUID, branch_id: UUID | None = None) -> ShipAddress | None:
        return HOME


class Known:
    def __init__(self) -> None:
        self.ids: set[UUID] = set()

    async def exists(self, tenant_id: UUID, document_id: UUID) -> bool:
        return document_id in self.ids


class Calendar:
    def __init__(self) -> None:
        self.booked: set[tuple[UUID, UUID]] = set()

    async def appointment_booked(self, tenant_id: UUID, order_id: UUID) -> bool:
        return any(o == order_id for o, _ in self.booked)

    async def delivery_booked(self, tenant_id: UUID, order_id: UUID) -> bool:
        return await self.appointment_booked(tenant_id, order_id)

    async def delivery_appointment(
        self, tenant_id: UUID, order_id: UUID, appointment_id: UUID
    ) -> bool:
        return (order_id, appointment_id) in self.booked


class Rig:
    def __init__(self, *, failing: bool = False) -> None:
        self.clock = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
        self.orders = MemoryOrderStore()
        self.stock = FakeStock(available=10)
        self.labels = Labels()
        self.documents = Known()
        self.calendar = Calendar()
        self.carrier = FakeShipper()
        self.partner = FakeFulfilment()
        self.order_service = OrderService(
            self.orders, FixedLists(DEFAULT_LISTS), stock=self.stock, now=lambda: self.clock
        )
        self.deliveries = DeliveryService(
            MemoryDeliveryStore(), self.orders, stock=self.stock, now=lambda: self.clock
        )
        self.store = MemoryShipmentStore()
        self.service = ShipmentService(
            self.store,
            self.orders,
            self.deliveries,
            shipper=self.carrier,
            fulfilment=self.partner,
            labels=self.labels,
            ship_from=From(),
            documents=self.documents,
            schedule=self.calendar,
            now=lambda: self.clock,
        )

    async def order(self) -> UUID:
        order = await self.order_service.add(
            TENANT, USER, OrderDraft(contact_id=uuid4()), [ItemDraft("A7030", 2)]
        )
        await self.deliveries.allocate(
            TENANT, order.id, order.items[0].id, inventory_item_id=uuid4(), by=USER
        )
        return order.id


async def test_a_label_is_kept_tracked_to_delivered_and_consumes_the_stock() -> None:
    rig = Rig()
    order = await rig.order()
    rates = await rig.service.rates(TENANT, order, TO, BOX)
    assert [r.service for r in rates] == ["ground", "express"]
    shipment = await rig.service.create_label(
        TENANT, order, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=USER
    )
    assert shipment.status == "label_created" and shipment.tracking_number.startswith("FAKE")
    assert rig.labels.kept[0][2].startswith(b"%PDF")
    assert shipment.label_document_id is not None
    planned = await rig.deliveries.delivery(TENANT, order)
    assert planned is not None and planned.method == "shipment" and planned.status == "planned"
    with pytest.raises(ConflictError, match="on its way"):
        await rig.service.create_label(
            TENANT, order, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=USER
        )
    for expected in ("in_transit", "out_for_delivery", "delivered"):
        rig.clock += timedelta(hours=2)
        assert await rig.service.refresh_due(TENANT) == 1
        assert (await rig.service.shipment(TENANT, shipment.id)).status == expected
    delivered = await rig.deliveries.delivery(TENANT, order)
    assert delivered is not None and delivered.status == "delivered"
    assert [h.status for h in await rig.deliveries.held(TENANT, order)] == ["consumed"]
    history = await rig.service.history(TENANT, shipment.id)
    assert [m.to_status for m in history] == [
        "label_created",
        "in_transit",
        "out_for_delivery",
        "delivered",
    ]
    proof = uuid4()
    rig.documents.ids.add(proof)
    assert (
        await rig.service.proof(TENANT, order, proof, note="", by=USER)
    ).proof_document_id == proof
    with pytest.raises(ConflictError):
        await rig.service.proof(TENANT, order, proof, note="", by=USER)


async def test_void_before_a_scan_then_ship_again() -> None:
    rig = Rig()
    order = await rig.order()
    first = await rig.service.create_label(
        TENANT, order, carrier="fake", service="express", ship_to=TO, packages=BOX, by=USER
    )
    voided = await rig.service.void(TENANT, first.id, by=USER)
    assert voided.status == "voided"
    second = await rig.service.create_label(
        TENANT, order, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=USER
    )
    await rig.service.refresh(TENANT, second.id)
    with pytest.raises(ConflictError):
        await rig.service.void(TENANT, second.id, by=USER)
    assert len(await rig.service.of_order(TENANT, order)) == 2


async def test_a_tracking_number_entered_by_hand_is_on_its_way() -> None:
    rig = Rig()
    order = await rig.order()
    with pytest.raises(ValidationError):
        await rig.service.add_tracking(
            TENANT, order, carrier="UPS", tracking_number="1Z-??", ship_to=TO, by=USER
        )
    added = await rig.service.add_tracking(
        TENANT, order, carrier=" UPS ", tracking_number="1z 999 aa1", ship_to=TO, by=USER
    )
    assert (added.status, added.carrier, added.tracking_number) == ("in_transit", "UPS", "1Z999AA1")
    planned = await rig.deliveries.delivery(TENANT, order)
    assert planned is not None and planned.method == "shipment"
    assert [m.to_status for m in await rig.service.history(TENANT, added.id)] == ["in_transit"]
    with pytest.raises(ConflictError, match="on its way"):
        await rig.service.add_tracking(
            TENANT, order, carrier="UPS", tracking_number="1Z999AA2", ship_to=TO, by=USER
        )


async def test_a_partner_ships_the_order_and_proof_marks_it_delivered() -> None:
    rig = Rig()
    order = await rig.order()
    sent = await rig.service.send_to_partner(TENANT, order, ship_to=TO, by=USER)
    assert sent.status == "sent_to_partner" and sent.via == "partner"
    shipped = await rig.service.refresh(TENANT, sent.id)
    assert shipped.status == "in_transit" and shipped.tracking_number
    proof = uuid4()
    with pytest.raises(ValidationError):
        await rig.service.proof(TENANT, order, proof, note="", by=USER)
    rig.documents.ids.add(proof)
    delivered = await rig.service.proof(TENANT, order, proof, note="Signed at the door", by=USER)
    assert delivered.status == "delivered" and delivered.proof_document_id == proof
    assert [h.status for h in await rig.deliveries.held(TENANT, order)] == ["consumed"]


async def test_a_courier_delivery_names_the_orders_appointment() -> None:
    rig = Rig()
    order = await rig.order()
    appointment = uuid4()
    with pytest.raises(ValidationError, match="appointment"):
        await rig.service.plan_delivery(
            TENANT, order, "courier", appointment_id=appointment, shipment_id=None, note="", by=USER
        )
    rig.calendar.booked.add((order, appointment))
    planned = await rig.service.plan_delivery(
        TENANT, order, "courier", appointment_id=appointment, shipment_id=None, note="", by=USER
    )
    assert planned.method == "courier" and planned.appointment_id == appointment


async def test_tracking_stops_after_three_failures() -> None:
    rig = Rig()
    order = await rig.order()
    shipment = await rig.service.create_label(
        TENANT, order, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=USER
    )
    await rig.store.save(replace(shipment, tracking_number="NONE"))
    for _ in range(3):
        rig.clock += timedelta(hours=2)
        await rig.service.refresh_due(TENANT)
    assert (await rig.service.shipment(TENANT, shipment.id)).track_failures == 3
    rig.clock += timedelta(hours=2)
    assert await rig.store.to_track(TENANT, rig.clock, 3) == []


def test_the_partner_gets_no_health_detail() -> None:
    fields = set(FulfilmentOrder.__dataclass_fields__)
    assert fields == {"reference", "ship_to", "lines"}

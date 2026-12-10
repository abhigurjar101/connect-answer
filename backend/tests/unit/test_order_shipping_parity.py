"""Shipping parity, with the records in memory and the local fakes: return labels (inbound,
from the contact back to the client's location, leaving the order's delivery alone), a
signature asked of the carrier, cancelling at the fulfilment partner with a reason (and a
refusal kept plainly), a backorder at the partner raised as a "Needs you" item, the
shipping defaults of each order type, and address checks that only suggest. All names
and addresses are invented.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from test_order_shipments import BOX, HOME, TENANT, TO, USER, Rig

from connect.integrations.address.fake import FakeAddressCheck
from connect.integrations.ports import (
    FulfilmentOrder,
    FulfilmentStatus,
    NotConnected,
    Parcel,
    PostalAddress,
    ShipAddress,
    ShipLabel,
    SignatureType,
)
from connect.integrations.shipping.fake import FakeFulfilment, FakeShipper
from connect.modules.orders.application.addresses import AddressChecks
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.application.shipments import ShipmentService
from connect.modules.orders.domain.shipments import Shipment, ShippingDefaults, defaults_for
from connect.platform.common.errors import ConflictError, ValidationError


class Recording(FakeShipper):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[ShipAddress, ShipAddress, SignatureType, bool]] = []

    def create_label(
        self,
        *,
        ship_from: ShipAddress,
        ship_to: ShipAddress,
        parcels: Sequence[Parcel],
        carrier: str,
        service: str,
        reference: str,
        idempotency_key: str,
        signature: SignatureType = "none",
        return_label: bool = False,
    ) -> ShipLabel:
        self.calls.append((ship_from, ship_to, signature, return_label))
        return super().create_label(
            ship_from=ship_from,
            ship_to=ship_to,
            parcels=parcels,
            carrier=carrier,
            service=service,
            reference=reference,
            idempotency_key=idempotency_key,
            signature=signature,
            return_label=return_label,
        )


class Backordering(FakeFulfilment):
    def status(self, *, partner_ref: str) -> FulfilmentStatus:
        return FulfilmentStatus("backordered", partner_ref, detail="")


class Queue:
    def __init__(self) -> None:
        self.raised: list[tuple[UUID, str]] = []

    async def raise_exception(self, tenant_id: UUID, shipment: Shipment, summary: str) -> None:
        self.raised.append((shipment.id, summary))


class Defaults:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str], ShippingDefaults] = {}

    async def list(self, tenant_id: UUID) -> list[ShippingDefaults]:
        return [d for (t, _), d in self.rows.items() if t == tenant_id]

    async def save(self, defaults: ShippingDefaults) -> None:
        self.rows[(defaults.tenant_id, defaults.order_type)] = defaults

    async def remove(self, tenant_id: UUID, order_type: str) -> bool:
        return self.rows.pop((tenant_id, order_type), None) is not None


def _service(
    rig: Rig, *, carrier: FakeShipper | None = None, partner: FakeFulfilment | None = None
) -> tuple[ShipmentService, Queue, Defaults]:
    queue, defaults = Queue(), Defaults()
    service = ShipmentService(
        rig.store,
        rig.orders,
        rig.deliveries,
        shipper=carrier or rig.carrier,
        fulfilment=partner or rig.partner,
        labels=rig.labels,
        ship_from=rig.service._ship_from,  # pyright: ignore[reportPrivateUsage]
        documents=rig.documents,
        schedule=rig.calendar,
        defaults=defaults,
        queue=queue,
        now=lambda: rig.clock,
    )
    return service, queue, defaults


async def test_a_return_label_goes_from_the_contact_back_and_leaves_the_delivery() -> None:
    rig = Rig()
    carrier = Recording()
    service, _queue, _defaults = _service(rig, carrier=carrier)
    order = await rig.order()
    await rig.deliveries.deliver(TENANT, order, by=USER, method="courier")
    back = await service.create_label(
        TENANT,
        order,
        carrier="fake",
        service="ground",
        ship_to=TO,
        packages=BOX,
        by=USER,
        direction="inbound",
    )
    assert back.direction == "inbound" and back.tracking_number.startswith("FAKER")
    start, end, _signature, returning = carrier.calls[0]
    assert returning and start.name == TO.name and end == HOME
    assert rig.labels.kept[0][1].startswith("Return label")
    for _ in range(3):
        back = await service.refresh(TENANT, back.id)
    assert back.status == "delivered"
    delivery = await rig.deliveries.delivery(TENANT, order)
    assert delivery is not None and delivery.shipment_id is None
    with pytest.raises(ValidationError):
        await service.plan_delivery(
            TENANT,
            order,
            "shipment",
            appointment_id=None,
            shipment_id=back.id,
            note="",
            by=USER,
        )


async def test_an_outbound_label_asks_for_the_signature() -> None:
    rig = Rig()
    carrier = Recording()
    service, _queue, _defaults = _service(rig, carrier=carrier)
    order = await rig.order()
    plain = await service.rates(TENANT, order, TO, BOX)
    shipment = await service.create_label(
        TENANT,
        order,
        carrier="fake",
        service="ground",
        ship_to=TO,
        packages=BOX,
        by=USER,
        signature="adult",
    )
    assert carrier.calls[0][2] == "adult" and not carrier.calls[0][3]
    assert shipment.signature == "adult"
    assert shipment.rate_cents == plain[0].amount_cents + 600


async def test_the_partner_cancels_an_order_not_shipped_and_refuses_after() -> None:
    rig = Rig()
    service, _queue, _defaults = _service(rig)
    order = await rig.order()
    sent = await service.send_to_partner(TENANT, order, ship_to=TO, by=USER)
    with pytest.raises(ValidationError):
        await service.cancel_at_partner(TENANT, sent.id, reason=" ", by=USER)
    outcome = await service.cancel_at_partner(
        TENANT, sent.id, reason="Customer asked to wait", by=USER
    )
    assert outcome.cancelled and outcome.shipment.status == "cancelled"
    moves = await service.history(TENANT, sent.id)
    assert (moves[-1].to_status, moves[-1].detail) == (
        "cancelled",
        "Cancelled: Customer asked to wait",
    )
    assert moves[-1].by_user == USER
    with pytest.raises(ConflictError):
        await service.cancel_at_partner(TENANT, sent.id, reason="Again please", by=USER)

    other = await rig.order()
    shipped = await service.send_to_partner(TENANT, other, ship_to=TO, by=USER)
    shipped = await service.refresh(TENANT, shipped.id)
    assert shipped.status == "in_transit"
    with pytest.raises(ConflictError):
        await service.cancel_at_partner(TENANT, shipped.id, reason="Too late", by=USER)


async def test_a_partner_refusal_is_kept_plainly_and_nothing_else_changes() -> None:
    class Refusing(FakeFulfilment):
        def cancel(self, *, partner_ref: str, reason: str) -> FulfilmentStatus:
            return FulfilmentStatus("accepted", partner_ref, detail="picking has started")

    rig = Rig()
    service, _queue, _defaults = _service(rig, partner=Refusing())
    order = await rig.order()
    sent = await service.send_to_partner(TENANT, order, ship_to=TO, by=USER)
    outcome = await service.cancel_at_partner(TENANT, sent.id, reason="Wrong size", by=USER)
    assert not outcome.cancelled and outcome.refusal == "picking has started"
    assert outcome.shipment.status == "sent_to_partner"
    assert outcome.shipment.detail == "The partner would not cancel: picking has started"
    moves = await service.history(TENANT, sent.id)
    assert (moves[-1].from_status, moves[-1].to_status) == ("sent_to_partner", "sent_to_partner")


async def test_a_carriers_label_is_not_cancelled_at_the_partner() -> None:
    rig = Rig()
    service, _queue, _defaults = _service(rig)
    order = await rig.order()
    label = await service.create_label(
        TENANT, order, carrier="fake", service="ground", ship_to=TO, packages=BOX, by=USER
    )
    with pytest.raises(ConflictError):
        await service.cancel_at_partner(TENANT, label.id, reason="Not needed", by=USER)


async def test_a_backorder_at_the_partner_is_an_exception_for_a_person() -> None:
    rig = Rig()
    service, queue, _defaults = _service(rig, partner=Backordering())
    order = await rig.order()
    sent = await service.send_to_partner(TENANT, order, ship_to=TO, by=USER)
    moved = await service.refresh(TENANT, sent.id)
    assert moved.status == "exception" and moved.detail == "Backordered at the partner"
    assert queue.raised == [(sent.id, "Shipment needs attention: Backordered at the partner")]
    again = await service.refresh(TENANT, sent.id)
    assert again.status == "exception" and len(queue.raised) == 1
    outcome = await service.cancel_at_partner(TENANT, sent.id, reason="Use another", by=USER)
    assert outcome.cancelled


async def test_shipping_defaults_by_order_type_fall_back_to_every_type() -> None:
    rig = Rig()
    service, _queue, _defaults = _service(rig)
    now = datetime(2026, 12, 3, tzinfo=UTC)
    order = await rig.order_service.add(
        TENANT, USER, OrderDraft(contact_id=uuid4(), order_type="CP"), [ItemDraft("E0601", 1)]
    )
    assert await service.defaults_of_order(TENANT, order.id) is None
    await service.save_defaults(
        ShippingDefaults(TENANT, "", now, box_name="Small", weight_grams=900), by=USER
    )
    found = await service.defaults_of_order(TENANT, order.id)
    assert found is not None and found.box_name == "Small" and found.updated_by == USER
    await service.save_defaults(
        ShippingDefaults(
            TENANT, "CP", now, carrier="fake", service="express", signature="required"
        ),
        by=USER,
    )
    found = await service.defaults_of_order(TENANT, order.id)
    assert found is not None and (found.service, found.signature) == ("express", "required")
    assert [d.order_type for d in await service.list_defaults(TENANT)] == ["", "CP"]
    with pytest.raises(ValidationError):
        await service.save_defaults(ShippingDefaults(TENANT, "RS", now, service="x"), by=USER)
    with pytest.raises(ValidationError):
        await service.save_defaults(ShippingDefaults(TENANT, "RS", now, weight_grams=0), by=USER)
    await service.remove_defaults(TENANT, "CP")
    assert defaults_for(await service.list_defaults(TENANT), "CP") is not None


async def test_address_checks_only_suggest() -> None:
    checks = AddressChecks(FakeAddressCheck())
    found = await checks.city_state("94105")
    assert found is not None and (found.city, found.state) == ("SAN FRANCISCO", "CA")
    assert await checks.city_state("99999") is None
    with pytest.raises(ValidationError):
        await checks.city_state("9410")
    typed = PostalAddress("12 Example Street", "Chicago", "IL", "94105")
    result = await checks.check(typed)
    assert result.verdict == "corrected"
    assert result.suggestion is not None
    assert result.suggestion.line1 == "12 EXAMPLE ST"
    assert set(result.changed) == {"line1", "city", "state"}
    confirmed = await checks.check(PostalAddress("12 EXAMPLE ST", "SAN FRANCISCO", "CA", "94105"))
    assert confirmed.verdict == "confirmed" and confirmed.changed == ()
    missing = await checks.check(PostalAddress("Example Street", "Dallas", "TX", "75201"))
    assert missing.verdict == "not_found"
    with pytest.raises(NotConnected):
        await AddressChecks(None).check(typed)


def test_the_fake_partner_cancels_only_before_it_ships() -> None:
    partner = FakeFulfilment()
    order = FulfilmentOrder("SO-1", ShipAddress("A", "1 B St", "C", "IL", "60601"), ())
    ref = partner.submit(order, idempotency_key="k1").partner_ref
    assert partner.cancel(partner_ref=ref, reason="x").state == "cancelled"
    assert partner.status(partner_ref=ref).state == "cancelled"
    other = partner.submit(order, idempotency_key="k2").partner_ref
    partner.status(partner_ref=other)
    refused = partner.cancel(partner_ref=other, reason="x")
    assert refused.state == "shipped" and refused.detail

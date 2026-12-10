"""An order's shipments over HTTP: rates, a label (out to the contact, or a return label
back), sending to a fulfilment partner and cancelling there, voiding, asking where it is,
the history; planning the delivery and recording proof of delivery; the shipping defaults
of each order type.

Looking needs `orders.see`. Buying a label, sending to a partner, cancelling there, voiding
and asking the carrier need `orders.shipments.change`; planning the delivery, recording
proof and the shipping defaults need `orders.change`. Every route names the organization
in the path, the signed-in person must belong to it, and an order or a shipment of another
organization is answered as not found. `legacy_id` is never returned; no shipment is
deleted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.delivery_routes import OrderDeliveryModel
from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, SEE, SHIPMENTS_CHANGE
from connect.modules.orders.application.shipments import ShipmentService
from connect.modules.orders.domain.delivery import DeliveryMethod
from connect.modules.orders.domain.shipments import (
    Direction,
    Package,
    Shipment,
    ShipmentMove,
    ShippingDefaults,
    ShipTo,
    Signature,
)
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]


def _shipments(client: OrdersClient) -> ShipmentService:
    if client.shipments is None:
        raise ServiceUnavailableError("shipments are not configured")
    return client.shipments


class OrderShipToModel(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    line1: str = Field(min_length=1, max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(min_length=1, max_length=80)
    state: str = Field(min_length=1, max_length=40)
    postal_code: str = Field(min_length=1, max_length=20)
    country: str = Field(default="US", min_length=2, max_length=2)
    phone: str = Field(default="", max_length=30)

    def ship_to(self) -> ShipTo:
        return ShipTo(
            name=self.name,
            line1=self.line1,
            line2=self.line2,
            city=self.city,
            state=self.state,
            postal_code=self.postal_code,
            country=self.country,
            phone=self.phone,
        )

    @classmethod
    def of(cls, to: ShipTo) -> OrderShipToModel:
        return cls(
            name=to.name,
            line1=to.line1,
            line2=to.line2,
            city=to.city,
            state=to.state,
            postal_code=to.postal_code,
            country=to.country,
            phone=to.phone,
        )


class OrderPackageModel(BaseModel):
    weight_grams: int = Field(ge=1, le=70000)
    length_mm: int = Field(default=0, ge=0, le=3000)
    width_mm: int = Field(default=0, ge=0, le=3000)
    height_mm: int = Field(default=0, ge=0, le=3000)
    reference: str = Field(default="", max_length=60)
    declared_cents: int = Field(default=0, ge=0, le=5_000_000)
    """The value declared to the carrier; 0 leaves the carrier's default liability."""

    def package(self) -> Package:
        return Package(
            self.weight_grams,
            self.length_mm,
            self.width_mm,
            self.height_mm,
            self.reference,
            self.declared_cents,
        )


class OrderShipmentModel(BaseModel):
    id: UUID
    order_id: UUID
    via: str
    status: str
    carrier: str
    service: str
    tracking_number: str
    partner_ref: str
    rate_cents: int | None
    label_document_id: UUID | None
    ship_to: OrderShipToModel
    packages: list[OrderPackageModel]
    delivered_at: datetime | None
    signed_by: str
    detail: str
    last_tracked_at: datetime | None
    created_at: datetime
    updated_at: datetime
    source: str
    direction: str
    """outbound (to the contact) or inbound (a return label)."""
    signature: str
    ship_from_branch_id: UUID | None

    @classmethod
    def of(cls, shipment: Shipment) -> OrderShipmentModel:
        return cls(
            id=shipment.id,
            order_id=shipment.order_id,
            via=shipment.via,
            status=shipment.status,
            carrier=shipment.carrier,
            service=shipment.service,
            tracking_number=shipment.tracking_number,
            partner_ref=shipment.partner_ref,
            rate_cents=shipment.rate_cents,
            label_document_id=shipment.label_document_id,
            ship_to=OrderShipToModel.of(shipment.ship_to),
            packages=[
                OrderPackageModel(
                    weight_grams=p.weight_grams,
                    length_mm=p.length_mm,
                    width_mm=p.width_mm,
                    height_mm=p.height_mm,
                    reference=p.reference,
                    declared_cents=p.declared_cents,
                )
                for p in shipment.packages
            ],
            delivered_at=shipment.delivered_at,
            signed_by=shipment.signed_by,
            detail=shipment.detail,
            last_tracked_at=shipment.last_tracked_at,
            created_at=shipment.created_at,
            updated_at=shipment.updated_at,
            source=shipment.source,
            direction=shipment.direction,
            signature=shipment.signature,
            ship_from_branch_id=shipment.ship_from_branch_id,
        )


class OrderShipmentsResponse(BaseModel):
    shipments: list[OrderShipmentModel]
    """Oldest first."""


class OrderRatesBody(BaseModel):
    ship_to: OrderShipToModel
    """The contact's end: where it goes, or for a return label where it is collected."""
    packages: list[OrderPackageModel] = Field(min_length=1, max_length=20)
    direction: Direction = "outbound"
    ship_from_branch_id: UUID | None = None
    """The client's location; the organization's default when not named."""


class OrderRateModel(BaseModel):
    carrier: str
    service: str
    amount_cents: int
    days: int | None
    currency: str


class OrderRatesResponse(BaseModel):
    rates: list[OrderRateModel]
    """Cheapest first."""


class OrderLabelBody(OrderRatesBody):
    carrier: str = Field(min_length=1, max_length=40)
    service: str = Field(min_length=1, max_length=40)
    signature: Signature = "none"


class OrderPartnerBody(BaseModel):
    ship_to: OrderShipToModel


class OrderPartnerCancelBody(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class OrderPartnerCancelResponse(BaseModel):
    cancelled: bool
    refusal: str
    """The partner's words when it would not cancel; the shipment is then unchanged."""
    shipment: OrderShipmentModel


class OrderShippingDefaultsModel(BaseModel):
    order_type: str = Field(default="", max_length=40)
    """A code of the order type list; empty for every type."""
    box_name: str = Field(default="", max_length=60)
    length_mm: int = Field(default=0, ge=0, le=3000)
    width_mm: int = Field(default=0, ge=0, le=3000)
    height_mm: int = Field(default=0, ge=0, le=3000)
    weight_grams: int | None = Field(default=None, ge=1, le=70000)
    carrier: str = Field(default="", max_length=40)
    service: str = Field(default="", max_length=40)
    signature: Signature = "none"
    ship_from_branch_id: UUID | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, found: ShippingDefaults) -> OrderShippingDefaultsModel:
        return cls(
            order_type=found.order_type,
            box_name=found.box_name,
            length_mm=found.length_mm,
            width_mm=found.width_mm,
            height_mm=found.height_mm,
            weight_grams=found.weight_grams,
            carrier=found.carrier,
            service=found.service,
            signature=found.signature,
            ship_from_branch_id=found.ship_from_branch_id,
            updated_at=found.updated_at,
            updated_by=found.updated_by,
        )

    def defaults(self, tenant_id: UUID) -> ShippingDefaults:
        return ShippingDefaults(
            tenant_id=tenant_id,
            order_type=self.order_type.strip(),
            updated_at=utcnow(),
            box_name=self.box_name.strip(),
            length_mm=self.length_mm,
            width_mm=self.width_mm,
            height_mm=self.height_mm,
            weight_grams=self.weight_grams,
            carrier=self.carrier.strip().lower(),
            service=self.service.strip(),
            signature=self.signature,
            ship_from_branch_id=self.ship_from_branch_id,
        )


class OrderShippingDefaultsResponse(BaseModel):
    defaults: list[OrderShippingDefaultsModel]
    """By order type; the empty type (every type) first."""


class OrderShippingDefaultsOfOrderResponse(BaseModel):
    defaults: OrderShippingDefaultsModel | None
    """The order type's own, else every type's, else none."""


class OrderShipmentMoveModel(BaseModel):
    at: datetime
    from_status: str | None
    to_status: str
    detail: str
    by_user: UUID | None
    by_module: str

    @classmethod
    def of(cls, move: ShipmentMove) -> OrderShipmentMoveModel:
        return cls(
            at=move.at,
            from_status=move.from_status,
            to_status=move.to_status,
            detail=move.detail,
            by_user=move.by_user,
            by_module=move.by_module,
        )


class OrderShipmentHistoryResponse(BaseModel):
    moves: list[OrderShipmentMoveModel]
    """Oldest first."""


class OrderDeliveryPlanBody(BaseModel):
    method: DeliveryMethod
    appointment_id: UUID | None = None
    """For a courier: the order's delivery appointment, kept by scheduling."""
    shipment_id: UUID | None = None
    note: str = Field(default="", max_length=500)


class OrderProofBody(BaseModel):
    document_id: UUID
    """The signed delivery ticket or the carrier's proof, kept by documents."""
    note: str = Field(default="", max_length=500)


@router.get("/{order_id}/shipments", **SEE)
async def list_order_shipments(order_id: UUID, client: Client) -> OrderShipmentsResponse:
    found = await _shipments(client).of_order(client.tenant_id, order_id)
    return OrderShipmentsResponse(shipments=[OrderShipmentModel.of(s) for s in found])


@router.post("/{order_id}/shipments/rates", **SEE)
async def rate_order_shipment(
    order_id: UUID, body: OrderRatesBody, client: Client
) -> OrderRatesResponse:
    found = await _shipments(client).rates(
        client.tenant_id,
        order_id,
        body.ship_to.ship_to(),
        tuple(p.package() for p in body.packages),
        direction=body.direction,
        ship_from_branch_id=body.ship_from_branch_id,
    )
    return OrderRatesResponse(
        rates=[
            OrderRateModel(
                carrier=r.carrier,
                service=r.service,
                amount_cents=r.amount_cents,
                days=r.days,
                currency=r.currency,
            )
            for r in found
        ]
    )


@router.post("/{order_id}/shipments/label", **SHIPMENTS_CHANGE)
async def create_order_shipment_label(
    order_id: UUID, body: OrderLabelBody, client: Client
) -> OrderShipmentModel:
    """Buy a label; it is kept as a document on the order. `direction` inbound buys a
    return label: the contact sends the equipment back to the client's location."""
    shipment = await _shipments(client).create_label(
        client.tenant_id,
        order_id,
        carrier=body.carrier,
        service=body.service,
        ship_to=body.ship_to.ship_to(),
        packages=tuple(p.package() for p in body.packages),
        by=client.user_id,
        signature=body.signature,
        direction=body.direction,
        ship_from_branch_id=body.ship_from_branch_id,
    )
    return OrderShipmentModel.of(shipment)


@router.post("/shipments/{shipment_id}/cancel", **SHIPMENTS_CHANGE)
async def cancel_order_shipment_at_partner(
    shipment_id: UUID, body: OrderPartnerCancelBody, client: Client
) -> OrderPartnerCancelResponse:
    """Ask the fulfilment partner to cancel an order it has not shipped. A refusal leaves
    the shipment as it is and says why."""
    outcome = await _shipments(client).cancel_at_partner(
        client.tenant_id, shipment_id, reason=body.reason, by=client.user_id
    )
    return OrderPartnerCancelResponse(
        cancelled=outcome.cancelled,
        refusal=outcome.refusal,
        shipment=OrderShipmentModel.of(outcome.shipment),
    )


@router.get("/shipping/defaults", **SEE)
async def list_order_shipping_defaults(client: Client) -> OrderShippingDefaultsResponse:
    found = await _shipments(client).list_defaults(client.tenant_id)
    return OrderShippingDefaultsResponse(defaults=[OrderShippingDefaultsModel.of(d) for d in found])


@router.put("/shipping/defaults", **CHANGE)
async def save_order_shipping_defaults(
    body: OrderShippingDefaultsModel, client: Client
) -> OrderShippingDefaultsModel:
    """Adds or replaces the shipping defaults of one order type (empty: every type)."""
    saved = await _shipments(client).save_defaults(
        body.defaults(client.tenant_id), by=client.user_id
    )
    return OrderShippingDefaultsModel.of(saved)


@router.delete("/shipping/defaults", **CHANGE, status_code=204)
async def remove_order_shipping_defaults(
    client: Client, order_type: Annotated[str, Query(max_length=40)] = ""
) -> None:
    await _shipments(client).remove_defaults(client.tenant_id, order_type)


@router.get("/{order_id}/shipping-defaults", **SEE)
async def get_order_shipping_defaults(
    order_id: UUID, client: Client
) -> OrderShippingDefaultsOfOrderResponse:
    """What a new label of this order starts with."""
    found = await _shipments(client).defaults_of_order(client.tenant_id, order_id)
    return OrderShippingDefaultsOfOrderResponse(
        defaults=OrderShippingDefaultsModel.of(found) if found else None
    )


@router.post("/{order_id}/shipments/partner", **SHIPMENTS_CHANGE)
async def send_order_to_partner(
    order_id: UUID, body: OrderPartnerBody, client: Client
) -> OrderShipmentModel:
    shipment = await _shipments(client).send_to_partner(
        client.tenant_id, order_id, ship_to=body.ship_to.ship_to(), by=client.user_id
    )
    return OrderShipmentModel.of(shipment)


class OrderTrackingBody(BaseModel):
    carrier: str = Field(min_length=2, max_length=40)
    tracking_number: str = Field(min_length=4, max_length=60)
    service: str = Field(default="", max_length=60)
    ship_to: OrderShipToModel


@router.post("/{order_id}/shipments/tracking", **SHIPMENTS_CHANGE)
async def add_order_shipment_tracking(
    order_id: UUID, body: OrderTrackingBody, client: Client
) -> OrderShipmentModel:
    """A parcel shipped outside the app, entered with its carrier and tracking number. It
    is tracked like any other shipment and is how the order will be delivered."""
    shipment = await _shipments(client).add_tracking(
        client.tenant_id,
        order_id,
        carrier=body.carrier,
        tracking_number=body.tracking_number,
        service=body.service,
        ship_to=body.ship_to.ship_to(),
        by=client.user_id,
    )
    return OrderShipmentModel.of(shipment)


@router.get("/shipments/{shipment_id}", **SEE)
async def get_order_shipment(shipment_id: UUID, client: Client) -> OrderShipmentModel:
    return OrderShipmentModel.of(await _shipments(client).shipment(client.tenant_id, shipment_id))


@router.get("/shipments/{shipment_id}/history", **SEE)
async def get_order_shipment_history(
    shipment_id: UUID, client: Client
) -> OrderShipmentHistoryResponse:
    moves = await _shipments(client).history(client.tenant_id, shipment_id)
    return OrderShipmentHistoryResponse(moves=[OrderShipmentMoveModel.of(m) for m in moves])


@router.post("/shipments/{shipment_id}/void", **SHIPMENTS_CHANGE)
async def void_order_shipment(shipment_id: UUID, client: Client) -> OrderShipmentModel:
    return OrderShipmentModel.of(
        await _shipments(client).void(client.tenant_id, shipment_id, by=client.user_id)
    )


@router.post("/shipments/{shipment_id}/refresh", **SHIPMENTS_CHANGE)
async def refresh_order_shipment(shipment_id: UUID, client: Client) -> OrderShipmentModel:
    """Ask the carrier or the partner where it is now."""
    return OrderShipmentModel.of(
        await _shipments(client).refresh(client.tenant_id, shipment_id, by=client.user_id)
    )


@router.put("/{order_id}/delivery", **CHANGE)
async def plan_order_delivery(
    order_id: UUID, body: OrderDeliveryPlanBody, client: Client
) -> OrderDeliveryModel:
    """How the order will be delivered: by a courier appointment, a shipment, a pickup."""
    planned = await _shipments(client).plan_delivery(
        client.tenant_id,
        order_id,
        body.method,
        appointment_id=body.appointment_id,
        shipment_id=body.shipment_id,
        note=body.note,
        by=client.user_id,
    )
    return OrderDeliveryModel.of(planned)


@router.post("/{order_id}/delivery/proof", **CHANGE)
async def record_order_delivery_proof(
    order_id: UUID, body: OrderProofBody, client: Client
) -> OrderDeliveryModel:
    """Proof of delivery: links the document and marks the order delivered, once."""
    delivered = await _shipments(client).proof(
        client.tenant_id, order_id, body.document_id, note=body.note, by=client.user_id
    )
    return OrderDeliveryModel.of(delivered)

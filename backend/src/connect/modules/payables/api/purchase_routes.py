"""Payables over HTTP: direct purchases (bought without a purchase order) and asking the
carrier where a purchase order's or a purchase's parcels are.

Looking and asking the carrier need `payables.see`; adding, changing, receiving and
cancelling a purchase and its tracking numbers need `payables.change`, as receiving a
purchase order does. A purchase is kept as a draft until a person receives it, which puts
its stock lines into inventory through inventory's own service and sets each item's cost.
Its files are documents of the record `payables_purchase`. Every route names the
organization; a record of another organization is not found. Money is in minor units.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.payables.api.dependencies import PayablesClient, get_payables
from connect.modules.payables.api.permissions import CHANGE, SEE
from connect.modules.payables.api.routes import PayablesMoveModel, PayablesPoTrackingBody
from connect.modules.payables.application.ports import PurchaseSort
from connect.modules.payables.application.service import PurchaseLineDraft, TrackingAnswer
from connect.modules.payables.domain.records import Purchase, PurchaseStatus

router = APIRouter(prefix="/tenants/{tenant_id}/payables", tags=["payables"])

Client = Annotated[PayablesClient, Depends(get_payables)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Money = Annotated[int, Field(ge=0, le=10**13)]
Quantity = Annotated[int, Field(ge=1, le=1_000_000)]


class PayablesPurchaseLineModel(BaseModel):
    id: UUID
    line_no: int
    item_id: UUID | None
    description: str
    quantity: int
    """In purchase units."""
    unit_cost: int
    """Per purchase unit."""
    amount: int
    purchase_unit: str
    units_per: int
    stock_quantity: int
    """What goes into stock: quantity x units_per."""
    lot: str
    expires_on: date | None
    serials: list[str]
    movement_ids: list[UUID]


class PayablesPurchaseModel(BaseModel):
    id: UUID
    number: str
    vendor_id: UUID
    status: PurchaseStatus
    status_reason: str
    purchased_on: date
    currency: str
    total: int
    location_id: UUID | None
    vendor_reference: str
    notes: str
    tracking: list[str]
    lines: list[PayablesPurchaseLineModel]
    received_at: datetime | None
    received_by: UUID | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, purchase: Purchase) -> PayablesPurchaseModel:
        return cls(
            id=purchase.id,
            number=purchase.number,
            vendor_id=purchase.vendor_id,
            status=purchase.status,
            status_reason=purchase.status_reason,
            purchased_on=purchase.purchased_on,
            currency=purchase.currency,
            total=purchase.total,
            location_id=purchase.location_id,
            vendor_reference=purchase.vendor_reference,
            notes=purchase.notes,
            tracking=list(purchase.tracking),
            lines=[
                PayablesPurchaseLineModel(
                    id=line.id,
                    line_no=line.line_no,
                    item_id=line.item_id,
                    description=line.description,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    amount=line.amount,
                    purchase_unit=line.purchase_unit,
                    units_per=line.units_per,
                    stock_quantity=line.stock_quantity,
                    lot=line.lot,
                    expires_on=line.expires_on,
                    serials=list(line.serials),
                    movement_ids=list(line.movement_ids),
                )
                for line in purchase.lines
            ],
            received_at=purchase.received_at,
            received_by=purchase.received_by,
            created_by=purchase.created_by,
            created_at=purchase.created_at,
            updated_at=purchase.updated_at,
            source=purchase.source,
        )


class PayablesPurchasesResponse(BaseModel):
    purchases: list[PayablesPurchaseModel]
    total: int


class PayablesPurchaseLineBody(BaseModel):
    quantity: Quantity
    unit_cost: Money
    item_id: UUID | None = None
    description: str = Field(default="", max_length=200)
    units_per: int | None = Field(default=None, ge=1, le=100000)
    purchase_unit: str | None = Field(default=None, max_length=20)
    lot: str = Field(default="", max_length=60)
    expires_on: date | None = None
    serials: list[str] = Field(default_factory=list[str], max_length=500)


class PayablesPurchaseBody(BaseModel):
    vendor_id: UUID
    purchased_on: date | None = None
    """Today when not given."""
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    location_id: UUID | None = None
    """Where its stock goes when received."""
    vendor_reference: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=1000)
    tracking: list[str] = Field(default_factory=list[str], max_length=20)
    lines: list[PayablesPurchaseLineBody] = Field(min_length=1, max_length=200)
    receive: bool = False
    """True receives it at once (it is here); false keeps it as on its way."""


class PayablesPurchaseChangeBody(BaseModel):
    purchased_on: date
    location_id: UUID | None = None
    vendor_reference: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=1000)
    tracking: list[str] = Field(default_factory=list[str], max_length=20)
    lines: list[PayablesPurchaseLineBody] = Field(min_length=1, max_length=200)


class PayablesPurchaseReceiveBody(BaseModel):
    location_id: UUID | None = None
    """None: the purchase's own location."""


class PayablesPurchaseCancelBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class PayablesTrackingAnswerModel(BaseModel):
    number: str
    carrier: str
    """ups, usps, fedex, or blank when the number's shape does not say."""
    status: str
    """label_created, in_transit, out_for_delivery, delivered, exception, returned; blank
    when not known."""
    detail: str
    place: str
    at: datetime | None
    delivered_at: datetime | None
    problem: str
    """Why the carrier gave no answer, in plain words; blank when it did."""

    @classmethod
    def of(cls, answer: TrackingAnswer) -> PayablesTrackingAnswerModel:
        return cls(
            number=answer.number,
            carrier=answer.carrier,
            status=answer.status,
            detail=answer.detail,
            place=answer.place,
            at=answer.at,
            delivered_at=answer.delivered_at,
            problem=answer.problem,
        )


def _lines(lines: list[PayablesPurchaseLineBody]) -> list[PurchaseLineDraft]:
    return [
        PurchaseLineDraft(
            quantity=x.quantity,
            unit_cost=x.unit_cost,
            item_id=x.item_id,
            description=x.description,
            units_per=x.units_per,
            purchase_unit=x.purchase_unit,
            lot=x.lot,
            expires_on=x.expires_on,
            serials=tuple(x.serials),
        )
        for x in lines
    ]


@router.get("/purchases", **SEE)
async def list_payables_purchases(
    client: Client,
    q: Annotated[str, Query(max_length=80)] = "",
    status: Annotated[list[PurchaseStatus] | None, Query()] = None,
    vendor_id: UUID | None = None,
    item_id: UUID | None = None,
    purchased_from: date | None = None,
    purchased_to: date | None = None,
    sort: PurchaseSort = "-purchased_on",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesPurchasesResponse:
    """`q` matches the number, the vendor's reference or the notes; `item_id` gives an
    item's purchase history."""
    found, total = await client.payables.purchases(
        client.tenant_id,
        q=q,
        statuses=status or (),
        vendor_id=vendor_id,
        item_id=item_id,
        purchased_from=purchased_from,
        purchased_to=purchased_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PayablesPurchasesResponse(
        purchases=[PayablesPurchaseModel.of(p) for p in found], total=total
    )


@router.post("/purchases", **CHANGE)
async def add_payables_purchase(
    body: PayablesPurchaseBody, client: Client
) -> PayablesPurchaseModel:
    purchase = await client.payables.add_purchase(
        client.tenant_id,
        client.user_id,
        vendor_id=body.vendor_id,
        lines=_lines(body.lines),
        purchased_on=body.purchased_on,
        currency=body.currency,
        location_id=body.location_id,
        vendor_reference=body.vendor_reference,
        notes=body.notes,
        tracking=body.tracking,
    )
    if body.receive:
        purchase = await client.payables.receive_purchase(
            client.tenant_id, client.user_id, purchase.id
        )
    return PayablesPurchaseModel.of(purchase)


@router.get("/purchases/{purchase_id}", **SEE)
async def get_payables_purchase(purchase_id: UUID, client: Client) -> PayablesPurchaseModel:
    return PayablesPurchaseModel.of(await client.payables.purchase(client.tenant_id, purchase_id))


@router.put("/purchases/{purchase_id}", **CHANGE)
async def change_payables_purchase(
    purchase_id: UUID, body: PayablesPurchaseChangeBody, client: Client
) -> PayablesPurchaseModel:
    """Only while not yet received."""
    return PayablesPurchaseModel.of(
        await client.payables.change_purchase(
            client.tenant_id,
            purchase_id,
            lines=_lines(body.lines),
            purchased_on=body.purchased_on,
            location_id=body.location_id,
            vendor_reference=body.vendor_reference,
            notes=body.notes,
            tracking=body.tracking,
        )
    )


@router.post("/purchases/{purchase_id}/receive", **CHANGE)
async def receive_payables_purchase(
    purchase_id: UUID, body: PayablesPurchaseReceiveBody, client: Client
) -> PayablesPurchaseModel:
    """Everything came in: stock lines go into inventory and set each item's cost. Again
    gives back the purchase as it is."""
    return PayablesPurchaseModel.of(
        await client.payables.receive_purchase(
            client.tenant_id, client.user_id, purchase_id, location_id=body.location_id
        )
    )


@router.post("/purchases/{purchase_id}/cancel", **CHANGE)
async def cancel_payables_purchase(
    purchase_id: UUID, body: PayablesPurchaseCancelBody, client: Client
) -> PayablesPurchaseModel:
    """It never came; only before it is received."""
    return PayablesPurchaseModel.of(
        await client.payables.cancel_purchase(
            client.tenant_id, client.user_id, purchase_id, body.reason
        )
    )


@router.put("/purchases/{purchase_id}/tracking", **CHANGE)
async def set_payables_purchase_tracking(
    purchase_id: UUID, body: PayablesPoTrackingBody, client: Client
) -> PayablesPurchaseModel:
    return PayablesPurchaseModel.of(
        await client.payables.set_purchase_tracking(client.tenant_id, purchase_id, body.numbers)
    )


@router.get("/purchases/{purchase_id}/history", **SEE)
async def list_payables_purchase_history(
    purchase_id: UUID, client: Client
) -> list[PayablesMoveModel]:
    found = await client.payables.history(client.tenant_id, "purchase", purchase_id)
    return [PayablesMoveModel.of(m) for m in found]


@router.get("/purchases/{purchase_id}/tracking/status", **SEE)
async def track_payables_purchase(
    purchase_id: UUID, client: Client
) -> list[PayablesTrackingAnswerModel]:
    """Where each tracking number's parcel is, as the carrier says. Nothing is kept."""
    found = await client.payables.track(client.tenant_id, "purchase", purchase_id)
    return [PayablesTrackingAnswerModel.of(a) for a in found]


@router.get("/purchase-orders/{po_id}/tracking/status", **SEE)
async def track_payables_purchase_order(
    po_id: UUID, client: Client
) -> list[PayablesTrackingAnswerModel]:
    """Where each tracking number's parcel is, as the carrier says. Nothing is kept."""
    found = await client.payables.track(client.tenant_id, "purchase_order", po_id)
    return [PayablesTrackingAnswerModel.of(a) for a in found]

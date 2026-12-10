"""Inventory over HTTP: items, locations, stock, lots, serial units, movements, and the
changes of stock a person makes.

Looking needs `inventory.see`; receiving, moving and returning stock need
`inventory.change`; adjusting, writing off and counting need `inventory.adjust`; items,
locations and settings need `inventory.settings.change`. Allocating to an order and
delivering are on the orders routes, with orders' permissions. Every route names the
organization in the path, the signed-in person must belong to it, and a record of another
organization is answered as not found. `legacy_id` is never returned; nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.inventory.api.dependencies import InventoryClient, get_inventory
from connect.modules.inventory.api.permissions import ADJUST, CHANGE, SEE, SETTINGS
from connect.modules.inventory.domain.location_details import (
    BillingAddress,
    LocationDetails,
    Permit,
)
from connect.modules.inventory.domain.stock import (
    Actor,
    Count,
    Item,
    ItemDetails,
    Location,
    LocationKind,
    Lot,
    Movement,
    MovementKind,
    Place,
    Serial,
    SerialStatus,
    Settings,
    Stock,
)

router = APIRouter(prefix="/tenants/{tenant_id}/inventory", tags=["inventory"])

Client = Annotated[InventoryClient, Depends(get_inventory)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Serials = Annotated[list[str], Field(default_factory=list[str], max_length=500)]


def _person(client: InventoryClient) -> Actor:
    return Actor(user_id=client.user_id)


# ---- items -------------------------------------------------------------------------------


class InventoryItemDetailsModel(BaseModel):
    """What the old Product page kept besides stock. Group and category are codes of the
    client's `product_group` and `product_category` lists."""

    product_group: str = Field(default="", max_length=40)
    product_category: str = Field(default="", max_length=40)
    reference_id: str = Field(default="", max_length=60)
    retail_price: int | None = Field(default=None, ge=0, le=10**11)
    """Minor units, in the item's cost currency (USD when it has none)."""
    billing_unit: str = Field(default="", max_length=20)
    billing_quantity: int = Field(default=1, ge=1, le=100000)
    calculate_billing: bool = False
    reorder_quantity: int = Field(default=0, ge=0, le=100000)
    associated_item_ids: list[UUID] = Field(default_factory=list[UUID], max_length=20)
    maintenance_required: bool = False
    maintenance_frequency: str = Field(default="", max_length=20)
    """monthly, quarterly, semiannual, annual; blank when no maintenance."""
    description: str = Field(default="", max_length=4000)
    video_url: str = Field(default="", max_length=500)
    video_description: str = Field(default="", max_length=200)

    @classmethod
    def of(cls, details: ItemDetails) -> InventoryItemDetailsModel:
        return cls(
            product_group=details.product_group,
            product_category=details.product_category,
            reference_id=details.reference_id,
            retail_price=details.retail_price,
            billing_unit=details.billing_unit,
            billing_quantity=details.billing_quantity,
            calculate_billing=details.calculate_billing,
            reorder_quantity=details.reorder_quantity,
            associated_item_ids=list(details.associated_item_ids),
            maintenance_required=details.maintenance_required,
            maintenance_frequency=details.maintenance_frequency,
            description=details.description,
            video_url=details.video_url,
            video_description=details.video_description,
        )

    def value(self) -> ItemDetails:
        return ItemDetails(
            product_group=self.product_group,
            product_category=self.product_category,
            reference_id=self.reference_id,
            retail_price=self.retail_price,
            billing_unit=self.billing_unit,
            billing_quantity=self.billing_quantity,
            calculate_billing=self.calculate_billing,
            reorder_quantity=self.reorder_quantity,
            associated_item_ids=tuple(self.associated_item_ids),
            maintenance_required=self.maintenance_required,
            maintenance_frequency=self.maintenance_frequency,
            description=self.description,
            video_url=self.video_url,
            video_description=self.video_description,
        )


class InventoryItemModel(BaseModel):
    id: UUID
    code: str
    name: str
    billing_code: str
    manufacturer: str
    unit: str
    serialized: bool
    lot_tracked: bool
    reorder_point: int
    active: bool
    unit_cost: int | None
    """Minor units of `cost_currency`; None when not known."""
    cost_currency: str
    purchase_unit: str
    """What it is bought in; blank: the same as `unit`."""
    units_per_purchase: int
    """How many of `unit` one purchase unit holds."""
    photo_document_id: UUID | None
    """The photo chosen to be shown first; None: the oldest."""
    details: InventoryItemDetailsModel
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, item: Item) -> InventoryItemModel:
        return cls(
            id=item.id,
            code=item.code,
            name=item.name,
            billing_code=item.billing_code,
            manufacturer=item.manufacturer,
            unit=item.unit,
            serialized=item.serialized,
            lot_tracked=item.lot_tracked,
            reorder_point=item.reorder_point,
            active=item.active,
            unit_cost=item.unit_cost,
            cost_currency=item.cost_currency,
            purchase_unit=item.purchase_unit,
            units_per_purchase=item.units_per_purchase,
            photo_document_id=item.photo_document_id,
            details=InventoryItemDetailsModel.of(item.details),
            created_at=item.created_at,
            updated_at=item.updated_at,
            source=item.source,
        )


class InventoryItemsResponse(BaseModel):
    items: list[InventoryItemModel]
    """By code."""
    total: int


class InventoryItemBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    billing_code: str = Field(default="", max_length=40)
    manufacturer: str = Field(default="", max_length=120)
    unit: str = Field(default="each", max_length=20)
    serialized: bool = False
    lot_tracked: bool = False
    reorder_point: int = Field(default=0, ge=0, le=100000)
    unit_cost: int | None = Field(default=None, ge=0, le=10**11)
    cost_currency: str = Field(default="USD", max_length=3)
    purchase_unit: str = Field(default="", max_length=20)
    units_per_purchase: int = Field(default=1, ge=1, le=100000)
    details: InventoryItemDetailsModel | None = None


class InventoryItemChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    billing_code: str = Field(default="", max_length=40)
    manufacturer: str = Field(default="", max_length=120)
    unit: str = Field(default="each", max_length=20)
    reorder_point: int = Field(default=0, ge=0, le=100000)
    active: bool = True
    keep_cost: bool = True
    """True keeps the cost there; false sets `unit_cost` (None: not known)."""
    unit_cost: int | None = Field(default=None, ge=0, le=10**11)
    cost_currency: str = Field(default="USD", max_length=3)
    purchase_unit: str | None = Field(default=None, max_length=20)
    """None keeps the purchase unit and `units_per_purchase` there."""
    units_per_purchase: int = Field(default=1, ge=1, le=100000)
    details: InventoryItemDetailsModel | None = None
    """None keeps the details there."""


@router.get("/items", **SEE)
async def list_inventory_items(
    client: Client,
    search: Annotated[str, Query(max_length=60)] = "",
    include_inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventoryItemsResponse:
    found, total = await client.inventory.items(
        client.tenant_id,
        search=search,
        active_only=not include_inactive,
        limit=limit,
        offset=offset,
    )
    return InventoryItemsResponse(items=[InventoryItemModel.of(i) for i in found], total=total)


@router.post("/items", **SETTINGS)
async def add_inventory_item(body: InventoryItemBody, client: Client) -> InventoryItemModel:
    item = await client.inventory.add_item(
        client.tenant_id,
        code=body.code,
        name=body.name,
        billing_code=body.billing_code,
        manufacturer=body.manufacturer,
        unit=body.unit,
        serialized=body.serialized,
        lot_tracked=body.lot_tracked,
        reorder_point=body.reorder_point,
        unit_cost=body.unit_cost,
        cost_currency=body.cost_currency,
        purchase_unit=body.purchase_unit,
        units_per_purchase=body.units_per_purchase,
        details=body.details.value() if body.details is not None else None,
        by=_person(client),
    )
    return InventoryItemModel.of(item)


@router.get("/items/{item_id}", **SEE)
async def get_inventory_item(item_id: UUID, client: Client) -> InventoryItemModel:
    return InventoryItemModel.of(await client.inventory.item(client.tenant_id, item_id))


@router.put("/items/{item_id}", **SETTINGS)
async def change_inventory_item(
    item_id: UUID, body: InventoryItemChangeBody, client: Client
) -> InventoryItemModel:
    item = await client.inventory.change_item(
        client.tenant_id,
        item_id,
        name=body.name,
        billing_code=body.billing_code,
        manufacturer=body.manufacturer,
        unit=body.unit,
        reorder_point=body.reorder_point,
        active=body.active,
        cost=None if body.keep_cost else (body.unit_cost, body.cost_currency),
        buying=None
        if body.purchase_unit is None
        else (body.purchase_unit, body.units_per_purchase),
        details=body.details.value() if body.details is not None else None,
        by=_person(client),
    )
    return InventoryItemModel.of(item)


class InventoryLotModel(BaseModel):
    id: UUID
    item_id: UUID
    number: str
    expires_on: date | None
    created_at: datetime

    @classmethod
    def of(cls, lot: Lot) -> InventoryLotModel:
        return cls(
            id=lot.id,
            item_id=lot.item_id,
            number=lot.number,
            expires_on=lot.expires_on,
            created_at=lot.created_at,
        )


class InventoryLotsResponse(BaseModel):
    lots: list[InventoryLotModel]
    """Soonest expiry first."""


@router.get("/items/{item_id}/lots", **SEE)
async def list_inventory_lots(item_id: UUID, client: Client) -> InventoryLotsResponse:
    found = await client.inventory.lots(client.tenant_id, item_id)
    return InventoryLotsResponse(lots=[InventoryLotModel.of(lot) for lot in found])


# ---- locations ---------------------------------------------------------------------------


class InventoryPlaceModel(BaseModel):
    """Where a location is and who to ask there."""

    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    region: str = Field(default="", max_length=60)
    postal_code: str = Field(default="", max_length=20)
    contact_name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=25)
    email: str = Field(default="", max_length=254)
    fax: str = Field(default="", max_length=25)

    @classmethod
    def of(cls, place: Place) -> InventoryPlaceModel:
        return cls(
            line1=place.line1,
            line2=place.line2,
            city=place.city,
            region=place.region,
            postal_code=place.postal_code,
            contact_name=place.contact_name,
            phone=place.phone,
            email=place.email,
            fax=place.fax,
        )

    def place(self) -> Place:
        return Place(
            line1=self.line1,
            line2=self.line2,
            city=self.city,
            region=self.region,
            postal_code=self.postal_code,
            contact_name=self.contact_name,
            phone=self.phone,
            email=self.email,
            fax=self.fax,
        )


class InventoryPermitModel(BaseModel):
    number: str = Field(default="", max_length=60)
    kind: str = Field(default="", max_length=60)
    authority: str = Field(default="", max_length=120)
    issued_on: date | None = None
    expires_on: date | None = None


class InventoryBillingAddressModel(BaseModel):
    company: str = Field(default="", max_length=200)
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    region: str = Field(default="", max_length=60)
    postal_code: str = Field(default="", max_length=20)


class InventoryLocationDetailsModel(BaseModel):
    """The old Warehouse page's plainer values."""

    servicing_location_id: UUID | None = None
    """The warehouse that restocks this one."""
    auto_purchase: bool = False
    reorder_alert: int | None = Field(default=None, ge=0, le=1_000_000)
    description: str = Field(default="", max_length=2000)
    contact_last_name: str = Field(default="", max_length=60)
    mobile: str = Field(default="", max_length=40)
    permit: InventoryPermitModel = Field(default_factory=InventoryPermitModel)
    billing: InventoryBillingAddressModel = Field(default_factory=InventoryBillingAddressModel)

    def to_domain(self) -> LocationDetails:
        return LocationDetails(
            servicing_location_id=self.servicing_location_id,
            auto_purchase=self.auto_purchase,
            reorder_alert=self.reorder_alert,
            description=self.description,
            contact_last_name=self.contact_last_name,
            mobile=self.mobile,
            permit=Permit(**self.permit.model_dump()),
            billing=BillingAddress(**self.billing.model_dump()),
        )

    @classmethod
    def of(cls, details: LocationDetails) -> InventoryLocationDetailsModel:
        permit, billing = details.permit, details.billing
        return cls(
            servicing_location_id=details.servicing_location_id,
            auto_purchase=details.auto_purchase,
            reorder_alert=details.reorder_alert,
            description=details.description,
            contact_last_name=details.contact_last_name,
            mobile=details.mobile,
            permit=InventoryPermitModel(
                number=permit.number,
                kind=permit.kind,
                authority=permit.authority,
                issued_on=permit.issued_on,
                expires_on=permit.expires_on,
            ),
            billing=InventoryBillingAddressModel(
                company=billing.company,
                line1=billing.line1,
                line2=billing.line2,
                city=billing.city,
                region=billing.region,
                postal_code=billing.postal_code,
            ),
        )


class InventoryLocationModel(BaseModel):
    id: UUID
    code: str
    name: str
    kind: str
    branch_id: UUID | None
    active: bool
    place: InventoryPlaceModel
    details: InventoryLocationDetailsModel
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, location: Location) -> InventoryLocationModel:
        return cls(
            id=location.id,
            code=location.code,
            name=location.name,
            kind=location.kind,
            branch_id=location.branch_id,
            active=location.active,
            place=InventoryPlaceModel.of(location.place),
            details=InventoryLocationDetailsModel.of(location.details),
            created_at=location.created_at,
            updated_at=location.updated_at,
        )


class InventoryLocationsResponse(BaseModel):
    locations: list[InventoryLocationModel]
    """By code."""


class InventoryLocationBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    kind: LocationKind
    branch_id: UUID | None = None
    place: InventoryPlaceModel | None = None
    details: InventoryLocationDetailsModel | None = None


class InventoryLocationChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    branch_id: UUID | None = None
    active: bool = True
    place: InventoryPlaceModel | None = None
    """None keeps the address and contact there."""
    details: InventoryLocationDetailsModel | None = None
    """None keeps the details the location has."""


@router.get("/locations", **SEE)
async def list_inventory_locations(
    client: Client, branch_id: UUID | None = None, include_inactive: bool = False
) -> InventoryLocationsResponse:
    found = await client.inventory.locations(
        client.tenant_id, branch_id=branch_id, active_only=not include_inactive
    )
    return InventoryLocationsResponse(locations=[InventoryLocationModel.of(x) for x in found])


@router.post("/locations", **SETTINGS)
async def add_inventory_location(
    body: InventoryLocationBody, client: Client
) -> InventoryLocationModel:
    location = await client.inventory.add_location(
        client.tenant_id,
        code=body.code,
        name=body.name,
        kind=body.kind,
        branch_id=body.branch_id,
        place=body.place.place() if body.place else None,
        by=_person(client),
        details=body.details.to_domain() if body.details else None,
    )
    return InventoryLocationModel.of(location)


@router.put("/locations/{location_id}", **SETTINGS)
async def change_inventory_location(
    location_id: UUID, body: InventoryLocationChangeBody, client: Client
) -> InventoryLocationModel:
    location = await client.inventory.change_location(
        client.tenant_id,
        location_id,
        name=body.name,
        branch_id=body.branch_id,
        active=body.active,
        place=body.place.place() if body.place else None,
        by=_person(client),
        details=body.details.to_domain() if body.details else None,
    )
    return InventoryLocationModel.of(location)


# ---- what there is -----------------------------------------------------------------------


class InventoryStockModel(BaseModel):
    item_id: UUID
    location_id: UUID
    lot_id: UUID | None
    on_hand: int
    allocated: int
    available: int
    updated_at: datetime

    @classmethod
    def of(cls, stock: Stock) -> InventoryStockModel:
        return cls(
            item_id=stock.item_id,
            location_id=stock.location_id,
            lot_id=stock.lot_id,
            on_hand=stock.on_hand,
            allocated=stock.allocated,
            available=stock.available,
            updated_at=stock.updated_at,
        )


class InventoryStockResponse(BaseModel):
    stock: list[InventoryStockModel]
    total: int


@router.get("/stock", **SEE)
async def list_inventory_stock(
    client: Client,
    item_id: UUID | None = None,
    location_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventoryStockResponse:
    """What is on hand, per item, location and lot."""
    found, total = await client.inventory.stock(
        client.tenant_id, item_id=item_id, location_id=location_id, limit=limit, offset=offset
    )
    return InventoryStockResponse(stock=[InventoryStockModel.of(s) for s in found], total=total)


class InventorySerialModel(BaseModel):
    id: UUID
    item_id: UUID
    serial: str
    status: str
    location_id: UUID | None
    order_id: UUID | None
    order_item_id: UUID | None
    transfer_id: UUID | None
    asset_number: str
    """The client's own asset tag; blank: none."""
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, unit: Serial) -> InventorySerialModel:
        return cls(
            id=unit.id,
            item_id=unit.item_id,
            serial=unit.serial,
            status=unit.status,
            location_id=unit.location_id,
            order_id=unit.order_id,
            order_item_id=unit.order_item_id,
            transfer_id=unit.transfer_id,
            asset_number=unit.asset_number,
            created_at=unit.created_at,
            updated_at=unit.updated_at,
        )


class InventorySerialsResponse(BaseModel):
    serials: list[InventorySerialModel]
    total: int


class InventoryAssetNumberBody(BaseModel):
    serial: str = Field(min_length=1, max_length=60)
    asset_number: str = Field(default="", max_length=60)
    """Blank clears it."""


class InventoryAssetNumbersBody(BaseModel):
    item_id: UUID
    numbers: list[InventoryAssetNumberBody] = Field(min_length=1, max_length=500)


@router.put("/serials/asset-numbers", **CHANGE)
async def set_inventory_asset_numbers(
    body: InventoryAssetNumbersBody, client: Client
) -> InventorySerialsResponse:
    """Give serial units of an item their asset numbers, by serial number."""
    saved = await client.inventory.set_asset_numbers(
        client.tenant_id, body.item_id, {n.serial: n.asset_number for n in body.numbers}
    )
    return InventorySerialsResponse(
        serials=[InventorySerialModel.of(u) for u in saved], total=len(saved)
    )


@router.get("/serials", **SEE)
async def list_inventory_serials(
    client: Client,
    item_id: UUID | None = None,
    status: SerialStatus | None = None,
    location_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventorySerialsResponse:
    found, total = await client.inventory.serials(
        client.tenant_id,
        item_id=item_id,
        status=status,
        location_id=location_id,
        limit=limit,
        offset=offset,
    )
    return InventorySerialsResponse(
        serials=[InventorySerialModel.of(u) for u in found], total=total
    )


class InventoryMovementModel(BaseModel):
    id: UUID
    at: datetime
    kind: str
    item_id: UUID
    quantity: int
    from_location_id: UUID | None
    to_location_id: UUID | None
    lot_id: UUID | None
    serial_id: UUID | None
    order_id: UUID | None
    order_item_id: UUID | None
    count_id: UUID | None
    transfer_id: UUID | None
    reason: str
    by_user: UUID | None
    by_module: str

    @classmethod
    def of(cls, movement: Movement) -> InventoryMovementModel:
        return cls(
            id=movement.id,
            at=movement.at,
            kind=movement.kind,
            item_id=movement.item_id,
            quantity=movement.quantity,
            from_location_id=movement.from_location_id,
            to_location_id=movement.to_location_id,
            lot_id=movement.lot_id,
            serial_id=movement.serial_id,
            order_id=movement.order_id,
            order_item_id=movement.order_item_id,
            count_id=movement.count_id,
            transfer_id=movement.transfer_id,
            reason=movement.reason,
            by_user=movement.by_user,
            by_module=movement.by_module,
        )


class InventoryMovementsResponse(BaseModel):
    movements: list[InventoryMovementModel]
    """Newest first."""
    total: int


@router.get("/movements", **SEE)
async def list_inventory_movements(
    client: Client,
    item_id: UUID | None = None,
    location_id: UUID | None = None,
    order_id: UUID | None = None,
    kind: MovementKind | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventoryMovementsResponse:
    found, total = await client.inventory.movements(
        client.tenant_id,
        item_id=item_id,
        location_id=location_id,
        order_id=order_id,
        kind=kind,
        limit=limit,
        offset=offset,
    )
    return InventoryMovementsResponse(
        movements=[InventoryMovementModel.of(m) for m in found], total=total
    )


def _moved(found: list[Movement]) -> InventoryMovementsResponse:
    return InventoryMovementsResponse(
        movements=[InventoryMovementModel.of(m) for m in found], total=len(found)
    )


# ---- changes of stock --------------------------------------------------------------------


class InventoryReceiveBody(BaseModel):
    item_id: UUID
    location_id: UUID
    quantity: int = Field(ge=1, le=100000)
    lot: str = Field(default="", max_length=60)
    expires_on: date | None = None
    serials: Serials
    reason: str = Field(default="", max_length=500)


class InventoryTransferBody(BaseModel):
    item_id: UUID
    from_location_id: UUID
    to_location_id: UUID
    quantity: int = Field(ge=1, le=100000)
    lot: str = Field(default="", max_length=60)
    serials: Serials
    reason: str = Field(default="", max_length=500)


class InventoryReturnBody(BaseModel):
    item_id: UUID
    location_id: UUID
    quantity: int = Field(ge=1, le=100000)
    reason: str = Field(min_length=1, max_length=500)
    lot: str = Field(default="", max_length=60)
    serials: Serials
    order_id: UUID | None = None


class InventoryAdjustBody(BaseModel):
    item_id: UUID
    location_id: UUID
    change: int = Field(ge=-100000, le=100000)
    """Up (more found) or down (fewer)."""
    reason: str = Field(min_length=1, max_length=500)
    lot: str = Field(default="", max_length=60)


class InventoryWriteOffBody(BaseModel):
    item_id: UUID
    location_id: UUID
    quantity: int = Field(ge=1, le=100000)
    reason: str = Field(min_length=1, max_length=500)
    lot: str = Field(default="", max_length=60)
    serials: Serials


class InventoryCountLineBody(BaseModel):
    item_id: UUID
    counted: int = Field(ge=0, le=100000)
    lot: str = Field(default="", max_length=60)


class InventoryCountBody(BaseModel):
    location_id: UUID
    reason: str = Field(min_length=1, max_length=500)
    lines: list[InventoryCountLineBody] = Field(min_length=1, max_length=200)


class InventoryCountLineModel(BaseModel):
    item_id: UUID
    lot_id: UUID | None
    expected: int
    counted: int
    variance: int


class InventoryCountModel(BaseModel):
    id: UUID
    location_id: UUID
    reason: str
    lines: list[InventoryCountLineModel]
    counted_at: datetime
    counted_by: UUID | None

    @classmethod
    def of(cls, count: Count) -> InventoryCountModel:
        return cls(
            id=count.id,
            location_id=count.location_id,
            reason=count.reason,
            lines=[
                InventoryCountLineModel(
                    item_id=line.item_id,
                    lot_id=line.lot_id,
                    expected=line.expected,
                    counted=line.counted,
                    variance=line.variance,
                )
                for line in count.lines
            ],
            counted_at=count.counted_at,
            counted_by=count.counted_by,
        )


@router.post("/receive", **CHANGE)
async def receive_inventory(
    body: InventoryReceiveBody, client: Client
) -> InventoryMovementsResponse:
    found = await client.inventory.receive(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        location_id=body.location_id,
        quantity=body.quantity,
        lot=body.lot,
        expires_on=body.expires_on,
        serials=body.serials,
        reason=body.reason,
    )
    return _moved(found)


@router.post("/transfer", **CHANGE)
async def transfer_inventory(
    body: InventoryTransferBody, client: Client
) -> InventoryMovementsResponse:
    found = await client.inventory.transfer(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        from_location_id=body.from_location_id,
        to_location_id=body.to_location_id,
        quantity=body.quantity,
        lot=body.lot,
        serials=body.serials,
        reason=body.reason,
    )
    return _moved(found)


@router.post("/return", **CHANGE)
async def return_inventory(body: InventoryReturnBody, client: Client) -> InventoryMovementsResponse:
    found = await client.inventory.return_stock(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        location_id=body.location_id,
        quantity=body.quantity,
        reason=body.reason,
        lot=body.lot,
        serials=body.serials,
        order_id=body.order_id,
    )
    return _moved(found)


@router.post("/adjust", **ADJUST)
async def adjust_inventory(body: InventoryAdjustBody, client: Client) -> InventoryMovementsResponse:
    found = await client.inventory.adjust(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        location_id=body.location_id,
        change=body.change,
        reason=body.reason,
        lot=body.lot,
    )
    return _moved([found])


@router.post("/write-off", **ADJUST)
async def write_off_inventory(
    body: InventoryWriteOffBody, client: Client
) -> InventoryMovementsResponse:
    found = await client.inventory.write_off(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        location_id=body.location_id,
        quantity=body.quantity,
        reason=body.reason,
        lot=body.lot,
        serials=body.serials,
    )
    return _moved(found)


@router.post("/counts", **ADJUST)
async def count_inventory(body: InventoryCountBody, client: Client) -> InventoryCountModel:
    """A cycle count: each difference is an adjustment with the count's reason."""
    count = await client.inventory.count(
        client.tenant_id,
        _person(client),
        location_id=body.location_id,
        reason=body.reason,
        lines=[(line.item_id, line.counted, line.lot) for line in body.lines],
    )
    return InventoryCountModel.of(count)


# ---- settings ----------------------------------------------------------------------------


class InventorySettingsModel(BaseModel):
    expiry_warning_days: int = Field(ge=0, le=365)


@router.get("/settings", **SEE)
async def get_inventory_settings(client: Client) -> InventorySettingsModel:
    found = await client.inventory.settings(client.tenant_id)
    return InventorySettingsModel(expiry_warning_days=found.expiry_warning_days)


@router.put("/settings", **SETTINGS)
async def save_inventory_settings(
    body: InventorySettingsModel, client: Client
) -> InventorySettingsModel:
    saved = await client.inventory.save_settings(
        Settings(tenant_id=client.tenant_id, expiry_warning_days=body.expiry_warning_days),
        client.user_id,
    )
    return InventorySettingsModel(expiry_warning_days=saved.expiry_warning_days)

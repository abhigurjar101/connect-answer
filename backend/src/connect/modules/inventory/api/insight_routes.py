"""Inventory over HTTP: product photos, switching many items on or off, the ZIP codes each
location serves (and which location serves a ZIP), and the dashboard.

Looking needs `inventory.see`; photos, many items at once and service areas need
`inventory.settings.change`. A photo's bytes are kept by `documents` as a document of
the item; removing one switches the document off, it is never deleted. Every route names
the organization; a record of another organization is not found.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.inventory.api.dependencies import InventoryClient, get_inventory
from connect.modules.inventory.api.permissions import SEE, SETTINGS
from connect.modules.inventory.api.routes import InventoryItemModel, InventoryMovementModel
from connect.modules.inventory.domain.areas import ServiceArea
from connect.modules.inventory.domain.insight import Dashboard, Photo
from connect.modules.inventory.domain.stock import Actor, Location, MovementKind
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/inventory", tags=["inventory"])

Client = Annotated[InventoryClient, Depends(get_inventory)]


# ---- many items at once ------------------------------------------------------------------


class InventoryItemsActiveBody(BaseModel):
    item_ids: list[UUID] = Field(min_length=1, max_length=200)
    active: bool


@router.post("/items/active", **SETTINGS)
async def set_inventory_items_active(
    body: InventoryItemsActiveBody, client: Client
) -> list[InventoryItemModel]:
    """Switch many items on or off at once; each change is kept in the item's history."""
    changed = await client.inventory.set_items_active(
        client.tenant_id, body.item_ids, body.active, Actor(user_id=client.user_id)
    )
    return [InventoryItemModel.of(item) for item in changed]


# ---- photos ------------------------------------------------------------------------------


class InventoryPhotoModel(BaseModel):
    document_id: UUID
    title: str
    content_type: str
    size_bytes: int | None
    added_at: datetime
    main: bool
    """The photo shown first."""

    @classmethod
    def of(cls, photo: Photo) -> InventoryPhotoModel:
        return cls(
            document_id=photo.document_id,
            title=photo.title,
            content_type=photo.content_type,
            size_bytes=photo.size_bytes,
            added_at=photo.added_at,
            main=photo.main,
        )


class InventoryPhotosResponse(BaseModel):
    photos: list[InventoryPhotoModel]
    """The one shown first at the top, then oldest first."""


class InventoryPhotoBody(BaseModel):
    title: str = Field(default="", max_length=120)
    content_type: str = Field(max_length=40)
    """image/png or image/jpeg."""
    data: str = Field(min_length=4, max_length=12_000_000)
    """The picture, base64. At most 8 MB of picture."""


class InventoryPhotoFileResponse(BaseModel):
    content_type: str
    data: str
    """The picture, base64."""


@router.get("/items/{item_id}/photos", **SEE)
async def list_inventory_photos(item_id: UUID, client: Client) -> InventoryPhotosResponse:
    found = await client.inventory.photos(client.tenant_id, item_id)
    return InventoryPhotosResponse(photos=[InventoryPhotoModel.of(p) for p in found])


@router.post("/items/{item_id}/photos", **SETTINGS)
async def add_inventory_photo(
    item_id: UUID, body: InventoryPhotoBody, client: Client
) -> InventoryPhotoModel:
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("the picture is not base64") from error
    photo = await client.inventory.add_photo(
        client.tenant_id,
        client.user_id,
        item_id,
        data=data,
        content_type=body.content_type,
        title=body.title,
    )
    return InventoryPhotoModel.of(photo)


@router.get("/items/{item_id}/photos/{document_id}/file", **SEE)
async def get_inventory_photo_file(
    item_id: UUID, document_id: UUID, client: Client
) -> InventoryPhotoFileResponse:
    data, content_type = await client.inventory.photo_file(client.tenant_id, item_id, document_id)
    return InventoryPhotoFileResponse(
        content_type=content_type, data=base64.b64encode(data).decode("ascii")
    )


@router.post("/items/{item_id}/photos/{document_id}/main", **SETTINGS)
async def set_inventory_main_photo(
    item_id: UUID, document_id: UUID, client: Client
) -> InventoryItemModel:
    item = await client.inventory.set_main_photo(
        client.tenant_id, client.user_id, item_id, document_id
    )
    return InventoryItemModel.of(item)


@router.post("/items/{item_id}/photos/{document_id}/remove", **SETTINGS)
async def remove_inventory_photo(item_id: UUID, document_id: UUID, client: Client) -> None:
    """The photo is no longer shown; its document is switched off, never deleted."""
    await client.inventory.remove_photo(client.tenant_id, client.user_id, item_id, document_id)


# ---- service areas -----------------------------------------------------------------------


class InventoryServiceAreaModel(BaseModel):
    id: UUID
    location_id: UUID
    postal_code: str
    city: str
    """Blank: the whole ZIP."""
    daily_limit: int | None
    """How many a day the location takes there; None: no limit."""
    region: str
    """The state, or blank."""
    weekdays: list[int]
    """The days it is served, 0 for Monday to 6 for Sunday; empty: every day."""
    starts_on: date | None
    ends_on: date | None
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, area: ServiceArea) -> InventoryServiceAreaModel:
        return cls(
            id=area.id,
            location_id=area.location_id,
            postal_code=area.postal_code,
            city=area.city,
            daily_limit=area.daily_limit,
            region=area.region,
            weekdays=list(area.weekdays),
            starts_on=area.starts_on,
            ends_on=area.ends_on,
            created_at=area.created_at,
            updated_at=area.updated_at,
            created_by=area.created_by,
        )


class InventoryServiceAreasResponse(BaseModel):
    areas: list[InventoryServiceAreaModel]
    """By ZIP, then city."""


class InventoryServiceAreasBody(BaseModel):
    postal_codes: list[str] = Field(min_length=1, max_length=500)
    """Five-digit ZIP codes (a ZIP+4 is cut to five)."""
    city: str = Field(default="", max_length=60)
    daily_limit: int | None = Field(default=None, ge=1, le=10000)
    region: str = Field(default="", max_length=2)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    """0 for Monday to 6 for Sunday; empty: every day."""
    starts_on: date | None = None
    ends_on: date | None = None


class InventoryServiceAreaChangeBody(BaseModel):
    """`region`, `weekdays` and the dates, when left out, keep what the area has; the two
    dates are sent together."""

    city: str = Field(default="", max_length=60)
    daily_limit: int | None = Field(default=None, ge=1, le=10000)
    region: str | None = Field(default=None, max_length=2)
    weekdays: list[int] | None = Field(default=None, max_length=7)
    starts_on: date | None = None
    ends_on: date | None = None


class InventoryServingModel(BaseModel):
    location_id: UUID
    code: str
    name: str
    kind: str
    branch_id: UUID | None
    area: InventoryServiceAreaModel

    @classmethod
    def of(cls, area: ServiceArea, location: Location) -> InventoryServingModel:
        return cls(
            location_id=location.id,
            code=location.code,
            name=location.name,
            kind=location.kind,
            branch_id=location.branch_id,
            area=InventoryServiceAreaModel.of(area),
        )


class InventoryServingResponse(BaseModel):
    postal_code: str
    serving: list[InventoryServingModel]
    """Best first: the first serves the ZIP, the rest are fallbacks. Empty: none does."""


@router.get("/service-areas/lookup", **SEE)
async def find_inventory_serving_location(
    client: Client,
    zip: Annotated[str, Query(min_length=5, max_length=10)],
    city: Annotated[str, Query(max_length=60)] = "",
    day: date | None = None,
) -> InventoryServingResponse:
    """Which location serves this ZIP (and city); with a day, only areas served that day."""
    found = await client.inventory.serving(client.tenant_id, zip, city, day=day)
    return InventoryServingResponse(
        postal_code=zip.strip()[:5],
        serving=[InventoryServingModel.of(area, location) for area, location in found],
    )


@router.get("/locations/{location_id}/service-areas", **SEE)
async def list_inventory_service_areas(
    location_id: UUID, client: Client
) -> InventoryServiceAreasResponse:
    found = await client.inventory.service_areas(client.tenant_id, location_id)
    return InventoryServiceAreasResponse(areas=[InventoryServiceAreaModel.of(a) for a in found])


@router.post("/locations/{location_id}/service-areas", **SETTINGS)
async def add_inventory_service_areas(
    location_id: UUID, body: InventoryServiceAreasBody, client: Client
) -> InventoryServiceAreasResponse:
    """Add ZIP codes the location serves; one it serves already is left as it is."""
    added = await client.inventory.add_service_areas(
        client.tenant_id,
        client.user_id,
        location_id,
        postal_codes=body.postal_codes,
        city=body.city,
        daily_limit=body.daily_limit,
        region=body.region,
        weekdays=body.weekdays,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    return InventoryServiceAreasResponse(areas=[InventoryServiceAreaModel.of(a) for a in added])


@router.put("/service-areas/{area_id}", **SETTINGS)
async def change_inventory_service_area(
    area_id: UUID, body: InventoryServiceAreaChangeBody, client: Client
) -> InventoryServiceAreaModel:
    dates_sent = {"starts_on", "ends_on"} & body.model_fields_set
    area = await client.inventory.change_service_area(
        client.tenant_id,
        client.user_id,
        area_id,
        city=body.city,
        daily_limit=body.daily_limit,
        region=body.region,
        weekdays=body.weekdays,
        window=(body.starts_on, body.ends_on) if dates_sent else None,
    )
    return InventoryServiceAreaModel.of(area)


@router.delete("/service-areas/{area_id}", **SETTINGS)
async def remove_inventory_service_area(area_id: UUID, client: Client) -> None:
    """The location no longer serves that ZIP; kept in the location's history."""
    await client.inventory.remove_service_area(client.tenant_id, client.user_id, area_id)


# ---- the dashboard -----------------------------------------------------------------------


class InventoryPurchasingCountsModel(BaseModel):
    active_vendors: int
    open_orders: int
    """Purchase orders approved, sent or partly received."""
    open_purchases: int
    """Direct purchases not yet received."""


class InventoryLocationStockModel(BaseModel):
    location_id: UUID
    code: str
    name: str
    on_hand: int
    allocated: int


class InventoryItemActivityModel(BaseModel):
    item_id: UUID
    code: str
    name: str
    units: int
    movements: int


class InventorySerialCountModel(BaseModel):
    status: str
    count: int


class InventoryDashboardResponse(BaseModel):
    purchasing: InventoryPurchasingCountsModel | None
    transfers_requested: int
    transfers_shipped: int
    low_stock: int
    """Active items at or below their reorder point."""
    below_par: int
    """Par levels below their least, counting what is on its way."""
    serials: list[InventorySerialCountModel]
    by_location: list[InventoryLocationStockModel]
    """Most on hand first."""
    top_items: list[InventoryItemActivityModel]
    """Most units moved in the last `days` first."""
    recent: list[InventoryMovementModel]
    """The latest ten movements."""
    days: int

    @classmethod
    def of(cls, board: Dashboard) -> InventoryDashboardResponse:
        buying = board.purchasing
        return cls(
            purchasing=InventoryPurchasingCountsModel(
                active_vendors=buying.active_vendors,
                open_orders=buying.open_orders,
                open_purchases=buying.open_purchases,
            )
            if buying is not None
            else None,
            transfers_requested=board.transfers_requested,
            transfers_shipped=board.transfers_shipped,
            low_stock=board.low_stock,
            below_par=board.below_par,
            serials=[
                InventorySerialCountModel(status=status, count=count)
                for status, count in sorted(board.serials.items())
            ],
            by_location=[
                InventoryLocationStockModel(
                    location_id=row.location_id,
                    code=row.code,
                    name=row.name,
                    on_hand=row.on_hand,
                    allocated=row.allocated,
                )
                for row in board.by_location
            ],
            top_items=[
                InventoryItemActivityModel(
                    item_id=row.item_id,
                    code=row.code,
                    name=row.name,
                    units=row.units,
                    movements=row.movements,
                )
                for row in board.top_items
            ],
            recent=[InventoryMovementModel.of(m) for m in board.recent],
            days=board.days,
        )


@router.get("/dashboard", **SEE)
async def get_inventory_dashboard(client: Client) -> InventoryDashboardResponse:
    return InventoryDashboardResponse.of(await client.inventory.dashboard(client.tenant_id))


class InventoryTopItemsResponse(BaseModel):
    items: list[InventoryItemActivityModel]
    """Most units first."""


_TOP_KINDS: dict[str, tuple[MovementKind, ...]] = {
    "delivered": ("consume",),
    "committed": ("allocate",),
    "received": ("receive", "transfer_in"),
    "moved": ("transfer", "transfer_out", "consume", "return", "adjust", "write_off"),
}


@router.get("/top-items", **SEE)
async def list_inventory_top_items(
    client: Client,
    start: date,
    end: date,
    measure: Annotated[str, Query(pattern="^(delivered|committed|received|moved)$")] = "moved",
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> InventoryTopItemsResponse:
    """The items that moved most from `start` to `end` (whole days): `delivered` to
    patients (on rent), `committed` to orders, `received` into stock, or any `moved`."""
    found = await client.inventory.top_items(
        client.tenant_id, _TOP_KINDS[measure], start, end, limit
    )
    return InventoryTopItemsResponse(
        items=[
            InventoryItemActivityModel(
                item_id=row.item_id,
                code=row.code,
                name=row.name,
                units=row.units,
                movements=row.movements,
            )
            for row in found
        ]
    )

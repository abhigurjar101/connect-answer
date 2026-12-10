"""Inventory over HTTP, the purchasing side: an item's figures (on order, on rent, in
transit), the change history of items and locations, par levels and restock suggestions,
and two-step transfers.

Looking needs `inventory.see`; requesting, shipping, receiving and cancelling a transfer
need `inventory.change`; par levels need `inventory.settings.change`. A restock suggestion
is only words: a person turns it into a transfer here or a purchase order in payables.
Every route names the organization; a record of another organization is not found.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.inventory.api.dependencies import InventoryClient, get_inventory
from connect.modules.inventory.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.inventory.api.routes import InventoryItemModel
from connect.modules.inventory.application.service import ArrivalDraft, TransferLineDraft
from connect.modules.inventory.domain.stock import Actor
from connect.modules.inventory.domain.transfers import (
    Change,
    Figures,
    ParLevel,
    Suggestion,
    Transfer,
    TransferStatus,
)

router = APIRouter(prefix="/tenants/{tenant_id}/inventory", tags=["inventory"])

Client = Annotated[InventoryClient, Depends(get_inventory)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


def _person(client: InventoryClient) -> Actor:
    return Actor(user_id=client.user_id)


# ---- figures -----------------------------------------------------------------------------


class InventoryFiguresModel(BaseModel):
    item: InventoryItemModel
    on_hand: int
    held_for_orders: int
    held_for_transfers: int
    in_transit: int
    available: int
    on_order: int
    """Ordered from vendors and not yet received."""
    on_rent: int
    """Delivered on a rental still running."""

    @classmethod
    def of(cls, figures: Figures) -> InventoryFiguresModel:
        return cls(
            item=InventoryItemModel.of(figures.item),
            on_hand=figures.on_hand,
            held_for_orders=figures.held_for_orders,
            held_for_transfers=figures.held_for_transfers,
            in_transit=figures.in_transit,
            available=figures.available,
            on_order=figures.on_order,
            on_rent=figures.on_rent,
        )


class InventoryFiguresResponse(BaseModel):
    figures: list[InventoryFiguresModel]
    """By item code."""
    total: int


@router.get("/figures", **SEE)
async def list_inventory_figures(
    client: Client,
    search: Annotated[str, Query(max_length=60)] = "",
    include_inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventoryFiguresResponse:
    """Each item's on hand, held, in transit, available, on order and on rent."""
    found, total = await client.inventory.figures(
        client.tenant_id,
        search=search,
        active_only=not include_inactive,
        limit=limit,
        offset=offset,
    )
    return InventoryFiguresResponse(
        figures=[InventoryFiguresModel.of(f) for f in found], total=total
    )


@router.get("/items/{item_id}/figures", **SEE)
async def get_inventory_item_figures(item_id: UUID, client: Client) -> InventoryFiguresModel:
    return InventoryFiguresModel.of(await client.inventory.item_figures(client.tenant_id, item_id))


# ---- change history ----------------------------------------------------------------------


class InventoryFieldChangeModel(BaseModel):
    field: str
    before: str
    after: str


class InventoryChangeModel(BaseModel):
    id: UUID
    record_kind: str
    at: datetime
    action: str
    """added, changed or removed."""
    fields: list[InventoryFieldChangeModel]
    by_user: UUID | None
    by_module: str

    @classmethod
    def of(cls, change: Change) -> InventoryChangeModel:
        return cls(
            id=change.id,
            record_kind=change.record_kind,
            at=change.at,
            action=change.action,
            fields=[
                InventoryFieldChangeModel(field=name, before=pair[0], after=pair[1])
                for name, pair in change.fields.items()
            ],
            by_user=change.by_user,
            by_module=change.by_module,
        )


class InventoryChangesResponse(BaseModel):
    changes: list[InventoryChangeModel]
    """Newest first."""
    total: int


@router.get("/items/{item_id}/history", **SEE)
async def list_inventory_item_history(
    item_id: UUID, client: Client, limit: Limit = 50, offset: Offset = 0
) -> InventoryChangesResponse:
    """Every change of the item's own fields and of its par levels."""
    found, total = await client.inventory.changes(
        client.tenant_id, "item", item_id, limit=limit, offset=offset
    )
    return InventoryChangesResponse(
        changes=[InventoryChangeModel.of(c) for c in found], total=total
    )


@router.get("/locations/{location_id}/history", **SEE)
async def list_inventory_location_history(
    location_id: UUID, client: Client, limit: Limit = 50, offset: Offset = 0
) -> InventoryChangesResponse:
    found, total = await client.inventory.changes(
        client.tenant_id, "location", location_id, limit=limit, offset=offset
    )
    return InventoryChangesResponse(
        changes=[InventoryChangeModel.of(c) for c in found], total=total
    )


# ---- par levels and restock --------------------------------------------------------------


class InventoryParLevelModel(BaseModel):
    id: UUID
    item_id: UUID
    location_id: UUID
    minimum: int
    maximum: int
    alerted_at: datetime | None
    updated_at: datetime

    @classmethod
    def of(cls, par: ParLevel) -> InventoryParLevelModel:
        return cls(
            id=par.id,
            item_id=par.item_id,
            location_id=par.location_id,
            minimum=par.minimum,
            maximum=par.maximum,
            alerted_at=par.alerted_at,
            updated_at=par.updated_at,
        )


class InventoryParLevelsResponse(BaseModel):
    par_levels: list[InventoryParLevelModel]
    """By item code, then location code."""


class InventoryParLevelBody(BaseModel):
    item_id: UUID
    location_id: UUID
    minimum: int = Field(ge=0, le=100000)
    maximum: int = Field(ge=1, le=100000)


@router.get("/par-levels", **SEE)
async def list_inventory_par_levels(
    client: Client, item_id: UUID | None = None, location_id: UUID | None = None
) -> InventoryParLevelsResponse:
    found = await client.inventory.par_levels(
        client.tenant_id, item_id=item_id, location_id=location_id
    )
    return InventoryParLevelsResponse(par_levels=[InventoryParLevelModel.of(p) for p in found])


@router.put("/par-levels", **SETTINGS)
async def set_inventory_par_level(
    body: InventoryParLevelBody, client: Client
) -> InventoryParLevelModel:
    """Made, or changed when the item already has one at the location."""
    par = await client.inventory.set_par(
        client.tenant_id,
        _person(client),
        item_id=body.item_id,
        location_id=body.location_id,
        minimum=body.minimum,
        maximum=body.maximum,
    )
    return InventoryParLevelModel.of(par)


@router.delete("/par-levels/{par_id}", status_code=204, **SETTINGS)
async def remove_inventory_par_level(par_id: UUID, client: Client) -> None:
    await client.inventory.remove_par(client.tenant_id, _person(client), par_id)


class InventorySourceModel(BaseModel):
    location_id: UUID
    spare: int
    """Available there above its own least."""


class InventorySuggestionModel(BaseModel):
    par: InventoryParLevelModel
    item: InventoryItemModel
    available: int
    inbound: int
    """On transfers to the location, requested or shipped."""
    quantity: int
    """How many would bring it to its most."""
    sources: list[InventorySourceModel]

    @classmethod
    def of(cls, found: Suggestion) -> InventorySuggestionModel:
        return cls(
            par=InventoryParLevelModel.of(found.par),
            item=InventoryItemModel.of(found.item),
            available=found.available,
            inbound=found.inbound,
            quantity=found.quantity,
            sources=[
                InventorySourceModel(location_id=s.location_id, spare=s.spare)
                for s in found.sources
            ],
        )


class InventoryRestockResponse(BaseModel):
    suggestions: list[InventorySuggestionModel]


@router.get("/restock", **SEE)
async def list_inventory_restock(
    client: Client, location_id: UUID | None = None
) -> InventoryRestockResponse:
    """Par levels below their least. Nothing is ordered or moved: a person decides."""
    found = await client.inventory.restock(client.tenant_id, location_id=location_id)
    return InventoryRestockResponse(suggestions=[InventorySuggestionModel.of(s) for s in found])


# ---- transfers ---------------------------------------------------------------------------


class InventoryTransferLineModel(BaseModel):
    id: UUID
    line_no: int
    item_id: UUID
    lot_id: UUID | None
    quantity: int
    serials: list[str]
    received: int


class InventoryTransferModel(BaseModel):
    id: UUID
    number: str
    from_location_id: UUID
    to_location_id: UUID
    status: str
    """requested, shipped, received or cancelled."""
    lines: list[InventoryTransferLineModel]
    note: str
    tracking: str
    reason: str
    requested_by: UUID | None
    shipped_at: datetime | None
    shipped_by: UUID | None
    received_at: datetime | None
    received_by: UUID | None
    cancelled_at: datetime | None
    cancelled_by: UUID | None
    by_module: str
    kind: str
    """The transfer type, a code of the client's `transfer_type` list; blank: none."""
    assigned_to: UUID | None
    """The scheduling resource (a driver or vehicle) that is to carry it."""
    route_on: date | None
    """The day it is to be carried."""
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, transfer: Transfer) -> InventoryTransferModel:
        return cls(
            id=transfer.id,
            number=transfer.number,
            from_location_id=transfer.from_location_id,
            to_location_id=transfer.to_location_id,
            status=transfer.status,
            lines=[
                InventoryTransferLineModel(
                    id=line.id,
                    line_no=line.line_no,
                    item_id=line.item_id,
                    lot_id=line.lot_id,
                    quantity=line.quantity,
                    serials=list(line.serials),
                    received=line.received,
                )
                for line in transfer.lines
            ],
            note=transfer.note,
            tracking=transfer.tracking,
            reason=transfer.reason,
            requested_by=transfer.requested_by,
            shipped_at=transfer.shipped_at,
            shipped_by=transfer.shipped_by,
            received_at=transfer.received_at,
            received_by=transfer.received_by,
            cancelled_at=transfer.cancelled_at,
            cancelled_by=transfer.cancelled_by,
            by_module=transfer.by_module,
            kind=transfer.kind,
            assigned_to=transfer.assigned_to,
            route_on=transfer.route_on,
            created_at=transfer.created_at,
            updated_at=transfer.updated_at,
        )


class InventoryTransfersResponse(BaseModel):
    transfers: list[InventoryTransferModel]
    """Newest first."""
    total: int


class InventoryTransferLineBody(BaseModel):
    item_id: UUID
    quantity: int = Field(ge=1, le=100000)
    lot: str = Field(default="", max_length=60)
    serials: list[str] = Field(default_factory=list[str], max_length=500)


class InventoryTransferRequestBody(BaseModel):
    from_location_id: UUID
    to_location_id: UUID
    lines: list[InventoryTransferLineBody] = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=500)
    kind: str = Field(default="", max_length=40)
    """A code of the client's `transfer_type` list."""
    assigned_to: UUID | None = None
    """The scheduling resource to carry it."""
    route_on: date | None = None


class InventoryTransferShipBody(BaseModel):
    tracking: str = Field(default="", max_length=120)


class InventoryArrivalBody(BaseModel):
    line_id: UUID
    quantity: int = Field(ge=0, le=100000)
    serials: list[str] = Field(default_factory=list[str], max_length=500)


class InventoryTransferReceiveBody(BaseModel):
    arrived: list[InventoryArrivalBody] = Field(default_factory=list[InventoryArrivalBody])
    """Empty: everything arrived."""
    reason: str = Field(default="", max_length=500)
    """Why some did not arrive; needed then."""


class InventoryTransferCancelBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.get("/transfers", **SEE)
async def list_inventory_transfers(
    client: Client,
    status: Annotated[list[TransferStatus] | None, Query()] = None,
    location_id: UUID | None = None,
    item_id: UUID | None = None,
    search: Annotated[str, Query(max_length=40)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> InventoryTransfersResponse:
    found, total = await client.inventory.transfers(
        client.tenant_id,
        statuses=status or (),
        location_id=location_id,
        item_id=item_id,
        search=search,
        limit=limit,
        offset=offset,
    )
    return InventoryTransfersResponse(
        transfers=[InventoryTransferModel.of(t) for t in found], total=total
    )


@router.get("/transfers/{transfer_id}", **SEE)
async def get_inventory_transfer(transfer_id: UUID, client: Client) -> InventoryTransferModel:
    return InventoryTransferModel.of(
        await client.inventory.transfer_record(client.tenant_id, transfer_id)
    )


@router.post("/transfers", **CHANGE)
async def request_inventory_transfer(
    body: InventoryTransferRequestBody, client: Client
) -> InventoryTransferModel:
    """What is asked for is held at the source until it is shipped or cancelled."""
    transfer = await client.inventory.request_transfer(
        client.tenant_id,
        _person(client),
        from_location_id=body.from_location_id,
        to_location_id=body.to_location_id,
        lines=[
            TransferLineDraft(
                item_id=line.item_id,
                quantity=line.quantity,
                lot=line.lot,
                serials=tuple(line.serials),
            )
            for line in body.lines
        ],
        note=body.note,
        kind=body.kind,
        assigned_to=body.assigned_to,
        route_on=body.route_on,
    )
    return InventoryTransferModel.of(transfer)


@router.post("/transfers/{transfer_id}/ship", **CHANGE)
async def ship_inventory_transfer(
    transfer_id: UUID, body: InventoryTransferShipBody, client: Client
) -> InventoryTransferModel:
    transfer = await client.inventory.ship_transfer(
        client.tenant_id, _person(client), transfer_id, tracking=body.tracking
    )
    return InventoryTransferModel.of(transfer)


@router.post("/transfers/{transfer_id}/receive", **CHANGE)
async def receive_inventory_transfer(
    transfer_id: UUID, body: InventoryTransferReceiveBody, client: Client
) -> InventoryTransferModel:
    """What did not arrive is written off with the reason."""
    transfer = await client.inventory.receive_transfer(
        client.tenant_id,
        _person(client),
        transfer_id,
        arrived=[
            ArrivalDraft(line_id=a.line_id, quantity=a.quantity, serials=tuple(a.serials))
            for a in body.arrived
        ],
        reason=body.reason,
    )
    return InventoryTransferModel.of(transfer)


@router.post("/transfers/{transfer_id}/cancel", **CHANGE)
async def cancel_inventory_transfer(
    transfer_id: UUID, body: InventoryTransferCancelBody, client: Client
) -> InventoryTransferModel:
    transfer = await client.inventory.cancel_transfer(
        client.tenant_id, _person(client), transfer_id, reason=body.reason
    )
    return InventoryTransferModel.of(transfer)

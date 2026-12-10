"""Fulfilment over HTTP: serial and lot scans on an order's delivery, the units dispensed,
per-item scan settings, device lookups and candidate masks.

Scans: looking needs `orders.see`, scanning `orders.change`. Candidate masks read the
order's medical notes, so they need `orders.medical.see` and picking one
`orders.medical.change`. Per-item scan settings are inventory settings
(`inventory.see`, `inventory.settings.change`). Every route names the organization in the
path; an order of another organization is answered as not found. Nothing is deleted: a
scan kept by mistake is removed with a reason.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.fulfilment_dependencies import FulfilmentClient, get_fulfilment
from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.application.fulfilment import MaskView
from connect.modules.orders.domain.masks import Candidate, Evidence, FittingRule, MaskSelection
from connect.modules.orders.domain.scanning import (
    WARNING_TEXT,
    DeliveryScan,
    DeviceRecord,
    DispensedUnit,
    ItemScanSettings,
    ScanCheck,
    ScanWarning,
)
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import INVENTORY_SEE, INVENTORY_SETTINGS_CHANGE, Level

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["orders"])

Client = Annotated[FulfilmentClient, Depends(get_fulfilment)]
ITEMS_SEE = needs(INVENTORY_SEE, Level.READ)
ITEMS_SETTINGS = needs(INVENTORY_SETTINGS_CHANGE, Level.WRITE)


class FulfilmentDeviceModel(BaseModel):
    device_identifier: str
    brand: str
    company: str
    model: str
    catalog_number: str
    description: str

    @classmethod
    def of(cls, device: DeviceRecord) -> FulfilmentDeviceModel:
        return cls(
            device_identifier=device.device_identifier,
            brand=device.brand,
            company=device.company,
            model=device.model,
            catalog_number=device.catalog_number,
            description=device.description,
        )


class FulfilmentWarningModel(BaseModel):
    code: str
    text: str


def _warnings(codes: tuple[ScanWarning, ...]) -> list[FulfilmentWarningModel]:
    return [FulfilmentWarningModel(code=c, text=WARNING_TEXT[c]) for c in codes]


class OrderScanModel(BaseModel):
    id: UUID
    order_id: UUID
    order_item_id: UUID | None
    inventory_item_id: UUID | None
    raw: str
    kind: str
    device_identifier: str
    serial: str
    lot: str
    expires_on: date | None
    made_on: date | None
    device: FulfilmentDeviceModel | None
    warnings: list[FulfilmentWarningModel]
    """Warnings a person saw and kept the scan anyway."""
    status: str
    source: str
    scanned_at: datetime
    scanned_by: UUID | None
    removed_at: datetime | None
    removed_by: UUID | None
    remove_reason: str

    @classmethod
    def of(cls, scan: DeliveryScan) -> OrderScanModel:
        return cls(
            id=scan.id,
            order_id=scan.order_id,
            order_item_id=scan.order_item_id,
            inventory_item_id=scan.inventory_item_id,
            raw=scan.raw,
            kind=scan.kind,
            device_identifier=scan.device_identifier,
            serial=scan.serial,
            lot=scan.lot,
            expires_on=scan.expires_on,
            made_on=scan.made_on,
            device=FulfilmentDeviceModel.of(scan.device) if scan.device else None,
            warnings=_warnings(scan.warnings),
            status=scan.status,
            source=scan.source,
            scanned_at=scan.scanned_at,
            scanned_by=scan.scanned_by,
            removed_at=scan.removed_at,
            removed_by=scan.removed_by,
            remove_reason=scan.remove_reason,
        )


class OrderScanCheckModel(BaseModel):
    kind: str
    device_identifier: str
    serial: str
    lot: str
    expires_on: date | None
    made_on: date | None
    order_item_id: UUID | None
    inventory_item_id: UUID | None
    matched_by: str
    device: FulfilmentDeviceModel | None
    warnings: list[FulfilmentWarningModel]
    candidates: list[UUID]
    """Order items it could be for, when more than one."""

    @classmethod
    def of(cls, check: ScanCheck) -> OrderScanCheckModel:
        reading = check.reading
        return cls(
            kind=reading.kind,
            device_identifier=reading.device_identifier,
            serial=reading.serial,
            lot=reading.lot,
            expires_on=reading.expires_on,
            made_on=reading.made_on,
            order_item_id=check.order_item_id,
            inventory_item_id=check.inventory_item_id,
            matched_by=check.matched_by,
            device=FulfilmentDeviceModel.of(check.device) if check.device else None,
            warnings=_warnings(check.warnings),
            candidates=list(check.candidates),
        )


class OrderScanBody(BaseModel):
    raw: str = Field(min_length=1, max_length=400)
    """What the scanner typed or the camera read."""
    order_item_id: UUID | None = None
    """The order item a person chose; None: matched from the barcode."""


class OrderScanKeepBody(OrderScanBody):
    accept_warnings: bool = False
    """Keep it despite its warnings (a person read them)."""
    source: Literal["web", "mobile"] = "web"


class OrderScanKeptResponse(BaseModel):
    check: OrderScanCheckModel
    scan: OrderScanModel | None
    """None: it had warnings and was not kept."""


class OrderScansResponse(BaseModel):
    scans: list[OrderScanModel]
    waiting: list[str]
    """Order items still waiting for a required scan before delivery."""


class OrderScanRemoveBody(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class OrderDispensedUnitModel(BaseModel):
    order_item_id: UUID | None
    code: str
    inventory_item_id: UUID | None
    serial: str
    lot: str
    device_identifier: str
    expires_on: date | None
    source: str
    recorded_at: datetime | None

    @classmethod
    def of(cls, unit: DispensedUnit) -> OrderDispensedUnitModel:
        return cls(
            order_item_id=unit.order_item_id,
            code=unit.code,
            inventory_item_id=unit.inventory_item_id,
            serial=unit.serial,
            lot=unit.lot,
            device_identifier=unit.device_identifier,
            expires_on=unit.expires_on,
            source=unit.source,
            recorded_at=unit.recorded_at,
        )


class OrderDispensedResponse(BaseModel):
    units: list[OrderDispensedUnitModel]


class FulfilmentItemModel(BaseModel):
    item_id: UUID
    serial_required: bool
    lot_required: bool
    device_identifiers: list[str]
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, settings: ItemScanSettings) -> FulfilmentItemModel:
        return cls(
            item_id=settings.item_id,
            serial_required=settings.serial_required,
            lot_required=settings.lot_required,
            device_identifiers=list(settings.device_identifiers),
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )


class FulfilmentItemsResponse(BaseModel):
    items: list[FulfilmentItemModel]
    """Only stock items with settings saved; any other item asks nothing."""


class FulfilmentItemBody(BaseModel):
    serial_required: bool = False
    lot_required: bool = False
    device_identifiers: list[str] = Field(default_factory=list, max_length=10)


class FulfilmentDeviceResponse(BaseModel):
    device: FulfilmentDeviceModel | None
    """None: no published AccessGUDID release, or no such device in it."""


class MaskEvidenceModel(BaseModel):
    source: str
    label: str
    record_id: UUID | None
    pages: list[int]

    @classmethod
    def of(cls, evidence: Evidence) -> MaskEvidenceModel:
        return cls(
            source=evidence.source,
            label=evidence.label,
            record_id=evidence.record_id,
            pages=list(evidence.pages),
        )


class MaskReasonModel(BaseModel):
    rule: str
    text: str
    evidence: list[MaskEvidenceModel]


class MaskCandidateModel(BaseModel):
    style: str
    code: str
    label: str
    score: int
    size: str
    reasons: list[MaskReasonModel]
    stock_item_ids: list[UUID]
    review_status: str

    @classmethod
    def of(cls, found: Candidate) -> MaskCandidateModel:
        return cls(
            style=found.style,
            code=found.code,
            label=found.label,
            score=found.score,
            size=found.size,
            reasons=[
                MaskReasonModel(
                    rule=r.rule, text=r.text, evidence=[MaskEvidenceModel.of(e) for e in r.evidence]
                )
                for r in found.reasons
            ],
            stock_item_ids=list(found.stock_item_ids),
            review_status=found.review_status,
        )


class MaskSelectionModel(BaseModel):
    style: str
    code: str
    size: str
    inventory_item_id: UUID | None
    note: str
    rank: int
    rules_version: str
    selected_at: datetime
    selected_by: UUID | None

    @classmethod
    def of(cls, selection: MaskSelection) -> MaskSelectionModel:
        return cls(
            style=selection.style,
            code=selection.code,
            size=selection.size,
            inventory_item_id=selection.inventory_item_id,
            note=selection.note,
            rank=selection.rank,
            rules_version=selection.rules_version,
            selected_at=selection.selected_at,
            selected_by=selection.selected_by,
        )


class MaskRuleModel(BaseModel):
    id: str
    text: str
    points: int
    status: str

    @classmethod
    def of(cls, rule: FittingRule) -> MaskRuleModel:
        return cls(id=rule.id, text=rule.text, points=rule.points, status=rule.status)


class OrderMasksResponse(BaseModel):
    applies: bool
    """False: not a CPAP or BiPAP order, so no candidates."""
    prescribed: list[str]
    candidates: list[MaskCandidateModel]
    selection: MaskSelectionModel | None
    dispensed: list[OrderDispensedUnitModel]
    rules: list[MaskRuleModel]
    rules_version: str

    @classmethod
    def of(cls, view: MaskView) -> OrderMasksResponse:
        return cls(
            applies=view.applies,
            prescribed=list(view.prescribed),
            candidates=[MaskCandidateModel.of(c) for c in view.candidates],
            selection=MaskSelectionModel.of(view.selection) if view.selection else None,
            dispensed=[OrderDispensedUnitModel.of(u) for u in view.dispensed],
            rules=[MaskRuleModel.of(r) for r in view.rules],
            rules_version=view.rules_version,
        )


class MaskSelectBody(BaseModel):
    style: Literal["nasal", "nasal_pillows", "full_face", "chin_strap"]
    size: str = Field(default="", max_length=20)
    inventory_item_id: UUID | None = None
    note: str = Field(default="", max_length=300)


# ---- scans ---------------------------------------------------------------------------------


@router.get("/orders/{order_id}/scans", **SEE)
async def list_order_scans(order_id: UUID, client: Client) -> OrderScansResponse:
    found = await client.service.scans(client.tenant_id, order_id)
    waiting = await client.service.waiting(client.tenant_id, order_id)
    return OrderScansResponse(scans=[OrderScanModel.of(s) for s in found], waiting=waiting)


@router.post("/orders/{order_id}/scans/check", **CHANGE)
async def check_order_scan(
    order_id: UUID, body: OrderScanBody, client: Client
) -> OrderScanCheckModel:
    """What a scan matches on the order and its warnings. Nothing is kept."""
    found = await client.service.check(
        client.tenant_id, order_id, body.raw, order_item_id=body.order_item_id
    )
    return OrderScanCheckModel.of(found)


@router.post("/orders/{order_id}/scans", **CHANGE)
async def keep_order_scan(
    order_id: UUID, body: OrderScanKeepBody, client: Client
) -> OrderScanKeptResponse:
    """Keep a scan on the order's delivery. With warnings it is kept only when
    `accept_warnings` says a person read them."""
    checked, kept = await client.service.keep(
        client.tenant_id,
        order_id,
        body.raw,
        by=client.user_id,
        source=body.source,
        order_item_id=body.order_item_id,
        accept_warnings=body.accept_warnings,
    )
    return OrderScanKeptResponse(
        check=OrderScanCheckModel.of(checked), scan=OrderScanModel.of(kept) if kept else None
    )


@router.post("/orders/{order_id}/scans/{scan_id}/remove", **CHANGE)
async def remove_order_scan(
    order_id: UUID, scan_id: UUID, body: OrderScanRemoveBody, client: Client
) -> OrderScanModel:
    removed = await client.service.remove(
        client.tenant_id, order_id, scan_id, by=client.user_id, reason=body.reason
    )
    return OrderScanModel.of(removed)


@router.get("/orders/{order_id}/dispensed", **SEE)
async def list_order_dispensed(order_id: UUID, client: Client) -> OrderDispensedResponse:
    """Units with a serial or lot that go out on the order: the delivery record's serials,
    and what billing narratives read."""
    found = await client.service.dispensed(client.tenant_id, order_id)
    return OrderDispensedResponse(units=[OrderDispensedUnitModel.of(u) for u in found])


# ---- per-item settings and devices ---------------------------------------------------------


@router.get("/fulfilment/items", **ITEMS_SEE)
async def list_fulfilment_items(client: Client) -> FulfilmentItemsResponse:
    found = await client.service.item_settings(client.tenant_id)
    return FulfilmentItemsResponse(items=[FulfilmentItemModel.of(s) for s in found])


@router.put("/fulfilment/items/{item_id}", **ITEMS_SETTINGS)
async def save_fulfilment_item(
    item_id: UUID, body: FulfilmentItemBody, client: Client
) -> FulfilmentItemModel:
    """Switch "serial required" or "lot required" on or off for a stock item, and name the
    device identifiers its barcodes carry."""
    kept = await client.service.save_item_settings(
        client.tenant_id,
        item_id,
        by=client.user_id,
        serial_required=body.serial_required,
        lot_required=body.lot_required,
        device_identifiers=body.device_identifiers,
    )
    return FulfilmentItemModel.of(kept)


@router.get("/fulfilment/devices/{device_identifier}", **ITEMS_SEE)
async def get_fulfilment_device(device_identifier: str, client: Client) -> FulfilmentDeviceResponse:
    """A device identifier in the published AccessGUDID release."""
    found = await client.service.device(device_identifier.strip()[:60])
    return FulfilmentDeviceResponse(device=FulfilmentDeviceModel.of(found) if found else None)


# ---- candidate masks -----------------------------------------------------------------------


@router.get("/orders/{order_id}/masks", **MEDICAL_SEE)
async def get_order_masks(order_id: UUID, client: Client) -> OrderMasksResponse:
    """Prescribed, candidate (suggestions with reasons, from starter fitting rules that
    need the organization's review), selected and dispensed masks."""
    return OrderMasksResponse.of(await client.service.masks(client.tenant_id, order_id))


@router.put("/orders/{order_id}/masks/selection", **MEDICAL_CHANGE)
async def select_order_mask(
    order_id: UUID, body: MaskSelectBody, client: Client
) -> MaskSelectionModel:
    """A person picks the mask. The order's items are not changed."""
    kept = await client.service.select(
        client.tenant_id,
        order_id,
        by=client.user_id,
        style=body.style,
        size=body.size,
        inventory_item_id=body.inventory_item_id,
        note=body.note,
    )
    return MaskSelectionModel.of(kept)

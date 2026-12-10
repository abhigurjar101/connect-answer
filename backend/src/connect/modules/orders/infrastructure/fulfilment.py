"""Fulfilment in the tenant's database (t_0098): `orders_delivery_scans` (each scan kept
on an order's delivery, removed but never deleted), `orders_fulfilment_items` (what the
organization asks of a stock item at fulfilment) and `orders_mask_selections` (the mask a
person picked for an order, one row per order)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Integer, Text, Uuid, exists, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.domain.masks import MaskSelection, style_of
from connect.modules.orders.domain.scanning import (
    WARNING_TEXT,
    DeliveryScan,
    DeviceRecord,
    ItemScanSettings,
    ScanKind,
    ScanWarning,
    source_of,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DeliveryScanRow(Base):
    __tablename__ = "orders_delivery_scans"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    inventory_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    raw: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    device_identifier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    serial: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    made_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    device: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    scanned_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    scanned_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    removed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    remove_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class FulfilmentItemRow(Base):
    __tablename__ = "orders_fulfilment_items"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    item_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    serial_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lot_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    device_identifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MaskSelectionRow(Base):
    __tablename__ = "orders_mask_selections"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    style: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[str] = mapped_column(Text, nullable=False, default="")
    inventory_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rules_version: Mapped[str] = mapped_column(Text, nullable=False)
    selected_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    selected_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _kind(value: str) -> ScanKind:
    return "gs1" if value == "gs1" else "hibcc" if value == "hibcc" else "plain"


def _warnings(values: Sequence[str]) -> tuple[ScanWarning, ...]:
    return tuple(cast(ScanWarning, v) for v in values if v in WARNING_TEXT)


def _device(raw: dict[str, Any] | None) -> DeviceRecord | None:
    if not raw:
        return None
    return DeviceRecord(
        device_identifier=str(raw.get("device_identifier", "")),
        brand=str(raw.get("brand", "")),
        company=str(raw.get("company", "")),
        model=str(raw.get("model", "")),
        catalog_number=str(raw.get("catalog_number", "")),
        description=str(raw.get("description", "")),
    )


def _device_json(device: DeviceRecord | None) -> dict[str, Any] | None:
    if device is None:
        return None
    return {
        "device_identifier": device.device_identifier,
        "brand": device.brand,
        "company": device.company,
        "model": device.model,
        "catalog_number": device.catalog_number,
        "description": device.description[:500],
    }


def _scan(row: DeliveryScanRow) -> DeliveryScan:
    return DeliveryScan(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        raw=row.raw,
        kind=_kind(row.kind),
        status="removed" if row.status == "removed" else "kept",
        source=source_of(row.source),
        scanned_at=row.scanned_at,
        scanned_by=row.scanned_by,
        order_item_id=row.order_item_id,
        inventory_item_id=row.inventory_item_id,
        device_identifier=row.device_identifier,
        serial=row.serial,
        lot=row.lot,
        expires_on=row.expires_on,
        made_on=row.made_on,
        device=_device(row.device),
        warnings=_warnings(row.warnings or []),
        removed_at=row.removed_at,
        removed_by=row.removed_by,
        remove_reason=row.remove_reason,
    )


def _values(scan: DeliveryScan) -> dict[str, Any]:
    return {
        "id": scan.id,
        "tenant_id": scan.tenant_id,
        "order_id": scan.order_id,
        "order_item_id": scan.order_item_id,
        "inventory_item_id": scan.inventory_item_id,
        "raw": scan.raw,
        "kind": scan.kind,
        "device_identifier": scan.device_identifier,
        "serial": scan.serial,
        "lot": scan.lot,
        "expires_on": scan.expires_on,
        "made_on": scan.made_on,
        "device": _device_json(scan.device),
        "warnings": list(scan.warnings),
        "status": scan.status,
        "source": scan.source,
        "scanned_at": scan.scanned_at,
        "scanned_by": scan.scanned_by,
        "removed_at": scan.removed_at,
        "removed_by": scan.removed_by,
        "remove_reason": scan.remove_reason,
    }


def _selection(row: MaskSelectionRow) -> MaskSelection:
    return MaskSelection(
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        style=style_of(row.style),
        code=row.code,
        selected_at=row.selected_at,
        selected_by=row.selected_by,
        size=row.size,
        inventory_item_id=row.inventory_item_id,
        note=row.note,
        rank=row.rank,
        rules_version=row.rules_version,
    )


class SqlFulfilmentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_scan(self, scan: DeliveryScan) -> None:
        await self._session.execute(insert(DeliveryScanRow).values(**_values(scan)))

    async def save_scan(self, scan: DeliveryScan) -> None:
        values = _values(scan)
        await self._session.execute(
            insert(DeliveryScanRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[DeliveryScanRow.id],
                set_={k: v for k, v in values.items() if k not in ("id", "tenant_id")},
                where=DeliveryScanRow.tenant_id == scan.tenant_id,
            )
        )

    async def scan(self, tenant_id: UUID, scan_id: UUID) -> DeliveryScan | None:
        row = await self._session.scalar(
            select(DeliveryScanRow)
            .where(DeliveryScanRow.tenant_id == tenant_id, DeliveryScanRow.id == scan_id)
            .execution_options(populate_existing=True)
        )
        return _scan(row) if row is not None else None

    async def scans(self, tenant_id: UUID, order_id: UUID) -> list[DeliveryScan]:
        rows = await self._session.scalars(
            select(DeliveryScanRow)
            .where(DeliveryScanRow.tenant_id == tenant_id, DeliveryScanRow.order_id == order_id)
            .order_by(DeliveryScanRow.scanned_at, DeliveryScanRow.id)
            .execution_options(populate_existing=True)
        )
        return [_scan(row) for row in rows]

    async def serial_kept_elsewhere(self, tenant_id: UUID, serial: str, order_id: UUID) -> bool:
        found = await self._session.scalar(
            select(
                exists().where(
                    DeliveryScanRow.tenant_id == tenant_id,
                    DeliveryScanRow.serial == serial,
                    DeliveryScanRow.status == "kept",
                    DeliveryScanRow.order_id != order_id,
                )
            )
        )
        return bool(found)

    async def item_settings(self, tenant_id: UUID) -> list[ItemScanSettings]:
        rows = await self._session.scalars(
            select(FulfilmentItemRow)
            .where(FulfilmentItemRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return [
            ItemScanSettings(
                tenant_id=row.tenant_id,
                item_id=row.item_id,
                updated_at=row.updated_at,
                serial_required=row.serial_required,
                lot_required=row.lot_required,
                device_identifiers=tuple(row.device_identifiers or ()),
                updated_by=row.updated_by,
            )
            for row in rows
        ]

    async def save_item_settings(self, settings: ItemScanSettings) -> None:
        values: dict[str, Any] = {
            "tenant_id": settings.tenant_id,
            "item_id": settings.item_id,
            "serial_required": settings.serial_required,
            "lot_required": settings.lot_required,
            "device_identifiers": list(settings.device_identifiers),
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(FulfilmentItemRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[FulfilmentItemRow.tenant_id, FulfilmentItemRow.item_id],
                set_={k: v for k, v in values.items() if k not in ("tenant_id", "item_id")},
            )
        )

    async def selection(self, tenant_id: UUID, order_id: UUID) -> MaskSelection | None:
        row = await self._session.scalar(
            select(MaskSelectionRow)
            .where(MaskSelectionRow.tenant_id == tenant_id, MaskSelectionRow.order_id == order_id)
            .execution_options(populate_existing=True)
        )
        return _selection(row) if row is not None else None

    async def selections(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> list[MaskSelection]:
        if not order_ids:
            return []
        rows = await self._session.scalars(
            select(MaskSelectionRow).where(
                MaskSelectionRow.tenant_id == tenant_id,
                MaskSelectionRow.order_id.in_(list(order_ids)),
            )
        )
        return [_selection(row) for row in rows]

    async def save_selection(self, selection: MaskSelection) -> None:
        values: dict[str, Any] = {
            "tenant_id": selection.tenant_id,
            "order_id": selection.order_id,
            "style": selection.style,
            "code": selection.code,
            "size": selection.size,
            "inventory_item_id": selection.inventory_item_id,
            "note": selection.note,
            "rank": selection.rank,
            "rules_version": selection.rules_version,
            "selected_at": selection.selected_at,
            "selected_by": selection.selected_by,
        }
        await self._session.execute(
            insert(MaskSelectionRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[MaskSelectionRow.tenant_id, MaskSelectionRow.order_id],
                set_={k: v for k, v in values.items() if k not in ("tenant_id", "order_id")},
            )
        )

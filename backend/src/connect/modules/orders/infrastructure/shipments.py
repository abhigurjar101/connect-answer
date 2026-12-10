"""An order's shipments, their packages and history in the tenant's database. The address a
shipment goes to is sealed, bound to "orders_shipments". A second live shipment for an
order, or a tracking number used twice, is a `ConflictError`."""

from __future__ import annotations

import builtins
import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    DateTime,
    Identity,
    Integer,
    LargeBinary,
    Text,
    Uuid,
    delete,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.domain.shipments import (
    LIVE,
    Package,
    Shipment,
    ShipmentMove,
    ShippingDefaults,
    ShipTo,
    direction_of,
    shipment_status_of,
    signature_of,
    via_of,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
SEALED_AT = "orders_shipments"


class ShipmentRow(Base):
    __tablename__ = "orders_shipments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    via: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    carrier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    service: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tracking_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    partner_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rate_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    ship_to_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    signed_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_tracked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    track_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False, default="outbound")
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    ship_from_branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ShippingDefaultsRow(Base):
    __tablename__ = "orders_shipping_defaults"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    box_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    length_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    weight_grams: Mapped[int | None] = mapped_column(Integer, nullable=True)
    carrier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    service: Mapped[str] = mapped_column(Text, nullable=False, default="")
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    ship_from_branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PackageRow(Base):
    __tablename__ = "orders_shipment_packages"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    shipment_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    weight_grams: Mapped[int] = mapped_column(Integer, nullable=False)
    length_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height_mm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    declared_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ShipmentMoveRow(Base):
    __tablename__ = "orders_shipment_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    shipment_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")


def _seal(to: ShipTo, shipment_id: UUID, cipher: FieldCipher) -> bytes:
    body = {
        "name": to.name,
        "line1": to.line1,
        "line2": to.line2,
        "city": to.city,
        "state": to.state,
        "postal_code": to.postal_code,
        "country": to.country,
        "phone": to.phone,
    }
    return cipher.seal(json.dumps(body), place(SEALED_AT, "ship_to", shipment_id))


def _open(row: ShipmentRow, cipher: FieldCipher) -> ShipTo:
    body = json.loads(cipher.open(bytes(row.ship_to_sealed), place(SEALED_AT, "ship_to", row.id)))
    return ShipTo(**{k: str(v) for k, v in body.items()})


def _values(shipment: Shipment) -> dict[str, Any]:
    return {
        "status": shipment.status,
        "carrier": shipment.carrier,
        "service": shipment.service,
        "tracking_number": shipment.tracking_number,
        "partner_ref": shipment.partner_ref,
        "rate_cents": shipment.rate_cents,
        "label_document_id": shipment.label_document_id,
        "delivered_at": shipment.delivered_at,
        "signed_by": shipment.signed_by,
        "detail": shipment.detail,
        "last_tracked_at": shipment.last_tracked_at,
        "track_failures": shipment.track_failures,
        "updated_at": shipment.updated_at,
    }


class SqlShipmentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _shipment(self, row: ShipmentRow) -> Shipment:
        cipher = await field_cipher(self._session)
        packages = await self._session.scalars(
            select(PackageRow)
            .where(PackageRow.tenant_id == row.tenant_id, PackageRow.shipment_id == row.id)
            .order_by(PackageRow.position)
        )
        return Shipment(
            id=row.id,
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            via=via_of(row.via),
            status=shipment_status_of(row.status),
            ship_to=_open(row, cipher),
            packages=tuple(
                Package(
                    p.weight_grams,
                    p.length_mm,
                    p.width_mm,
                    p.height_mm,
                    p.reference,
                    p.declared_cents,
                )
                for p in packages
            ),
            carrier=row.carrier,
            service=row.service,
            tracking_number=row.tracking_number,
            partner_ref=row.partner_ref,
            rate_cents=row.rate_cents,
            label_document_id=row.label_document_id,
            delivered_at=row.delivered_at,
            signed_by=row.signed_by,
            detail=row.detail,
            last_tracked_at=row.last_tracked_at,
            track_failures=row.track_failures,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            source="legacy" if row.source == "legacy" else "person",
            legacy_id=row.legacy_id,
            direction=direction_of(row.direction),
            signature=signature_of(row.signature),
            ship_from_branch_id=row.ship_from_branch_id,
        )

    async def add(self, shipment: Shipment) -> None:
        cipher = await field_cipher(self._session)
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(
                    ShipmentRow(
                        id=shipment.id,
                        tenant_id=shipment.tenant_id,
                        order_id=shipment.order_id,
                        via=shipment.via,
                        ship_to_sealed=_seal(shipment.ship_to, shipment.id, cipher),
                        created_by=shipment.created_by,
                        created_at=shipment.created_at,
                        source=shipment.source,
                        legacy_id=shipment.legacy_id,
                        direction=shipment.direction,
                        signature=shipment.signature,
                        ship_from_branch_id=shipment.ship_from_branch_id,
                        **_values(shipment),
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError(
                "the order already has a shipment on its way, or the tracking number is used"
            ) from error
        for position, package in enumerate(shipment.packages, start=1):
            self._session.add(
                PackageRow(
                    id=uuid4(),
                    tenant_id=shipment.tenant_id,
                    shipment_id=shipment.id,
                    position=position,
                    weight_grams=package.weight_grams,
                    length_mm=package.length_mm,
                    width_mm=package.width_mm,
                    height_mm=package.height_mm,
                    reference=package.reference,
                    declared_cents=package.declared_cents,
                )
            )
        await self._session.flush()

    async def _one(self, tenant_id: UUID, shipment_id: UUID, *, lock: bool) -> Shipment | None:
        query = (
            select(ShipmentRow)
            .where(ShipmentRow.id == shipment_id, ShipmentRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return await self._shipment(row) if row is not None else None

    async def get(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None:
        return await self._one(tenant_id, shipment_id, lock=False)

    async def lock(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None:
        return await self._one(tenant_id, shipment_id, lock=True)

    async def save(self, shipment: Shipment) -> None:
        await self._session.execute(
            update(ShipmentRow)
            .where(ShipmentRow.id == shipment.id, ShipmentRow.tenant_id == shipment.tenant_id)
            .values(**_values(shipment))
        )

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Shipment]:
        rows = await self._session.scalars(
            select(ShipmentRow)
            .where(ShipmentRow.tenant_id == tenant_id, ShipmentRow.order_id == order_id)
            .order_by(ShipmentRow.created_at, ShipmentRow.id)
            .execution_options(populate_existing=True)
        )
        return [await self._shipment(row) for row in rows]

    async def live_for_order(self, tenant_id: UUID, order_id: UUID) -> Shipment | None:
        row = await self._session.scalar(
            select(ShipmentRow).where(
                ShipmentRow.tenant_id == tenant_id,
                ShipmentRow.order_id == order_id,
                ShipmentRow.status.in_(list(LIVE)),
            )
        )
        return await self._shipment(row) if row is not None else None

    async def to_track(
        self, tenant_id: UUID, asked_before: datetime, max_failures: int
    ) -> builtins.list[Shipment]:
        rows = await self._session.scalars(
            select(ShipmentRow)
            .where(
                ShipmentRow.tenant_id == tenant_id,
                ShipmentRow.status.in_(list(LIVE)),
                ShipmentRow.track_failures < max_failures,
                (ShipmentRow.last_tracked_at.is_(None))
                | (ShipmentRow.last_tracked_at < asked_before),
            )
            .order_by(ShipmentRow.last_tracked_at.asc().nulls_first())
            .limit(200)
        )
        return [await self._shipment(row) for row in rows]

    async def add_move(self, move: ShipmentMove) -> None:
        self._session.add(
            ShipmentMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                shipment_id=move.shipment_id,
                at=move.at,
                from_status=move.from_status,
                to_status=move.to_status,
                detail=move.detail,
                by_user=move.by_user,
                by_module=move.by_module,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, shipment_id: UUID) -> builtins.list[ShipmentMove]:
        rows = await self._session.scalars(
            select(ShipmentMoveRow)
            .where(
                ShipmentMoveRow.tenant_id == tenant_id, ShipmentMoveRow.shipment_id == shipment_id
            )
            .order_by(ShipmentMoveRow.at, ShipmentMoveRow.seq)
        )
        return [
            ShipmentMove(
                id=r.id,
                tenant_id=r.tenant_id,
                shipment_id=r.shipment_id,
                at=r.at,
                from_status=shipment_status_of(r.from_status) if r.from_status else None,
                to_status=shipment_status_of(r.to_status),
                detail=r.detail,
                by_user=r.by_user,
                by_module=r.by_module,
            )
            for r in rows
        ]


def _defaults(row: ShippingDefaultsRow) -> ShippingDefaults:
    return ShippingDefaults(
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        updated_at=row.updated_at,
        box_name=row.box_name,
        length_mm=row.length_mm,
        width_mm=row.width_mm,
        height_mm=row.height_mm,
        weight_grams=row.weight_grams,
        carrier=row.carrier,
        service=row.service,
        signature=signature_of(row.signature),
        ship_from_branch_id=row.ship_from_branch_id,
        updated_by=row.updated_by,
    )


class SqlShippingDefaultsStore:
    """The shipping defaults of each order type ('' for every type), one row per type."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> builtins.list[ShippingDefaults]:
        rows = await self._session.scalars(
            select(ShippingDefaultsRow)
            .where(ShippingDefaultsRow.tenant_id == tenant_id)
            .order_by(ShippingDefaultsRow.order_type)
            .execution_options(populate_existing=True)
        )
        return [_defaults(row) for row in rows]

    async def save(self, defaults: ShippingDefaults) -> None:
        values: dict[str, Any] = {
            "box_name": defaults.box_name,
            "length_mm": defaults.length_mm,
            "width_mm": defaults.width_mm,
            "height_mm": defaults.height_mm,
            "weight_grams": defaults.weight_grams,
            "carrier": defaults.carrier,
            "service": defaults.service,
            "signature": defaults.signature,
            "ship_from_branch_id": defaults.ship_from_branch_id,
            "updated_at": defaults.updated_at,
            "updated_by": defaults.updated_by,
        }
        await self._session.execute(
            pg_insert(ShippingDefaultsRow)
            .values(tenant_id=defaults.tenant_id, order_type=defaults.order_type, **values)
            .on_conflict_do_update(
                index_elements=[ShippingDefaultsRow.tenant_id, ShippingDefaultsRow.order_type],
                set_=values,
            )
        )

    async def remove(self, tenant_id: UUID, order_type: str) -> bool:
        found = await self._session.execute(
            delete(ShippingDefaultsRow)
            .where(
                ShippingDefaultsRow.tenant_id == tenant_id,
                ShippingDefaultsRow.order_type == order_type,
            )
            .returning(ShippingDefaultsRow.order_type)
        )
        return found.first() is not None

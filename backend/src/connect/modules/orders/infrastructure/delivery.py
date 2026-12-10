"""An order's delivery in the tenant's database (`orders_deliveries`, one row per order)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.domain.delivery import Delivery, DeliveryStatus, method_of
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DeliveryRow(Base):
    __tablename__ = "orders_deliveries"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    appointment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    shipment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    proof_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    planned_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    planned_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    delivered_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


def _status(value: str) -> DeliveryStatus:
    return "delivered" if value == "delivered" else "planned"


class SqlDeliveryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, order_id: UUID) -> Delivery | None:
        row = await self._session.scalar(
            select(DeliveryRow)
            .where(DeliveryRow.tenant_id == tenant_id, DeliveryRow.order_id == order_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return Delivery(
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            method=method_of(row.method),
            status=_status(row.status),
            appointment_id=row.appointment_id,
            shipment_id=row.shipment_id,
            proof_document_id=row.proof_document_id,
            note=row.note,
            planned_at=row.planned_at,
            planned_by=row.planned_by,
            delivered_at=row.delivered_at,
            delivered_by=row.delivered_by,
            by_module=row.by_module,
            updated_at=row.updated_at,
        )

    async def save(self, delivery: Delivery) -> None:
        values = {
            "method": delivery.method,
            "status": delivery.status,
            "appointment_id": delivery.appointment_id,
            "shipment_id": delivery.shipment_id,
            "proof_document_id": delivery.proof_document_id,
            "note": delivery.note,
            "planned_at": delivery.planned_at,
            "planned_by": delivery.planned_by,
            "delivered_at": delivery.delivered_at,
            "delivered_by": delivery.delivered_by,
            "by_module": delivery.by_module,
            "updated_at": delivery.updated_at,
        }
        await self._session.execute(
            insert(DeliveryRow)
            .values(tenant_id=delivery.tenant_id, order_id=delivery.order_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "order_id"], set_=values)
        )

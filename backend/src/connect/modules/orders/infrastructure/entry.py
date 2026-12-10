"""The order entry switches and an order's clinical reviews and disclosures in the tenant's
database (`orders_entry_switches`, one row per organization, and `orders_attestations`,
only ever added; t_0102)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Text, Uuid, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.domain.entry import (
    Attestation,
    EntrySwitches,
    clean_attestation_kind,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class EntrySwitchesRow(Base):
    __tablename__ = "orders_entry_switches"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    intake_validation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    value_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approval_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AttestationRow(Base):
    __tablename__ = "orders_attestations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    withdrawn_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _attestation(row: AttestationRow) -> Attestation:
    return Attestation(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        kind=clean_attestation_kind(row.kind),
        code=row.code,
        by=row.by_user,
        at=row.at,
        note=row.note,
        withdrawn_at=row.withdrawn_at,
        withdrawn_by=row.withdrawn_by,
    )


class SqlEntryStore:
    """The `EntryStore` port on the tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def switches(self, tenant_id: UUID) -> EntrySwitches:
        row = await self._session.get(EntrySwitchesRow, tenant_id)
        if row is None:
            return EntrySwitches(tenant_id=tenant_id)
        return EntrySwitches(
            tenant_id=tenant_id,
            intake_validation=row.intake_validation,
            value_approval=row.value_approval,
            approval_cents=row.approval_cents,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_switches(self, switches: EntrySwitches) -> None:
        values = {
            "intake_validation": switches.intake_validation,
            "value_approval": switches.value_approval,
            "approval_cents": switches.approval_cents,
            "updated_at": switches.updated_at,
            "updated_by": switches.updated_by,
        }
        await self._session.execute(
            insert(EntrySwitchesRow)
            .values(tenant_id=switches.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    async def attestations(self, tenant_id: UUID, order_id: UUID) -> list[Attestation]:
        rows = await self._session.scalars(
            select(AttestationRow)
            .where(AttestationRow.tenant_id == tenant_id, AttestationRow.order_id == order_id)
            .order_by(AttestationRow.at, AttestationRow.id)
        )
        return [_attestation(row) for row in rows]

    async def add_attestation(self, attestation: Attestation) -> None:
        self._session.add(
            AttestationRow(
                id=attestation.id,
                tenant_id=attestation.tenant_id,
                order_id=attestation.order_id,
                kind=attestation.kind,
                code=attestation.code,
                note=attestation.note,
                by_user=attestation.by,
                at=attestation.at,
            )
        )
        await self._session.flush()

    async def withdraw(self, tenant_id: UUID, attestation_id: UUID, by: UUID, at: datetime) -> None:
        await self._session.execute(
            update(AttestationRow)
            .where(
                AttestationRow.tenant_id == tenant_id,
                AttestationRow.id == attestation_id,
                AttestationRow.withdrawn_at.is_(None),
            )
            .values(withdrawn_at=at, withdrawn_by=by)
        )

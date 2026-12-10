"""A vendor's or a purchase order's details and their change history, in the tenant's
database (t_0087)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.payables.domain.details import DetailAction, DetailChange, DetailKind
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class RecordDetailsRow(Base):
    __tablename__ = "payables_record_details"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DetailChangeRow(Base):
    __tablename__ = "payables_detail_changes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class SqlDetailStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, tenant_id: UUID, kind: DetailKind, record_id: UUID
    ) -> dict[str, Any] | None:
        row = await self._session.scalar(
            select(RecordDetailsRow).where(
                RecordDetailsRow.tenant_id == tenant_id,
                RecordDetailsRow.kind == kind,
                RecordDetailsRow.record_id == record_id,
            )
        )
        return dict(row.data) if row is not None else None

    async def many(
        self, tenant_id: UUID, kind: DetailKind, record_ids: Sequence[UUID]
    ) -> dict[UUID, dict[str, Any]]:
        if not record_ids:
            return {}
        rows = await self._session.scalars(
            select(RecordDetailsRow).where(
                RecordDetailsRow.tenant_id == tenant_id,
                RecordDetailsRow.kind == kind,
                RecordDetailsRow.record_id.in_(list(record_ids)),
            )
        )
        return {row.record_id: dict(row.data) for row in rows}

    async def save(
        self,
        tenant_id: UUID,
        kind: DetailKind,
        record_id: UUID,
        data: dict[str, Any],
        at: datetime,
        by: UUID | None,
    ) -> None:
        statement = insert(RecordDetailsRow).values(
            tenant_id=tenant_id,
            kind=kind,
            record_id=record_id,
            data=data,
            updated_at=at,
            updated_by=by,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["tenant_id", "kind", "record_id"],
                set_={"data": data, "updated_at": at, "updated_by": by},
            )
        )

    async def add_change(self, change: DetailChange) -> None:
        self._session.add(
            DetailChangeRow(
                id=change.id,
                tenant_id=change.tenant_id,
                kind=change.kind,
                record_id=change.record_id,
                at=change.at,
                action=change.action,
                fields={name: list(pair) for name, pair in change.fields.items()},
                by_user=change.by_user,
            )
        )
        await self._session.flush()

    async def changes(
        self, tenant_id: UUID, kind: DetailKind, record_id: UUID
    ) -> builtins.list[DetailChange]:
        rows = await self._session.scalars(
            select(DetailChangeRow)
            .where(
                DetailChangeRow.tenant_id == tenant_id,
                DetailChangeRow.kind == kind,
                DetailChangeRow.record_id == record_id,
            )
            .order_by(DetailChangeRow.at.desc(), DetailChangeRow.id)
            .limit(500)
        )
        return [
            DetailChange(
                id=row.id,
                tenant_id=row.tenant_id,
                kind=cast(DetailKind, row.kind),
                record_id=row.record_id,
                at=row.at,
                action=cast(DetailAction, row.action),
                fields={
                    str(name): (str(pair[0]), str(pair[1]))
                    for name, pair in row.fields.items()
                    if isinstance(pair, list) and len(pair) == 2
                },
                by_user=row.by_user,
            )
            for row in rows
        ]

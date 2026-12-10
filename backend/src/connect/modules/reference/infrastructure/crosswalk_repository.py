"""The billing code crosswalk in the tenant's database (t_0095)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Text, Uuid, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.reference.domain.crosswalk import (
    CROSSWALK_SOURCES,
    CodeChange,
    CrosswalkSource,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class CodeCrosswalkRow(Base):
    __tablename__ = "reference_code_crosswalk"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    old_code: Mapped[str] = mapped_column(Text, nullable=False)
    new_code: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _change(row: CodeCrosswalkRow) -> CodeChange:
    source: CrosswalkSource = "person"
    for known in CROSSWALK_SOURCES:
        if known == row.source:
            source = known
    return CodeChange(
        id=row.id,
        tenant_id=row.tenant_id,
        old_code=row.old_code,
        new_code=row.new_code,
        effective_from=row.effective_from,
        created_at=row.created_at,
        updated_at=row.updated_at,
        effective_to=row.effective_to,
        note=row.note,
        source=source,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


class SqlCrosswalkStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def changes(
        self, tenant_id: UUID, *, codes: Sequence[str] = ()
    ) -> builtins.list[CodeChange]:
        query = select(CodeCrosswalkRow).where(CodeCrosswalkRow.tenant_id == tenant_id)
        if codes:
            query = query.where(
                or_(CodeCrosswalkRow.old_code.in_(codes), CodeCrosswalkRow.new_code.in_(codes))
            )
        rows = await self._session.scalars(query)
        return [_change(row) for row in rows]

    async def get(self, tenant_id: UUID, change_id: UUID) -> CodeChange | None:
        row = await self._session.get(CodeCrosswalkRow, change_id)
        return _change(row) if row is not None and row.tenant_id == tenant_id else None

    async def add(self, change: CodeChange) -> None:
        try:
            async with self._session.begin_nested():
                self._add(change)
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError("that code change is already in the crosswalk") from error

    def _add(self, change: CodeChange) -> None:
        self._session.add(
            CodeCrosswalkRow(
                id=change.id,
                tenant_id=change.tenant_id,
                old_code=change.old_code,
                new_code=change.new_code,
                effective_from=change.effective_from,
                effective_to=change.effective_to,
                note=change.note,
                source=change.source,
                active=change.active,
                created_at=change.created_at,
                updated_at=change.updated_at,
                created_by=change.created_by,
                updated_by=change.updated_by,
            )
        )

    async def save(self, change: CodeChange) -> None:
        row = await self._session.get(CodeCrosswalkRow, change.id)
        if row is None or row.tenant_id != change.tenant_id:
            return
        row.old_code = change.old_code
        row.new_code = change.new_code
        row.effective_from = change.effective_from
        row.effective_to = change.effective_to
        row.note = change.note
        row.active = change.active
        row.updated_at = change.updated_at
        row.updated_by = change.updated_by
        await self._session.flush()

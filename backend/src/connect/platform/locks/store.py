"""Edit locks in the tenant's own database (`platform_edit_locks`, t_0079)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.locks.locks import EditLock, record_type_of
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class EditLockRow(Base):
    __tablename__ = "platform_edit_locks"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    record_type: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    held_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    taken_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _lock(row: EditLockRow) -> EditLock:
    return EditLock(
        tenant_id=row.tenant_id,
        record_type=record_type_of(row.record_type),
        record_id=row.record_id,
        held_by=row.held_by,
        acquired_at=row.acquired_at,
        heartbeat_at=row.heartbeat_at,
        expires_at=row.expires_at,
        taken_from=row.taken_from,
    )


class SqlLockStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, for_update: bool = False
    ) -> EditLock | None:
        query = select(EditLockRow).where(
            EditLockRow.tenant_id == tenant_id,
            EditLockRow.record_type == record_type,
            EditLockRow.record_id == record_id,
        )
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _lock(row) if row is not None else None

    async def claim(self, lock: EditLock, now: datetime) -> bool:
        """Write the lock unless someone else holds a live one meanwhile (two people asking
        at the same instant: one wins)."""
        values = {
            "held_by": lock.held_by,
            "acquired_at": lock.acquired_at,
            "heartbeat_at": lock.heartbeat_at,
            "expires_at": lock.expires_at,
            "taken_from": lock.taken_from,
        }
        statement = insert(EditLockRow).values(
            tenant_id=lock.tenant_id,
            record_type=lock.record_type,
            record_id=lock.record_id,
            **values,
        )
        written = await self._session.scalar(
            statement.on_conflict_do_update(
                index_elements=[
                    EditLockRow.tenant_id,
                    EditLockRow.record_type,
                    EditLockRow.record_id,
                ],
                set_=values,
                where=or_(EditLockRow.expires_at <= now, EditLockRow.held_by == lock.held_by),
            ).returning(EditLockRow.record_id)
        )
        return written is not None

    async def put(self, lock: EditLock) -> None:
        values = {
            "held_by": lock.held_by,
            "acquired_at": lock.acquired_at,
            "heartbeat_at": lock.heartbeat_at,
            "expires_at": lock.expires_at,
            "taken_from": lock.taken_from,
        }
        statement = insert(EditLockRow).values(
            tenant_id=lock.tenant_id,
            record_type=lock.record_type,
            record_id=lock.record_id,
            **values,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    EditLockRow.tenant_id,
                    EditLockRow.record_type,
                    EditLockRow.record_id,
                ],
                set_=values,
            )
        )

    async def remove(self, tenant_id: UUID, record_type: str, record_id: UUID) -> None:
        await self._session.execute(
            delete(EditLockRow).where(
                EditLockRow.tenant_id == tenant_id,
                EditLockRow.record_type == record_type,
                EditLockRow.record_id == record_id,
            )
        )

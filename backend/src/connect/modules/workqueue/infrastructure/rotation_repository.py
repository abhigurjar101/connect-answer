"""Shifts, rotations and their log in the tenant's database (t_0079). Every query names
the tenant."""

from __future__ import annotations

import builtins
from datetime import datetime, time
from uuid import UUID

from sqlalchemy import Boolean, DateTime, SmallInteger, Text, Time, Uuid, insert, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.workqueue.domain.rotation import (
    DEFAULT_TIME_ZONE,
    ROTATION_ACTIONS,
    LogEntry,
    Rotation,
    RotationAction,
    Shift,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
_ACTIONS: dict[str, RotationAction] = {action: action for action in ROTATION_ACTIONS}


class ShiftRow(Base):
    __tablename__ = "workqueue_shifts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    queue: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False)
    starts: Mapped[time] = mapped_column(Time, nullable=False)
    ends: Mapped[time] = mapped_column(Time, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class RotationRow(Base):
    __tablename__ = "workqueue_rotations"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    queue: Mapped[str] = mapped_column(Text, primary_key=True)
    running: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    time_zone: Mapped[str] = mapped_column(Text, nullable=False)
    last_user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    started_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    stopped_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class RotationLogRow(Base):
    __tablename__ = "workqueue_rotation_log"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    queue: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    record_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")


def _shift(row: ShiftRow) -> Shift:
    return Shift(
        id=row.id,
        tenant_id=row.tenant_id,
        queue=row.queue,
        user_id=row.user_id,
        days=tuple(sorted(int(day) for day in row.days)),
        starts=row.starts,
        ends=row.ends,
        active=row.active,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _rotation(row: RotationRow) -> Rotation:
    return Rotation(
        tenant_id=row.tenant_id,
        queue=row.queue,
        running=row.running,
        time_zone=row.time_zone or DEFAULT_TIME_ZONE,
        last_user_id=row.last_user_id,
        started_at=row.started_at,
        started_by=row.started_by,
        stopped_at=row.stopped_at,
        stopped_by=row.stopped_by,
        updated_at=row.updated_at,
    )


def _entry(row: RotationLogRow) -> LogEntry:
    return LogEntry(
        id=row.id,
        tenant_id=row.tenant_id,
        queue=row.queue,
        action=_ACTIONS.get(row.action, "assigned"),
        at=row.at,
        by=row.by,
        user_id=row.user_id,
        record_id=row.record_id,
        detail=row.detail,
    )


class SqlRotationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def shifts(self, tenant_id: UUID, queue: str) -> builtins.list[Shift]:
        rows = await self._session.scalars(
            select(ShiftRow)
            .where(ShiftRow.tenant_id == tenant_id, ShiftRow.queue == queue)
            .order_by(ShiftRow.starts, ShiftRow.user_id)
            .execution_options(populate_existing=True)
        )
        return [_shift(row) for row in rows]

    async def save_shift(self, shift: Shift) -> Shift:
        values = {
            "days": list(shift.days),
            "starts": shift.starts,
            "ends": shift.ends,
            "active": shift.active,
            "updated_at": shift.updated_at,
            "updated_by": shift.updated_by,
        }
        row = await self._session.scalar(
            pg_insert(ShiftRow)
            .values(
                id=shift.id,
                tenant_id=shift.tenant_id,
                queue=shift.queue,
                user_id=shift.user_id,
                **values,
            )
            .on_conflict_do_update(constraint="workqueue_shifts_person", set_=values)
            .returning(ShiftRow)
            .execution_options(populate_existing=True)
        )
        assert row is not None
        return _shift(row)

    async def rotation(self, tenant_id: UUID, queue: str, *, lock: bool = False) -> Rotation | None:
        query = select(RotationRow).where(
            RotationRow.tenant_id == tenant_id, RotationRow.queue == queue
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return None if row is None else _rotation(row)

    async def save_rotation(self, rotation: Rotation) -> None:
        values = {
            "running": rotation.running,
            "time_zone": rotation.time_zone,
            "last_user_id": rotation.last_user_id,
            "started_at": rotation.started_at,
            "started_by": rotation.started_by,
            "stopped_at": rotation.stopped_at,
            "stopped_by": rotation.stopped_by,
            "updated_at": rotation.updated_at or datetime.now().astimezone(),
        }
        await self._session.execute(
            pg_insert(RotationRow)
            .values(tenant_id=rotation.tenant_id, queue=rotation.queue, **values)
            .on_conflict_do_update(
                index_elements=[RotationRow.tenant_id, RotationRow.queue], set_=values
            )
        )

    async def add_log(self, entry: LogEntry) -> None:
        await self._session.execute(
            insert(RotationLogRow).values(
                id=entry.id,
                tenant_id=entry.tenant_id,
                queue=entry.queue,
                action=entry.action,
                at=entry.at,
                by=entry.by,
                user_id=entry.user_id,
                record_id=entry.record_id,
                detail=entry.detail,
            )
        )

    async def log(self, tenant_id: UUID, queue: str, *, limit: int) -> builtins.list[LogEntry]:
        rows = await self._session.scalars(
            select(RotationLogRow)
            .where(RotationLogRow.tenant_id == tenant_id, RotationLogRow.queue == queue)
            .order_by(RotationLogRow.at.desc(), RotationLogRow.id)
            .limit(limit)
        )
        return [_entry(row) for row in rows]

    async def given_since(
        self, tenant_id: UUID, queue: str, since: datetime
    ) -> builtins.list[LogEntry]:
        rows = await self._session.scalars(
            select(RotationLogRow)
            .where(
                RotationLogRow.tenant_id == tenant_id,
                RotationLogRow.queue == queue,
                RotationLogRow.action == "assigned",
                RotationLogRow.at >= since,
            )
            .order_by(RotationLogRow.at, RotationLogRow.id)
        )
        return [_entry(row) for row in rows]

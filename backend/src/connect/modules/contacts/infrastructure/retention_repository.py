"""Patient-record retention in the tenant's database (t_0108): the policy with its switch,
and the records the job marked with a person's decision. Ids and dates only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, Uuid, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.contacts.domain.retention import (
    MARK_STATES,
    MarkState,
    RetentionMark,
    RetentionPolicy,
    clean_years,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ContactsRetentionSettingsRow(Base):
    __tablename__ = "contacts_retention_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    job_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    years: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    reviewed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactsRetentionMarkRow(Base):
    __tablename__ = "contacts_retention_marks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    batch_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    last_activity: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    marked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


def _state(value: str) -> MarkState:
    return value if value in MARK_STATES else "marked"


def _mark(row: ContactsRetentionMarkRow) -> RetentionMark:
    return RetentionMark(
        id=row.id,
        tenant_id=row.tenant_id,
        batch_id=row.batch_id,
        record_kind=row.record_kind,
        record_id=row.record_id,
        last_activity=row.last_activity,
        marked_at=row.marked_at,
        state=_state(row.state),
        decided_by=row.decided_by,
        decided_at=row.decided_at,
    )


class SqlRetentionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def policy(self, tenant_id: UUID) -> RetentionPolicy | None:
        row = await self._session.get(
            ContactsRetentionSettingsRow, tenant_id, populate_existing=True
        )
        if row is None:
            return None
        return RetentionPolicy(
            tenant_id=row.tenant_id,
            job_on=row.job_on,
            years=clean_years({k: int(v) for k, v in dict(row.years).items()}),
            reviewed_by=row.reviewed_by,
            reviewed_at=row.reviewed_at,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_policy(self, policy: RetentionPolicy) -> None:
        assert policy.updated_at is not None
        values: dict[str, Any] = {
            "tenant_id": policy.tenant_id,
            "job_on": policy.job_on,
            "years": dict(policy.years),
            "reviewed_by": policy.reviewed_by,
            "reviewed_at": policy.reviewed_at,
            "updated_at": policy.updated_at,
            "updated_by": policy.updated_by,
        }
        await self._session.execute(
            insert(ContactsRetentionSettingsRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[ContactsRetentionSettingsRow.tenant_id],
                set_={k: v for k, v in values.items() if k != "tenant_id"},
            )
        )

    async def marked_ids(self, tenant_id: UUID, record_kind: str) -> set[UUID]:
        rows = await self._session.scalars(
            select(ContactsRetentionMarkRow.record_id).where(
                ContactsRetentionMarkRow.tenant_id == tenant_id,
                ContactsRetentionMarkRow.record_kind == record_kind,
            )
        )
        return set(rows)

    async def add_marks(self, marks: Sequence[RetentionMark]) -> None:
        if not marks:
            return
        await self._session.execute(
            insert(ContactsRetentionMarkRow)
            .values(
                [
                    {
                        "id": m.id,
                        "tenant_id": m.tenant_id,
                        "batch_id": m.batch_id,
                        "record_kind": m.record_kind,
                        "record_id": m.record_id,
                        "last_activity": m.last_activity,
                        "marked_at": m.marked_at,
                        "state": m.state,
                    }
                    for m in marks
                ]
            )
            .on_conflict_do_nothing()
        )

    async def marks(
        self, tenant_id: UUID, *, batch_id: UUID | None, state: str | None, limit: int
    ) -> list[RetentionMark]:
        statement = select(ContactsRetentionMarkRow).where(
            ContactsRetentionMarkRow.tenant_id == tenant_id
        )
        if batch_id is not None:
            statement = statement.where(ContactsRetentionMarkRow.batch_id == batch_id)
        if state is not None:
            statement = statement.where(ContactsRetentionMarkRow.state == state)
        rows = await self._session.scalars(
            statement.order_by(
                ContactsRetentionMarkRow.marked_at.desc(), ContactsRetentionMarkRow.last_activity
            )
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_mark(row) for row in rows]

    async def save_mark(self, mark: RetentionMark) -> None:
        await self._session.execute(
            update(ContactsRetentionMarkRow)
            .where(
                ContactsRetentionMarkRow.tenant_id == mark.tenant_id,
                ContactsRetentionMarkRow.id == mark.id,
            )
            .values(state=mark.state, decided_by=mark.decided_by, decided_at=mark.decided_at)
        )

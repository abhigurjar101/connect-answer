"""When each contact prefers to be texted or called, in the tenant's database (t_0078)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import ARRAY, DateTime, SmallInteger, Text, Uuid, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.messaging.domain.contact_times import ContactTimes
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)


class ContactTimesRow(Base):
    __tablename__ = "messaging_contact_times"

    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    starts: Mapped[str] = mapped_column(Text, nullable=False)
    ends: Mapped[str] = mapped_column(Text, nullable=False)
    days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class SqlContactTimesStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def contact_times(self, tenant_id: UUID, contact_id: UUID) -> ContactTimes | None:
        row = await self._session.scalar(
            select(ContactTimesRow)
            .where(ContactTimesRow.tenant_id == tenant_id, ContactTimesRow.contact_id == contact_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return ContactTimes(
            contact_id=row.contact_id,
            starts=row.starts,
            ends=row.ends,
            days=tuple(row.days or ()),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_contact_times(self, tenant_id: UUID, times: ContactTimes) -> None:
        values = {
            "starts": times.starts,
            "ends": times.ends,
            "days": list(times.days),
            "updated_at": times.updated_at,
            "updated_by": times.updated_by,
        }
        await self._session.execute(
            insert(ContactTimesRow)
            .values(contact_id=times.contact_id, tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[ContactTimesRow.contact_id], set_=values)
        )

    async def clear_contact_times(self, tenant_id: UUID, contact_id: UUID) -> None:
        await self._session.execute(
            delete(ContactTimesRow).where(
                ContactTimesRow.tenant_id == tenant_id, ContactTimesRow.contact_id == contact_id
            )
        )

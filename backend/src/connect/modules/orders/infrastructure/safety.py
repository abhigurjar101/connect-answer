"""An order's safety checklist in the tenant's database (`orders_safety_checklists`, one row
per order; t_0096)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, Uuid, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.domain.safety import SafetyChecklist
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class SafetyChecklistRow(Base):
    __tablename__ = "orders_safety_checklists"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    home_safety_checked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    setup_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    education_given: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    education_topics: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    home_safety_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    home_safety_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    setup_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    setup_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    education_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    education_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class SqlChecklistStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, order_id: UUID) -> SafetyChecklist | None:
        row = await self._session.scalar(
            select(SafetyChecklistRow).where(
                SafetyChecklistRow.tenant_id == tenant_id, SafetyChecklistRow.order_id == order_id
            )
        )
        if row is None:
            return None
        return SafetyChecklist(
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            updated_at=row.updated_at,
            home_safety_checked=row.home_safety_checked,
            setup_completed=row.setup_completed,
            education_given=row.education_given,
            education_topics=tuple(row.education_topics or ()),
            note=row.note,
            updated_by=row.updated_by,
            home_safety_by=row.home_safety_by,
            home_safety_at=row.home_safety_at,
            setup_by=row.setup_by,
            setup_at=row.setup_at,
            education_by=row.education_by,
            education_at=row.education_at,
        )

    async def save(self, checklist: SafetyChecklist) -> None:
        values = {
            "home_safety_checked": checklist.home_safety_checked,
            "setup_completed": checklist.setup_completed,
            "education_given": checklist.education_given,
            "education_topics": list(checklist.education_topics),
            "note": checklist.note,
            "home_safety_by": checklist.home_safety_by,
            "home_safety_at": checklist.home_safety_at,
            "setup_by": checklist.setup_by,
            "setup_at": checklist.setup_at,
            "education_by": checklist.education_by,
            "education_at": checklist.education_at,
            "updated_at": checklist.updated_at,
            "updated_by": checklist.updated_by,
        }
        await self._session.execute(
            insert(SafetyChecklistRow)
            .values(tenant_id=checklist.tenant_id, order_id=checklist.order_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "order_id"], set_=values)
        )

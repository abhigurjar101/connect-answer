"""The ICD-10-CM codes in the tenant's database (`reference_icd_codes`, t_0079)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Text, Uuid, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from connect.modules.reference.domain.icd import IcdCode, bare
from connect.platform.common.time import utcnow
from connect.platform.persistence.base import Base

_BATCH = 2000


class ReferenceIcdRow(Base):
    """One ICD-10-CM code as the last load of CMS's file found it. Business reference
    text, no patient data."""

    __tablename__ = "reference_icd_codes"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    billable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The organization's own fields of the code table (t_0086); a load never changes them.
    category: Mapped[str] = mapped_column(Text, nullable=False, default="")
    user_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    by_hand: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


def _code(row: ReferenceIcdRow) -> IcdCode:
    return IcdCode(row.code, row.description, billable=row.billable)


class SqlIcdStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count(self, tenant_id: UUID) -> int:
        found = await self._session.scalar(
            select(func.count())
            .select_from(ReferenceIcdRow)
            .where(ReferenceIcdRow.tenant_id == tenant_id, ~ReferenceIcdRow.by_hand)
        )
        return int(found or 0)

    async def last_source(self, tenant_id: UUID) -> str | None:
        found = await self._session.scalar(
            select(ReferenceIcdRow.source)
            .where(ReferenceIcdRow.tenant_id == tenant_id, ~ReferenceIcdRow.by_hand)
            .limit(1)
        )
        return None if found is None else str(found)

    async def search(self, tenant_id: UUID, query: str, limit: int) -> list[IcdCode]:
        text = " ".join(query.split())
        statement = select(ReferenceIcdRow).where(
            ReferenceIcdRow.tenant_id == tenant_id, ReferenceIcdRow.active
        )
        if text:
            key = bare(text)
            plain = func.replace(ReferenceIcdRow.code, ".", "")
            conditions: list[ColumnElement[bool]] = [plain.like(f"{key}%")] if key.isalnum() else []
            words = [
                ReferenceIcdRow.description.ilike(f"%{word.replace('%', '').replace('_', '')}%")
                for word in text.split()
            ]

            conditions.append(and_(*words))
            statement = statement.where(or_(*conditions))
        rows = await self._session.scalars(
            statement.order_by(func.length(ReferenceIcdRow.code), ReferenceIcdRow.code).limit(limit)
        )
        return [_code(row) for row in rows]

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, IcdCode]:
        rows = await self._session.scalars(
            select(ReferenceIcdRow).where(
                ReferenceIcdRow.tenant_id == tenant_id, ReferenceIcdRow.code.in_(list(codes))
            )
        )
        return {row.code: _code(row) for row in rows}

    async def replace(self, tenant_id: UUID, codes: Sequence[IcdCode], *, source: str) -> int:
        now = utcnow()
        rows: list[dict[str, Any]] = [
            {
                "tenant_id": tenant_id,
                "code": item.code,
                "description": item.description,
                "billable": item.billable,
                "source": source,
                "loaded_at": now,
            }
            for item in codes
        ]
        for start in range(0, len(rows), _BATCH):
            statement = insert(ReferenceIcdRow).values(rows[start : start + _BATCH])
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["tenant_id", "code"],
                    set_={
                        "description": statement.excluded.description,
                        "billable": statement.excluded.billable,
                        "source": statement.excluded.source,
                        "loaded_at": statement.excluded.loaded_at,
                    },
                )
            )
        # A code added by hand stays; a loaded code the new file no longer holds goes.
        await self._session.execute(
            delete(ReferenceIcdRow).where(
                ReferenceIcdRow.tenant_id == tenant_id,
                ReferenceIcdRow.loaded_at != now,
                ~ReferenceIcdRow.by_hand,
            )
        )

        return len(rows)

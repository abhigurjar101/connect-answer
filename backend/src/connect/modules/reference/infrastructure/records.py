"""Setup record rows in the tenant's database."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reference.domain.records import SetupRecord, Value
from connect.modules.reference.infrastructure.models import ReferenceRecordRow


class SqlRecordStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def rows(self, tenant_id: UUID, owner: str, key: str) -> list[SetupRecord]:
        found = await self._session.scalars(
            select(ReferenceRecordRow)
            .where(
                ReferenceRecordRow.tenant_id == tenant_id,
                ReferenceRecordRow.owner == owner,
                ReferenceRecordRow.key == key,
            )
            .order_by(ReferenceRecordRow.created_at, ReferenceRecordRow.id)
            .execution_options(populate_existing=True)
        )
        return [_record(row) for row in found]

    async def add(self, tenant_id: UUID, record: SetupRecord) -> None:
        self._session.add(
            ReferenceRecordRow(
                id=record.id,
                tenant_id=tenant_id,
                owner=record.owner,
                key=record.key,
                active=record.active,
                data=dict(record.values),
                created_at=record.created_at,
                created_by=record.created_by,
                updated_at=record.updated_at,
                updated_by=record.updated_by,
            )
        )
        await self._session.flush()

    async def save(self, tenant_id: UUID, record: SetupRecord) -> None:
        await self._session.execute(
            update(ReferenceRecordRow)
            .where(ReferenceRecordRow.tenant_id == tenant_id, ReferenceRecordRow.id == record.id)
            .values(
                active=record.active,
                data=dict(record.values),
                updated_at=record.updated_at,
                updated_by=record.updated_by,
            )
        )

    async def remove(self, tenant_id: UUID, record_id: UUID) -> None:
        await self._session.execute(
            delete(ReferenceRecordRow).where(
                ReferenceRecordRow.tenant_id == tenant_id, ReferenceRecordRow.id == record_id
            )
        )


def _record(row: ReferenceRecordRow) -> SetupRecord:
    return SetupRecord(
        id=row.id,
        owner=row.owner,
        key=row.key,
        active=row.active,
        values=cast(dict[str, Value], dict(row.data)),
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )

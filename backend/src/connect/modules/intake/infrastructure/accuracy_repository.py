"""An organization's accuracy switches in the tenant's database (`intake_accuracy`, t_0088)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.accuracy import AccuracySettings, accuracy_json, accuracy_of
from connect.modules.intake.infrastructure.models import IntakeAccuracyRow


class SqlAccuracy:
    """The `AccuracyStore` port on the tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> AccuracySettings | None:
        row = await self._session.get(IntakeAccuracyRow, tenant_id)
        if row is None:
            return None
        return accuracy_of(row.data, updated_at=row.updated_at, updated_by=row.updated_by)

    async def save(
        self, tenant_id: UUID, settings: AccuracySettings, *, at: datetime, by: UUID | None
    ) -> None:
        values = {"data": accuracy_json(settings), "updated_at": at, "updated_by": by}
        await self._session.execute(
            insert(IntakeAccuracyRow)
            .values(tenant_id=tenant_id, created_at=at, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

"""The organization's feature switches (`rules_feature_switches`, t_0107)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.application.list_ports import SwitchState
from connect.modules.rules.infrastructure.models import FeatureSwitchRow


class SqlFeatureSwitches:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, key: str) -> SwitchState:
        row = await self._session.scalar(
            select(FeatureSwitchRow)
            .where(FeatureSwitchRow.tenant_id == tenant_id, FeatureSwitchRow.key == key)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return SwitchState(key=key, on=False)
        return SwitchState(key=key, on=row.on, updated_at=row.updated_at, updated_by=row.updated_by)

    async def save(self, tenant_id: UUID, key: str, on: bool, by: UUID, at: datetime) -> None:
        values: dict[str, Any] = {"on": on, "updated_at": at, "updated_by": by}
        await self._session.execute(
            insert(FeatureSwitchRow)
            .values(tenant_id=tenant_id, key=key, **values)
            .on_conflict_do_update(
                index_elements=[FeatureSwitchRow.tenant_id, FeatureSwitchRow.key], set_=values
            )
        )

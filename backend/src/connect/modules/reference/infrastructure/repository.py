"""A client's own list values in the tenant's database."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reference.domain.lists import Option
from connect.modules.reference.infrastructure.models import ReferenceListRow
from connect.platform.common.time import utcnow


class SqlListStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def saved(
        self, tenant_id: UUID, owner: str | None = None
    ) -> dict[tuple[str, str], tuple[Option, ...]]:
        query = select(ReferenceListRow).where(ReferenceListRow.tenant_id == tenant_id)
        if owner is not None:
            query = query.where(ReferenceListRow.owner == owner)
        rows = await self._session.scalars(query.execution_options(populate_existing=True))
        return {
            (row.owner, row.key): tuple(
                Option(str(code), str(label), bool(active)) for code, label, active in row.options
            )
            for row in rows
        }

    async def save(self, tenant_id: UUID, owner: str, key: str, options: Sequence[Option]) -> None:
        values = {
            "options": [[option.code, option.label, option.active] for option in options],
            "updated_at": utcnow(),
        }
        await self._session.execute(
            insert(ReferenceListRow)
            .values(tenant_id=tenant_id, owner=owner, key=key, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "owner", "key"], set_=values)
        )

    async def reset(self, tenant_id: UUID, owner: str, key: str) -> None:
        await self._session.execute(
            delete(ReferenceListRow).where(
                ReferenceListRow.tenant_id == tenant_id,
                ReferenceListRow.owner == owner,
                ReferenceListRow.key == key,
            )
        )

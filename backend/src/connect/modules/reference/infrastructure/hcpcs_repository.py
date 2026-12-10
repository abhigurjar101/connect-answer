"""The HCPCS Level II codes in the tenant's database (`reference_hcpcs_codes`, t_0057)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.infrastructure.models import ReferenceHcpcsRow
from connect.platform.common.time import utcnow

_BATCH = 1000


class SqlHcpcsStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace(
        self, tenant_id: UUID, codes: Sequence[HcpcsCode], *, effective: date, source: str
    ) -> int:
        now = utcnow()
        rows: list[dict[str, Any]] = [
            {
                "tenant_id": tenant_id,
                "code": item.code,
                "short_description": item.short_description,
                "long_description": item.long_description,
                "pricing_indicator": item.pricing_indicator,
                "added_on": item.added_on,
                "effective_on": item.effective_on,
                "terminated_on": item.terminated_on,
                "file_effective": effective,
                "source": source[:500],
                "loaded_at": now,
            }
            for item in codes
        ]
        for start in range(0, len(rows), _BATCH):
            statement = insert(ReferenceHcpcsRow).values(rows[start : start + _BATCH])
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["tenant_id", "code"],
                    set_={
                        key: statement.excluded[key]
                        for key in rows[0]
                        if key not in ("tenant_id", "code")
                    },
                )
            )
        # A code the file no longer holds is no longer in force; one added by hand stays.
        await self._session.execute(
            delete(ReferenceHcpcsRow).where(
                ReferenceHcpcsRow.tenant_id == tenant_id,
                ReferenceHcpcsRow.loaded_at != now,
                ~ReferenceHcpcsRow.by_hand,
            )
        )
        return len(rows)

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        if not codes:
            return {}
        rows = await self._session.scalars(
            select(ReferenceHcpcsRow).where(
                ReferenceHcpcsRow.tenant_id == tenant_id, ReferenceHcpcsRow.code.in_(list(codes))
            )
        )
        return {
            row.code: HcpcsCode(
                code=row.code,
                short_description=row.short_description,
                long_description=row.long_description,
                pricing_indicator=row.pricing_indicator,
                added_on=row.added_on,
                effective_on=row.effective_on,
                terminated_on=row.terminated_on,
            )
            for row in rows
        }

    async def loaded(self, tenant_id: UUID) -> tuple[date, str] | None:
        row = (
            await self._session.execute(
                select(ReferenceHcpcsRow.file_effective, ReferenceHcpcsRow.source)
                .where(ReferenceHcpcsRow.tenant_id == tenant_id, ~ReferenceHcpcsRow.by_hand)
                .limit(1)
            )
        ).first()
        return None if row is None else (row[0], row[1])

    async def count(self, tenant_id: UUID) -> int:
        """How many codes the last load of CMS's file kept (codes added by hand aside)."""
        found = await self._session.scalar(
            select(func.count())
            .select_from(ReferenceHcpcsRow)
            .where(ReferenceHcpcsRow.tenant_id == tenant_id, ~ReferenceHcpcsRow.by_hand)
        )
        return int(found or 0)

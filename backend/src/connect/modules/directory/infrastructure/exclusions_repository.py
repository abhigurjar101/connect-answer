"""SQL storage for exclusion screenings (`directory_exclusion_checks`, t_0091)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, fields
from typing import Any, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.directory.domain.exclusions import (
    ExclusionCheck,
    ListedEntry,
    ListSource,
    Outcome,
)
from connect.modules.directory.infrastructure.models import DirectoryExclusionCheckRow

_ENTRY_FIELDS = frozenset(item.name for item in fields(ListedEntry))


def _entry(value: object) -> ListedEntry:
    data = cast(dict[str, Any], value) if isinstance(value, dict) else {}
    return ListedEntry(**{k: str(v) for k, v in data.items() if k in _ENTRY_FIELDS})


def _check(row: DirectoryExclusionCheckRow) -> ExclusionCheck:
    return ExclusionCheck(
        id=row.id,
        tenant_id=row.tenant_id,
        person_id=row.person_id,
        source=cast(ListSource, row.list_source),
        outcome=cast(Outcome, row.outcome),
        checked_at=row.checked_at,
        reason=row.reason,
        matches=tuple(_entry(item) for item in row.matches or []),
        list_date=row.list_date,
        checked_by=row.checked_by,
        review_item_id=row.review_item_id,
        reviews_check_id=row.reviews_check_id,
    )


class SqlExclusionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_check(self, check: ExclusionCheck) -> None:
        self._session.add(
            DirectoryExclusionCheckRow(
                id=check.id,
                tenant_id=check.tenant_id,
                person_id=check.person_id,
                list_source=check.source,
                outcome=check.outcome,
                reason=check.reason,
                matches=[asdict(item) for item in check.matches],
                list_date=check.list_date,
                checked_at=check.checked_at,
                checked_by=check.checked_by,
                review_item_id=check.review_item_id,
                reviews_check_id=check.reviews_check_id,
            )
        )
        await self._session.flush()

    async def checks(self, tenant_id: UUID, person_id: UUID) -> list[ExclusionCheck]:
        rows = await self._session.scalars(
            select(DirectoryExclusionCheckRow)
            .where(
                DirectoryExclusionCheckRow.tenant_id == tenant_id,
                DirectoryExclusionCheckRow.person_id == person_id,
            )
            .order_by(DirectoryExclusionCheckRow.checked_at.desc(), DirectoryExclusionCheckRow.id)
            .limit(200)
        )
        return [_check(row) for row in rows]

    async def get_check(self, tenant_id: UUID, check_id: UUID) -> ExclusionCheck | None:
        row = await self._session.scalar(
            select(DirectoryExclusionCheckRow).where(
                DirectoryExclusionCheckRow.tenant_id == tenant_id,
                DirectoryExclusionCheckRow.id == check_id,
            )
        )
        return None if row is None else _check(row)

    async def latest(
        self, tenant_id: UUID, person_ids: Sequence[UUID]
    ) -> dict[UUID, ExclusionCheck]:
        if not person_ids:
            return {}
        rows = await self._session.scalars(
            select(DirectoryExclusionCheckRow)
            .where(
                DirectoryExclusionCheckRow.tenant_id == tenant_id,
                DirectoryExclusionCheckRow.person_id.in_(list(person_ids)),
            )
            .order_by(
                DirectoryExclusionCheckRow.person_id,
                DirectoryExclusionCheckRow.checked_at.desc(),
            )
            .distinct(DirectoryExclusionCheckRow.person_id)
        )
        return {row.person_id: _check(row) for row in rows}

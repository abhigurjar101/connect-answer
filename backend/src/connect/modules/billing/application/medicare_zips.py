"""The organization's own Medicare ZIP codes: listing, adding, changing and switching them
off (see `domain/medicare_zips.py`)."""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.billing.domain.medicare_zips import MedicareZip, clean_medicare_zip
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


@dataclass(frozen=True, slots=True)
class ZipSearch:
    state: str = ""
    text: str = ""
    """Part of the ZIP, the region, the CBA or its name."""
    schedule_id: UUID | None = None
    include_inactive: bool = True
    limit: int = 50
    offset: int = 0


class MedicareZipStore(Protocol):
    async def search(
        self, tenant_id: UUID, search: ZipSearch
    ) -> tuple[builtins.list[MedicareZip], int]: ...

    async def get(self, tenant_id: UUID, zip_id: UUID) -> MedicareZip | None: ...

    async def same(self, tenant_id: UUID, row: MedicareZip) -> MedicareZip | None:
        """Another active row for the same ZIP and schedule, or None."""
        ...

    async def save(self, row: MedicareZip) -> None:
        """Add the row, or change the one with its id."""
        ...


class MedicareZipService:
    def __init__(self, store: MedicareZipStore, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def search(
        self, tenant_id: UUID, search: ZipSearch
    ) -> tuple[builtins.list[MedicareZip], int]:
        return await self._store.search(
            tenant_id,
            replace(
                search,
                state=search.state.strip().upper()[:2],
                text=" ".join(search.text.split())[:60],
                limit=max(1, min(search.limit, MAX_PAGE)),
                offset=max(0, search.offset),
            ),
        )

    async def add(self, tenant_id: UUID, by: UUID, row: MedicareZip) -> MedicareZip:
        now = self._now()
        added = clean_medicare_zip(
            replace(
                row,
                id=uuid4(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                active=True,
            )
        )
        await self._refuse_twice(added)
        await self._store.save(added)
        return added

    async def change(
        self, tenant_id: UUID, by: UUID, zip_id: UUID, row: MedicareZip
    ) -> MedicareZip:
        before = await self._store.get(tenant_id, zip_id)
        if before is None:
            raise NotFoundError("that Medicare ZIP code is not in your list")
        changed = clean_medicare_zip(
            replace(
                row,
                id=before.id,
                tenant_id=tenant_id,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        if changed.active:
            await self._refuse_twice(changed)
        await self._store.save(changed)
        return changed

    async def _refuse_twice(self, row: MedicareZip) -> None:
        other = await self._store.same(row.tenant_id, row)
        if other is not None and other.id != row.id:
            raise ConflictError(f"ZIP code {row.zip} is already in the list for this schedule")

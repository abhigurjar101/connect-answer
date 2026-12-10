"""The billing code crosswalk: listing, adding and changing a row, and the "code changed for
this date" warning (t_0095). Who may change it is decided by the route
(`reference.lists.change`). A row is switched off, never deleted."""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.reference.domain.crosswalk import (
    CodeChange,
    CodeWarning,
    check_overlap,
    clean_change,
    code_warnings,
)
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow


class CrosswalkStore(Protocol):
    async def changes(
        self, tenant_id: UUID, *, codes: Sequence[str] = ()
    ) -> builtins.list[CodeChange]:
        """Every row, or those whose old or new code is one of `codes`."""
        ...

    async def get(self, tenant_id: UUID, change_id: UUID) -> CodeChange | None: ...

    async def add(self, change: CodeChange) -> None: ...

    async def save(self, change: CodeChange) -> None: ...


class Crosswalk:
    def __init__(
        self,
        store: CrosswalkStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._now = now
        self._new_id = new_id

    async def changes(self, tenant_id: UUID, *, code: str = "") -> list[CodeChange]:
        wanted = "".join(code.split()).upper()
        found = await self._store.changes(tenant_id, codes=(wanted,) if wanted else ())
        return sorted(found, key=lambda c: (c.old_code, c.effective_from, c.new_code))

    async def add(self, tenant_id: UUID, by: UUID | None, change: CodeChange) -> CodeChange:
        now = self._now()
        cleaned = clean_change(
            replace(
                change,
                id=self._new_id(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        )
        check_overlap(cleaned, await self._store.changes(tenant_id, codes=(cleaned.old_code,)))
        await self._store.add(cleaned)
        return cleaned

    async def change(
        self, tenant_id: UUID, by: UUID, change_id: UUID, change: CodeChange
    ) -> CodeChange:
        """Its dates, codes, note and whether it is active; where it came from stays."""
        before = await self._store.get(tenant_id, change_id)
        if before is None or before.tenant_id != tenant_id:
            raise NotFoundError("that code change is not in the crosswalk")
        cleaned = clean_change(
            replace(
                change,
                id=before.id,
                tenant_id=tenant_id,
                source=before.source,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        check_overlap(cleaned, await self._store.changes(tenant_id, codes=(cleaned.old_code,)))
        await self._store.save(cleaned)
        return cleaned

    async def warnings(self, tenant_id: UUID, codes: Sequence[str], day: date) -> list[CodeWarning]:
        """The warnings for codes billed on a date of service. Read only."""
        wanted = tuple(dict.fromkeys("".join(c.split()).upper() for c in codes if c.strip()))
        if not wanted:
            return []
        changes = await self._store.changes(tenant_id, codes=wanted)
        found: list[CodeWarning] = []
        for code in wanted:
            found += code_warnings(code, day, changes)
        return found

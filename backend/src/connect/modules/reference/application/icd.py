"""The ICD-10-CM lookup: searching by code or words, reading codes, and loading CMS's file.
Until a file is loaded, the starting list answers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.reference.domain.icd import (
    MAX_RESULTS,
    STARTER,
    IcdCode,
    bare,
    dotted,
    search_starter,
)
from connect.platform.common.errors import ValidationError


class IcdStore(Protocol):
    async def count(self, tenant_id: UUID) -> int: ...

    async def search(self, tenant_id: UUID, query: str, limit: int) -> list[IcdCode]: ...

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, IcdCode]:
        """By the dotted code."""
        ...

    async def replace(self, tenant_id: UUID, codes: Sequence[IcdCode], *, source: str) -> int: ...

    async def last_source(self, tenant_id: UUID) -> str | None:
        """The source of the last load of CMS's file, or None before any."""
        ...


@dataclass(frozen=True, slots=True)
class IcdLoad:
    kept: int
    skipped: bool
    """True when this organization already had this file: nothing was written."""


class IcdLookup:
    def __init__(self, store: IcdStore) -> None:
        self._store = store

    async def loaded(self, tenant_id: UUID) -> int:
        """How many codes the last load kept; 0 before any (the starting list answers)."""
        return await self._store.count(tenant_id)

    async def search(self, tenant_id: UUID, query: str, limit: int = 20) -> list[IcdCode]:
        wanted = max(1, min(limit, MAX_RESULTS))
        if len(query) > 80:
            raise ValidationError("search with at most 80 characters")
        if await self._store.count(tenant_id) == 0:
            # Before a file is loaded: the starting list, then codes added by hand.
            starter = search_starter(query, wanted)
            known = {c.code for c in starter}
            own = [
                c for c in await self._store.search(tenant_id, query, wanted) if c.code not in known
            ]
            return (starter + own)[:wanted]
        return await self._store.search(tenant_id, query, wanted)

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, IcdCode]:
        """The codes among these that are known, by the dotted code."""
        wanted = list(dict.fromkeys(dotted(c) for c in codes if bare(c)))[:500]
        if not wanted:
            return {}
        if await self._store.count(tenant_id) == 0:
            own = await self._store.codes(tenant_id, wanted)
            return {c.code: c for c in STARTER if c.code in wanted} | own
        return await self._store.codes(tenant_id, wanted)

    async def load(self, tenant_id: UUID, codes: Sequence[IcdCode], *, source: str) -> int:
        """Keep exactly the codes of one file. A file with no code is refused: it would
        empty the lookup."""
        if not codes:
            raise ValidationError("the file held no ICD-10-CM codes")
        return await self._store.replace(tenant_id, codes, source=source[:200])

    async def refresh(self, tenant_id: UUID, codes: Sequence[IcdCode], *, source: str) -> IcdLoad:
        """The scheduled refresh: keep the codes of one file, unless this organization
        already has the same file (the same source), which writes nothing."""
        if not codes:
            raise ValidationError("the file held no ICD-10-CM codes")
        if await self._store.last_source(tenant_id) == source[:200]:
            return IcdLoad(0, True)
        return IcdLoad(await self.load(tenant_id, codes, source=source), False)

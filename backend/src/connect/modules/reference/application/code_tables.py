"""The HCPCS and ICD-10 code tables: listing them with the organization's own fields, and
saving a code by hand (see `domain/code_tables.py`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.reference.domain.code_tables import (
    HcpcsEntry,
    IcdEntry,
    clean_hcpcs,
    clean_hcpcs_code,
    clean_icd,
    clean_icd_code,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
Status = Literal["", "active", "inactive"]


@dataclass(frozen=True, slots=True)
class CodeSearch:
    code: str = ""
    """The start of a code."""
    text: str = ""
    """Words of a description."""
    status: Status = ""
    penalty: bool | None = None
    limit: int = 50
    offset: int = 0


class CodeTableStore(Protocol):
    async def hcpcs(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[HcpcsEntry], int]: ...

    async def hcpcs_entry(self, tenant_id: UUID, code: str) -> HcpcsEntry | None: ...

    async def save_hcpcs(self, tenant_id: UUID, entry: HcpcsEntry) -> None:
        """Add the code by hand, or change the organization's fields and wording of a kept
        one."""
        ...

    async def icd(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[IcdEntry], int]: ...

    async def icd_entry(self, tenant_id: UUID, code: str) -> IcdEntry | None: ...

    async def save_icd(self, tenant_id: UUID, entry: IcdEntry) -> None: ...


def _search(search: CodeSearch) -> CodeSearch:
    return replace(
        search,
        code="".join(search.code.split()).upper()[:10],
        text=" ".join(search.text.split())[:80],
        limit=max(1, min(search.limit, MAX_PAGE)),
        offset=max(0, search.offset),
    )


class CodeTables:
    def __init__(self, store: CodeTableStore, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def hcpcs(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[HcpcsEntry], int]:
        return await self._store.hcpcs(tenant_id, _search(search))

    async def save_hcpcs(self, tenant_id: UUID, by: UUID, entry: HcpcsEntry) -> HcpcsEntry:
        """A code not kept yet is added by hand; a kept code takes the organization's
        fields and the wording given."""
        code = clean_hcpcs_code(entry.code)
        before = await self._store.hcpcs_entry(tenant_id, code)
        saved = clean_hcpcs(
            replace(
                entry,
                code=code,
                by_hand=before.by_hand if before else True,
                pricing_indicator=before.pricing_indicator if before else "",
                terminated_on=before.terminated_on if before else None,
                created_at=before.created_at if before and before.created_at else self._now(),
                created_by=before.created_by if before else by,
            )
        )
        await self._store.save_hcpcs(tenant_id, saved)
        return saved

    async def icd(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[IcdEntry], int]:
        return await self._store.icd(tenant_id, _search(search))

    async def save_icd(self, tenant_id: UUID, by: UUID, entry: IcdEntry) -> IcdEntry:
        code = clean_icd_code(entry.code)
        before = await self._store.icd_entry(tenant_id, code)
        saved = clean_icd(
            replace(
                entry,
                code=code,
                by_hand=before.by_hand if before else True,
                created_at=before.created_at if before and before.created_at else self._now(),
                created_by=before.created_by if before else by,
            )
        )
        await self._store.save_icd(tenant_id, saved)
        return saved

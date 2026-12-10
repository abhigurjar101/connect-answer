"""In-memory storage for reference tests, and for any module's tests that need lists."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.domain.lists import Option


class MemoryListStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str, str], tuple[Option, ...]] = {}

    async def saved(
        self, tenant_id: UUID, owner: str | None = None
    ) -> dict[tuple[str, str], tuple[Option, ...]]:
        return {
            (found_owner, key): options
            for (tenant, found_owner, key), options in self.rows.items()
            if tenant == tenant_id and owner in (None, found_owner)
        }

    async def save(self, tenant_id: UUID, owner: str, key: str, options: Sequence[Option]) -> None:
        self.rows[(tenant_id, owner, key)] = tuple(options)

    async def reset(self, tenant_id: UUID, owner: str, key: str) -> None:
        self.rows.pop((tenant_id, owner, key), None)


class MemoryHcpcsStore:
    """HCPCS codes kept in memory, for any module's tests that read them."""

    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str], HcpcsCode] = {}
        self.loads: dict[UUID, tuple[date, str]] = {}

    async def replace(
        self, tenant_id: UUID, codes: Sequence[HcpcsCode], *, effective: date, source: str
    ) -> int:
        for key in [key for key in self.rows if key[0] == tenant_id]:
            del self.rows[key]
        for item in codes:
            self.rows[(tenant_id, item.code)] = item
        self.loads[tenant_id] = (effective, source)
        return len(codes)

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        return {c: self.rows[(tenant_id, c)] for c in codes if (tenant_id, c) in self.rows}

    async def loaded(self, tenant_id: UUID) -> tuple[date, str] | None:
        return self.loads.get(tenant_id)

"""The HCPCS Level II codes from CMS's quarterly file: loading them, and reading them by
code. Intake and billing read them through their own ports, which the hosts wire here."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from connect.modules.reference.domain.hcpcs import CODE, HcpcsCode

MAX_ASKED = 500
"""Codes read in one call, at most."""


class HcpcsStore(Protocol):
    async def replace(
        self, tenant_id: UUID, codes: Sequence[HcpcsCode], *, effective: date, source: str
    ) -> int:
        """Keep exactly these codes: add or update each, remove the ones not in the file.
        Returns how many are kept."""
        ...

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        """The kept codes among these, by code."""
        ...

    async def loaded(self, tenant_id: UUID) -> tuple[date, str] | None:
        """The effective date and source of the last load, or None before any."""
        ...


@dataclass(frozen=True, slots=True)
class HcpcsLoad:
    kept: int
    skipped: bool
    """True when this organization already had this file: nothing was written."""


class HcpcsReference:
    def __init__(self, store: HcpcsStore) -> None:
        self._store = store

    async def load(
        self, tenant_id: UUID, codes: Sequence[HcpcsCode], *, effective: date, source: str
    ) -> HcpcsLoad:
        """Keep the codes of one file. The same file (effective date and source) loaded
        again writes nothing. A file with no codes is refused: it would empty the list."""
        if not codes:
            raise ValueError("the HCPCS file held no codes in force")
        if await self._store.loaded(tenant_id) == (effective, source):
            return HcpcsLoad(0, True)
        kept = await self._store.replace(tenant_id, codes, effective=effective, source=source)
        return HcpcsLoad(kept, False)

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        wanted = list(
            dict.fromkeys(c.strip().upper() for c in codes if CODE.match(c.strip().upper()))
        )
        if not wanted:
            return {}
        return await self._store.codes(tenant_id, wanted[:MAX_ASKED])

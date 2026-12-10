"""What the work queue does when the `contacts` module merges one person into another: the
notes, tasks and items on the merged contact now name the one kept. The host adds this to
the modules contacts tells of a merge, in the same transaction."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

CONTACT = "contact"
"""How a contact is named as the record of a note, task or item."""


class Repoints(Protocol):
    async def repoint(
        self, tenant_id: UUID, record_type: str, from_id: UUID, to_id: UUID
    ) -> None: ...


class FollowContactMerges:
    def __init__(self, store: Repoints) -> None:
        self._store = store

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._store.repoint(tenant_id, CONTACT, merged_id, kept_id)

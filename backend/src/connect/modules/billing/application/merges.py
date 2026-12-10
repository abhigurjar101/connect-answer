"""What billing does when the `contacts` module merges one person into another: the charges,
rentals, claims and payments of the merged contact, and its write-off items, statement
details and prints, facility invoice lines and balance reminders, now name the one kept,
so the patient's balance follows. Ledger rows keep the contact they were written for. The
host adds this to the modules contacts tells of a merge, in the same transaction."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID


class Repoints(Protocol):
    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None: ...


class FollowContactMerges:
    def __init__(self, store: Repoints) -> None:
        self._store = store

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._store.repoint_contact(tenant_id, merged_id, kept_id)

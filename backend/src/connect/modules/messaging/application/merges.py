"""Told by `contacts` when one contact is merged into another: the messages of the merged
contact now name the one kept."""

from __future__ import annotations

from uuid import UUID

from connect.modules.messaging.application.ports import MessagingStore


class FollowContactMerges:
    def __init__(self, store: MessagingStore) -> None:
        self._store = store

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._store.repoint(tenant_id, merged_id, kept_id)

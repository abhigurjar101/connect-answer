"""What orders does when the `contacts` module merges one person into another: the merged
person's orders now name the one kept. The host adds this to the modules contacts tells of
a merge, in the same transaction."""

from __future__ import annotations

from uuid import UUID

from connect.modules.orders.application.ports import OrderStore


class FollowContactMerges:
    def __init__(self, orders: OrderStore) -> None:
        self._orders = orders

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._orders.repoint(tenant_id, merged_id, kept_id)

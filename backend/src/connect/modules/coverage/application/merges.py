"""What coverage does when the `contacts` module merges one person into another: the merged
person's policies and eligibility results now name the one kept. The host adds this to
the modules contacts tells of a merge, in the same transaction."""

from __future__ import annotations

from uuid import UUID

from connect.modules.coverage.application.ports import PolicyStore, ResultStore


class FollowContactMerges:
    def __init__(self, policies: PolicyStore, results: ResultStore) -> None:
        self._policies = policies
        self._results = results

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._policies.repoint(tenant_id, merged_id, kept_id)
        await self._results.repoint(tenant_id, merged_id, kept_id)

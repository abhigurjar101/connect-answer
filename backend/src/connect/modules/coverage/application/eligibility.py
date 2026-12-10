"""The eligibility results: keeping the result of a check, reading them back, recording a
phone verification for a policy, and voiding one entered by mistake.

The check itself is made by the asking module through the `EligibilityCheck` integration
port; this service keeps what came back. A result is never changed once kept.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.coverage.application.ports import PolicyStore, ResultStore
from connect.modules.coverage.domain.eligibility import EligibilityResult, clean_phone_result
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class EligibilityService:
    def __init__(
        self,
        store: ResultStore,
        policies: PolicyStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._policies = policies
        self._now = now
        self._new_id = new_id

    async def record(self, result: EligibilityResult) -> None:
        """Keep a check's result as the asking module made it."""
        await self._store.add(result)

    async def get(self, tenant_id: UUID, result_id: UUID) -> EligibilityResult | None:
        return await self._store.get(tenant_id, result_id)

    async def get_many(
        self, tenant_id: UUID, result_ids: Sequence[UUID]
    ) -> list[EligibilityResult]:
        return await self._store.get_many(tenant_id, list(dict.fromkeys(result_ids)))

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        include_voided: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[EligibilityResult], int]:
        return await self._store.page(
            tenant_id,
            contact_id=contact_id,
            policy_id=policy_id,
            include_voided=include_voided,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def add_phone(
        self, tenant_id: UUID, by: UUID, policy_id: UUID, result: EligibilityResult
    ) -> EligibilityResult:
        """A person called the payer about one of the client's policies and records what
        it said."""
        policy = await self._policies.get(tenant_id, policy_id)
        if policy is None:
            raise NotFoundError("that policy is not in your records")
        now = self._now()
        cleaned = clean_phone_result(
            replace(
                result,
                id=self._new_id(),
                tenant_id=tenant_id,
                payer_id=policy.payer_id,
                contact_id=policy.contact_id,
                policy_id=policy.id,
                checked_at=now,
                recorded_by=by,
                recorded_at=now,
                asked_for_type="",
                asked_for_id=None,
                voided=False,
                legacy_id=None,
            ),
            now.date(),
        )
        await self._store.add(cleaned)
        return cleaned

    async def void(self, tenant_id: UUID, result_id: UUID) -> EligibilityResult:
        found = await self._store.get(tenant_id, result_id)
        if found is None:
            raise NotFoundError("that eligibility result is not in your records")
        await self._store.void(tenant_id, result_id)
        return replace(found, voided=True)

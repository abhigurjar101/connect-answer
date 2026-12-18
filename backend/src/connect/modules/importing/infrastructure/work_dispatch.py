"""Outbox-based work dispatcher for async universal import jobs."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.models import OutboxRow

IMPORT_ANALYZE_REQUESTED = "importing.analyze.requested"
IMPORT_COMMIT_REQUESTED = "importing.commit.requested"


class OutboxWorkDispatcher:
    """Queues analyze/commit work in the tenant's transactional outbox."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def dispatch_analyze(self, *, tenant_id: UUID, job_id: UUID) -> None:
        self._session.add(
            OutboxRow(
                id=new_id(),
                tenant_id=tenant_id,
                event_type=IMPORT_ANALYZE_REQUESTED,
                payload={"tenant_id": str(tenant_id), "job_id": str(job_id)},
                occurred_at=utcnow(),
            )
        )
        await self._session.flush()

    async def dispatch_commit(
        self, *, tenant_id: UUID, job_id: UUID, retry_only: bool = False, offset: int = 0
    ) -> None:
        self._session.add(
            OutboxRow(
                id=new_id(),
                tenant_id=tenant_id,
                event_type=IMPORT_COMMIT_REQUESTED,
                payload={
                    "tenant_id": str(tenant_id),
                    "job_id": str(job_id),
                    "retry_only": retry_only,
                    "offset": offset,
                },
                occurred_at=utcnow(),
            )
        )
        await self._session.flush()

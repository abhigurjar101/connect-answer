"""Composition root for the work queue routes.

The host builds one `WorkQueueRuntime` per process. It says how to build the work queue
service on a tenant's session, with its lists, the organization's people and the modules
that settle their own items wired, so this module imports no other module but
`reference`'s types.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workqueue.application.organize import WorkOrganizer
from connect.modules.workqueue.application.rotation import RotationService
from connect.modules.workqueue.application.service import WorkQueueService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class WorkQueueRuntime:
    # The work queue on a tenant's session, with what it reads from other modules.
    service: Callable[[AsyncSession], WorkQueueService]
    # Comments, reasons per type, buckets, queues, shifts and reminders.
    organizer: Callable[[AsyncSession], WorkOrganizer] | None = None
    # Automatic assignment by shift, with the modules whose queues take it.
    rotation: Callable[[AsyncSession], RotationService] | None = None


@dataclass(frozen=True, slots=True)
class WorkQueueClient:
    """The work queue for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    work: WorkQueueService
    organize: WorkOrganizer | None = None
    rotation: RotationService | None = None

    @property
    def rotations(self) -> RotationService:
        if self.rotation is None:
            raise ServiceUnavailableError("automatic assignment is not configured")
        return self.rotation


def get_workqueue_runtime(request: Request) -> WorkQueueRuntime:
    runtime = getattr(request.app.state, "workqueue", None)
    if not isinstance(runtime, WorkQueueRuntime):
        raise ServiceUnavailableError("the work queue is not configured")
    return runtime


async def get_workqueue(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[WorkQueueRuntime, Depends(get_workqueue_runtime)],
) -> AsyncIterator[WorkQueueClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the work queue")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield WorkQueueClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                work=runtime.service(session),
                organize=runtime.organizer(session) if runtime.organizer else None,
                rotation=runtime.rotation(session) if runtime.rotation is not None else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

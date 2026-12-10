"""Composition root for the workflow routes.

The host builds one `WorkflowsRuntime` per process. It says how to build the workflow
service on a tenant's session, with every module's record kinds, checks and movers, so this
module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workflows.application.messages import StageMessageService
from connect.modules.workflows.application.service import WorkflowService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import WORKFLOWS_APPROVE, Level
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class WorkflowsRuntime:
    # The workflow service on a tenant's session, with every module's record kinds.
    service: Callable[[AsyncSession], WorkflowService]
    # Stage messages on a tenant's session, sending through this environment's provider.
    messages: Callable[[AsyncSession], StageMessageService] | None = None


@dataclass(frozen=True, slots=True)
class WorkflowsClient:
    """Workflows for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    workflows: WorkflowService
    messages: StageMessageService | None = None
    may_automate: bool = False
    """Holds `workflows.approve`: may make a stage rule send automatically."""

    @property
    def stage_messages(self) -> StageMessageService:
        if self.messages is None:
            raise ServiceUnavailableError("stage messages are not configured")
        return self.messages


def get_workflows_runtime(request: Request) -> WorkflowsRuntime:
    runtime = getattr(request.app.state, "workflows", None)
    if not isinstance(runtime, WorkflowsRuntime):
        raise ServiceUnavailableError("workflows are not configured")
    return runtime


async def get_workflows(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[WorkflowsRuntime, Depends(get_workflows_runtime)],
) -> AsyncIterator[WorkflowsClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use workflows")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            approve = await granted_level(session, principal.user_id, WORKFLOWS_APPROVE)
            yield WorkflowsClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                workflows=runtime.service(session),
                messages=runtime.messages(session) if runtime.messages is not None else None,
                may_automate=approve >= Level.WRITE,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

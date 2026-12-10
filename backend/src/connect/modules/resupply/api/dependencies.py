"""Composition root for the resupply routes.

The host builds one `ResupplyRuntime` per process. It says how to build the resupply
service on a tenant's session, with contacts, orders, coverage, rules, the equipment's
state, messaging and the work queue wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.resupply.application.service import ResupplyService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ResupplyRuntime:
    service: Callable[[AsyncSession], ResupplyService]


@dataclass(frozen=True, slots=True)
class ResupplyClient:
    """Resupply for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    resupply: ResupplyService


def get_resupply_runtime(request: Request) -> ResupplyRuntime:
    runtime = getattr(request.app.state, "resupply", None)
    if not isinstance(runtime, ResupplyRuntime):
        raise ServiceUnavailableError("resupply is not configured")
    return runtime


async def get_resupply(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ResupplyRuntime, Depends(get_resupply_runtime)],
) -> AsyncIterator[ResupplyClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use resupply")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ResupplyClient(
                tenant_id=tenant_id, user_id=principal.user_id, resupply=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

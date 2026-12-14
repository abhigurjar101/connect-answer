"""Composition root for the fulfilment routes (scans, scan settings, candidate masks).

The host builds one `FulfilmentRuntime` per process (`composition/orders/fulfilment.py`): how to
build the fulfilment service on a tenant's session, with inventory, the knowledge library, documents
and the outbox wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.application.fulfilment import FulfilmentService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class FulfilmentRuntime:
    service: Callable[[AsyncSession], FulfilmentService]


@dataclass(frozen=True, slots=True)
class FulfilmentClient:
    """Fulfilment for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    service: FulfilmentService


def get_fulfilment_runtime(request: Request) -> FulfilmentRuntime:
    runtime = getattr(request.app.state, "fulfilment", None)
    if not isinstance(runtime, FulfilmentRuntime):
        raise ServiceUnavailableError("fulfilment is not configured")
    return runtime


async def get_fulfilment(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[FulfilmentRuntime, Depends(get_fulfilment_runtime)],
) -> AsyncIterator[FulfilmentClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use fulfilment")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield FulfilmentClient(
                tenant_id=tenant_id, user_id=principal.user_id, service=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

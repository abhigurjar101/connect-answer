"""Composition root for the inventory routes.

The host builds one `InventoryRuntime` per process. It says how to build the inventory
service on a tenant's session, with the branches and the work queue wired, so this module
imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.inventory.application.service import InventoryService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class InventoryRuntime:
    service: Callable[[AsyncSession], InventoryService]


@dataclass(frozen=True, slots=True)
class InventoryClient:
    """Inventory for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    inventory: InventoryService


def get_inventory_runtime(request: Request) -> InventoryRuntime:
    runtime = getattr(request.app.state, "inventory", None)
    if not isinstance(runtime, InventoryRuntime):
        raise ServiceUnavailableError("inventory is not configured")
    return runtime


async def get_inventory(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[InventoryRuntime, Depends(get_inventory_runtime)],
) -> AsyncIterator[InventoryClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use inventory")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield InventoryClient(
                tenant_id=tenant_id, user_id=principal.user_id, inventory=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

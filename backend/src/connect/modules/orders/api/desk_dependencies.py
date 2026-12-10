"""Composition root for the order desk routes (t_0079). The host builds one
`OrderDeskRuntime` per process; it says how to build the desk on a tenant's session with
billing, workqueue, messaging, inventory, contacts and the AI wired."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.application.desk import OrderDeskService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class OrderDeskRuntime:
    desk: Callable[[AsyncSession], OrderDeskService]


@dataclass(frozen=True, slots=True)
class OrderDeskClient:
    tenant_id: UUID
    user_id: UUID
    desk: OrderDeskService


def get_order_desk_runtime(request: Request) -> OrderDeskRuntime:
    runtime = getattr(request.app.state, "order_desk", None)
    if not isinstance(runtime, OrderDeskRuntime):
        raise ServiceUnavailableError("the order desk is not configured")
    return runtime


async def get_order_desk(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[OrderDeskRuntime, Depends(get_order_desk_runtime)],
) -> AsyncIterator[OrderDeskClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use orders")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield OrderDeskClient(tenant_id, principal.user_id, runtime.desk(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise

"""Composition root for the order type, CMN and Rx draft routes.

The host builds one `OrderTypesRuntime` per process: how to build the type setup and the
CMN tools on a tenant's session, with documents, messaging, contacts and e-prescribing
wired, so this module imports no other module but `reference`'s types.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.application.cmn import CmnService
from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.application.type_profiles import TypeImportService, TypeProfileService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class OrderTypesRuntime:
    types: Callable[[AsyncSession], OrderTypeService]
    cmn: Callable[[AsyncSession], CmnService]
    profiles: Callable[[AsyncSession], TypeProfileService] | None = None
    imports: Callable[[AsyncSession], TypeImportService] | None = None


@dataclass(frozen=True, slots=True)
class OrderTypesClient:
    tenant_id: UUID
    user_id: UUID
    types: OrderTypeService
    cmn: CmnService
    profile_service: TypeProfileService | None = None
    import_service: TypeImportService | None = None

    @property
    def profiles(self) -> TypeProfileService:
        if self.profile_service is None:
            raise ServiceUnavailableError("order type profiles are not configured")
        return self.profile_service

    @property
    def imports(self) -> TypeImportService:
        if self.import_service is None:
            raise ServiceUnavailableError("loaded order type drafts are not configured")
        return self.import_service


def get_order_types_runtime(request: Request) -> OrderTypesRuntime:
    runtime = getattr(request.app.state, "order_types", None)
    if not isinstance(runtime, OrderTypesRuntime):
        raise ServiceUnavailableError("order type setup is not configured")
    return runtime


async def get_order_types(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[OrderTypesRuntime, Depends(get_order_types_runtime)],
) -> AsyncIterator[OrderTypesClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use orders")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield OrderTypesClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                types=runtime.types(session),
                cmn=runtime.cmn(session),
                profile_service=runtime.profiles(session) if runtime.profiles else None,
                import_service=runtime.imports(session) if runtime.imports else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

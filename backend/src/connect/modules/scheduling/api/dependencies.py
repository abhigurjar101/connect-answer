"""Composition root for the scheduling routes.

The host builds one `SchedulingRuntime` per process. It says how to build the scheduling
service on a tenant's session, with the branches, messaging and the work queue wired, so
this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.scheduling.application.holidays import HolidayRules
from connect.modules.scheduling.application.routes import RouteService
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.infrastructure.holidays import SqlHolidayStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class SchedulingRuntime:
    service: Callable[[AsyncSession], SchedulingService]
    routes: Callable[[AsyncSession, SchedulingService], RouteService] | None = None
    """Routes on the same session and scheduling. None: routes are not configured."""


@dataclass(frozen=True, slots=True)
class SchedulingClient:
    """Scheduling for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    scheduling: SchedulingService
    routes: RouteService | None = None
    holidays: HolidayRules | None = None
    """Holiday rules on the same session and scheduling."""

    def need_holidays(self) -> HolidayRules:
        if self.holidays is None:
            raise ServiceUnavailableError("holidays are not configured")
        return self.holidays

    def need_routes(self) -> RouteService:
        if self.routes is None:
            raise ServiceUnavailableError("routes are not configured")
        return self.routes


def get_scheduling_runtime(request: Request) -> SchedulingRuntime:
    runtime = getattr(request.app.state, "scheduling", None)
    if not isinstance(runtime, SchedulingRuntime):
        raise ServiceUnavailableError("scheduling is not configured")
    return runtime


async def get_scheduling(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[SchedulingRuntime, Depends(get_scheduling_runtime)],
) -> AsyncIterator[SchedulingClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use scheduling")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            scheduling = runtime.service(session)
            yield SchedulingClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                scheduling=scheduling,
                routes=runtime.routes(session, scheduling) if runtime.routes else None,
                holidays=HolidayRules(SqlHolidayStore(session), scheduling),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

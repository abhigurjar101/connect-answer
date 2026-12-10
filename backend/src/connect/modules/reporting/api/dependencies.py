"""Composition root for the reporting routes.

The host builds one `ReportingRuntime` per process. It says how to build the reporting
service on a tenant's session, with every module's report definitions gathered there,
so this module imports no other module. The person's grants are read once per request
from the organization's own database, so each report's own permission can be checked.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import BiReports, SmartenBi
from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.modules.reporting.application.trends import ReportingTrends
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_codes
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ReportingRuntime:
    service: Callable[[AsyncSession], ReportingService]
    trends: Callable[[AsyncSession, ReportingService], ReportingTrends] | None = None
    # Power BI reports to embed (final parity). None: not set up.
    bi: BiReports | None = None
    # The owner's Smarten BI server (the old UI's BI setup). None: not set up.
    smarten: SmartenBi | None = None


@dataclass(frozen=True, slots=True)
class ReportingClient:
    """Reporting for one signed-in person of one organization."""

    tenant_id: UUID
    viewer: Viewer
    reporting: ReportingService
    trends: ReportingTrends | None = None
    bi: BiReports | None = None
    smarten: SmartenBi | None = None


def get_reporting_runtime(request: Request) -> ReportingRuntime:
    runtime = getattr(request.app.state, "reporting", None)
    if not isinstance(runtime, ReportingRuntime):
        raise ServiceUnavailableError("reporting is not configured")
    return runtime


async def get_reporting(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ReportingRuntime, Depends(get_reporting_runtime)],
) -> AsyncIterator[ReportingClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use reports")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            viewer = Viewer(principal.user_id, await granted_codes(session, principal.user_id))
            service = runtime.service(session)
            yield ReportingClient(
                tenant_id=tenant_id,
                viewer=viewer,
                reporting=service,
                trends=runtime.trends(session, service) if runtime.trends else None,
                bi=runtime.bi,
                smarten=runtime.smarten,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

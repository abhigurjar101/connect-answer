"""Composition root for the CRM routes.

The host builds one `CrmRuntime` per process. It says how to build the CRM service on a
tenant's session, with the directory, the organization's people, orders, the work queue
and scheduling wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.crm.application.details import CrmDetails
from connect.modules.crm.application.opportunities import CrmOpportunities
from connect.modules.crm.application.ports import TeamScope
from connect.modules.crm.application.service import CrmService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import CRM_ALL_ACCOUNTS, Level
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class CrmRuntime:
    service: Callable[[AsyncSession], CrmService]
    # Whose work a person sees through their teams (C9); None sees every account.
    team_scope: Callable[[AsyncSession], TeamScope] | None = None
    # Opportunities, task comments, check-ins and the map, over the same CRM service.
    opportunities: Callable[[AsyncSession, CrmService], CrmOpportunities] | None = None
    # An opportunity's and a CRM task's plain stored details (the old forms' extra fields).
    details: Callable[[AsyncSession, CrmService, CrmOpportunities], CrmDetails] | None = None


@dataclass(frozen=True, slots=True)
class CrmClient:
    """The CRM for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    crm: CrmService
    opportunities: CrmOpportunities | None = None
    details: CrmDetails | None = None

    @property
    def deals(self) -> CrmOpportunities:
        if self.opportunities is None:
            raise ServiceUnavailableError("opportunities are not configured")
        return self.opportunities

    @property
    def extras(self) -> CrmDetails:
        if self.details is None:
            raise ServiceUnavailableError("CRM details are not configured")
        return self.details


def get_crm_runtime(request: Request) -> CrmRuntime:
    runtime = getattr(request.app.state, "crm", None)
    if not isinstance(runtime, CrmRuntime):
        raise ServiceUnavailableError("crm is not configured")
    return runtime


async def get_crm(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[CrmRuntime, Depends(get_crm_runtime)],
) -> AsyncIterator[CrmClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the CRM")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            crm = runtime.service(session)
            # Team scope (C9): without `crm.accounts.all`, a person sees the accounts,
            # activities and visit plans of their own teams only.
            if (
                runtime.team_scope is not None
                and await granted_level(session, principal.user_id, CRM_ALL_ACCOUNTS) < Level.READ
            ):
                crm.limit_to(
                    await runtime.team_scope(session).people_in_view(tenant_id, principal.user_id)
                )
            deals = (
                runtime.opportunities(session, crm) if runtime.opportunities is not None else None
            )
            yield CrmClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                crm=crm,
                opportunities=deals,
                details=runtime.details(session, crm, deals)
                if runtime.details is not None and deals is not None
                else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

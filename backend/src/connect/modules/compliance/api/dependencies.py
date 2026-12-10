"""Composition root for the compliance routes.

The host builds one `ComplianceRuntime` per process. It says how to build the compliance
service on a tenant's session, with contacts, orders, inventory, coverage, rules, the device
maker's system, messaging and the work queue wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.compliance.application.service import ComplianceService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ComplianceRuntime:
    service: Callable[[AsyncSession], ComplianceService]


@dataclass(frozen=True, slots=True)
class ComplianceClient:
    """Compliance for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    compliance: ComplianceService


def get_compliance_runtime(request: Request) -> ComplianceRuntime:
    runtime = getattr(request.app.state, "compliance", None)
    if not isinstance(runtime, ComplianceRuntime):
        raise ServiceUnavailableError("compliance is not configured")
    return runtime


async def get_compliance(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ComplianceRuntime, Depends(get_compliance_runtime)],
) -> AsyncIterator[ComplianceClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use compliance")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ComplianceClient(
                tenant_id=tenant_id, user_id=principal.user_id, compliance=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

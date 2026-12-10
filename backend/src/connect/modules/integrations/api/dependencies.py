"""Composition root for the integrations routes.

The host builds one `IntegrationRuntime` per process. It says how to build the integrations
service on a tenant's session, with contacts, orders, documents, coverage, the work queue
and the partner feeds wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.integrations.application.service import IntegrationService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class IntegrationRuntime:
    service: Callable[[AsyncSession], IntegrationService]
    inbound_tokens: Callable[[UUID, str], str] | None = None
    """The token a partner posts HL7 messages with over HTTPS, read from the connection's
    secret by the organization and the secret's name; "" when there is none."""


@dataclass(frozen=True, slots=True)
class IntegrationClient:
    """Integration for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    integrations: IntegrationService


def get_integrations_runtime(request: Request) -> IntegrationRuntime:
    runtime = getattr(request.app.state, "integrations", None)
    if not isinstance(runtime, IntegrationRuntime):
        raise ServiceUnavailableError("integrations is not configured")
    return runtime


async def get_integrations(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IntegrationRuntime, Depends(get_integrations_runtime)],
) -> AsyncIterator[IntegrationClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use integrations")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield IntegrationClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                integrations=runtime.service(session),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

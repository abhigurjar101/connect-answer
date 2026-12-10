"""Composition root for the payables routes.

The host builds one `PayablesRuntime` per process. It says how to build the payables
service on a tenant's session, with inventory, the organization's people and the work
queue wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.payables.application.details import DetailService
from connect.modules.payables.application.invoices import InvoiceService
from connect.modules.payables.application.service import PayablesService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class PayablesRuntime:
    service: Callable[[AsyncSession], PayablesService]
    invoices: Callable[[AsyncSession, PayablesService], InvoiceService] | None = None
    """Invoice files, notes, adjustments, order links and invoice rules, on the same
    session and payables service."""
    details: Callable[[AsyncSession, PayablesService], DetailService] | None = None
    """A vendor's and a purchase order's details, and notes on orders and purchases."""


@dataclass(frozen=True, slots=True)
class PayablesClient:
    """Payables for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    payables: PayablesService
    invoices: InvoiceService | None = None
    details: DetailService | None = None

    @property
    def invoice(self) -> InvoiceService:
        if self.invoices is None:
            raise ServiceUnavailableError("invoice files are not configured")
        return self.invoices


def get_payables_runtime(request: Request) -> PayablesRuntime:
    runtime = getattr(request.app.state, "payables", None)
    if not isinstance(runtime, PayablesRuntime):
        raise ServiceUnavailableError("payables is not configured")
    return runtime


async def get_payables(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PayablesRuntime, Depends(get_payables_runtime)],
) -> AsyncIterator[PayablesClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use payables")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            payables = runtime.service(session)
            yield PayablesClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                payables=payables,
                invoices=runtime.invoices(session, payables) if runtime.invoices else None,
                details=runtime.details(session, payables) if runtime.details else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

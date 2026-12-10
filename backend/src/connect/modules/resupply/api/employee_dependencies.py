"""Composition root for the resupply employee's routes.

The host builds one `ResupplyEmployeeRuntime` per process: whether Connect Answer switched
the employee on for the tenant (billing owns that, like Intake and Alex), and how to build
the employee and resupply's own service on a tenant's session, so this module imports no
other module.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.resupply.application.employee import ResupplyEmployee
from connect.modules.resupply.application.service import ResupplyService
from connect.modules.resupply.domain.employee import EMPLOYEE_KEY
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import (
    MESSAGING_SEND,
    RESUPPLY_CHANGE,
    RESUPPLY_SETTINGS_CHANGE,
    RULES_APPROVE,
    Level,
)
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

NOT_ON = (
    "The resupply employee is not switched on for your organization yet. Contact Connect Answer."
)


@dataclass(frozen=True, slots=True)
class ResupplyEmployeeRuntime:
    # Whether Connect Answer switched the employee with this key on. Billing owns that.
    has_employee: Callable[[AsyncSession, UUID, str], Awaitable[bool]]
    # The employee on a tenant's session, every port wired, told whether it is on.
    employee: Callable[[AsyncSession, bool], ResupplyEmployee]
    # Resupply's own service on a tenant's session (for an approved ask and a pass now).
    resupply: Callable[[AsyncSession], ResupplyService]
    # Whether a voice line is connected for calls (none yet: a call is a person's task).
    voice_connected: bool = False


@dataclass(frozen=True, slots=True)
class ResupplyEmployeeClient:
    tenant_id: UUID
    user_id: UUID
    employee: ResupplyEmployee
    resupply: ResupplyService
    on: bool
    can_change_settings: bool
    can_work: bool
    can_send: bool
    can_approve_rules: bool
    voice_connected: bool


def get_resupply_employee_runtime(request: Request) -> ResupplyEmployeeRuntime:
    runtime = getattr(request.app.state, "resupply_employee", None)
    if not isinstance(runtime, ResupplyEmployeeRuntime):
        raise ServiceUnavailableError("the resupply employee is not configured")
    return runtime


@asynccontextmanager
async def _client(
    tenant_id: UUID,
    principal: Principal,
    settings: Settings,
    runtime: ResupplyEmployeeRuntime,
    *,
    require_on: bool,
) -> AsyncGenerator[ResupplyEmployeeClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to work with resupply")
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    control = databases.control_plane()
    try:
        if not await role_enforces_rls(control):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            control, principal_kind="client", tenant_id=tenant_id, tenant_ids=principal.tenant_ids
        )
        on = await runtime.has_employee(control, tenant_id, EMPLOYEE_KEY)
        await control.rollback()
    finally:
        await control.close()
    if require_on and not on:
        raise PermissionDeniedError(NOT_ON)
    async with databases.tenant(tenant_id) as session:
        try:

            async def level(code: str) -> Level:
                return await granted_level(session, principal.user_id, code)

            yield ResupplyEmployeeClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                employee=runtime.employee(session, on),
                resupply=runtime.resupply(session),
                on=on,
                can_change_settings=await level(RESUPPLY_SETTINGS_CHANGE) >= Level.WRITE,
                can_work=await level(RESUPPLY_CHANGE) >= Level.WRITE,
                can_send=await level(MESSAGING_SEND) >= Level.WRITE,
                can_approve_rules=await level(RULES_APPROVE) >= Level.WRITE,
                voice_connected=runtime.voice_connected,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_resupply_employee(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ResupplyEmployeeRuntime, Depends(get_resupply_employee_runtime)],
) -> AsyncIterator[ResupplyEmployeeClient]:
    """For an organization's own people, once Connect Answer switched the employee on."""
    async with _client(tenant_id, principal, settings, runtime, require_on=True) as client:
        yield client


async def get_resupply_employee_status(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ResupplyEmployeeRuntime, Depends(get_resupply_employee_runtime)],
) -> AsyncIterator[ResupplyEmployeeClient]:
    """The same, also when the employee is off: for the status the screens start from."""
    async with _client(tenant_id, principal, settings, runtime, require_on=False) as client:
        yield client

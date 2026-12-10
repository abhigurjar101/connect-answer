"""Composition root for the professionals' portal routes. The host builds one `ProRuntime`
per process. A professional's session is not a platform token: the BFF keeps it in an
HttpOnly cookie of its own and passes it on as the `x-pro-session` header."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.api.dependencies import caller_of
from connect.modules.portal.application.pros import KeptRefusal, ProPortal, ProSignIn, ProStaff
from connect.modules.portal.domain.pros import Member, ProSession
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

PRO_SESSION_HEADER = "x-pro-session"
PRO_SET_SESSION_HEADER = "x-pro-session-set"


def pro_cookie(settings: Settings) -> str:
    return "connect-pro" if settings.env == "local" else "__Host-connect-pro"


@dataclass(frozen=True, slots=True)
class ProRuntime:
    staff: Callable[[AsyncSession], ProStaff]
    sign_in: Callable[[AsyncSession], ProSignIn]
    portal: Callable[[AsyncSession], ProPortal]
    records: Callable[[AsyncSession], Any]
    """The organization's name and phone for the sign-in page (`organization_name`)."""
    base_url: Callable[[UUID], str]


@dataclass(frozen=True, slots=True)
class ProStaffClient:
    tenant_id: UUID
    user_id: UUID
    staff: ProStaff


@dataclass(frozen=True, slots=True)
class ProDoor:
    tenant_id: UUID
    sign_in: ProSignIn
    caller: str


@dataclass(frozen=True, slots=True)
class ProClient:
    tenant_id: UUID
    session: ProSession
    member: Member
    portal: ProPortal
    sign_in: ProSignIn
    token: str
    caller: str


def get_pro_runtime(request: Request) -> ProRuntime:
    runtime = getattr(request.app.state, "pro_portal", None)
    if not isinstance(runtime, ProRuntime):
        raise ServiceUnavailableError("the doctor and facility portal is not configured")
    return runtime


async def get_pro_staff(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ProRuntime, Depends(get_pro_runtime)],
) -> AsyncIterator[ProStaffClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the portal")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ProStaffClient(tenant_id, principal.user_id, runtime.staff(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_pro_door(
    tenant_id: UUID,
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ProRuntime, Depends(get_pro_runtime)],
) -> AsyncIterator[ProDoor]:
    """A wrong try is kept even when the call fails."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ProDoor(tenant_id, runtime.sign_in(session), caller_of(request))
        finally:
            await session.commit()


def pro_token(request: Request, settings: Settings) -> str:
    return request.headers.get(PRO_SESSION_HEADER, "") or request.cookies.get(
        pro_cookie(settings), ""
    )


async def get_pro(
    tenant_id: UUID,
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ProRuntime, Depends(get_pro_runtime)],
) -> AsyncIterator[ProClient]:
    """A signed-in professional. A wrong PIN is kept even when the call fails."""
    token = pro_token(request, settings)
    async with get_databases(settings).tenant(tenant_id) as session:
        sign_in = runtime.sign_in(session)
        try:
            found, member = await sign_in.session(tenant_id, token)
        except Exception:
            await session.commit()
            raise
        try:
            yield ProClient(
                tenant_id,
                found,
                member,
                runtime.portal(session),
                sign_in,
                token,
                caller_of(request),
            )
            await session.commit()
        except KeptRefusal:
            # A wrong PIN or code counts even though the call fails.
            await session.commit()
            raise
        except Exception:
            await session.rollback()
            raise

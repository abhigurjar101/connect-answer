"""Composition root for the portal routes.

The host builds one `PortalRuntime` per process. It says how to build the portal's
services on a tenant's session, with contacts, orders, documents, billing, coverage,
messaging and the work queue wired, so this module imports no other module.

A patient's session is not a platform token. The browser holds it in an HttpOnly cookie
set by the BFF (which passes it on as the `x-portal-session` header) or, without the BFF,
by the API itself. The page's code never sees it.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.service import PatientPortal, PortalStaff
from connect.modules.portal.application.sign_in import PortalSignIn
from connect.modules.portal.domain.sign_in import Session
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

SESSION_HEADER = "x-portal-session"
"""The patient's session token, as the BFF passes it on from its cookie."""
SET_SESSION_HEADER = "x-portal-session-set"
"""The API's answer to a sign-in or sign-out: the BFF turns it into its own cookie and
never passes it to the browser. Empty: the cookie is removed."""


def session_cookie(settings: Settings) -> str:
    # `__Host-` needs Secure, which plain-HTTP local development cannot set.
    return "connect-portal" if settings.env == "local" else "__Host-connect-portal"


@dataclass(frozen=True, slots=True)
class PortalRuntime:
    staff: Callable[[AsyncSession], PortalStaff]
    sign_in: Callable[[AsyncSession], PortalSignIn]
    patient: Callable[[AsyncSession], PatientPortal]
    links: Callable[[AsyncSession], SecureLinkService]


@dataclass(frozen=True, slots=True)
class PortalClient:
    """The portal for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    portal: PortalStaff


@dataclass(frozen=True, slots=True)
class PortalDoor:
    """The public side for one organization: nobody is signed in yet."""

    tenant_id: UUID
    sign_in: PortalSignIn
    caller: str


@dataclass(frozen=True, slots=True)
class PatientClient:
    """A signed-in patient, or caregiver, of one organization."""

    tenant_id: UUID
    session: Session
    portal: PatientPortal
    sign_in: PortalSignIn
    token: str


def get_portal_runtime(request: Request) -> PortalRuntime:
    runtime = getattr(request.app.state, "portal", None)
    if not isinstance(runtime, PortalRuntime):
        raise ServiceUnavailableError("the patient portal is not configured")
    return runtime


async def get_portal(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PortalRuntime, Depends(get_portal_runtime)],
) -> AsyncIterator[PortalClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the portal")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield PortalClient(
                tenant_id=tenant_id, user_id=principal.user_id, portal=runtime.staff(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def caller_of(request: Request) -> str:
    return request.client.host if request.client else ""


async def get_door(
    tenant_id: UUID,
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PortalRuntime, Depends(get_portal_runtime)],
) -> AsyncIterator[PortalDoor]:
    """For a person signing in. A wrong try is kept even when the call fails, so the
    session is committed before an error goes back."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield PortalDoor(tenant_id, runtime.sign_in(session), caller_of(request))
        finally:
            await session.commit()


def session_token(request: Request, settings: Settings) -> str:
    return request.headers.get(SESSION_HEADER, "") or request.cookies.get(
        session_cookie(settings), ""
    )


async def get_patient(
    tenant_id: UUID,
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PortalRuntime, Depends(get_portal_runtime)],
) -> AsyncIterator[PatientClient]:
    """For a signed-in patient. Without a live session of this organization: 401."""
    token = session_token(request, settings)
    async with get_databases(settings).tenant(tenant_id) as session:
        sign_in = runtime.sign_in(session)
        try:
            found = await sign_in.session(tenant_id, token)
        except Exception:
            await session.commit()
            raise
        try:
            yield PatientClient(tenant_id, found, runtime.patient(session), sign_in, token)
            await session.commit()
        except Exception:
            await session.rollback()
            raise

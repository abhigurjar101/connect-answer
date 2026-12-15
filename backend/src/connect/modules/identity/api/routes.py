"""Account HTTP routes: sign up, verify, who am I, password reset and invitations.

Signing in and out happens in the BFF and Hydra (D32); the API accepts platform tokens.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, TypeAdapter
from sqlalchemy import text

from connect.modules.identity.api.dependencies import (
    AccountHandlers,
    IdentityRuntime,
    build_organization_handlers,
    client_key,
    get_account_handlers,
    get_runtime,
    organization_handlers,
    organization_session,
    organizations_for_email,
    trusted_origin,
)
from connect.modules.identity.api.schemas import (
    AcceptedResponse,
    AcceptInvitationRequest,
    AccessResponse,
    EmailRequest,
    InvitationPreviewResponse,
    OrganizationEmailRequest,
    OrganizationInvitationPreviewResponse,
    OrganizationTokenRequest,
    RegisterRequest,
    RegisterResponse,
    ResetPasswordRequest,
    SessionResponse,
    TenantAccessResponse,
    TermsResponse,
    TokenRequest,
    UserResponse,
)
from connect.modules.identity.application.commands import RegisterCommand
from connect.modules.identity.application.invitations import AcceptCommand
from connect.modules.identity.domain.errors import InvalidTokenError
from connect.modules.identity.domain.registration import PASSWORD_MIN, TERMS_VERSION
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.platform.auth.dependencies import get_request_settings, hydra_principal
from connect.platform.auth.permissions import request_snapshot
from connect.platform.cache import SESSION, get_cache
from connect.platform.common.errors import TenantStateError, UnauthorizedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import Level

router = APIRouter(prefix="/auth", tags=["auth"])

_INVALID_LINK = "This link is not valid any more. Ask for a new one."
_INVALID_INVITATION = "This invitation is not valid any more. Ask for a new one."


class _Person(BaseModel):
    """The cached part of a session: who the person is and their role. The organization's
    name and status come from the registry on every call, so its changes show at once."""

    id: UUID
    email: str
    full_name: str
    role: str


_PERSON = TypeAdapter(_Person)


async def _signed_in(request: Request, settings: Settings) -> tuple[UUID, _Person]:
    """The organization and the person from the platform access token the BFF sends. The
    token is bound to one organization (D30). 401 without one."""
    # The person and their role are cached for five minutes (D44); a role, membership, name
    # or activation change clears them. The token is checked on every call; a refusal is
    # never cached.
    principal = await hydra_principal(request)
    if principal is None or len(principal.tenant_ids) != 1:
        raise UnauthorizedError("sign-in required")
    tenant_id = next(iter(principal.tenant_ids))
    user_id = principal.user_id

    async def load() -> _Person:
        async with organization_session(settings, tenant_id) as session:
            user = await SqlUserRepository(session).get(user_id)
            role = await session.scalar(
                text("SELECT role FROM user_role WHERE user_id = :user"), {"user": user_id}
            )
        if user is None or role is None:
            raise UnauthorizedError("sign-in required")
        return _Person(id=user.id, email=user.email, full_name=user.full_name, role=str(role))

    cache = get_cache(settings).for_tenant(tenant_id)
    return tenant_id, await cache.get_or_load(SESSION, str(user_id), load, _PERSON)


@router.get("/me")
async def me(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> SessionResponse:
    """The signed-in person and their organization. 401 without a platform token."""
    tenant_id, person = await _signed_in(request, settings)
    record = await get_databases(settings).registry.by_id(tenant_id)
    return SessionResponse(
        user=UserResponse(id=person.id, email=person.email, full_name=person.full_name),
        tenants=[
            TenantAccessResponse(
                id=tenant_id,
                name=record.name,
                slug=record.slug,
                role=person.role,
                code=record.code,
                lifecycle_status=record.lifecycle_status,
            )
        ],
    )


@router.get("/me/access")
async def my_access(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AccessResponse:
    """What the signed-in person may do in their organization: every functionality they hold
    at read or write, decided by the same rule as every route check (D49). The UI hides what
    is absent; the API still checks every call. 401 without a platform token."""
    tenant_id, person = await _signed_in(request, settings)
    snapshot = await request_snapshot(request, settings, tenant_id, person.id)
    return AccessResponse(
        tenant_id=tenant_id,
        role=person.role,
        permissions={
            code: "write" if level is Level.WRITE else "read" for code, level in snapshot.items()
        },
    )


@router.get("/terms")
def terms() -> TermsResponse:
    """The terms version the sign-up form must send back, and the password length rule."""
    return TermsResponse(version=TERMS_VERSION, password_min_length=PASSWORD_MIN)


@router.post("/register", status_code=202, dependencies=[Depends(trusted_origin)])
async def register(
    body: RegisterRequest,
    request: Request,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> RegisterResponse:
    """202 for a valid form. The organization's workspace is made once the address is
    verified (D34)."""
    verified = await handlers.register.execute(
        RegisterCommand(
            organization_name=body.organization_name,
            organization_type=body.organization_type,
            full_name=body.full_name,
            email=body.email,
            phone=body.phone,
            password=body.password,
            accept_terms=body.accept_terms,
            terms_version=body.terms_version,
            client_key=client_key(request),
            invitation_token=body.invitation_token,
        )
    )
    return RegisterResponse(verified=verified)


@router.post("/organization-invitations/preview", dependencies=[Depends(trusted_origin)])
async def preview_organization_invitation(
    body: TokenRequest,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> OrganizationInvitationPreviewResponse:
    """What an invitation from staff offers, so the sign-up form can be filled in."""
    found = await handlers.organization_invitations.preview(body.token)
    if found is None:
        raise InvalidTokenError(_INVALID_INVITATION)
    return OrganizationInvitationPreviewResponse(
        email=found.email,
        organization_name=found.organization_name,
        organization_type=found.organization_type,
    )


@router.post("/verify-email", dependencies=[Depends(trusted_origin)])
async def verify_email(
    body: TokenRequest,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
    if not await handlers.verify_email.execute(body.token):
        raise InvalidTokenError(_INVALID_LINK)
    return AcceptedResponse()


@router.post("/resend-verification", status_code=202, dependencies=[Depends(trusted_origin)])
async def resend_verification(
    body: EmailRequest,
    request: Request,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
    await handlers.resend_verification.execute(email=body.email, client_key=client_key(request))
    return AcceptedResponse()


@router.post("/forgot-password", status_code=202, dependencies=[Depends(trusted_origin)])
async def forgot_password(
    body: OrganizationEmailRequest,
    request: Request,
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AcceptedResponse:
    """The same answer for an unknown organization, an unknown address and a real one.
    Without an organization code (D41), every open organization where this email has an
    account sends its own reset email, each link naming its organization."""
    if not body.organization.strip():
        for record in await organizations_for_email(settings, body.email):
            async with organization_session(settings, record.id) as session:
                handlers = build_organization_handlers(session, runtime, record)
                await handlers.forgot_password.execute(
                    email=body.email, client_key=client_key(request)
                )
        return AcceptedResponse()
    try:
        async with organization_handlers(runtime, settings, body.organization) as handlers:
            await handlers.forgot_password.execute(email=body.email, client_key=client_key(request))
    except TenantStateError:
        pass  # an unknown or closed organization answers like a known one
    return AcceptedResponse()


@router.post("/reset-password", dependencies=[Depends(trusted_origin)])
async def reset_password(
    body: ResetPasswordRequest,
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AcceptedResponse:
    async with organization_handlers(runtime, settings, body.organization) as handlers:
        done = await handlers.reset_password.execute(body.token, body.password)
    if not done:
        raise InvalidTokenError(_INVALID_LINK)
    return AcceptedResponse()


@router.post("/invitations/preview", dependencies=[Depends(trusted_origin)])
async def preview_invitation(
    body: OrganizationTokenRequest,
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> InvitationPreviewResponse:
    """Who is inviting, and whether the person must create an account to accept."""
    async with organization_handlers(runtime, settings, body.organization) as handlers:
        found = await handlers.invitations.preview(body.token)
    if found is None:
        raise InvalidTokenError(_INVALID_INVITATION)
    return InvitationPreviewResponse(
        organization_name=found.organization_name,
        email=found.email,
        role=found.role,
        needs_account=found.needs_account,
    )


@router.post("/invitations/accept", dependencies=[Depends(trusted_origin)])
async def accept_invitation(
    body: AcceptInvitationRequest,
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AcceptedResponse:
    async with organization_handlers(runtime, settings, body.organization) as handlers:
        accepted = await handlers.invitations.accept(
            AcceptCommand(
                token=body.token,
                full_name=body.full_name,
                password=body.password,
                accept_terms=body.accept_terms,
                terms_version=body.terms_version,
            )
        )
    if not accepted:
        raise InvalidTokenError(_INVALID_INVITATION)
    return AcceptedResponse()

"""Account HTTP routes: sign up, verify, sign in, sign out, and password reset."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from connect.modules.identity.api.cookies import clear_session_cookie, set_session_cookie
from connect.modules.identity.api.dependencies import (
    AccountHandlers,
    IdentityHandlers,
    client_key,
    get_account_handlers,
    get_handlers,
    trusted_origin,
)
from connect.modules.identity.api.schemas import (
    AcceptedResponse,
    AcceptInvitationRequest,
    EmailRequest,
    InvitationPreviewResponse,
    LoginRequest,
    OrganizationInvitationPreviewResponse,
    RegisterRequest,
    RegisterResponse,
    ResetPasswordRequest,
    SessionResponse,
    TermsResponse,
    TokenRequest,
)
from connect.modules.identity.application.commands import RegisterCommand, SignInCommand
from connect.modules.identity.application.invitations import AcceptCommand
from connect.modules.identity.application.services import ResolvedSession
from connect.modules.identity.domain.errors import (
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidTokenError,
)
from connect.modules.identity.domain.registration import PASSWORD_MIN, TERMS_VERSION
from connect.platform.auth.dependencies import get_request_settings, hydra_principal
from connect.platform.auth.sessions import read_session_token
from connect.platform.common.errors import RateLimitedError, UnauthorizedError
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/auth", tags=["auth"])


def _token(request: Request, settings: Settings) -> str:
    return read_session_token(request.cookies, secure=settings.session_cookie_secure)


async def _current(
    request: Request, settings: Settings, handlers: IdentityHandlers
) -> ResolvedSession:
    resolved = await handlers.resolve.execute(_token(request, settings))
    if resolved is None:
        raise UnauthorizedError("sign-in required")
    return resolved


@router.post("/login", dependencies=[Depends(trusted_origin)])
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    handlers: Annotated[IdentityHandlers, Depends(get_handlers)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> SessionResponse:
    result = await handlers.sign_in.execute(
        SignInCommand(
            email=body.email,
            password=body.password,
            client_key=client_key(request),
            user_agent=request.headers.get("user-agent", ""),
        )
    )
    # Keep the recorded attempt even when the answer below is an error.
    await handlers.commit()
    if result.outcome == "throttled":
        raise RateLimitedError("Too many attempts. Wait a few minutes and try again.")
    if result.outcome == "unverified":
        raise EmailNotVerifiedError("Verify your email address before you sign in.")
    if result.outcome != "signed_in" or result.user is None:
        raise InvalidCredentialsError("Email or password is incorrect.")
    set_session_cookie(response, result.token, settings)
    return SessionResponse.of(result.user, await handlers.directory.tenants_for(result.user.id))


@router.get("/me")
async def me(
    request: Request,
    handlers: Annotated[IdentityHandlers, Depends(get_handlers)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> SessionResponse:
    """The signed-in person and their tenants: from the session cookie, or from a platform
    access token sent by the BFF, which is bound to one tenant. 401 when neither."""
    if not _token(request, settings):
        principal = await hydra_principal(request)
        user = await handlers.users.get(principal.user_id) if principal is not None else None
        if principal is None or user is None:
            raise UnauthorizedError("sign-in required")
        tenants = [
            item
            for item in await handlers.directory.tenants_for(user.id)
            if item.tenant_id in principal.tenant_ids
        ]
        return SessionResponse.of(user, tenants)
    user = (await _current(request, settings, handlers)).user
    return SessionResponse.of(user, await handlers.directory.tenants_for(user.id))


@router.post("/logout", status_code=204, dependencies=[Depends(trusted_origin)])
async def logout(
    request: Request,
    response: Response,
    handlers: Annotated[IdentityHandlers, Depends(get_handlers)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    await handlers.sign_out.execute(_token(request, settings))
    clear_session_cookie(response, settings)


@router.post("/logout-all", status_code=204, dependencies=[Depends(trusted_origin)])
async def logout_all(
    request: Request,
    response: Response,
    handlers: Annotated[IdentityHandlers, Depends(get_handlers)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    """End every session the signed-in person has, on every device."""
    user = (await _current(request, settings, handlers)).user
    await handlers.sign_out.everywhere(user.id)
    clear_session_cookie(response, settings)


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
    """Always 202 for a valid form, whether or not the email already has an account."""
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
        raise InvalidTokenError("This invitation is not valid any more. Ask for a new one.")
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
        raise InvalidTokenError("This link is not valid any more. Ask for a new one.")
    return AcceptedResponse()


@router.post("/resend-verification", status_code=202, dependencies=[Depends(trusted_origin)])
async def resend_verification(
    body: EmailRequest,
    request: Request,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
    await handlers.request_email.resend_verification(
        email=body.email, client_key=client_key(request)
    )
    return AcceptedResponse()


@router.post("/forgot-password", status_code=202, dependencies=[Depends(trusted_origin)])
async def forgot_password(
    body: EmailRequest,
    request: Request,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
    await handlers.request_email.forgot_password(email=body.email, client_key=client_key(request))
    return AcceptedResponse()


@router.post("/reset-password", dependencies=[Depends(trusted_origin)])
async def reset_password(
    body: ResetPasswordRequest,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
    if not await handlers.reset_password.execute(body.token, body.password):
        raise InvalidTokenError("This link is not valid any more. Ask for a new one.")
    return AcceptedResponse()


@router.post("/invitations/preview", dependencies=[Depends(trusted_origin)])
async def preview_invitation(
    body: TokenRequest,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> InvitationPreviewResponse:
    """Who is inviting, and whether the person must create an account to accept."""
    found = await handlers.invitations.preview(body.token)
    if found is None:
        raise InvalidTokenError("This invitation is not valid any more. Ask for a new one.")
    return InvitationPreviewResponse(
        organization_name=found.organization_name,
        email=found.email,
        role=found.role,
        needs_account=found.needs_account,
    )


@router.post("/invitations/accept", dependencies=[Depends(trusted_origin)])
async def accept_invitation(
    body: AcceptInvitationRequest,
    handlers: Annotated[AccountHandlers, Depends(get_account_handlers)],
) -> AcceptedResponse:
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
        raise InvalidTokenError("This invitation is not valid any more. Ask for a new one.")
    return AcceptedResponse()

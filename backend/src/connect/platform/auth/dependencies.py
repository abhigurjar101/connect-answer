"""Request dependencies that resolve a principal."""

from typing import Annotated

from fastapi import Depends, Request

from connect.platform.auth.dev_bypass import principal_from_dev_headers
from connect.platform.auth.entra import EntraTokenVerifier
from connect.platform.auth.principal import Principal
from connect.platform.auth.sessions import SAFE_METHODS, read_session_token
from connect.platform.common.errors import PermissionDeniedError, UnauthorizedError
from connect.platform.config.settings import Settings


def get_request_settings(request: Request) -> Settings:
    settings = request.app.state.settings
    if not isinstance(settings, Settings):
        raise UnauthorizedError("application settings are not configured")
    return settings


def require_trusted_origin(request: Request, settings: Settings) -> None:
    """Refuse a cookie-backed change that did not come from our own web app.

    A browser attaches the session cookie to a request another site starts. It also
    states that site in `Origin`, which a page cannot forge.
    """
    if request.method in SAFE_METHODS:
        return
    if request.headers.get("origin", "") not in settings.cors_origin_list:
        raise PermissionDeniedError("request origin is not allowed")


def _session_principal(request: Request, settings: Settings) -> Principal | None:
    authenticator = getattr(request.app.state, "session_authenticator", None)
    if authenticator is None:
        return None
    token = read_session_token(request.cookies, secure=settings.session_cookie_secure)
    if not token:
        return None
    principal = authenticator.authenticate(token)
    if principal is None:
        return None
    require_trusted_origin(request, settings)
    return principal


def get_principal(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Principal:
    """A client session cookie, then local development headers, then a staff token."""
    from_session = _session_principal(request, settings)
    if from_session is not None:
        return from_session
    if settings.auth_dev_bypass_active:
        return principal_from_dev_headers(request.headers)
    if not settings.entra_configured:
        raise UnauthorizedError("sign-in required")
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise UnauthorizedError("sign-in required")
    token = header[7:].strip()
    verifier = EntraTokenVerifier(
        tenant_id=settings.entra_tenant_id,
        audience=settings.entra_audience,
        issuer=settings.entra_issuer,
    )
    return verifier.verify(token)

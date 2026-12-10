"""Request dependencies that resolve a principal."""

import asyncio
from typing import Annotated

from fastapi import Depends, Request

from connect.platform.auth.dev_bypass import principal_from_dev_headers
from connect.platform.auth.entra import EntraTokenVerifier
from connect.platform.auth.hydra import HydraTokenVerifier, TokenPrincipalResolver
from connect.platform.auth.principal import Principal
from connect.platform.auth.sessions import SAFE_METHODS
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


async def hydra_principal(request: Request) -> Principal | None:
    """A platform access token (from the BFF), or None when the request has none."""
    verifier = getattr(request.app.state, "hydra_verifier", None)
    resolver: TokenPrincipalResolver | None = getattr(request.app.state, "token_resolver", None)
    if not isinstance(verifier, HydraTokenVerifier) or resolver is None:
        return None
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    # Verifying may fetch Hydra's signing keys over HTTP: keep it off the event loop.
    if not await asyncio.to_thread(verifier.issued_by_us, token):
        return None
    claims = await asyncio.to_thread(verifier.verify, token)
    principal = await resolver.resolve(claims)
    if principal is None:
        # A valid token for a tenant this person is no longer in (blueprint 015 §1).
        raise PermissionDeniedError("tenant_token_mismatch")
    return principal


async def get_principal(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Principal:
    """A platform access token (from the BFF or the mobile app), then local development
    headers, then a staff Entra token (D32: the API has no cookie sign-in of its own).
    The person is noted for the change trail of this request."""
    # Imported here: persistence imports the tenancy context, which imports auth.
    from connect.platform.persistence.change_trail import acting

    principal = await _resolve_principal(request, settings)
    acting("staff" if principal.kind == "staff" else "user", principal.user_id)
    return principal


async def _resolve_principal(request: Request, settings: Settings) -> Principal:
    from_token = await hydra_principal(request)
    if from_token is not None:
        return from_token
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
    return await asyncio.to_thread(verifier.verify, token)

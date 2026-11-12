"""Request dependencies that resolve a principal."""

from typing import Annotated

from fastapi import Depends, Request

from connect.platform.auth.dev_bypass import principal_from_dev_headers
from connect.platform.auth.entra import EntraTokenVerifier
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import UnauthorizedError
from connect.platform.config.settings import Settings


def get_request_settings(request: Request) -> Settings:
    settings = request.app.state.settings
    if not isinstance(settings, Settings):
        raise UnauthorizedError("application settings are not configured")
    return settings


def get_principal(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Principal:
    if settings.auth_dev_bypass_active:
        return principal_from_dev_headers(request.headers)
    if not settings.entra_configured:
        raise UnauthorizedError("staff sign-in is not configured")
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise UnauthorizedError("bearer token required")
    token = header[7:].strip()
    verifier = EntraTokenVerifier(
        tenant_id=settings.entra_tenant_id,
        audience=settings.entra_audience,
        issuer=settings.entra_issuer,
    )
    return verifier.verify(token)

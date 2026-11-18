"""Local development authentication.

Active only when CONNECT_ENV=local and CONNECT_AUTH_DEV_BYPASS=true.
The API copies the verified principal into database session settings.
Callers cannot set those settings directly.
"""

from uuid import UUID

from starlette.datastructures import Headers

from connect.platform.auth.principal import Principal, PrincipalKind
from connect.platform.common.errors import UnauthorizedError

_DEV_KINDS: frozenset[str] = frozenset({"staff", "client"})


def principal_from_dev_headers(headers: Headers) -> Principal:
    kind = headers.get("x-connect-dev-kind", "").strip().lower()
    user_raw = headers.get("x-connect-dev-user-id", "").strip()
    email = headers.get("x-connect-dev-email", "").strip()
    tenant_raw = headers.get("x-connect-dev-tenant-ids", "").strip()
    if kind not in _DEV_KINDS:
        raise UnauthorizedError("local development principal kind must be staff or client")
    if not user_raw or not email:
        raise UnauthorizedError("local development user id and email are required")
    try:
        user_id = UUID(user_raw)
        tenant_ids = frozenset(UUID(item) for item in tenant_raw.split(",") if item.strip())
    except ValueError as exc:
        raise UnauthorizedError("local development identifiers must be UUIDs") from exc
    principal_kind: PrincipalKind = "staff" if kind == "staff" else "client"
    roles_raw = headers.get("x-connect-dev-roles", "").strip()
    roles = frozenset(item.strip() for item in roles_raw.split(",") if item.strip())
    if principal_kind == "staff" and not roles:
        # Local development only: a staff principal with no stated role can do everything.
        roles = frozenset({"Staff", "Staff.SuperAdmin"})
    return Principal(
        user_id=user_id,
        email=email,
        kind=principal_kind,
        tenant_ids=tenant_ids,
        roles=roles if principal_kind == "staff" else frozenset(),
    )

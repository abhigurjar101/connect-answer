"""The tenant permission check on a route (blueprint 09 §1, 09 §5).

A route under `/tenants/{tenant_id}/...` declares the functionality it needs and the level:

    @router.put("/profile", **needs(ORGANIZATION_SETUP, Level.WRITE))

`needs` gives the route `Depends(require_permission(code, level))` and writes the same
declaration into its OpenAPI operation as `x-required-permission`, which the UI permissions
package is generated from (11 §5). One declaration, so the two cannot drift apart.

The check reads the caller's grants from the organization's own database (D30) and refuses
with 403 `permission_denied` below that level. Use cases keep their own role checks; this is
the first gate, not the only one. Staff pass: their access to an organization is decided by
staff rules, not by its catalog.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import FUNCTIONALITIES, Level, effective_level
from connect.platform.security.policies import require_tenant_access

EXTENSION = "x-required-permission"

# Role grants count only while the functionality is active; a person's own grants count
# whether or not, so a deny set on someone is never lost when the catalog changes.
_GRANTS = text(
    "SELECT rp.level FROM role_permission rp"
    " JOIN user_role ur ON ur.role = rp.role_code"
    " JOIN auth_functionality f ON f.code = rp.functionality_code AND f.is_active"
    " WHERE ur.user_id = :user AND rp.functionality_code = :code"
    " UNION ALL"
    " SELECT up.level FROM user_permission up"
    " WHERE up.user_id = :user AND up.functionality_code = :code"
)


async def granted_level(session: AsyncSession, user_id: UUID, code: str) -> Level:
    rows = await session.execute(_GRANTS, {"user": user_id, "code": code})
    return effective_level(int(value) for value in rows.scalars())


def _checked(code: str, level: Level) -> None:
    if code not in FUNCTIONALITIES:
        raise ValueError(f"{code!r} is not in the permission catalog")
    if level is Level.DENY:
        raise ValueError("a route asks for read or write, never deny")


def require_permission(code: str, level: Level) -> Callable[..., Awaitable[None]]:
    _checked(code, level)

    async def check(
        tenant_id: UUID,
        principal: Annotated[Principal, Depends(get_principal)],
        settings: Annotated[Settings, Depends(get_request_settings)],
    ) -> None:
        if principal.kind == "staff":
            return
        require_tenant_access(principal, tenant_id)
        async with get_databases(settings).tenant(tenant_id) as session:
            granted = await granted_level(session, principal.user_id, code)
            await session.rollback()
        if granted < level:
            # A role or a deny set on the person: the message names neither.
            raise PermissionDeniedError("your permissions in this organization do not allow this")

    return check


def needs(code: str, level: Level) -> dict[str, Any]:
    """Route decorator arguments: the check, and its `x-required-permission` entry."""
    _checked(code, level)
    return {
        "dependencies": [Depends(require_permission(code, level))],
        "openapi_extra": {EXTENSION: {"code": code, "level": level.name.lower()}},
    }

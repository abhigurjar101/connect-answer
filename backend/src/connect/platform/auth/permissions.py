"""The tenant permission check on a route (blueprint 09 §1, 09 §5).

A route under `/tenants/{tenant_id}/...` declares the functionality it needs and the level:

    @router.put("/profile", **needs(ORGANIZATION_SETUP, Level.WRITE))

`needs` gives the route `Depends(require_permission(code, level))` and writes the same
declaration into its OpenAPI operation as `x-required-permission`, which the UI permissions
package is generated from (11 §5). One declaration, so the two cannot drift apart.

The check reads the caller's grants from the organization's own database (D30) and refuses
with 403 `permission_denied` below that level. Use cases keep their own role checks; this is
the first gate, not the only one. Staff are refused unless a route says `staff=True`; their
access is then decided by that route's staff rules, not by the catalog (D49).
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import Depends, Request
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

# The rule (blueprint 09 §2, D49), in one place for every reader: a grant counts only while
# its functionality is active and its feature is active and switched on; role grants and the
# person's own grants are gathered; a deny wins, then the highest grant; no grant is a deny.
# A person's own grant on a retired functionality is kept (a deny comes back with it) but
# does not count while it is retired.
_GRANTS = """
SELECT g.user_id, g.code, g.level FROM (
    SELECT ur.user_id, rp.functionality_code AS code, rp.level FROM role_permission rp
    JOIN user_role ur ON ur.role = rp.role_code
    WHERE ur.user_id = ANY(:users)
    UNION ALL
    SELECT up.user_id, up.functionality_code, up.level FROM user_permission up
    WHERE up.user_id = ANY(:users)
) g
JOIN auth_functionality f ON f.code = g.code AND f.is_active
JOIN auth_feature af ON af.code = f.feature_code AND af.is_active AND af.is_enabled
"""
_ALL_GRANTS = text(_GRANTS)
_GRANTS_OF_CODE = text(_GRANTS + " WHERE g.code = :code")


async def _levels(
    session: AsyncSession, user_ids: Sequence[UUID], code: str | None
) -> dict[UUID, dict[str, Level]]:
    found: dict[UUID, dict[str, list[int]]] = {user_id: {} for user_id in user_ids}
    if not found:
        return {}
    users = list(found)
    rows = await session.execute(
        _ALL_GRANTS if code is None else _GRANTS_OF_CODE,
        {"users": users} if code is None else {"users": users, "code": code},
    )
    for user_id, found_code, value in rows:
        found.setdefault(user_id, {}).setdefault(str(found_code), []).append(int(value))
    return {
        user_id: {item: effective_level(levels) for item, levels in codes.items()}
        for user_id, codes in found.items()
    }


async def access_snapshot(session: AsyncSession, user_id: UUID) -> dict[str, Level]:
    """Every functionality the person holds at read or write, by the rule above, in one
    query. A denied or ungranted code is absent. This is what `needs()` checks and what the
    UI is given (D49)."""
    levels = (await _levels(session, [user_id], None)).get(user_id, {})
    return {code: level for code, level in levels.items() if level > Level.DENY}


async def granted_level(session: AsyncSession, user_id: UUID, code: str) -> Level:
    levels = (await _levels(session, [user_id], code)).get(user_id, {})
    return levels.get(code, Level.DENY)


async def granted_levels(
    session: AsyncSession, user_ids: Sequence[UUID], code: str
) -> dict[UUID, Level]:
    """`granted_level` for many people in one query: each person's level, by the same rules
    (a deny wins). A person with no grant at all is denied."""
    found = await _levels(session, user_ids, code)
    return {user_id: levels.get(code, Level.DENY) for user_id, levels in found.items()}


async def granted_codes(
    session: AsyncSession, user_id: UUID, level: Level = Level.READ
) -> frozenset[str]:
    """Every functionality the person holds at `level` or above, by the same rules as
    `granted_level` (a deny wins), in one query: for a module that checks many."""
    snapshot = await access_snapshot(session, user_id)
    return frozenset(code for code, held in snapshot.items() if held >= level)


# One snapshot per request: several checks on one request, and the handlers' own, reuse it.
_SNAPSHOT_STATE = "connect_access_snapshot"


async def request_snapshot(
    request: Request, settings: Settings, tenant_id: UUID, user_id: UUID
) -> dict[str, Level]:
    held = getattr(request.state, _SNAPSHOT_STATE, None)
    if isinstance(held, tuple) and held[0] == (tenant_id, user_id):
        return cast(dict[str, Level], held[1])
    async with get_databases(settings).tenant(tenant_id) as session:
        snapshot = await access_snapshot(session, user_id)
        await session.rollback()
    setattr(request.state, _SNAPSHOT_STATE, ((tenant_id, user_id), snapshot))
    return snapshot


def _checked(code: str, level: Level) -> None:
    if code not in FUNCTIONALITIES:
        raise ValueError(f"{code!r} is not in the permission catalog")
    if level is Level.DENY:
        raise ValueError("a route asks for read or write, never deny")


def require_permission(
    code: str, level: Level, *, staff: bool = False
) -> Callable[..., Awaitable[None]]:
    """The check. Staff are refused unless the route says `staff=True`: their access to an
    organization is decided by staff rules in that route, not by its catalog (D49)."""
    _checked(code, level)

    async def check(
        request: Request,
        tenant_id: UUID,
        principal: Annotated[Principal, Depends(get_principal)],
        settings: Annotated[Settings, Depends(get_request_settings)],
    ) -> None:
        if principal.kind == "staff":
            if staff:
                return
            raise PermissionDeniedError("this is for the organization's own people")
        require_tenant_access(principal, tenant_id)
        snapshot = await request_snapshot(request, settings, tenant_id, principal.user_id)
        if snapshot.get(code, Level.DENY) < level:
            # A role or a deny set on the person: the message names neither.
            raise PermissionDeniedError("your permissions in this organization do not allow this")

    return check


def _declaration(code: str, level: Level, *, staff: bool) -> dict[str, Any]:
    # `staff` appears only where staff are let in, so the contract lists those routes.
    declared: dict[str, Any] = {"code": code, "level": level.name.lower()}
    if staff:
        declared["staff"] = True
    return declared


def needs(code: str, level: Level, *, staff: bool = False) -> dict[str, Any]:
    """Route decorator arguments: the check, and its `x-required-permission` entry.
    `staff=True` lets staff through to the route's own staff rules."""
    _checked(code, level)
    return {
        "dependencies": [Depends(require_permission(code, level, staff=staff))],
        "openapi_extra": {EXTENSION: _declaration(code, level, staff=staff)},
    }

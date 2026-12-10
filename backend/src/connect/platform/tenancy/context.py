"""Database session settings that the control plane's row-level security policies read.

These values are copied from the verified principal. They are transaction-local. Tenant
databases have no policies (ADR-002); the control plane keeps them on its transitional
tables (decision D20).
"""

from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from connect.platform.auth.principal import PrincipalKind

# `registration` is never a signed-in caller. Sign-up, email verification, and password
# reset set it, and the policies let it create one pending tenant with its owner, move
# that tenant on to onboarding, and queue a platform event. Nothing else.
SessionKind = PrincipalKind | Literal["registration"]


async def apply_session_context(
    session: AsyncSession,
    *,
    principal_kind: SessionKind,
    tenant_id: UUID | None,
    tenant_ids: frozenset[UUID],
    user_id: UUID | None = None,
    invitation_hash: str = "",
) -> None:
    """`user_id` lets a signed-in person read their own memberships. `invitation_hash`
    lets the `registration` kind read and accept that one invitation. Leave both out
    otherwise. One round trip for all five settings."""
    await session.execute(
        text(
            "SELECT set_config('app.principal_kind', :kind, true),"
            " set_config('app.tenant_id', :tenant_id, true),"
            " set_config('app.tenant_ids', :tenant_ids, true),"
            " set_config('app.user_id', :user_id, true),"
            " set_config('app.invitation_hash', :invitation_hash, true)"
        ),
        {
            "kind": principal_kind,
            "tenant_id": "" if tenant_id is None else str(tenant_id),
            "tenant_ids": ",".join(str(item) for item in sorted(tenant_ids)),
            "user_id": "" if user_id is None else str(user_id),
            "invitation_hash": invitation_hash,
        },
    )


async def role_enforces_rls(session: AsyncSession) -> bool:
    """True when the connected role cannot bypass row-level security."""
    row = (
        await session.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    ).one()
    return not bool(row.rolsuper) and not bool(row.rolbypassrls)


class RowLevelSecurityBypassed(RuntimeError):
    """The connected role can bypass row-level security (a superuser, or BYPASSRLS)."""


async def require_rls(session: AsyncSession) -> None:
    """Refuse to go on when the connected role can bypass row-level security: a background
    job that reads the control plane as staff must not see past the policies. Raises
    `RowLevelSecurityBypassed`, so a scheduled run that meets it is recorded as failed."""
    if not await role_enforces_rls(session):
        raise RowLevelSecurityBypassed("the connected role can bypass row-level security")


def apply_session_context_sync(
    session: Session,
    *,
    principal_kind: SessionKind,
    tenant_id: UUID | None,
    tenant_ids: frozenset[UUID],
) -> None:
    """The same settings on a synchronous session, for release tooling only (the
    provisioner and the migration runner run DDL and Alembic, which are synchronous)."""
    session.execute(
        text(
            "SELECT set_config('app.principal_kind', :kind, true),"
            " set_config('app.tenant_id', :tenant_id, true),"
            " set_config('app.tenant_ids', :tenant_ids, true)"
        ),
        {
            "kind": principal_kind,
            "tenant_id": "" if tenant_id is None else str(tenant_id),
            "tenant_ids": ",".join(str(item) for item in sorted(tenant_ids)),
        },
    )

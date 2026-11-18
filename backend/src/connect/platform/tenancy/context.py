"""Database session settings that row-level security policies read.

These values are copied from the verified principal. They are transaction-local.
"""

from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from connect.platform.auth.principal import PrincipalKind

# `registration` is never a signed-in caller. Sign-up, email verification, and password
# reset set it, and the policies let it create one pending tenant with its owner, move
# that tenant on to onboarding, and queue a platform event. Nothing else.
SessionKind = PrincipalKind | Literal["registration"]


def apply_session_context(
    session: Session,
    *,
    principal_kind: SessionKind,
    tenant_id: UUID | None,
    tenant_ids: frozenset[UUID],
    user_id: UUID | None = None,
    invitation_hash: str = "",
) -> None:
    """`user_id` lets a signed-in person read their own memberships. `invitation_hash`
    lets the `registration` kind read and accept that one invitation. Leave both out
    otherwise."""
    session.execute(
        text("SELECT set_config('app.principal_kind', :kind, true)"),
        {"kind": principal_kind},
    )
    session.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": "" if tenant_id is None else str(tenant_id)},
    )
    session.execute(
        text("SELECT set_config('app.tenant_ids', :tenant_ids, true)"),
        {"tenant_ids": ",".join(str(item) for item in sorted(tenant_ids))},
    )
    session.execute(
        text("SELECT set_config('app.user_id', :user_id, true)"),
        {"user_id": "" if user_id is None else str(user_id)},
    )
    session.execute(
        text("SELECT set_config('app.invitation_hash', :invitation_hash, true)"),
        {"invitation_hash": invitation_hash},
    )


def role_enforces_rls(session: Session) -> bool:
    """True when the connected role cannot bypass row-level security."""
    row = session.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).one()
    return not bool(row.rolsuper) and not bool(row.rolbypassrls)

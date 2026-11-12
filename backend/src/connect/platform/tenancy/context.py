"""Database session settings that row-level security policies read.

These values are copied from the verified principal. They are transaction-local.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from connect.platform.auth.principal import PrincipalKind


def apply_session_context(
    session: Session,
    *,
    principal_kind: PrincipalKind,
    tenant_id: UUID | None,
    tenant_ids: frozenset[UUID],
) -> None:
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


def role_enforces_rls(session: Session) -> bool:
    """True when the connected role cannot bypass row-level security."""
    row = session.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).one()
    return not bool(row.rolsuper) and not bool(row.rolbypassrls)

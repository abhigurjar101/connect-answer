"""Turn a verified platform access token into a principal (ADR-003).

The token names the person (`sub`) and the one tenant it is for (`tid`, the registry key).
The person must still be an active member of that tenant, read fresh on every request so a
removed membership or a suspended tenant ends access at once. A token for any other tenant
gives nothing (blueprint 015 §1: `tenant_token_mismatch`).
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.platform.auth.hydra import TokenClaims
from connect.platform.auth.principal import Principal
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES, MembershipDirectory

DirectoryFactory = Callable[[Session], MembershipDirectory]


class SqlTokenPrincipalResolver:
    def __init__(
        self, control_plane: sessionmaker[Session], *, directory: DirectoryFactory
    ) -> None:
        self._control_plane = control_plane
        self._directory = directory

    def resolve(self, claims: TokenClaims) -> Principal | None:
        with self._control_plane() as session:
            apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            tenant_id = session.execute(
                text("SELECT id FROM tenants WHERE key = :key AND status = 'active'"),
                {"key": claims.tenant_key},
            ).scalar()
            session.rollback()
            if tenant_id is None:
                return None
            user = SqlUserRepository(session).get(claims.user_id)
            if user is None or not user.is_active:
                return None
            member = any(
                item.tenant_id == tenant_id and item.lifecycle_status in ACCESSIBLE_STATUSES
                for item in self._directory(session).tenants_for(user.id)
            )
            session.rollback()
        if not member:
            return None
        # A token is bound to one tenant: the principal reaches that tenant only.
        return Principal(
            user_id=user.id, email=user.email, kind="client", tenant_ids=frozenset({tenant_id})
        )

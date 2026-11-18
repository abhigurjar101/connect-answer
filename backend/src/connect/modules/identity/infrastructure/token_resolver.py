"""Turn a verified platform access token into a principal (ADR-003).

The token names the person (`sub`) and the one organization it is for (`tid`, the registry
key). The person is read from that organization's own database (D30) on every request, so a
removed role, a disabled account or a suspended organization ends access at once. A token for
any other organization gives nothing (blueprint 015 §1: `tenant_token_mismatch`).
"""

from __future__ import annotations

from sqlalchemy import text

from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.platform.auth.hydra import TokenClaims
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import TenantStateError
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES


class SqlTokenPrincipalResolver:
    def __init__(self, databases: Databases) -> None:
        self._databases = databases

    async def resolve(self, claims: TokenClaims) -> Principal | None:
        try:
            record = await self._databases.registry.by_key(claims.tenant_key)
        except TenantStateError:
            return None
        if record.lifecycle_status not in ACCESSIBLE_STATUSES:
            return None
        async with self._databases.tenant(record.id) as session:
            user = await SqlUserRepository(session).get(claims.user_id)
            role = await session.scalar(
                text("SELECT role FROM user_role WHERE user_id = :user"), {"user": claims.user_id}
            )
            await session.rollback()
        if user is None or not user.is_active or role is None:
            return None
        # A token is bound to one organization: the principal reaches that one only.
        return Principal(
            user_id=user.id, email=user.email, kind="client", tenant_ids=frozenset({record.id})
        )

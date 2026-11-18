"""The tenants a person belongs to, read under row-level security."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import TenantAccess


class SqlMembershipDirectory:
    """Sets the session's row-level security context to the person it looks up.

    Use it on a session that serves that person and nobody else.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def tenants_for(self, user_id: UUID) -> list[TenantAccess]:
        # First as the person alone: the policy shows them only their own memberships.
        await apply_session_context(
            self._session,
            principal_kind="client",
            tenant_id=None,
            tenant_ids=frozenset(),
            user_id=user_id,
        )
        roles = {
            row.tenant_id: row.role
            for row in await self._session.scalars(
                select(MembershipRow).where(MembershipRow.user_id == user_id)
            )
        }
        if not roles:
            return []
        # Then with those tenants, so the tenant rows themselves become readable.
        await apply_session_context(
            self._session,
            principal_kind="client",
            tenant_id=None,
            tenant_ids=frozenset(roles),
            user_id=user_id,
        )
        tenants = await self._session.scalars(
            select(TenantRow).where(TenantRow.id.in_(roles)).order_by(TenantRow.name)
        )
        return [
            TenantAccess(
                tenant_id=row.id,
                name=row.name,
                slug=row.slug,
                role=roles[row.id],
                code=row.code,
                lifecycle_status=row.lifecycle_status,
            )
            for row in tenants
        ]

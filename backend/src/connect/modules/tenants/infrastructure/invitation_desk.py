"""Look up and accept an invitation while the invited person is not signed in.

Runs as the `registration` session kind. The policies in migration 20261116_0007 let it
read and close the one invitation whose token hash it presents, and add exactly the
membership that invitation names. The database refuses anything else.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.invitation import hash_invitation_token
from connect.modules.tenants.infrastructure.models import InvitationRow, MembershipRow, TenantRow
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import InvitationPreview


class SqlInvitationDesk:
    """Sets the session's row-level security context. Use it on a session that serves
    one acceptance and nobody else."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def preview(self, token: str) -> InvitationPreview | None:
        row = await self._open_invitation(token, now=utcnow())
        if row is None:
            return None
        # The tenant's name is readable only with the tenant in the list. No active
        # tenant is named, so this context cannot write anything.
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=None,
            tenant_ids=frozenset({row.tenant_id}),
            invitation_hash=hash_invitation_token(token),
        )
        name = await self._session.scalar(
            select(TenantRow.name).where(TenantRow.id == row.tenant_id)
        )
        await self._as_holder(token)
        if name is None:
            return None
        return InvitationPreview(
            tenant_id=row.tenant_id, organization_name=name, email=row.email, role=row.role
        )

    async def accept(self, token: str, user_id: UUID, *, now: datetime) -> bool:
        row = await self._open_invitation(token, now=now)
        if row is None:
            return False
        await self._as_holder(token, user_id=user_id)
        already = await self._session.scalar(
            select(MembershipRow.id).where(
                MembershipRow.tenant_id == row.tenant_id, MembershipRow.user_id == user_id
            )
        )
        if already is None:
            try:
                async with self._session.begin_nested():
                    self._session.add(
                        MembershipRow(
                            id=new_id(),
                            tenant_id=row.tenant_id,
                            user_id=user_id,
                            role=row.role,
                            created_at=now,
                        )
                    )
                    await self._session.flush()
            except DBAPIError:
                return False
        closed = await self._session.execute(
            update(InvitationRow)
            .where(InvitationRow.id == row.id, InvitationRow.accepted_at.is_(None))
            .values(accepted_at=now)
        )
        return getattr(closed, "rowcount", 0) == 1

    async def _as_holder(self, token: str, *, user_id: UUID | None = None) -> None:
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=None,
            tenant_ids=frozenset(),
            user_id=user_id,
            invitation_hash=hash_invitation_token(token),
        )

    async def _open_invitation(self, token: str, *, now: datetime) -> InvitationRow | None:
        if not token:
            return None
        await self._as_holder(token)
        row = await self._session.scalar(
            select(InvitationRow).where(InvitationRow.token_hash == hash_invitation_token(token))
        )
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            return None
        if row.expires_at is None or now >= row.expires_at:
            return None
        return row

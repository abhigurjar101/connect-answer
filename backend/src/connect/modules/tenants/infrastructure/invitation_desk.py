"""Look up and accept an invitation while the invited person is not signed in.

Runs on the inviting organization's own database (D30): the caller resolved the organization
from the code in the invitation link (D33) and passes its name. Only the invitation whose
token hash is presented can be read or closed; it adds exactly the role it names.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.invitation import hash_invitation_token
from connect.modules.tenants.infrastructure.models import InvitationRow, MembershipRow
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.tenancy.directory import InvitationPreview


class SqlInvitationDesk:
    def __init__(self, session: AsyncSession, organization_name: str = "") -> None:
        self._session = session
        self._name = organization_name

    async def preview(self, token: str) -> InvitationPreview | None:
        row = await self._open_invitation(token, now=utcnow())
        if row is None:
            return None
        return InvitationPreview(
            tenant_id=row.tenant_id, organization_name=self._name, email=row.email, role=row.role
        )

    async def accept(self, token: str, user_id: UUID, *, now: datetime) -> bool:
        row = await self._open_invitation(token, now=now)
        if row is None:
            return False
        already = await self._session.scalar(
            select(MembershipRow.id).where(MembershipRow.user_id == user_id)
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

    async def _open_invitation(self, token: str, *, now: datetime) -> InvitationRow | None:
        if not token:
            return None
        row = await self._session.scalar(
            select(InvitationRow).where(InvitationRow.token_hash == hash_invitation_token(token))
        )
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            return None
        if row.expires_at is None or now >= row.expires_at:
            return None
        return row

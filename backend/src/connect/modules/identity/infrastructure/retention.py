"""Remove account data that is no longer needed."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.pending import SqlPendingRegistrations
from connect.modules.identity.infrastructure.repository import SqlSessionStore, SqlTokenStore


async def purge_ended_sessions(session: AsyncSession, *, ended_before: datetime) -> int:
    """In one organization's database: sessions that ended, and one-time tokens that
    expired, before this moment."""
    await SqlTokenStore(session).purge_expired_before(ended_before)
    return await SqlSessionStore(session).purge_ended_before(ended_before)


async def unverified_signups(session: AsyncSession, *, created_before: datetime) -> list[UUID]:
    """Control plane: the organizations of sign-ups that were never verified (D34)."""
    pending = await SqlPendingRegistrations(session).expired_unverified(
        created_before=created_before
    )
    return [item.tenant_id for item in pending]

"""Remove account data that is no longer needed."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.repository import (
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)


async def purge_ended_sessions(session: AsyncSession, *, ended_before: datetime) -> int:
    """Also drops one-time tokens that expired before the same moment."""
    await SqlTokenStore(session).purge_expired_before(ended_before)
    return await SqlSessionStore(session).purge_ended_before(ended_before)


async def unverified_users(session: AsyncSession, *, created_before: datetime) -> list[UUID]:
    """People who registered and never verified their email."""
    return await SqlUserRepository(session).unverified_created_before(created_before)


async def delete_users(session: AsyncSession, user_ids: list[UUID]) -> int:
    return await SqlUserRepository(session).delete_many(user_ids)

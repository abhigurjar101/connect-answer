"""Remove account data that is no longer needed."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from connect.modules.identity.infrastructure.repository import (
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)


def purge_ended_sessions(session: Session, *, ended_before: datetime) -> int:
    """Also drops one-time tokens that expired before the same moment."""
    SqlTokenStore(session).purge_expired_before(ended_before)
    return SqlSessionStore(session).purge_ended_before(ended_before)


def unverified_users(session: Session, *, created_before: datetime) -> list[UUID]:
    """People who registered and never verified their email."""
    return SqlUserRepository(session).unverified_created_before(created_before)


def delete_users(session: Session, user_ids: list[UUID]) -> int:
    return SqlUserRepository(session).delete_many(user_ids)

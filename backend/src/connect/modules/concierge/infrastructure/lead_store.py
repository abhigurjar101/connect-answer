"""PostgreSQL list of website leads."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.modules.concierge.application.ports import LeadRecord
from connect.modules.concierge.domain.errors import LeadStorageError
from connect.modules.concierge.infrastructure.models import LeadRow


class SqlLeadStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, record: LeadRecord) -> None:
        try:
            async with self._sessions.begin() as session:
                session.add(
                    LeadRow(
                        id=record.id,
                        created_at=record.created_at,
                        source=record.source,
                        status="new",
                        name=record.name,
                        email=record.email,
                        phone=record.phone,
                        company=record.company,
                        interest=record.interest,
                        message=record.message,
                    )
                )
        except (SQLAlchemyError, OSError) as exc:  # asyncpg raises OSError when unreachable
            raise LeadStorageError("The lead could not be saved") from exc

    async def mark_notified(self, *, reference: UUID, at: datetime) -> None:
        try:
            async with self._sessions.begin() as session:
                await session.execute(
                    update(LeadRow).where(LeadRow.id == reference).values(notified_at=at)
                )
        except (SQLAlchemyError, OSError) as exc:  # asyncpg raises OSError when unreachable
            raise LeadStorageError("The lead could not be updated") from exc

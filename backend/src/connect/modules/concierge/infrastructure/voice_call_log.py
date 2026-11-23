"""PostgreSQL record of voice call requests."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.modules.concierge.application.ports import VoiceCallRecord
from connect.modules.concierge.infrastructure.models import VoiceCallRow


class SqlVoiceCallLog:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, record: VoiceCallRecord) -> None:
        async with self._sessions.begin() as session:
            session.add(
                VoiceCallRow(
                    id=record.id,
                    created_at=record.consented_at,
                    phone=record.phone,
                    first_name=record.first_name,
                    consent_version=record.consent_version,
                    consented_at=record.consented_at,
                    client_hash=record.client_hash,
                    status="requested",
                )
            )

    async def mark_placed(self, *, reference: UUID, provider_call_id: str) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(VoiceCallRow)
                .where(VoiceCallRow.id == reference)
                .values(status="placed", provider_call_id=provider_call_id)
            )

    async def mark_failed(self, *, reference: UUID, reason: str) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(VoiceCallRow)
                .where(VoiceCallRow.id == reference)
                .values(status="failed", failure_reason=reason[:80])
            )

    async def count_for_phone_since(self, phone: str, since: datetime) -> int:
        async with self._sessions() as session:
            return int(
                await session.scalar(
                    select(func.count())
                    .select_from(VoiceCallRow)
                    .where(
                        VoiceCallRow.phone == phone,
                        VoiceCallRow.status != "failed",
                        VoiceCallRow.created_at >= since,
                    )
                )
                or 0
            )

    async def count_since(self, since: datetime) -> int:
        async with self._sessions() as session:
            return int(
                await session.scalar(
                    select(func.count())
                    .select_from(VoiceCallRow)
                    .where(VoiceCallRow.status != "failed", VoiceCallRow.created_at >= since)
                )
                or 0
            )

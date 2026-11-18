"""PostgreSQL record of voice call requests."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from connect.modules.concierge.application.ports import VoiceCallRecord
from connect.modules.concierge.infrastructure.models import VoiceCallRow


class SqlVoiceCallLog:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def add(self, record: VoiceCallRecord) -> None:
        with self._sessions.begin() as session:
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

    def mark_placed(self, *, reference: UUID, provider_call_id: str) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(VoiceCallRow)
                .where(VoiceCallRow.id == reference)
                .values(status="placed", provider_call_id=provider_call_id)
            )

    def mark_failed(self, *, reference: UUID, reason: str) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(VoiceCallRow)
                .where(VoiceCallRow.id == reference)
                .values(status="failed", failure_reason=reason[:80])
            )

    def count_for_phone_since(self, phone: str, since: datetime) -> int:
        with self._sessions() as session:
            return int(
                session.scalar(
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

    def count_since(self, since: datetime) -> int:
        with self._sessions() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(VoiceCallRow)
                    .where(VoiceCallRow.status != "failed", VoiceCallRow.created_at >= since)
                )
                or 0
            )

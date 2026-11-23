"""Transactional outbox and inbox used by module use cases."""

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.ids import new_id
from connect.platform.messaging.models import InboxRow, OutboxRow


class Inbox(Protocol):
    async def record(self, *, tenant_id: UUID, message_id: UUID, received_at: datetime) -> bool: ...


class SqlOutbox:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        message_id = new_id()
        self._session.add(
            OutboxRow(
                id=message_id,
                tenant_id=tenant_id,
                event_type=event_type,
                payload=dict(payload),
                occurred_at=occurred_at,
                published_at=None,
                attempts=0,
            )
        )
        return message_id


class SqlInbox:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, *, tenant_id: UUID, message_id: UUID, received_at: datetime) -> bool:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    InboxRow(
                        id=new_id(),
                        tenant_id=tenant_id,
                        message_id=message_id,
                        received_at=received_at,
                    )
                )
                await self._session.flush()
        except IntegrityError:
            return False
        return True

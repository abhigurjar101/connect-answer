"""Outbox relay and retention. Delivery logs the event id and type, never the payload.

Each due row is handed to the handler registered for its event type, inside a savepoint.
A handler that raises has its own work rolled back; the row is retried later with a
growing delay and is marked failed after `max_attempts`. A row with no handler is marked
published. Delivery is at least once: a handler may run again if the commit after it fails.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.messaging.models import OutboxRow

_log = structlog.get_logger()

DEFAULT_MAX_ATTEMPTS = 8
_RETRY_BASE = timedelta(seconds=30)
_RETRY_CAP = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    id: UUID
    tenant_id: UUID | None
    event_type: str
    payload: Mapping[str, object]
    occurred_at: datetime


OutboxHandler = Callable[[AsyncSession, OutboxMessage], Awaitable[None]]


def delivery_fields(*, message_id: UUID, event_type: str) -> dict[str, str]:
    return {"message_id": str(message_id), "event_type": event_type}


def retry_delay(attempts: int) -> timedelta:
    """30 seconds after the first failure, doubling each time, at most one hour."""
    return min(_RETRY_BASE * (2 ** max(attempts - 1, 0)), _RETRY_CAP)


async def deliver_row(
    session: AsyncSession,
    row: OutboxRow,
    *,
    now: datetime,
    handlers: Mapping[str, OutboxHandler],
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> bool:
    """Run the row's handler. True when the row is now published."""
    row.attempts = row.attempts + 1
    handler = handlers.get(row.event_type)
    if handler is not None:
        message = OutboxMessage(
            id=row.id,
            tenant_id=row.tenant_id,
            event_type=row.event_type,
            payload=dict(row.payload),
            occurred_at=row.occurred_at,
        )
        attempts = row.attempts
        try:
            async with session.begin_nested():
                await handler(session, message)
        except Exception as exc:
            gave_up = attempts >= max_attempts
            if gave_up:
                row.failed_at = now
            else:
                row.next_attempt_at = now + retry_delay(attempts)
            _log.warning(
                "outbox.delivery_failed",
                **delivery_fields(message_id=message.id, event_type=message.event_type),
                attempts=attempts,
                gave_up=gave_up,
                error=type(exc).__name__,
            )
            return False
    row.published_at = now
    return True


async def relay_once(
    session: AsyncSession,
    *,
    now: datetime,
    handlers: Mapping[str, OutboxHandler] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    limit: int = 100,
) -> list[dict[str, str]]:
    """Deliver the rows that are due. Rows another worker holds are skipped."""
    rows = (
        await session.scalars(
            select(OutboxRow)
            .where(
                OutboxRow.published_at.is_(None),
                OutboxRow.failed_at.is_(None),
                or_(OutboxRow.next_attempt_at.is_(None), OutboxRow.next_attempt_at <= now),
            )
            .order_by(OutboxRow.occurred_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    delivered: list[dict[str, str]] = []
    for row in rows:
        fields = delivery_fields(message_id=row.id, event_type=row.event_type)
        if await deliver_row(
            session, row, now=now, handlers=handlers or {}, max_attempts=max_attempts
        ):
            delivered.append(fields)
    return delivered


async def purge_published(session: AsyncSession, *, older_than: datetime) -> int:
    """Remove delivered rows past retention. Failed rows stay for inspection."""
    result = await session.execute(
        delete(OutboxRow).where(
            OutboxRow.published_at.is_not(None),
            OutboxRow.published_at < older_than,
        )
    )
    deleted = getattr(result, "rowcount", 0)
    return deleted if isinstance(deleted, int) else 0

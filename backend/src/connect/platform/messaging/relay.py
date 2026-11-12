"""Outbox relay and retention. Delivery logs the event id and type, never the payload."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from connect.platform.messaging.models import OutboxRow


def delivery_fields(*, message_id: UUID, event_type: str) -> dict[str, str]:
    return {"message_id": str(message_id), "event_type": event_type}


def relay_once(session: Session, *, now: datetime, limit: int = 100) -> list[dict[str, str]]:
    rows = session.scalars(
        select(OutboxRow)
        .where(OutboxRow.published_at.is_(None))
        .order_by(OutboxRow.occurred_at)
        .limit(limit)
    ).all()
    delivered: list[dict[str, str]] = []
    for row in rows:
        row.published_at = now
        row.attempts = row.attempts + 1
        delivered.append(delivery_fields(message_id=row.id, event_type=row.event_type))
    return delivered


def purge_published(session: Session, *, older_than: datetime) -> int:
    result = session.execute(
        delete(OutboxRow).where(
            OutboxRow.published_at.is_not(None),
            OutboxRow.published_at < older_than,
        )
    )
    deleted = getattr(result, "rowcount", 0)
    return deleted if isinstance(deleted, int) else 0

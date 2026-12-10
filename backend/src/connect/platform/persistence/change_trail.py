"""The field-level change trail: who added, changed or removed which record, and which of
its fields changed (final parity).

Every tenant session watches its flushes. For each ORM row it adds, changes or removes it
writes one `record_changes` row: the table and the row's key, the names of the fields that
changed, when, and who (the signed-in person, a staff member, or the system). Values are
never kept, so the trail holds no PHI; the record's own history and the hash-chained audit
log hold what they hold. Tables that are themselves logs, counters, sessions or tokens are
not watched. Raw SQL writes are not seen; a store that writes raw SQL may call
`note_change`.

The trail is not the hash-chained audit log (`audit_entry`), which is never archived. Old
trail rows can be moved to `record_changes_archive` by the organization's own keep-days
setting (off by default: everything is kept).
"""

from __future__ import annotations

from collections.abc import Iterable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    ARRAY,
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    Text,
    event,
    inspect,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session  # noqa: TID251 - flush hooks receive the sync session

ActorKind = Literal["user", "staff", "system"]
ChangeAction = Literal["added", "changed", "removed"]

_actor: ContextVar[tuple[ActorKind, UUID | None]] = ContextVar(
    "connect_change_actor", default=("system", None)
)

_metadata = MetaData()
record_changes = Table(
    "record_changes",
    _metadata,
    Column("id", PgUUID(as_uuid=True), primary_key=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("actor_kind", String(10), nullable=False),
    Column("actor_id", PgUUID(as_uuid=True)),
    Column("record_type", String(80), nullable=False),
    Column("record_id", String(200), nullable=False),
    Column("action", String(10), nullable=False),
    Column("fields", ARRAY(Text), nullable=False),
)

# Tables that are themselves a log, a count, a session or a secret: not watched.
_SKIP_EXACT = frozenset(
    {
        "record_changes",
        "record_changes_archive",
        "audit_entry",
        "outbox",
        "user_session",
        "user_token",
        "secure_links",
        "workqueue_seen",
    }
)
_SKIP_PARTS = (
    "_history",
    "_counters",
    "_events",
    "auth_event",
    "_sessions",
    "_challenges",
    "_attempts",
    "_usage",
    "_tries",
    "_log",
    "_cursors",
)
# Fields that change on every write and say nothing about who changed what.
_QUIET_FIELDS = frozenset({"updated_at", "updated_by", "version", "row_version"})
MAX_FIELDS = 60


def acting(kind: ActorKind, actor_id: UUID | None) -> None:
    """Who the work in this request or job is for. Set once the caller is known."""
    _actor.set((kind, actor_id))


def current_actor() -> tuple[ActorKind, UUID | None]:
    return _actor.get()


def watched(table: str) -> bool:
    return table not in _SKIP_EXACT and not any(part in table for part in _SKIP_PARTS)


def _key(item: Any) -> str:
    identity = inspect(item).identity
    if identity is None:
        mapper = inspect(item).mapper
        identity = tuple(getattr(item, c.key, None) for c in mapper.primary_key)
    return ":".join(str(part) for part in identity)[:200]


def _changed_fields(item: Any) -> list[str]:
    state = inspect(item)
    names: list[str] = []
    for attr in state.mapper.column_attrs:
        if attr.key in _QUIET_FIELDS:
            continue
        if state.attrs[attr.key].history.has_changes():
            names.append(attr.key)
    return names[:MAX_FIELDS]


def _rows(session: Session, now: datetime) -> list[dict[str, Any]]:
    kind, actor_id = current_actor()
    rows: list[dict[str, Any]] = []

    def add(items: Iterable[Any], action: ChangeAction) -> None:
        for item in items:
            table = getattr(inspect(item).mapper.persist_selectable, "name", "")
            if not table or not watched(table):
                continue
            fields = _changed_fields(item) if action != "removed" else []
            if action == "changed" and not fields:
                continue
            rows.append(
                {
                    "id": uuid4(),
                    "occurred_at": now,
                    "actor_kind": kind,
                    "actor_id": actor_id,
                    "record_type": table[:80],
                    "record_id": _key(item),
                    "action": action,
                    "fields": fields,
                }
            )

    add(session.new, "added")
    add(session.dirty, "changed")
    add(session.deleted, "removed")
    return rows


def watch_changes(session: AsyncSession) -> None:
    """Write the trail for each flush of this tenant session, in its own transaction."""

    def after_flush(flushed: Session, _context: object) -> None:
        rows = _rows(flushed, datetime.now(UTC))
        if rows:
            flushed.connection().execute(record_changes.insert(), rows)

    event.listen(session.sync_session, "after_flush", after_flush)


async def note_change(
    session: AsyncSession,
    *,
    record_type: str,
    record_id: str,
    action: ChangeAction,
    fields: Iterable[str] = (),
) -> None:
    """For a store that writes raw SQL: the same row the watcher writes."""
    kind, actor_id = current_actor()
    await session.execute(
        record_changes.insert(),
        [
            {
                "id": uuid4(),
                "occurred_at": datetime.now(UTC),
                "actor_kind": kind,
                "actor_id": actor_id,
                "record_type": record_type[:80],
                "record_id": record_id[:200],
                "action": action,
                "fields": list(fields)[:MAX_FIELDS],
            }
        ],
    )

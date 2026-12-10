"""Reading the organization's change trail and audit log, and archiving old trail rows
(final parity).

The trail says who added, changed or removed which record and which fields, never the
values. Archiving moves trail rows older than the organization's keep-days setting into
the archive table, where they can still be read; it is off by default. The hash-chained
audit log is never archived or removed, and can be checked end to end.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol
from uuid import UUID

from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

KEEP_CHOICES: tuple[int, ...] = (365, 730, 1095, 2555)
"""One, two or three years, or seven (a common retention for medical records)."""
MAX_PAGE = 200
MAX_SPAN_DAYS = 400


@dataclass(frozen=True, slots=True)
class TrailRow:
    id: UUID
    occurred_at: datetime
    actor_kind: str
    actor_id: UUID | None
    record_type: str
    record_id: str
    action: str
    fields: tuple[str, ...]
    archived: bool = False


@dataclass(frozen=True, slots=True)
class TrailQuery:
    record_type: str = ""
    record_id: str = ""
    actor_id: UUID | None = None
    field_name: str = ""
    since: date | None = None
    until: date | None = None
    archived: bool = False
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class LogRow:
    seq: int
    occurred_at: datetime
    actor_kind: str
    actor_id: UUID | None
    action: str
    target_type: str
    target_id: str
    detail: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LogQuery:
    action: str = ""
    actor_id: UUID | None = None
    target_type: str = ""
    target_id: str = ""
    since: date | None = None
    until: date | None = None
    limit: int = 50
    offset: int = 0


class AuditTrailStore(Protocol):
    async def trail(self, query: TrailQuery) -> tuple[list[TrailRow], int]: ...

    async def record_types(self) -> list[str]: ...

    async def log(self, query: LogQuery) -> tuple[list[LogRow], int]: ...

    async def keep_days(self, tenant_id: UUID) -> int | None: ...

    async def save_keep_days(
        self, tenant_id: UUID, days: int | None, *, by: UUID, now: datetime
    ) -> None: ...

    async def archive_before(self, cutoff: datetime) -> int: ...


def _span(since: date | None, until: date | None) -> None:
    if since and until and since > until:
        raise ValidationError("the start is after the end")
    if since and until and (until - since).days > MAX_SPAN_DAYS:
        raise ValidationError(f"look at {MAX_SPAN_DAYS} days or fewer at a time")


class AuditTrail:
    def __init__(self, store: AuditTrailStore, *, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def trail(self, query: TrailQuery) -> tuple[list[TrailRow], int]:
        _span(query.since, query.until)
        if not 1 <= query.limit <= MAX_PAGE:
            raise ValidationError(f"a page holds 1 to {MAX_PAGE} rows")
        return await self._store.trail(query)

    async def record_types(self) -> list[str]:
        return await self._store.record_types()

    async def log(self, query: LogQuery) -> tuple[list[LogRow], int]:
        _span(query.since, query.until)
        if not 1 <= query.limit <= MAX_PAGE:
            raise ValidationError(f"a page holds 1 to {MAX_PAGE} rows")
        return await self._store.log(query)

    async def keep_days(self, tenant_id: UUID) -> int | None:
        return await self._store.keep_days(tenant_id)

    async def save_keep_days(self, tenant_id: UUID, by: UUID, days: int | None) -> int | None:
        if days is not None and days not in KEEP_CHOICES:
            raise ValidationError("keep the trail for one, two, three or seven years, or always")
        await self._store.save_keep_days(tenant_id, days, by=by, now=self._now())
        return days

    async def archive(self, tenant_id: UUID) -> int:
        """The daily job: move rows older than the keep-days setting. None keeps them."""
        days = await self._store.keep_days(tenant_id)
        if days is None:
            return 0
        return await self._store.archive_before(self._now() - timedelta(days=days))

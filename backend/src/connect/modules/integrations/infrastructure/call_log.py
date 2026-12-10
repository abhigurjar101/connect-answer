"""The integration log in the platform database (pl_0008).

Adapters call outside services from worker threads with synchronous clients, and product
code reaches PostgreSQL through the async driver only (D19), as with the AI usage meter.
So a call is put on the process's `CallLogWriter` queue at once, and the writer's loop,
running on the host's event loop, writes the queue every few seconds and once more when
the host stops. The table has no column for a payload, an address or a message.

The log lives on the platform line, not in each organization's database: an adapter runs
in a shared host and often with no tenant session, the rows hold nothing private, and
staff look across organizations. Each organization reads only its own rows.
"""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import OutsideCall
from connect.modules.integrations.domain.call_log import CallFilter, LoggedCall, LogSettings

log = structlog.get_logger()

MAX_WAITING = 20_000
"""Calls kept in memory while the database cannot be reached; the oldest go first."""

_INSERT = text(
    "INSERT INTO integration_call_log (id, called_at, tenant_id, vendor, operation, outcome,"
    " duration_ms, correlation_id, status_code, error_kind) VALUES (:id, :called_at,"
    " :tenant_id, :vendor, :operation, :outcome, :duration_ms, :correlation_id, :status_code,"
    " :error_kind) ON CONFLICT (id) DO NOTHING"
)
_COLUMNS = (
    "id, called_at, tenant_id, vendor, operation, outcome, duration_ms, correlation_id,"
    " status_code, error_kind"
)


def _values(call: OutsideCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "called_at": call.called_at,
        "tenant_id": call.tenant_id,
        "vendor": call.vendor[:40],
        "operation": call.operation[:60],
        "outcome": call.outcome,
        "duration_ms": max(0, min(call.duration_ms, 86_400_000)),
        "correlation_id": call.correlation_id[:100],
        "status_code": call.status_code,
        "error_kind": call.error_kind[:80],
    }


class CallLogWriter:
    """One per process: the `CallRecorder` every adapter writes to."""

    def __init__(self, sessions: Callable[[], AsyncSession]) -> None:
        self._sessions = sessions
        self._waiting: deque[OutsideCall] = deque()
        self._lock = threading.Lock()

    def record(self, call: OutsideCall) -> None:
        with self._lock:
            if len(self._waiting) >= MAX_WAITING:
                self._waiting.popleft()
            self._waiting.append(call)

    @property
    def waiting(self) -> int:
        with self._lock:
            return len(self._waiting)

    async def flush(self) -> int:
        """Write every waiting call in one transaction. When that fails the calls wait for
        the next try, in the order they came."""
        with self._lock:
            calls = list(self._waiting)
            self._waiting.clear()
        if not calls:
            return 0
        session = self._sessions()
        try:
            await session.execute(_INSERT, [_values(call) for call in calls])
            await session.commit()
        except Exception:
            await session.rollback()
            with self._lock:
                self._waiting.extendleft(reversed(calls))
                while len(self._waiting) > MAX_WAITING:
                    self._waiting.popleft()
            log.warning("integration_log.flush_failed", waiting=len(calls))
            return 0
        finally:
            await session.close()
        return len(calls)

    async def run(self, *, stop: asyncio.Event, every: float = 5.0) -> None:
        while not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=every)
            await self.flush()
        await self.flush()


def _where(
    tenant_id: UUID | None, found: CallFilter, every_tenant: bool
) -> tuple[str, dict[str, Any]]:
    parts: list[str] = []
    params: dict[str, Any] = {}
    if not every_tenant:
        parts.append("tenant_id = :tenant_id")
        params["tenant_id"] = tenant_id
    if found.vendor:
        parts.append("vendor = :vendor")
        params["vendor"] = found.vendor
    if found.outcome:
        parts.append("outcome = :outcome")
        params["outcome"] = found.outcome
    if found.operation:
        parts.append("operation = :operation")
        params["operation"] = found.operation
    if found.correlation_id:
        parts.append("correlation_id = :correlation_id")
        params["correlation_id"] = found.correlation_id
    if found.since is not None:
        parts.append("called_at >= :since")
        params["since"] = found.since
    if found.until is not None:
        parts.append("called_at < :until")
        params["until"] = found.until
    return (" WHERE " + " AND ".join(parts)) if parts else "", params


def _row(row: Any) -> LoggedCall:
    return LoggedCall(
        id=row.id,
        called_at=row.called_at,
        tenant_id=row.tenant_id,
        vendor=row.vendor,
        operation=row.operation,
        outcome=row.outcome,
        duration_ms=int(row.duration_ms),
        correlation_id=row.correlation_id,
        status_code=row.status_code,
        error_kind=row.error_kind,
    )


class SqlCallLog:
    """`CallLogStore` on a platform session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def page(
        self,
        tenant_id: UUID | None,
        found: CallFilter,
        *,
        offset: int,
        limit: int,
        every_tenant: bool = False,
    ) -> tuple[builtins.list[LoggedCall], int]:
        where, params = _where(tenant_id, found, every_tenant)
        total = await self._session.scalar(
            text(f"SELECT count(*) FROM integration_call_log{where}"), params
        )
        rows = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM integration_call_log{where}"
                " ORDER BY called_at DESC, id LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": limit, "offset": offset},
        )
        return [_row(row) for row in rows], int(total or 0)

    async def vendors(
        self, tenant_id: UUID | None, *, every_tenant: bool = False
    ) -> builtins.list[str]:
        where, params = _where(tenant_id, CallFilter(), every_tenant)
        rows = await self._session.scalars(
            text(f"SELECT DISTINCT vendor FROM integration_call_log{where} ORDER BY vendor"),
            params,
        )
        return list(rows)

    async def settings(self, tenant_id: UUID) -> LogSettings | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT tenant_id, keep_days, updated_at, updated_by"
                    " FROM integration_log_settings WHERE tenant_id = :tenant_id"
                ),
                {"tenant_id": tenant_id},
            )
        ).first()
        if row is None:
            return None
        return LogSettings(row.tenant_id, int(row.keep_days), row.updated_at, row.updated_by)

    async def save_settings(self, settings: LogSettings) -> None:
        await self._session.execute(
            text(
                "INSERT INTO integration_log_settings (tenant_id, keep_days, updated_at,"
                " updated_by) VALUES (:tenant_id, :keep_days, :updated_at, :updated_by)"
                " ON CONFLICT (tenant_id) DO UPDATE SET keep_days = EXCLUDED.keep_days,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "tenant_id": settings.tenant_id,
                "keep_days": settings.keep_days,
                "updated_at": settings.updated_at,
                "updated_by": settings.updated_by,
            },
        )

    async def remove_older(self, now: datetime, default_days: int) -> int:
        result = await self._session.execute(
            text(
                "DELETE FROM integration_call_log c WHERE c.called_at < CAST(:now AS timestamptz) -"
                " make_interval(days => COALESCE((SELECT s.keep_days FROM"
                " integration_log_settings s WHERE s.tenant_id = c.tenant_id), :default_days))"
            ),
            {"now": now, "default_days": default_days},
        )
        return int(getattr(result, "rowcount", 0) or 0)

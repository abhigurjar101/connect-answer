"""The AI usage meter in the platform database (pl_0007).

Model calls run in worker threads with the vendor's synchronous client, and product code
reaches PostgreSQL through the async driver only (D19). So a call is put on the process's
`UsageMeter` queue at once, and the meter's loop, running on the host's event loop, writes
the queue every few seconds and once more when the host stops. The same loop keeps the set
of organizations whose new AI work is held, read once a minute, so the gate asked before a
new conversation never waits on the database. Reports, prices and limits are read and
written on the request's async session. No text of a prompt or an answer is ever written.
"""

from __future__ import annotations

import asyncio
import builtins
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.metering.domain import (
    AT_LIMIT,
    AtLimit,
    Limit,
    Price,
    UsageCall,
    UsageGroup,
    month_bounds,
    pauses_new_work,
    report_of,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger()

MAX_WAITING = 50_000
"""Calls kept in memory while the database cannot be reached; the oldest go first."""

_INSERT_CALL = text(
    "INSERT INTO ai_usage_call (id, called_at, tenant_id, employee, feature, provider, model,"
    " input_tokens, cached_tokens, output_tokens, outcome, measured, prompt_version) VALUES"
    " (:id, :called_at, :tenant_id, :employee, :feature, :provider, :model, :input_tokens,"
    " :cached_tokens, :output_tokens, :outcome, :measured, :prompt_version)"
    " ON CONFLICT (id) DO NOTHING"
)
_SWITCHES = text("SELECT feature, tenant_id FROM ai_feature_switch")
_GROUPS = (
    "SELECT (called_at AT TIME ZONE 'UTC')::date AS day, tenant_id, employee, feature,"
    " provider, model, count(*) AS calls, sum(input_tokens) AS input_tokens,"
    " sum(cached_tokens) AS cached_tokens, sum(output_tokens) AS output_tokens,"
    " count(*) FILTER (WHERE NOT measured) AS unmeasured"
    " FROM ai_usage_call WHERE called_at >= :start AND called_at < :end {where}"
    " GROUP BY 1, 2, 3, 4, 5, 6"
)
_PRICES = text(
    "SELECT id, provider, model, effective_from, input_per_million, cached_input_per_million,"
    " output_per_million, currency, starter, note, created_at, created_by FROM ai_model_price"
)
_LIMITS = "SELECT tenant_id, monthly_limit, at_limit, changed_at, changed_by FROM ai_usage_limit"


def _at_limit(value: str) -> AtLimit:
    for item in AT_LIMIT:
        if item == value:
            return item
    return "warn"


def _price(row: Any) -> Price:
    return Price(
        id=row.id,
        provider=row.provider,
        model=row.model,
        effective_from=row.effective_from,
        input_per_million=Decimal(row.input_per_million),
        cached_input_per_million=Decimal(row.cached_input_per_million),
        output_per_million=Decimal(row.output_per_million),
        currency=row.currency,
        starter=row.starter,
        note=row.note,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def _group(row: Any) -> UsageGroup:
    return UsageGroup(
        day=row.day,
        tenant_id=row.tenant_id,
        employee=row.employee,
        feature=row.feature,
        provider=row.provider,
        model=row.model,
        calls=int(row.calls),
        input_tokens=int(row.input_tokens or 0),
        cached_tokens=int(row.cached_tokens or 0),
        output_tokens=int(row.output_tokens or 0),
        unmeasured=int(row.unmeasured or 0),
    )


def _limit(row: Any) -> Limit:
    return Limit(
        tenant_id=row.tenant_id,
        monthly_limit=Decimal(row.monthly_limit) if row.monthly_limit is not None else None,
        at_limit=_at_limit(row.at_limit),
        changed_at=row.changed_at,
        changed_by=row.changed_by,
    )


def _values(call: UsageCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "called_at": call.called_at,
        "tenant_id": call.tenant_id,
        "employee": call.employee[:64],
        "feature": call.feature[:64],
        "provider": call.provider[:32],
        "model": call.model[:128],
        "input_tokens": call.input_tokens,
        "cached_tokens": call.cached_tokens,
        "output_tokens": call.output_tokens,
        "outcome": call.outcome,
        "measured": call.measured,
        "prompt_version": call.prompt_version[:64],
    }


class UsageMeter:
    """One per process: the recorder and the limit gate every metered model uses."""

    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessions = sessions
        self._now = now
        self._waiting: deque[UsageCall] = deque()
        self._lock = threading.Lock()
        self._held: frozenset[UUID] = frozenset()
        self._off: frozenset[tuple[str, UUID | None]] = frozenset()

    # Called from any thread; never waits on the database.

    def record(self, call: UsageCall) -> None:
        with self._lock:
            if len(self._waiting) >= MAX_WAITING:
                self._waiting.popleft()
                log.warning("ai_usage.dropped_oldest_call")
            self._waiting.append(call)

    def holds_new_work(self, tenant_id: UUID) -> bool:
        return tenant_id in self._held

    def switched_off(self, tenant_id: UUID | None, feature: str) -> bool:
        return (feature, None) in self._off or (feature, tenant_id) in self._off

    @property
    def waiting(self) -> int:
        with self._lock:
            return len(self._waiting)

    # On the host's event loop.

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
            await session.execute(_INSERT_CALL, [_values(call) for call in calls])
            await session.commit()
        except Exception:
            await session.rollback()
            with self._lock:
                self._waiting.extendleft(reversed(calls))
            log.exception("ai_usage.flush_failed", waiting=len(calls))
            return 0
        finally:
            await session.close()
        return len(calls)

    async def refresh_limits(self) -> frozenset[UUID]:
        """Read which organizations have reached a limit set to hold new work, and which
        features staff switched off (D46)."""
        session = self._sessions()
        try:
            store = SqlUsageStore(session)
            limits = [
                limit
                for limit in await store.limits()
                if limit.monthly_limit is not None and limit.at_limit == "pause_new_work"
            ]
            month = self._now().date().replace(day=1)
            start, end = month_bounds(month)
            prices = await store.prices() if limits else []
            held: builtins.set[UUID] = set()
            for limit in limits:
                groups = await store.groups(start, end, limit.tenant_id, every=False)
                if pauses_new_work(report_of(limit.tenant_id, month, groups, prices, limit)):
                    held.add(limit.tenant_id)
            off = frozenset(
                (str(feature), tenant) for feature, tenant in await session.execute(_SWITCHES)
            )
            await session.rollback()
        finally:
            await session.close()
        self._held = frozenset(held)
        self._off = off
        return self._held

    async def run(
        self,
        *,
        stop: asyncio.Event,
        flush_seconds: float = 2.0,
        limits_seconds: float = 60.0,
    ) -> None:
        """Write the queue every few seconds and read the held organizations every minute,
        until `stop` is set; then write what is left once more."""
        since_limits = limits_seconds
        while not stop.is_set():
            await self.flush()
            if since_limits >= limits_seconds:
                since_limits = 0.0
                try:
                    await self.refresh_limits()
                except Exception:
                    # The last known set stays; when unsure nothing new is held.
                    log.exception("ai_usage.limits_refresh_failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=flush_seconds)
            except TimeoutError:
                since_limits += flush_seconds
        await self.flush()


class SqlUsageStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def groups(
        self, start: datetime, end: datetime, tenant_id: UUID | None, *, every: bool
    ) -> builtins.list[UsageGroup]:
        if every:
            where, values = "", {}
        elif tenant_id is None:
            where, values = "AND tenant_id IS NULL", {}
        else:
            where, values = "AND tenant_id = :t", {"t": tenant_id}
        rows = await self._session.execute(
            text(_GROUPS.format(where=where)), {"start": start, "end": end, **values}
        )
        return [_group(row) for row in rows]

    async def prices(self) -> builtins.list[Price]:
        return [_price(row) for row in await self._session.execute(_PRICES)]

    async def add_price(self, price: Price) -> bool:
        added = await self._session.execute(
            text(
                "INSERT INTO ai_model_price (id, provider, model, effective_from,"
                " input_per_million, cached_input_per_million, output_per_million, currency,"
                " starter, note, created_at, created_by) VALUES (:id, :provider, :model,"
                " :effective_from, :input, :cached, :output, :currency, false, :note,"
                " :created_at, :created_by) ON CONFLICT (provider, model, effective_from)"
                " DO NOTHING"
            ),
            {
                "id": price.id,
                "provider": price.provider,
                "model": price.model,
                "effective_from": price.effective_from,
                "input": price.input_per_million,
                "cached": price.cached_input_per_million,
                "output": price.output_per_million,
                "currency": price.currency,
                "note": price.note,
                "created_at": price.created_at or utcnow(),
                "created_by": price.created_by[:200],
            },
        )
        return bool(getattr(added, "rowcount", 0))

    async def limit(self, tenant_id: UUID) -> Limit | None:
        row = (
            await self._session.execute(text(f"{_LIMITS} WHERE tenant_id = :t"), {"t": tenant_id})
        ).one_or_none()
        return _limit(row) if row is not None else None

    async def limits(self) -> builtins.list[Limit]:
        return [_limit(row) for row in await self._session.execute(text(_LIMITS))]

    async def save_limit(self, limit: Limit) -> None:
        await self._session.execute(
            text(
                "INSERT INTO ai_usage_limit (tenant_id, monthly_limit, at_limit, changed_at,"
                " changed_by) VALUES (:t, :amount, :at_limit, :at, :by)"
                " ON CONFLICT (tenant_id) DO UPDATE SET monthly_limit = excluded.monthly_limit,"
                " at_limit = excluded.at_limit, changed_at = excluded.changed_at,"
                " changed_by = excluded.changed_by"
            ),
            {
                "t": limit.tenant_id,
                "amount": limit.monthly_limit,
                "at_limit": limit.at_limit,
                "at": limit.changed_at or utcnow(),
                "by": limit.changed_by[:200],
            },
        )

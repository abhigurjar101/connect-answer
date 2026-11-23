"""One database per tenant: a bounded cache of async engines and a circuit breaker per tenant.

Blueprint 17 §1 and 20 §5.2. The cache holds at most `max_engines` engines (least recently
used goes first) and disposes engines idle longer than `idle_seconds`. An engine is rebuilt
when the tenant's credentials change (`credential_generation`). It belongs to one process
and one event loop: build it at startup, never at import.

A tenant whose database keeps failing gets an open breaker: requests fail at once with 503
`tenant_database_unavailable` instead of waiting on a dead server, and one probe is let
through after `half_open_after` seconds. Pod readiness never depends on a tenant database.

The cache's own bookkeeping never awaits between reading and writing its map, so on one
event loop it needs no lock; engines leaving the cache are disposed after.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from connect.platform.common.errors import tenant_database_unavailable
from connect.platform.persistence.urls import async_url


@dataclass(frozen=True, slots=True)
class TenantDatabase:
    """Everything needed to connect to one tenant's database."""

    tenant_key: str
    url: str
    credential_generation: int


class Disposable(Protocol):
    async def dispose(self) -> None: ...


@dataclass
class _Entry:
    engine: Any
    generation: int
    last_used: float


@dataclass
class _Breaker:
    consecutive_failures: int = 0
    window: deque[tuple[float, bool]] = field(default_factory=lambda: deque(maxlen=20))
    opened_at: float | None = None
    half_open_successes: int = 0


class CircuitBreakers:
    """Per tenant: open after 5 failures in a row, or half of the last 20 calls (at least
    10) failing within 30 seconds. Half-open after 15 seconds; closed after 3 successes."""

    def __init__(
        self,
        *,
        consecutive: int = 5,
        window_seconds: float = 30.0,
        half_open_after: float = 15.0,
        close_after: int = 3,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._consecutive = consecutive
        self._window = window_seconds
        self._half_open_after = half_open_after
        self._close_after = close_after
        self._clock = clock
        self._breakers: dict[str, _Breaker] = {}

    def allow(self, tenant_key: str) -> bool:
        breaker = self._breakers.get(tenant_key)
        if breaker is None or breaker.opened_at is None:
            return True
        return self._clock() - breaker.opened_at >= self._half_open_after

    def record(self, tenant_key: str, *, ok: bool) -> None:
        now = self._clock()
        breaker = self._breakers.setdefault(tenant_key, _Breaker())
        if breaker.opened_at is not None:
            if ok:
                breaker.half_open_successes += 1
                if breaker.half_open_successes >= self._close_after:
                    self._breakers[tenant_key] = _Breaker()
            else:
                breaker.opened_at = now
                breaker.half_open_successes = 0
            return
        breaker.window.append((now, ok))
        breaker.consecutive_failures = 0 if ok else breaker.consecutive_failures + 1
        recent = [item for item in breaker.window if now - item[0] <= self._window]
        failed = sum(1 for _, good in recent if not good)
        if breaker.consecutive_failures >= self._consecutive or (
            len(recent) >= 10 and failed * 2 >= len(recent)
        ):
            breaker.opened_at = now

    def is_open(self, tenant_key: str) -> bool:
        breaker = self._breakers.get(tenant_key)
        return breaker is not None and breaker.opened_at is not None


def default_engine(url: str, *, null_pool: bool = False) -> AsyncEngine:
    target, connect_args = async_url(url)
    if null_pool:
        return create_async_engine(target, poolclass=NullPool, connect_args=connect_args)
    return create_async_engine(
        target,
        pool_size=1,
        max_overflow=3,
        pool_timeout=5,
        pool_recycle=900,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


class TenantEngineCache:
    def __init__(
        self,
        *,
        max_engines: int = 150,
        idle_seconds: float = 300.0,
        factory: Callable[[str], Any] = default_engine,
        breakers: CircuitBreakers | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_engines
        self._idle = idle_seconds
        self._factory = factory
        self._clock = clock
        self._engines: OrderedDict[str, _Entry] = OrderedDict()
        self.breakers = breakers or CircuitBreakers(clock=clock)

    def __len__(self) -> int:
        return len(self._engines)

    async def engine(self, database: TenantDatabase) -> AsyncEngine:
        """The engine for this tenant, created on first use."""
        retired: list[Any] = []
        now = self._clock()
        entry = self._engines.get(database.tenant_key)
        if entry is not None and entry.generation != database.credential_generation:
            retired.append(entry.engine)
            del self._engines[database.tenant_key]
            entry = None
        if entry is None:
            entry = _Entry(self._factory(database.url), database.credential_generation, now)
            self._engines[database.tenant_key] = entry
        entry.last_used = now
        self._engines.move_to_end(database.tenant_key)
        retired.extend(self._evict(now))
        for engine in retired:
            # Connections already checked out finish normally and close when returned.
            await engine.dispose()
        return entry.engine

    def _evict(self, now: float) -> list[Any]:
        gone: list[Any] = []
        for key in list(self._engines):
            entry = self._engines[key]
            if now - entry.last_used > self._idle:
                gone.append(entry.engine)
                del self._engines[key]
        while len(self._engines) > self._max:
            _, entry = self._engines.popitem(last=False)
            gone.append(entry.engine)
        return gone

    async def sweep(self) -> None:
        for engine in self._evict(self._clock()):
            await engine.dispose()

    async def forget(self, tenant_key: str) -> None:
        """Drop a tenant's engine, after a credential rotation or a purge."""
        entry = self._engines.pop(tenant_key, None)
        if entry is not None:
            await entry.engine.dispose()

    async def dispose_all(self) -> None:
        entries = list(self._engines.values())
        self._engines.clear()
        for entry in entries:
            await entry.engine.dispose()

    @asynccontextmanager
    async def session(self, database: TenantDatabase) -> AsyncGenerator[AsyncSession]:
        """A session on the tenant's database. Connection failures count against the
        tenant's breaker; an open breaker fails at once with 503."""
        key = database.tenant_key
        if not self.breakers.allow(key):
            raise tenant_database_unavailable()
        engine = await self.engine(database)
        session = AsyncSession(engine, expire_on_commit=False)
        try:
            try:
                await session.connection()
            except (OperationalError, DBAPIError, OSError) as exc:
                self.breakers.record(key, ok=False)
                raise tenant_database_unavailable() from exc
            self.breakers.record(key, ok=True)
            yield session
        finally:
            await session.close()

"""The platform cache service (D44, `AIDocs/architecture/caching.md`), over the Valkey client
of ADR-013.

Stored keys look like `ca:t:{tenant_key}:v{schema}:{family}:{generation}:{key}`. The client
adds `ca:t:{tenant_key}:`, so a caller can never write another tenant's key.

Rules:

- **Never the source of truth.** Every read falls back to its loader (the database). Cache
  not configured, slow or down: the loader answers. A loader error is raised as it is, and
  nothing is stored for it, so a failed or refused lookup is never cached.
- **Every entry expires**, at most a day after it was written.
- **Invalidate after commit.** Code that changes cached data notes it on its tenant session
  (`note_change`); once that session commits, `Databases.tenant` applies the notes. A
  rolled-back change clears nothing.
- **Two ways to invalidate.** Forget one entry, or bump the family's generation for the
  tenant: every entry of the family is then unreachable and expires on its own. No key scans.
- No tokens, one-time codes, passwords or PHI in values or keys (01 §1).
"""

from __future__ import annotations

import contextlib
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import structlog
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.cache.redis import CacheUnavailable, RedisCache, TenantCache
from connect.platform.config.settings import Settings

log = structlog.get_logger()

NAMESPACE = "ca"
NOTES_KEY = "connect.cache"

_FAMILY_NAME = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_MAX_TTL_SECONDS = 24 * 3600
# A generation key outlives every entry written under it many times over: once it expires,
# the next generation is a new random value, so no entry from before can come back.
_GENERATION_TTL_SECONDS = 7 * 24 * 3600
_FIRST_GENERATION = "0"


@dataclass(frozen=True, slots=True)
class CacheFamily:
    """One kind of cached data. Change the shape of its values: raise `schema`."""

    name: str
    ttl_seconds: int
    schema: int = 1

    def __post_init__(self) -> None:
        if not _FAMILY_NAME.match(self.name):
            raise ValueError("family name must match ^[a-z][a-z0-9-]{1,31}$")
        if not 0 < self.ttl_seconds <= _MAX_TTL_SECONDS:
            raise ValueError("family TTL must be between 1 second and 1 day")
        if self.schema < 1:
            raise ValueError("family schema starts at 1")


# The signed-in person and their organization, as `/auth/me` returns it. Cleared when their
# role, membership or name changes; five minutes bounds anything missed.
SESSION = CacheFamily("session", ttl_seconds=300)


@dataclass(frozen=True, slots=True)
class Note:
    family: CacheFamily
    key: str | None
    """`None`: the whole family, for the session's tenant."""


def tenant_key(tenant_id: UUID) -> str:
    """The cache's name for a tenant: the client wants a leading letter."""
    return "t" + tenant_id.hex


def note_change(session: AsyncSession, family: CacheFamily, key: str | None = None) -> None:
    """Cached data of this tenant changes in this session: forget `key` (or the whole family)
    once the session commits. A session that is not a tenant session keeps no notes."""
    notes = session.info.get(NOTES_KEY)
    if isinstance(notes, list):
        notes.append(Note(family, key))


class TenantCacheService:
    """The cache for one tenant. Without a cache (`None`) every read goes to its loader."""

    def __init__(self, cache: TenantCache | None) -> None:
        self._cache = cache

    async def _generation(self, cache: TenantCache, family: CacheFamily) -> str:
        found = await cache.get(f"gen:{family.name}")
        return _FIRST_GENERATION if found is None else found.decode()

    @staticmethod
    def _entry(family: CacheFamily, generation: str, key: str) -> str:
        return f"v{family.schema}:{family.name}:{generation}:{key}"

    async def get_or_load[T](
        self,
        family: CacheFamily,
        key: str,
        load: Callable[[], Awaitable[T]],
        adapter: TypeAdapter[T],
    ) -> T:
        """The cached value, or `load()` stored for next time."""
        cache = self._cache
        if cache is None:
            return await load()
        try:
            entry = self._entry(family, await self._generation(cache, family), key)
            raw = await cache.get(entry)
        except CacheUnavailable:
            log.debug("cache.degraded", family=family.name)
            return await load()
        if raw is not None:
            try:
                return adapter.validate_json(raw)
            except ValidationError:
                # Written by an older shape under the same schema number: load it again.
                log.warning("cache.unreadable", family=family.name)
        value = await load()
        with contextlib.suppress(CacheUnavailable):
            await cache.set(entry, adapter.dump_json(value), ttl_seconds=family.ttl_seconds)
        return value

    async def forget(self, family: CacheFamily, key: str) -> None:
        """Drop one entry. Never raises: a cache that is down holds nothing new until its
        TTL anyway."""
        # shortcut: a read that loaded the old value just before the commit can store it
        # again just after; the family TTL bounds it. Use `bump` where that is not enough.
        cache = self._cache
        if cache is None:
            return
        try:
            await cache.delete(self._entry(family, await self._generation(cache, family), key))
        except CacheUnavailable:
            log.warning("cache.forget_failed", family=family.name)

    async def bump(self, family: CacheFamily) -> None:
        """Make every entry of the family unreachable for this tenant. Never raises."""
        cache = self._cache
        if cache is None:
            return
        try:
            await cache.set(
                f"gen:{family.name}",
                secrets.token_hex(8).encode(),
                ttl_seconds=_GENERATION_TTL_SECONDS,
            )
        except CacheUnavailable:
            log.warning("cache.bump_failed", family=family.name)

    async def apply(self, notes: list[Note]) -> None:
        bumped = {note.family for note in notes if note.key is None}
        for family in bumped:
            await self.bump(family)
        for note in notes:
            if note.key is not None and note.family not in bumped:
                await self.forget(note.family, note.key)


class CacheService:
    """The process's cache. Hand out tenant views with `for_tenant`."""

    def __init__(self, cache: RedisCache | None) -> None:
        self._cache = cache

    @property
    def enabled(self) -> bool:
        return self._cache is not None

    def for_tenant(self, tenant_id: UUID) -> TenantCacheService:
        if self._cache is None:
            return TenantCacheService(None)
        return TenantCacheService(self._cache.for_tenant(tenant_key(tenant_id)))

    async def ping(self) -> bool:
        return self._cache is not None and await self._cache.ping()

    async def aclose(self) -> None:
        if self._cache is not None:
            await self._cache.aclose()


_current: CacheService | None = None
_DISABLED = CacheService(None)


def get_cache(settings: Settings) -> CacheService:
    """The process's cache. Hosts build it at startup; this builds it on first use. An empty
    `CONNECT_CACHE_URL` gives a service that always reads through to the database."""
    global _current
    if _current is None:
        url = settings.cache_url
        _current = CacheService(RedisCache.from_url(url, namespace=NAMESPACE) if url else None)
    return _current


def current_cache() -> CacheService:
    """The cache the host opened, for code with no settings at hand (applying notes after a
    commit). A process that opened none has nothing to clear: it reads no cache either."""
    # shortcut: a write from a host that never calls `get_cache` (a worker) clears nothing;
    # its entries age out with their TTL. Open the cache in that host's startup when it writes
    # cached data.
    return _current or _DISABLED


async def set_cache(cache: CacheService | None) -> None:
    global _current
    if _current is not None and _current is not cache:
        await _current.aclose()
    _current = cache

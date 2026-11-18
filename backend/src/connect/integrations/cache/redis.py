"""Async cache client on `redis.asyncio`, for Valkey and Azure Managed Redis (ADR-013).

Rules this module enforces:

- **Core commands only**: strings, hashes, sorted sets, pub/sub and INCR/EXPIRE. No
  Redis Enterprise modules, so the same code runs on Valkey and on Managed Redis.
- **Every key carries the tenant key**: `TenantCache` is the only way to issue a command,
  and it builds `{namespace}:t:{tenant_key}:{key}` itself. Callers never write a raw key.
- **Short deadlines**: each command has a client-side timeout. A slow cache is a missing
  cache; it never holds a request.
- **The cache is never a source of truth**. `CacheUnavailable` means "degraded". For
  authorization data use `read_through_fail_closed`, which never grants on a failure.
"""

import asyncio
import contextlib
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, Self, cast

from redis.exceptions import RedisError

from connect.platform.common.errors import ServiceUnavailableError

_TENANT_KEY = re.compile(r"^[a-z][a-z0-9]{2,39}$")
_NAMESPACE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_MAX_KEY_LENGTH = 512
_DEFAULT_TIMEOUT_SECONDS = 0.25


class CacheUnavailable(ServiceUnavailableError):
    """The cache could not answer in time. Treat as a miss or as degraded."""

    code = "cache_unavailable"


class AuthorizationUnavailable(ServiceUnavailableError):
    """Neither the cache nor the source of truth could answer an authorization lookup.
    The request is refused: authorization fails closed (01 Â§10)."""

    code = "authorization_unavailable"


class _Redis(Protocol):
    """The subset of `redis.asyncio.Redis` this adapter uses."""

    async def get(self, name: str) -> bytes | None: ...

    async def set(self, name: str, value: bytes, **kwargs: Any) -> bool | None: ...

    async def delete(self, *names: str) -> int: ...

    async def exists(self, *names: str) -> int: ...

    async def expire(self, name: str, time: int) -> bool: ...

    async def ttl(self, name: str) -> int: ...

    async def incrby(self, name: str, amount: int) -> int: ...

    async def hget(self, name: str, key: str) -> bytes | None: ...

    async def hset(self, name: str, *, mapping: Mapping[str, bytes]) -> int: ...

    async def hgetall(self, name: str) -> dict[bytes, bytes]: ...

    async def hdel(self, name: str, *keys: str) -> int: ...

    async def zadd(self, name: str, mapping: Mapping[str, float]) -> int: ...

    async def zrangebyscore(self, name: str, min: float, max: float) -> list[bytes]: ...

    async def zrem(self, name: str, *values: str) -> int: ...

    async def publish(self, channel: str, message: bytes) -> int: ...

    async def ping(self) -> bool: ...

    async def aclose(self) -> None: ...


def _tenant_key(value: str) -> str:
    if not _TENANT_KEY.match(value):
        raise ValueError("tenant key must match ^[a-z][a-z0-9]{2,39}$")
    return value


def _key(value: str) -> str:
    if not value or len(value) > _MAX_KEY_LENGTH:
        raise ValueError("cache key must be 1 to 512 characters")
    if any(ch.isspace() for ch in value):
        raise ValueError("cache key must not hold whitespace")
    return value


class RedisCache:
    """Owns the connection pool. Create one per process in the host lifespan and hand
    out tenant views with `for_tenant`."""

    def __init__(
        self,
        client: _Redis,
        *,
        namespace: str = "connect",
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not _NAMESPACE.match(namespace):
            raise ValueError("namespace must match ^[a-z][a-z0-9-]{0,31}$")
        self._client = client
        self._namespace = namespace
        self._timeout = timeout_seconds

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        namespace: str = "connect",
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        max_connections: int = 50,
    ) -> Self:
        """`url` is `CONNECT_CACHE_URL`: `redis://` for Valkey, `rediss://` for Azure
        Managed Redis (TLS, port 10000)."""
        import redis.asyncio as redis_asyncio

        client = redis_asyncio.Redis.from_url(
            url,
            decode_responses=False,
            socket_timeout=timeout_seconds * 4,
            socket_connect_timeout=1.0,
            health_check_interval=30,
            max_connections=max_connections,
        )
        return cls(cast(_Redis, client), namespace=namespace, timeout_seconds=timeout_seconds)

    def for_tenant(self, tenant_key: str) -> "TenantCache":
        return TenantCache(self, _tenant_key(tenant_key))

    async def ping(self) -> bool:
        """For readiness detail. Never raises: the cache is degraded-tolerant (20 Â§5.1)."""
        try:
            return bool(await self.run(self._client.ping()))
        except CacheUnavailable:
            return False

    async def aclose(self) -> None:
        await self._client.aclose()

    def prefix_for(self, tenant_key: str) -> str:
        return f"{self._namespace}:t:{tenant_key}:"

    async def run[T](self, awaitable: Awaitable[T]) -> T:
        """Await one command with the deadline; map failures to `CacheUnavailable`."""
        try:
            async with asyncio.timeout(self._timeout):
                return await awaitable
        except (RedisError, TimeoutError, OSError) as exc:
            raise CacheUnavailable("cache did not answer") from exc

    @property
    def client(self) -> _Redis:
        return self._client


class TenantCache:
    """Commands scoped to one tenant. Every key and channel gets the tenant prefix."""

    def __init__(self, cache: RedisCache, tenant_key: str) -> None:
        self._cache = cache
        self._redis = cache.client
        self._tenant_key = tenant_key
        self._prefix = cache.prefix_for(tenant_key)

    @property
    def tenant_key(self) -> str:
        return self._tenant_key

    def key(self, key: str) -> str:
        """The full key as stored, for logs and tests."""
        return self._prefix + _key(key)

    async def _call[T](self, awaitable: Awaitable[T]) -> T:
        return await self._cache.run(awaitable)

    # Strings

    async def get(self, key: str) -> bytes | None:
        return await self._call(self._redis.get(self.key(key)))

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        """Every entry expires: there is no `set` without a TTL."""
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        await self._call(self._redis.set(self.key(key), value, ex=ttl_seconds))

    async def add(self, key: str, value: bytes, *, ttl_seconds: int) -> bool:
        """Set only when absent (SET NX). True when this call stored the value."""
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        stored = await self._call(self._redis.set(self.key(key), value, ex=ttl_seconds, nx=True))
        return bool(stored)

    async def delete(self, *keys: str) -> int:
        if not keys:
            return 0
        return await self._call(self._redis.delete(*(self.key(k) for k in keys)))

    async def exists(self, key: str) -> bool:
        return bool(await self._call(self._redis.exists(self.key(key))))

    async def expire(self, key: str, *, ttl_seconds: int) -> bool:
        return bool(await self._call(self._redis.expire(self.key(key), ttl_seconds)))

    async def ttl(self, key: str) -> int:
        return await self._call(self._redis.ttl(self.key(key)))

    async def incr(self, key: str, *, amount: int = 1, window_seconds: int) -> int:
        """Counter for rate limits. The key is created with the window as its TTL, so a
        counter can never live forever, then incremented."""
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        full = self.key(key)
        await self._call(self._redis.set(full, b"0", ex=window_seconds, nx=True))
        return await self._call(self._redis.incrby(full, amount))

    # Hashes

    async def hget(self, key: str, field: str) -> bytes | None:
        return await self._call(self._redis.hget(self.key(key), field))

    async def hset(self, key: str, values: Mapping[str, bytes], *, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        full = self.key(key)
        await self._call(self._redis.hset(full, mapping=values))
        await self._call(self._redis.expire(full, ttl_seconds))

    async def hgetall(self, key: str) -> dict[str, bytes]:
        raw = await self._call(self._redis.hgetall(self.key(key)))
        return {field.decode(): value for field, value in raw.items()}

    async def hdel(self, key: str, *fields: str) -> int:
        if not fields:
            return 0
        return await self._call(self._redis.hdel(self.key(key), *fields))

    # Sorted sets

    async def zadd(self, key: str, members: Mapping[str, float], *, ttl_seconds: int) -> int:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        full = self.key(key)
        added = await self._call(self._redis.zadd(full, members))
        await self._call(self._redis.expire(full, ttl_seconds))
        return added

    async def zrange_by_score(self, key: str, low: float, high: float) -> list[str]:
        raw = await self._call(self._redis.zrangebyscore(self.key(key), low, high))
        return [member.decode() for member in raw]

    async def zrem(self, key: str, *members: str) -> int:
        if not members:
            return 0
        return await self._call(self._redis.zrem(self.key(key), *members))

    # Pub/sub

    async def publish(self, channel: str, message: bytes) -> int:
        """Publish on the tenant's channel. Subscribers listen on `key(channel)`."""
        return await self._call(self._redis.publish(self.key(channel), message))


async def read_through_fail_closed(
    cache: TenantCache,
    key: str,
    *,
    load: Callable[[], Awaitable[bytes]],
    ttl_seconds: int,
) -> bytes:
    """Read an authorization snapshot (permissions, flags) through the cache.

    1. Cache hit: return it.
    2. Miss, or cache unavailable: call `load` (the database, the source of truth) and
       store the result best-effort.
    3. `load` fails: raise `AuthorizationUnavailable`. Nothing is ever granted from a
       guess, a stale default or an empty value.
    """
    try:
        cached = await cache.get(key)
    except CacheUnavailable:
        cached = None
    if cached is not None:
        return cached
    try:
        value = await load()
    except Exception as exc:
        raise AuthorizationUnavailable("authorization data is unavailable") from exc
    with contextlib.suppress(CacheUnavailable):
        await cache.set(key, value, ttl_seconds=ttl_seconds)
    return value

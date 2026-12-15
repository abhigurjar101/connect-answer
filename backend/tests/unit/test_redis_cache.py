"""Tenant-prefixed cache client and the fail-closed authorization helper, on a fake."""

import asyncio

import pytest

from connect.integrations.cache.redis import (
    AuthorizationUnavailable,
    CacheUnavailable,
    RedisCache,
    TenantCache,
    read_through_fail_closed,
)
from fake_redis import FakeRedis


def _tenant(key: str = "acme", *, timeout: float = 0.25) -> tuple[TenantCache, FakeRedis]:
    fake = FakeRedis()
    cache = RedisCache(fake, namespace="connect", timeout_seconds=timeout)
    return cache.for_tenant(key), fake


def test_every_key_is_prefixed_with_the_tenant() -> None:
    acme, fake = _tenant("acme")

    async def scenario() -> None:
        await acme.set("perm:42", b"snapshot", ttl_seconds=60)
        await acme.hset("profile", {"name": b"Acme"}, ttl_seconds=60)
        await acme.zadd("recent", {"a": 1.0}, ttl_seconds=60)
        await acme.publish("invalidate", b"perm:42")

    asyncio.run(scenario())
    assert set(fake.strings) == {"connect:t:acme:perm:42"}
    assert set(fake.hashes) == {"connect:t:acme:profile"}
    assert set(fake.zsets) == {"connect:t:acme:recent"}
    assert fake.published == [("connect:t:acme:invalidate", b"perm:42")]


def test_two_tenants_never_see_each_others_keys() -> None:
    fake = FakeRedis()
    cache = RedisCache(fake)
    acme, beta = cache.for_tenant("acme"), cache.for_tenant("beta")

    async def scenario() -> None:
        await acme.set("perm:1", b"acme", ttl_seconds=60)
        assert await beta.get("perm:1") is None
        assert await acme.get("perm:1") == b"acme"
        assert await beta.delete("perm:1") == 0
        assert await acme.exists("perm:1")

    asyncio.run(scenario())


@pytest.mark.parametrize("tenant_key", ["", "Acme", "1acme", "ac", "acme-co", "a" * 41, "*"])
def test_tenant_keys_follow_the_registry_rule(tenant_key: str) -> None:
    with pytest.raises(ValueError):
        RedisCache(FakeRedis()).for_tenant(tenant_key)


@pytest.mark.parametrize("key", ["", "has space", "new\nline", "k" * 513])
def test_bad_keys_are_refused(key: str) -> None:
    acme, _ = _tenant()
    with pytest.raises(ValueError):
        acme.key(key)


def test_values_always_expire() -> None:
    acme, fake = _tenant()

    async def scenario() -> None:
        with pytest.raises(ValueError):
            await acme.set("k", b"v", ttl_seconds=0)
        await acme.set("k", b"v", ttl_seconds=30)
        assert await acme.ttl("k") == 30
        assert await acme.expire("k", ttl_seconds=90)
        assert await acme.add("k", b"other", ttl_seconds=30) is False
        assert await acme.add("fresh", b"v", ttl_seconds=30) is True

    asyncio.run(scenario())
    assert fake.ttls["connect:t:acme:k"] == 90


def test_rate_limit_counter_starts_with_its_window() -> None:
    acme, fake = _tenant()

    async def scenario() -> list[int]:
        return [await acme.incr("login:1.2.3.4", window_seconds=600) for _ in range(3)]

    assert asyncio.run(scenario()) == [1, 2, 3]
    assert fake.ttls["connect:t:acme:login:1.2.3.4"] == 600


def test_hashes_and_sorted_sets_round_trip() -> None:
    acme, _ = _tenant()

    async def scenario() -> None:
        await acme.hset("h", {"a": b"1", "b": b"2"}, ttl_seconds=60)
        assert await acme.hget("h", "a") == b"1"
        assert await acme.hgetall("h") == {"a": b"1", "b": b"2"}
        assert await acme.hdel("h", "a") == 1
        await acme.zadd("z", {"x": 3.0, "y": 1.0, "z": 9.0}, ttl_seconds=60)
        assert await acme.zrange_by_score("z", 0, 5) == ["y", "x"]
        assert await acme.zrem("z", "x") == 1
        assert await acme.delete() == 0

    asyncio.run(scenario())


def test_failures_and_slowness_become_cache_unavailable() -> None:
    acme, fake = _tenant(timeout=0.05)

    async def scenario() -> None:
        fake.down = True
        with pytest.raises(CacheUnavailable):
            await acme.get("k")
        fake.down = False
        fake.slow = True
        with pytest.raises(CacheUnavailable):
            await acme.get("k")

    asyncio.run(scenario())


def test_ping_reports_degraded_instead_of_raising() -> None:
    fake = FakeRedis()
    cache = RedisCache(fake)
    assert asyncio.run(cache.ping()) is True
    fake.down = True
    assert asyncio.run(cache.ping()) is False
    asyncio.run(cache.aclose())
    assert fake.closed


def test_authorization_lookup_prefers_the_cache() -> None:
    acme, _ = _tenant()
    calls: list[str] = []

    async def load() -> bytes:
        calls.append("db")
        return b"perms-v1"

    async def scenario() -> tuple[bytes, bytes]:
        first = await read_through_fail_closed(acme, "perm:7", load=load, ttl_seconds=30)
        second = await read_through_fail_closed(acme, "perm:7", load=load, ttl_seconds=30)
        return first, second

    assert asyncio.run(scenario()) == (b"perms-v1", b"perms-v1")
    assert calls == ["db"]


def test_authorization_lookup_falls_back_to_the_database_when_the_cache_is_down() -> None:
    acme, fake = _tenant()
    fake.down = True

    async def load() -> bytes:
        return b"perms-from-db"

    result = asyncio.run(read_through_fail_closed(acme, "perm:7", load=load, ttl_seconds=30))
    assert result == b"perms-from-db"


def test_authorization_lookup_fails_closed_when_nothing_can_answer() -> None:
    acme, fake = _tenant()
    fake.down = True

    async def load() -> bytes:
        raise ConnectionError("database down")

    with pytest.raises(AuthorizationUnavailable):
        asyncio.run(read_through_fail_closed(acme, "perm:7", load=load, ttl_seconds=30))


def test_namespace_is_validated() -> None:
    with pytest.raises(ValueError):
        RedisCache(FakeRedis(), namespace="Bad Namespace")


def test_from_url_builds_a_client_without_connecting() -> None:
    cache = RedisCache.from_url("redis://localhost:6379/0", namespace="connect")
    assert cache.for_tenant("acme").key("k") == "connect:t:acme:k"
    asyncio.run(cache.aclose())

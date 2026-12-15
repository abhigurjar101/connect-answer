"""The platform cache service (D44): read through, tenant keys, invalidation, degraded mode."""

from uuid import uuid4

import pytest
from pydantic import BaseModel, TypeAdapter

from connect.integrations.cache.redis import RedisCache
from connect.platform.cache import (
    NOTES_KEY,
    SESSION,
    CacheFamily,
    CacheService,
    Note,
    note_change,
    tenant_key,
)
from connect.platform.common.errors import UnauthorizedError
from fake_redis import FakeRedis


class _Value(BaseModel):
    name: str


_ADAPTER = TypeAdapter(_Value)


class _Loader:
    def __init__(self, name: str = "Ada") -> None:
        self.name = name
        self.calls = 0

    async def __call__(self) -> _Value:
        self.calls += 1
        return _Value(name=self.name)


def _service() -> tuple[CacheService, FakeRedis]:
    fake = FakeRedis()
    return CacheService(RedisCache(fake, namespace="ca")), fake


async def test_second_read_comes_from_the_cache_under_the_tenant_prefix() -> None:
    service, fake = _service()
    tenant = uuid4()
    load = _Loader()
    cache = service.for_tenant(tenant)

    assert (await cache.get_or_load(SESSION, "u1", load, _ADAPTER)).name == "Ada"
    assert (await cache.get_or_load(SESSION, "u1", load, _ADAPTER)).name == "Ada"

    assert load.calls == 1
    stored = f"ca:t:{tenant_key(tenant)}:v1:session:0:u1"
    assert stored in fake.strings
    assert fake.ttls[stored] == SESSION.ttl_seconds


async def test_one_tenants_entry_is_never_served_to_another() -> None:
    service, _ = _service()
    first, second = _Loader("first"), _Loader("second")

    await service.for_tenant(uuid4()).get_or_load(SESSION, "u1", first, _ADAPTER)
    found = await service.for_tenant(uuid4()).get_or_load(SESSION, "u1", second, _ADAPTER)

    assert found.name == "second"


async def test_forget_and_bump_make_the_next_read_load_again() -> None:
    service, _ = _service()
    cache = service.for_tenant(uuid4())
    load = _Loader()
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)

    await cache.forget(SESSION, "u1")
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)
    await cache.bump(SESSION)
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)

    assert load.calls == 3


async def test_cache_down_reads_the_source_and_invalidation_does_not_raise() -> None:
    service, fake = _service()
    fake.down = True
    cache = service.for_tenant(uuid4())
    load = _Loader()

    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)
    await cache.apply([Note(SESSION, "u1"), Note(SESSION, None)])

    assert load.calls == 2


async def test_without_a_cache_every_read_goes_to_the_source() -> None:
    cache = CacheService(None).for_tenant(uuid4())
    load = _Loader()

    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)
    await cache.get_or_load(SESSION, "u1", load, _ADAPTER)

    assert load.calls == 2


async def test_a_refusal_is_raised_and_never_stored() -> None:
    service, fake = _service()
    cache = service.for_tenant(uuid4())

    async def refuse() -> _Value:
        raise UnauthorizedError("sign-in required")

    with pytest.raises(UnauthorizedError):
        await cache.get_or_load(SESSION, "u1", refuse, _ADAPTER)
    assert not [key for key in fake.strings if ":session:" in key]


async def test_an_unreadable_entry_is_loaded_again() -> None:
    service, fake = _service()
    tenant = uuid4()
    fake.strings[f"ca:t:{tenant_key(tenant)}:v1:session:0:u1"] = b'{"wrong": 1}'
    load = _Loader()

    found = await service.for_tenant(tenant).get_or_load(SESSION, "u1", load, _ADAPTER)

    assert found.name == "Ada"
    assert load.calls == 1


class _Session:
    def __init__(self, notes: list[Note] | None) -> None:
        self.info: dict[str, object] = {} if notes is None else {NOTES_KEY: notes}


def test_notes_are_kept_only_on_a_tenant_session() -> None:
    notes: list[Note] = []
    note_change(_Session(notes), SESSION, "u1")  # type: ignore[arg-type]
    note_change(_Session(None), SESSION, "u1")  # type: ignore[arg-type]

    assert notes == [Note(SESSION, "u1")]


@pytest.mark.parametrize(("name", "ttl"), [("Bad", 60), ("session", 0), ("session", 2 * 24 * 3600)])
def test_a_family_refuses_bad_names_and_lifetimes(name: str, ttl: int) -> None:
    with pytest.raises(ValueError):
        CacheFamily(name, ttl_seconds=ttl)

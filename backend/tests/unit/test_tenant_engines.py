"""Database per tenant, without a database: the engine cache's limits, the per-tenant
circuit breaker, what each tenant state answers, and how a tenant's address is built from
the secret store (blueprint 16 §2, 17 §1, 20 §5.2)."""

import json
from typing import Any
from uuid import uuid4

import pytest

from connect.platform.common.errors import TenantStateError
from connect.platform.persistence.tenant_engines import (
    CircuitBreakers,
    TenantDatabase,
    TenantEngineCache,
)
from connect.platform.secrets.store import MemorySecretStore
from connect.platform.tenancy.registry import TenantRecord, TenantRegistry, check_serving


class _Engine:
    def __init__(self, url: str) -> None:
        self.url = url
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _cache(**options: Any) -> tuple[TenantEngineCache, _Clock, list[_Engine]]:
    clock = _Clock()
    made: list[_Engine] = []

    def factory(url: str) -> Any:
        engine = _Engine(url)
        made.append(engine)
        return engine

    return TenantEngineCache(factory=factory, clock=clock, **options), clock, made


def _db(key: str, generation: int = 1) -> TenantDatabase:
    return TenantDatabase(
        tenant_key=key, url=f"postgresql+psycopg://h/{key}", credential_generation=generation
    )


async def test_one_engine_per_tenant_reused() -> None:
    cache, _, made = _cache()
    first = await cache.engine(_db("a"))
    assert await cache.engine(_db("a")) is first and len(made) == 1


async def test_the_least_recently_used_engine_goes_past_the_limit() -> None:
    cache, clock, made = _cache(max_engines=2)
    await cache.engine(_db("a"))
    clock.now += 1
    await cache.engine(_db("b"))
    clock.now += 1
    await cache.engine(_db("a"))
    clock.now += 1
    await cache.engine(_db("c"))
    assert len(cache) == 2
    assert made[1].disposed and not made[0].disposed


async def test_idle_engines_are_disposed() -> None:
    cache, clock, made = _cache(idle_seconds=300)
    await cache.engine(_db("a"))
    clock.now += 301
    await cache.sweep()
    assert len(cache) == 0 and made[0].disposed


async def test_new_credentials_mean_a_new_engine() -> None:
    cache, _, made = _cache()
    await cache.engine(_db("a", generation=1))
    await cache.engine(_db("a", generation=2))
    assert len(made) == 2 and made[0].disposed and len(cache) == 1


def test_the_breaker_opens_after_five_failures_and_lets_one_probe_through() -> None:
    clock = _Clock()
    breakers = CircuitBreakers(clock=clock)
    for _ in range(5):
        assert breakers.allow("a")
        breakers.record("a", ok=False)
    assert not breakers.allow("a") and breakers.allow("b")
    clock.now += 15
    assert breakers.allow("a")
    for _ in range(3):
        breakers.record("a", ok=True)
    assert not breakers.is_open("a")


def test_the_breaker_opens_when_half_of_recent_calls_fail() -> None:
    breakers = CircuitBreakers(clock=_Clock())
    for index in range(12):
        breakers.record("a", ok=index % 2 == 0)
    assert breakers.is_open("a")


def _record(status: str, **changes: Any) -> TenantRecord:
    values: dict[str, Any] = {
        "id": uuid4(),
        "key": "acme",
        "status": status,
        "database_name": "t_acme",
        "database_reference": "tenants/acme/db",
        "credential_generation": 3,
        "schema_version": "t_0002",
        "pooled_endpoint_ref": "clusters/c1/pooled",
        "direct_endpoint_ref": "clusters/c1/direct",
    }
    values.update(changes)
    return TenantRecord(**values)


@pytest.mark.parametrize(
    ("status", "code", "http", "retry"),
    [
        ("provisioning", "tenant_provisioning", 503, 30),
        ("provision_failed", "tenant_unavailable", 503, 300),
        ("suspended", "tenant_suspended", 403, None),
        ("retired", "tenant_not_found", 404, None),
        ("purged", "tenant_not_found", 404, None),
    ],
)
def test_each_state_answers_as_the_blueprint_says(
    status: str, code: str, http: int, retry: int | None
) -> None:
    with pytest.raises(TenantStateError) as caught:
        check_serving(_record(status))
    assert (caught.value.code, caught.value.status_code, caught.value.retry_after) == (
        code,
        http,
        retry,
    )
    check_serving(_record("active"))


async def test_a_tenant_address_is_built_from_the_secret_store_never_the_registry() -> None:
    secrets = MemorySecretStore(
        {
            "clusters/c1/pooled": "postgresql+psycopg://pool.example.test:6432",
            "clusters/c1/direct": "postgresql+psycopg://db.example.test:5432",
            "tenants/acme/db/app": json.dumps({"user": "t_acme_app", "password": "s3cret"}),
            "tenants/acme/db/worker": json.dumps({"user": "t_acme_worker", "password": "w0rk"}),
        }
    )
    registry = TenantRegistry(lambda: None, secrets)  # type: ignore[arg-type, return-value]
    app = await registry.database(_record("active"))
    assert app.url == "postgresql+psycopg://t_acme_app:s3cret@pool.example.test:6432/t_acme"
    assert app.credential_generation == 3
    worker = await registry.database(_record("active"), role="worker", direct=True)
    assert worker.url == "postgresql+psycopg://t_acme_worker:w0rk@db.example.test:5432/t_acme"
    assert app.tenant_key != worker.tenant_key


async def test_a_tenant_without_a_database_or_credentials_is_unavailable() -> None:
    registry = TenantRegistry(lambda: None, MemorySecretStore())  # type: ignore[arg-type, return-value]
    with pytest.raises(TenantStateError, match="being set up"):
        await registry.database(_record("active", database_name=""))
    with pytest.raises(TenantStateError) as caught:
        await registry.database(_record("active"))
    assert caught.value.code == "tenant_unavailable"

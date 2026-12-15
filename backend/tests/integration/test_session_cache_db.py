"""A cached session is cleared once a change to the person commits, never on a rollback (D44)."""

from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, TypeAdapter
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.integrations.cache.redis import RedisCache
from connect.modules.identity.infrastructure.administration import SqlAccountStore
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.platform.cache import SESSION, CacheService, set_cache
from connect.platform.common.time import utcnow
from connect.platform.persistence.databases import get_databases
from fake_redis import FakeRedis
from testsupport import DatabaseUrls, TenantDatabases

Change = Callable[[AsyncSession, UUID], Awaitable[None]]


async def _set_role(session: AsyncSession, user: UUID) -> None:
    await SqlMemberStore(session).set_role(TENANT, user, "admin")


async def _remove(session: AsyncSession, user: UUID) -> None:
    await SqlMemberStore(session).remove(TENANT, user)


async def _rename(session: AsyncSession, user: UUID) -> None:
    await SqlUserRepository(session).rename(user, "New name", now=utcnow())


async def _deactivate(session: AsyncSession, user: UUID) -> None:
    await SqlAccountStore(session).set_active(user, False, now=utcnow())


class _Seen(BaseModel):
    role: str


_ADAPTER = TypeAdapter(_Seen)


@pytest.mark.parametrize("change", [_set_role, _remove, _rename, _deactivate])
async def test_a_change_to_the_person_clears_the_cached_session_after_commit_only(
    change: Change,
    admin_engine: Engine,
    database_urls: DatabaseUrls,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    user = uuid4()
    tenant_dbs.set_role(TENANT, user, "member")
    service = CacheService(RedisCache(FakeRedis(), namespace="ca"))
    await set_cache(service)
    cache = service.for_tenant(TENANT)
    databases = get_databases(database_urls.settings())
    loads = 0

    async def load() -> _Seen:
        nonlocal loads
        loads += 1
        return _Seen(role="member")

    try:
        await cache.get_or_load(SESSION, str(user), load, _ADAPTER)

        async with databases.tenant(TENANT) as session:
            await change(session, user)
            await session.rollback()
        await cache.get_or_load(SESSION, str(user), load, _ADAPTER)
        assert loads == 1

        async with databases.tenant(TENANT) as session:
            await change(session, user)
            await session.commit()
        await cache.get_or_load(SESSION, str(user), load, _ADAPTER)
        assert loads == 2
    finally:
        await set_cache(None)

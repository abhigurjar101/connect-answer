"""The permission catalog in a tenant database: what the fleet runner writes, and what each
person ends up allowed (deny wins)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine

from connect.modules.tenants.infrastructure.fleet import sync_catalog
from connect.platform.auth.permissions import granted_level, granted_levels
from connect.platform.common.ids import new_id
from connect.platform.security.catalog import (
    FUNCTIONALITIES,
    ORGANIZATION_PEOPLE,
    ORGANIZATION_SETUP,
    Level,
)
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 18, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def organization(admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None) -> str:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    return tenant_dbs.provision(TENANT)


async def _person(tenant_dbs: TenantDatabases, role: str) -> UUID:
    user_id = new_id()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                " updated_at) VALUES (:id, :email, 'Person', :now, :now, :now)"
            ),
            {"id": user_id, "email": f"{user_id.hex[:8]}@example.test", "now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                " VALUES (:id, :tenant, :user, :role, :now)"
            ),
            {"id": new_id(), "tenant": TENANT, "user": user_id, "role": role, "now": NOW},
        )
        await session.commit()
    return user_id


async def _level(tenant_dbs: TenantDatabases, user_id: UUID, code: str) -> Level:
    async with tenant_dbs.session(TENANT) as session:
        return await granted_level(session, user_id, code)


async def test_the_catalog_is_in_every_tenant_database(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    async with tenant_dbs.session(TENANT) as session:
        codes = set(
            (await session.execute(text("SELECT code FROM auth_functionality WHERE is_active")))
            .scalars()
            .all()
        )
    assert codes == FUNCTIONALITIES


async def test_roles_start_with_what_they_could_already_do(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    owner = await _person(tenant_dbs, "owner")
    member = await _person(tenant_dbs, "member")
    assert await _level(tenant_dbs, owner, ORGANIZATION_PEOPLE) is Level.WRITE
    assert await _level(tenant_dbs, member, ORGANIZATION_SETUP) is Level.READ
    assert await _level(tenant_dbs, member, ORGANIZATION_PEOPLE) is Level.DENY
    # Someone with no role in this organization has nothing.
    assert await _level(tenant_dbs, new_id(), ORGANIZATION_SETUP) is Level.DENY


async def test_a_deny_on_one_person_wins_over_their_role(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    admin = await _person(tenant_dbs, "admin")
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO user_permission (user_id, functionality_code, level)"
                " VALUES (:user, :code, 0)"
            ),
            {"user": admin, "code": ORGANIZATION_PEOPLE},
        )
        await session.commit()
    assert await _level(tenant_dbs, admin, ORGANIZATION_PEOPLE) is Level.DENY
    assert await _level(tenant_dbs, admin, ORGANIZATION_SETUP) is Level.WRITE


async def test_many_peoples_levels_in_one_query_match_each_persons_level(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """The work board's list of who can take an order asked once per member (volume test,
    1 December 2026); `granted_levels` asks once for all, by the same rules."""
    owner = await _person(tenant_dbs, "owner")
    member = await _person(tenant_dbs, "member")
    denied = await _person(tenant_dbs, "admin")
    nobody = new_id()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO user_permission (user_id, functionality_code, level)"
                " VALUES (:user, :code, 0)"
            ),
            {"user": denied, "code": ORGANIZATION_PEOPLE},
        )
        await session.commit()
    people = [owner, member, denied, nobody]
    async with tenant_dbs.session(TENANT) as session:
        together = await granted_levels(session, people, ORGANIZATION_PEOPLE)
        assert await granted_levels(session, [], ORGANIZATION_PEOPLE) == {}
    assert together == {
        user_id: await _level(tenant_dbs, user_id, ORGANIZATION_PEOPLE) for user_id in people
    }
    assert together[denied] is Level.DENY and together[owner] is Level.WRITE


async def test_syncing_again_keeps_the_organizations_own_changes(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    member = await _person(tenant_dbs, "member")
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "UPDATE role_permission SET level = 2 WHERE role_code = 'member'"
                " AND functionality_code = :code"
            ),
            {"code": ORGANIZATION_SETUP},
        )
        await session.commit()
    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            sync_catalog(connection)
    finally:
        engine.dispose()
    assert await _level(tenant_dbs, member, ORGANIZATION_SETUP) is Level.WRITE

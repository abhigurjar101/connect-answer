"""Keeping tenants apart (ADR-002).

- The control plane keeps row-level security on the tables that still hold several tenants'
  rows (tenants, memberships, invitations, billing; decision D20), for the restricted
  application role.
- Each tenant's own data lives in its own database, reached with that tenant's own roles.
  Tenant databases have no row-level security: one tenant's roles cannot even connect to
  another tenant's database.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import column, create_engine, insert, pool, select, table, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from connect.modules.tenants.infrastructure.fleet import (
    ROLES,
    Fleet,
    database_name,
    database_reference,
    role_name,
)
from connect.modules.tenants.infrastructure.models import ProfileRow, TenantRow
from connect.platform.secrets.store import MemorySecretStore
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.registry import credential_name
from testsupport import CLUSTER_CODE, DatabaseUrls, TenantDatabases, server_base, with_database

# The control plane's old membership table. People moved into tenant databases (D30); this
# table keeps its row-level security until a later revision drops it (D20), and that is what
# these checks hold it to.
_MEMBERSHIPS = table(
    "tenant_memberships",
    column("id"),
    column("tenant_id"),
    column("user_id"),
    column("role"),
    column("created_at"),
)

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

# The tables of a tenant's own business; none of them is in the control plane any more.
TENANT_OWNED = ("tenant_profiles", "tenant_branches", "tenant_onboarding_skips", "sales_leads")

TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("44444444-4444-4444-8444-444444444444")
USER_A = UUID("33333333-3333-4333-8333-333333333333")
USER_B = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 12, tzinfo=UTC)


async def test_app_role_cannot_bypass_rls(app_session: AsyncSession) -> None:
    assert await role_enforces_rls(app_session) is True


async def test_client_cannot_read_or_write_outside_its_tenant(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)
                VALUES
                  (:tenant_a, 'A', 'tenant-a', false, :now, :now),
                  (:tenant_b, 'B', 'tenant-b', false, :now, :now)
                """
            ),
            {"tenant_a": TENANT_A, "tenant_b": TENANT_B, "now": NOW},
        )
        connection.execute(
            text(
                """
                INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)
                VALUES
                  (:membership_a, :tenant_a, :user_a, 'owner', :now),
                  (:membership_b, :tenant_b, :user_b, 'owner', :now)
                """
            ),
            {
                "membership_a": UUID("22222222-2222-4222-8222-222222222222"),
                "membership_b": UUID("66666666-6666-4666-8666-666666666666"),
                "tenant_a": TENANT_A,
                "tenant_b": TENANT_B,
                "user_a": USER_A,
                "user_b": USER_B,
                "now": NOW,
            },
        )

    await apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=TENANT_A,
        tenant_ids=frozenset({TENANT_A}),
    )
    visible = set((await app_session.scalars(select(_MEMBERSHIPS.c.tenant_id))).all())
    assert visible == {TENANT_A}

    with pytest.raises(DBAPIError):
        await app_session.execute(
            insert(_MEMBERSHIPS).values(
                id=UUID("77777777-7777-4777-8777-777777777777"),
                tenant_id=TENANT_B,
                user_id=UUID("88888888-8888-4888-8888-888888888888"),
                role="member",
                created_at=NOW,
            )
        )
    await app_session.rollback()

    await apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=None,
        tenant_ids=frozenset(),
    )
    app_session.add(
        TenantRow(
            id=UUID("99999999-9999-4999-8999-999999999999"),
            name="Unscoped",
            slug="unscoped",
            healthcare_enabled=False,
            created_at=NOW,
            updated_at=NOW,
            # A valid registry row, so only row-level security can refuse it.
            code="CA-UNSCOPED",
            key="unscoped",
            status="provisioning",
        )
    )
    with pytest.raises(DBAPIError):
        await app_session.flush()


async def test_a_person_reads_their_own_memberships_and_no_one_elses(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)
                VALUES
                  (:tenant_a, 'A', 'tenant-a', false, :now, :now),
                  (:tenant_b, 'B', 'tenant-b', false, :now, :now)
                """
            ),
            {"tenant_a": TENANT_A, "tenant_b": TENANT_B, "now": NOW},
        )
        connection.execute(
            text(
                """
                INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)
                VALUES
                  (:membership_a, :tenant_a, :user_a, 'owner', :now),
                  (:membership_b, :tenant_b, :user_b, 'owner', :now)
                """
            ),
            {
                "membership_a": UUID("22222222-2222-4222-8222-222222222222"),
                "membership_b": UUID("66666666-6666-4666-8666-666666666666"),
                "tenant_a": TENANT_A,
                "tenant_b": TENANT_B,
                "user_a": USER_A,
                "user_b": USER_B,
                "now": NOW,
            },
        )

    # Signed in, tenants not yet known: only the person's own membership is visible.
    await apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=None,
        tenant_ids=frozenset(),
        user_id=USER_A,
    )
    assert set((await app_session.scalars(select(_MEMBERSHIPS.c.user_id))).all()) == {USER_A}
    assert (await app_session.scalars(select(TenantRow.id))).all() == []

    # Knowing who you are is not a way to write: the membership still needs a tenant.
    with pytest.raises(DBAPIError):
        await app_session.execute(
            insert(_MEMBERSHIPS).values(
                id=UUID("77777777-7777-4777-8777-777777777777"),
                tenant_id=TENANT_B,
                user_id=USER_A,
                role="owner",
                created_at=NOW,
            )
        )
    await app_session.rollback()

    # No user and no tenants: nothing is visible.
    await apply_session_context(
        app_session, principal_kind="client", tenant_id=None, tenant_ids=frozenset()
    )
    assert (await app_session.scalars(select(_MEMBERSHIPS.c.user_id))).all() == []


def _two_tenants(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)"
                " VALUES (:a, 'A', 'tenant-a', false, :now, :now),"
                " (:b, 'B', 'tenant-b', false, :now, :now)"
            ),
            {"a": TENANT_A, "b": TENANT_B, "now": NOW},
        )


async def test_the_control_plane_holds_no_tenant_business_data(app_session: AsyncSession) -> None:
    found = (
        await app_session.scalars(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                " AND tablename = ANY(:names)"
            ),
            {"names": list(TENANT_OWNED)},
        )
    ).all()
    assert found == []


async def test_a_tenants_database_holds_only_its_own_rows(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _two_tenants(admin_engine)
    tenant_dbs.provision_all()
    async with tenant_dbs.session(TENANT_B) as session:
        session.add(ProfileRow(tenant_id=TENANT_B, legal_name="B LLC", updated_at=NOW))
        await session.commit()

    # Tenant A's database has nothing of B's, even asked for by B's id.
    async with tenant_dbs.session(TENANT_A) as session:
        assert (await session.scalars(select(ProfileRow.tenant_id))).all() == []
        assert await session.get(ProfileRow, TENANT_B) is None
    async with tenant_dbs.session(TENANT_B) as session:
        assert (await session.scalars(select(ProfileRow.tenant_id))).all() == [TENANT_B]


def _drop_provisioned(server: str, keys: list[str]) -> None:
    engine = create_engine(
        with_database(server, "postgres"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        with engine.connect() as connection:
            for key in keys:
                connection.exec_driver_sql(
                    f"DROP DATABASE IF EXISTS {database_name(key)} WITH (FORCE)"
                )
                for role in ROLES:
                    connection.exec_driver_sql(f"DROP ROLE IF EXISTS {role_name(key, role)}")
    finally:
        engine.dispose()


@pytest.fixture
def provisioned(
    database_urls: DatabaseUrls, admin_engine: Engine, app_engine: Engine, clean_database: None
) -> Iterator[tuple[MemorySecretStore, dict[UUID, str]]]:
    """Tenants A and B with real databases and roles, made by the provisioner."""
    _two_tenants(admin_engine)
    with admin_engine.connect() as connection:
        keys = {
            row.id: str(row.key)
            for row in connection.execute(
                text("SELECT id, key FROM tenants WHERE id IN (:a, :b)"),
                {"a": TENANT_A, "b": TENANT_B},
            )
        }
    secrets = MemorySecretStore()
    fleet = Fleet(
        control_plane=sessionmaker(bind=app_engine, expire_on_commit=False),
        admin_url=with_database(database_urls.server, "postgres"),
        secrets=secrets,
    )
    try:
        cluster = fleet.ensure_cluster(
            code=CLUSTER_CODE,
            region="test",
            direct_base=server_base(database_urls.server),
            pooled_base=server_base(database_urls.server),
        )
        for tenant_id in (TENANT_A, TENANT_B):
            fleet.provision(tenant_id, cluster=cluster)
        yield secrets, keys
    finally:
        _drop_provisioned(database_urls.server, list(keys.values()))


def _role_url(server: str, secrets: MemorySecretStore, key: str, database: str) -> str:
    credentials = json.loads(secrets.get(credential_name(database_reference(key), "app")))
    return with_database(
        server, database, user=credentials["user"], password=credentials["password"]
    )


def test_one_tenants_role_cannot_connect_to_another_tenants_database(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    provisioned: tuple[MemorySecretStore, dict[UUID, str]],
) -> None:
    secrets, keys = provisioned
    key_a, key_b = keys[TENANT_A], keys[TENANT_B]
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT key, status, database_name FROM tenants ORDER BY slug")
        ).all()
    assert [tuple(row) for row in rows] == [
        (key_a, "active", database_name(key_a)),
        (key_b, "active", database_name(key_b)),
    ]

    # A's app role works in A's own database...
    own = create_engine(
        _role_url(database_urls.server, secrets, key_a, database_name(key_a)),
        poolclass=pool.NullPool,
    )
    try:
        with own.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM tenant_profiles")).scalar() == 0
    finally:
        own.dispose()

    # ...and cannot connect to B's at all.
    other = create_engine(
        _role_url(database_urls.server, secrets, key_a, database_name(key_b)),
        poolclass=pool.NullPool,
    )
    try:
        with pytest.raises(OperationalError, match="permission denied"), other.connect():
            pass
    finally:
        other.dispose()


def test_a_tenant_database_has_no_row_level_security(
    database_urls: DatabaseUrls, provisioned: tuple[MemorySecretStore, dict[UUID, str]]
) -> None:
    _secrets, keys = provisioned
    engine = create_engine(
        with_database(database_urls.server, database_name(keys[TENANT_A])),
        poolclass=pool.NullPool,
    )
    try:
        with engine.connect() as connection:
            policies = connection.execute(text("SELECT count(*) FROM pg_policies")).scalar()
            protected = connection.execute(
                text(
                    "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace"
                    " AND relkind = 'r' AND (relrowsecurity OR relforcerowsecurity)"
                )
            ).scalar()
            tables = connection.execute(
                text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
            ).scalar()
    finally:
        engine.dispose()
    assert (policies, protected) == (0, 0)
    assert tables is not None and tables > 0

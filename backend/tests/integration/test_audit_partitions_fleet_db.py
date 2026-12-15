"""Partitions of the audit log after the fleet runner sets a tenant up (audit-design §4, §17
step 1): the current month and the next 12 exist, and an entry beyond them still inserts,
into the default partition. Provisioning runs every tenant migration: it takes minutes."""

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from connect.modules.tenants.infrastructure.fleet import (
    ROLES,
    Fleet,
    database_name,
    role_name,
)
from connect.platform.secrets.store import MemorySecretStore
from testsupport import CLUSTER_CODE, DatabaseUrls, server_base, with_database

pytestmark = [pytest.mark.integration]

TENANT = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 12, 15, tzinfo=UTC)

_INSERT = (
    "INSERT INTO audit_entry (id, occurred_at, actor_kind, action, target_type, target_id,"
    " detail) VALUES (gen_random_uuid(), :at, 'system', 'catalog.sync', '', '', '{}'::jsonb)"
    " RETURNING (SELECT pg_get_expr(c.relpartbound, c.oid) FROM pg_class c"
    " WHERE c.oid = audit_entry.tableoid)"
)


@pytest.fixture
def provisioned(
    database_urls: DatabaseUrls, admin_engine: Engine, app_engine: Engine, clean_database: None
) -> Iterator[str]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)"
                " VALUES (:id, 'A', 'tenant-a', false, :now, :now)"
            ),
            {"id": TENANT, "now": NOW},
        )
        key = connection.execute(
            text("SELECT key FROM tenants WHERE id = :id"), {"id": TENANT}
        ).scalar_one()
    fleet = Fleet(
        control_plane=sessionmaker(bind=app_engine, expire_on_commit=False),
        admin_url=with_database(database_urls.server, "postgres"),
        secrets=MemorySecretStore(),
    )
    try:
        cluster = fleet.ensure_cluster(
            code=CLUSTER_CODE,
            region="test",
            direct_base=server_base(database_urls.server),
            pooled_base=server_base(database_urls.server),
        )
        fleet.provision(TENANT, cluster=cluster)
        yield str(key)
    finally:
        engine = create_engine(
            with_database(database_urls.server, "postgres"),
            poolclass=pool.NullPool,
            isolation_level="AUTOCOMMIT",
        )
        with engine.connect() as connection:
            connection.exec_driver_sql(
                f"DROP DATABASE IF EXISTS {database_name(str(key))} WITH (FORCE)"
            )
            for role in ROLES:
                connection.exec_driver_sql(f"DROP ROLE IF EXISTS {role_name(str(key), role)}")
        engine.dispose()


def test_partitions_cover_this_month_and_the_next_twelve_and_the_rest_has_a_default(
    database_urls: DatabaseUrls, provisioned: str
) -> None:
    """Given a freshly provisioned tenant, when an entry is written in each of the 13
    months, each lands in its own monthly partition; one in 2099 lands in the default one."""
    engine = create_engine(
        with_database(database_urls.server, database_name(provisioned)), poolclass=pool.NullPool
    )
    today = datetime.now(UTC)
    try:
        with engine.begin() as connection:
            for ahead in range(13):
                month = today.month - 1 + ahead
                at = datetime(today.year + month // 12, month % 12 + 1, 15, 12, tzinfo=UTC)
                bound = connection.execute(text(_INSERT), {"at": at}).scalar_one()
                assert bound != "DEFAULT", f"no partition for {at:%Y-%m}"
            far = connection.execute(
                text(_INSERT), {"at": datetime(2099, 6, 15, 12, tzinfo=UTC)}
            ).scalar_one()
            assert far == "DEFAULT"
    finally:
        engine.dispose()


def test_the_app_and_worker_roles_cannot_change_any_partition(
    database_urls: DatabaseUrls, provisioned: str
) -> None:
    """Given a freshly provisioned tenant, the app and worker roles hold no UPDATE, DELETE or
    TRUNCATE on the audit log or any of its partitions, and cannot insert into the frozen
    first table."""
    engine = create_engine(
        with_database(database_urls.server, database_name(provisioned)), poolclass=pool.NullPool
    )
    try:
        with engine.connect() as connection:
            tables = [
                "audit_entry",
                *connection.execute(
                    text(
                        "SELECT inhrelid::regclass::text FROM pg_inherits"
                        " WHERE inhparent = 'audit_entry'::regclass"
                    )
                ).scalars(),
            ]
            assert len(tables) >= 14  # parent, default and at least 13 months
            for role in ("app", "worker"):
                name = role_name(provisioned, role)
                for table in tables:
                    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                        held = connection.execute(
                            text("SELECT has_table_privilege(:r, :t, :p)"),
                            {"r": name, "t": table, "p": privilege},
                        ).scalar_one()
                        assert not held, f"{name} holds {privilege} on {table}"
                    assert connection.execute(
                        text("SELECT has_table_privilege(:r, :t, 'INSERT')"),
                        {"r": name, "t": table},
                    ).scalar_one(), f"{name} cannot insert into {table}"
                assert not connection.execute(
                    text("SELECT has_table_privilege(:r, 'audit_entry_v1', 'INSERT')"),
                    {"r": name},
                ).scalar_one()
    finally:
        engine.dispose()

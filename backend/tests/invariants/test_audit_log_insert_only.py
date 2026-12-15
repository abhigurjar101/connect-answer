"""Invariant: the audit log is insert-only, on the table and on every monthly partition.

Rule (D37, audit-design §4, §12, §17 step 1): UPDATE, DELETE and TRUNCATE on `audit_entry`
are refused, also when aimed straight at one of its partitions (the current month's, or the
default one), and also for the table owner. `audit_entry` is partitioned by month. Needs
CONNECT_TEST_DATABASE_URL.
"""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from connect.platform.audit import AuditRecord
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 15, tzinfo=UTC)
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


@pytest.mark.parametrize("target", ["table", "current_partition", "default_partition"])
@pytest.mark.parametrize(
    "template",
    ["UPDATE {t} SET action = 'people.remove'", "DELETE FROM {t}", "TRUNCATE {t}"],
)
async def test_nobody_changes_or_removes_an_entry(
    organization: str, tenant_dbs: TenantDatabases, target: str, template: str
) -> None:
    """Given one entry in the current month and one far in the future (default partition),
    when anyone, the app role or the owner, changes or removes rows, then it is refused."""
    async with tenant_dbs.session(TENANT) as session:
        await SqlAuditLog(session).append(
            AuditRecord(actor_kind="system", actor_id=None, action="catalog.sync")
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        kind = (
            await session.execute(
                text("SELECT relkind::text FROM pg_class WHERE oid = 'audit_entry'::regclass")
            )
        ).scalar_one()
        assert kind == "p", "audit_entry must be partitioned by month"
        await session.execute(
            text(
                "INSERT INTO audit_entry (id, occurred_at, actor_kind, action, target_type,"
                " target_id, detail) VALUES (gen_random_uuid(), '2099-06-15T12:00:00Z',"
                " 'system', 'catalog.sync', '', '', '{}'::jsonb)"
            )
        )
        await session.commit()
        names = {
            "table": "audit_entry",
            "current_partition": (
                await session.execute(
                    text(
                        "SELECT tableoid::regclass::text FROM audit_entry"
                        " WHERE occurred_at < '2099-01-01' LIMIT 1"
                    )
                )
            ).scalar_one(),
            "default_partition": (
                await session.execute(
                    text(
                        "SELECT tableoid::regclass::text FROM audit_entry"
                        " WHERE occurred_at >= '2099-01-01' LIMIT 1"
                    )
                )
            ).scalar_one(),
        }
    statement = template.format(t=names[target])
    for admin in (False, True):  # the app role, and the database owner
        async with tenant_dbs.session(TENANT, admin=admin) as session:
            with pytest.raises(DBAPIError):
                await session.execute(text(statement))
            await session.rollback()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        count = (await session.execute(text("SELECT count(*) FROM audit_entry"))).scalar_one()
    assert count == 2

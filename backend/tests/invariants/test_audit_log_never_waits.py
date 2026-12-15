"""Invariant: writing an audit entry never waits for another transaction.

Rule (audit-design §4, §17 step 1): the audit log has no tenant-wide lock. An entry is a plain
insert, so two open transactions on one organization's database both write without blocking
each other (no advisory lock, no chain to serialize on). Needs CONNECT_TEST_DATABASE_URL.
"""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.platform.audit import AuditRecord
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 15, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
ACTOR = UUID("33333333-3333-4333-8333-333333333333")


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


def _entry(number: int) -> AuditRecord:
    return AuditRecord(
        actor_kind="user",
        actor_id=ACTOR,
        action="permissions.set",
        target_type="person",
        target_id=str(number),
    )


async def test_a_second_writer_does_not_wait_for_an_uncommitted_first(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """Given one open transaction with an audit entry, when a second transaction writes its
    own entry, then it completes at once (a 1 s lock timeout would otherwise fire)."""
    async with tenant_dbs.session(TENANT) as first, tenant_dbs.session(TENANT) as second:
        first_place = await SqlAuditLog(first).append(_entry(1))  # not committed
        await second.execute(text("SET LOCAL lock_timeout = '1s'"))
        second_place = await asyncio.wait_for(SqlAuditLog(second).append(_entry(2)), timeout=10)
        await second.commit()
        await first.commit()
    assert first_place != second_place
    async with tenant_dbs.session(TENANT) as session:
        count = (await session.execute(text("SELECT count(*) FROM audit_entry"))).scalar_one()
    assert count == 2

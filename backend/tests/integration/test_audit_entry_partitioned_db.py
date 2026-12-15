"""The audit log without its chain (audit-design §4, §17 step 1): one save is one `txid`, and
the tenant audit viewer still lists entries newest first with `seq`, with its filters."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.modules.tenants.application.audit_trail import LogQuery
from connect.modules.tenants.infrastructure.audit_trail_repository import SqlAuditTrailStore
from connect.platform.audit import AuditRecord
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 15, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
ACTOR = UUID("33333333-3333-4333-8333-333333333333")
OTHER = UUID("55555555-5555-4555-8555-555555555555")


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


def _entry(
    target: str, *, action: str = "permissions.set", actor: UUID | None = ACTOR
) -> AuditRecord:
    return AuditRecord(
        actor_kind="user",
        actor_id=actor,
        action=action,
        target_type="person",
        target_id=target,
        detail={"after": "deny"},
    )


async def _txids(tenant_dbs: TenantDatabases) -> dict[str, str]:
    async with tenant_dbs.session(TENANT) as session:
        rows = await session.execute(text("SELECT target_id, txid::text AS txid FROM audit_entry"))
        return {row.target_id: row.txid for row in rows}


async def test_entries_of_one_save_share_a_txid_and_other_saves_differ(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """Given two entries in one transaction and one in another, then the first two share
    a txid and the third has a different one."""
    async with tenant_dbs.session(TENANT) as session:
        log = SqlAuditLog(session)
        await log.append(_entry("a1"))
        await log.append(_entry("a2"))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        await SqlAuditLog(session).append(_entry("b1"))
        await session.commit()
    txids = await _txids(tenant_dbs)
    assert txids["a1"] == txids["a2"]
    assert txids["b1"] != txids["a1"]


async def test_the_viewer_lists_newest_first_with_seq_and_filters(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """Given entries of two actions and two actors, when the viewer store reads the log,
    then entries come newest first with seq set, and filters narrow them."""
    async with tenant_dbs.session(TENANT) as session:
        log = SqlAuditLog(session)
        first = await log.append(_entry("1", action="permissions.set"))
        second = await log.append(_entry("2", action="people.remove", actor=OTHER))
        third = await log.append(_entry("3", action="permissions.set"))
        await session.commit()
        store = SqlAuditTrailStore(session)

        rows, total = await store.log(LogQuery())
        assert total == 3
        assert [row.seq for row in rows] == [third, second, first]
        assert [row.target_id for row in rows] == ["3", "2", "1"]
        assert rows[0].detail == {"after": "deny"}

        by_action, count = await store.log(LogQuery(action="people."))
        assert (count, [row.target_id for row in by_action]) == (1, ["2"])
        by_actor, count = await store.log(LogQuery(actor_id=ACTOR))
        assert (count, [row.target_id for row in by_actor]) == (2, ["3", "1"])
        by_target, count = await store.log(LogQuery(target_type="person", target_id="1"))
        assert (count, [row.seq for row in by_target]) == (1, [first])

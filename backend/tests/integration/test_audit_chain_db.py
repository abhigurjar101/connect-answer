"""The organization's audit log in its own database (t_0004): the database chains every
entry, nobody can change or remove one, and the verifier finds it when someone does anyway
(with the triggers switched off, as only a superuser can)."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from connect.platform.audit import GENESIS, AuditRecord
from connect.platform.persistence.audit_log import SqlAuditLog, verify_chain
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 21, tzinfo=UTC)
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
        detail={"functionality": "sales_agent.leads", "after": "deny", "note": "café ✓"},
    )


async def _write(tenant_dbs: TenantDatabases, count: int) -> list[int]:
    places = []
    for number in range(count):
        async with tenant_dbs.session(TENANT) as session:
            places.append(await SqlAuditLog(session).append(_entry(number)))
            await session.commit()
    return places


async def _verify(tenant_dbs: TenantDatabases):
    async with tenant_dbs.session(TENANT) as session:
        return await verify_chain(session)


async def test_entries_are_chained_by_the_database(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    assert (await _verify(tenant_dbs)).entries == 0
    assert await _write(tenant_dbs, 3) == [1, 2, 3]
    async with tenant_dbs.session(TENANT) as session:
        rows = (
            await session.execute(
                text("SELECT chain_seq, prev_hash, entry_hash FROM audit_entry ORDER BY chain_seq")
            )
        ).all()
    assert bytes(rows[0].prev_hash) == GENESIS
    assert bytes(rows[1].prev_hash) == bytes(rows[0].entry_hash)
    assert bytes(rows[2].prev_hash) == bytes(rows[1].entry_hash)
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 3 and report.head_seq == 3
    assert report.head_hash == bytes(rows[2].entry_hash)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_entry SET action = 'people.remove' WHERE chain_seq = 1",
        "DELETE FROM audit_entry WHERE chain_seq = 1",
        "TRUNCATE audit_entry",
    ],
)
async def test_nobody_changes_or_removes_an_entry(
    organization: str, tenant_dbs: TenantDatabases, statement: str
) -> None:
    await _write(tenant_dbs, 1)
    for admin in (False, True):  # the app role, and the database owner
        async with tenant_dbs.session(TENANT, admin=admin) as session:
            with pytest.raises(DBAPIError):
                await session.execute(text(statement))
            await session.rollback()
    assert (await _verify(tenant_dbs)).entries == 1


async def test_a_value_written_by_the_caller_is_ignored(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """The place and hashes are the database's, whatever an INSERT says."""
    await _write(tenant_dbs, 1)
    async with tenant_dbs.session(TENANT) as session:
        await session.execute(
            text(
                "INSERT INTO audit_entry (chain_seq, occurred_at, actor_kind, action, prev_hash,"
                " entry_hash) VALUES (99, now(), 'system', 'people.remove', :zero, :zero)"
            ),
            {"zero": bytes(32)},
        )
        await session.commit()
    report = await _verify(tenant_dbs)
    assert report.intact and report.head_seq == 2


async def test_a_system_entry_without_an_actor_is_chained(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    async with tenant_dbs.session(TENANT) as session:
        await SqlAuditLog(session).append(
            AuditRecord(actor_kind="system", actor_id=None, action="catalog.sync")
        )
        await session.commit()
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 1


async def _tamper(tenant_dbs: TenantDatabases, statement: str) -> None:
    """What only a superuser can do: switch the triggers off and change the log."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(text("ALTER TABLE audit_entry DISABLE TRIGGER USER"))
        await session.execute(text(statement))
        await session.execute(text("ALTER TABLE audit_entry ENABLE TRIGGER USER"))
        await session.commit()


async def test_a_changed_entry_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    await _write(tenant_dbs, 3)
    await _tamper(
        tenant_dbs,
        "UPDATE audit_entry SET detail = jsonb_set(detail, '{after}', '\"write\"')"
        " WHERE chain_seq = 2",
    )
    report = await _verify(tenant_dbs)
    assert not report.intact
    assert (report.broken_at, report.reason) == (2, "the entry was changed")
    assert report.entries == 1


async def test_a_removed_entry_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    await _write(tenant_dbs, 3)
    await _tamper(tenant_dbs, "DELETE FROM audit_entry WHERE chain_seq = 2")
    report = await _verify(tenant_dbs)
    assert (report.broken_at, report.reason) == (2, "an entry is missing")


async def test_a_rewritten_hash_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    """Recomputing one entry's hash in the database is not enough: the next link breaks."""
    await _write(tenant_dbs, 3)
    await _tamper(
        tenant_dbs,
        "UPDATE audit_entry SET action = 'people.remove', entry_hash = sha256(prev_hash ||"
        " convert_to(audit_entry_canonical(chain_seq, occurred_at, actor_kind, actor_id,"
        " 'people.remove', target_type, target_id, detail), 'UTF8')) WHERE chain_seq = 2",
    )
    report = await _verify(tenant_dbs)
    assert (report.broken_at, report.reason) == (3, "the link to the previous entry")


async def test_writers_at_the_same_time_never_fork_the_chain(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    async def one(number: int) -> int:
        async with tenant_dbs.session(TENANT) as session:
            place = await SqlAuditLog(session).append(_entry(number))
            await session.commit()
            return place

    places = await asyncio.gather(*(one(number) for number in range(12)))
    assert sorted(places) == list(range(1, 13))
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 12

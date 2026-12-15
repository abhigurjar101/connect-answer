"""The organization's audit log in its own database (t_0004, t_0116).

New entries are plain inserts that nobody can change or remove. The entries written before
t_0116 stay in `audit_entry_v1`, frozen, with their hash chain; the verifier still finds it
when someone changes that chain anyway (with the triggers switched off, as only a superuser
can). The chain here is built the way t_0004's trigger built it, with the database's own
`audit_entry_canonical`, so the Python verifier is checked against the database's hashing."""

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
DETAIL = '{"functionality": "sales_agent.leads", "after": "deny", "note": "café ✓"}'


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


# One old entry as t_0004's trigger chained it: place, previous hash, hash of the canonical text.
_CHAIN_ONE = text(
    "INSERT INTO audit_entry_v1 (chain_seq, occurred_at, actor_kind, actor_id, action,"
    " target_type, target_id, detail, prev_hash, entry_hash)"
    " SELECT :seq, at, :kind, CAST(:actor AS uuid), 'permissions.set', 'person', :tid,"
    " CAST(:detail AS jsonb), prev, sha256(prev || convert_to(audit_entry_canonical(:seq, at,"
    " :kind, CAST(:actor AS uuid), 'permissions.set', 'person', :tid, CAST(:detail AS jsonb)),"
    " 'UTF8'))"
    " FROM (SELECT date_trunc('microseconds', now()) AS at, coalesce((SELECT entry_hash"
    " FROM audit_entry_v1 ORDER BY chain_seq DESC LIMIT 1), :genesis) AS prev) AS head"
)


async def _old_chain(tenant_dbs: TenantDatabases, count: int) -> None:
    """Entries as they were before t_0116; the first is a system entry without an actor."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(text("ALTER TABLE audit_entry_v1 DISABLE TRIGGER USER"))
        for seq in range(1, count + 1):
            system = seq == 1
            await session.execute(
                _CHAIN_ONE,
                {
                    "seq": seq,
                    "kind": "system" if system else "user",
                    "actor": None if system else str(ACTOR),
                    "tid": str(seq),
                    "detail": DETAIL,
                    "genesis": GENESIS,
                },
            )
        await session.execute(text("ALTER TABLE audit_entry_v1 ENABLE TRIGGER USER"))
        await session.commit()


async def _verify(tenant_dbs: TenantDatabases):
    async with tenant_dbs.session(TENANT) as session:
        return await verify_chain(session)


async def test_the_old_chain_verifies(organization: str, tenant_dbs: TenantDatabases) -> None:
    assert (await _verify(tenant_dbs)).entries == 0
    await _old_chain(tenant_dbs, 3)
    async with tenant_dbs.session(TENANT) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT chain_seq, prev_hash, entry_hash FROM audit_entry_v1 ORDER BY chain_seq"
                )
            )
        ).all()
    assert bytes(rows[0].prev_hash) == GENESIS
    assert bytes(rows[1].prev_hash) == bytes(rows[0].entry_hash)
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 3 and report.head_seq == 3
    assert report.head_hash == bytes(rows[2].entry_hash)


async def test_new_entries_are_not_part_of_the_old_chain(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    await _old_chain(tenant_dbs, 2)
    async with tenant_dbs.session(TENANT) as session:
        await SqlAuditLog(session).append(_entry(9))
        await session.commit()
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 2


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_entry SET action = 'people.remove'",
        "DELETE FROM audit_entry",
        "TRUNCATE audit_entry",
        "INSERT INTO audit_entry_v1 (chain_seq, occurred_at, actor_kind, action, prev_hash,"
        " entry_hash) VALUES (99, now(), 'system', 'people.remove',"
        " decode(repeat('00', 32), 'hex'), decode(repeat('00', 32), 'hex'))",
        "UPDATE audit_entry_v1 SET action = 'people.remove'",
        "DELETE FROM audit_entry_v1",
        "TRUNCATE audit_entry_v1",
    ],
)
async def test_nobody_changes_or_removes_an_entry(
    organization: str, tenant_dbs: TenantDatabases, statement: str
) -> None:
    await _old_chain(tenant_dbs, 1)
    async with tenant_dbs.session(TENANT) as session:
        await SqlAuditLog(session).append(_entry(1))
        await session.commit()
    for admin in (False, True):  # the app role, and the database owner
        async with tenant_dbs.session(TENANT, admin=admin) as session:
            with pytest.raises(DBAPIError):
                await session.execute(text(statement))
            await session.rollback()
    report = await _verify(tenant_dbs)
    assert report.intact and report.entries == 1
    async with tenant_dbs.session(TENANT) as session:
        count = (await session.execute(text("SELECT count(*) FROM audit_entry"))).scalar_one()
    assert count == 1


async def test_a_place_written_by_the_caller_is_refused(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    """`seq` is the database's, whatever an INSERT says."""
    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO audit_entry (id, seq, actor_kind, action)"
                    " VALUES (gen_random_uuid(), 99, 'system', 'people.remove')"
                )
            )


async def _tamper(tenant_dbs: TenantDatabases, statement: str) -> None:
    """What only a superuser can do: switch the triggers off and change the log."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(text("ALTER TABLE audit_entry_v1 DISABLE TRIGGER USER"))
        await session.execute(text(statement))
        await session.execute(text("ALTER TABLE audit_entry_v1 ENABLE TRIGGER USER"))
        await session.commit()


async def test_a_changed_entry_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    await _old_chain(tenant_dbs, 3)
    await _tamper(
        tenant_dbs,
        "UPDATE audit_entry_v1 SET detail = jsonb_set(detail, '{after}', '\"write\"')"
        " WHERE chain_seq = 2",
    )
    report = await _verify(tenant_dbs)
    assert not report.intact
    assert (report.broken_at, report.reason) == (2, "the entry was changed")
    assert report.entries == 1


async def test_a_removed_entry_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    await _old_chain(tenant_dbs, 3)
    await _tamper(tenant_dbs, "DELETE FROM audit_entry_v1 WHERE chain_seq = 2")
    report = await _verify(tenant_dbs)
    assert (report.broken_at, report.reason) == (2, "an entry is missing")


async def test_a_rewritten_hash_is_found(organization: str, tenant_dbs: TenantDatabases) -> None:
    """Recomputing one entry's hash in the database is not enough: the next link breaks."""
    await _old_chain(tenant_dbs, 3)
    await _tamper(
        tenant_dbs,
        "UPDATE audit_entry_v1 SET action = 'people.remove', entry_hash = sha256(prev_hash ||"
        " convert_to(audit_entry_canonical(chain_seq, occurred_at, actor_kind, actor_id,"
        " 'people.remove', target_type, target_id, detail), 'UTF8')) WHERE chain_seq = 2",
    )
    report = await _verify(tenant_dbs)
    assert (report.broken_at, report.reason) == (3, "the link to the previous entry")


async def test_writers_at_the_same_time_each_get_their_own_place(
    organization: str, tenant_dbs: TenantDatabases
) -> None:
    async def one(number: int) -> int:
        async with tenant_dbs.session(TENANT) as session:
            place = await SqlAuditLog(session).append(_entry(number))
            await session.commit()
            return place

    places = await asyncio.gather(*(one(number) for number in range(12)))
    assert len(set(places)) == 12
    async with tenant_dbs.session(TENANT) as session:
        count = (await session.execute(text("SELECT count(*) FROM audit_entry"))).scalar_one()
    assert count == 12

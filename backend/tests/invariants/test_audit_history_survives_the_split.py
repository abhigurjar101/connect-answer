"""Invariant: no audit history is lost or altered when `audit_entry` loses its chain.

Rule (D37, audit-design §4, §12, §17 step 1): the old table becomes `audit_entry_v1`, frozen
(refuses INSERT, UPDATE, DELETE, TRUNCATE), and its hash chain still verifies with the head
hash it had before the migration. Every old row is copied into the new `audit_entry` with
identical content, `seq` equal to the old `chain_seq`, and new entries continue above it.

The database is built at t_0114, filled, then upgraded to head. This takes minutes.
Needs CONNECT_TEST_DATABASE_URL.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.audit import GENESIS, AuditRecord, canonical, entry_hash
from connect.platform.persistence import migrations
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import shared_engine
from testsupport import DatabaseUrls, drop_database, recreate_database, with_database

pytestmark = [pytest.mark.integration, pytest.mark.migration]

_COLUMNS = "occurred_at, actor_kind, actor_id, action, target_type, target_id, detail"
_LEGACY = [
    (
        "2024-03-05T10:00:00Z",
        "user",
        "33333333-3333-4333-8333-333333333333",
        "permissions.set",
        "person",
        "7",
        '{"after": "deny", "note": "café ✓"}',
    ),
    (
        "2026-01-15T08:30:00Z",
        "staff",
        "44444444-4444-4444-8444-444444444444",
        "people.remove",
        "person",
        "8",
        '{"reason": "left"}',
    ),
    ("2026-11-20T23:59:59Z", "system", None, "catalog.sync", "", "", "{}"),
    (
        "2026-12-01T00:00:00Z",
        "user",
        "33333333-3333-4333-8333-333333333333",
        "settings.set",
        "setting",
        "x",
        '{"n": 3, "ok": true}',
    ),
]


@dataclass
class Legacy:
    url: str
    rows: list[Any]
    head_hash: bytes


def _snapshot(engine: Engine, table: str, seq: str) -> list[Any]:
    with engine.connect() as connection:
        return [
            tuple(row)
            for row in connection.execute(
                text(f"SELECT {seq}, {_COLUMNS} FROM {table} ORDER BY {seq}")
            )
        ]


@pytest.fixture(scope="module")
def legacy(database_urls: DatabaseUrls) -> Iterator[Legacy]:
    name = f"{database_urls.prefix}_audit_legacy"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        migrations.upgrade("tenant", url, "t_0114")
        with engine.begin() as connection:
            for at, kind, actor, action, ttype, tid, detail in _LEGACY:
                connection.execute(
                    text(
                        f"INSERT INTO audit_entry ({_COLUMNS}) VALUES (CAST(:at AS timestamptz),"
                        " :kind, CAST(:actor AS uuid), :action, :ttype, :tid,"
                        " CAST(:detail AS jsonb))"
                    ),
                    {"at": at, "kind": kind, "actor": actor, "action": action,
                     "ttype": ttype, "tid": tid, "detail": detail},
                )  # fmt: skip
        rows = _snapshot(engine, "audit_entry", "chain_seq")
        with engine.connect() as connection:
            head = bytes(
                connection.execute(
                    text("SELECT entry_hash FROM audit_entry ORDER BY chain_seq DESC LIMIT 1")
                ).scalar_one()
            )
        assert len(rows) == len(_LEGACY)
        migrations.upgrade("tenant", url)
        yield Legacy(url, rows, head)
    finally:
        engine.dispose()
        drop_database(database_urls.server, name)


@pytest.fixture
def engine(legacy: Legacy) -> Iterator[Engine]:
    found = create_engine(legacy.url, poolclass=pool.NullPool)
    yield found
    found.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO audit_entry_v1 (actor_kind, action) VALUES ('system', 'catalog.sync')",
        "UPDATE audit_entry_v1 SET action = 'people.remove'",
        "DELETE FROM audit_entry_v1",
        "TRUNCATE audit_entry_v1",
    ],
)
def test_the_old_table_is_frozen(legacy: Legacy, engine: Engine, statement: str) -> None:
    """Given a migrated database, when anything writes to audit_entry_v1, it is refused."""
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(text(statement))
    assert len(_snapshot(engine, "audit_entry_v1", "chain_seq")) == len(legacy.rows)


def test_the_old_chain_still_verifies_with_its_old_head(legacy: Legacy, engine: Engine) -> None:
    """The same verification as `verify_chain`, over audit_entry_v1: intact, same head hash."""
    previous, expected = GENESIS, 1
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT chain_seq, occurred_at, actor_kind, actor_id, action, target_type,"
                " target_id, detail::text AS detail_text, prev_hash, entry_hash"
                " FROM audit_entry_v1 ORDER BY chain_seq"
            )
        ).all()
    for row in rows:
        assert row.chain_seq == expected
        assert bytes(row.prev_hash) == previous
        computed = entry_hash(
            previous,
            canonical(
                chain_seq=row.chain_seq,
                occurred_at=row.occurred_at,
                actor_kind=row.actor_kind,
                actor_id=row.actor_id,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                detail_text=row.detail_text,
            ),
        )
        assert computed == bytes(row.entry_hash)
        previous, expected = computed, expected + 1
    assert expected - 1 == len(legacy.rows)
    assert previous == legacy.head_hash


def test_every_old_row_is_in_the_new_table(legacy: Legacy, engine: Engine) -> None:
    """Identical content, and seq equal to the old chain_seq."""
    with engine.connect() as connection:
        found = [
            tuple(row)
            for row in connection.execute(
                text(f"SELECT seq, {_COLUMNS} FROM audit_entry WHERE seq <= :top ORDER BY seq"),
                {"top": len(legacy.rows)},
            )
        ]
    assert found == legacy.rows


def test_old_rows_sit_in_their_own_months_and_the_default_partition_is_empty(
    legacy: Legacy, engine: Engine
) -> None:
    """Old months get partitions of their own (t_0117), so adding a month never scans or
    trips over history kept in the default partition."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT to_char(occurred_at AT TIME ZONE 'UTC', 'YYYY_MM'),"
                " tableoid::regclass::text FROM audit_entry WHERE seq <= :top"
            ),
            {"top": len(legacy.rows)},
        ).all()
        in_default = connection.execute(
            text("SELECT count(*) FROM audit_entry_default")
        ).scalar_one()
    assert len(rows) == len(legacy.rows)
    for month, partition in rows:
        assert partition == f"audit_entry_{month}"
    assert in_default == 0


async def test_the_next_entry_continues_above_the_old_ones(legacy: Legacy) -> None:
    db = shared_engine(legacy.url, null_pool=True)
    try:
        async with AsyncSession(db, expire_on_commit=False) as session:
            place = await SqlAuditLog(session).append(
                AuditRecord(actor_kind="system", actor_id=None, action="catalog.sync")
            )
            await session.commit()
    finally:
        await db.dispose()
    assert place > len(legacy.rows)

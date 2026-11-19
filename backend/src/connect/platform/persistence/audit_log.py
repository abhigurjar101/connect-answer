"""Reading and writing the organization's audit log (t_0004, `connect.platform.audit`).

`SqlAuditLog.record` adds an entry; the database's trigger gives it its place and hash.
`verify_chain` reads the log back and recomputes every hash in Python from the columns,
without the database's own functions, so a rewritten row, a removed row or a replaced
function all show up as a break.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.audit import GENESIS, AuditRecord, ChainReport, canonical, entry_hash

_BATCH = 1000

_INSERT = text(
    "INSERT INTO audit_entry (actor_kind, actor_id, action, target_type, target_id, detail)"
    " VALUES (:kind, :actor, :action, :ttype, :tid, CAST(:detail AS jsonb))"
    " RETURNING chain_seq"
)
# detail::text is the database's own rendering of the jsonb, which is what was hashed.
_READ = text(
    "SELECT chain_seq, occurred_at, actor_kind, actor_id, action, target_type, target_id,"
    " detail::text AS detail_text, prev_hash, entry_hash FROM audit_entry"
    " WHERE chain_seq > :after ORDER BY chain_seq LIMIT :limit"
)


class SqlAuditLog:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, entry: AuditRecord) -> None:
        await self.append(entry)

    async def append(self, entry: AuditRecord) -> int:
        """Add one entry in the session's transaction. Returns its place in the chain."""
        result = await self._session.execute(
            _INSERT,
            {
                "kind": entry.actor_kind,
                "actor": entry.actor_id,
                "action": entry.action,
                "ttype": entry.target_type,
                "tid": entry.target_id,
                "detail": entry.detail_json(),
            },
        )
        return int(result.scalar_one())


async def verify_chain(session: AsyncSession) -> ChainReport:
    """Walk the whole log in order and recompute every link."""
    expected = 1
    previous = GENESIS
    while True:
        rows = (await session.execute(_READ, {"after": expected - 1, "limit": _BATCH})).all()
        if not rows:
            break
        for row in rows:
            seq = int(row.chain_seq)
            held = expected - 1
            if seq != expected:
                return ChainReport(held, held, previous, expected, "an entry is missing")
            if bytes(row.prev_hash) != previous:
                return ChainReport(held, held, previous, seq, "the link to the previous entry")
            computed = entry_hash(
                previous,
                canonical(
                    chain_seq=seq,
                    occurred_at=row.occurred_at,
                    actor_kind=row.actor_kind,
                    actor_id=row.actor_id,
                    action=row.action,
                    target_type=row.target_type,
                    target_id=row.target_id,
                    detail_text=row.detail_text,
                ),
            )
            if computed != bytes(row.entry_hash):
                return ChainReport(held, held, previous, seq, "the entry was changed")
            previous = computed
            expected += 1
    return ChainReport(expected - 1, expected - 1, previous)

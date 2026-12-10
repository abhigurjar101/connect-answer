"""Vector ranking in PostgreSQL with the pgvector extension, beside the in-memory index.

The tables keep each passage's embedding as `real[]`, so they work without the extension.
When `vector` is installed in the database, this ranks candidates there: the stored array is
cast to `vector` and ordered by cosine distance (`<=>`). Without it (a developer's machine
today, checked 3 December 2026), `extension_installed` answers False and the host ranks with
`MemoryRanker` over the in-memory index instead. No extension is created here.

A table it ranks needs a text `key` column and a `real[]` `embedding` column.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.vectors.memory import MemoryVectorIndex

_TABLE = re.compile(r"^(public\.)?[a-z_][a-z0-9_]{0,62}$")


async def extension_installed(session: AsyncSession) -> bool:
    """Whether the `vector` extension is installed in this session's database."""
    found = await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
    return found.first() is not None


def _literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(v):.7g}" for v in vector) + "]"


class PgVectorRanker:
    """Ranks the candidates' stored embeddings by cosine similarity, in the database."""

    name = "pgvector"

    def __init__(self, session: AsyncSession, table: str) -> None:
        if not _TABLE.match(table):
            raise ValueError("not a table name")
        self._session = session
        self._table = table

    async def rank(
        self,
        scope: UUID,
        vector: Sequence[float],
        candidates: Sequence[tuple[str, Sequence[float]]],
        limit: int,
    ) -> list[tuple[str, float]]:
        keys = [key for key, _ in candidates]
        if not keys or not vector:
            return []
        rows = await self._session.execute(
            text(
                f"SELECT key, 1 - (embedding::vector <=> CAST(:q AS vector)) AS score"
                f" FROM {self._table} WHERE key = ANY(:keys) AND cardinality(embedding) = :size"
                " ORDER BY embedding::vector <=> CAST(:q AS vector), key LIMIT :limit"
            ),
            {"q": _literal(vector), "keys": keys, "size": len(vector), "limit": max(1, limit)},
        )
        return [(str(r.key), float(r.score)) for r in rows]


class MemoryRanker:
    """Ranks candidates with the in-memory index (one collection per scope), filling it from
    the candidates' stored embeddings the first time each is seen."""

    name = "memory"

    def __init__(self, index: MemoryVectorIndex, collection: str) -> None:
        self._index = index
        self._collection = collection

    async def rank(
        self,
        scope: UUID,
        vector: Sequence[float],
        candidates: Sequence[tuple[str, Sequence[float]]],
        limit: int,
    ) -> list[tuple[str, float]]:
        if not candidates or not vector:
            return []
        known = self._index.keys(scope, self._collection)
        fresh = [(k, v) for k, v in candidates if v and len(v) == len(vector) and k not in known]
        if fresh:
            self._index.upsert(scope, self._collection, fresh)
        wanted = {k for k, _ in candidates}
        hits = self._index.search(scope, self._collection, vector, len(known) + len(fresh))
        return [(h.key, h.score) for h in hits if h.key in wanted][: max(1, limit)]

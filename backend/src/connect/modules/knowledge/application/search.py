"""Policy search: hybrid keyword and vector search over the library's published policies and,
for an organization, its own approved sources, filtered by payer, HCPCS code, jurisdiction and
date of service. Every hit carries its citation. Public and private passages are kept apart
(the platform database and the organization's own) and only meet in the answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from connect.modules.knowledge.application.ports import (
    Embedder,
    LibraryStore,
    OrgStore,
    PassageRanker,
)
from connect.modules.knowledge.domain.passages import (
    Hit,
    Passage,
    SearchFilter,
    clean_query,
    fuse,
    keyword_scores,
    ranked,
    words,
)
from connect.modules.knowledge.domain.sources import Viewer

PUBLIC_SCOPE = UUID(int=0)
"""The vector scope of the shared library (no organization)."""
CANDIDATES = 2000
MAX_HITS = 50


@dataclass(frozen=True, slots=True)
class SearchAnswer:
    hits: tuple[Hit, ...]
    vectors: bool
    """Whether vector similarity took part (an embedding model is set up)."""
    ranker: str
    """`pgvector`, `memory` or `none`."""


class PolicySearch:
    def __init__(
        self,
        *,
        library: LibraryStore | None,
        org: OrgStore | None = None,
        embedder: Embedder | None = None,
        public_ranker: PassageRanker | None = None,
        org_ranker: PassageRanker | None = None,
        ranker_name: str = "none",
    ) -> None:
        self._library = library
        self._org = org
        self._embedder = embedder
        self._public_ranker = public_ranker
        self._org_ranker = org_ranker
        self._ranker_name = ranker_name

    async def search(
        self,
        query: str,
        where: SearchFilter,
        *,
        tenant_id: UUID | None = None,
        limit: int = 20,
        viewer: Viewer | None = None,
    ) -> SearchAnswer:
        asked = clean_query(query)
        cleaned = where.cleaned()
        terms = words(asked)
        limit = max(1, min(limit, MAX_HITS))
        public = (
            await self._library.passages(cleaned, query_words=terms, limit=CANDIDATES)
            if self._library is not None
            else []
        )
        private = (
            await self._org.passages(
                tenant_id, cleaned, query_words=terms, limit=CANDIDATES, viewer=viewer
            )
            if self._org is not None and tenant_id is not None
            else []
        )
        everything = {p.key: p for p in (*public, *private)}
        if not asked:
            chosen = list(everything.values())[:limit]
            return SearchAnswer(
                tuple(Hit(p, 0.0, None, None) for p in chosen), False, self._ranker_name
            )
        keyword = ranked(keyword_scores(asked, list(everything.values())))
        vector_lists: list[list[str]] = []
        used_vectors = False
        if self._embedder is not None and asked:
            vector = (await asyncio.to_thread(self._embedder.embed, [asked]))[0]
            public = await self._ensure_vectors(public, None)
            private = await self._ensure_vectors(private, tenant_id)
            for group, ranker, scope in (
                (public, self._public_ranker, PUBLIC_SCOPE),
                (private, self._org_ranker, tenant_id),
            ):
                if not group or ranker is None or scope is None:
                    continue
                found = await ranker.rank(
                    scope, vector, [(p.key, p.embedding) for p in group], limit * 3
                )
                vector_lists.append([key for key, score in found if score > 0])
                used_vectors = True
        keyword_rank = {key: index + 1 for index, key in enumerate(keyword)}
        vector_rank: dict[str, int] = {}
        for listing in vector_lists:
            for index, key in enumerate(listing):
                vector_rank[key] = min(vector_rank.get(key, index + 1), index + 1)
        fused = fuse([keyword, *vector_lists])
        hits = [
            Hit(everything[key], score, keyword_rank.get(key), vector_rank.get(key))
            for key, score in fused
            if key in everything
        ]
        return SearchAnswer(tuple(hits[:limit]), used_vectors, self._ranker_name)

    async def _ensure_vectors(
        self, passages: Sequence[Passage], tenant_id: UUID | None
    ) -> list[Passage]:
        """Passages without a vector of the model's size get one, and it is kept."""
        if self._embedder is None:
            return list(passages)
        size = self._embedder.dimensions
        missing = [p for p in passages if len(p.embedding) != size]
        if not missing:
            return list(passages)
        vectors = await asyncio.to_thread(
            self._embedder.embed, [f"{p.title}\n{p.text}" for p in missing]
        )
        made: Mapping[str, tuple[float, ...]] = {
            p.key: tuple(float(v) for v in vector)
            for p, vector in zip(missing, vectors, strict=True)
        }
        if tenant_id is None and self._library is not None:
            await self._library.save_embeddings(made)
        elif tenant_id is not None and self._org is not None:
            await self._org.save_embeddings(tenant_id, made)
        return [replace(p, embedding=made[p.key]) if p.key in made else p for p in passages]

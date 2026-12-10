"""Policy search: hybrid keyword and vector ranking, filtered by payer, HCPCS code,
jurisdiction and date of service; the in-memory ranker stands in for pgvector. Invented
policies only."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from uuid import uuid4

from connect.integrations.vectors.memory import MemoryVectorIndex
from connect.integrations.vectors.pgvector import MemoryRanker
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.domain.passages import (
    Passage,
    SearchFilter,
    applies,
    chunk,
    fuse,
    keyword_scores,
)
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeEmbedder,
    FixedParser,
    ListRanker,
    MemoryLibraryStore,
    MemorySnapshots,
)

POLICIES = [
    Item(
        key="L90001",
        title="Positive airway pressure devices",
        text="A positive airway pressure device is covered when the apnea hypopnea index is at"
        " least 15 events per hour.",
        hcpcs=("E0601",),
        payer="medicare",
        jurisdiction="Jurisdiction A",
        effective_from=date(2026, 1, 1),
    ),
    Item(
        key="L90002",
        title="Oxygen equipment",
        text="Home oxygen is covered when the oxygen saturation is at or below 88 percent.",
        hcpcs=("E1390",),
        payer="medicare",
        jurisdiction="Jurisdiction B",
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 6, 30),
    ),
]


def _passage(key: str, **extra: object) -> Passage:
    values: dict[str, object] = {
        "key": key,
        "scope": "public",
        "origin_id": uuid4(),
        "item_key": key,
        "ordinal": 0,
        "title": key,
        "text": "",
        "citation": key,
    }
    values.update(extra)
    return Passage(**values)  # type: ignore[arg-type]


async def _library() -> MemoryLibraryStore:
    store = MemoryLibraryStore()
    service = LibraryService(
        store,
        parsers={"cms_lcd": FixedParser(POLICIES)},
        snapshots=MemorySnapshots(),
        embedder=FakeEmbedder(),
        now=Clock(),
    )
    release = await service.load_file("cms_lcd", b"zip", "lcd.zip", by="staff@example.test")
    await service.approve(release.id, by="lead@example.test", note="")
    await service.publish(release.id, by="lead@example.test")
    return store


def test_chunks_overlap_and_filters_apply() -> None:
    pieces = chunk("word " * 600, size=1200, overlap=150)
    assert len(pieces) >= 2 and all(len(p) <= 1200 for p in pieces)
    assert chunk("   ") == []
    passage = _passage(
        "p",
        hcpcs=("E0601",),
        payer="medicare",
        jurisdiction="Jurisdiction A",
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
    )
    assert applies(
        passage, SearchFilter(payer="medicare", hcpcs="E0601", date_of_service=date(2026, 5, 1))
    )
    assert not applies(passage, SearchFilter(hcpcs="E1390"))
    assert not applies(passage, SearchFilter(payer="example-commercial"))
    assert not applies(passage, SearchFilter(date_of_service=date(2027, 1, 1)))
    assert not applies(passage, SearchFilter(jurisdiction="Jurisdiction B"))


def test_keyword_scores_and_fusion() -> None:
    a = _passage("a", text="oxygen saturation at or below 88 percent")
    b = _passage("b", text="positive airway pressure")
    scores = keyword_scores("oxygen saturation", [a, b])
    assert scores.get("a", 0) > scores.get("b", 0)
    fused = dict(fuse([["a", "b"], ["b", "a"], ["b"]]))
    assert fused["b"] > fused["a"]


async def test_search_finds_the_policy_and_cites_it() -> None:
    store = await _library()
    search = PolicySearch(
        library=store, embedder=FakeEmbedder(), public_ranker=ListRanker(), ranker_name="memory"
    )
    answer = await search.search("apnea hypopnea index", SearchFilter())
    assert answer.vectors and answer.ranker == "memory"
    top = answer.hits[0]
    assert top.passage.item_key == "L90001"
    assert "L90001" in top.passage.citation
    assert top.keyword_rank == 1 and top.vector_rank is not None


async def test_search_filters_by_code_and_date_of_service() -> None:
    store = await _library()
    search = PolicySearch(library=store)
    by_code = await search.search("covered", SearchFilter(hcpcs="e1390"))
    assert {h.passage.item_key for h in by_code.hits} == {"L90002"}
    after_end = await search.search(
        "covered", SearchFilter(hcpcs="E1390", date_of_service=date(2026, 8, 1))
    )
    assert after_end.hits == ()
    assert not by_code.vectors and by_code.ranker == "none"


async def test_missing_vectors_are_made_once_and_kept() -> None:
    store = await _library()
    for key, passage in list(store.passages_kept.items()):
        store.passages_kept[key] = replace(passage, embedding=())
    search = PolicySearch(library=store, embedder=FakeEmbedder(), public_ranker=ListRanker())
    await search.search("oxygen", SearchFilter())
    assert all(len(p.embedding) == 32 for p in store.passages_kept.values())


async def test_memory_ranker_ranks_the_candidates_per_scope() -> None:
    ranker = MemoryRanker(MemoryVectorIndex(), "knowledge")
    scope = uuid4()
    candidates = [("near", [1.0, 0.0]), ("far", [0.0, 1.0]), ("odd", [1.0])]
    found = await ranker.rank(scope, [0.9, 0.1], candidates, 5)
    assert [k for k, _ in found] == ["near", "far"]
    assert await ranker.rank(scope, [], candidates, 5) == []

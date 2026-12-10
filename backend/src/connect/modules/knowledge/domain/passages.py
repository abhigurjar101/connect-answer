"""Policy search: passages of policy text, filters, keyword scores and the fusion of the
keyword and vector rankings.

A passage is a piece of one policy (a published library release's item, or an organization's
approved source) with the metadata search filters on: payer, HCPCS codes, jurisdiction and
the dates it is in effect. Search is hybrid: the passages that fit the filters are ranked by
keyword overlap and by vector similarity, and the two rankings are fused (reciprocal rank).
Every hit carries its citation: the source, its version and the item it came from.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from connect.modules.knowledge.domain.jurisdictions import jurisdiction_terms
from connect.platform.common.errors import ValidationError

Scope = Literal["public", "organization"]

PASSAGE_SIZE = 1200
OVERLAP = 150
MAX_PASSAGES_PER_ITEM = 200
MAX_QUERY = 500
RRF_K = 60

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
    ]
)


@dataclass(frozen=True, slots=True)
class Passage:
    key: str
    scope: Scope
    origin_id: UUID
    """The library release, or the organization's source."""
    item_key: str
    ordinal: int
    title: str
    text: str
    citation: str
    """Who said it and which version, such as "LCD L33718, version 12 (CMS)"."""
    hcpcs: tuple[str, ...] = ()
    payer: str = ""
    jurisdiction: str = ""
    effective_from: date | None = None
    effective_to: date | None = None
    embedding: tuple[float, ...] = ()
    plan: str = ""
    """The one plan an organization's source is scoped to; empty: every plan of the payer
    (the shared library's policies are never plan-specific)."""


@dataclass(frozen=True, slots=True)
class SearchFilter:
    payer: str = ""
    hcpcs: str = ""
    jurisdiction: str = ""
    date_of_service: date | None = None
    plan: str = ""
    """A plan of the payer: passages for that plan and those for every plan fit."""
    state: str = ""
    """The patient's state: passages of its DME MAC jurisdiction and national ones fit."""

    def cleaned(self) -> SearchFilter:
        state = self.state.strip().upper()[:2]
        if state:
            jurisdiction_terms(state)  # refuses a code that is not a state
        return SearchFilter(
            payer=self.payer.strip().lower()[:100],
            hcpcs=self.hcpcs.strip().upper()[:5],
            jurisdiction=self.jurisdiction.strip()[:100],
            date_of_service=self.date_of_service,
            plan=" ".join(self.plan.split()).lower()[:100],
            state=state,
        )

    @property
    def state_terms(self) -> tuple[str, ...]:
        return jurisdiction_terms(self.state) if self.state else ()


@dataclass(frozen=True, slots=True)
class Hit:
    passage: Passage
    score: float
    keyword_rank: int | None
    vector_rank: int | None


def clean_query(value: str) -> str:
    text = " ".join(value.split())
    if len(text) > MAX_QUERY:
        raise ValidationError(f"a search can be at most {MAX_QUERY} characters")
    return text


def words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


def applies(passage: Passage, where: SearchFilter) -> bool:
    """Whether a passage fits the filters. An unset filter fits everything; a set one must
    match: a policy that names no code does not answer a question about one code."""
    if where.payer and passage.payer != where.payer:
        return False
    if where.hcpcs and where.hcpcs not in passage.hcpcs:
        return False
    if where.jurisdiction and where.jurisdiction.lower() not in passage.jurisdiction.lower():
        return False
    if where.plan and passage.plan and passage.plan != where.plan:
        return False
    terms = where.state_terms
    if terms and passage.jurisdiction:
        held = passage.jurisdiction.lower()
        if not any(t.lower() in held for t in terms):
            return False
    day = where.date_of_service
    if day is not None:
        if passage.effective_from is not None and passage.effective_from > day:
            return False
        if passage.effective_to is not None and passage.effective_to < day:
            return False
    return True


def chunk(text: str, size: int = PASSAGE_SIZE, overlap: int = OVERLAP) -> list[str]:
    """Policy text in pieces of about `size` characters, split at paragraph and sentence
    ends where it can, each piece starting a little before the last one ended."""
    clean = "\n".join(line.strip() for line in text.replace("\r", "").split("\n"))
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    if not clean:
        return []
    pieces: list[str] = []
    start = 0
    while start < len(clean) and len(pieces) < MAX_PASSAGES_PER_ITEM:
        end = min(len(clean), start + size)
        if end < len(clean):
            window = clean[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "))
            if cut > size // 2:
                end = start + cut + 1
        piece = clean[start:end].strip()
        if piece:
            pieces.append(piece)
        if end >= len(clean):
            break
        start = max(end - overlap, start + 1)
    return pieces


def keyword_scores(query: str, passages: Sequence[Passage]) -> dict[str, float]:
    """BM25 over the candidate passages. Codes in the query (E0601) count like words."""
    asked = set(words(query))
    if not asked or not passages:
        return {}
    docs = {p.key: Counter(words(f"{p.title} {p.text} {' '.join(p.hcpcs)}")) for p in passages}
    count = len(docs)
    average = sum(sum(d.values()) for d in docs.values()) / count or 1.0
    frequency = {w: sum(1 for d in docs.values() if w in d) for w in asked}
    found: dict[str, float] = {}
    for key, doc in docs.items():
        length = sum(doc.values())
        score = 0.0
        for word in asked:
            hits = doc.get(word, 0)
            if not hits:
                continue
            idf = math.log(1 + (count - frequency[word] + 0.5) / (frequency[word] + 0.5))
            score += idf * hits * 2.2 / (hits + 1.2 * (0.25 + 0.75 * length / average))
        if score > 0:
            found[key] = score
    return found


def ranked(scores: Mapping[str, float]) -> list[str]:
    return [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def fuse(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank) for each key it ranks."""
    total: dict[str, float] = {}
    for listing in rankings:
        for rank, key in enumerate(listing, start=1):
            total[key] = total.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))

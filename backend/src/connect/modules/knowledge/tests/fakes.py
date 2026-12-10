"""In-memory stand-ins for the knowledge ports. No database, no download, no model."""

from __future__ import annotations

import builtins
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.knowledge.application.ports import ParsedRelease
from connect.modules.knowledge.domain.library import (
    CATALOGUE,
    Change,
    Item,
    OrgImpact,
    Release,
    Source,
    SourceInfo,
)
from connect.modules.knowledge.domain.passages import Passage, SearchFilter, applies, words
from connect.modules.knowledge.domain.policy_rules import GoldenCase
from connect.modules.knowledge.domain.sources import (
    HistoryLine,
    OrgSource,
    Proposal,
    Viewer,
    may_see,
)
from connect.modules.knowledge.domain.terms import TermsAcceptance

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class MemoryLibraryStore:
    def __init__(self) -> None:
        self.sources_kept = {
            info.code: Source(
                code=info.code,
                name=info.name,
                publisher=info.publisher,
                kind=info.kind,
                access=info.access,
                url=info.url,
                licence_note=info.licence_note,
                cadence=info.cadence,
                active=True,
                auto_check=False,
                updated_at=NOW,
                updated_by="seed",
            )
            for info in CATALOGUE
        }
        self.releases_kept: dict[UUID, Release] = {}
        self.items_kept: dict[UUID, dict[str, Item]] = {}
        self.changes_kept: dict[UUID, Change] = {}
        self.passages_kept: dict[str, Passage] = {}

    async def sources(self) -> builtins.list[Source]:
        return sorted(self.sources_kept.values(), key=lambda s: s.code)

    async def source(self, code: str) -> Source | None:
        return self.sources_kept.get(code)

    async def save_source(self, source: Source) -> None:
        self.sources_kept[source.code] = source

    async def ensure_source(self, info: SourceInfo) -> None:
        if info.code in self.sources_kept:
            return
        self.sources_kept[info.code] = Source(
            code=info.code,
            name=info.name,
            publisher=info.publisher,
            kind=info.kind,
            access=info.access,
            url=info.url,
            licence_note=info.licence_note,
            cadence=info.cadence,
            active=True,
            auto_check=False,
            updated_at=NOW,
            updated_by="seed",
        )

    async def releases(
        self, source_code: str, *, limit: int, offset: int
    ) -> tuple[builtins.list[Release], int]:
        rows = sorted(
            (r for r in self.releases_kept.values() if r.source_code == source_code),
            key=lambda r: r.retrieved_at,
            reverse=True,
        )
        return rows[offset : offset + limit], len(rows)

    async def release(self, release_id: UUID, *, lock: bool = False) -> Release | None:
        return self.releases_kept.get(release_id)

    async def published(self, source_code: str, *, lock: bool = False) -> Release | None:
        found = [
            r
            for r in self.releases_kept.values()
            if r.source_code == source_code and r.state == "published"
        ]
        assert len(found) <= 1, "two published releases of one source"
        return found[0] if found else None

    async def latest_superseded(self, source_code: str, *, before: UUID) -> Release | None:
        return None

    async def same_file(self, source_code: str, sha256: str) -> Release | None:
        for r in self.releases_kept.values():
            if r.source_code == source_code and r.sha256 == sha256 and r.state != "rejected":
                return r
        return None

    async def pending_counts(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for r in self.releases_kept.values():
            if r.state in ("pending", "approved"):
                found[r.source_code] = found.get(r.source_code, 0) + 1
        return found

    async def add_release(self, release: Release, items: Sequence[Item]) -> None:
        self.releases_kept[release.id] = release
        self.items_kept[release.id] = {i.key: i for i in items}

    async def save_release(self, release: Release) -> None:
        self.releases_kept[release.id] = release
        assert (
            len(
                [
                    r
                    for r in self.releases_kept.values()
                    if r.source_code == release.source_code and r.state == "published"
                ]
            )
            <= 1
        ), "two published releases of one source"

    async def fingerprints(self, release_id: UUID) -> dict[str, str]:
        return {k: i.fingerprint() for k, i in self.items_kept.get(release_id, {}).items()}

    async def items(
        self, release_id: UUID, *, query: str, limit: int, offset: int
    ) -> tuple[builtins.list[Item], int]:
        rows = sorted(self.items_kept.get(release_id, {}).values(), key=lambda i: i.key)
        if query:
            q = query.lower()
            rows = [
                i
                for i in rows
                if q in i.key.lower() or q in i.title.lower() or query.upper() in i.hcpcs
            ]
        return rows[offset : offset + limit], len(rows)

    async def items_by_key(self, release_id: UUID, keys: Sequence[str]) -> builtins.list[Item]:
        kept = self.items_kept.get(release_id, {})
        return [kept[k] for k in keys if k in kept]

    async def item(self, release_id: UUID, key: str) -> Item | None:
        return self.items_kept.get(release_id, {}).get(key)

    async def items_relating(self, release_id: UUID, lcd: str) -> builtins.list[Item]:
        rows = self.items_kept.get(release_id, {}).values()
        return sorted(
            (i for i in rows if lcd in (i.body.get("related_lcds") or [])), key=lambda i: i.key
        )

    async def add_change(self, change: Change) -> None:
        self.changes_kept[change.id] = change

    async def save_change(self, change: Change) -> None:
        self.changes_kept[change.id] = change

    async def change_of(self, release_id: UUID) -> Change | None:
        found = [c for c in self.changes_kept.values() if c.release_id == release_id]
        return max(found, key=lambda c: c.created_at) if found else None

    async def changes(
        self, *, published_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Change], int]:
        rows = [
            c
            for c in self.changes_kept.values()
            if not published_only or c.state in ("published", "recorded")
        ]
        rows.sort(key=lambda c: c.decided_at or c.created_at, reverse=True)
        return rows[offset : offset + limit], len(rows)

    async def replace_passages(self, release_id: UUID, passages: Sequence[Passage]) -> None:
        await self.remove_passages(release_id)
        for p in passages:
            self.passages_kept[p.key] = p

    async def remove_passages(self, release_id: UUID) -> None:
        for key in [k for k, p in self.passages_kept.items() if p.origin_id == release_id]:
            del self.passages_kept[key]

    async def passages(
        self, where: SearchFilter, *, query_words: Sequence[str], limit: int
    ) -> builtins.list[Passage]:
        published = {r.id for r in self.releases_kept.values() if r.state == "published"}
        rows = [
            p for p in self.passages_kept.values() if p.origin_id in published and applies(p, where)
        ]
        return rows[:limit]

    async def save_embeddings(self, vectors: Mapping[str, Sequence[float]]) -> None:
        for key, vector in vectors.items():
            self.passages_kept[key] = replace(self.passages_kept[key], embedding=tuple(vector))


class MemoryOrgStore:
    def __init__(self) -> None:
        self.sources_kept: dict[UUID, OrgSource] = {}
        self.history_kept: list[HistoryLine] = []
        self.passages_kept: dict[str, tuple[UUID, Passage]] = {}
        self.proposals_kept: dict[UUID, Proposal] = {}
        self.cases_kept: dict[UUID, GoldenCase] = {}
        self.read: set[tuple[UUID, UUID]] = set()

    async def sources(
        self, tenant_id: UUID, *, status: str, kind: str, query: str, limit: int, offset: int
    ) -> tuple[builtins.list[OrgSource], int]:
        rows = [
            s
            for s in self.sources_kept.values()
            if s.tenant_id == tenant_id
            and (not status or s.review_status == status)
            and (not kind or s.kind == kind)
            and (not query or query.lower() in s.title.lower())
        ]
        return rows[offset : offset + limit], len(rows)

    async def source(self, tenant_id: UUID, source_id: UUID) -> OrgSource | None:
        found = self.sources_kept.get(source_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_source(self, source: OrgSource) -> None:
        self.sources_kept[source.id] = source

    async def save_source(self, source: OrgSource) -> None:
        self.sources_kept[source.id] = source

    async def add_history(self, line: HistoryLine) -> None:
        self.history_kept.append(line)

    async def history(self, tenant_id: UUID, source_id: UUID) -> builtins.list[HistoryLine]:
        return [
            h for h in self.history_kept if h.tenant_id == tenant_id and h.source_id == source_id
        ]

    async def replace_passages(
        self, tenant_id: UUID, source_id: UUID, passages: Sequence[Passage]
    ) -> None:
        for key in [
            k
            for k, (t, p) in self.passages_kept.items()
            if t == tenant_id and p.origin_id == source_id
        ]:
            del self.passages_kept[key]
        for p in passages:
            self.passages_kept[p.key] = (tenant_id, p)

    async def passages(
        self,
        tenant_id: UUID,
        where: SearchFilter,
        *,
        query_words: Sequence[str],
        limit: int,
        viewer: Viewer | None = None,
    ) -> builtins.list[Passage]:
        approved = {
            s.id
            for s in self.sources_kept.values()
            if s.review_status == "approved"
            and s.governance.access_state == "accessible"
            and may_see(s, viewer)
        }
        return [
            p
            for t, p in self.passages_kept.values()
            if t == tenant_id and p.origin_id in approved and applies(p, where)
        ][:limit]

    async def save_embeddings(
        self, tenant_id: UUID, vectors: Mapping[str, Sequence[float]]
    ) -> None:
        for key, vector in vectors.items():
            t, p = self.passages_kept[key]
            self.passages_kept[key] = (t, replace(p, embedding=tuple(vector)))

    async def proposals(
        self, tenant_id: UUID, *, state: str, limit: int, offset: int
    ) -> tuple[builtins.list[Proposal], int]:
        rows = [
            p
            for p in self.proposals_kept.values()
            if p.tenant_id == tenant_id and (not state or p.state == state)
        ]
        return rows[offset : offset + limit], len(rows)

    async def proposal(self, tenant_id: UUID, proposal_id: UUID) -> Proposal | None:
        found = self.proposals_kept.get(proposal_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_proposal(self, proposal: Proposal) -> None:
        self.proposals_kept[proposal.id] = proposal

    async def save_proposal(self, proposal: Proposal) -> None:
        self.proposals_kept[proposal.id] = proposal

    async def cases(self, tenant_id: UUID) -> builtins.list[GoldenCase]:
        return [c for c in self.cases_kept.values() if c.tenant_id == tenant_id]

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None:
        found = self.cases_kept.get(case_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_case(self, case: GoldenCase) -> None:
        self.cases_kept[case.id] = case

    async def save_case(self, case: GoldenCase) -> None:
        self.cases_kept[case.id] = case

    async def reads(self, tenant_id: UUID) -> set[UUID]:
        return {c for t, c in self.read if t == tenant_id}

    async def mark_read(self, tenant_id: UUID, change_id: UUID, by: UUID) -> None:
        self.read.add((tenant_id, change_id))


class MemoryTerms:
    def __init__(self) -> None:
        self.kept: dict[UUID, TermsAcceptance] = {}

    async def current(self, code: str) -> TermsAcceptance | None:
        for found in self.kept.values():
            if found.source_code == code and found.current:
                return found
        return None

    async def acceptance(self, acceptance_id: UUID) -> TermsAcceptance | None:
        return self.kept.get(acceptance_id)

    async def all(self) -> builtins.list[TermsAcceptance]:
        return sorted(self.kept.values(), key=lambda a: a.accepted_at, reverse=True)

    async def add(self, acceptance: TermsAcceptance) -> None:
        if acceptance.current:
            assert await self.current(acceptance.source_code) is None, "two current acceptances"
        self.kept[acceptance.id] = acceptance

    async def save(self, acceptance: TermsAcceptance) -> None:
        self.kept[acceptance.id] = acceptance


class FakeNotifier:
    def __init__(self, organizations: int = 2) -> None:
        self.organizations = organizations
        self.told: list[tuple[UUID, str, str]] = []

    async def published(self, change: Change, source_name: str, version: str) -> int:
        self.told.append((change.id, source_name, version))
        return self.organizations


class FakeDrafter:
    def __init__(self) -> None:
        self.drafts: list[tuple[UUID, UUID, str, dict[str, str]]] = []

    async def draft(
        self, tenant_id: UUID, release_id: UUID, item_key: str, scope: Mapping[str, str]
    ) -> UUID | None:
        self.drafts.append((tenant_id, release_id, item_key, dict(scope)))
        return uuid4()


class FixedParser:
    """Answers with the items it was given, whatever the file."""

    def __init__(self, items: Sequence[Item], version: str = "") -> None:
        self.items = tuple(items)
        self.version = version

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        return ParsedRelease(items=self.items, version=self.version)


class FakeFetch:
    def __init__(self, data: bytes = b"file") -> None:
        self.data = data
        self.urls: list[str] = []

    async def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.data


class MemorySnapshots:
    def __init__(self, *, broken: bool = False) -> None:
        self.kept: dict[str, bytes] = {}
        self.broken = broken

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        if self.broken:
            raise RuntimeError("storage is not connected")
        self.kept[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.kept[key]


class FakeImpact:
    def __init__(self, found: Sequence[OrgImpact] = ()) -> None:
        self.found = list(found)
        self.asked: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.sources: list[str] = []

    async def assess(
        self, codes: Sequence[str], policies: Sequence[str], *, source: str = ""
    ) -> builtins.list[OrgImpact]:
        self.asked.append((tuple(codes), tuple(policies)))
        self.sources.append(source)
        return self.found


class FakeRules:
    def __init__(self) -> None:
        self.drafts: list[dict[str, Any]] = []

    async def propose(
        self,
        tenant_id: UUID,
        scope: Mapping[str, str],
        body: Mapping[str, Any],
        *,
        name: str,
        note: str,
    ) -> UUID:
        made = uuid4()
        self.drafts.append(
            {
                "id": made,
                "tenant_id": tenant_id,
                "scope": dict(scope),
                "body": dict(body),
                "name": name,
            }
        )
        return made


class FakeReader:
    kind = "model"

    def __init__(self, answer: Sequence[Mapping[str, Any]]) -> None:
        self.answer = list(answer)
        self.read_titles: list[str] = []

    async def read(self, title: str, text: str) -> builtins.list[Mapping[str, Any]]:
        self.read_titles.append(title)
        return self.answer


class FakeDocuments:
    def __init__(self, text: str) -> None:
        self.text_value = text

    async def text(self, tenant_id: UUID, document_id: UUID, by: UUID) -> str:
        return self.text_value


class FakeEmbedder:
    """The local hashing idea in a few lines: a word bag over 32 buckets."""

    dimensions = 32

    def embed(self, texts: Sequence[str]) -> builtins.list[builtins.list[float]]:
        found: list[list[float]] = []
        for t in texts:
            vector = [0.0] * 32
            for w in words(t):
                vector[int(hashlib.md5(w.encode()).hexdigest(), 16) % 32] += 1.0
            length = sum(v * v for v in vector) ** 0.5 or 1.0
            found.append([v / length for v in vector])
        return found


class ListRanker:
    """Ranks by dot product over the candidates' own vectors."""

    async def rank(
        self,
        scope: UUID,
        vector: Sequence[float],
        candidates: Sequence[tuple[str, Sequence[float]]],
        limit: int,
    ) -> builtins.list[tuple[str, float]]:
        scored = [(k, sum(a * b for a, b in zip(vector, v, strict=False))) for k, v in candidates]
        scored.sort(key=lambda kv: (-kv[1], kv[0]))
        return scored[:limit]

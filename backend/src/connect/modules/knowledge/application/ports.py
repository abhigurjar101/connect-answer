"""What the knowledge use cases need from storage and from other modules. Knowledge imports no
other module: rules, orders and documents are reached through these ports, wired in
`composition/knowledge/wiring.py`."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol
from uuid import UUID

from connect.modules.knowledge.domain.library import (
    Change,
    Impact,
    Item,
    OrgImpact,
    Release,
    ReleaseState,
    Source,
    SourceInfo,
)
from connect.modules.knowledge.domain.passages import Passage, SearchFilter
from connect.modules.knowledge.domain.policy_rules import GoldenCase, Requirement
from connect.modules.knowledge.domain.sources import (
    HistoryLine,
    OrgSource,
    Proposal,
    Viewer,
)
from connect.modules.knowledge.domain.terms import TermsAcceptance


@dataclass(frozen=True, slots=True)
class ParsedRelease:
    """What a loader read from a file: its rows, and what the file says of itself."""

    items: tuple[Item, ...]
    version: str = ""
    effective_from: date | None = None
    note: str = ""


class DatasetParser(Protocol):
    """Reads one dataset's file (a zip, CSV, pipe-delimited text or JSON) into items. Pure:
    it never fetches anything."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease: ...


class NeedsAuthorizedAccess(Exception):
    """The source needs an agreement or credentials we do not hold."""


class Fetch(Protocol):
    """Reads a source's file from its address (an https URL). Tests use a fake."""

    async def __call__(self, url: str) -> bytes: ...


class SnapshotStore(Protocol):
    """Blob storage for each release's raw snapshot, never changed once written."""

    async def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    async def get(self, *, key: str) -> bytes: ...


class LibraryStore(Protocol):
    """The library in the platform database."""

    async def sources(self) -> builtins.list[Source]: ...

    async def source(self, code: str) -> Source | None: ...

    async def save_source(self, source: Source) -> None: ...

    async def ensure_source(self, info: SourceInfo) -> None:
        """A catalogue entry added in code after the table was seeded gets its row."""
        ...

    async def releases(
        self, source_code: str, *, limit: int, offset: int
    ) -> tuple[builtins.list[Release], int]: ...

    async def release(self, release_id: UUID, *, lock: bool = False) -> Release | None: ...

    async def published(self, source_code: str, *, lock: bool = False) -> Release | None: ...

    async def latest_superseded(self, source_code: str, *, before: UUID) -> Release | None:
        """The superseded release that the published one replaced (its `previous_id`)."""
        ...

    async def same_file(self, source_code: str, sha256: str) -> Release | None:
        """A release of this source with this checksum that was not rejected."""
        ...

    async def pending_counts(self) -> dict[str, int]: ...

    async def add_release(self, release: Release, items: Sequence[Item]) -> None: ...

    async def save_release(self, release: Release) -> None: ...

    async def fingerprints(self, release_id: UUID) -> dict[str, str]: ...

    async def items(
        self, release_id: UUID, *, query: str, limit: int, offset: int
    ) -> tuple[builtins.list[Item], int]: ...

    async def items_by_key(self, release_id: UUID, keys: Sequence[str]) -> builtins.list[Item]: ...

    async def item(self, release_id: UUID, key: str) -> Item | None: ...

    async def items_relating(self, release_id: UUID, lcd: str) -> builtins.list[Item]:
        """The release's items whose `related_lcds` name this LCD (articles of an LCD)."""
        ...

    async def add_change(self, change: Change) -> None: ...

    async def save_change(self, change: Change) -> None: ...

    async def change_of(self, release_id: UUID) -> Change | None: ...

    async def changes(
        self, *, published_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Change], int]: ...

    async def replace_passages(self, release_id: UUID, passages: Sequence[Passage]) -> None: ...

    async def remove_passages(self, release_id: UUID) -> None: ...

    async def passages(
        self, where: SearchFilter, *, query_words: Sequence[str], limit: int
    ) -> builtins.list[Passage]:
        """Passages of each source's published release that fit the filters, preferring
        those with a query word, at most `limit`."""
        ...

    async def save_embeddings(self, vectors: Mapping[str, Sequence[float]]) -> None: ...


class ImpactReader(Protocol):
    """Reads every active organization's rules and open orders that name these codes or
    policies, through `rules`' and `orders`' own services."""

    async def assess(
        self, codes: Sequence[str], policies: Sequence[str], *, source: str = ""
    ) -> builtins.list[OrgImpact]: ...


class OrgImpactReader(Protocol):
    """The same reading for one organization's own source (its scope's codes)."""

    async def assess_one(
        self, tenant_id: UUID, codes: Sequence[str], policies: Sequence[str]
    ) -> OrgImpact: ...


class TermsStore(Protocol):
    """Who accepted a source's terms, or recorded a licence, and when (control plane)."""

    async def current(self, code: str) -> TermsAcceptance | None: ...

    async def acceptance(self, acceptance_id: UUID) -> TermsAcceptance | None: ...

    async def all(self) -> builtins.list[TermsAcceptance]: ...

    async def add(self, acceptance: TermsAcceptance) -> None: ...

    async def save(self, acceptance: TermsAcceptance) -> None: ...


class PublishNotifier(Protocol):
    """Tells every active organization that a library change was published (a work item
    in its inbox). Returns how many organizations were told."""

    async def published(self, change: Change, source_name: str, version: str) -> int: ...


class ProposalDrafter(Protocol):
    """Drafts a rule proposal in one organization from a published library policy, through
    that organization's own rule assistant. Returns the proposal's id, or None when nothing
    could be drafted (no reader set up, nothing quotable)."""

    async def draft(
        self, tenant_id: UUID, release_id: UUID, item_key: str, scope: Mapping[str, str]
    ) -> UUID | None: ...


class Embedder(Protocol):
    @property
    def dimensions(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> builtins.list[builtins.list[float]]: ...


class PassageRanker(Protocol):
    """Ranks candidate passages by vector similarity: pgvector in the database when the
    extension is there, else the in-memory index."""

    async def rank(
        self,
        scope: UUID,
        vector: Sequence[float],
        candidates: Sequence[tuple[str, Sequence[float]]],
        limit: int,
    ) -> builtins.list[tuple[str, float]]: ...


class OrgStore(Protocol):
    """The organization's own sources, passages, proposals and golden cases (its database)."""

    async def sources(
        self,
        tenant_id: UUID,
        *,
        status: str,
        kind: str,
        query: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[OrgSource], int]: ...

    async def source(self, tenant_id: UUID, source_id: UUID) -> OrgSource | None: ...

    async def add_source(self, source: OrgSource) -> None: ...

    async def save_source(self, source: OrgSource) -> None: ...

    async def add_history(self, line: HistoryLine) -> None: ...

    async def history(self, tenant_id: UUID, source_id: UUID) -> builtins.list[HistoryLine]: ...

    async def replace_passages(
        self, tenant_id: UUID, source_id: UUID, passages: Sequence[Passage]
    ) -> None: ...

    async def passages(
        self,
        tenant_id: UUID,
        where: SearchFilter,
        *,
        query_words: Sequence[str],
        limit: int,
        viewer: Viewer | None = None,
    ) -> builtins.list[Passage]:
        """Passages of the organization's approved, readable sources that this person may
        see (`None`: only sources open to everyone)."""
        ...

    async def save_embeddings(
        self, tenant_id: UUID, vectors: Mapping[str, Sequence[float]]
    ) -> None: ...

    async def proposals(
        self, tenant_id: UUID, *, state: str, limit: int, offset: int
    ) -> tuple[builtins.list[Proposal], int]: ...

    async def proposal(self, tenant_id: UUID, proposal_id: UUID) -> Proposal | None: ...

    async def add_proposal(self, proposal: Proposal) -> None: ...

    async def save_proposal(self, proposal: Proposal) -> None: ...

    async def cases(self, tenant_id: UUID) -> builtins.list[GoldenCase]: ...

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None: ...

    async def add_case(self, case: GoldenCase) -> None: ...

    async def save_case(self, case: GoldenCase) -> None: ...

    async def reads(self, tenant_id: UUID) -> set[UUID]:
        """The library changes this organization marked read."""
        ...

    async def mark_read(self, tenant_id: UUID, change_id: UUID, by: UUID) -> None: ...


class RuleDrafts(Protocol):
    """`rules`' own draft use case, as the knowledge assistant (an AI employee) proposes."""

    async def propose(
        self,
        tenant_id: UUID,
        scope: Mapping[str, str],
        body: Mapping[str, Any],
        *,
        name: str,
        note: str,
    ) -> UUID: ...


class DocumentTexts(Protocol):
    """The text of a document's version in force, through `documents`' own service. Empty
    when the file has no text layer (a scan)."""

    async def text(self, tenant_id: UUID, document_id: UUID, by: UUID) -> str: ...


class PolicyReader(Protocol):
    """Reads a policy and proposes requirements, each with the passage it quotes."""

    @property
    def kind(self) -> str:
        """`model` or `local`."""
        ...

    async def read(self, title: str, text: str) -> builtins.list[Mapping[str, Any]]: ...


class SourceDrafter(Protocol):
    """Reads an approved policy or procedure and proposes, for a person to review, claim
    routing rows and custom checks (wave 3). Each entry carries `quote`: the passage it
    comes from, word for word. Nothing it answers is run."""

    @property
    def kind(self) -> str:
        """`model` or `local`."""
        ...

    async def routing_rows(
        self, title: str, text: str, payer_id: str
    ) -> builtins.list[Mapping[str, Any]]:
        """Rows of the claim routing matrix (route, payer, plan, reason...), each with
        `quote`."""
        ...

    async def custom_checks(self, title: str, text: str) -> builtins.list[Mapping[str, Any]]:
        """Each `{"quote": ..., "body": {...}}`: a custom check body from the building
        blocks, not yet cleaned."""
        ...


class KindDrafts(Protocol):
    """`rules`' draft use case for the other kinds the assistant proposes (wave 3): the
    claim routing matrix (billing's) and custom checks (rules'). A person approves there."""

    async def propose_routing(
        self, tenant_id: UUID, rows: Sequence[Mapping[str, Any]], *, note: str
    ) -> UUID:
        """A draft of the routing matrix: the rows in force, with these added."""
        ...

    async def propose_custom(
        self, tenant_id: UUID, body: Mapping[str, Any], scope: Mapping[str, str], *, note: str
    ) -> UUID: ...


__all__ = [
    "Change",
    "DatasetParser",
    "DocumentTexts",
    "Embedder",
    "Fetch",
    "GoldenCase",
    "Impact",
    "ImpactReader",
    "KindDrafts",
    "LibraryStore",
    "NeedsAuthorizedAccess",
    "OrgImpactReader",
    "OrgStore",
    "ParsedRelease",
    "PassageRanker",
    "PolicyReader",
    "ProposalDrafter",
    "PublishNotifier",
    "ReleaseState",
    "Requirement",
    "RuleDrafts",
    "SnapshotStore",
    "SourceDrafter",
    "TermsStore",
]

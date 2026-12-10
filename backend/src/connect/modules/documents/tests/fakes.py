"""In-memory storage for document tests, and for any module's tests that keep documents
(Intake's tests use it)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID

from connect.modules.documents.application.ports import MailFile
from connect.modules.documents.domain.documents import Document, Link, Version
from connect.modules.documents.domain.manage import (
    Bundle,
    DocumentQuery,
    HistoryEntry,
    SearchHit,
    UploadSettings,
)
from connect.modules.reference.domain.lists import ListDef
from connect.platform.audit import AuditRecord


class MemoryDocumentStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Document] = {}
        self.version_rows: list[Version] = []
        self.link_rows: dict[UUID, Link] = {}

    async def get(self, tenant_id: UUID, document_id: UUID) -> Document | None:
        found = self.rows.get(document_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def get_many(
        self, tenant_id: UUID, document_ids: Sequence[UUID]
    ) -> builtins.list[Document]:
        return [d for i in document_ids if (d := self.rows.get(i)) and d.tenant_id == tenant_id]

    async def of_owner(
        self,
        tenant_id: UUID,
        owner_type: str,
        owner_id: UUID,
        *,
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Document], int]:
        linked = {
            link.document_id
            for link in self.link_rows.values()
            if link.tenant_id == tenant_id
            and (link.owner_type, link.owner_id) == (owner_type, owner_id)
        }
        found = sorted(
            (
                d
                for d in self.rows.values()
                if d.tenant_id == tenant_id
                and ((d.owner_type, d.owner_id) == (owner_type, owner_id) or d.id in linked)
                and (include_inactive or d.active)
            ),
            key=lambda d: d.received_at,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def add(self, document: Document) -> None:
        assert document.id not in self.rows, "a document is added once"
        self.rows[document.id] = document

    async def save(self, document: Document) -> None:
        assert document.id in self.rows
        self.rows[document.id] = document

    async def versions(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Version]:
        return sorted(
            (
                v
                for v in self.version_rows
                if v.tenant_id == tenant_id and v.document_id == document_id
            ),
            key=lambda v: v.number,
        )

    async def add_version(self, version: Version) -> None:
        assert all(
            (v.document_id, v.number) != (version.document_id, version.number)
            for v in self.version_rows
        ), "a version is never written twice"
        self.version_rows.append(version)

    async def restrict(self, tenant_id: UUID, document_id: UUID, numbers: Sequence[int]) -> None:
        self.version_rows = [
            replace(v, restricted=True)
            if v.tenant_id == tenant_id and v.document_id == document_id and v.number in numbers
            else v
            for v in self.version_rows
        ]

    async def links(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Link]:
        return [
            link
            for link in self.link_rows.values()
            if link.tenant_id == tenant_id and link.document_id == document_id
        ]

    async def add_link(self, link: Link) -> None:
        self.link_rows[link.id] = link

    async def remove_link(self, tenant_id: UUID, link_id: UUID) -> None:
        self.link_rows.pop(link_id, None)


class MemoryFileStore:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.data[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.data[key]


@dataclass
class OriginalsFor:
    """Who holds `documents.originals.see` in each test."""

    people: set[UUID] = field(default_factory=lambda: set[UUID]())

    async def allowed(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in self.people


class MemoryAudit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


class FixedLists:
    def __init__(self, lists: Sequence[ListDef]) -> None:
        self._lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self._lists


class MemoryManageStore:
    """Settings, history, zips and the search index in memory. Words match when every
    word asked is on the page (no stemming), like the `simple` configuration."""

    def __init__(self, documents: MemoryDocumentStore) -> None:
        self._documents = documents
        self.settings_rows: dict[UUID, UploadSettings] = {}
        self.history_rows: list[HistoryEntry] = []
        self.bundle_rows: dict[UUID, Bundle] = {}
        self.words: dict[UUID, tuple[int, list[tuple[int, str]]]] = {}

    async def settings(self, tenant_id: UUID) -> UploadSettings | None:
        return self.settings_rows.get(tenant_id)

    async def save_settings(self, settings: UploadSettings) -> None:
        self.settings_rows[settings.tenant_id] = settings

    async def add_history(self, entry: HistoryEntry) -> None:
        self.history_rows.append(entry)

    async def history(self, tenant_id: UUID, document_id: UUID) -> builtins.list[HistoryEntry]:
        return sorted(
            (
                e
                for e in self.history_rows
                if e.tenant_id == tenant_id and e.document_id == document_id
            ),
            key=lambda e: e.at,
            reverse=True,
        )

    async def add_bundle(self, bundle: Bundle) -> None:
        self.bundle_rows[bundle.id] = bundle

    async def get_bundle(self, tenant_id: UUID, bundle_id: UUID) -> Bundle | None:
        found = self.bundle_rows.get(bundle_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def bundles(
        self, tenant_id: UUID, created_by: UUID, *, limit: int
    ) -> builtins.list[Bundle]:
        mine = [
            b
            for b in self.bundle_rows.values()
            if b.tenant_id == tenant_id and b.created_by == created_by
        ]
        return sorted(mine, key=lambda b: b.created_at, reverse=True)[:limit]

    async def index_words(
        self,
        tenant_id: UUID,
        document_id: UUID,
        version: int,
        pages: Sequence[tuple[int, str]],
    ) -> None:
        self.words[document_id] = (version, list(pages))

    async def search(
        self, tenant_id: UUID, query: DocumentQuery, *, limit: int, offset: int
    ) -> tuple[builtins.list[SearchHit], int]:
        hits: list[SearchHit] = []
        asked = [word.lower() for word in query.words.split()]
        for document in sorted(
            self._documents.rows.values(), key=lambda d: d.received_at, reverse=True
        ):
            if document.tenant_id != tenant_id or (
                not query.include_inactive and not document.active
            ):
                continue
            if query.title and query.title.lower() not in document.title.lower():
                continue
            if query.kind and document.kind != query.kind:
                continue
            if query.owner_type and document.owner_type != query.owner_type:
                continue
            if query.owner_id is not None and document.owner_id != query.owner_id:
                continue
            pages: tuple[int, ...] = ()
            if asked:
                found = self.words.get(document.id)
                version, kept = found if found is not None else (0, list[tuple[int, str]]())
                if version != document.version:
                    continue
                pages = tuple(
                    number
                    for number, text in kept
                    if all(word in text.lower().split() for word in asked)
                )
                if not pages:
                    continue
            hits.append(SearchHit(document, pages))
        return hits[offset : offset + limit], len(hits)


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str, MailFile]] = []

    async def send(self, *, to: str, subject: str, body: str, attachment: MailFile) -> str:
        self.sent.append((to, subject, body, attachment))
        return f"message-{len(self.sent)}"


@dataclass
class RefuseWhen:
    """A deactivation guard that refuses the documents named."""

    reason: str
    documents: set[UUID] = field(default_factory=lambda: set[UUID]())

    async def refuses(self, document: Document, links: Sequence[Link]) -> str:
        return self.reason if document.id in self.documents else ""


class NoticeLog:
    def __init__(self) -> None:
        self.told: list[tuple[UUID, UUID, UUID | None]] = []

    async def document_added(
        self, tenant_id: UUID, order_id: UUID, document: Document, *, by: UUID | None
    ) -> None:
        self.told.append((order_id, document.id, by))


class WordsOfText:
    """A text layer that reads a text file only."""

    def pages(self, data: bytes, content_type: str) -> builtins.list[str]:
        return [data.decode()] if content_type == "text/plain" else []

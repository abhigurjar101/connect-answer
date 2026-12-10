"""What the document use cases need from storage, from the file store and from the lists of
values."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.documents.domain.documents import Document, Link, Version
from connect.modules.documents.domain.manage import (
    Bundle,
    DocumentQuery,
    HistoryEntry,
    SearchHit,
    UploadSettings,
)
from connect.modules.reference.domain.lists import ListDef


class DocumentStore(Protocol):
    """A client's document records, versions and links. Every call names the tenant."""

    async def get(self, tenant_id: UUID, document_id: UUID) -> Document | None: ...

    async def get_many(
        self, tenant_id: UUID, document_ids: Sequence[UUID]
    ) -> builtins.list[Document]: ...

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
        """The documents the record owns or is linked to, newest first, and how many in
        all."""
        ...

    async def add(self, document: Document) -> None: ...

    async def save(self, document: Document) -> None: ...

    async def versions(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Version]:
        """Oldest first."""
        ...

    async def add_version(self, version: Version) -> None:
        """A version number already kept is refused by the database."""
        ...

    async def restrict(self, tenant_id: UUID, document_id: UUID, numbers: Sequence[int]) -> None:
        """Mark these versions as superseded by a redaction. Nothing else of a version is
        ever changed."""
        ...

    async def links(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Link]: ...

    async def add_link(self, link: Link) -> None: ...

    async def remove_link(self, tenant_id: UUID, link_id: UUID) -> None: ...


class OriginalsAccess(Protocol):
    """Whether a person holds `documents.originals.see` in the organization: the versions
    from before a redaction are for them only."""

    async def allowed(self, tenant_id: UUID, user_id: UUID) -> bool: ...


class FileStore(Protocol):
    """Where the bytes are kept. The platform's object stores fit this as they are."""

    async def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    async def get(self, *, key: str) -> bytes: ...


class ListSource(Protocol):
    """The lists documents checks a kind against, with this client's own values."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class ManageStore(Protocol):
    """What managing documents keeps besides the records (t_0079): the organization's
    upload settings, the history of moves and emails, zips of many documents, and the
    search index of the words on the pages. Every call names the tenant."""

    async def settings(self, tenant_id: UUID) -> UploadSettings | None: ...

    async def save_settings(self, settings: UploadSettings) -> None: ...

    async def add_history(self, entry: HistoryEntry) -> None: ...

    async def history(self, tenant_id: UUID, document_id: UUID) -> builtins.list[HistoryEntry]:
        """Newest first."""
        ...

    async def add_bundle(self, bundle: Bundle) -> None: ...

    async def get_bundle(self, tenant_id: UUID, bundle_id: UUID) -> Bundle | None: ...

    async def bundles(
        self, tenant_id: UUID, created_by: UUID, *, limit: int
    ) -> builtins.list[Bundle]:
        """The person's own zips, newest first."""
        ...

    async def index_words(
        self,
        tenant_id: UUID,
        document_id: UUID,
        version: int,
        pages: Sequence[tuple[int, str]],
    ) -> None:
        """Replace the document's search index with these pages' words."""
        ...

    async def search(
        self, tenant_id: UUID, query: DocumentQuery, *, limit: int, offset: int
    ) -> tuple[builtins.list[SearchHit], int]:
        """Newest first, and how many match in all. Words match only the index of the
        version in force."""
        ...


@dataclass(frozen=True, slots=True)
class MailFile:
    name: str
    content_type: str
    data: bytes


class Mailer(Protocol):
    """Plain email with one file attached, through the platform's mail sender. Raises
    `ServiceUnavailableError` when email is not set up."""

    async def send(self, *, to: str, subject: str, body: str, attachment: MailFile) -> str:
        """The provider's id of the message."""
        ...


class RecipientCheck(Protocol):
    """The organization's recipient check before patient data leaves, kept by `messaging`
    (off for every organization until an administrator switches it on)."""

    async def waits(
        self, tenant_id: UUID, *, channel: str, address: str, document: Document
    ) -> str:
        """Why this send waits for a person (a "Needs you" item is raised), or "" when it
        goes."""
        ...


class DeactivationGuard(Protocol):
    """Another module's word on deactivating a document: a reason it must stay active,
    or an empty string. Orders keeps the completed delivery tickets; compliance the
    devices registered on an order."""

    async def refuses(self, document: Document, links: Sequence[Link]) -> str: ...


class OrderDocumentNotice(Protocol):
    """Tells an order's owner and assignee that a document was added to it (a "Needs
    you" item each, kept by the work queue). Not the person who added it."""

    async def document_added(
        self, tenant_id: UUID, order_id: UUID, document: Document, *, by: UUID | None
    ) -> None: ...


class TextLayer(Protocol):
    """The words already in a file, page by page: a PDF's text layer, or a text file. A
    scanned page with no text layer gives an empty string; it is read by Intake's document
    reader when it is a fax. Never calls a service."""

    def pages(self, data: bytes, content_type: str) -> builtins.list[str]: ...

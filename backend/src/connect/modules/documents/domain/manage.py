"""Managing a client's documents (3 December 2026): the organization's upload limits,
search across every document and the words on their pages, moving a document to another
record with a note, emailing one, many as one zip with an expiry, and the rules that keep
a document from being deactivated.

Nothing here deletes anything. A move keeps who, when, from where, to where and why; an
email keeps who sent it, to whom and when (never the message's own words); a zip is a
copy that lapses. The words on the pages are kept only as a search index of the version in
force.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.documents.domain.documents import CONTENT_TYPES, MAX_BYTES, Document
from connect.platform.common.errors import NotFoundError, ValidationError

MB = 1024 * 1024
MAX_FILES_LIMIT = 20
"""The most files one upload request may carry. The request body is held to the
platform's 40 MB of base64 too, so many files at once must be small ones."""
BUNDLE_MAX_DOCUMENTS = 200
BUNDLE_MAX_BYTES = 200 * MB
BUNDLE_HOURS_LIMIT = 168
SEARCH_WORDS_MAX = 200
PAGE_WORDS_MAX = 100_000
"""The characters of one page kept in the search index; a page longer than this is
indexed by its start."""

ORDER_RECORD = "order"
"""The record type of an order, as `orders` names it."""

HistoryAction = Literal["moved", "emailed", "held"]
"""`held`: an email that waited for a person to confirm its recipient (the recipient
check). Answered, never kept in the history."""


@dataclass(frozen=True, slots=True)
class UploadSettings:
    """What the organization takes in one upload. Never above the platform's limits."""

    tenant_id: UUID
    max_mb: int = 25
    content_types: frozenset[str] = CONTENT_TYPES
    max_files: int = 10
    notify_order_documents: bool = True
    """Tell an order's owner and assignee when a document is added to it."""
    bundle_hours: int = 24
    """How long a zip of many documents can be downloaded."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def max_bytes(self) -> int:
        return min(self.max_mb * MB, MAX_BYTES)


def clean_settings(
    tenant_id: UUID,
    *,
    max_mb: int,
    content_types: Iterable[str],
    max_files: int,
    notify_order_documents: bool,
    bundle_hours: int,
    at: datetime,
    by: UUID,
) -> UploadSettings:
    if not 1 <= max_mb <= MAX_BYTES // MB:
        raise ValidationError(f"the largest file is 1 to {MAX_BYTES // MB} MB")
    if not 1 <= max_files <= MAX_FILES_LIMIT:
        raise ValidationError(f"one upload takes 1 to {MAX_FILES_LIMIT} files")
    if not 1 <= bundle_hours <= BUNDLE_HOURS_LIMIT:
        raise ValidationError(f"a zip lasts 1 to {BUNDLE_HOURS_LIMIT} hours")
    types = frozenset(item.strip().lower() for item in content_types if item.strip())
    unknown = types - CONTENT_TYPES
    if unknown:
        raise ValidationError(f"not a file type documents can keep: {sorted(unknown)[0]}")
    if not types:
        raise ValidationError("choose at least one type of file")
    return UploadSettings(
        tenant_id=tenant_id,
        max_mb=max_mb,
        content_types=types,
        max_files=max_files,
        notify_order_documents=notify_order_documents,
        bundle_hours=bundle_hours,
        updated_at=at,
        updated_by=by,
    )


def check_file_count(count: int, settings: UploadSettings) -> None:
    if count < 1:
        raise ValidationError("choose a file to upload")
    if count > settings.max_files:
        raise ValidationError(f"upload at most {settings.max_files} files at a time")


# ---- history --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """Something done with a document besides its pages: a move or an email. Only added."""

    id: UUID
    tenant_id: UUID
    document_id: UUID
    action: HistoryAction
    at: datetime
    by: UUID | None
    note: str = ""
    """Why, in the person's words. Required for a move."""
    from_owner_type: str = ""
    from_owner_id: UUID | None = None
    to_owner_type: str = ""
    to_owner_id: UUID | None = None
    sent_to: str = ""
    """For an email: the address it went to."""


def clean_move_note(note: str) -> str:
    text = " ".join(note.split())
    if len(text) < 3:
        raise ValidationError("say why the document is moved")
    return text[:500]


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def clean_address(address: str) -> str:
    text = address.strip()
    if len(text) > 254 or not _EMAIL.match(text):
        raise ValidationError("enter one email address, such as office@example.com")
    return text


def clean_subject(subject: str, document: Document) -> str:
    text = " ".join(subject.split())[:200]
    return text or (document.title or "Document")


# ---- bundles (many documents as one zip) ----------------------------------------------


@dataclass(frozen=True, slots=True)
class Bundle:
    """A zip of many documents a person asked for. It lapses; the documents stay."""

    id: UUID
    tenant_id: UUID
    created_by: UUID
    storage_key: str
    file_count: int
    size_bytes: int
    created_at: datetime
    expires_at: datetime
    name: str = ""
    """The name the person gave the zip (t_0086), without `.zip`; empty: none given."""

    def lapsed(self, now: datetime) -> bool:
        return self.expires_at <= now


MAX_BUNDLE_NAME = 120


def clean_bundle_name(name: str) -> str:
    """A zip's name as a file name: no path, no characters a file system refuses."""
    cleaned = "".join(c for c in name.strip() if c not in '\\/:*?"<>|' and ord(c) >= 32)
    if cleaned.lower().endswith(".zip"):
        cleaned = cleaned[:-4]
    cleaned = cleaned.strip(" .")
    if len(cleaned) > MAX_BUNDLE_NAME:
        raise ValidationError(f"a zip's name is at most {MAX_BUNDLE_NAME} characters")
    return cleaned


def bundle_expiry(now: datetime, settings: UploadSettings) -> datetime:
    return now + timedelta(hours=settings.bundle_hours)


def check_bundle_ids(document_ids: Sequence[UUID]) -> list[UUID]:
    unique = list(dict.fromkeys(document_ids))
    if not unique:
        raise ValidationError("choose the documents to download")
    if len(unique) > BUNDLE_MAX_DOCUMENTS:
        raise ValidationError(f"download at most {BUNDLE_MAX_DOCUMENTS} documents as one zip")
    return unique


def openable_bundle(bundle: Bundle | None, tenant_id: UUID, by: UUID, now: datetime) -> Bundle:
    """Only the person who asked for the zip downloads it, and only before it lapses.
    Anything else is answered as not found."""
    if bundle is None or bundle.tenant_id != tenant_id or bundle.created_by != by:
        raise NotFoundError("that download is not yours, or has ended")
    if bundle.expires_at <= now:
        raise NotFoundError("that download has ended: ask for the documents again")
    return bundle


def zip_files(files: Sequence[tuple[str, bytes]]) -> bytes:
    """The files as one zip. Names are made unique: a second `card.pdf` is `card (2).pdf`."""
    out = io.BytesIO()
    taken: set[str] = set()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files:
            archive.writestr(_unique(name, taken), data)
    return out.getvalue()


def _unique(name: str, taken: set[str]) -> str:
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    candidate, count = name, 1
    while candidate.lower() in taken:
        count += 1
        candidate = f"{stem} ({count}){dot}{extension}"
    taken.add(candidate.lower())
    return candidate


# ---- search ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DocumentQuery:
    """Search across every document of the organization. Every part is optional."""

    title: str = ""
    """Words in the title."""
    words: str = ""
    """Words on the pages (the search index of the version in force): web-search style,
    so `"exact phrase"`, `or` and `-without` work."""
    kind: str = ""
    owner_type: str = ""
    owner_id: UUID | None = None
    source: str = ""
    received_from: date | None = None
    received_to: date | None = None
    include_inactive: bool = False


def clean_query(query: DocumentQuery) -> DocumentQuery:
    if query.received_from and query.received_to and query.received_from > query.received_to:
        raise ValidationError("the first date is after the last")
    return DocumentQuery(
        title=" ".join(query.title.split())[:SEARCH_WORDS_MAX],
        words=" ".join(query.words.split())[:SEARCH_WORDS_MAX],
        kind=query.kind.strip()[:20],
        owner_type=query.owner_type.strip().lower()[:40],
        owner_id=query.owner_id,
        source=query.source if query.source in ("person", "intake", "legacy") else "",
        received_from=query.received_from,
        received_to=query.received_to,
        include_inactive=query.include_inactive,
    )


@dataclass(frozen=True, slots=True)
class SearchHit:
    document: Document
    pages: tuple[int, ...] = ()
    """The pages whose words matched, when the search named words."""


def page_words(pages: Sequence[str]) -> list[tuple[int, str]]:
    """The pages worth indexing, numbered from 1, each clipped to what the index keeps."""
    return [
        (number, text[:PAGE_WORDS_MAX])
        for number, text in enumerate(pages, start=1)
        if text and text.strip()
    ]


# ---- deactivation rules ---------------------------------------------------------------

COMPLETED_DELIVERY_TICKET = "CD"
"""The `document_type` code of a signed delivery ticket."""


def kind_refusal(document: Document) -> str:
    """The rule documents keeps itself: a completed delivery ticket is proof of delivery
    and stays active. The rules that need another module's records are asked of it."""
    if document.kind == COMPLETED_DELIVERY_TICKET:
        return "a completed delivery ticket is proof of delivery and stays active"
    return ""

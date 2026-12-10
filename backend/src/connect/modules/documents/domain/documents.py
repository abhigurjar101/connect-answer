"""A document record for any file a client keeps: what kind it is, which record it belongs
to, where its bytes are kept, and every version of its pages.

New in wave 1, step 7. The file part of Intake's faxes moved here: a fax is now a work
item in Intake that points at its document, and the page versions of a fax are the
document's versions. The bytes are never in the database; the record keeps the storage key
and a SHA-256 of the bytes.

The rules: a document is never deleted, only deactivated (and a deactivated one is not
downloaded); every download names the organization and is refused for a document that is
not that organization's (the existing product let any id be downloaded); one document may
belong to more than one record through links; versions are only ever added, never changed,
except that a version superseded by a redaction is marked restricted, and its bytes and
page pictures then need `documents.originals.see`.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

KIND_LIST = "document_type"
FAX_KIND = "FAX"
"""The kind of a fax as it arrived, before its pages are sorted into documents."""

DocumentSource = Literal["person", "intake", "legacy"]
"""Who added the document: a person, the Intake employee, or a loader of the existing
product's records."""

VersionAction = Literal[
    "received",
    "upload",
    "rotate",
    "delete",
    "split",
    "split_off",
    "merge",
    "redact",
    "undo",
    "crop",
]
VERSION_ACTIONS: tuple[VersionAction, ...] = (
    "received",
    "upload",
    "rotate",
    "delete",
    "split",
    "split_off",
    "merge",
    "redact",
    "undo",
    "crop",
)

MAX_BYTES = 25 * 1024 * 1024
"""The largest file a person uploads: 25 MB, as Intake's fax upload."""
CONTENT_TYPES = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/tiff",
        "text/plain",
    }
)
_OWNER_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


@dataclass(frozen=True, slots=True)
class Document:
    id: UUID
    tenant_id: UUID
    kind: str
    """A code of the `document_type` list."""
    title: str
    owner_type: str
    """The record the document belongs to, as a type and an id with no database key:
    Intake's fax is (`intake_fax`, its id)."""
    owner_id: UUID
    content_type: str
    storage_key: str
    """Where the bytes of the version in force are kept."""
    received_at: datetime
    updated_at: datetime
    size_bytes: int | None = None
    """None when not known (a file kept before step 7)."""
    page_count: int = 0
    sha256: str = ""
    version: int = 1
    """The version in force."""
    created_by: UUID | None = None
    """The person, or None for the Intake employee."""
    active: bool = True
    source: DocumentSource = "person"
    legacy_id: str | None = None
    """The document's id in the existing product, for loading it later. Never shown in a
    browser."""
    note: str = ""
    """A person's short note on the document (t_0084), at most `MAX_NOTE` characters."""


@dataclass(frozen=True, slots=True)
class Version:
    """One file of a document: who made it, when, and how. Never changed."""

    tenant_id: UUID
    document_id: UUID
    number: int
    """1 is the file as it arrived."""
    action: VersionAction
    storage_key: str
    content_type: str
    page_count: int
    made_at: datetime
    made_by: UUID | None = None
    previous: int | None = None
    """The version that was in force before this one. None for the first."""
    restores: int | None = None
    """For an undo: the version whose file it brings back."""
    other_document_id: UUID | None = None
    """For a split, the new document; for a merge, the document that was added."""
    detail: str = ""
    """What was done, in plain words. Never any patient detail."""
    size_bytes: int | None = None
    sha256: str = ""
    restricted: bool = False
    """A later version of the document is a redaction, so this one still shows what the
    redaction painted over. Set when the redaction is kept; the one change a version ever
    gets."""


ORIGINALS_SEE = "documents.originals.see"
"""The permission a restricted version needs (see `is_restricted`)."""
ORIGINALS_REFUSED = (
    f"this version is from before a redaction; opening it needs the permission {ORIGINALS_SEE}"
)


def is_restricted(document: Document, version: Version) -> bool:
    """A version superseded by a redaction is restricted: its bytes and page pictures are
    for those with `documents.originals.see` only. The version in force never is."""
    return version.restricted and version.number != document.version


def superseded_by(redaction: Version, kept: Iterable[Version]) -> list[Version]:
    """The versions a redaction supersedes: every earlier version of the document."""
    return [
        replace(item, restricted=True)
        for item in kept
        if item.document_id == redaction.document_id
        and item.number < redaction.number
        and not item.restricted
    ]


@dataclass(frozen=True, slots=True)
class Link:
    """One more record a document belongs to, besides its owner."""

    id: UUID
    tenant_id: UUID
    document_id: UUID
    owner_type: str
    owner_id: UUID
    created_at: datetime
    created_by: UUID | None = None


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_owner_type(owner_type: str) -> str:
    text = owner_type.strip().lower()
    if not _OWNER_TYPE.match(text):
        raise ValidationError("the record type is lower case letters, digits and _")
    return text


def clean_title(title: str) -> str:
    return " ".join(title.split())[:200]


MAX_NOTE = 500


def clean_note(note: str) -> str:
    text = note.strip()
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return text


def clean_kind(kind: str, lists: Sequence[ListDef]) -> str:
    code = kind.strip()
    if not code or not allows(lists, KIND_LIST, code):
        raise ValidationError("choose the kind of document from the list")
    return code


def check_upload(
    data: bytes,
    content_type: str,
    *,
    max_bytes: int = MAX_BYTES,
    content_types: frozenset[str] = CONTENT_TYPES,
) -> None:
    """The file against the organization's limits (`manage.UploadSettings`), which are
    never above the platform's: 25 MB and the five file types."""
    if not data:
        raise ValidationError("the file is empty")
    limit = min(max_bytes, MAX_BYTES)
    if len(data) > limit:
        raise ValidationError(f"the file is larger than {limit // (1024 * 1024)} MB")
    if content_type not in CONTENT_TYPES:
        raise ValidationError("upload a PDF, a picture (PNG, JPEG or TIFF) or a text file")
    if content_type not in content_types:
        raise ValidationError("your organization does not take this type of file")


def check_new_version(version: Version, kept: Iterable[Version]) -> None:
    """Versions are only added: a number already kept is refused, and so is one that does
    not follow the last."""
    numbers = [item.number for item in kept if item.document_id == version.document_id]
    if version.number in numbers:
        raise ConflictError("this version of the document is already kept")
    if version.number < 1 or (numbers and version.number < max(numbers)):
        raise ValidationError("a new version comes after the last one")


def first_version(document: Document) -> Version:
    """The file as it arrived, for a document with no versions recorded yet."""
    return Version(
        tenant_id=document.tenant_id,
        document_id=document.id,
        number=1,
        action="upload" if document.source == "person" else "received",
        storage_key=document.storage_key,
        content_type=document.content_type,
        page_count=document.page_count,
        made_at=document.received_at,
        made_by=document.created_by,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
    )


def history(document: Document, versions: Iterable[Version]) -> tuple[Version, ...]:
    found = tuple(sorted(versions, key=lambda version: version.number))
    return found or (first_version(document),)


def downloadable(document: Document | None, tenant_id: UUID) -> Document:
    """The document, when it is this organization's and still active. Anything else is
    answered as not found, so an id from elsewhere tells nothing."""
    if document is None or document.tenant_id != tenant_id or not document.active:
        raise NotFoundError("that document is not in your records")
    return document


def pick_version(document: Document, versions: Sequence[Version], number: int | None) -> Version:
    if number is None:
        return next(
            (v for v in versions if v.number == document.version),
            replace(first_version(document), storage_key=document.storage_key),
        )
    found = next((v for v in versions if v.number == number), None)
    if found is None:
        raise NotFoundError("that version of the document is not kept")
    return found


def download_name(document: Document, extension: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", document.title or document.kind or "document")
    return f"{base.strip('-')[:80] or 'document'}{extension}"

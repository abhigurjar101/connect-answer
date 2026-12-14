"""Documents over HTTP: the documents of a record, one document, its file, its versions and
its links.

Looking and downloading need `documents.see`, and downloading a version from before a
redaction also `documents.originals.see`; uploading, changing the kind or title,
deactivating, reactivating and linking need `documents.change`. A document is never
deleted. Every route names the organization in the path, the signed-in person must belong
to it, and a document of another organization is answered as not found. A document's
`legacy_id` and storage key are never returned. Intake's old fax routes keep their shapes
and reach the same records.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.documents.api.dependencies import DocumentsClient, get_documents
from connect.modules.documents.api.permissions import CHANGE, SEE, SEE_FILE, SEND, SETTINGS
from connect.modules.documents.application.service import NewFile
from connect.modules.documents.domain.documents import (
    Document,
    Link,
    Version,
    download_name,
    is_restricted,
)
from connect.modules.documents.domain.manage import (
    Bundle,
    DocumentQuery,
    HistoryEntry,
    UploadSettings,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/documents", tags=["documents"])

Client = Annotated[DocumentsClient, Depends(get_documents)]
OwnerType = Annotated[str, Query(min_length=2, max_length=40)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]

_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tif",
    "text/plain": ".txt",
}


class StoredDocumentModel(BaseModel):
    id: UUID
    kind: str
    title: str
    owner_type: str
    owner_id: UUID
    content_type: str
    size_bytes: int | None
    """None for a file kept before documents had its own records."""
    page_count: int
    sha256: str
    version: int
    received_at: datetime
    updated_at: datetime
    created_by: UUID | None
    active: bool
    source: str
    note: str = ""
    """A person's short note on the document."""

    @classmethod
    def of(cls, document: Document) -> StoredDocumentModel:
        return cls(
            id=document.id,
            kind=document.kind,
            title=document.title,
            owner_type=document.owner_type,
            owner_id=document.owner_id,
            content_type=document.content_type,
            size_bytes=document.size_bytes,
            page_count=document.page_count,
            sha256=document.sha256,
            version=document.version,
            received_at=document.received_at,
            updated_at=document.updated_at,
            created_by=document.created_by,
            active=document.active,
            source=document.source,
            note=document.note,
        )


class StoredDocumentsResponse(BaseModel):
    documents: list[StoredDocumentModel]
    total: int


class DocumentUploadBody(BaseModel):
    owner_type: str = Field(min_length=2, max_length=40)
    """The record the document belongs to, such as `contact` or `intake_fax`."""
    owner_id: UUID
    kind: str = Field(max_length=20)
    """A code of the `document_type` list."""
    title: str = Field(default="", max_length=200)
    content_type: str = Field(max_length=100)
    data: str = Field(max_length=35_000_000)
    """The file, base64. At most 25 MB of file."""
    page_count: int = Field(default=0, ge=0, le=5000)


class DocumentChangeBody(BaseModel):
    kind: str = Field(max_length=20)
    title: str = Field(default="", max_length=200)
    note: str | None = Field(default=None, max_length=500)
    """A short note on the document; left out: kept."""


class DocumentFileResponse(BaseModel):
    file_name: str
    content_type: str
    data: str
    """The file, base64."""
    version: int


class DocumentVersionModel(BaseModel):
    number: int
    action: str
    content_type: str
    page_count: int
    made_at: datetime
    made_by: UUID | None
    previous: int | None
    restores: int | None
    other_document_id: UUID | None
    detail: str
    size_bytes: int | None
    sha256: str
    """Empty for a restricted version."""
    restricted: bool
    """Superseded by a redaction: it still shows what the redaction painted over, so its
    file needs `documents.originals.see`."""

    @classmethod
    def of(cls, version: Version, document: Document) -> DocumentVersionModel:
        restricted = is_restricted(document, version)
        return cls(
            number=version.number,
            action=version.action,
            content_type=version.content_type,
            page_count=version.page_count,
            made_at=version.made_at,
            made_by=version.made_by,
            previous=version.previous,
            restores=version.restores,
            other_document_id=version.other_document_id,
            detail=version.detail,
            size_bytes=version.size_bytes,
            sha256="" if restricted else version.sha256,
            restricted=restricted,
        )


class DocumentVersionsResponse(BaseModel):
    versions: list[DocumentVersionModel]
    """Oldest first."""


class DocumentLinkBody(BaseModel):
    owner_type: str = Field(min_length=2, max_length=40)
    owner_id: UUID


class DocumentLinkModel(BaseModel):
    id: UUID
    owner_type: str
    owner_id: UUID
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, link: Link) -> DocumentLinkModel:
        return cls(
            id=link.id,
            owner_type=link.owner_type,
            owner_id=link.owner_id,
            created_at=link.created_at,
            created_by=link.created_by,
        )


class DocumentLinksResponse(BaseModel):
    links: list[DocumentLinkModel]


@router.get("", **SEE)
async def list_documents(
    client: Client,
    owner_type: OwnerType,
    owner_id: UUID,
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> StoredDocumentsResponse:
    """The documents a record owns or is linked to, newest first."""
    found, total = await client.documents.of_owner(
        client.tenant_id,
        owner_type,
        owner_id,
        include_inactive=inactive,
        limit=limit,
        offset=offset,
    )
    return StoredDocumentsResponse(
        documents=[StoredDocumentModel.of(d) for d in found], total=total
    )


# ---- managing documents (3 December 2026) ----------------------------------------------
# Declared before `/{document_id}` so the fixed paths are not read as an id.


class DocumentsSearchHitModel(BaseModel):
    document: StoredDocumentModel
    pages: list[int]
    """The pages whose words matched, when the search named words."""


class DocumentsSearchResponse(BaseModel):
    hits: list[DocumentsSearchHitModel]
    total: int


@router.get("/search", **SEE)
async def search_documents(
    client: Client,
    title: Annotated[str, Query(max_length=200)] = "",
    words: Annotated[str, Query(max_length=200)] = "",
    kind: Annotated[str, Query(max_length=20)] = "",
    owner_type: Annotated[str, Query(max_length=40)] = "",
    owner_id: UUID | None = None,
    source: Annotated[str, Query(max_length=20)] = "",
    received_from: date | None = None,
    received_to: date | None = None,
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> DocumentsSearchResponse:
    """Every document of the organization that fits, newest first. `words` searches the
    words on the pages of the version in force (what Intake's reader read on a fax, or a
    file's own text layer), web-search style: `"exact phrase"`, `or`, `-without`."""
    hits, total = await client.documents.search(
        client.tenant_id,
        DocumentQuery(
            title=title,
            words=words,
            kind=kind,
            owner_type=owner_type,
            owner_id=owner_id,
            source=source,
            received_from=received_from,
            received_to=received_to,
            include_inactive=inactive,
        ),
        limit=limit,
        offset=offset,
    )
    return DocumentsSearchResponse(
        hits=[
            DocumentsSearchHitModel(
                document=StoredDocumentModel.of(hit.document), pages=list(hit.pages)
            )
            for hit in hits
        ],
        total=total,
    )


class DocumentsSettingsModel(BaseModel):
    max_mb: int = Field(ge=1, le=25)
    """The largest file, in MB. At most the platform's 25 MB."""
    content_types: list[str] = Field(min_length=1, max_length=10)
    """The types of file taken, of PDF, PNG, JPEG, TIFF and plain text."""
    max_files: int = Field(ge=1, le=20)
    """The most files in one upload."""
    notify_order_documents: bool = True
    """Tell an order's owner and assignee when a document is added to it."""
    bundle_hours: int = Field(ge=1, le=168)
    """How long a zip of many documents can be downloaded."""
    updated_at: datetime | None = None
    """Read only."""

    @classmethod
    def of(cls, settings: UploadSettings) -> DocumentsSettingsModel:
        return cls(
            max_mb=settings.max_mb,
            content_types=sorted(settings.content_types),
            max_files=settings.max_files,
            notify_order_documents=settings.notify_order_documents,
            bundle_hours=settings.bundle_hours,
            updated_at=settings.updated_at,
        )


@router.get("/settings", **SEE)
async def get_documents_settings(client: Client) -> DocumentsSettingsModel:
    """The organization's upload settings; the platform's limits when it has none."""
    return DocumentsSettingsModel.of(await client.documents.upload_settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def save_documents_settings(
    body: DocumentsSettingsModel, client: Client
) -> DocumentsSettingsModel:
    saved = await client.documents.save_upload_settings(
        client.tenant_id,
        client.user_id,
        max_mb=body.max_mb,
        content_types=body.content_types,
        max_files=body.max_files,
        notify_order_documents=body.notify_order_documents,
        bundle_hours=body.bundle_hours,
    )
    return DocumentsSettingsModel.of(saved)


class DocumentsFileBody(BaseModel):
    kind: str = Field(max_length=20)
    title: str = Field(default="", max_length=200)
    content_type: str = Field(max_length=100)
    data: str = Field(max_length=35_000_000)
    """The file, base64."""
    page_count: int = Field(default=0, ge=0, le=5000)


class DocumentsUploadManyBody(BaseModel):
    owner_type: str = Field(min_length=2, max_length=40)
    owner_id: UUID
    files: list[DocumentsFileBody] = Field(min_length=1, max_length=20)
    """Every file is checked against the organization's settings before any is kept. The
    whole request is held to the platform's 40 MB of base64."""


def _decoded(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError("the file could not be read") from None


@router.post("/batch", **CHANGE)
async def upload_documents(
    body: DocumentsUploadManyBody, client: Client
) -> StoredDocumentsResponse:
    """Several files to one record in one request."""
    kept = await client.documents.upload_files(
        client.tenant_id,
        client.user_id,
        owner_type=body.owner_type,
        owner_id=body.owner_id,
        files=[
            NewFile(
                kind=item.kind,
                title=item.title,
                content_type=item.content_type,
                data=_decoded(item.data),
                page_count=item.page_count,
            )
            for item in body.files
        ],
    )
    return StoredDocumentsResponse(
        documents=[StoredDocumentModel.of(d) for d in kept], total=len(kept)
    )


class DocumentsBundleBody(BaseModel):
    document_ids: list[UUID] = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=124)
    """What to call the zip; empty: `documents-<id>.zip`."""


class DocumentsBundleModel(BaseModel):
    id: UUID
    file_count: int
    size_bytes: int
    created_at: datetime
    expires_at: datetime
    """After this the zip is no longer downloaded; ask for the documents again."""
    name: str = ""

    @classmethod
    def of(cls, bundle: Bundle) -> DocumentsBundleModel:
        return cls(
            id=bundle.id,
            file_count=bundle.file_count,
            size_bytes=bundle.size_bytes,
            created_at=bundle.created_at,
            expires_at=bundle.expires_at,
            name=bundle.name,
        )


class DocumentsBundlesResponse(BaseModel):
    bundles: list[DocumentsBundleModel]
    """The person's own zips, newest first; a lapsed one is no longer downloaded."""


@router.get("/bundles", **SEE_FILE)
async def list_documents_bundles(client: Client) -> DocumentsBundlesResponse:
    """The zips the signed-in person asked for (the Facility Portal's Download Files)."""
    found = await client.documents.bundles(client.tenant_id, client.user_id)
    return DocumentsBundlesResponse(bundles=[DocumentsBundleModel.of(b) for b in found])


@router.post("/bundles", **SEE_FILE)
async def bundle_documents(body: DocumentsBundleBody, client: Client) -> DocumentsBundleModel:
    """Many documents as one zip, kept until it lapses (the organization's setting, 24
    hours unless changed). Only active documents of this organization, each at its version
    in force."""
    bundle = await client.documents.bundle(
        client.tenant_id,
        client.user_id,
        body.document_ids,
        extension=lambda content_type: _EXTENSIONS.get(content_type, ""),
        name=body.name,
    )
    return DocumentsBundleModel.of(bundle)


@router.get("/bundles/{bundle_id}", **SEE_FILE)
async def download_documents_bundle(bundle_id: UUID, client: Client) -> DocumentFileResponse:
    """The zip, for the person who asked for it, until it lapses (404 after)."""
    data, name = await client.documents.bundle_download(client.tenant_id, client.user_id, bundle_id)
    return DocumentFileResponse(
        file_name=f"{name}.zip" if name else f"documents-{bundle_id.hex[-8:]}.zip",
        content_type="application/zip",
        data=base64.b64encode(data).decode("ascii"),
        version=1,
    )


@router.get("/{document_id}", **SEE)
async def get_document(document_id: UUID, client: Client) -> StoredDocumentModel:
    return StoredDocumentModel.of(await client.documents.existing(client.tenant_id, document_id))


@router.get("/{document_id}/download", **SEE_FILE)
async def download_document(
    document_id: UUID,
    client: Client,
    version: Annotated[int | None, Query(ge=1, le=10000)] = None,
) -> DocumentFileResponse:
    """The file of the version in force, or of one version. A deactivated document is not
    downloaded. A version from before a redaction also needs `documents.originals.see`
    (403 `permission_denied` without it), and each download of one is audited."""
    found = await client.documents.download(
        client.tenant_id, document_id, version=version, by=client.user_id
    )
    content_type = found.version.content_type
    return DocumentFileResponse(
        file_name=download_name(found.document, _EXTENSIONS.get(content_type, "")),
        content_type=content_type,
        data=base64.b64encode(found.data).decode("ascii"),
        version=found.version.number,
    )


@router.post("", **CHANGE)
async def upload_document(body: DocumentUploadBody, client: Client) -> StoredDocumentModel:
    """One file, within the organization's upload settings. Several at once:
    `POST /documents/batch`."""
    kept = await client.documents.upload_files(
        client.tenant_id,
        client.user_id,
        owner_type=body.owner_type,
        owner_id=body.owner_id,
        files=[
            NewFile(
                kind=body.kind,
                title=body.title,
                content_type=body.content_type,
                data=_decoded(body.data),
                page_count=body.page_count,
            )
        ],
    )
    return StoredDocumentModel.of(kept[0])


@router.put("/{document_id}", **CHANGE)
async def change_document(
    document_id: UUID, body: DocumentChangeBody, client: Client
) -> StoredDocumentModel:
    document = await client.documents.change(
        client.tenant_id, document_id, kind=body.kind, title=body.title, note=body.note
    )
    return StoredDocumentModel.of(document)


@router.post("/{document_id}/deactivate", **CHANGE)
async def deactivate_document(document_id: UUID, client: Client) -> StoredDocumentModel:
    """Refused (409 `conflict`, with the reason) for a completed delivery ticket, the proof
    of a delivered order and a document of an order with a registered device."""
    return StoredDocumentModel.of(
        await client.documents.deactivate(client.tenant_id, client.user_id, document_id)
    )


@router.post("/{document_id}/reactivate", **CHANGE)
async def reactivate_document(document_id: UUID, client: Client) -> StoredDocumentModel:
    return StoredDocumentModel.of(
        await client.documents.set_active(client.tenant_id, document_id, True)
    )


@router.get("/{document_id}/versions", **SEE)
async def list_document_versions(document_id: UUID, client: Client) -> DocumentVersionsResponse:
    """Every version, oldest first. A restricted one is listed (its number, date and what
    was done) without its content."""
    document = await client.documents.existing(client.tenant_id, document_id)
    versions = await client.documents.history(client.tenant_id, document_id)
    return DocumentVersionsResponse(
        versions=[DocumentVersionModel.of(v, document) for v in versions]
    )


@router.get("/{document_id}/links", **SEE)
async def list_document_links(document_id: UUID, client: Client) -> DocumentLinksResponse:
    links = await client.documents.links(client.tenant_id, document_id)
    return DocumentLinksResponse(links=[DocumentLinkModel.of(link) for link in links])


@router.post("/{document_id}/links", **CHANGE)
async def add_document_link(
    document_id: UUID, body: DocumentLinkBody, client: Client
) -> DocumentLinkModel:
    link = await client.documents.link(
        client.tenant_id, client.user_id, document_id, body.owner_type, body.owner_id
    )
    return DocumentLinkModel.of(link)


@router.delete("/{document_id}/links/{link_id}", **CHANGE)
async def remove_document_link(
    document_id: UUID, link_id: UUID, client: Client
) -> DocumentLinksResponse:
    await client.documents.unlink(client.tenant_id, document_id, link_id)
    links = await client.documents.links(client.tenant_id, document_id)
    return DocumentLinksResponse(links=[DocumentLinkModel.of(link) for link in links])


class DocumentsMoveBody(BaseModel):
    owner_type: str = Field(min_length=2, max_length=40)
    owner_id: UUID
    note: str = Field(min_length=3, max_length=500)
    """Why it is moved. Kept in the document's history."""


class DocumentsHistoryModel(BaseModel):
    id: UUID
    action: str
    """moved or emailed; `held` (answered to an email only, never kept): the email waits for
    a person to confirm its recipient, because the organization's recipient check is on."""
    at: datetime
    by: UUID | None
    note: str
    from_owner_type: str
    from_owner_id: UUID | None
    to_owner_type: str
    to_owner_id: UUID | None
    sent_to: str

    @classmethod
    def of(cls, entry: HistoryEntry) -> DocumentsHistoryModel:
        return cls(
            id=entry.id,
            action=entry.action,
            at=entry.at,
            by=entry.by,
            note=entry.note,
            from_owner_type=entry.from_owner_type,
            from_owner_id=entry.from_owner_id,
            to_owner_type=entry.to_owner_type,
            to_owner_id=entry.to_owner_id,
            sent_to=entry.sent_to,
        )


class DocumentsHistoryResponse(BaseModel):
    entries: list[DocumentsHistoryModel]
    """Newest first."""


@router.post("/{document_id}/move", **CHANGE)
async def move_document(
    document_id: UUID, body: DocumentsMoveBody, client: Client
) -> StoredDocumentModel:
    """The document now belongs to another record (the right patient or order), with a
    note in its history. A link it had to that record becomes the ownership."""
    moved = await client.documents.move(
        client.tenant_id,
        client.user_id,
        document_id,
        owner_type=body.owner_type,
        owner_id=body.owner_id,
        note=body.note,
    )
    return StoredDocumentModel.of(moved)


@router.get("/{document_id}/history", **SEE)
async def list_document_history(document_id: UUID, client: Client) -> DocumentsHistoryResponse:
    entries = await client.documents.document_history(client.tenant_id, document_id)
    return DocumentsHistoryResponse(entries=[DocumentsHistoryModel.of(e) for e in entries])


class DocumentsEmailBody(BaseModel):
    to: str = Field(min_length=3, max_length=254)
    subject: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=5000)


@router.post("/{document_id}/email", **SEND)
async def email_document(
    document_id: UUID, body: DocumentsEmailBody, client: Client
) -> DocumentsHistoryModel:
    """Email the file of the version in force to one address. Kept in the document's
    history (who, to whom, when; not the message). 503 when email is not set up. With the
    organization's recipient check on, an address not verified is not sent to: the answer's
    action is `held` and a "Needs you" item asks a person to confirm it."""
    entry = await client.documents.email(
        client.tenant_id,
        client.user_id,
        document_id,
        to=body.to,
        subject=body.subject,
        message=body.message,
        extension=_EXTENSIONS.get(
            (await client.documents.existing(client.tenant_id, document_id)).content_type, ""
        ),
    )
    return DocumentsHistoryModel.of(entry)

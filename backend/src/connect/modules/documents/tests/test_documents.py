"""Documents with storage in memory: uploading with the limits, a kind from the list,
download only of an organization's own active documents, never deleted, versions only
added, and links to more records. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.domain.documents import (
    MAX_BYTES,
    Version,
    sha256_of,
)
from connect.modules.documents.domain.lists import DEFAULT_LISTS, OWNER
from connect.modules.documents.tests.fakes import FixedLists, MemoryDocumentStore, MemoryFileStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
PDF = b"%PDF-1.4 sample"


def _service() -> tuple[DocumentService, MemoryDocumentStore, MemoryFileStore]:
    store, files = MemoryDocumentStore(), MemoryFileStore()
    count = iter(range(1, 10000))
    service = DocumentService(
        store,
        files,
        FixedLists(DEFAULT_LISTS),
        now=lambda: NOW,
        new_id=lambda: UUID(int=next(count)),
    )
    return service, store, files


async def _upload(service: DocumentService, tenant: UUID = TENANT) -> UUID:
    document = await service.upload(
        tenant,
        USER,
        owner_type="contact",
        owner_id=PERSON,
        kind="IC",
        title="Insurance card, front",
        data=PDF,
        content_type="application/pdf",
        page_count=1,
    )
    return document.id


def test_the_document_lists_belong_to_documents() -> None:
    assert [(item.owner, item.key) for item in DEFAULT_LISTS] == [
        (OWNER, "document_category"),
        (OWNER, "document_type"),
    ]


async def test_an_upload_keeps_the_bytes_out_of_the_record() -> None:
    service, store, files = _service()
    document_id = await _upload(service)
    document = store.rows[document_id]
    assert (document.size_bytes, document.sha256, document.source, document.created_by) == (
        len(PDF),
        sha256_of(PDF),
        "person",
        USER,
    )
    assert files.data[document.storage_key] == PDF
    assert document.storage_key.startswith(f"documents/{TENANT}/")
    for data, kind, content_type, message in (
        (b"", "IC", "application/pdf", "empty"),
        (b"x" * (MAX_BYTES + 1), "IC", "application/pdf", "25 MB"),
        (PDF, "IC", "application/zip", "PDF"),
        (PDF, "NOPE", "application/pdf", "from the list"),
    ):
        with pytest.raises(ValidationError, match=message):
            await service.upload(
                TENANT,
                USER,
                owner_type="contact",
                owner_id=PERSON,
                kind=kind,
                title="",
                data=data,
                content_type=content_type,
            )
    with pytest.raises(ValidationError, match="record type"):
        await service.upload(
            TENANT,
            USER,
            owner_type="Contact; DROP",
            owner_id=PERSON,
            kind="IC",
            title="",
            data=PDF,
            content_type="application/pdf",
        )


async def test_a_download_is_only_of_the_organizations_own_active_document() -> None:
    service, _store, _files = _service()
    document_id = await _upload(service)
    found = await service.download(TENANT, document_id)
    assert (found.data, found.version.number) == (PDF, 1)
    # Another organization asking for this id is told nothing about it.
    with pytest.raises(NotFoundError):
        await service.download(OTHER, document_id)
    with pytest.raises(NotFoundError):
        await service.existing(OTHER, document_id)
    await service.set_active(TENANT, document_id, False)
    with pytest.raises(NotFoundError):
        await service.download(TENANT, document_id)
    # Deactivated, never deleted: it is still there and comes back.
    assert (await service.existing(TENANT, document_id)).active is False
    assert (await service.set_active(TENANT, document_id, True)).active is True
    with pytest.raises(NotFoundError, match="version"):
        await service.download(TENANT, document_id, version=3)


async def test_versions_are_only_added_and_a_document_points_at_one() -> None:
    service, store, files = _service()
    document_id = await _upload(service)
    first = (await service.history(TENANT, document_id))[0]
    assert (first.number, first.action) == (1, "upload")
    files.data["documents/v2"] = b"%PDF-1.4 turned"
    second = Version(
        TENANT, document_id, 2, "rotate", "documents/v2", "application/pdf", 1, NOW, USER, 1
    )
    await service.add_version(replace(first, number=1))
    await service.add_version(second)
    with pytest.raises(ConflictError, match="already kept"):
        await service.add_version(second)
    with pytest.raises(NotFoundError):
        await service.add_version(replace(second, tenant_id=OTHER, number=3))
    await service.point_at(
        TENANT,
        document_id,
        storage_key="documents/v2",
        content_type="application/pdf",
        page_count=1,
        version=2,
    )
    assert (await service.download(TENANT, document_id)).data == b"%PDF-1.4 turned"
    assert (await service.download(TENANT, document_id, version=1)).data == PDF
    assert [v.number for v in await service.history(TENANT, document_id)] == [1, 2]
    assert len(store.version_rows) == 2


async def test_a_document_belongs_to_more_records_through_links() -> None:
    service, _store, _files = _service()
    document_id = await _upload(service)
    link = await service.link(TENANT, USER, document_id, "intake_order", ORDER)
    with pytest.raises(ConflictError, match="already linked"):
        await service.link(TENANT, USER, document_id, "intake_order", ORDER)
    with pytest.raises(ConflictError, match="already belongs"):
        await service.link(TENANT, USER, document_id, "contact", PERSON)
    for owner in (("contact", PERSON), ("intake_order", ORDER)):
        found, total = await service.of_owner(TENANT, *owner)
        assert (total, found[0].id) == (1, document_id)
    assert (await service.of_owner(OTHER, "intake_order", ORDER))[1] == 0
    await service.unlink(TENANT, document_id, link.id)
    assert (await service.of_owner(TENANT, "intake_order", ORDER))[1] == 0
    with pytest.raises(NotFoundError):
        await service.unlink(TENANT, document_id, link.id)
    changed = await service.change(TENANT, document_id, kind="CN", title="  Chart  notes ")
    assert (changed.kind, changed.title) == ("CN", "Chart notes")

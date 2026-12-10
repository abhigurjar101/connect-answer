"""A version superseded by a redaction is restricted: listed, but its bytes are only for a
person holding `documents.originals.see`, and every opening is audited. The redacted
version stays open to anyone who may see documents. All names and numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.domain.documents import (
    ORIGINALS_REFUSED,
    ORIGINALS_SEE,
    Version,
    VersionAction,
    is_restricted,
)
from connect.modules.documents.domain.lists import DEFAULT_LISTS
from connect.modules.documents.tests.fakes import (
    FixedLists,
    MemoryAudit,
    MemoryDocumentStore,
    MemoryFileStore,
    OriginalsFor,
)
from connect.platform.common.errors import PermissionDeniedError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
ORIGINAL = b"%PDF-1.4 original with a member id"
TURNED = b"%PDF-1.4 turned"
REDACTED = b"%PDF-1.4 redacted"


class World:
    def __init__(self, *, gate: bool = True) -> None:
        self.store = MemoryDocumentStore()
        self.files = MemoryFileStore()
        self.audit = MemoryAudit()
        self.originals = OriginalsFor({ADMIN})
        self.service = DocumentService(
            self.store,
            self.files,
            FixedLists(DEFAULT_LISTS),
            now=lambda: NOW,
            originals=self.originals if gate else None,
            audit=self.audit if gate else None,
        )

    async def redacted(self) -> UUID:
        """A document as it arrived (1), turned (2) and then redacted (3)."""
        document = await self.service.upload(
            TENANT,
            ADMIN,
            owner_type="contact",
            owner_id=PERSON,
            kind="IC",
            title="Card",
            data=ORIGINAL,
            content_type="application/pdf",
        )
        await self.service.add_version(
            Version(
                TENANT, document.id, 1, "upload", document.storage_key, "application/pdf", 1, NOW
            )
        )
        steps: tuple[tuple[int, VersionAction, bytes], ...] = (
            (2, "rotate", TURNED),
            (3, "redact", REDACTED),
        )
        for number, action, data in steps:
            key = f"documents/{TENANT}/{document.id}/v{number}"
            await self.files.put(key=key, data=data, content_type="application/pdf")
            await self.service.add_version(
                Version(
                    TENANT,
                    document.id,
                    number,
                    action,
                    key,
                    "application/pdf",
                    1,
                    NOW,
                    previous=number - 1,
                )
            )
            await self.service.point_at(
                TENANT,
                document.id,
                storage_key=key,
                content_type="application/pdf",
                page_count=1,
                version=number,
            )
        return document.id


async def test_a_redaction_restricts_every_earlier_version_and_never_itself() -> None:
    world = World()
    document_id = await world.redacted()
    document = await world.service.existing(TENANT, document_id)
    versions = await world.service.history(TENANT, document_id)
    assert [(v.number, v.restricted) for v in versions] == [(1, True), (2, True), (3, False)]
    assert [is_restricted(document, v) for v in versions] == [True, True, False]
    # A later edit of the redacted file restricts nothing more.
    key = f"documents/{TENANT}/{document_id}/v4"
    await world.files.put(key=key, data=b"%PDF turned again", content_type="application/pdf")
    await world.service.add_version(
        Version(TENANT, document_id, 4, "rotate", key, "application/pdf", 1, NOW, previous=3)
    )
    versions = await world.service.history(TENANT, document_id)
    assert [v.restricted for v in versions] == [True, True, False, False]


async def test_a_member_cannot_download_or_open_an_original_and_nothing_is_audited() -> None:
    world = World()
    document_id = await world.redacted()
    for number in (1, 2):
        with pytest.raises(PermissionDeniedError) as refused:
            await world.service.download(TENANT, document_id, version=number, by=MEMBER)
        assert ORIGINALS_SEE in refused.value.message
        with pytest.raises(PermissionDeniedError):
            await world.service.open_version(TENANT, document_id, number, by=MEMBER, via="page")
    # Nobody named at all is refused too.
    with pytest.raises(PermissionDeniedError):
        await world.service.download(TENANT, document_id, version=1)
    assert world.audit.entries == []


async def test_the_redacted_version_stays_open_to_a_member() -> None:
    world = World()
    document_id = await world.redacted()
    assert (await world.service.download(TENANT, document_id, by=MEMBER)).data == REDACTED
    found = await world.service.download(TENANT, document_id, version=3, by=MEMBER)
    assert found.data == REDACTED
    assert (
        await world.service.open_version(TENANT, document_id, 3, by=MEMBER, via="page")
    ).number == 3
    assert world.audit.entries == []


async def test_an_admin_opens_the_original_and_each_opening_is_audited_without_content() -> None:
    world = World()
    document_id = await world.redacted()
    found = await world.service.download(TENANT, document_id, version=1, by=ADMIN)
    assert found.data == ORIGINAL
    await world.service.open_version(TENANT, document_id, 2, by=ADMIN, via="intake_fax_page")
    assert [
        (e.actor_kind, e.actor_id, e.action, e.target_type, e.target_id, dict(e.detail))
        for e in world.audit.entries
    ] == [
        (
            "user",
            ADMIN,
            "documents.original_opened",
            "document",
            str(document_id),
            {"version": 1, "via": "download"},
        ),
        (
            "user",
            ADMIN,
            "documents.original_opened",
            "document",
            str(document_id),
            {"version": 2, "via": "intake_fax_page"},
        ),
    ]
    assert all(b"member id" not in repr(e).encode() for e in world.audit.entries)


async def test_without_the_check_wired_an_original_is_never_opened() -> None:
    world = World(gate=False)
    document_id = await world.redacted()
    with pytest.raises(PermissionDeniedError) as refused:
        await world.service.download(TENANT, document_id, version=1, by=ADMIN)
    assert refused.value.message == ORIGINALS_REFUSED
    assert (await world.service.download(TENANT, document_id, by=ADMIN)).data == REDACTED

"""Managing documents with storage in memory: the organization's upload limits and
several files at once, search by title and by the words on the pages, moving with a
history note, emailing with the file attached, many as one zip that lapses, the rules
that keep a document active, and the notice on an order's new document. All names,
numbers and addresses are invented."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.documents.application.service import DocumentService, NewFile
from connect.modules.documents.domain.lists import DEFAULT_LISTS
from connect.modules.documents.domain.manage import (
    DocumentQuery,
    UploadSettings,
    clean_settings,
    zip_files,
)
from connect.modules.documents.tests.fakes import (
    FakeMailer,
    FixedLists,
    MemoryDocumentStore,
    MemoryFileStore,
    MemoryManageStore,
    NoticeLog,
    RefuseWhen,
    WordsOfText,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
SOMEONE = UUID("33333333-3333-4333-8333-333333333334")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
OTHER_PERSON = UUID("66666666-6666-4666-8666-666666666662")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
PDF = b"%PDF-1.4 sample"


class Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


class World:
    def __init__(self, *, mailer: bool = True) -> None:
        self.store = MemoryDocumentStore()
        self.files = MemoryFileStore()
        self.manage = MemoryManageStore(self.store)
        self.mailer = FakeMailer()
        self.notices = NoticeLog()
        self.guard = RefuseWhen("its order has a registered device")
        self.clock = Clock()
        count = iter(range(1, 10000))
        self.service = DocumentService(
            self.store,
            self.files,
            FixedLists(DEFAULT_LISTS),
            now=self.clock,
            new_id=lambda: UUID(int=next(count)),
            manage=self.manage,
            guards=(self.guard,),
            notices=self.notices,
            text=WordsOfText(),
            mailer=self.mailer if mailer else None,
        )

    async def upload(
        self,
        *,
        owner_type: str = "contact",
        owner_id: UUID = PERSON,
        kind: str = "IC",
        title: str = "Insurance card",
        data: bytes = PDF,
        content_type: str = "application/pdf",
        by: UUID = USER,
    ) -> UUID:
        kept = await self.service.upload_files(
            TENANT,
            by,
            owner_type=owner_type,
            owner_id=owner_id,
            files=[NewFile(kind=kind, title=title, content_type=content_type, data=data)],
        )
        return kept[0].id


# ---- upload limits and several files ---------------------------------------------------


async def test_without_settings_the_platform_limits_apply() -> None:
    world = World()
    settings = await world.service.upload_settings(TENANT)
    assert (settings.max_mb, settings.max_files, settings.bundle_hours) == (25, 10, 24)
    assert "application/pdf" in settings.content_types


async def test_the_organizations_limits_refuse_a_file_and_keep_none() -> None:
    world = World()
    await world.service.save_upload_settings(
        TENANT,
        USER,
        max_mb=1,
        content_types=["application/pdf"],
        max_files=2,
        notify_order_documents=True,
        bundle_hours=24,
    )
    too_big = NewFile("IC", "Big", "application/pdf", b"x" * (1024 * 1024 + 1))
    small = NewFile("IC", "Small", "application/pdf", PDF)
    with pytest.raises(ValidationError, match="larger than 1 MB"):
        await world.service.upload_files(
            TENANT, USER, owner_type="contact", owner_id=PERSON, files=[small, too_big]
        )
    assert world.store.rows == {}, "a refused file keeps none of the upload"
    picture = NewFile("IC", "Photo", "image/png", b"png")
    with pytest.raises(ValidationError, match="does not take this type"):
        await world.service.upload_files(
            TENANT, USER, owner_type="contact", owner_id=PERSON, files=[picture]
        )
    with pytest.raises(ValidationError, match="at most 2 files"):
        await world.service.upload_files(
            TENANT, USER, owner_type="contact", owner_id=PERSON, files=[small, small, small]
        )


async def test_several_files_are_kept_in_one_upload() -> None:
    world = World()
    kept = await world.service.upload_files(
        TENANT,
        USER,
        owner_type="contact",
        owner_id=PERSON,
        files=[
            NewFile("IC", "Card front", "application/pdf", PDF),
            NewFile("CN", "Chart notes", "text/plain", b"seen in clinic"),
        ],
    )
    assert [d.title for d in kept] == ["Card front", "Chart notes"]
    assert len(world.store.rows) == 2


def test_settings_are_never_above_the_platform() -> None:
    with pytest.raises(ValidationError):
        clean_settings(
            TENANT,
            max_mb=40,
            content_types=["application/pdf"],
            max_files=5,
            notify_order_documents=True,
            bundle_hours=24,
            at=START,
            by=USER,
        )
    with pytest.raises(ValidationError, match="not a file type"):
        clean_settings(
            TENANT,
            max_mb=5,
            content_types=["application/zip"],
            max_files=5,
            notify_order_documents=True,
            bundle_hours=24,
            at=START,
            by=USER,
        )
    assert UploadSettings(TENANT, max_mb=30).max_bytes == 25 * 1024 * 1024


# ---- search ----------------------------------------------------------------------------


async def test_a_text_file_is_searched_by_its_words_and_by_title() -> None:
    world = World()
    notes = await world.upload(
        kind="CN", title="Chart notes", data=b"walker ordered today", content_type="text/plain"
    )
    await world.upload(title="Insurance card")
    hits, total = await world.service.search(TENANT, DocumentQuery(words="walker"))
    assert total == 1 and hits[0].document.id == notes and hits[0].pages == (1,)
    hits, total = await world.service.search(TENANT, DocumentQuery(title="insurance"))
    assert total == 1 and hits[0].document.title == "Insurance card"
    hits, total = await world.service.search(TENANT, DocumentQuery())
    assert total == 2
    hits, total = await world.service.search(OTHER, DocumentQuery())
    assert total == 0, "another organization's documents are never found"


async def test_words_of_an_older_version_are_not_indexed() -> None:
    world = World()
    notes = await world.upload(kind="CN", data=b"first", content_type="text/plain")
    await world.service.index_words(TENANT, notes, 7, ["stale words"])
    assert world.manage.words[notes][0] == 1


async def test_a_search_checks_its_dates() -> None:
    world = World()
    with pytest.raises(ValidationError):
        await world.service.search(
            TENANT,
            DocumentQuery(
                received_from=START.date(), received_to=(START - timedelta(days=1)).date()
            ),
        )


# ---- move ------------------------------------------------------------------------------


async def test_moving_keeps_a_history_note_and_turns_a_link_into_ownership() -> None:
    world = World()
    document = await world.upload()
    await world.service.link(TENANT, USER, document, "contact", OTHER_PERSON)
    moved = await world.service.move(
        TENANT,
        USER,
        document,
        owner_type="contact",
        owner_id=OTHER_PERSON,
        note="Filed on the wrong patient",
    )
    assert (moved.owner_type, moved.owner_id) == ("contact", OTHER_PERSON)
    assert await world.service.links(TENANT, document) == []
    [entry] = await world.service.document_history(TENANT, document)
    assert entry.action == "moved"
    assert (entry.from_owner_id, entry.to_owner_id) == (PERSON, OTHER_PERSON)
    assert entry.note == "Filed on the wrong patient" and entry.by == USER


async def test_a_move_needs_a_note_and_another_record() -> None:
    world = World()
    document = await world.upload()
    with pytest.raises(ValidationError, match="say why"):
        await world.service.move(
            TENANT, USER, document, owner_type="contact", owner_id=OTHER_PERSON, note=" "
        )
    with pytest.raises(ConflictError):
        await world.service.move(
            TENANT, USER, document, owner_type="contact", owner_id=PERSON, note="same one"
        )


# ---- email -----------------------------------------------------------------------------


async def test_emailing_attaches_the_file_and_keeps_who_and_to_whom() -> None:
    world = World()
    document = await world.upload(title="Signed order")
    entry = await world.service.email(
        TENANT,
        USER,
        document,
        to="office@example.com",
        subject="",
        message="Here it is.",
        extension=".pdf",
    )
    [(to, subject, body, attachment)] = world.mailer.sent
    assert (to, subject, body) == ("office@example.com", "Signed order", "Here it is.")
    assert attachment.name == "Signed-order.pdf" and attachment.data == PDF
    assert entry.action == "emailed" and entry.sent_to == "office@example.com"
    assert entry.note == "", "the message itself is not kept"


async def test_email_needs_an_address_and_a_mail_sender() -> None:
    world = World()
    document = await world.upload()
    with pytest.raises(ValidationError, match="email address"):
        await world.service.email(
            TENANT, USER, document, to="not an address", subject="", message=""
        )
    without = World(mailer=False)
    other = await without.upload()
    with pytest.raises(ServiceUnavailableError):
        await without.service.email(
            TENANT, USER, other, to="office@example.com", subject="", message=""
        )


# ---- zip -------------------------------------------------------------------------------


async def test_many_documents_as_one_zip_that_lapses() -> None:
    world = World()
    first = await world.upload(title="Card")
    second = await world.upload(title="Card")
    bundle = await world.service.bundle(
        TENANT, USER, [first, second, first], extension=lambda _type: ".pdf"
    )
    assert bundle.file_count == 2 and bundle.expires_at == START + timedelta(hours=24)
    data = await world.service.bundle_file(TENANT, USER, bundle.id)
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert names == ["Card.pdf", "Card (2).pdf"]
    with pytest.raises(NotFoundError):
        await world.service.bundle_file(TENANT, SOMEONE, bundle.id)
    world.clock.at = START + timedelta(hours=24)
    with pytest.raises(NotFoundError, match="ended"):
        await world.service.bundle_file(TENANT, USER, bundle.id)


async def test_a_named_zip_is_listed_for_the_person_who_asked() -> None:
    world = World()
    first = await world.upload(title="Card")
    named = await world.service.bundle(TENANT, USER, [first], name=" Lab/run: 12 .zip ")
    assert named.name == "Labrun 12"
    _data, name = await world.service.bundle_download(TENANT, USER, named.id)
    assert name == "Labrun 12"
    assert [b.id for b in await world.service.bundles(TENANT, USER)] == [named.id]
    assert await world.service.bundles(TENANT, SOMEONE) == []
    with pytest.raises(ValidationError):
        await world.service.bundle(TENANT, USER, [first], name="x" * 130)


async def test_a_zip_holds_only_active_documents_of_the_organization() -> None:
    world = World()
    document = await world.upload()
    await world.service.set_active(TENANT, document, False)
    with pytest.raises(NotFoundError):
        await world.service.bundle(TENANT, USER, [document])
    with pytest.raises(ValidationError):
        await world.service.bundle(TENANT, USER, [])


def test_zip_names_are_unique() -> None:
    data = zip_files([("a.pdf", b"1"), ("A.pdf", b"2"), ("note", b"3"), ("note", b"4")])
    assert zipfile.ZipFile(io.BytesIO(data)).namelist() == [
        "a.pdf",
        "A (2).pdf",
        "note",
        "note (2)",
    ]


# ---- the rules on deactivating ---------------------------------------------------------


async def test_a_completed_delivery_ticket_stays_active() -> None:
    world = World()
    ticket = await world.upload(owner_type="order", owner_id=ORDER, kind="CD", title="Ticket")
    with pytest.raises(ConflictError, match="completed delivery ticket"):
        await world.service.deactivate(TENANT, USER, ticket)
    assert world.store.rows[ticket].active


async def test_another_modules_rule_keeps_a_document_active() -> None:
    world = World()
    document = await world.upload(owner_type="order", owner_id=ORDER, kind="OT")
    world.guard.documents.add(document)
    with pytest.raises(ConflictError, match="registered device"):
        await world.service.deactivate(TENANT, USER, document)
    world.guard.documents.clear()
    assert (await world.service.deactivate(TENANT, USER, document)).active is False


# ---- notice on an order's new document -------------------------------------------------


async def test_a_new_order_document_is_told_unless_switched_off() -> None:
    world = World()
    document = await world.upload(owner_type="order", owner_id=ORDER, kind="OT")
    assert world.notices.told == [(ORDER, document, USER)]
    await world.upload(owner_type="contact", owner_id=PERSON)
    assert len(world.notices.told) == 1, "only documents of an order"
    other = await world.upload()
    await world.service.link(TENANT, USER, other, "order", ORDER)
    assert world.notices.told[-1] == (ORDER, other, USER)
    await world.service.save_upload_settings(
        TENANT,
        USER,
        max_mb=25,
        content_types=["application/pdf"],
        max_files=10,
        notify_order_documents=False,
        bundle_hours=24,
    )
    await world.upload(owner_type="order", owner_id=ORDER, kind="OT")
    assert len(world.notices.told) == 2


async def test_moving_onto_an_order_is_told() -> None:
    world = World()
    document = await world.upload()
    await world.service.move(
        TENANT, USER, document, owner_type="order", owner_id=ORDER, note="Belongs to the order"
    )
    assert world.notices.told == [(ORDER, document, USER)]

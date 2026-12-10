"""Page tools on a fax: turn, delete, split, merge, redact and undo, on small PDFs and
pictures made here. All of it is synthetic."""

from __future__ import annotations

import io
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from connect.integrations.documents.pages import DocumentPages
from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    NotConnected,
    PageBox,
    PageContent,
    PageLine,
)
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine, words_from_json
from connect.modules.intake.application.pages import READ_AGAIN, PageTools
from connect.modules.intake.domain.case import Case, Fax
from connect.modules.intake.domain.pages import STARTED, page_list
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
PNG = b"\x89PNG\r\n\x1a\n"

# A fax with no patient name stops at reading for a person: nothing has been done yet.
NO_NAME = """DME ORDER FORM
DOB: 03/04/1957
Member ID: ZZT0001234
HCPCS: E0601
\fSLEEP STUDY
AHI: 22 events per hour
\fCHART NOTE
Seen for follow up.
"""


def _escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_of(text: str) -> bytes:
    """A PDF with real words on it: one page per form feed, one line per line."""
    writer = PdfWriter()
    for page_text in text.split("\f"):
        page = writer.add_blank_page(612, 792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): writer._add_object(font)}  # pyright: ignore[reportPrivateUsage]
                )
            }
        )
        lines = [line for line in page_text.splitlines() if line.strip()]
        body = " ".join(
            f"BT /F1 12 Tf 72 {740 - 20 * row} Td ({_escaped(line)}) Tj ET"
            for row, line in enumerate(lines)
        )
        stream = DecodedStreamObject()
        stream.set_data(body.encode())
        page[NameObject("/Contents")] = writer._add_object(stream)  # pyright: ignore[reportPrivateUsage]
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def tiff_of(pages: int) -> bytes:
    frames = [Image.new("L", (300, 400), 255) for _ in range(pages)]
    out = io.BytesIO()
    frames[0].save(out, "TIFF", save_all=True, append_images=frames[1:], dpi=(200, 200))
    return out.getvalue()


class PdfWords:
    """Stands in for the document reader: the words a PDF holds, page by page. A page
    that is only a picture, like a redacted one, has none."""

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        if content_type != "application/pdf":
            raise DocumentReadError("This stand-in reads PDF words only.")
        pages: list[PageContent] = []
        for number, page in enumerate(PdfReader(io.BytesIO(data)).pages, start=1):
            lines = [line for line in (page.extract_text() or "").splitlines() if line.strip()]
            step = 1 / (len(lines) + 1)
            pages.append(
                PageContent(
                    number,
                    tuple(
                        PageLine(text, PageBox(0.1, step * row, 0.9, step * row + step * 0.8))
                        for row, text in enumerate(lines, start=1)
                    ),
                )
            )
        return DocumentText(tuple(pages))


def _world() -> tuple[World, PageTools]:
    world = World()
    pages = DocumentPages()
    world.outside = replace(
        world.outside, words=PdfWords(), pages=pages, editor=pages, second_reads_words=True
    )
    world.engine = Engine(
        world.store,
        world.outside,
        lists=world.lists,
        directory=world.directory,
        payers=world.payers,
        contacts=world.contacts,
        profiles=world.profiles,
        policies=world.policies,
        authorizations=world.authorizations,
        messaging=world.messaging,
        now=lambda: world.clock,
    )
    return world, PageTools(world.store, world.engine, world.outside, now=lambda: world.clock)


async def _fax(world: World, data: bytes, content_type: str = "application/pdf") -> Fax:
    fax = await world.engine.receive(
        TENANT, data=data, content_type=content_type, source="upload", sender="test"
    )
    for case in await world.engine.sort(TENANT, fax.id):
        await world.engine.advance(TENANT, case.id)
    return world.store.faxes[fax.id]


def _cases(world: World, fax: Fax) -> list[Case]:
    return [case for case in world.store.cases.values() if case.fax_id == fax.id]


def _open(world: World, fax: Fax) -> list[Case]:
    return [case for case in _cases(world, fax) if case.state != "closed"]


def _size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


def _text(data: bytes) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]


async def test_pictures_of_the_pages_are_small_pngs_and_one_page_is_larger() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    thumbnails = await tools.pictures(TENANT, fax.id, width=160)
    assert len(thumbnails) == 3
    assert all(picture.startswith(PNG) and _size(picture)[0] == 160 for picture in thumbnails)
    assert _size(await tools.picture(TENANT, fax.id, 2, width=1000))[0] == 1000


async def test_a_tiff_fax_has_pictures_too() -> None:
    world, tools = _world()
    fax = await _fax(world, tiff_of(2), "image/tiff")
    assert len(await tools.pictures(TENANT, fax.id, width=100)) == 2


async def test_turning_a_page_writes_a_new_file_and_keeps_the_original() -> None:
    world, tools = _world()
    original = pdf_of(NO_NAME)
    fax = await _fax(world, original)
    first_key = fax.file_key
    fax = await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)
    assert fax.file_key != first_key and fax.version == 2
    assert world.files.data[first_key] == original
    width, height = _size(await tools.picture(TENANT, fax.id, 1, width=400))
    assert width > height
    _fax_now, versions = await tools.versions(TENANT, fax.id)
    assert [(v.number, v.action) for v in versions] == [(1, "received"), (2, "rotate")]
    assert versions[1].made_by == MEMBER.user_id and versions[1].made_at == world.clock
    assert versions[1].detail == "Page 1 turned to the right."
    # The file to download is the version in force, not the original.
    now, data = await tools.file(TENANT, fax.id)
    assert now.version == 2 and data == world.files.data[fax.file_key] != original


async def test_deleting_a_page_leaves_the_others_and_never_the_last_one() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    fax = await tools.delete_page(TENANT, MEMBER, fax.id, page=3)
    assert fax.page_count == 2
    assert "CHART NOTE" not in " ".join(_text(world.files.data[fax.file_key]))
    single = await _fax(world, pdf_of("DME ORDER FORM\nHCPCS: E0601\n"))
    with pytest.raises(ValidationError):
        await tools.delete_page(TENANT, MEMBER, single.id, page=1)
    with pytest.raises(ValidationError):
        await tools.rotate(TENANT, MEMBER, fax.id, page=9, degrees=90)


async def test_splitting_makes_a_second_fax_linked_to_the_first() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    fax, new = await tools.split(TENANT, MEMBER, fax.id, pages=[3])
    assert (fax.page_count, new.page_count) == (2, 1)
    assert new.split_from == fax.id
    assert "CHART NOTE" in _text(world.files.data[new.file_key])[0]
    _same, versions = await tools.versions(TENANT, fax.id)
    assert versions[-1].action == "split" and versions[-1].other_fax_id == new.id
    _new, new_versions = await tools.versions(TENANT, new.id)
    assert [(v.action, v.other_fax_id) for v in new_versions] == [("split_off", fax.id)]
    # Both are sorted and read again from their own pages.
    assert world.store.faxes[new.id].state == "sorted"
    assert _open(world, fax) and _cases(world, new)
    with pytest.raises(ValidationError):
        await tools.split(TENANT, MEMBER, fax.id, pages=[1, 2])


async def test_merging_appends_the_other_fax_and_marks_it_merged() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    other = await _fax(world, tiff_of(2), "image/tiff")
    fax = await tools.merge(TENANT, MEMBER, fax.id, other_id=other.id)
    assert fax.page_count == 5
    merged = world.store.faxes[other.id]
    assert (merged.state, merged.merged_into) == ("merged", fax.id)
    assert other.file_key in world.files.data  # Merged, not deleted.
    with pytest.raises(ConflictError):
        await tools.merge(TENANT, MEMBER, fax.id, other_id=other.id)
    with pytest.raises(ConflictError):
        await tools.rotate(TENANT, MEMBER, other.id, page=1, degrees=90)
    with pytest.raises(ValidationError):
        await tools.merge(TENANT, MEMBER, fax.id, other_id=fax.id)


async def test_a_redaction_is_burned_in_and_the_original_is_for_an_admin_only() -> None:
    world, tools = _world()
    original = pdf_of(NO_NAME)
    fax = await _fax(world, original)
    fax = await tools.redact(TENANT, MEMBER, fax.id, page=1, boxes=[(0.0, 0.0, 1.0, 0.5)])
    working = world.files.data[fax.file_key]
    assert "ZZT0001234" not in _text(working)[0]
    assert b"ZZT0001234" not in working
    # The words read again from the working copy no longer hold it either.
    words = words_from_json(world.files.data[f"{fax.file_key}.words.json"])
    assert all("ZZT0001234" not in line.text for page in words.pages for line in page.lines)
    # The original is unchanged, and only an owner or admin may open it.
    assert world.files.data[f"intake/{TENANT}/faxes/{fax.id}/document"] == original
    with pytest.raises(PermissionDeniedError):
        await tools.version_picture(TENANT, MEMBER, fax.id, 1, 1, width=200)
    assert (await tools.version_picture(TENANT, ADMIN, fax.id, 1, 1, width=200)).startswith(PNG)
    # The original is from before the redaction: documents audits each opening, and an
    # administrator without `documents.originals.see` is refused too.
    assert world.store.original_reads == [(fax.id, 1, ADMIN.user_id)]
    versions = (await tools.versions(TENANT, fax.id))[1]
    assert [(v.number, v.restricted) for v in versions] == [(1, True), (2, False)]
    world.store.originals.clear()
    with pytest.raises(PermissionDeniedError):
        await tools.version_picture(TENANT, ADMIN, fax.id, 1, 1, width=200)
    # The redacted version, in force, is not restricted.
    assert (await tools.version_picture(TENANT, ADMIN, fax.id, 2, 1, width=200)).startswith(PNG)
    world.store.originals.add(ADMIN.user_id)
    # Taking the redaction back shows the words again, so it is for an admin too.
    with pytest.raises(PermissionDeniedError):
        await tools.undo(TENANT, MEMBER, fax.id)
    fax = await tools.undo(TENANT, ADMIN, fax.id)
    assert world.files.data[fax.file_key] == original


async def test_an_area_must_be_on_the_page() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    for boxes in ([], [(0.2, 0.2, 0.2, 0.4)], [(0.1, 0.1, 1.5, 0.2)]):
        with pytest.raises(ValidationError):
            await tools.redact(TENANT, MEMBER, fax.id, page=1, boxes=boxes)


async def test_undo_goes_back_one_version_at_a_time_and_keeps_the_history() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    original_key = fax.file_key
    with pytest.raises(ConflictError):
        await tools.undo(TENANT, MEMBER, fax.id)
    turned = await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)
    shorter = await tools.delete_page(TENANT, MEMBER, fax.id, page=3)
    back = await tools.undo(TENANT, MEMBER, fax.id)
    assert (back.file_key, back.page_count) == (turned.file_key, 3)
    back = await tools.undo(TENANT, MEMBER, fax.id)
    assert back.file_key == original_key
    with pytest.raises(ConflictError):
        await tools.undo(TENANT, MEMBER, fax.id)
    _fax_now, versions = await tools.versions(TENANT, fax.id)
    assert [v.action for v in versions] == ["received", "rotate", "delete", "undo", "undo"]
    assert [v.restores for v in versions[3:]] == [2, 1]
    assert shorter.file_key in world.files.data  # Undo deletes nothing.


async def test_undoing_a_split_folds_the_new_fax_back_in() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    _fax_now, new = await tools.split(TENANT, MEMBER, fax.id, pages=[2, 3])
    fax = await tools.undo(TENANT, MEMBER, fax.id)
    assert fax.page_count == 3
    assert (world.store.faxes[new.id].state, world.store.faxes[new.id].merged_into) == (
        "merged",
        fax.id,
    )


async def test_undoing_a_merge_gives_the_other_fax_back() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    other = await _fax(world, pdf_of(NO_NAME))
    await tools.merge(TENANT, MEMBER, fax.id, other_id=other.id)
    fax = await tools.undo(TENANT, MEMBER, fax.id)
    assert fax.page_count == 3
    back = world.store.faxes[other.id]
    assert (back.merged_into, back.state) == (None, "sorted")
    assert _open(world, back)  # Read again on its own.


async def test_an_edit_before_work_starts_reads_the_fax_again() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    [before] = _open(world, fax)
    assert (before.stage, before.state) == ("read", "needs_person")
    await tools.rotate(TENANT, MEMBER, fax.id, page=2, degrees=180)
    closed = world.store.cases[before.id]
    assert (closed.state, closed.detail) == ("closed", READ_AGAIN)
    items = [item for item in world.store.needs.values() if item.case_id == before.id]
    assert items and all(item.state == "withdrawn" for item in items)
    [after] = _open(world, fax)
    assert after.id != before.id and after.stage == "read"


async def test_a_turn_after_a_delete_keeps_only_the_page_kinds_of_the_pages_as_they_stand() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    [first] = _open(world, fax)
    await world.engine.reclassify(TENANT, first.id, 2, "insurance", by=USER)
    world.later(minutes=1)
    # Page 1 goes: the old page 2 is page 1 now, so the person's kind for it no longer holds.
    fax = await tools.delete_page(TENANT, MEMBER, fax.id, page=1)
    [second] = _open(world, fax)
    assert second.classified == ()
    world.later(minutes=1)
    await world.engine.reclassify(TENANT, second.id, 1, "chart_notes", by=USER)
    world.later(minutes=1)
    fax = await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)
    [third] = _open(world, fax)
    # Only the kind given on the pages as they stood is kept; the one from before the
    # delete, on the old page numbers, does not come back.
    assert [(item.page, item.kind) for item in third.classified] == [(1, "chart_notes")]


async def test_no_edit_once_an_order_from_the_fax_has_gone_past_reading() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(CPAP_FAX))
    assert any(case.stage not in ("sort", "read") for case in _cases(world, fax))
    with pytest.raises(ConflictError) as refused:
        await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)
    assert refused.value.message == STARTED
    _fax_now, versions = await tools.versions(TENANT, fax.id)
    assert len(versions) == 1  # Nothing was written.
    other = await _fax(world, pdf_of(NO_NAME))
    with pytest.raises(ConflictError):
        await tools.merge(TENANT, MEMBER, other.id, other_id=fax.id)


async def test_the_edit_check_sees_the_faxs_orders_behind_thousands_of_newer_cases() -> None:
    # B3: only the newest 5,000 cases were read, so an older fax's orders were missed and
    # a fax whose order had moved on could be changed.
    world, tools = _world()
    fax = await _fax(world, pdf_of(CPAP_FAX))
    [case, *_rest] = _cases(world, fax)
    for n in range(5001):
        filler = replace(case, id=uuid4(), number=f"IN-9{n:05d}", fax_id=uuid4())
        world.store.cases[filler.id] = filler
    with pytest.raises(ConflictError) as refused:
        await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)
    assert refused.value.message == STARTED


async def test_each_edit_is_in_the_activity_list_without_patient_detail() -> None:
    world, tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))
    await tools.rotate(TENANT, MEMBER, fax.id, page=1, degrees=270)
    await tools.redact(TENANT, MEMBER, fax.id, page=1, boxes=[(0.1, 0.1, 0.5, 0.2)])
    lines = [line.text for line in world.store.log if line.text.startswith("A person")]
    assert lines == [
        "A person changed a fax: page 1 turned to the left.",
        "A person changed a fax: 1 area on page 1 redacted.",
    ]
    assert not any("ZZT" in text or "1957" in text for text in world.said())


async def test_a_text_fax_has_no_pages_to_change() -> None:
    world, tools = _world()
    fax = await _fax(world, CPAP_FAX.encode(), "text/plain")
    with pytest.raises(ValidationError):
        await tools.pictures(TENANT, fax.id, width=160)


async def test_without_file_storage_the_tools_say_it_is_not_connected() -> None:
    world, _tools = _world()
    fax = await _fax(world, pdf_of(NO_NAME))

    class NoFiles:
        async def put(self, *, key: str, data: bytes, content_type: str) -> str:
            raise NotConnected("File storage for faxes is not connected yet")

        async def get(self, *, key: str) -> bytes:
            raise NotConnected("File storage for faxes is not connected yet")

    cut = PageTools(world.store, world.engine, replace(world.outside, files=NoFiles()))
    with pytest.raises(ServiceUnavailableError, match="not connected"):
        await cut.pictures(TENANT, fax.id, width=160)
    with pytest.raises(ServiceUnavailableError, match="not connected"):
        await cut.rotate(TENANT, MEMBER, fax.id, page=1, degrees=90)


def test_pages_are_named_in_plain_words() -> None:
    assert page_list([3]) == "page 3"
    assert page_list([4, 3, 5]) == "pages 3 to 5"
    assert page_list([1, 4, 6]) == "pages 1, 4 and 6"

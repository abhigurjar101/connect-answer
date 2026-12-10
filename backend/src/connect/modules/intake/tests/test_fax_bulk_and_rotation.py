"""Many faxes changed at once from the fax grid, a page cropped, the words read put into
documents' search index, and a new fax given to the next person on shift. All synthetic."""

from __future__ import annotations

import io
from uuid import UUID

import pytest
from pypdf import PdfReader

from connect.modules.intake.application.desk import Actor, FaxBulkChange
from connect.modules.intake.domain.lists import Option
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.test_page_tools import NO_NAME, pdf_of
from connect.modules.intake.tests.test_page_tools import _fax as received  # pyright: ignore[reportPrivateUsage]
from connect.modules.intake.tests.test_page_tools import _world as page_world  # pyright: ignore[reportPrivateUsage]
from connect.platform.common.errors import PermissionDeniedError, ValidationError

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
OTHER = UUID("66666666-6666-4666-8666-666666666666")


async def _two(world: World) -> list[UUID]:
    first = await world.one()
    second = await world.one()
    return [first.fax_id, second.fax_id]


async def test_priority_tag_and_comment_are_set_on_many_faxes() -> None:
    world = World()
    await world.desk.save_list(TENANT, ADMIN, "fax_tag", [Option("URG", "Urgent")])
    ids = await _two(world)
    done = await world.desk.bulk_faxes(
        TENANT, MEMBER, ids, FaxBulkChange(priority="FPT001", tag="URG", comment="  Call back ")
    )
    assert [(f.priority, f.tag, f.comment) for f in done] == [("FPT001", "URG", "Call back")] * 2
    # A field not asked for is kept.
    done = await world.desk.bulk_faxes(TENANT, MEMBER, ids, FaxBulkChange(priority="FPT003"))
    assert [(f.priority, f.tag) for f in done] == [("FPT003", "URG")] * 2


async def test_every_value_is_checked_before_any_fax_changes() -> None:
    world = World()
    ids = await _two(world)
    with pytest.raises(ValidationError):
        await world.desk.bulk_faxes(TENANT, MEMBER, ids, FaxBulkChange(tag="X", priority="NOPE"))
    with pytest.raises(ValidationError):
        await world.desk.bulk_faxes(TENANT, MEMBER, ids, FaxBulkChange())
    with pytest.raises(ValidationError):
        await world.desk.bulk_faxes(TENANT, MEMBER, [], FaxBulkChange(priority="FPT001"))
    assert all(world.store.faxes[i].tag == "" for i in ids)


async def test_only_an_admin_gives_many_faxes_to_someone_else() -> None:
    world = World()
    ids = await _two(world)
    with pytest.raises(PermissionDeniedError):
        await world.desk.bulk_faxes(
            TENANT, MEMBER, ids, FaxBulkChange(assign=True, assigned_to=OTHER)
        )
    mine = await world.desk.bulk_faxes(
        TENANT, MEMBER, ids, FaxBulkChange(assign=True, assigned_to=MEMBER.user_id)
    )
    assert {f.assigned_to for f in mine} == {MEMBER.user_id}
    given = await world.desk.bulk_faxes(
        TENANT, ADMIN, ids, FaxBulkChange(assign=True, assigned_to=OTHER)
    )
    assert {f.assigned_to for f in given} == {OTHER}


async def test_many_faxes_are_rejected_with_one_reason() -> None:
    world = World()
    ids = await _two(world)
    with pytest.raises(ValidationError):
        await world.desk.bulk_faxes(TENANT, ADMIN, ids, FaxBulkChange(reject_reason="NOPE"))
    await world.desk.reject_fax(TENANT, ADMIN, ids[0], reason="JUNK", comment="")
    done = await world.desk.bulk_faxes(
        TENANT, ADMIN, ids, FaxBulkChange(reject_reason="DUP", reject_comment="Sent twice")
    )
    # The one already rejected keeps its own reason.
    assert [(f.state, f.reject_reason) for f in done] == [("rejected", "JUNK"), ("rejected", "DUP")]


async def test_a_crop_keeps_a_new_version_and_undo_brings_the_page_back() -> None:
    world, tools = page_world()
    fax = await received(world, pdf_of(NO_NAME))
    original_key = fax.file_key
    with pytest.raises(ValidationError):
        await tools.crop(TENANT, MEMBER, fax.id, page=1, box=(0.1, 0.1, 0.11, 0.5))
    with pytest.raises(ValidationError):
        await tools.crop(TENANT, MEMBER, fax.id, page=1, box=(0.1, 0.1, 1.4, 0.5))
    cropped = await tools.crop(TENANT, MEMBER, fax.id, page=1, box=(0.5, 0.0, 0.0, 0.5))
    assert cropped.version == 2 and cropped.page_count == 3
    reader = PdfReader(io.BytesIO(world.files.data[cropped.file_key]))
    box = reader.pages[0].mediabox
    # Half the width and half the height of a letter page, give or take the rendering.
    assert float(box.width) < 0.6 * 612 and float(box.height) < 0.6 * 792
    _fax, versions = await tools.versions(TENANT, fax.id)
    assert [(v.action, v.detail) for v in versions][-1] == ("crop", "Page 1 cropped.")
    back = await tools.undo(TENANT, MEMBER, fax.id)
    assert back.file_key == original_key


async def test_the_words_read_are_indexed_for_search_and_can_be_indexed_again() -> None:
    world = World()
    case = await world.one()
    version, pages = world.store.fax_words[case.fax_id]
    assert version == 1 and pages and "E0601" in " ".join(pages)
    world.store.fax_words.clear()
    assert await world.desk.index_fax_words(TENANT) == 1
    assert case.fax_id in world.store.fax_words


class Rotation:
    def __init__(self, person: UUID | None) -> None:
        self.person = person
        self.asked: list[UUID] = []

    async def give_new(self, tenant_id: UUID, fax_id: UUID) -> UUID | None:
        self.asked.append(fax_id)
        return self.person


async def test_a_new_fax_goes_to_the_person_the_rotation_names() -> None:
    world = World()
    world.engine.rotation = Rotation(OTHER)
    case = await world.one()
    assert world.store.faxes[case.fax_id].assigned_to == OTHER
    nobody = Rotation(None)
    world.engine.rotation = nobody
    case = await world.one()
    assert world.store.faxes[case.fax_id].assigned_to is None and nobody.asked == [case.fax_id]

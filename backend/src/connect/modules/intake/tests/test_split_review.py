"""Reviewing how a fax was split: the tree, moving pages, adding a patient, retyping,
merging and dividing documents, which orders are read again, and the record of each
change. All names and numbers are invented."""

from __future__ import annotations

from uuid import uuid4

import pytest

from connect.modules.intake.application.splits import EMPTIED, READ_AGAIN, SplitDesk
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.pages import STARTED
from connect.modules.intake.domain.splits import add_patient, divide, merge, move_page, retype
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError

OTHER_PATIENT = (
    CPAP_FAX.split("\f")[0]
    .replace("Testa Sampleton", "Riley Fixture")
    .replace("ZZT0001234", "TEST555000")
    .replace("03/04/1957", "07/21/1962")
)
THIRD_PATIENT = (
    CPAP_FAX.split("\f")[0]
    .replace("Testa Sampleton", "Casey Mockwell")
    .replace("ZZT0001234", "TEST777000")
    .replace("03/04/1957", "01/15/1970")
)
LOOSE = "CHART NOTES\nOffice visit for the sleep problem.\n"


class Audit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)


def _desk(world: World) -> tuple[SplitDesk, Audit]:
    audit = Audit()
    return SplitDesk(world.store, world.engine, audit=audit, now=lambda: world.clock), audit


async def _sorted_only(world: World, text: str) -> list[Case]:
    """The cases of a fax as sorting makes them, before anything is read."""
    fax = await world.engine.receive(
        TENANT, data=text.encode(), content_type="text/plain", source="upload", sender="test"
    )
    return await world.engine.sort(TENANT, fax.id)


# ---- the layout, as code works it out --------------------------------------------------


A, B = uuid4(), uuid4()
LAYOUT = {
    A: (Document("prescription", (1,)), Document("study", (2, 3))),
    B: (Document("prescription", (4,)),),
}


def test_a_page_moves_to_another_patients_document_and_both_are_affected() -> None:
    change = move_page(LAYOUT, 3, to_case=B, to_document=0)
    assert change.layout[A] == (Document("prescription", (1,)), Document("study", (2,)))
    assert change.layout[B] == (Document("prescription", (3, 4)),)
    assert change.affected == {A, B}


def test_a_page_moved_to_a_new_document_keeps_its_kind_unless_told() -> None:
    change = move_page(LAYOUT, 3, to_case=A, to_document=None)
    assert change.layout[A][-1] == Document("study", (3,))
    assert change.affected == {A}
    chosen = move_page(LAYOUT, 3, to_case=A, to_document=None, kind="chart_notes")
    assert Document("chart_notes", (3,)) in chosen.layout[A]


def test_a_document_left_empty_is_dropped_and_a_page_cannot_stay_where_it_is() -> None:
    change = move_page(LAYOUT, 4, to_case=A, to_document=0)
    assert change.layout[B] == ()
    with pytest.raises(ValidationError):
        move_page(LAYOUT, 1, to_case=A, to_document=0)
    with pytest.raises(ValidationError):
        move_page(LAYOUT, 9, to_case=A, to_document=0)


def test_adding_a_patient_takes_the_pages_with_their_kinds() -> None:
    new = uuid4()
    change = add_patient(LAYOUT, [2, 3], new)
    assert change.layout[new] == (Document("study", (2, 3)),)
    assert change.layout[A] == (Document("prescription", (1,)),)
    assert change.affected == {A, new}
    with pytest.raises(ValidationError):
        add_patient(LAYOUT, [1, 2, 3, 4], uuid4())


def test_retype_merge_and_divide_touch_only_that_order() -> None:
    assert retype(LAYOUT, A, 1, "chart_notes").layout[A][1].kind == "chart_notes"
    merged = merge(LAYOUT, A, 0, 1)
    assert merged.layout[A] == (Document("prescription", (1, 2, 3)),)
    divided = divide(LAYOUT, A, 1, 3)
    assert divided.layout[A] == (
        Document("prescription", (1,)),
        Document("study", (2,)),
        Document("study", (3,)),
    )
    assert merged.affected == divided.affected == {A}
    with pytest.raises(ValidationError):
        divide(LAYOUT, A, 1, 2)


# ---- the desk, on a sorted fax ---------------------------------------------------------


async def test_the_tree_lists_each_patient_with_documents_and_pages() -> None:
    world = World()
    cases = await world.fax(CPAP_FAX.split("\f")[0] + "\f" + OTHER_PATIENT + "\f" + LOOSE)
    desk, _audit = _desk(world)
    view = await desk.view(TENANT, cases[0].id)
    assert [item.case.part for item in view.cases] == [1, 2]
    assert view.editable and view.checking
    assert all(item.waiting for item in view.cases)
    pages = sorted(p for item in view.cases for d in item.documents for p in d.pages)
    assert pages == [1, 2, 3]


async def test_moving_a_page_while_sorting_is_checked_reads_nothing_until_approved() -> None:
    world = World()
    cases = await world.fax(CPAP_FAX.split("\f")[0] + "\f" + OTHER_PATIENT + "\f" + LOOSE)
    first, second = cases
    desk, audit = _desk(world)
    # The loose page went with the page before it: the second patient.
    assert 3 in [p for d in world.case(second).documents for p in d.pages]
    view = await desk.move(TENANT, USER, first.id, page=3, to_case=first.id, to_document=None)
    one = next(item for item in view.cases if item.case.id == first.id)
    assert [d.pages for d in one.documents] == [(1,), (3,)]
    assert world.case(first).stage == "sort" and world.case(second).stage == "sort"
    assert world.case(first).values == ()
    line = world.said(first)[-1]
    assert line.startswith("A person changed how a fax was split: page 3 moved")
    assert "Sampleton" not in line and "Fixture" not in line
    assert [(r.action, r.actor_id) for r in audit.records] == [("intake.split.move", USER)]
    await desk.approve(TENANT, USER, first.id)
    assert world.case(first).stage != "sort" and world.case(second).stage != "sort"
    assert audit.records[-1].action == "intake.split.approve"


async def test_only_the_orders_whose_pages_changed_are_read_again() -> None:
    world = World()
    text = CPAP_FAX + "\f" + OTHER_PATIENT + "\f" + THIRD_PATIENT
    cases = await _sorted_only(world, text)
    assert [case.stage for case in cases] == ["read", "read", "read"]
    first, second, third = cases
    desk, _audit = _desk(world)
    # Page 2 is the first patient's sleep study: it goes to the second patient.
    await desk.move(TENANT, USER, first.id, page=2, to_case=second.id, to_document=None)
    assert world.case(first).stage != "read" and world.case(first).values
    # Read again on its own: its values come from its new pages.
    assert world.case(second).values and world.case(second).detail != READ_AGAIN
    untouched = world.case(third)
    assert untouched.stage == "read" and untouched.values == ()
    assert untouched.updated_at == third.updated_at
    assert [d.pages for d in world.case(second).documents] == [(2,), (3,)]


async def test_adding_a_patient_opens_a_new_order_on_the_same_fax() -> None:
    world = World()
    cases = await _sorted_only(world, CPAP_FAX + "\f" + OTHER_PATIENT)
    first = cases[0]
    desk, audit = _desk(world)
    view, created = await desk.add_patient(TENANT, USER, first.id, pages=[2])
    assert created.fax_id == first.fax_id and created.part == 3
    assert [d.pages for d in world.case(created).documents] == [(2,)]
    assert world.case(created).values  # read on its own at once
    assert [d.pages for d in world.case(first).documents] == [(1,)]
    assert len(view.cases) == 3
    assert audit.records[-1].action == "intake.split.add_patient"
    fax = world.store.faxes[first.fax_id]
    assert fax.version == 1  # the fax file is never changed


async def test_an_order_left_with_no_page_is_closed() -> None:
    world = World()
    cases = await _sorted_only(world, CPAP_FAX.split("\f")[0] + "\f" + OTHER_PATIENT)
    first, second = cases
    desk, _audit = _desk(world)
    await desk.move(TENANT, USER, second.id, page=2, to_case=first.id, to_document=None)
    assert world.case(second).state == "closed" and world.case(second).detail == EMPTIED
    assert world.case(first).detail != READ_AGAIN or world.case(first).stage != "read"


async def test_no_change_once_an_order_from_the_fax_has_gone_past_reading() -> None:
    world = World()
    cases = await world.fax(CPAP_FAX + "\f" + OTHER_PATIENT)
    desk, _audit = _desk(world)
    view = await desk.view(TENANT, cases[0].id)
    assert not view.editable and view.why_not == STARTED
    with pytest.raises(ConflictError):
        await desk.retype(TENANT, USER, cases[0].id, document=0, kind="chart_notes")


async def test_retyping_a_document_is_the_persons_word_for_its_pages() -> None:
    world = World()
    cases = await _sorted_only(world, CPAP_FAX)
    desk, _audit = _desk(world)
    await desk.retype(TENANT, USER, cases[0].id, document=1, kind="chart_notes")
    case = world.case(cases[0])
    assert any(d.kind == "chart_notes" and d.pages == (2,) for d in case.documents)
    assert [(item.page, item.kind, item.by) for item in case.classified] == [
        (2, "chart_notes", USER)
    ]
    with pytest.raises(ValidationError):
        await desk.retype(TENANT, USER, cases[0].id, document=0, kind="not_a_kind")

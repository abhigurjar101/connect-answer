"""The two read-only facts the visual Intake screens use: whether an order's patient was found
on file, and the pages of an order's own fax. All names and numbers are invented."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from uuid import uuid4

from connect.modules.intake.api.match_routes import SplitResponse
from connect.modules.intake.api.routes import CaseCard
from connect.modules.intake.application.splits import SplitDesk
from connect.modules.intake.domain.board import EXISTING, NEW, patient_match
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, World

FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _case() -> Case:
    return asyncio.run(World().one(FIRST_PAGE))


def test_the_match_is_empty_before_the_patient_step_decided() -> None:
    case = replace(_case(), marks=frozenset(), filed_on=None)
    assert patient_match(case) == ""
    assert CaseCard.of(case).patient_match == ""


def test_a_created_patient_is_new() -> None:
    case = replace(_case(), marks=frozenset({NEW}), filed_on=None)
    assert patient_match(case) == "new"
    assert CaseCard.of(case).patient_match == "new"


def test_a_matched_patient_is_existing() -> None:
    case = replace(_case(), marks=frozenset({EXISTING}), filed_on=None)
    assert patient_match(case) == "existing"
    assert CaseCard.of(case).patient_match == "existing"


def test_a_fax_filed_on_an_open_order_is_existing_even_with_the_new_mark() -> None:
    case = replace(_case(), marks=frozenset({NEW}), filed_on=uuid4())
    assert patient_match(case) == "existing"


def test_the_card_lists_the_pages_of_the_own_fax_in_order_and_leaves_out_a_later_fax() -> None:
    later = uuid4()
    case = replace(
        _case(),
        documents=(
            Document("study", (5, 3)),
            Document("prescription", (1, 2, 3)),
            Document("chart_notes", (1, 2), fax_id=later),
            Document("chart_notes", (9,), fax_id=later),
        ),
    )
    assert CaseCard.of(case).own_pages == [1, 2, 3, 5]


def test_a_card_with_no_documents_has_no_pages() -> None:
    assert CaseCard.of(replace(_case(), documents=())).own_pages == []


def test_the_split_answer_gives_each_patient_its_match() -> None:
    world = World()
    first = asyncio.run(world.one(FIRST_PAGE))
    marked = replace(first, marks=frozenset({NEW}), filed_on=None)
    world.store.cases[first.id] = marked
    desk = SplitDesk(world.store, world.engine, audit=_Audit(), now=lambda: world.clock)
    view = asyncio.run(desk.view(TENANT, first.id))
    answer = SplitResponse.of(view)
    assert [p.patient_match for p in answer.patients] == ["new"]


class _Audit:
    async def record(self, entry: object) -> None:
        return None

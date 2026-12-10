"""Sorting and splitting a fax: an unrecognised fax always goes to a person, the model's
sorting is checked by code and cross-checked by keywords, and a fax is split by who the
pages name."""

from __future__ import annotations

import json
from collections.abc import Generator, Sequence
from dataclasses import replace

from connect.integrations.ports import (
    DocumentText,
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    SortedPage,
)
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.sorting import (
    PageIdentity,
    check_pages,
    identity_from_lines,
    identity_of,
    split_by_identity,
)
from connect.modules.intake.infrastructure.model_sorter import ModelPageSorter
from connect.modules.intake.infrastructure.simulators import KeywordSorter, TextWords
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World

UNKNOWN = "Hello\nPlease call us back about the invoice.\n"
OTHER_PATIENT = (
    CPAP_FAX.split("\f")[0]
    .replace("Testa Sampleton", "Riley Fixture")
    .replace("ZZT0001234", "TEST555000")
    .replace("03/04/1957", "07/21/1962")
)


# ---- 1. an unrecognised fax goes to a person -----------------------------------------


async def test_an_unrecognised_fax_waits_at_sorting_for_a_person() -> None:
    world = World()
    case = await world.one(UNKNOWN)
    assert (case.stage, case.state, case.reason) == ("sort", "needs_person", "unknown_fax")
    item = world.open_item(case)
    assert item.detail == "We could not tell what this fax is. Please look."
    # The inbox kinds are offered by name too (see test_inbox.py).
    assert [choice.key for choice in item.choices][:2] == ["not_an_order", "is_an_order"]
    assert "kind:records_request" in [choice.key for choice in item.choices]


async def test_not_an_order_is_closed_only_with_a_persons_name() -> None:
    world = World()
    case = await world.one(UNKNOWN)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("not_an_order"), by=USER)
    assert case.state == "closed"
    assert "A person said this fax is not an order" in case.detail
    settled = world.store.needs[item.id]
    assert (settled.resolved_by, settled.resolution) == (USER, "not_an_order")
    assert settled.resolved_at is not None


async def test_it_is_an_order_goes_on_to_reading() -> None:
    world = World()
    case = await world.one(UNKNOWN)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("is_an_order"), by=USER)
    assert case.kind == "new_order"
    assert case.stage != "sort"
    assert case.step("sort") is not None and case.step("sort").level == "confirmed"  # type: ignore[union-attr]


# ---- 2. checked by code, cross-checked, split by identity ------------------------------


def test_code_finds_pages_out_of_range_missing_twice_or_unknown() -> None:
    kinds = ("prescription", "other")
    assert check_pages([(1, "prescription"), (2, "other")], 2, kinds) == ()
    problems = check_pages([(1, "prescription"), (1, "other"), (5, "x")], 2, kinds)
    assert len(problems) == 4


def test_identity_is_name_and_birth_date_normalised() -> None:
    one = identity_from_lines(["Patient: Testa Sampleton", "DOB: 03/04/1957"])
    other = identity_from_lines(["Name: SAMPLETON, Testa", "Date of birth: 3/4/1957"])
    assert one == other == PageIdentity("sampleton testa", "1957-03-04")
    # A claim from the sorter counts only where the page proves it.
    page = "Patient: Testa Sampleton\nDOB: 03/04/1957"
    assert identity_of("Testa Sampleton", "03/04/1957", page) == one
    assert identity_of("Riley Fixture", "07/21/1962", page).empty


def test_one_name_with_two_birth_dates_is_a_doubt_not_two_patients() -> None:
    pages = [
        PageIdentity("sampleton testa", "1957-03-04"),
        PageIdentity("sampleton testa", "1957-03-05"),
    ]
    split = split_by_identity(pages, ("prescription", "study"))
    assert split.doubts
    clear = split_by_identity(
        [PageIdentity("sampleton testa", "1957-03-04"), PageIdentity("sampleton testa", "")],
        ("prescription", "study"),
    )
    assert clear == replace(clear, patients=(1, 1), doubts=())


async def test_two_patients_by_identity_still_make_two_cases() -> None:
    world = World()
    cases = await world.fax(CPAP_FAX + "\f" + OTHER_PATIENT)
    assert [case.part for case in cases] == [1, 2]
    assert all(case.stage != "sort" for case in cases)


async def test_a_page_that_could_belong_to_either_patient_goes_to_a_person() -> None:
    world = World()
    loose = "CHART NOTES\nOffice visit for the sleep problem.\n"
    cases = await world.fax(CPAP_FAX.split("\f")[0] + "\f" + OTHER_PATIENT + "\f" + loose)
    assert cases and all(case.reason == "check_sorting" for case in cases)
    assert all(case.stage == "sort" for case in cases)
    item = world.open_item(cases[0])
    case = await world.engine.resolve(TENANT, item.id, Resolution("sorting_right"), by=USER)
    assert case.stage != "sort"


class _Conversation:
    def __init__(self, text: str) -> None:
        self._text = text

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield LlmTextDelta(self._text)
        yield LlmTurnEnd("end")

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        raise AssertionError("one turn")


class Saying:
    """A model that gives the answer it is told to."""

    def __init__(self, pages: list[dict[str, object]]) -> None:
        self._text = json.dumps({"pages": pages})
        self.sent: list[LlmMessage] = []

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> _Conversation:
        self.sent.extend(messages)
        return _Conversation(self._text)


def _words(text: str) -> DocumentText:
    return TextWords().read(data=text.encode(), content_type="text/plain")


def test_the_model_sorter_reads_kind_name_and_birth_date() -> None:
    model = Saying(
        [{"page": 1, "kind": "prescription", "name": "Testa Sampleton", "birth_date": "03/04/1957"}]
    )
    found = ModelPageSorter(model).sort(text=_words("DME ORDER FORM"), kinds=("prescription",))  # pyright: ignore[reportArgumentType]
    assert found == [SortedPage(1, "prescription", name="Testa Sampleton", birth_date="03/04/1957")]


def _with_sorters(world: World, model: Saying) -> None:
    world.engine._outside = replace(  # pyright: ignore[reportPrivateUsage]
        world.outside,
        sorter=ModelPageSorter(model),  # pyright: ignore[reportArgumentType]
        check_sorter=KeywordSorter(),
    )


async def test_a_model_answer_that_fails_the_checks_goes_to_a_person() -> None:
    world = World()
    _with_sorters(world, Saying([{"page": 1, "kind": "prescription"}, {"page": 9, "kind": "x"}]))
    case = await world.one(CPAP_FAX)
    assert (case.stage, case.reason) == ("sort", "check_sorting")
    assert "left out page 2" in case.detail


async def test_model_and_keywords_that_disagree_go_to_a_person() -> None:
    world = World()
    _with_sorters(
        world,
        Saying([{"page": 1, "kind": "chart_notes"}, {"page": 2, "kind": "study"}]),
    )
    case = await world.one(CPAP_FAX)
    assert (case.stage, case.reason) == ("sort", "check_sorting")
    assert "disagree on page 1" in case.detail


async def test_model_and_keywords_that_agree_go_straight_on() -> None:
    world = World()
    _with_sorters(
        world,
        Saying(
            [
                {"page": 1, "kind": "prescription", "name": "Testa Sampleton"},
                {"page": 2, "kind": "study", "name": "Testa Sampleton"},
            ]
        ),
    )
    case = await world.one(CPAP_FAX)
    assert case.stage not in ("sort", "read")

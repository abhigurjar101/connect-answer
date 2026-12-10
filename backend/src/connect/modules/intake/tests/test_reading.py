"""Reading a document two ways, and what the checks let through."""

from __future__ import annotations

import json
from collections.abc import Generator, Mapping, Sequence
from dataclasses import replace

import pytest

from connect.ai.evaluations.intake_golden import (
    CHECKLIST_ORDER,
    CPAP_ORDER,
    GOLDEN,
    TWO_DIGIT_YEAR,
    TWO_PAGE_ORDER,
    Answered,
)
from connect.ai.evaluations.intake_reading import evaluate, gate, score_case
from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    ProposedValue,
)
from connect.modules.intake.application.reader import pages_of, questions, read_document
from connect.modules.intake.domain.extraction import Reading, locate
from connect.modules.intake.domain.fields import CATALOG, dates_in, normalise
from connect.modules.intake.infrastructure.model_reader import ModelFieldReader


class Words:
    def __init__(self, text: DocumentText) -> None:
        self._text = text

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        return self._text


class Scripted:
    """A reader that answers what the test tells it to."""

    def __init__(self, values: Sequence[ProposedValue]) -> None:
        self._values = values
        self.given_text: list[DocumentText | None] = []

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        self.given_text.append(text)
        return self._values


def _read(
    case: Answered,
    first: Sequence[ProposedValue] | None = None,
    second: Sequence[ProposedValue] | None = None,
) -> Reading:
    return read_document(
        data=b"%PDF-synthetic",
        content_type="application/pdf",
        words=Words(case.case.document),
        first=Scripted(case.answers if first is None else first),
        second=Scripted(case.answers if second is None else second),
    )


def _swap(case: Answered, name: str, value: str, quote: str | None = None) -> list[ProposedValue]:
    return [
        replace(answer, value=value, quote=quote or answer.quote) if answer.name == name else answer
        for answer in case.answers
    ]


def _without(case: Answered, name: str) -> list[ProposedValue]:
    return [answer for answer in case.answers if answer.name != name]


def test_two_correct_readings_pass_the_release_gate() -> None:
    by_name = {item.case.name: item for item in GOLDEN}
    report = evaluate([item.case for item in GOLDEN], lambda case: _read(by_name[case.name]))
    assert report.count("wrong") == 0
    assert report.count("missed") == 0
    assert report.count("to_person") == 0
    assert report.critical_accuracy == 1.0
    assert gate(report) == ()


def test_every_accepted_value_says_where_it_is_on_the_page() -> None:
    reading = _read(TWO_PAGE_ORDER)
    code = reading.field("hcpcs_codes").values[0]
    assert code.evidence.page == 2
    assert code.evidence.quote == "Standard manual wheelchair K0001"
    assert 0 < code.evidence.box.top < code.evidence.box.bottom < 1


def test_a_value_whose_quote_is_not_on_the_page_is_dropped() -> None:
    invented = _swap(CPAP_ORDER, "member_id", "ABC999", "Member ID: ABC999")
    reading = _read(CPAP_ORDER, first=invented, second=invented)
    assert reading.field("member_id").status == "missing"
    assert [r.reason for r in reading.rejected] == ["quote_not_on_page"] * 2


def test_a_value_that_is_not_in_its_own_quote_is_dropped() -> None:
    wrong = _swap(CPAP_ORDER, "patient_dob", "1975-03-04")
    reading = _read(CPAP_ORDER, first=wrong, second=wrong)
    assert reading.field("patient_dob").status == "missing"
    assert {r.reason for r in reading.rejected} == {"value_not_in_quote"}


def test_a_quote_from_another_page_is_dropped() -> None:
    moved = [
        replace(answer, page=1) if answer.name == "hcpcs_codes" else answer
        for answer in TWO_PAGE_ORDER.answers
    ]
    reading = _read(TWO_PAGE_ORDER, first=moved, second=moved)
    assert reading.field("hcpcs_codes").status == "missing"


def test_readings_that_differ_go_to_a_person_with_both_candidates() -> None:
    other = _swap(CPAP_ORDER, "signed_date", "2026-11-02", "Order date: 11/02/2026")
    other = [replace(a, value="1957-03-04") if a.name == "order_date" else a for a in other]
    other = [replace(a, quote="DOB: 03/04/1957") if a.name == "order_date" else a for a in other]
    reading = _read(CPAP_ORDER, second=other)
    field = reading.field("order_date")
    assert field.status == "needs_person"
    assert field.reason == "readings_differ"
    assert field.values == ()
    assert {c.value for c in field.candidates} == {"2026-11-02", "1957-03-04"}
    assert reading.needs_person


def test_a_critical_field_from_one_reading_only_goes_to_a_person() -> None:
    reading = _read(CPAP_ORDER, second=_without(CPAP_ORDER, "member_id"))
    assert reading.field("member_id").status == "needs_person"
    assert reading.field("member_id").reason == "one_reading_only"


def test_another_field_is_kept_from_one_reading() -> None:
    reading = _read(CPAP_ORDER, second=_without(CPAP_ORDER, "patient_phone"))
    assert reading.field("patient_phone").status == "accepted"
    assert reading.field("patient_phone").values[0].value == "5550100142"


def test_code_lists_must_match_exactly() -> None:
    reading = _read(CPAP_ORDER, second=[a for a in CPAP_ORDER.answers if a.value != "E0562"])
    assert reading.field("hcpcs_codes").status == "needs_person"


def test_a_two_digit_year_is_never_turned_into_a_date_of_birth() -> None:
    guess = [*TWO_DIGIT_YEAR.answers, ProposedValue("patient_dob", "1949-05-06", 1, "DOB 5/6/49")]
    reading = _read(TWO_DIGIT_YEAR, first=guess, second=guess)
    assert reading.field("patient_dob").status == "missing"
    assert dates_in("DOB 5/6/49") == ()


def test_the_same_mistake_in_both_readings_is_counted_and_blocks_the_release() -> None:
    # Both readers take the group number for the member ID. The words are on the page, so
    # only the golden answer can catch it.
    mixed_up = _swap(CPAP_ORDER, "member_id", "GRP0099", "Group: GRP0099")
    reading = _read(CPAP_ORDER, first=mixed_up, second=mixed_up)
    assert reading.field("member_id").status == "accepted"
    report = evaluate([CPAP_ORDER.case], lambda _case: reading)
    assert [item.field for item in report.wrong] == ["member_id"]
    assert any("wrong member_id was accepted" in failure for failure in gate(report))


def test_reporting_unselected_checklist_items_is_scored_wrong() -> None:
    careless = [*CHECKLIST_ORDER.answers, ProposedValue("hcpcs_codes", "E0470", 1, "E0470 BiPAP")]
    scored = score_case(CHECKLIST_ORDER.case, _read(CHECKLIST_ORDER, careless, careless))
    assert next(item for item in scored if item.field == "hcpcs_codes").outcome == "wrong"


def test_the_second_reader_is_not_given_the_words_of_the_first() -> None:
    first, second = Scripted(CPAP_ORDER.answers), Scripted(CPAP_ORDER.answers)
    read_document(
        data=b"x",
        content_type="application/pdf",
        words=Words(CPAP_ORDER.case.document),
        first=first,
        second=second,
    )
    assert first.given_text == [CPAP_ORDER.case.document]
    assert second.given_text == [None]


def test_a_quote_may_run_over_a_line_break() -> None:
    page = pages_of(TWO_PAGE_ORDER.case.document)[0]
    box = locate(page, "casey   specimen born 1971-12-02")
    assert box is not None
    assert box.top == page.lines[1].box.top
    assert box.bottom == page.lines[2].box.bottom
    assert locate(page, "Specimen Casey") is None


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("03/04/1957", "1957-03-04"),
        ("3-4-1957", "1957-03-04"),
        ("March 4th, 1957", "1957-03-04"),
        ("Sept. 9 2026", "2026-09-09"),
        ("1957-03-04", "1957-03-04"),
        ("02/30/2026", ""),
        ("3/4/57", ""),
        ("03/04/1957 or 03/05/1957", ""),
    ],
)
def test_dates_are_compared_in_one_spelling(written: str, expected: str) -> None:
    assert normalise("date", written) == expected


def test_names_ids_and_phones_are_compared_in_one_spelling() -> None:
    assert normalise("name", "  O'Sample-Ton,  JR. ") == "o sample ton jr"
    assert normalise("identifier", "zzt-000 1234") == "ZZT0001234"
    assert normalise("code", "g47.33") == "G4733"
    assert normalise("phone", "+1 (555) 010-0142") == "5550100142"
    assert normalise("phone", "010-0142") == ""


class _Conversation:
    def __init__(self, *items: LlmTextDelta | LlmTurnEnd) -> None:
        self._items = items

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield from self._items

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        raise AssertionError("the reader takes one turn")


class _Model:
    """Answers in JSON text, as the Azure model does, or by a tool call when asked to."""

    def __init__(self, arguments: Mapping[str, object] | None, *, by_tool: bool = False) -> None:
        self._arguments = arguments
        self._by_tool = by_tool
        self.prompt = ""
        self.tools: Sequence[LlmToolSpec] = ()

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> _Conversation:
        self.prompt = messages[0].content
        self.tools = tools
        if self._arguments is None:
            return _Conversation(LlmTurnEnd("end"))
        if self._by_tool:
            call = LlmToolCall(id="1", name="record_values", arguments=self._arguments)
            return _Conversation(LlmTurnEnd("tool_use", (call,)))
        answer = f"```json\n{json.dumps(self._arguments)}\n```"
        return _Conversation(LlmTextDelta(answer), LlmTurnEnd("end"))


def _ask(model: _Model, text: DocumentText | None) -> Sequence[ProposedValue]:
    return ModelFieldReader(model).propose(
        data=b"x", content_type="application/pdf", text=text, fields=questions(CATALOG)
    )


def test_the_model_reader_returns_what_the_model_reported_and_drops_malformed_entries() -> None:
    model = _Model(
        {
            "values": [
                {
                    "name": "member_id",
                    "value": "ZZT0001234",
                    "page": 1,
                    "quote": "Member ID: ZZT-000-1234",
                },
                {"name": "patient_dob", "value": "1957-03-04", "page": "1", "quote": "DOB"},
                {"name": "patient_dob", "value": "1957-03-04"},
                "not an entry",
            ]
        }
    )
    values = _ask(model, CPAP_ORDER.case.document)
    assert values == [ProposedValue("member_id", "ZZT0001234", 1, "Member ID: ZZT-000-1234")]
    assert "--- page 1 ---" in model.prompt
    assert "hcpcs_codes (many)" in model.prompt
    # The model in our Azure subscription takes no tools: the answer comes as JSON text.
    assert model.tools == []


def test_the_model_reader_also_takes_an_answer_given_as_a_tool_call() -> None:
    entry = {"name": "member_id", "value": "ZZT0001234", "page": 1, "quote": "ZZT-000-1234"}
    model = _Model({"values": [entry]}, by_tool=True)
    assert [value.value for value in _ask(model, CPAP_ORDER.case.document)] == ["ZZT0001234"]


def test_a_model_failure_is_a_reading_failure() -> None:
    class Down:
        def start(
            self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
        ) -> _Conversation:
            raise LlmError("unreachable")

    with pytest.raises(DocumentReadError):
        ModelFieldReader(Down()).propose(
            data=b"x",
            content_type="application/pdf",
            text=CPAP_ORDER.case.document,
            fields=questions(CATALOG),
        )


def test_the_model_reader_fails_loudly_when_the_model_reports_nothing() -> None:
    with pytest.raises(DocumentReadError):
        _ask(_Model(None), CPAP_ORDER.case.document)
    with pytest.raises(DocumentReadError):
        _ask(_Model({"values": "none"}), CPAP_ORDER.case.document)
    with pytest.raises(DocumentReadError):
        _ask(_Model({"values": []}), None)

"""The second reading from pictures of the pages: what it sends the model, and that every
value it gives is still checked against the words on the page."""

from __future__ import annotations

import json
from collections.abc import Generator, Sequence
from dataclasses import asdict

import pytest

from connect.ai.evaluations.intake_golden import CPAP_ORDER
from connect.integrations.ports import (
    DocumentReadError,
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    ProposedValue,
)
from connect.modules.intake.application.reader import questions, read_text
from connect.modules.intake.domain.fields import CATALOG
from connect.modules.intake.infrastructure.model_reader import (
    PAGE_WIDTH,
    PAGES_PER_REQUEST,
    PageImageReader,
)
from connect.modules.intake.tests.test_reading import Scripted


class Pictures:
    """Stands in for the page renderer: a 'picture' names its page."""

    def __init__(self, count: int) -> None:
        self._count = count
        self.widths: list[int] = []

    def count(self, data: bytes, content_type: str) -> int:
        return self._count

    def render(self, data: bytes, content_type: str, page: int, *, width: int) -> bytes:
        self.widths.append(width)
        return f"png of page {page}".encode()


class _Conversation:
    def __init__(self, text: str) -> None:
        self._text = text

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield LlmTextDelta(self._text)
        yield LlmTurnEnd("end")

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        raise AssertionError("the reader takes one turn")


class Looking:
    """A model that 'sees' the values it is told to, and records what it was sent."""

    def __init__(self, values: Sequence[ProposedValue]) -> None:
        self._values = values
        self.sent: list[LlmMessage] = []
        self.tools: list[Sequence[LlmToolSpec]] = []

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> _Conversation:
        self.sent.extend(messages)
        self.tools.append(tools)
        return _Conversation(json.dumps({"values": [asdict(value) for value in self._values]}))


def test_the_model_is_given_the_pictures_of_the_pages_and_not_the_words() -> None:
    model = Looking(CPAP_ORDER.answers)
    pictures = Pictures(count=len(CPAP_ORDER.case.document.pages))
    reader = PageImageReader(model, pictures)
    found = reader.propose(
        data=b"%PDF-synthetic",
        content_type="application/pdf",
        text=None,
        fields=questions(CATALOG),
    )
    assert found == list(CPAP_ORDER.answers)
    [message] = model.sent
    assert message.images == tuple(
        f"png of page {page.number}".encode() for page in CPAP_ORDER.case.document.pages
    )
    # No line of the page text is in the request: only the field list.
    assert all(line.text not in message.content for line in CPAP_ORDER.case.document.pages[0].lines)
    assert set(pictures.widths) == {PAGE_WIDTH}
    assert model.tools == [[]]


def test_a_value_the_model_sees_but_that_is_not_in_the_words_is_rejected() -> None:
    seen = [
        *(answer for answer in CPAP_ORDER.answers if answer.name != "member_id"),
        ProposedValue("member_id", "QQQ999", 1, "Member ID: QQQ999"),
    ]
    model = Looking(seen)
    reading = read_text(
        CPAP_ORDER.case.document,
        data=b"%PDF-synthetic",
        content_type="application/pdf",
        first=Scripted(CPAP_ORDER.answers),
        second=PageImageReader(model, Pictures(len(CPAP_ORDER.case.document.pages))),
        second_reads_words=False,
    )
    assert "quote_not_on_page" in [rejected.reason for rejected in reading.rejected]
    # Only the first reading found the member ID, and it is critical: a person decides.
    assert reading.field("member_id").status == "needs_person"
    # Values both readings found, and that are on the page, are kept.
    assert reading.field("patient_dob").status == "accepted"


def test_only_the_pages_of_the_document_being_read_are_sent() -> None:
    model = Looking([])
    pictures = Pictures(count=6)
    PageImageReader(model, pictures).propose(
        data=b"x",
        content_type="application/pdf",
        text=None,
        fields=questions(CATALOG),
        pages=[2, 3, 9],
    )
    [message] = model.sent
    assert message.images == (b"png of page 2", b"png of page 3")
    assert "pages 2, 3 of the document" in message.content


def test_a_long_document_is_read_in_batches_and_each_value_stays_on_its_own_batch() -> None:
    # The model claims a value on page 1 in every batch; only the first batch sent page 1.
    model = Looking([ProposedValue("patient_phone", "5550100142", 1, "Phone 555-010-0142")])
    pictures = Pictures(count=PAGES_PER_REQUEST * 2 + 3)
    found = PageImageReader(model, pictures).propose(
        data=b"x", content_type="application/pdf", text=None, fields=questions(CATALOG)
    )
    assert [len(message.images) for message in model.sent] == [
        PAGES_PER_REQUEST,
        PAGES_PER_REQUEST,
        3,
    ]
    assert len(found) == 1


def test_an_answer_that_is_not_json_is_a_reading_failure() -> None:
    class Rambling(Looking):
        def start(
            self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
        ) -> _Conversation:
            return _Conversation("I could not find anything.")

    with pytest.raises(DocumentReadError):
        PageImageReader(Rambling([]), Pictures(1)).propose(
            data=b"x", content_type="application/pdf", text=None, fields=questions(CATALOG)
        )

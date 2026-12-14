"""Reading a maker's compliance report through the document reading ports: the model only
proposes, and a day is kept as a proposal only when its date and use are in the quoted
words and the quote is on that page. Without the model, the plain reading of the lines.
All values are invented."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import pytest

from connect.composition.compliance.reading import ModelReportReader, WordsReportReader
from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    PageBox,
    PageContent,
    PageLine,
    ProposedValue,
)
from connect.modules.compliance.application.ports import ReportReadError

LINES = ["Compliance report", "2026-09-02   5:42", "2026-09-03   0:30", "2026-09-04   6:00"]


def _text(lines: Sequence[str]) -> DocumentText:
    box = PageBox(0, 0, 1, 1)
    return DocumentText(pages=(PageContent(1, tuple(PageLine(t, box) for t in lines)),))


class Words:
    def __init__(self, lines: Sequence[str] | None) -> None:
        self.lines = lines

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        if self.lines is None:
            raise DocumentReadError("unreadable")
        return _text(self.lines)


class Model:
    def __init__(self, values: Sequence[ProposedValue]) -> None:
        self.values = values

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        assert text is not None and fields[0].many
        return self.values


def test_the_plain_reading_takes_each_line_with_a_day_and_a_use() -> None:
    found = WordsReportReader(Words(LINES)).read(data=b"x", content_type="text/plain")
    assert [(p.day, p.minutes) for p in found] == [
        (date(2026, 9, 2), 342),
        (date(2026, 9, 3), 30),
        (date(2026, 9, 4), 360),
    ]
    with pytest.raises(ReportReadError):
        WordsReportReader(Words(None)).read(data=b"x", content_type="application/pdf")


def test_the_model_proposes_and_the_page_decides() -> None:
    values = [
        ProposedValue("usage_day", "2026-09-02 5:42", 1, "2026-09-02   5:42"),
        # The value does not match its own quote: left out.
        ProposedValue("usage_day", "2026-09-03 3:30", 1, "2026-09-03   0:30"),
        # The quote is not on the page: left out.
        ProposedValue("usage_day", "2026-09-05 8:00", 1, "2026-09-05 8:00"),
        ProposedValue("usage_day", "2026-09-04 6:00", 2, "2026-09-04   6:00"),
    ]
    found = ModelReportReader(Words(LINES), Model(values)).read(
        data=b"x", content_type="application/pdf"
    )
    assert [(p.day, p.minutes, p.page) for p in found] == [(date(2026, 9, 2), 342, 1)]


def test_with_nothing_proven_the_plain_reading_is_used() -> None:
    found = ModelReportReader(Words(LINES), Model([])).read(
        data=b"x", content_type="application/pdf"
    )
    assert len(found) == 3

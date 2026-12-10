"""Reading a maker's compliance report (uploaded or faxed) through the document reading
ports Intake uses: `DocumentReader` for the words on the pages, and a `FieldReader` (the
model in our own Azure subscription) for each day's use.

The model only proposes: a day is kept as a proposal when its date and its use are written
in the quoted words, and the quote is found on that page. A person then accepts, changes
or rejects the days in compliance. Without the model, the plain reading takes each line
that names one day and one use (`compliance.domain.work.proposed_from_lines`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from connect.integrations.ports import (
    DocumentReader,
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    FieldReader,
    LlmError,
    OutsideSystemError,
)
from connect.modules.compliance.application.ports import ReportReadError
from connect.modules.compliance.domain.work import (
    ProposedDay,
    day_in,
    minutes_in,
    proposed_from_lines,
)

USAGE_DAY = FieldQuestion(
    name="usage_day",
    description=(
        "One day of the compliance report's usage table or chart: the date and the hours of"
        " use that day, written as 'YYYY-MM-DD H:MM'. Quote the words that show both."
    ),
    many=True,
)


def _squash(text: str) -> str:
    return " ".join(text.split()).lower()


def _pages(text: DocumentText) -> list[tuple[int, list[str]]]:
    return [(page.number, [line.text for line in page.lines]) for page in text.pages]


def _words(reader: DocumentReader, data: bytes, content_type: str) -> DocumentText:
    try:
        return reader.read(data=data, content_type=content_type)
    except (DocumentReadError, OutsideSystemError) as error:
        raise ReportReadError(str(error) or "the report's words could not be read") from error


class WordsReportReader:
    """The plain reading: each line of the words that names one day and one use."""

    def __init__(self, words: DocumentReader) -> None:
        self._words = words

    def read(self, *, data: bytes, content_type: str) -> Sequence[ProposedDay]:
        return proposed_from_lines(_pages(_words(self._words, data, content_type)))


class ModelReportReader:
    """The model reads each day's use from the words; code keeps only what the page shows.
    A day the model and the page do not agree on is left for the person."""

    def __init__(self, words: DocumentReader, fields: FieldReader) -> None:
        self._words = words
        self._fields = fields

    def read(self, *, data: bytes, content_type: str) -> Sequence[ProposedDay]:
        text = _words(self._words, data, content_type)
        try:
            values = self._fields.propose(
                data=data, content_type=content_type, text=text, fields=(USAGE_DAY,)
            )
        except (DocumentReadError, LlmError, OutsideSystemError) as error:
            raise ReportReadError(str(error) or "the model could not read the report") from error
        pages = {
            page.number: _squash(" ".join(line.text for line in page.lines)) for page in text.pages
        }
        found: dict[date, ProposedDay] = {}
        for value in values:
            if value.name != USAGE_DAY.name or _squash(value.quote) not in pages.get(
                value.page, "\0"
            ):
                continue
            day, minutes = day_in(value.value), minutes_in(value.value)
            if day is None or minutes is None:
                continue
            # The day and the use must also be in the quoted words themselves.
            if day_in(value.quote) != day or minutes_in(value.quote) != minutes:
                continue
            found.setdefault(day, ProposedDay(day, minutes, value.page, value.quote[:200]))
        if not found:
            # The model found nothing the pages prove: fall back to the plain reading.
            return proposed_from_lines(_pages(text))
        return tuple(sorted(found.values(), key=lambda p: p.day))

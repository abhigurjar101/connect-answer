"""Reading one incoming document: the words, two independent readings, then the checks."""

from __future__ import annotations

from collections.abc import Sequence

from connect.integrations.ports import (
    DocumentReader,
    DocumentText,
    FieldQuestion,
    FieldReader,
    ProposedValue,
)
from connect.modules.intake.domain.extraction import Box, Line, Page, Proposal, Reading, read
from connect.modules.intake.domain.fields import CATALOG, FieldSpec


def pages_of(text: DocumentText) -> tuple[Page, ...]:
    return tuple(
        Page(
            number=page.number,
            lines=tuple(
                Line(
                    text=line.text,
                    box=Box(line.box.left, line.box.top, line.box.right, line.box.bottom),
                    confidence=line.confidence,
                )
                for line in page.lines
            ),
        )
        for page in text.pages
    )


def method_of(reader: FieldReader) -> str:
    """The stable name of the method a reader uses: its `method`, or its class name. Two
    readers with the same method are one reading, however many times they run."""
    named = getattr(reader, "method", "")
    return named if isinstance(named, str) and named else type(reader).__name__


def same_method(first: FieldReader, second: FieldReader) -> bool:
    """Whether both readings come from the same method, so their agreement adds nothing."""
    return first is second or method_of(first) == method_of(second)


def questions(specs: Sequence[FieldSpec]) -> tuple[FieldQuestion, ...]:
    return tuple(
        FieldQuestion(name=spec.name, description=spec.description, many=spec.many)
        for spec in specs
    )


def _proposals(values: Sequence[ProposedValue]) -> tuple[Proposal, ...]:
    return tuple(
        Proposal(name=value.name, value=value.value, page=value.page, quote=value.quote)
        for value in values
    )


def read_document(
    *,
    data: bytes,
    content_type: str,
    words: DocumentReader,
    first: FieldReader,
    second: FieldReader,
    specs: Sequence[FieldSpec] = CATALOG,
    pages: Sequence[int] | None = None,
) -> Reading:
    """Read a document two ways and keep only what the pages prove.

    The first reader works from the words already read. The second gets the document alone,
    so a mistake in the words cannot carry into both readings.
    """
    text = words.read(data=data, content_type=content_type)
    return read_text(
        text,
        data=data,
        content_type=content_type,
        first=first,
        second=second,
        specs=specs,
        pages=pages,
    )


def read_text(
    text: DocumentText,
    *,
    data: bytes,
    content_type: str,
    first: FieldReader,
    second: FieldReader,
    specs: Sequence[FieldSpec] = CATALOG,
    pages: Sequence[int] | None = None,
    second_reads_words: bool = False,
) -> Reading:
    """The same, for a document whose words were already read.

    `second_reads_words` is for a second reader that works by fixed rules on the words,
    not by a model looking at the pages. When both readers use the same method (see
    `method_of`), a field they agree on is read once only: never above medium.
    """
    if pages is not None:
        wanted = set(pages)
        text = DocumentText(tuple(page for page in text.pages if page.number in wanted))
    asked = questions(specs)
    one = first.propose(data=data, content_type=content_type, text=text, fields=asked, pages=pages)
    two = second.propose(
        data=data,
        content_type=content_type,
        text=text if second_reads_words else None,
        fields=asked,
        pages=pages,
    )
    return read(
        pages_of(text),
        specs,
        _proposals(one),
        _proposals(two),
        same_method=same_method(first, second),
    )

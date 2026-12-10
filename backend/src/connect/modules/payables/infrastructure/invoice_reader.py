"""`InvoiceReader` on the platform's document reading.

The words come from the document reader and the values from the field reader (the model in
the organization's own Azure subscription, or fixed rules where there is none). A value is
kept only when its quote is on the page it names, when the words are known; otherwise it is
dropped. What is kept is a draft a person checks and changes before the bill is entered.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from connect.integrations.ports import (
    DocumentReader,
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    FieldReader,
    PageImages,
    ProposedValue,
)
from connect.modules.payables.domain.invoices import (
    READ_FIELDS,
    DraftLine,
    InvoiceDraft,
    cents_of,
    date_of,
)

_MANY = frozenset({"line"})
_LINE_HINT = (
    " Give each line as: description ; quantity ; line amount. Leave out a line with no amount."
)


def _plain(text: str) -> str:
    return " ".join(text.lower().split())


def _page_words(text: DocumentText | None, page: int) -> str | None:
    if text is None:
        return None
    found = next((p for p in text.pages if p.number == page), None)
    if found is None:
        return ""
    return _plain(" ".join(line.text for line in found.lines))


def _line(value: str) -> DraftLine | None:
    parts = [p.strip() for p in re.split(r"[;|]", value)]
    if len(parts) < 3:
        return None
    description = " ".join(parts[0].split())[:200]
    try:
        quantity = int(float(parts[1].replace(",", "")))
    except ValueError:
        return None
    amount = cents_of(parts[2])
    if quantity < 1 or amount is None:
        return None
    if amount % quantity:
        return DraftLine(description, 1, amount)
    return DraftLine(description, quantity, amount // quantity)


class PortInvoiceReader:
    def __init__(
        self,
        *,
        pages: PageImages,
        fields: FieldReader | None = None,
        words: DocumentReader | None = None,
    ) -> None:
        self._pages = pages
        self._fields = fields
        self._words = words

    def count(self, data: bytes, content_type: str) -> int:
        return self._pages.count(data, content_type)

    def read(self, *, data: bytes, content_type: str, pages: Sequence[int]) -> InvoiceDraft:
        text = self._words.read(data=data, content_type=content_type) if self._words else None
        questions = [
            FieldQuestion(
                name=name,
                description=description + (_LINE_HINT if name == "line" else ""),
                many=name in _MANY,
            )
            for name, description in READ_FIELDS
        ]
        if self._fields is None:
            raise DocumentReadError("reading invoices is not set up")
        proposed = self._fields.propose(
            data=data, content_type=content_type, text=text, fields=questions, pages=pages
        )
        kept = [p for p in proposed if self._on_page(p, text, pages)]
        return _draft(kept)

    @staticmethod
    def _on_page(value: ProposedValue, text: DocumentText | None, pages: Sequence[int]) -> bool:
        if value.page not in pages:
            return False
        words = _page_words(text, value.page)
        if words is None:
            return True
        quote = _plain(value.quote)
        return bool(quote) and quote in words


def _draft(values: Sequence[ProposedValue]) -> InvoiceDraft:
    first: dict[str, ProposedValue] = {}
    lines: list[DraftLine] = []
    for value in values:
        if value.name == "line":
            line = _line(value.value)
            if line is not None:
                lines.append(line)
        else:
            first.setdefault(value.name, value)
    number = first.get("invoice_number")
    when = first.get("bill_date")
    vendor = first.get("vendor_name")
    total = first.get("total")
    return InvoiceDraft(
        invoice_number=" ".join(number.value.split())[:60] if number else "",
        bill_date=date_of(when.value) if when else None,
        vendor_name=" ".join(vendor.value.split())[:200] if vendor else "",
        total=cents_of(total.value) if total else None,
        lines=tuple(lines[:200]),
        found=tuple((v.name, v.quote[:200], v.page) for v in values),
    )

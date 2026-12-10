"""`EobReader` on the platform's document reading.

The words come from the document reader and the values from the field reader (the model in
the organization's own Azure subscription, or fixed rules where there is none). A value is
kept only when its quote is on the page it names, when the words are known. What is kept is
a draft a person checks, changes and posts; nothing here posts.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime

from connect.integrations.ports import (
    DocumentReader,
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    FieldReader,
    PageImages,
    ProposedValue,
)
from connect.modules.billing.domain.extras import EobAdjustment, EobDraft, EobLine

READ_FIELDS: tuple[tuple[str, str], ...] = (
    ("payer_name", "The name of the insurance company that paid"),
    ("check_number", "The check number or EFT trace number of the payment"),
    ("paid_on", "The date of the payment or check"),
    ("total_paid", "The total amount paid by this EOB"),
    (
        "line",
        "One service line paid or denied. Give it as: claim number (the provider's patient"
        " account or claim number) ; procedure code ; service date ; billed amount ; paid"
        " amount ; adjustments as GROUP-REASON AMOUNT separated by commas (such as"
        " CO-45 20.00, PR-1 10.00)",
    ),
)
_ADJUSTMENT = re.compile(
    r"\b(CO|PR|OA|PI|CR)\s*-?\s*([A-Z0-9]{1,5})\s+\$?([0-9,]+(?:\.[0-9]{1,2})?)"
)


def cents_of(value: str) -> int | None:
    digits = value.replace("$", "").replace(",", "").strip()
    if not digits:
        return None
    try:
        amount = float(digits)
    except ValueError:
        return None
    return round(amount * 100) if amount >= 0 else None


def date_of(value: str) -> date | None:
    cleaned = value.strip()
    for shape in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%m-%d-%Y"):
        try:
            return datetime.strptime(cleaned, shape).date()
        except ValueError:
            continue
    return None


def line_of(value: str) -> EobLine | None:
    parts = [p.strip() for p in re.split(r"[;|]", value)]
    if len(parts) < 5:
        return None
    billed = cents_of(parts[3])
    paid = cents_of(parts[4])
    if billed is None or paid is None:
        return None
    adjustments = tuple(
        EobAdjustment(group, reason, cents_of(amount) or 0)
        for group, reason, amount in _ADJUSTMENT.findall(parts[5].upper() if len(parts) > 5 else "")
    )
    return EobLine(
        claim_number=" ".join(parts[0].split())[:40],
        code="".join(parts[1].split()).upper()[:10],
        service_from=date_of(parts[2]),
        billed_cents=billed,
        paid_cents=paid,
        adjustments=tuple(a for a in adjustments if a.amount_cents > 0),
    )


def _plain(value: str) -> str:
    return " ".join(value.lower().split())


def _page_words(text: DocumentText | None, page: int) -> str | None:
    if text is None:
        return None
    found = next((p for p in text.pages if p.number == page), None)
    if found is None:
        return ""
    return _plain(" ".join(line.text for line in found.lines))


def draft_of(values: Sequence[ProposedValue]) -> EobDraft:
    first: dict[str, ProposedValue] = {}
    lines: list[EobLine] = []
    for value in values:
        if value.name == "line":
            line = line_of(value.value)
            if line is not None:
                lines.append(line)
        else:
            first.setdefault(value.name, value)
    payer = first.get("payer_name")
    check = first.get("check_number")
    when = first.get("paid_on")
    total = first.get("total_paid")
    return EobDraft(
        payer_name=" ".join(payer.value.split())[:200] if payer else "",
        reference=" ".join(check.value.split())[:60] if check else "",
        paid_on=date_of(when.value) if when else None,
        total_cents=cents_of(total.value) if total else None,
        lines=tuple(lines[:200]),
        found=tuple((v.name, v.quote[:200], v.page) for v in values),
    )


class PortEobReader:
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

    def read(self, *, data: bytes, content_type: str) -> EobDraft:
        if self._fields is None:
            raise DocumentReadError("reading EOBs is not set up")
        text = self._words.read(data=data, content_type=content_type) if self._words else None
        pages = list(range(1, self._pages.count(data, content_type) + 1))
        questions = [
            FieldQuestion(name=name, description=description, many=name == "line")
            for name, description in READ_FIELDS
        ]
        proposed = self._fields.propose(
            data=data, content_type=content_type, text=text, fields=questions, pages=pages
        )
        return draft_of([p for p in proposed if self._on_page(p, text, pages)])

    @staticmethod
    def _on_page(value: ProposedValue, text: DocumentText | None, pages: Sequence[int]) -> bool:
        if value.page not in pages:
            return False
        words = _page_words(text, value.page)
        if words is None:
            return True
        quote = _plain(value.quote)
        return bool(quote) and quote in words

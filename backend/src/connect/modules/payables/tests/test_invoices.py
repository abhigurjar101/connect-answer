"""Invoice files' own rules, with no database: page states, the values a person types, and
reading through the platform's ports, where a value whose quote is not on its page is
dropped. All names and numbers are invented."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

import pytest

from connect.integrations.ports import (
    DocumentText,
    FieldQuestion,
    PageBox,
    PageContent,
    PageLine,
    ProposedValue,
)
from connect.modules.payables.domain.invoices import (
    InvoicePage,
    cents_of,
    clean_file,
    clean_pages,
    clean_reason,
    clean_required,
    date_of,
    file_status,
)
from connect.modules.payables.domain.records import check_bill_move
from connect.modules.payables.infrastructure.invoice_reader import PortInvoiceReader
from connect.platform.common.errors import ConflictError, ValidationError

FILE = UUID(int=1)


def test_page_states_make_the_file_status() -> None:
    def pages(*states: str) -> list[InvoicePage]:
        return [InvoicePage(FILE, n, s) for n, s in enumerate(states, 1)]  # type: ignore[arg-type]

    assert file_status(pages("waiting", "waiting")) == "received"
    assert file_status(pages("rejected", "waiting")) == "in_review"
    assert file_status(pages("rejected", "billed")) == "done"
    assert file_status(pages("rejected", "rejected")) == "rejected"


def test_what_a_person_types() -> None:
    assert clean_pages([3, 1, 3], 3) == (1, 3)
    with pytest.raises(ValidationError):
        clean_pages([4], 3)
    with pytest.raises(ValidationError):
        clean_pages([], 3)
    with pytest.raises(ValidationError):
        clean_file("a.exe", "application/x-msdownload", b"x")
    with pytest.raises(ValidationError):
        clean_reason("because")
    with pytest.raises(ValidationError):
        clean_required(["po", "mood"])
    assert clean_required(["po", ""]) == frozenset({"po"})
    assert cents_of("$1,234.50") == 123450 and cents_of("abc") is None
    assert date_of("11/02/2026") == date(2026, 11, 2) and date_of("soon") is None


def test_closing_a_bill_needs_a_reason_and_is_the_end() -> None:
    with pytest.raises(ValidationError, match="say why"):
        check_bill_move("entered", "closed", "")
    assert check_bill_move("matched", "closed", "nothing owed") == "nothing owed"
    with pytest.raises(ConflictError):
        check_bill_move("approved", "closed", "late")
    with pytest.raises(ConflictError):
        check_bill_move("closed", "matched", "")


class _Pages:
    def count(self, data: bytes, content_type: str) -> int:
        return 2

    def render(self, data: bytes, content_type: str, page: int, *, width: int) -> bytes:
        return b""


class _Words:
    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        box = PageBox(0, 0, 1, 1)
        return DocumentText(
            pages=(
                PageContent(1, (PageLine("Cover sheet", box),)),
                PageContent(
                    2,
                    (
                        PageLine("Invoice INV-77 dated 11/02/2026", box),
                        PageLine("Oxygen tubing 4 $20.00", box),
                        PageLine("Total due $20.00", box),
                    ),
                ),
            )
        )


class _Fields:
    def __init__(self) -> None:
        self.asked: list[FieldQuestion] = []

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        self.asked = list(fields)
        return [
            ProposedValue("invoice_number", "INV-77", 2, "Invoice INV-77"),
            ProposedValue("bill_date", "11/02/2026", 2, "dated 11/02/2026"),
            ProposedValue("total", "$20.00", 2, "Total due $20.00"),
            ProposedValue("line", "Oxygen tubing ; 4 ; $20.00", 2, "Oxygen tubing 4 $20.00"),
            ProposedValue("vendor_name", "Made Up Co", 2, "Made Up Co"),
            ProposedValue("total", "$99.00", 1, "Cover sheet"),
        ]


def test_reading_keeps_only_values_found_on_the_chosen_pages() -> None:
    fields = _Fields()
    reader = PortInvoiceReader(pages=_Pages(), fields=fields, words=_Words())
    assert reader.count(b"x", "application/pdf") == 2
    draft = reader.read(data=b"x", content_type="application/pdf", pages=[2])
    assert draft.invoice_number == "INV-77"
    assert draft.bill_date == date(2026, 11, 2)
    assert draft.total == 2000
    assert draft.vendor_name == ""
    assert [(x.description, x.quantity, x.unit_cost) for x in draft.lines] == [
        ("Oxygen tubing", 4, 500)
    ]
    assert any(q.many for q in fields.asked if q.name == "line")


def test_reading_without_a_field_reader_is_refused() -> None:
    reader = PortInvoiceReader(pages=_Pages())
    with pytest.raises(Exception, match="not set up"):
        reader.read(data=b"x", content_type="application/pdf", pages=[1])

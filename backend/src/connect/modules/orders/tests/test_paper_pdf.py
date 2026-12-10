"""The printed pages: a template with its cover page, and a long question set over several
pages. Made-up names only."""

from __future__ import annotations

import io
from datetime import date

import pytest
from pypdf import PdfReader

from connect.modules.orders.application.type_ports import PrintedQuestion, PrintHeader
from connect.modules.orders.infrastructure.paper_pdf import PillowPaperPrinter, _pdf  # pyright: ignore[reportPrivateUsage]
from connect.platform.common.errors import ValidationError

HEADER = PrintHeader(
    organization="Sample Medical Supply",
    order_number="ORD-000123",
    contact_name="Pat Example",
    contact_birth_date="1970-01-01",
    printed_on=date(2026, 12, 3),
)


def _template() -> bytes:
    from PIL import Image

    return _pdf([Image.new("L", (100, 100), 255), Image.new("L", (100, 100), 255)])


def test_a_template_is_printed_after_a_cover_page() -> None:
    printed = PillowPaperPrinter().with_cover(HEADER, "Setup sheet", _template())
    assert len(PdfReader(io.BytesIO(printed)).pages) == 3
    with pytest.raises(ValidationError):
        PillowPaperPrinter().with_cover(HEADER, "Setup sheet", b"%PDF-broken")


def test_a_long_question_set_runs_over_pages() -> None:
    answers = [
        PrintedQuestion(
            f"Section {n // 10}", f"Question {n} in plain words", "yes" if n % 2 else ""
        )
        for n in range(80)
    ]
    printed = PillowPaperPrinter().questions(
        HEADER, "Oxygen certificate", [("Items", "E1390 x 1")], answers
    )
    assert len(PdfReader(io.BytesIO(printed)).pages) >= 2

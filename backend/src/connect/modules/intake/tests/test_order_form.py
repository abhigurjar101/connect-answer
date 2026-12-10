"""The order status form: its barcode, its content, its reference and the PDF."""

from __future__ import annotations

import io

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pytest

from connect.modules.intake.domain.barcode import (
    PATTERNS,
    START_B,
    STOP,
    WIDTHS,
    code128,
    code128_values,
    decode128,
    modules,
)
from connect.modules.intake.domain.forms import (
    clean_reference,
    find_references,
    new_reference,
    order_status_form,
)
from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter, barcode_image
from connect.platform.common.errors import ValidationError

# ---- the bars ---------------------------------------------------------------------------


def test_the_start_stop_and_letter_patterns_are_the_published_ones() -> None:
    assert modules("211214") == "11010010000"
    assert PATTERNS[START_B] == "11010010000"
    assert PATTERNS[STOP] == "1100011101011"
    assert PATTERNS[33] == "10100011000"  # "A"
    assert PATTERNS[0] == "11011001100"  # space


def test_every_symbol_is_eleven_modules_three_bars_and_unique() -> None:
    assert len(WIDTHS) == 107
    for value, pattern in enumerate(PATTERNS[:STOP]):
        assert len(pattern) == 11, value
        assert pattern.startswith("1") and pattern.endswith("0")
    assert len(PATTERNS[STOP]) == 13
    assert len(set(PATTERNS)) == len(PATTERNS)


def test_the_check_value_is_the_weighted_sum_modulo_103() -> None:
    # "Wikipedia" in set B: (104 + 55 + 2*73 + 3*75 + 4*73 + 5*80 + 6*69 + 7*68 + 8*73
    # + 9*65) mod 103 = 88.
    values = code128_values("Wikipedia")
    assert values[0] == START_B and values[-1] == STOP
    assert values[-2] == 88


def test_a_code_reads_back_to_its_text_and_a_bad_one_is_refused() -> None:
    reference = "OS-7K3M-9QX2"
    pattern = code128(reference)
    assert pattern.startswith("0" * 10) and pattern.endswith("0" * 10)
    assert decode128(pattern) == reference
    broken = pattern.replace(PATTERNS[code128_values(reference)[3]], PATTERNS[1], 1)
    with pytest.raises(ValidationError):
        decode128(broken)
    with pytest.raises(ValidationError):
        code128("café")


def test_the_drawn_barcode_reads_back_from_its_pixels() -> None:
    reference = "OS-ABCD-1234"
    image = barcode_image(reference, module=3, height=40)
    row = [image.getpixel((x, 20)) for x in range(image.width)]
    bits = "".join("1" if pixel == 0 else "0" for pixel in row[::3])
    assert decode128(bits) == reference


# ---- the reference ------------------------------------------------------------------------


def test_a_reference_is_random_and_not_built_from_the_order() -> None:
    first = new_reference(bytes([0, 0, 0, 0, 1]))
    assert first == "OS-0000-0001"
    other = new_reference(bytes([255, 255, 255, 255, 255]))
    assert other == "OS-ZZZZ-ZZZZ"
    assert all(letter not in other[3:] for letter in "ILOU")
    with pytest.raises(ValueError):
        new_reference(b"1234")


def test_a_reference_is_found_on_a_poor_fax() -> None:
    assert clean_reference("ref os 7k3m 9qx2") == "OS-7K3M-9QX2"
    # A zero read as the letter O, a one read as I or L.
    assert clean_reference("0S-7K3M-9QXO") == "OS-7K3M-9QX0"
    assert clean_reference("OS-1LI1-0000") == "OS-1111-0000"
    assert clean_reference("POS-7K3M-9QX2") == ""
    assert clean_reference("nothing here") == ""


def test_the_barcode_comes_before_the_printed_words() -> None:
    found = find_references(
        ["OS-AAAA-BBBB"],
        ["Reference OS-CCCC-DDDD", "and again OS-AAAA-BBBB"],
    )
    assert found == ("OS-AAAA-BBBB", "OS-CCCC-DDDD")
    assert find_references([], ["Patient: T.S."]) == ()


# ---- what is on the form ------------------------------------------------------------------


def _form(**more: object):  # type: ignore[no-untyped-def]
    values: dict[str, object] = {
        "client_name": "Sample Medical Supply",
        "client_phone": "5550100100",
        "client_fax": "5550100101",
        "doctor_name": "Pat Exampleson",
        "doctor_fax": "5550100199",
        "reference": "OS-7K3M-9QX2",
        "date": "Nov 24, 2026",
        "patient_initials": "T.S.",
        "patient_dob": "1957-03-04",
        "order_number": "ORD-000001",
        "missing": ("The sleep study", "Length of need"),
        "length_of_need_labels": ("Length of need",),
        "on_file": (("HCPCS", "E0601"), ("Diagnosis", "")),
    }
    values.update(more)
    return order_status_form(**values)  # type: ignore[arg-type]


def test_the_form_lists_what_is_missing_with_a_blank_for_the_length_of_need() -> None:
    form = _form()
    assert [item.text for item in form.items] == ["The sleep study", "Length of need"]
    assert form.items[0].blank == ""
    assert "months" in form.items[1].blank
    assert form.reference == "OS-7K3M-9QX2"
    assert "Fax 5550100101" in form.client_lines
    assert "fax it back to 5550100101" in form.return_text
    assert form.on_file == (("HCPCS", "E0601"),)
    assert form.notice == ""


def test_the_form_names_the_patient_as_the_doctor_request_does() -> None:
    form = _form()
    text = " ".join((*form.about_lines, *form.to_lines, form.intro, form.return_text))
    assert "Patient: T.S., born 1957-03-04" in form.about_lines
    for detail in ("Testa", "Sampleton", "G47", "CPAP"):
        assert detail not in text


def test_reminders_say_so_and_the_last_one_says_it_is_the_last() -> None:
    assert _form(reminder=1).notice.startswith("Reminder 1")
    assert _form(reminder=2, final=True).notice.startswith("FINAL REMINDER")


def test_a_form_needs_a_reference_and_something_to_ask() -> None:
    with pytest.raises(ValidationError):
        _form(reference="")
    with pytest.raises(ValidationError):
        _form(missing=())


def test_the_form_prints_as_a_one_page_pdf_with_its_barcode() -> None:
    form = _form(final=True)
    data = PillowFormPrinter().pdf(form)
    assert data.startswith(b"%PDF")
    document = pdfium.PdfDocument(io.BytesIO(data))
    assert len(document) == 1
    page = PillowFormPrinter().page(form)
    assert page.size == (1700, 2200)
    # The barcode sits at the foot of the page, right-aligned, and reads back.
    pattern = code128(form.reference)
    width = len(pattern) * 3
    top = 2200 - 130 - 130 - 50
    row = [page.getpixel((x, top + 60)) for x in range(1700 - 130 - width, 1700 - 130)]
    bits = "".join("1" if pixel == 0 else "0" for pixel in row[::3])
    assert decode128(bits) == form.reference

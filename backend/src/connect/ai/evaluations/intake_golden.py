"""Synthetic incoming orders with known answers.

Every person, number and address here is invented. No real fax was used to write them.
Each case gives the lines of each page and, for every value, the words it sits in.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from connect.ai.evaluations.intake_reading import GoldenCase
from connect.integrations.ports import (
    DocumentText,
    PageBox,
    PageContent,
    PageLine,
    ProposedValue,
)


@dataclass(frozen=True, slots=True)
class Answered:
    """A golden case with, for each value, where a correct reader would point."""

    case: GoldenCase
    answers: tuple[ProposedValue, ...]


def _document(*pages: tuple[str, ...]) -> DocumentText:
    built: list[PageContent] = []
    for number, lines in enumerate(pages, start=1):
        step = 1 / (len(lines) + 1)
        built.append(
            PageContent(
                number=number,
                lines=tuple(
                    PageLine(text, PageBox(0.1, step * row, 0.9, step * row + step * 0.8))
                    for row, text in enumerate(lines, start=1)
                ),
            )
        )
    return DocumentText(tuple(built))


def _case(
    name: str, pages: tuple[tuple[str, ...], ...], *answers: tuple[str, str, int, str]
) -> Answered:
    expected: dict[str, tuple[str, ...]] = {}
    for field, value, _page, _quote in answers:
        expected[field] = (*expected.get(field, ()), value)
    return Answered(
        GoldenCase(name=name, document=_document(*pages), expected=expected),
        tuple(ProposedValue(field, value, page, quote) for field, value, page, quote in answers),
    )


CPAP_ORDER = _case(
    "cpap-order",
    (
        (
            "SAMPLE SLEEP CLINIC - DME ORDER",
            "Patient: Testa Sampleton",
            "DOB: 03/04/1957   Phone: (555) 010-0142",
            "Address: 12 Example Street, Faketown, TX 75001",
            "Insurance: Sample Health Plan",
            "Member ID: ZZT-000-1234   Group: GRP0099",
            "Order date: 11/02/2026",
            "Item: CPAP device E0601, heated humidifier E0562",
            "Diagnosis: G47.33 obstructive sleep apnea",
            "Ordering physician: Dr. Pat Exampleson, NPI 1999999984",
            "Signed electronically 11/02/2026",
        ),
    ),
    ("patient_first_name", "Testa", 1, "Patient: Testa Sampleton"),
    ("patient_last_name", "Sampleton", 1, "Patient: Testa Sampleton"),
    ("patient_dob", "1957-03-04", 1, "DOB: 03/04/1957"),
    ("patient_phone", "5550100142", 1, "Phone: (555) 010-0142"),
    ("patient_address", "12 Example Street", 1, "Address: 12 Example Street, Faketown, TX 75001"),
    ("patient_city", "Faketown", 1, "Address: 12 Example Street, Faketown, TX 75001"),
    ("patient_state", "TX", 1, "Faketown, TX 75001"),
    ("patient_zip", "75001", 1, "Faketown, TX 75001"),
    ("payer_name", "Sample Health Plan", 1, "Insurance: Sample Health Plan"),
    ("member_id", "ZZT0001234", 1, "Member ID: ZZT-000-1234"),
    ("group_number", "GRP0099", 1, "Group: GRP0099"),
    ("physician_name", "Pat Exampleson", 1, "Ordering physician: Dr. Pat Exampleson"),
    ("physician_npi", "1999999984", 1, "NPI 1999999984"),
    ("signed_date", "2026-11-02", 1, "Signed electronically 11/02/2026"),
    ("order_date", "2026-11-02", 1, "Order date: 11/02/2026"),
    ("hcpcs_codes", "E0601", 1, "CPAP device E0601"),
    ("hcpcs_codes", "E0562", 1, "heated humidifier E0562"),
    ("icd10_codes", "G4733", 1, "Diagnosis: G47.33 obstructive sleep apnea"),
)

OXYGEN_ORDER = _case(
    "oxygen-order-name-reversed",
    (
        (
            "EXAMPLE PULMONARY ASSOCIATES",
            "Name (Last, First): Mockwell, Jordan",
            "Date of birth: March 9, 1948",
            "Payer: Demo Medicare Advantage    ID# QX9 0000 777",
            "Rx: Home oxygen concentrator E1390, portable E0431",
            "Dx: J44.9 COPD; J96.11 chronic respiratory failure with hypoxia",
            "Prescriber Alex Placeholder MD   NPI: 1888888886",
            "Date signed: Nov 5, 2026",
        ),
    ),
    ("patient_first_name", "Jordan", 1, "Name (Last, First): Mockwell, Jordan"),
    ("patient_last_name", "Mockwell", 1, "Name (Last, First): Mockwell, Jordan"),
    ("patient_dob", "1948-03-09", 1, "Date of birth: March 9, 1948"),
    ("payer_name", "Demo Medicare Advantage", 1, "Payer: Demo Medicare Advantage"),
    ("member_id", "QX90000777", 1, "ID# QX9 0000 777"),
    ("physician_name", "Alex Placeholder", 1, "Prescriber Alex Placeholder MD"),
    ("physician_npi", "1888888886", 1, "NPI: 1888888886"),
    ("signed_date", "2026-11-05", 1, "Date signed: Nov 5, 2026"),
    ("hcpcs_codes", "E1390", 1, "Home oxygen concentrator E1390"),
    ("hcpcs_codes", "E0431", 1, "portable E0431"),
    ("icd10_codes", "J449", 1, "Dx: J44.9 COPD"),
    ("icd10_codes", "J9611", 1, "J96.11 chronic respiratory failure with hypoxia"),
)

CHECKLIST_ORDER = _case(
    "checklist-only-some-selected",
    (
        (
            "DME ORDER FORM - check all that apply",
            "Patient name: Riley Fixture      DOB 07/21/1962",
            "Member number: TEST555000111",
            "[X] E0601 CPAP    [ ] E0470 BiPAP    [ ] E0471 BiPAP ST",
            "[X] A7030 Full face mask   [ ] A7034 Nasal mask",
            "ICD-10: G47.33",
            "Physician: Sam Dummy, DO  NPI 1777777778   Date: 10/30/2026",
        ),
    ),
    ("patient_first_name", "Riley", 1, "Patient name: Riley Fixture"),
    ("patient_last_name", "Fixture", 1, "Patient name: Riley Fixture"),
    ("patient_dob", "1962-07-21", 1, "DOB 07/21/1962"),
    ("member_id", "TEST555000111", 1, "Member number: TEST555000111"),
    ("hcpcs_codes", "E0601", 1, "[X] E0601 CPAP"),
    ("hcpcs_codes", "A7030", 1, "[X] A7030 Full face mask"),
    ("icd10_codes", "G4733", 1, "ICD-10: G47.33"),
    ("physician_name", "Sam Dummy", 1, "Physician: Sam Dummy, DO"),
    ("physician_npi", "1777777778", 1, "NPI 1777777778"),
    ("signed_date", "2026-10-30", 1, "Date: 10/30/2026"),
)

TWO_PAGE_ORDER = _case(
    "two-pages-demographics-then-order",
    (
        (
            "FACE SHEET",
            "Casey Specimen",
            "Born 1971-12-02",
            "Home: 400 Placeholder Ave, Mocksville, OH 44101",
            "Coverage: Fictional Mutual  Subscriber ID FM00012345",
        ),
        (
            "WHEELCHAIR ORDER",
            "Standard manual wheelchair K0001",
            "Diagnosis M17.11",
            "Order date 11/10/2026",
            "Ordered by Morgan Stand-In MD, NPI 1666666660, signed 11/10/2026",
        ),
    ),
    ("patient_first_name", "Casey", 1, "Casey Specimen"),
    ("patient_last_name", "Specimen", 1, "Casey Specimen"),
    ("patient_dob", "1971-12-02", 1, "Born 1971-12-02"),
    ("patient_address", "400 Placeholder Ave", 1, "Home: 400 Placeholder Ave"),
    ("patient_city", "Mocksville", 1, "Mocksville, OH 44101"),
    ("patient_state", "OH", 1, "Mocksville, OH 44101"),
    ("patient_zip", "44101", 1, "Mocksville, OH 44101"),
    ("payer_name", "Fictional Mutual", 1, "Coverage: Fictional Mutual"),
    ("member_id", "FM00012345", 1, "Subscriber ID FM00012345"),
    ("hcpcs_codes", "K0001", 2, "Standard manual wheelchair K0001"),
    ("icd10_codes", "M1711", 2, "Diagnosis M17.11"),
    ("order_date", "2026-11-10", 2, "Order date 11/10/2026"),
    ("physician_name", "Morgan Stand-In", 2, "Ordered by Morgan Stand-In MD"),
    ("physician_npi", "1666666660", 2, "NPI 1666666660"),
    ("signed_date", "2026-11-10", 2, "signed 11/10/2026"),
)

# The date of birth has a two-digit year. It must not be guessed: the right result is that
# no date of birth is accepted, so a person is asked.
TWO_DIGIT_YEAR = _case(
    "two-digit-year-of-birth",
    (
        (
            "REFERRAL",
            "Pt: Devon Tryout   DOB 5/6/49",
            "Policy: SAMPLE0042",
            "Nebulizer E0570, dx J45.909",
            "Dr. Lee Mockingham NPI 1555555552   signed 11/12/2026",
        ),
    ),
    ("patient_first_name", "Devon", 1, "Pt: Devon Tryout"),
    ("patient_last_name", "Tryout", 1, "Pt: Devon Tryout"),
    ("member_id", "SAMPLE0042", 1, "Policy: SAMPLE0042"),
    ("hcpcs_codes", "E0570", 1, "Nebulizer E0570"),
    ("icd10_codes", "J45909", 1, "dx J45.909"),
    ("physician_name", "Lee Mockingham", 1, "Dr. Lee Mockingham"),
    ("physician_npi", "1555555552", 1, "NPI 1555555552"),
    ("signed_date", "2026-11-12", 1, "signed 11/12/2026"),
)

GOLDEN: tuple[Answered, ...] = (
    CPAP_ORDER,
    OXYGEN_ORDER,
    CHECKLIST_ORDER,
    TWO_PAGE_ORDER,
    TWO_DIGIT_YEAR,
)


def from_stored(data: Mapping[str, Any]) -> GoldenCase:
    """A client's anonymised test case, as Intake's Quality tab keeps it and exports it
    (`modules/intake/domain/golden.py`): text only, with each line's place on the page."""
    pages: list[PageContent] = []
    for page in cast(list[dict[str, Any]], data.get("pages", [])):
        lines: list[PageLine] = []
        for line in cast(list[list[Any]], page.get("l", [])):
            text, left, top, right, bottom = line[:5]
            lines.append(
                PageLine(str(text), PageBox(float(left), float(top), float(right), float(bottom)))
            )
        pages.append(PageContent(number=int(page["n"]), lines=tuple(lines)))
    expected = {
        str(name): tuple(str(value) for value in cast(list[Any], values))
        for name, values in cast(dict[str, Any], data.get("expected", {})).items()
    }
    return GoldenCase(
        name=str(data.get("name", "client-case")),
        document=DocumentText(tuple(pages)),
        expected=expected,
    )

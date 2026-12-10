"""Claim forms on paper: the CMS-1500 (professional) and the UB-04 (institutional).

A claim is printed on the form its payer takes (a person sets it per payer; the CMS-1500
when nothing is set). Values sit on the form's character grid (10 characters an inch, 6
lines an inch), so the same page can be printed two ways:

- data only, onto the payer's pre-printed red form (the client's print offsets move the
  values when the printer lands them off the boxes);
- as a copy with the boxes drawn, for the client's records or a payer's portal.

Every print is kept: the PDF as a document of the claim, and a print history line with
who printed it, when, which form and why it was printed again.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.billing.domain.claims import Claim, ClaimLine
from connect.modules.billing.domain.sheets import ROW, PageBuilder, Sheet
from connect.platform.common.errors import ValidationError

ClaimForm = Literal["cms1500", "ub04"]
FORM_LABEL: dict[ClaimForm, str] = {"cms1500": "CMS-1500", "ub04": "UB-04"}
Program = Literal["medicare", "medicaid", "tricare", "champva", "group", "feca", "other"]
Relationship = Literal["self", "spouse", "child", "other"]

LINES_1500 = 6
LINES_UB04 = 22
RED = (0.72, 0.12, 0.12)
RENTAL_REVENUE = "0291"
PURCHASE_REVENUE = "0292"
_TYPE_OF_BILL_LENGTH = 4


def claim_form(value: object) -> ClaimForm:
    if value == "ub04":
        return "ub04"
    if value == "cms1500":
        return "cms1500"
    raise ValidationError("a claim is printed on the CMS-1500 or the UB-04")


FILING_CODES: dict[str, str] = {
    "MB": "Medicare part B",
    "MA": "Medicare part A",
    "MC": "Medicaid",
    "CI": "Commercial insurance",
    "BL": "Blue Cross Blue Shield",
    "HM": "HMO",
    "VA": "Veterans Affairs",
    "CH": "Tricare",
    "WC": "Workers' compensation",
    "AM": "Automobile medical",
    "OF": "Other federal program",
    "16": "HMO Medicare risk",
    "LM": "Liability medical",
    "DS": "Disability",
    "TV": "Title V",
    "FI": "Federal employees program",
    "ZZ": "Unknown",
}


def clean_filing_code(value: str) -> str:
    code = value.strip().upper()
    if code and code not in FILING_CODES:
        raise ValidationError(f"{code} is not a claim filing code")
    return code


def clean_edi_payer_id(value: str) -> str:
    text = value.strip().upper()
    if len(text) > 20 or any(not (ch.isalnum() or ch in "-_") for ch in text):
        raise ValidationError("the clearinghouse payer id is up to 20 letters and digits")
    return text


def clean_type_of_bill(value: str) -> str:
    text = value.strip()
    if text and (len(text) != _TYPE_OF_BILL_LENGTH or not text.isdigit()):
        raise ValidationError("the type of bill is four digits, such as 0331")
    return text


@dataclass(frozen=True, slots=True)
class PayerForm:
    """Which form a payer takes on paper, kept per organization and payer."""

    tenant_id: UUID
    payer_id: str
    form: ClaimForm
    updated_at: datetime
    type_of_bill: str = ""
    """UB-04 box 4, four digits."""
    updated_by: UUID | None = None
    edi_payer_id: str = ""
    """The payer's id at the client's clearinghouse, when it differs from the payer's own."""
    filing_code: str = ""
    """The claim filing indicator (SBR09) for this payer; empty: worked out from the payer."""


@dataclass(frozen=True, slots=True)
class Party:
    """A person or organization as a form shows it."""

    name: str = ""
    """LAST, FIRST MIDDLE for a person; the name as written for an organization."""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""
    birth_date: date | None = None
    sex: str = ""
    """M or F, or empty."""


@dataclass(frozen=True, slots=True)
class ClaimFormFacts:
    """What a form needs that the claim does not keep: asked of the modules around billing
    at the moment it is printed, never kept by billing."""

    patient: Party = field(default_factory=Party)
    insured: Party = field(default_factory=Party)
    payer: Party = field(default_factory=Party)
    billing: Party = field(default_factory=Party)
    member_id: str = ""
    group_number: str = ""
    plan_name: str = ""
    relationship: Relationship = "self"
    program: Program = "group"
    tax_id: str = ""
    place_of_service: str = "12"
    """Where the item was used: 12 is the patient's home."""


@dataclass(frozen=True, slots=True)
class ClaimPrint:
    id: UUID
    tenant_id: UUID
    claim_id: UUID
    form: ClaimForm
    number: int
    """1 for the first print of the claim, then 2, 3..."""
    printed_at: datetime
    data_only: bool
    pages: int
    printed_by: UUID | None = None
    document_id: UUID | None = None
    reason: str = ""


def _mdy(day: date | None, *, long_year: bool = False) -> str:
    if day is None:
        return ""
    return day.strftime("%m %d %Y" if long_year else "%m %d %y")


def _mdy_tight(day: date | None) -> str:
    return day.strftime("%m%d%y") if day is not None else ""


def form_money(cents: int) -> str:
    """Dollars and cents in the form's two boxes: "1234 56"."""
    whole, part = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{whole} {part:02d}"


def pointer_letters(pointers: Sequence[int]) -> str:
    return "".join(chr(ord("A") + p - 1) for p in pointers if 1 <= p <= 12)


def _chunks(lines: Sequence[ClaimLine], size: int) -> list[list[ClaimLine]]:
    if not lines:
        return [[]]
    return [list(lines[i : i + size]) for i in range(0, len(lines), size)]


# ---- CMS-1500 ----------------------------------------------------------------------------

_BOXES_1500: tuple[tuple[str, float, float, float, float], ...] = (
    # label, column, row, columns wide, rows high
    ("1. MEDICARE  MEDICAID  TRICARE  CHAMPVA  GROUP  FECA  OTHER", 1, 7, 48, 2),
    ("1a. INSURED'S I.D. NUMBER", 49, 7, 30, 2),
    ("2. PATIENT'S NAME", 1, 9, 29, 2),
    ("3. PATIENT'S BIRTH DATE / SEX", 30, 9, 19, 2),
    ("4. INSURED'S NAME", 49, 9, 30, 2),
    ("5. PATIENT'S ADDRESS", 1, 11, 29, 2),
    ("6. PATIENT RELATIONSHIP TO INSURED", 30, 11, 19, 2),
    ("7. INSURED'S ADDRESS", 49, 11, 30, 2),
    ("CITY / STATE", 1, 13, 29, 2),
    ("CITY / STATE", 49, 13, 30, 2),
    ("ZIP CODE / TELEPHONE", 1, 15, 29, 2),
    ("ZIP CODE / TELEPHONE", 49, 15, 30, 2),
    ("11. INSURED'S POLICY GROUP OR FECA NUMBER", 49, 17, 30, 2),
    ("11a. INSURED'S DATE OF BIRTH / SEX", 49, 19, 30, 2),
    ("11c. INSURANCE PLAN NAME OR PROGRAM NAME", 49, 23, 30, 2),
    ("12. PATIENT'S OR AUTHORIZED PERSON'S SIGNATURE", 1, 27, 48, 2),
    ("13. INSURED'S SIGNATURE", 49, 27, 30, 2),
    ("17. NAME OF REFERRING PROVIDER", 1, 31, 30, 2),
    ("17b. NPI", 31, 31, 18, 2),
    ("21. DIAGNOSIS OR NATURE OF ILLNESS OR INJURY", 1, 33, 48, 5),
    ("22. RESUBMISSION CODE / ORIGINAL REF. NO.", 49, 33, 30, 2),
    ("23. PRIOR AUTHORIZATION NUMBER", 49, 35, 30, 3),
    (
        "24. DATES OF SERVICE  POS  CPT/HCPCS  MODIFIER  POINTER  $ CHARGES  UNITS  NPI",
        1,
        38,
        78,
        14,
    ),
    ("25. FEDERAL TAX I.D. NUMBER", 1, 52, 22, 2),
    ("26. PATIENT'S ACCOUNT NO.", 22, 52, 14, 2),
    ("27. ACCEPT ASSIGNMENT?", 36, 52, 13, 2),
    ("28. TOTAL CHARGE", 49, 52, 11, 2),
    ("29. AMOUNT PAID", 60, 52, 10, 2),
    ("31. SIGNATURE OF PHYSICIAN OR SUPPLIER", 1, 54, 21, 5),
    ("32. SERVICE FACILITY LOCATION INFORMATION", 22, 54, 27, 5),
    ("33. BILLING PROVIDER INFO & PH #", 49, 54, 30, 5),
)


def _draw_boxes(page: PageBuilder, boxes: Sequence[tuple[str, float, float, float, float]]) -> None:
    for label, column, row, wide, high in boxes:
        x = (column - 1) * 7.2 + 8.0
        y = (row - 1) * ROW + 8.0
        page.rect(x, y, wide * 7.2, high * ROW, color=RED)
        page.text(x + 2.0, y + 6.5, label, size=5.5, color=RED)


def _program_column(program: Program) -> int:
    return {
        "medicare": 1,
        "medicaid": 8,
        "tricare": 15,
        "champva": 24,
        "group": 31,
        "feca": 39,
        "other": 45,
    }[program]


def _relationship_column(relationship: Relationship) -> int:
    return {"self": 33, "spouse": 38, "child": 42, "other": 47}[relationship]


def _party_block(
    page: PageBuilder, party: Party, column: float, rows: tuple[int, int, int]
) -> None:
    page.at(column, rows[0], " ".join(x for x in (party.line1, party.line2) if x), limit=28)
    page.at(column, rows[1], party.city, limit=24)
    page.at(column + 28 if column < 40 else column + 24, rows[1], party.state, limit=2)
    page.at(column, rows[2], party.zip, limit=12)
    page.at(column + 14 if column < 40 else column + 16, rows[2], party.phone, limit=14)


def cms1500(
    claim: Claim,
    lines: Sequence[ClaimLine],
    facts: ClaimFormFacts,
    *,
    data_only: bool,
    printed_on: date,
    offset: tuple[float, float] = (0.0, 0.0),
) -> Sheet:
    """The claim on the CMS-1500 (02/12), six service lines a page; the total is on the
    last page, "CONTINUED" on the others."""
    chunks = _chunks(lines, LINES_1500)
    pages = []
    for index, chunk in enumerate(chunks, start=1):
        last = index == len(chunks)
        page = PageBuilder(dx=offset[0] if data_only else 0.0, dy=offset[1] if data_only else 0.0)
        if not data_only:
            page.text(8.0, 20.0, "HEALTH INSURANCE CLAIM FORM", size=11, bold=True, color=RED)
            page.text(8.0, 30.0, "Copy for records: not the payer's scannable red form.", size=6)
            _draw_boxes(page, _BOXES_1500)
        payer = facts.payer
        page.at(50, 2, payer.name, limit=30)
        page.at(50, 3, " ".join(x for x in (payer.line1, payer.line2) if x), limit=30)
        page.at(
            50,
            4,
            ", ".join(x for x in (payer.city, f"{payer.state} {payer.zip}".strip()) if x),
            limit=30,
        )
        page.at(_program_column(facts.program), 8, "X")
        page.at(50, 8, facts.member_id, limit=29)
        patient = facts.patient
        page.at(1, 10, patient.name, limit=28)
        page.at(31, 10, _mdy(patient.birth_date, long_year=True))
        if patient.sex in ("M", "F"):
            page.at(42 if patient.sex == "M" else 47, 10, "X")
        insured = facts.insured if facts.relationship != "self" else patient
        page.at(50, 10, insured.name, limit=29)
        page.at(_relationship_column(facts.relationship), 12, "X")
        _party_block(page, patient, 1, (12, 14, 16))
        _party_block(page, insured, 50, (12, 14, 16))
        page.at(50, 18, facts.group_number, limit=29)
        page.at(53, 20, _mdy(insured.birth_date, long_year=True))
        if insured.sex in ("M", "F"):
            page.at(68 if insured.sex == "M" else 75, 20, "X")
        page.at(50, 24, facts.plan_name, limit=29)
        page.at(6, 28, "SIGNATURE ON FILE")
        page.at(56, 28, "SIGNATURE ON FILE")
        if claim.prescriber_name:
            page.at(1, 32, "DK")
            page.at(4, 32, claim.prescriber_name.upper(), limit=26)
        page.at(33, 32, claim.prescriber_npi)
        page.at(38, 34, "0")
        if claim.frequency != "original":
            page.at(50, 34, "7" if claim.frequency == "corrected" else "8")
            page.at(62, 34, claim.payer_claim_number, limit=17)
        for number, code in enumerate(claim.diagnoses[:12]):
            row = 35 + number // 4
            page.at(3 + (number % 4) * 13, row, code.replace(".", ""), limit=8)
        auth = next((x.authorization_number for x in chunk if x.authorization_number), "")
        page.at(50, 36, auth, limit=29)
        for slot, line in enumerate(chunk):
            row = 41 + slot * 2
            page.at(1, row, _mdy(line.service_from))
            page.at(10, row, _mdy(line.service_to))
            page.at(19, row, facts.place_of_service)
            page.at(25, row, line.code)
            for m, modifier in enumerate(line.modifiers[:4]):
                page.at(32 + m * 3, row, modifier)
            page.at(45, row, pointer_letters(line.diagnosis_pointers), limit=4)
            page.at(50, row, form_money(line.amount_cents))
            page.at(59, row, line.units)
            page.at(68, row, claim.billing_npi)
        page.at(1, 53, facts.tax_id)
        page.at(19, 53, "X")
        page.at(23, 53, claim.number, limit=14)
        page.at(37, 53, "X")
        if last:
            page.at(52, 53, form_money(sum(x.amount_cents for x in lines)))
        else:
            page.at(52, 53, "CONTINUED")
        billing = facts.billing
        page.at(66, 54, billing.phone, limit=13)
        page.at(1, 56, "SIGNATURE ON FILE")
        page.at(1, 58, _mdy(printed_on))
        page.at(50, 55, (billing.name or claim.billing_name).upper(), limit=29)
        page.at(50, 56, " ".join(x for x in (billing.line1, billing.line2) if x), limit=29)
        page.at(
            50,
            57,
            ", ".join(x for x in (billing.city, f"{billing.state} {billing.zip}".strip()) if x),
            limit=29,
        )
        page.at(51, 58, claim.billing_npi)
        pages.append(page.page())
    return Sheet(f"CMS-1500 {claim.number}", tuple(pages))


# ---- UB-04 -------------------------------------------------------------------------------

_BOXES_UB04: tuple[tuple[str, float, float, float, float], ...] = (
    ("1. PROVIDER", 1, 1, 25, 4),
    ("3a. PAT. CNTL #", 53, 1, 25, 1),
    ("4. TYPE OF BILL", 74, 2, 5, 1),
    ("5. FED. TAX NO.", 50, 3, 11, 2),
    ("6. STATEMENT COVERS PERIOD", 61, 3, 16, 2),
    ("8. PATIENT NAME", 1, 5, 30, 2),
    ("9. PATIENT ADDRESS", 31, 5, 48, 2),
    ("10. BIRTHDATE / 11. SEX", 1, 7, 15, 2),
    (
        "42 REV. CD.  43 DESCRIPTION  44 HCPCS / RATE  45 SERV. DATE  46 UNITS  47 TOTAL CHARGES",
        1,
        22,
        78,
        24,
    ),
    ("50. PAYER NAME", 1, 50, 25, 2),
    ("56. NPI", 63, 50, 16, 2),
    ("58. INSURED'S NAME", 1, 56, 25, 2),
    ("60. INSURED'S UNIQUE ID", 29, 56, 22, 2),
    ("63. TREATMENT AUTHORIZATION CODES", 1, 60, 30, 2),
    ("66-67. DIAGNOSIS CODES", 1, 62, 78, 2),
    ("76. ATTENDING  NPI / NAME", 50, 64, 29, 3),
)


def revenue_code(line: ClaimLine) -> str:
    """Durable medical equipment: 0291 for a rental month, 0292 for a purchase."""
    return RENTAL_REVENUE if line.rental_month is not None else PURCHASE_REVENUE


def ub04(
    claim: Claim,
    lines: Sequence[ClaimLine],
    facts: ClaimFormFacts,
    *,
    type_of_bill: str,
    data_only: bool,
    printed_on: date,
    offset: tuple[float, float] = (0.0, 0.0),
) -> Sheet:
    """The claim on the UB-04 (CMS-1450), 22 service lines a page; "PAGE n OF m" on each,
    the total on the last."""
    chunks = _chunks(lines, LINES_UB04)
    days = [d for x in lines for d in (x.service_from, x.service_to)]
    begin, end = (min(days), max(days)) if days else (None, None)
    pages = []
    for index, chunk in enumerate(chunks, start=1):
        page = PageBuilder(dx=offset[0] if data_only else 0.0, dy=offset[1] if data_only else 0.0)
        if not data_only:
            _draw_boxes(page, _BOXES_UB04)
        billing = facts.billing
        page.at(2, 2, (billing.name or claim.billing_name).upper(), limit=24)
        page.at(2, 3, " ".join(x for x in (billing.line1, billing.line2) if x), limit=24)
        page.at(
            2,
            4,
            ", ".join(x for x in (billing.city, f"{billing.state} {billing.zip}".strip()) if x),
            limit=24,
        )
        page.at(2, 5, billing.phone, limit=24)
        page.at(55, 2, claim.number, limit=24)
        page.at(75, 3, type_of_bill)
        page.at(51, 5, facts.tax_id, limit=10)
        page.at(62, 5, _mdy_tight(begin))
        page.at(70, 5, _mdy_tight(end))
        patient = facts.patient
        page.at(2, 7, patient.name, limit=28)
        page.at(
            32,
            7,
            ", ".join(x for x in (patient.line1, patient.city, patient.state, patient.zip) if x),
            limit=46,
        )
        page.at(2, 9, patient.birth_date.strftime("%m%d%Y") if patient.birth_date else "")
        page.at(12, 9, patient.sex)
        for slot, line in enumerate(chunk):
            row = 24 + slot
            page.at(1, row, revenue_code(line))
            page.at(
                6, row, "DME RENTAL" if line.rental_month is not None else "DME PURCHASE", limit=24
            )
            page.at(31, row, "".join([line.code, *line.modifiers]), limit=14)
            page.at(46, row, _mdy_tight(line.service_from))
            page.at(53, row, line.units)
            page.at(63, row, form_money(line.amount_cents))
        page.at(15, 46, f"PAGE {index} OF {len(chunks)}")
        page.at(47, 46, _mdy_tight(printed_on))
        if index == len(chunks):
            page.at(63, 46, form_money(sum(x.amount_cents for x in lines)))
        page.at(2, 51, facts.payer.name.upper(), limit=24)
        page.at(64, 51, claim.billing_npi)
        insured = facts.insured if facts.relationship != "self" else patient
        page.at(2, 57, insured.name, limit=24)
        page.at(30, 57, facts.member_id, limit=20)
        auth = next((x.authorization_number for x in lines if x.authorization_number), "")
        page.at(2, 61, auth, limit=28)
        page.at(1, 63, "0")
        for number, code in enumerate(claim.diagnoses[:9]):
            page.at(3 + number * 8, 63, code.replace(".", ""), limit=7)
        page.at(55, 65, claim.prescriber_npi)
        page.at(51, 66, claim.prescriber_name.upper(), limit=28)
        pages.append(page.page())
    return Sheet(f"UB-04 {claim.number}", tuple(pages))

"""The fields intake reads from an incoming order, and how two spellings are compared."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

FieldKind = Literal["name", "date", "identifier", "code", "phone", "text", "months", "answer"]
"""`answer`: the yes or no answer to a rule's question. The quote is the words on the page
that prove the answer; they need not hold the word yes or no, but they must be on the page."""

ANSWER_YES = frozenset({"yes", "y", "true", "met", "shown", "documented"})
ANSWER_NO = frozenset({"no", "n", "false", "not met", "not shown", "not documented"})

LIFETIME_MONTHS = "99"
"""A length of need of 99 months means for life, as on the existing order screens."""


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    label: str
    kind: FieldKind
    description: str
    critical: bool = False
    """A critical field is accepted only when two independent readings agree on it."""
    many: bool = False
    """True when a document may hold several values, as with procedure codes."""


# The list follows what the existing Connect Answer reads from a fax today. The critical
# fields are the ones a wrong value would send to the wrong patient or the wrong claim.
CATALOG: tuple[FieldSpec, ...] = (
    FieldSpec(
        "patient_first_name", "Patient first name", "name", "The patient's first name.", True
    ),
    FieldSpec("patient_last_name", "Patient last name", "name", "The patient's last name.", True),
    FieldSpec("patient_dob", "Date of birth", "date", "The patient's date of birth.", True),
    FieldSpec("patient_phone", "Patient phone", "phone", "The patient's phone number."),
    FieldSpec("patient_address", "Street address", "text", "The patient's street address."),
    FieldSpec("patient_city", "City", "text", "The city of the patient's address."),
    FieldSpec("patient_state", "State", "code", "The two-letter state of the patient's address."),
    FieldSpec("patient_zip", "Zip code", "identifier", "The zip code of the patient's address."),
    FieldSpec("payer_name", "Insurance", "text", "The name of the insurance company or plan."),
    FieldSpec("member_id", "Member ID", "identifier", "The insurance member or policy ID.", True),
    FieldSpec("group_number", "Group number", "identifier", "The insurance group number."),
    FieldSpec("physician_name", "Ordering doctor", "name", "The ordering doctor's full name."),
    FieldSpec(
        "physician_fax", "Doctor fax", "phone", "The fax number of the ordering doctor's office."
    ),
    FieldSpec(
        "physician_phone",
        "Doctor phone",
        "phone",
        "The phone number of the ordering doctor's office.",
    ),
    FieldSpec("physician_npi", "Doctor NPI", "identifier", "The ordering doctor's NPI.", True),
    FieldSpec(
        "facility_name",
        "Facility",
        "text",
        "The name of the facility the order is for or comes from, when one is named.",
    ),
    FieldSpec("facility_npi", "Facility NPI", "identifier", "The facility's NPI, when given."),
    FieldSpec(
        "referring_name",
        "Referring provider",
        "name",
        "The full name of the provider who referred the patient, when the fax names one "
        "apart from the ordering doctor.",
    ),
    FieldSpec(
        "referring_npi",
        "Referring provider NPI",
        "identifier",
        "The referring provider's NPI, when given.",
    ),
    FieldSpec(
        "pcp_name",
        "Primary care doctor",
        "name",
        "The full name of the patient's primary care doctor (PCP), when the fax names one.",
    ),
    FieldSpec("pcp_npi", "Primary care NPI", "identifier", "The PCP's NPI, when given."),
    FieldSpec("signed_date", "Date signed", "date", "The date the doctor signed the order.", True),
    FieldSpec(
        "practitioner_signature",
        "Practitioner signature",
        "text",
        "The words at the ordering practitioner's signature on the order: the signed name, "
        "'/s/ name' or 'Electronically signed by name'. Leave it out when the signature line "
        "is blank.",
    ),
    FieldSpec("order_date", "Order date", "date", "The date of the order.", True),
    FieldSpec(
        "hcpcs_codes",
        "HCPCS codes",
        "code",
        "Each HCPCS code that is ordered. Leave out codes that are printed but not selected.",
        True,
        True,
    ),
    FieldSpec(
        "icd10_codes",
        "Diagnosis codes",
        "code",
        "Each ICD-10 diagnosis code given for the order.",
        True,
        True,
    ),
    FieldSpec(
        "length_of_need",
        "Length of need",
        "months",
        "How many months the doctor says the patient needs the item. 99 or lifetime means "
        "for life.",
    ),
)

BY_NAME: dict[str, FieldSpec] = {spec.name: spec for spec in CATALOG}

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}

_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?!\d)")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_WORD_DATE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")
_NOT_WORD = re.compile(r"[^a-z0-9 ]")
_SPACES = re.compile(r"\s+")


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def dates_in(text: str) -> tuple[str, ...]:
    """Every date written in `text`, as ISO dates.

    A two-digit year is not read: "03/04/57" could be 1957 or 2057, and a guess here would
    put the wrong date of birth on an order.
    """
    found: list[str] = []
    for match in _ISO_DATE.finditer(text):
        value = _iso(int(match[1]), int(match[2]), int(match[3]))
        if value:
            found.append(value)
    for match in _NUMERIC_DATE.finditer(text):
        value = _iso(int(match[3]), int(match[1]), int(match[2]))
        if value:
            found.append(value)
    for match in _WORD_DATE.finditer(text):
        month = _MONTHS.get(match[1].lower())
        if month:
            value = _iso(int(match[3]), month, int(match[2]))
            if value:
                found.append(value)
    return tuple(dict.fromkeys(found))


def words(text: str) -> str:
    """Lower case, punctuation removed, single spaces."""
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", text.casefold())).strip()


_LIFETIME = re.compile(r"\blife\s*time\b|\blifelong\b|\bfor life\b")
_NUMBER = re.compile(r"(?<!\d)\d+(?!\d)")


def _months(text: str) -> str:
    """A length of need as a number of months, 1 to 99. Lifetime is 99."""
    if _LIFETIME.search(text.casefold()):
        return LIFETIME_MONTHS
    found = _NUMBER.findall(text)
    if len(found) != 1:
        return ""
    months = int(found[0])
    return str(months) if 1 <= months <= 99 else ""


def normalise(kind: FieldKind, value: str) -> str:
    """One spelling for a value, so two readings can be compared. Empty means not usable."""
    if kind == "months":
        return _months(value)
    if kind == "answer":
        said = words(value)
        return "yes" if said in ANSWER_YES else "no" if said in ANSWER_NO else ""
    if kind == "date":
        found = dates_in(value)
        return found[0] if len(found) == 1 else ""
    if kind in ("identifier", "code"):
        return _NOT_ALNUM.sub("", value.upper())
    if kind == "phone":
        digits = re.sub(r"\D", "", value)
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        return digits if len(digits) == 10 else ""
    return words(value)


def supports(kind: FieldKind, quote: str, normalised_value: str) -> bool:
    """Whether the quoted text really contains the value the model gave."""
    if not normalised_value:
        return False
    if kind == "answer":
        # The quote proves the answer by what it says, not by the word yes: that it is
        # really on the page is checked before this, by `locate`.
        return normalised_value in ("yes", "no") and bool(words(quote))
    if kind == "months":
        numbers = {str(int(number)) for number in _NUMBER.findall(quote)}
        lifetime = normalised_value == LIFETIME_MONTHS and bool(_LIFETIME.search(quote.casefold()))
        return normalised_value in numbers or lifetime
    if kind == "date":
        return normalised_value in dates_in(quote)
    if kind in ("identifier", "code"):
        return normalised_value in _NOT_ALNUM.sub("", quote.upper())
    if kind == "phone":
        return normalised_value in re.sub(r"\D", "", quote)
    have = set(words(quote).split())
    return all(word in have for word in normalised_value.split())

"""How close a patient on file is to the patient on a fax, for a person deciding which
patient an order is for.

Code scores, a person decides. The score never links a patient by itself: the engine links
only on the exact match in `orders.match_patient`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.fields import normalise, words
from connect.modules.intake.domain.orders import Patient, PatientDetails

FieldResult = Literal["same", "differs", "missing"]
MatchField = Literal["name", "dob", "phone", "address", "member_id"]

WEIGHTS: dict[MatchField, int] = {
    "dob": 30,
    "member_id": 30,
    "name": 20,
    "phone": 10,
    "address": 10,
}
"""Points for each field that is the same on the fax and on file. They add up to 100. The
date of birth and the member ID weigh most: they tell two people with the same name apart.
A field that differs or is missing on either side scores nothing."""

FIELD_LABEL: dict[MatchField, str] = {
    "name": "Name",
    "dob": "Date of birth",
    "phone": "Phone",
    "address": "Address",
    "member_id": "Member ID",
}

CONTACT_FIELDS: tuple[MatchField, ...] = ("phone", "address")
"""The fields a person may copy from the fax onto the patient on file."""


@dataclass(frozen=True, slots=True)
class FieldMatch:
    field: MatchField
    label: str
    fax: str
    """As written on the fax."""
    on_file: str
    result: FieldResult


@dataclass(frozen=True, slots=True)
class MatchScore:
    patient_id: UUID
    score: int
    """0 to 100."""
    fields: tuple[FieldMatch, ...]

    def differs(self, field: MatchField) -> bool:
        return any(line.field == field and line.result == "differs" for line in self.fields)


def _name(details: PatientDetails) -> str:
    return " ".join(part for part in (details.first_name, details.last_name) if part.strip())


def _address(details: PatientDetails) -> str:
    return ", ".join(
        part.strip()
        for part in (details.address, details.city, f"{details.state} {details.zip}".strip())
        if part.strip()
    )


def _same_name(fax: PatientDetails, on_file: PatientDetails) -> bool:
    """Both last names the same, and the first names the same or one the start of the
    other, as with an initial or a middle name added. The names may be in either order."""

    def first_fits(one: str, two: str) -> bool:
        return bool(one and two) and (one == two or one.startswith(two) or two.startswith(one))

    first, last = normalise("name", fax.first_name), normalise("name", fax.last_name)
    file_first = normalise("name", on_file.first_name)
    file_last = normalise("name", on_file.last_name)
    straight = last == file_last and first_fits(first, file_first)
    swapped = first == file_last and first_fits(last, file_first)
    return bool(last) and (straight or swapped)


def _same_address(fax: PatientDetails, on_file: PatientDetails) -> bool:
    """The street line the same in plain words, and the zip code the same when both have
    one."""
    if words(fax.address) != words(on_file.address):
        return False
    one, two = normalise("identifier", fax.zip)[:5], normalise("identifier", on_file.zip)[:5]
    return not one or not two or one == two


def _line(field: MatchField, fax: str, on_file: str, same: bool) -> FieldMatch:
    if not fax.strip() or not on_file.strip():
        result: FieldResult = "missing"
    else:
        result = "same" if same else "differs"
    return FieldMatch(field, FIELD_LABEL[field], fax.strip(), on_file.strip(), result)


def score_match(fax: PatientDetails, patient: Patient) -> MatchScore:
    """The score of one patient on file against the fax, with one line per field."""
    on_file = patient.details
    member = normalise("identifier", fax.member_id)
    phone = normalise("phone", fax.phone)
    file_phone = normalise("phone", on_file.phone) or normalise("phone", on_file.mobile)
    lines = (
        _line("name", _name(fax), _name(on_file), _same_name(fax, on_file)),
        _line(
            "dob",
            fax.dob,
            on_file.dob,
            bool(fax.dob) and fax.dob == on_file.dob,
        ),
        _line(
            "phone",
            fax.phone,
            on_file.phone or on_file.mobile,
            bool(phone) and phone == file_phone,
        ),
        _line("address", _address(fax), _address(on_file), _same_address(fax, on_file)),
        _line(
            "member_id",
            fax.member_id,
            on_file.member_id,
            bool(member) and member == normalise("identifier", on_file.member_id),
        ),
    )
    score = sum(WEIGHTS[line.field] for line in lines if line.result == "same")
    return MatchScore(patient.id, score, lines)


def rank(fax: PatientDetails, patients: Sequence[Patient]) -> tuple[MatchScore, ...]:
    """The patients on file, best score first."""
    scored = [score_match(fax, patient) for patient in patients]
    return tuple(sorted(scored, key=lambda match: -match.score))


def contact_changes(fax: PatientDetails, on_file: PatientDetails) -> dict[str, str]:
    """What to copy from the fax onto the patient on file when a person asks for it: the
    phone and the address, only where the fax gives a value and it differs. Keys are
    `PatientDetails` field names.

    A phone already on file as the phone or the mobile is not copied, so a mobile never
    takes the place of a home phone. An address is replaced as a whole: the parts the fax
    leaves out are emptied, never kept from the old address."""
    changes: dict[str, str] = {}
    phone = normalise("phone", fax.phone)
    on_file_phones = {normalise("phone", on_file.phone), normalise("phone", on_file.mobile)}
    if phone and phone not in on_file_phones:
        changes["phone"] = phone
    if fax.address.strip() and not _same_address(fax, on_file):
        for name, value in (
            ("address", fax.address),
            ("address2", fax.address2),
            ("city", fax.city),
            ("state", fax.state),
            ("zip", fax.zip),
            ("county", fax.county),
        ):
            changes[name] = value.strip()
    return changes


def fuzzy_name(fax: PatientDetails, on_file: PatientDetails) -> bool:
    """The names count as the same, but are not written the same: an initial or a middle
    name added, or first and last swapped. A label for the person only: it changes neither
    the score nor how a patient is linked."""
    exact = normalise("name", fax.first_name) == normalise(
        "name", on_file.first_name
    ) and normalise("name", fax.last_name) == normalise("name", on_file.last_name)
    return _same_name(fax, on_file) and not exact

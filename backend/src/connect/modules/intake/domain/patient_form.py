"""The new patient form a person checks before Intake creates a patient.

When none of the patients on file is the one on the fax, the person sees a form filled
from the fax (first and last name, date of birth, sex, mobile, email, preferred contact
and language), corrects it, and only then is the patient created. Intake never creates a
patient from a score: a patient is linked only on the exact match (`orders.match_patient`)
or by a person.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.lists import ListDef, allows
from connect.modules.intake.domain.orders import PatientDetails
from connect.platform.common.errors import ValidationError

FORM_FIELDS: tuple[str, ...] = (
    "new_first_name",
    "new_last_name",
    "new_dob",
    "new_gender",
    "new_mobile",
    "new_email",
    "new_contact",
    "new_language",
)
"""The values a "which patient" answer carries when a person filled the form."""

MAX_TEXT = 100


@dataclass(frozen=True, slots=True)
class NewPatientForm:
    first_name: str
    last_name: str
    dob: str
    """ISO date."""
    gender: str = ""
    mobile: str = ""
    email: str = ""
    contact: str = ""
    """A code from the `contact_method` list."""
    language: str = ""
    """A code from the `language` list."""

    def details(self, from_fax: PatientDetails) -> PatientDetails:
        """The patient to create: what the fax gave, with the person's corrections."""
        return replace(
            from_fax,
            first_name=self.first_name,
            last_name=self.last_name,
            dob=self.dob,
            gender=self.gender,
            mobile=self.mobile,
            email=self.email,
            contact_methods=(self.contact,) if self.contact else (),
            language=self.language,
        )


def prefill(details: PatientDetails) -> NewPatientForm:
    """The form as the fax fills it. A phone on the fax is offered as the mobile."""
    return NewPatientForm(
        first_name=details.first_name,
        last_name=details.last_name,
        dob=details.dob,
        gender=details.gender,
        mobile=normalise("phone", details.mobile or details.phone),
        email=details.email,
        contact=details.contact_methods[0] if details.contact_methods else "",
        language=details.language,
    )


def _text(values: Mapping[str, str], key: str) -> str:
    value = " ".join(values.get(key, "").split())
    if len(value) > MAX_TEXT:
        raise ValidationError(f"keep each value under {MAX_TEXT} characters")
    return value


def new_patient_form(values: Mapping[str, str], lists: Sequence[ListDef]) -> NewPatientForm | None:
    """The form a person sent, checked. None when the answer carries no form (an answer
    from before the form, which creates the patient from the fax as it is)."""
    if not any(key in values for key in FORM_FIELDS):
        return None
    first, last = _text(values, "new_first_name"), _text(values, "new_last_name")
    if not first or not last:
        raise ValidationError("the first and last name are needed to create a patient")
    written = _text(values, "new_dob")
    dob = normalise("date", written)
    if not dob:
        raise ValidationError("type the date of birth as a date, such as 03/14/1958")
    mobile_written = _text(values, "new_mobile")
    mobile = normalise("phone", mobile_written)
    if mobile_written and not mobile:
        raise ValidationError("the mobile number needs 10 digits")
    email = _text(values, "new_email")
    if email and ("@" not in email or " " in email):
        raise ValidationError("the email address does not look right")
    gender, contact, language = (
        _text(values, "new_gender"),
        _text(values, "new_contact"),
        _text(values, "new_language"),
    )
    for key, value, what in (
        ("gender", gender, "sex"),
        ("contact_method", contact, "preferred contact"),
        ("language", language, "language"),
    ):
        if not allows(lists, key, value):
            raise ValidationError(f"choose the {what} from the list")
    return NewPatientForm(first, last, dob, gender, mobile, email, contact, language)

"""A referral a person typed in, with no document (a phone referral, or a test).

The fields are the ones a fax is read for, under the same names, so the case goes through
the same patient match, doctor check, eligibility and order steps. Pure: no I/O."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from connect.platform.common.errors import ValidationError


@dataclass(frozen=True, slots=True)
class TypedReferral:
    patient_first_name: str
    patient_last_name: str
    patient_dob: str
    member_id: str
    payer_name: str
    hcpcs_codes: Sequence[str]
    physician_name: str
    physician_npi: str = ""
    icd10_codes: Sequence[str] = ()
    group_number: str = ""
    patient_phone: str = ""
    order_date: str = ""

    def values(self) -> dict[str, str]:
        """The case's fields, by the names a fax's fields have. Empty optional fields are left
        out; a missing required one is refused in plain words."""
        required = {
            "patient_first_name": ("The patient's first name", self.patient_first_name),
            "patient_last_name": ("The patient's last name", self.patient_last_name),
            "patient_dob": ("The patient's date of birth", self.patient_dob),
            "member_id": ("The member ID", self.member_id),
            "payer_name": ("The payer", self.payer_name),
            "physician_name": ("The referring provider's name", self.physician_name),
        }
        for label, value in required.values():
            if not value.strip():
                raise ValidationError(f"{label} is needed to start a case")
        codes = [code.strip() for code in self.hcpcs_codes if code.strip()]
        if not codes:
            raise ValidationError("At least one item (HCPCS code) is needed to start a case")
        found = {name: value.strip() for name, (_label, value) in required.items()}
        found["hcpcs_codes"] = ",".join(codes)
        optional = {
            "physician_npi": self.physician_npi,
            "icd10_codes": ",".join(c.strip() for c in self.icd10_codes if c.strip()),
            "group_number": self.group_number,
            "patient_phone": self.patient_phone,
            "order_date": self.order_date,
        }
        found.update({name: value.strip() for name, value in optional.items() if value.strip()})
        return found

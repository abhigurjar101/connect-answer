"""The plainer details of a doctor, a place and a facility group: values the old screens
kept that carry no rule beyond being well formed (t_0086).

They are stored together, one `details` value per entry, so a later field is not another
column. Codes are checked against the directory's lists; phone numbers are kept as 10 digits.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from typing import Any
from uuid import UUID

from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import ValidationError

_TAXONOMY = re.compile(r"^[0-9A-Z]{9}X$")


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _code(lists: Sequence[ListDef], key: str, value: str, what: str) -> str:
    code = value.strip()
    if not allows(lists, key, code):
        raise ValidationError(f"choose {what} from the list")
    return code


def _phone(value: str, what: str) -> str:
    if not value.strip():
        return ""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


def _email(value: str) -> str:
    text = value.strip()
    if text and ("@" not in text or " " in text or len(text) > 125):
        raise ValidationError("enter a valid email address")
    return text


def clean_taxonomy(value: str) -> str:
    """A provider taxonomy code such as 332B00000X, or empty."""
    code = value.strip().upper()
    if code and not _TAXONOMY.fullmatch(code):
        raise ValidationError("a taxonomy code is ten characters ending in X")
    return code


@dataclass(frozen=True, slots=True)
class PersonDetails:
    """What a doctor's record keeps beyond its columns."""

    prefix: str = ""
    """From the `doctor_prefix` list (Dr., Mr. ...)."""
    middle_name: str = ""
    mobile: str = ""
    secondary_rep_user_id: UUID | None = None
    """A second marketing rep: one of the organization's people."""
    is_facility: bool = False
    """The old "Facility" box: the entry stands for a facility as much as a person."""
    is_marketing_rep: bool = False
    """The old "Marketing Representative" box: the doctor is also a referral source rep."""
    rule_group: str = ""
    """From the `doctor_rule_group` list: which compliance rules apply to their patients."""
    medicaid_primary: bool = False
    """The Medicaid number is the doctor's primary one."""
    medicaid_taxonomy: str = ""
    """The taxonomy code the Medicaid number is enrolled under."""
    additional_notes: str = ""


@dataclass(frozen=True, slots=True)
class PlaceDetails:
    """What a place's record keeps beyond its columns, the old CRM tab's fields too."""

    commercial_no: str = ""
    location_id: str = ""
    custom_first: str = ""
    custom_second: str = ""
    mobile: str = ""
    secondary_rep_user_id: UUID | None = None
    additional_notes: str = ""
    lead_source: str = ""
    """From the `facility_lead_source` list."""
    sales_stage: str = ""
    """From the `facility_sales_stage` list."""
    next_step: str = ""
    crm_description: str = ""
    crm_probability: int | None = None
    """How likely the facility is to refer, 0 to 100. None: not judged."""


@dataclass(frozen=True, slots=True)
class GroupDetails:
    """A facility group's code and how to reach it."""

    code: str = ""
    phone: str = ""
    fax: str = ""
    email: str = ""


def clean_person_details(details: PersonDetails, lists: Sequence[ListDef]) -> PersonDetails:
    return PersonDetails(
        prefix=_code(lists, "doctor_prefix", details.prefix, "the prefix"),
        middle_name=_text(details.middle_name, 60),
        mobile=_phone(details.mobile, "the doctor's mobile"),
        secondary_rep_user_id=details.secondary_rep_user_id,
        is_facility=details.is_facility,
        is_marketing_rep=details.is_marketing_rep,
        rule_group=_code(lists, "doctor_rule_group", details.rule_group, "the rule group"),
        medicaid_primary=details.medicaid_primary,
        medicaid_taxonomy=clean_taxonomy(details.medicaid_taxonomy),
        additional_notes=details.additional_notes.strip()[:2000],
    )


def clean_place_details(details: PlaceDetails, lists: Sequence[ListDef]) -> PlaceDetails:
    probability = details.crm_probability
    if probability is not None and not 0 <= probability <= 100:
        raise ValidationError("the probability is a percentage, 0 to 100")
    return PlaceDetails(
        commercial_no=_text(details.commercial_no, 40),
        location_id=_text(details.location_id, 40),
        custom_first=_text(details.custom_first, 200),
        custom_second=_text(details.custom_second, 200),
        mobile=_phone(details.mobile, "the facility's mobile"),
        secondary_rep_user_id=details.secondary_rep_user_id,
        additional_notes=details.additional_notes.strip()[:2000],
        lead_source=_code(lists, "facility_lead_source", details.lead_source, "the lead source"),
        sales_stage=_code(lists, "facility_sales_stage", details.sales_stage, "the sales stage"),
        next_step=_text(details.next_step, 300),
        crm_description=details.crm_description.strip()[:2000],
        crm_probability=probability,
    )


def clean_group_details(details: GroupDetails) -> GroupDetails:
    code = _text(details.code, 30).upper()
    return GroupDetails(
        code=code,
        phone=_phone(details.phone, "the group's phone"),
        fax=_phone(details.fax, "the group's fax"),
        email=_email(details.email),
    )


def _read(kind: type[Any], value: object) -> dict[str, Any]:
    """The known keys of a stored value, anything else dropped."""
    if not isinstance(value, Mapping):
        return {}
    stored: Mapping[str, Any] = value  # type: ignore[assignment]
    names = {item.name for item in fields(kind)}
    return {key: item for key, item in stored.items() if key in names}


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def person_details_of(value: object) -> PersonDetails:
    found = _read(PersonDetails, value)
    found["secondary_rep_user_id"] = _uuid(found.get("secondary_rep_user_id"))
    return PersonDetails(**found)


def place_details_of(value: object) -> PlaceDetails:
    found = _read(PlaceDetails, value)
    found["secondary_rep_user_id"] = _uuid(found.get("secondary_rep_user_id"))
    probability = found.get("crm_probability")
    found["crm_probability"] = probability if isinstance(probability, int) else None
    return PlaceDetails(**found)


def group_details_of(value: object) -> GroupDetails:
    return GroupDetails(**_read(GroupDetails, value))


def stored(details: PersonDetails | PlaceDetails | GroupDetails) -> dict[str, Any]:
    """The details as kept in the database: plain JSON values."""
    values: dict[str, Any] = {}
    for item in fields(details):
        value = getattr(details, item.name)
        values[item.name] = str(value) if isinstance(value, UUID) else value
    return values

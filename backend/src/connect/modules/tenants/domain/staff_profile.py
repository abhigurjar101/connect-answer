"""A person's work profile in the organization: the old Add User and Edit User pages' values
beyond the email and role (t_0086).

It is kept by email address, so an administrator can fill it in when inviting someone and
it is there when they accept: the person signs up with the address they were invited at.
The values are plain: codes come from the lists below, and the branch, physician,
facility, insurance, warehouse and vehicle are the ids of those records.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from functools import cache
from typing import Any
from uuid import UUID
from zoneinfo import available_timezones

from connect.platform.common.errors import ValidationError

_DIGITS = re.compile(r"\D")

USER_TYPES: dict[str, str] = {
    "office": "Office Staff",
    "technician": "Technician",
    "driver": "Driver",
    "sales": "Sales Representative",
    "therapist": "Respiratory Therapist",
    "billing": "Billing",
    "intake": "Intake",
    "manager": "Manager",
}
BOOKING_TYPES: dict[str, str] = {
    "calendar": "Calendar Resource",
    "non_calendar": "Non Calendar Resource",
    "none": "Not Bookable",
}
TEAM_TYPES: dict[str, str] = {
    "sales": "Sales",
    "delivery": "Delivery",
    "service": "Service",
    "intake": "Intake",
    "billing": "Billing",
}
TECHNICIAN_TYPES: dict[str, str] = {
    "delivery": "Delivery Technician",
    "service": "Service Technician",
    "respiratory": "Respiratory Therapist",
    "fitter": "Fitter",
}
SKILL_SETS: dict[str, str] = {
    "cpap": "CPAP / BiPAP",
    "oxygen": "Oxygen",
    "ventilator": "Ventilator",
    "mobility": "Mobility",
    "hospital_bed": "Hospital Bed",
    "enteral": "Enteral",
    "wound": "Wound Care",
    "orthotics": "Orthotics",
}
ORDER_GROUP_TYPES: dict[str, str] = {
    "new_setup": "New Setup",
    "resupply": "Resupply",
    "rental": "Rental",
    "sale": "Sale",
    "service": "Service",
}


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _choice(value: str, allowed: Mapping[str, str], what: str) -> str:
    code = value.strip()
    if code and code not in allowed:
        raise ValidationError(f"choose {what} from the list")
    return code


@cache
def _time_zones() -> frozenset[str]:
    return frozenset(available_timezones())


def _time_zone(value: str) -> str:
    zone = value.strip()
    if zone and zone not in _time_zones():
        raise ValidationError("choose a time zone such as America/New_York")
    return zone


def _phone(value: str) -> str:
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError("the phone needs a 10-digit number")
    return digits


@dataclass(frozen=True, slots=True)
class StaffProfile:
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    branch_id: UUID | None = None
    time_zone: str = ""
    """An IANA name such as America/New_York. Empty: the branch's or the organization's."""
    non_calendar_legacy_id: str = ""
    booking_type: str = ""
    """From `BOOKING_TYPES`."""
    team_type: str = ""
    """From `TEAM_TYPES`."""
    user_type: str = ""
    """From `USER_TYPES`."""
    physician_id: UUID | None = None
    """For a physician's own user: their directory entry."""
    legacy_technician_no: str = ""
    facility_id: UUID | None = None
    """For a facility's user: the directory place they work at."""
    payer_id: str = ""
    """For an insurance company's user: the payer."""
    legacy_sales_id: str = ""
    technician_type: str = ""
    """From `TECHNICIAN_TYPES`."""
    skill_set: str = ""
    """From `SKILL_SETS`."""
    warehouse_id: UUID | None = None
    vehicle_id: UUID | None = None
    order_group_type: str = ""
    """From `ORDER_GROUP_TYPES`."""
    facility_level_access: bool = False
    notes: str = ""


def clean_staff_profile(profile: StaffProfile) -> StaffProfile:
    return StaffProfile(
        first_name=_text(profile.first_name, 60),
        last_name=_text(profile.last_name, 60),
        phone=_phone(profile.phone),
        branch_id=profile.branch_id,
        time_zone=_time_zone(profile.time_zone),
        non_calendar_legacy_id=_text(profile.non_calendar_legacy_id, 40),
        booking_type=_choice(profile.booking_type, BOOKING_TYPES, "the appointment booking type"),
        team_type=_choice(profile.team_type, TEAM_TYPES, "the team type"),
        user_type=_choice(profile.user_type, USER_TYPES, "the user type"),
        physician_id=profile.physician_id,
        legacy_technician_no=_text(profile.legacy_technician_no, 40),
        facility_id=profile.facility_id,
        payer_id=_text(profile.payer_id, 60),
        legacy_sales_id=_text(profile.legacy_sales_id, 40),
        technician_type=_choice(profile.technician_type, TECHNICIAN_TYPES, "the technician type"),
        skill_set=_choice(profile.skill_set, SKILL_SETS, "the skill set"),
        warehouse_id=profile.warehouse_id,
        vehicle_id=profile.vehicle_id,
        order_group_type=_choice(
            profile.order_group_type, ORDER_GROUP_TYPES, "the order group type"
        ),
        facility_level_access=profile.facility_level_access,
        notes=profile.notes.strip()[:2000],
    )


_IDS = ("branch_id", "physician_id", "facility_id", "warehouse_id", "vehicle_id")


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def staff_profile_of(value: object) -> StaffProfile:
    """The profile as stored, unknown keys dropped."""
    if not isinstance(value, Mapping):
        return StaffProfile()
    stored_value: Mapping[str, Any] = value  # type: ignore[assignment]
    names = {item.name for item in fields(StaffProfile)}
    found: dict[str, Any] = {k: v for k, v in stored_value.items() if k in names}
    for key in _IDS:
        found[key] = _uuid(found.get(key))
    return StaffProfile(**found)


def stored_staff_profile(profile: StaffProfile) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in fields(profile):
        value = getattr(profile, item.name)
        values[item.name] = str(value) if isinstance(value, UUID) else value
    return values

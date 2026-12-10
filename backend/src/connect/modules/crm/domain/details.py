"""The plain stored fields the old CRM forms kept beside an opportunity and a CRM task
(t_0086). They have no behaviour of their own: each is cleaned here and kept as it is.

An opportunity's: the facility type, a description, the monthly goal and the total monthly
opportunity (units), the competitors' locations and notes by location. A task's: the
opportunity it is for, the day it starts and a description. (A referral source's own extra
fields are the directory record's details.)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_SHORT = 60
MAX_NOTES = 2000
MAX_UNITS = 1_000_000


def _text(value: object, limit: int, what: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationError(f"the {what} is at most {limit} characters")
    return text


def _notes(value: object, what: str) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_NOTES:
        raise ValidationError(f"the {what} is at most {MAX_NOTES} characters")
    return text


def _units(value: object, what: str) -> int:
    if value in (None, ""):
        return 0
    try:
        number = int(str(value).strip())
    except ValueError as error:
        raise ValidationError(f"the {what} is a whole number") from error
    if number < 0 or number > MAX_UNITS:
        raise ValidationError(f"the {what} is between 0 and {MAX_UNITS}")
    return number


@dataclass(frozen=True, slots=True)
class OpportunityDetails:
    facility_type: str = ""
    description: str = ""
    monthly_goal: int = 0
    monthly_opportunity: int = 0
    locations: str = ""
    location_notes: str = ""

    def stored(self) -> dict[str, Any]:
        return {
            "facility_type": self.facility_type,
            "description": self.description,
            "monthly_goal": self.monthly_goal,
            "monthly_opportunity": self.monthly_opportunity,
            "locations": self.locations,
            "location_notes": self.location_notes,
        }


def opportunity_details_of(stored: Mapping[str, Any] | None) -> OpportunityDetails:
    found = stored or {}

    def units(key: str) -> int:
        try:
            return max(0, int(found.get(key) or 0))
        except TypeError, ValueError:
            return 0

    return OpportunityDetails(
        facility_type=str(found.get("facility_type") or ""),
        description=str(found.get("description") or ""),
        monthly_goal=units("monthly_goal"),
        monthly_opportunity=units("monthly_opportunity"),
        locations=str(found.get("locations") or ""),
        location_notes=str(found.get("location_notes") or ""),
    )


def clean_opportunity_details(form: OpportunityDetails) -> OpportunityDetails:
    return OpportunityDetails(
        facility_type=_text(form.facility_type, MAX_SHORT, "facility type"),
        description=_notes(form.description, "description"),
        monthly_goal=_units(form.monthly_goal, "monthly goal"),
        monthly_opportunity=_units(form.monthly_opportunity, "total monthly opportunity"),
        locations=_text(form.locations, 500, "locations"),
        location_notes=_notes(form.location_notes, "notes by location"),
    )


@dataclass(frozen=True, slots=True)
class TaskDetails:
    task_id: UUID
    tenant_id: UUID
    account_id: UUID
    opportunity_id: UUID | None = None
    start_on: date | None = None
    description: str = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clean_task_details(form: TaskDetails) -> TaskDetails:
    return TaskDetails(
        task_id=form.task_id,
        tenant_id=form.tenant_id,
        account_id=form.account_id,
        opportunity_id=form.opportunity_id,
        start_on=form.start_on,
        description=_notes(form.description, "description"),
        updated_at=form.updated_at,
        updated_by=form.updated_by,
    )

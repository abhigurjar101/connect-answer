"""Several emails, and groups of leads.

An organization keeps up to 10 emails. One is the default. Which email a lead gets first is
decided in this order: the email chosen for that lead, then the email of the first group it
is in that has one, then the default.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_TEMPLATES = 10
MAX_GROUPS = 50
MAX_GROUP_CHANGE = 2000
MAX_NAME = 60


@dataclass(frozen=True, slots=True)
class SavedTemplate:
    id: UUID
    tenant_id: UUID
    name: str
    subject: str
    body: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Group:
    id: UUID
    tenant_id: UUID
    name: str
    template_id: UUID | None
    created_at: datetime
    # Filled in when groups are listed.
    size: int = 0


def clean_name(value: str, *, what: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValidationError(f"give the {what} a name")
    if len(cleaned) > MAX_NAME:
        raise ValidationError(f"a {what} name is at most {MAX_NAME} characters")
    return cleaned


def choose_template(
    *,
    lead_template: UUID | None,
    group_template: UUID | None,
    default: UUID | None,
    existing: set[UUID],
) -> UUID | None:
    """Which email a lead gets first. A choice that points at an email since deleted is
    skipped."""
    for candidate in (lead_template, group_template, default):
        if candidate is not None and candidate in existing:
            return candidate
    return None

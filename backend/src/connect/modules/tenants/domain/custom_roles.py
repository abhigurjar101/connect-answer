"""Roles an organization makes itself, by copying a role and changing its permissions.

The three system roles stay as they are: the owner (always full access), Tenant
Administrator and Member. A custom role starts as a copy of any role, system or custom, and
its permission levels can then be changed one by one. It is never an administrator: managing
people and roles (`organization.people`) stays with owners and administrators, so it is
always denied to a custom role, and the actions a module keeps for administrators stay
theirs. A custom role is removed only while nobody holds it and no open invitation names it.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime

from connect.modules.tenants.domain.membership import CUSTOM_ROLE_PREFIX, SYSTEM_ROLES
from connect.platform.common.errors import ValidationError
from connect.platform.security.catalog import ORGANIZATION_PEOPLE

MAX_CUSTOM_ROLES = 50
NAME_MAX = 60
DESCRIPTION_MAX = 300

# Functionalities a custom role never holds, and why.
FIXED_FOR_CUSTOM: dict[str, str] = {
    ORGANIZATION_PEOPLE: "Managing people and roles stays with owners and administrators.",
}

SYSTEM_ROLE_NAMES: dict[str, str] = {
    "owner": "Owner",
    "admin": "Tenant Administrator",
    "member": "Member",
}

SYSTEM_ROLE_DESCRIPTIONS: dict[str, str] = {
    "owner": "The person who registered the organization. Always has full access.",
    "admin": "Runs the organization: setup, people, roles and every module.",
    "member": "Works in the organization. Cannot change its setup or its people.",
}


@dataclass(frozen=True, slots=True)
class RoleRecord:
    code: str
    name: str
    description: str
    is_system: bool
    # The role it was copied from, for a custom role.
    based_on: str | None
    updated_at: datetime | None


def new_custom_role_code() -> str:
    return f"{CUSTOM_ROLE_PREFIX}{secrets.token_hex(5)}"


def clean_role_name(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if not cleaned:
        raise ValidationError("enter a name for the role")
    if len(cleaned) > NAME_MAX:
        raise ValidationError(f"a role name is at most {NAME_MAX} characters")
    reserved = {name.lower() for name in SYSTEM_ROLE_NAMES.values()} | {
        "administrator",
        *SYSTEM_ROLES,
    }
    if cleaned.lower() in reserved:
        raise ValidationError("that name belongs to a built-in role. Choose another")
    return cleaned


def clean_role_description(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if len(cleaned) > DESCRIPTION_MAX:
        raise ValidationError(f"a description is at most {DESCRIPTION_MAX} characters")
    return cleaned


def role_name(record: RoleRecord) -> str:
    """What people read: the system roles' own labels, a custom role's name."""
    return SYSTEM_ROLE_NAMES.get(record.code, record.name) if record.is_system else record.name

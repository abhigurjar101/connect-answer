"""Tenant identity, naming rules, organization types, and lifecycle."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
# No 0, 1, I, L, or O, so a code read over the phone is not misheard.
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_SLUG_SUFFIX_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"

OrganizationType = Literal[
    "hospital",
    "clinic",
    "healthcare_group",
    "private_practice",
    "dme_provider",
    "other_healthcare",
    "business",
]
LifecycleStatus = Literal[
    "pending_verification",
    "onboarding",
    "pending_approval",
    "active",
    "suspended",
    "archived",
]

ORGANIZATION_TYPE_LABELS: dict[OrganizationType, str] = {
    "hospital": "Hospital",
    "clinic": "Clinic",
    "healthcare_group": "Healthcare Group",
    "private_practice": "Private Practice",
    "dme_provider": "DME Provider",
    "other_healthcare": "Other Healthcare Organization",
    "business": "Business (non-medical)",
}


@dataclass(frozen=True, slots=True)
class TenantId:
    value: UUID

    @classmethod
    def new(cls) -> TenantId:
        return cls(new_id())


@dataclass(frozen=True, slots=True)
class Tenant:
    id: TenantId
    name: str
    slug: str
    healthcare_enabled: bool
    created_at: datetime
    updated_at: datetime
    code: str = ""
    organization_type: OrganizationType = "business"
    lifecycle_status: LifecycleStatus = "active"
    approved_at: datetime | None = None


def validate_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 200:
        raise ValidationError("name must be 1-200 characters")
    return cleaned


def validate_slug(slug: str) -> str:
    cleaned = slug.strip().lower()
    if not _SLUG.fullmatch(cleaned) or not 2 <= len(cleaned) <= 64:
        raise ValidationError(
            "slug must be 2-64 characters of lowercase letters, numbers, and hyphens"
        )
    return cleaned


def parse_organization_type(value: str) -> OrganizationType:
    cleaned = value.strip().lower()
    for known in get_args(OrganizationType):
        if cleaned == known:
            return known
    raise ValidationError("choose an organization type from the list")


def parse_lifecycle_status(value: str) -> LifecycleStatus:
    for known in get_args(LifecycleStatus):
        if value == known:
            return known
    return "active"


def is_medical(organization_type: OrganizationType) -> bool:
    """Every type except a plain business handles healthcare work."""
    return organization_type != "business"


def new_tenant_code() -> str:
    """A short code staff and customers can quote, such as `CA-7KQ2M9XA`."""
    return "CA-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))


def slug_from_name(name: str) -> str:
    """A URL-safe slug from the organization name, with a random tail so two
    organizations with the same name do not collide."""
    base = _NOT_SLUG.sub("-", name.strip().lower()).strip("-")[:48].strip("-") or "org"
    tail = "".join(secrets.choice(_SLUG_SUFFIX_ALPHABET) for _ in range(5))
    return f"{base}-{tail}"

"""Tenant identity and naming rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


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

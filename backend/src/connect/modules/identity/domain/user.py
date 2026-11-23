"""A person with an account. One person may belong to several tenants."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

UserStatus = Literal["active", "disabled"]

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMAIL_MAX = 254


@dataclass(frozen=True, slots=True)
class User:
    id: UUID
    email: str
    full_name: str
    phone: str
    status: UserStatus
    email_verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
    terms_version: str = ""
    terms_accepted_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    @property
    def is_verified(self) -> bool:
        return self.email_verified_at is not None


def normalize_email(raw: str) -> str:
    """Trim and lowercase. The stored address is the sign-in name, so case must not matter."""
    cleaned = raw.strip().lower()
    if len(cleaned) > _EMAIL_MAX or not _EMAIL.fullmatch(cleaned):
        raise ValidationError("enter a valid email address")
    return cleaned

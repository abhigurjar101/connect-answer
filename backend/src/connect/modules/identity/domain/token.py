"""A one-time token sent by email. Only its hash is stored."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

TokenPurpose = Literal["verify_email", "reset_password"]

TOKEN_LIFETIME: dict[TokenPurpose, timedelta] = {
    "verify_email": timedelta(hours=24),
    "reset_password": timedelta(hours=1),
}


@dataclass(frozen=True, slots=True)
class UserToken:
    id: UUID
    user_id: UUID
    purpose: TokenPurpose
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None

    def is_usable(self, *, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at

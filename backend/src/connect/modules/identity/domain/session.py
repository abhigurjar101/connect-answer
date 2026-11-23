"""A signed-in browser session. Only the hash of its token is stored."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID


@dataclass(frozen=True, slots=True)
class UserSession:
    id: UUID
    user_id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None

    def is_live(self, *, now: datetime, idle_timeout: timedelta) -> bool:
        """Not revoked, not past its fixed end, and used within the idle timeout."""
        if self.revoked_at is not None or now >= self.expires_at:
            return False
        return now - self.last_seen_at < idle_timeout


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """The token is 256 random bits, so a plain hash cannot be guessed back."""
    return hashlib.sha256(token.encode()).hexdigest()


def hash_key(value: str) -> str:
    """Key for counting attempts by email or by caller address."""
    return hashlib.sha256(value.encode()).hexdigest()

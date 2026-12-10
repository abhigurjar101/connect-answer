"""Secure links: a signed, expiring, single-purpose link to one contact's task.

Any module may ask for one (the portal's invitation is the first). The link carries a
random token of 32 bytes; only its SHA-256 is kept, so a copy of the database opens
nothing. A link names its purpose (`portal.invite`, `resupply.confirm`...), the contact,
and the record it is for, by a type and an id with no database key. It works until its
time is up, until it is withdrawn, and, when it is for one use, until it is used. A link
for one purpose does nothing on another's page.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

LinkState = Literal["open", "expired", "used", "withdrawn"]
LINK_STATE_LABEL: dict[LinkState, str] = {
    "open": "Works",
    "expired": "Expired",
    "used": "Used",
    "withdrawn": "Withdrawn",
}
DEFAULT_DAYS = 7
MAX_DAYS = 90
_PURPOSE = re.compile(r"^[a-z][a-z0-9_]{1,30}\.[a-z][a-z0-9_]{1,30}$")
_RECORD_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
TOKEN_BYTES = 32

EXPIRED = "This link has expired. Please call the office for a new one."
USED = "This link was used already. Please call the office for a new one."
WITHDRAWN = "This link no longer works. Please call the office for a new one."
NOT_VALID = "this link is not valid"


@dataclass(frozen=True, slots=True)
class SecureLink:
    id: UUID
    tenant_id: UUID
    purpose: str
    """`module.task`, such as `portal.invite`."""
    contact_id: UUID
    record_type: str
    record_id: UUID
    token_hash: bytes
    created_at: datetime
    expires_at: datetime
    single_use: bool = True
    created_by: UUID | None = None
    """The person who asked for it, or None for a module."""
    created_by_module: str = ""
    opened_at: datetime | None = None
    """The first time it was opened."""
    open_count: int = 0
    used_at: datetime | None = None
    withdrawn_at: datetime | None = None
    withdrawn_by: UUID | None = None

    def state(self, now: datetime) -> LinkState:
        if self.withdrawn_at is not None:
            return "withdrawn"
        if self.single_use and self.used_at is not None:
            return "used"
        if now >= self.expires_at:
            return "expired"
        return "open"


def new_token() -> str:
    """A token for a link: 32 random bytes, URL-safe."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "replace")).digest()


def clean_purpose(value: str) -> str:
    text = value.strip()
    if not _PURPOSE.match(text):
        raise ValidationError("name a link's purpose as module.task, such as portal.invite")
    return text


def clean_record_type(value: str) -> str:
    text = value.strip()
    if not _RECORD_TYPE.match(text):
        raise ValidationError("name the record with lower case letters, digits and _")
    return text


def clean_days(days: int | None) -> int:
    if days is None:
        return DEFAULT_DAYS
    if not 1 <= days <= MAX_DAYS:
        raise ValidationError(f"a link works for 1 to {MAX_DAYS} days")
    return days


def expiry(now: datetime, days: int) -> datetime:
    return now + timedelta(days=days)


def refusal(state: LinkState) -> str:
    """What the person holding a link that no longer works is told."""
    return {"expired": EXPIRED, "used": USED, "withdrawn": WITHDRAWN}.get(state, "")

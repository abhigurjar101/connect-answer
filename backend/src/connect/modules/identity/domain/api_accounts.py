"""Integration accounts: another system signs in with a client id and secret (the OAuth
client-credentials grant) and gets a short-lived token for the scopes it was given.

The secret and every token are random and long; only their SHA-256 is kept, so a copy of
the database opens nothing. The client id and token name their organization, so a call is
routed to the organization's own database before anything is looked up. A secret can be
rotated: the old one keeps working for a chosen overlap (none, one hour or one day) so the
other system can switch without a gap. Revoking ends the account and its tokens at once.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from connect.platform.common.errors import ValidationError

SCOPES: dict[str, str] = {
    "products.read": "Read the product list",
    "products.write": "Add and change products (a product master feed)",
}
TOKEN_LIFE = timedelta(hours=1)
OVERLAPS: dict[int, str] = {0: "None", 1: "One hour", 24: "One day"}
MAX_ACCOUNTS = 20
_ID = re.compile(r"^ca_([0-9a-f]{32})_[0-9a-f]{12}$")
_TOKEN = re.compile(r"^cat_([0-9a-f]{32})_[A-Za-z0-9_\-]{43}$")


@dataclass(frozen=True, slots=True)
class ApiAccount:
    id: UUID
    tenant_id: UUID
    name: str
    client_id: str
    scopes: tuple[str, ...]
    created_by: UUID
    created_at: datetime
    secret_hash: str
    previous_hash: str | None = None
    previous_until: datetime | None = None
    rotated_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.revoked_at is None

    def secret_matches(self, secret: str, now: datetime) -> bool:
        given = digest(secret)
        if secrets.compare_digest(given, self.secret_hash):
            return True
        return (
            self.previous_hash is not None
            and self.previous_until is not None
            and now < self.previous_until
            and secrets.compare_digest(given, self.previous_hash)
        )


@dataclass(frozen=True, slots=True)
class ApiToken:
    token_hash: str
    account_id: UUID
    tenant_id: UUID
    scopes: tuple[str, ...]
    issued_at: datetime
    expires_at: datetime


def check_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 2 <= len(cleaned) <= 80:
        raise ValidationError("name the account in 2 to 80 characters")
    return cleaned


def check_scopes(scopes: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    chosen = tuple(sorted(set(scopes)))
    if not chosen:
        raise ValidationError("give the account at least one scope")
    unknown = [scope for scope in chosen if scope not in SCOPES]
    if unknown:
        raise ValidationError(f"unknown scope: {', '.join(unknown)}")
    return chosen


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_client_id(tenant_id: UUID) -> str:
    return f"ca_{tenant_id.hex}_{secrets.token_hex(6)}"


def new_secret() -> str:
    return f"cas_{secrets.token_urlsafe(32)}"


def new_token(tenant_id: UUID) -> str:
    return f"cat_{tenant_id.hex}_{secrets.token_urlsafe(32)}"


def organization_of_client(client_id: str) -> UUID | None:
    found = _ID.match(client_id)
    return UUID(found.group(1)) if found else None


def organization_of_token(token: str) -> UUID | None:
    found = _TOKEN.match(token)
    return UUID(found.group(1)) if found else None

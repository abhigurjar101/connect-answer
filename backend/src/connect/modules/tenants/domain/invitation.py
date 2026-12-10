"""An invitation for a person to join a tenant, and who may manage people."""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.tenants.domain.membership import MembershipRole, is_custom_role
from connect.platform.common.errors import ConflictError, ValidationError

# "admin", "member", or one of the organization's own roles; never the owner.
InvitableRole = str
InvitationState = Literal["pending", "accepted", "revoked", "expired"]

INVITATION_LIFETIME = timedelta(days=7)
MAX_OPEN_INVITATIONS = 50

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ADMIN_ROLES: frozenset[str] = frozenset({"owner", "admin"})

ROLE_LABELS: dict[str, str] = {
    "owner": "Tenant Administrator (owner)",
    "admin": "Tenant Administrator",
    "member": "Member",
}


@dataclass(frozen=True, slots=True)
class Invitation:
    id: UUID
    tenant_id: UUID
    email: str
    role: InvitableRole
    invited_by: UUID
    created_at: datetime
    expires_at: datetime | None
    accepted_at: datetime | None
    revoked_at: datetime | None

    def state(self, *, now: datetime) -> InvitationState:
        if self.accepted_at is not None:
            return "accepted"
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None and now >= self.expires_at:
            return "expired"
        return "pending"

    @property
    def is_open(self) -> bool:
        """Not accepted and not revoked. An expired invitation is still open: it can be resent."""
        return self.accepted_at is None and self.revoked_at is None


def is_administrator(role: str) -> bool:
    return role in _ADMIN_ROLES


def parse_invitable_role(value: str) -> InvitableRole:
    """Nobody can be invited as the owner: that role belongs to whoever registered. A custom
    role must also exist; the use case asks the roles store."""
    if value in ("admin", "member") or is_custom_role(value):
        return value
    raise ValidationError("role must be admin, member, or one of your own roles")


def clean_invitation_email(raw: str) -> str:
    cleaned = raw.strip().lower()
    if len(cleaned) > 254 or not _EMAIL.fullmatch(cleaned):
        raise ValidationError("enter a valid email address")
    return cleaned


def new_invitation_token() -> str:
    return secrets.token_urlsafe(32)


def hash_invitation_token(token: str) -> str:
    """The token is 256 random bits, so a plain hash cannot be guessed back."""
    return hashlib.sha256(token.encode()).hexdigest()


def check_role_change(
    *,
    target_role: MembershipRole,
    new_role: InvitableRole | None,
    administrators: int,
) -> None:
    """Refuse a change that would leave the tenant without an administrator.

    `new_role` is None when the person is being removed. The owner cannot be changed or
    removed here: handing ownership to someone else is its own, later, operation.
    """
    if target_role == "owner":
        raise ConflictError("the owner cannot be changed or removed")
    loses_admin = is_administrator(target_role) and (
        new_role is None or not is_administrator(new_role)
    )
    if loses_admin and administrators <= 1:
        raise ConflictError("a tenant needs at least one administrator")

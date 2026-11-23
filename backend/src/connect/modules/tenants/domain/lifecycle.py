"""What staff can do to a tenant, and where each action leaves it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.tenants.domain.tenant import LifecycleStatus
from connect.platform.common.errors import ConflictError, ValidationError

StaffAction = Literal["approve", "return_for_changes", "suspend", "reactivate", "archive"]

ORGANIZATION_INVITATION_LIFETIME = timedelta(days=14)
REASON_MIN = 5
REASON_MAX = 500

_CAN_SUSPEND: frozenset[str] = frozenset({"onboarding", "pending_approval", "active"})


def parse_action(value: str) -> StaffAction:
    for known in ("approve", "return_for_changes", "suspend", "reactivate", "archive"):
        if value == known:
            return known
    raise ValidationError("unknown action")


def clean_reason(raw: str) -> str:
    """Every staff action carries a reason. It is what the audit log shows as the why."""
    cleaned = " ".join(raw.split())
    if len(cleaned) < REASON_MIN:
        raise ValidationError("give a reason of at least a few words")
    if len(cleaned) > REASON_MAX:
        raise ValidationError(f"keep the reason under {REASON_MAX} characters")
    return cleaned


def next_status(
    action: StaffAction, current: LifecycleStatus, *, was_approved: bool
) -> LifecycleStatus:
    """The status the action leads to, or `ConflictError` when it does not apply.

    Reactivating returns a tenant to `active` only if staff had approved it before.
    A tenant suspended during setup goes back to setup, so approval is never skipped.
    """
    if action == "approve":
        if current != "pending_approval":
            raise ConflictError("only an organization waiting for approval can be approved")
        return "active"
    if action == "return_for_changes":
        if current != "pending_approval":
            raise ConflictError("only an organization waiting for approval can be returned")
        return "onboarding"
    if action == "suspend":
        if current not in _CAN_SUSPEND:
            raise ConflictError("this organization cannot be suspended in its current state")
        return "suspended"
    if action == "reactivate":
        if current != "suspended":
            raise ConflictError("only a suspended organization can be reactivated")
        return "active" if was_approved else "onboarding"
    if current == "archived":
        raise ConflictError("this organization is already archived")
    return "archived"


@dataclass(frozen=True, slots=True)
class AuditEntry:
    id: UUID
    occurred_at: datetime
    actor_id: UUID
    actor_email: str
    action: str
    tenant_id: UUID | None
    subject: str
    reason: str


@dataclass(frozen=True, slots=True)
class OrganizationInvitation:
    """An invitation from staff for someone to register an organization."""

    id: UUID
    email: str
    organization_name: str
    organization_type: str
    invited_by: UUID
    created_at: datetime
    expires_at: datetime | None
    accepted_at: datetime | None
    revoked_at: datetime | None

    @property
    def is_open(self) -> bool:
        return self.accepted_at is None and self.revoked_at is None

    def state(self, *, now: datetime) -> str:
        if self.accepted_at is not None:
            return "accepted"
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None and now >= self.expires_at:
            return "expired"
        return "pending"

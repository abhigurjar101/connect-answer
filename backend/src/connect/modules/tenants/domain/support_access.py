"""Time-limited support access: Connect Answer staff ask an organization for access for a
number of hours, with a reason. The organization's administrator approves or denies it, or
said yes ahead of time (a standing approval, for up to so many hours a time, until a date,
optionally for one staff address only). The access ends on its own when its hours are up,
or earlier when either side ends it. Every step, and every action taken under the access,
is an event that is only ever added to.

A request nobody answers lapses after `REQUEST_LIFETIME`. The database keeps the same
moves (a trigger on `support_access_grants`), so a bug here cannot stretch an approval.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.tenants.domain.lifecycle import clean_reason
from connect.platform.common.errors import ConflictError, ValidationError

GrantState = Literal["requested", "approved", "denied", "cancelled", "revoked", "expired"]
ActorKind = Literal["staff", "client", "system"]

MIN_HOURS = 1
MAX_HOURS = 72
MAX_PREAPPROVAL_DAYS = 90
REQUEST_LIFETIME = timedelta(days=7)
NOTE_MAX = 500

STATE_LABELS: dict[GrantState, str] = {
    "requested": "Waiting for your answer",
    "approved": "Approved",
    "denied": "Denied",
    "cancelled": "Cancelled by staff",
    "revoked": "Ended early",
    "expired": "Expired",
}


def clean_hours(hours: int, *, most: int = MAX_HOURS) -> int:
    if not MIN_HOURS <= hours <= most:
        raise ValidationError(f"choose between {MIN_HOURS} and {most} hours")
    return hours


def clean_note(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if len(cleaned) > NOTE_MAX:
        raise ValidationError(f"keep the note under {NOTE_MAX} characters")
    return cleaned


def clean_email(raw: str) -> str:
    cleaned = raw.strip().lower()
    if cleaned and ("@" not in cleaned or len(cleaned) > 320 or " " in cleaned):
        raise ValidationError("give a staff email address, or leave it empty for any staff")
    return cleaned


@dataclass(frozen=True, slots=True)
class Preapproval:
    id: UUID
    tenant_id: UUID
    max_hours: int
    staff_email: str
    note: str
    valid_until: datetime
    created_by: UUID
    created_email: str
    created_at: datetime
    revoked_by: UUID | None = None
    revoked_at: datetime | None = None

    def open(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.valid_until

    def covers(self, staff_email: str, hours: int, now: datetime) -> bool:
        return (
            self.open(now)
            and hours <= self.max_hours
            and (not self.staff_email or self.staff_email == staff_email.strip().lower())
        )


def new_preapproval(
    *,
    id: UUID,
    tenant_id: UUID,
    max_hours: int,
    valid_days: int,
    staff_email: str,
    note: str,
    by: UUID,
    by_email: str,
    now: datetime,
) -> Preapproval:
    if not 1 <= valid_days <= MAX_PREAPPROVAL_DAYS:
        raise ValidationError(f"a standing approval lasts 1 to {MAX_PREAPPROVAL_DAYS} days")
    return Preapproval(
        id=id,
        tenant_id=tenant_id,
        max_hours=clean_hours(max_hours),
        staff_email=clean_email(staff_email),
        note=clean_note(note),
        valid_until=now + timedelta(days=valid_days),
        created_by=by,
        created_email=by_email,
        created_at=now,
    )


@dataclass(frozen=True, slots=True)
class Grant:
    id: UUID
    tenant_id: UUID
    staff_user_id: UUID
    staff_email: str
    reason: str
    hours: int
    state: GrantState
    requested_at: datetime
    preapproval_id: UUID | None = None
    decided_by: UUID | None = None
    decided_email: str = ""
    decided_at: datetime | None = None
    decision_note: str = ""
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    ended_at: datetime | None = None
    ended_by_email: str = ""

    def due_to_expire(self, now: datetime) -> bool:
        if self.state == "approved":
            return self.expires_at is not None and now >= self.expires_at
        if self.state == "requested":
            return now >= self.requested_at + REQUEST_LIFETIME
        return False

    def active(self, now: datetime) -> bool:
        return (
            self.state == "approved"
            and self.starts_at is not None
            and self.expires_at is not None
            and self.starts_at <= now < self.expires_at
        )

    def shown_state(self, now: datetime) -> GrantState:
        """What the grant is now, also before the sweep has written it."""
        return "expired" if self.due_to_expire(now) else self.state


def request(
    *,
    id: UUID,
    tenant_id: UUID,
    staff_user_id: UUID,
    staff_email: str,
    reason: str,
    hours: int,
    now: datetime,
    standing: Preapproval | None = None,
) -> Grant:
    """A new request. Under a standing approval that covers it, it starts at once."""
    grant = Grant(
        id=id,
        tenant_id=tenant_id,
        staff_user_id=staff_user_id,
        staff_email=staff_email.strip().lower(),
        reason=clean_reason(reason),
        hours=clean_hours(hours),
        state="requested",
        requested_at=now,
    )
    if standing is None:
        return grant
    if not standing.covers(grant.staff_email, grant.hours, now):
        raise ConflictError("that standing approval does not cover this request")
    return replace(
        grant,
        state="approved",
        preapproval_id=standing.id,
        decided_by=standing.created_by,
        decided_email=standing.created_email,
        decided_at=now,
        decision_note="approved ahead of time",
        starts_at=now,
        expires_at=now + timedelta(hours=grant.hours),
    )


def _waiting(grant: Grant, now: datetime) -> None:
    if grant.shown_state(now) != "requested":
        raise ConflictError("this request is no longer waiting for an answer")


def approve(grant: Grant, *, by: UUID, by_email: str, note: str, now: datetime) -> Grant:
    _waiting(grant, now)
    return replace(
        grant,
        state="approved",
        decided_by=by,
        decided_email=by_email,
        decided_at=now,
        decision_note=clean_note(note),
        starts_at=now,
        expires_at=now + timedelta(hours=grant.hours),
    )


def deny(grant: Grant, *, by: UUID, by_email: str, note: str, now: datetime) -> Grant:
    _waiting(grant, now)
    cleaned = clean_note(note)
    if not cleaned:
        raise ValidationError("say why, so staff know what to do instead")
    return replace(
        grant,
        state="denied",
        decided_by=by,
        decided_email=by_email,
        decided_at=now,
        decision_note=cleaned,
    )


def cancel(grant: Grant, *, staff_user_id: UUID, now: datetime) -> Grant:
    if grant.staff_user_id != staff_user_id:
        raise ConflictError("only the staff member who asked can cancel the request")
    _waiting(grant, now)
    return replace(grant, state="cancelled", ended_at=now)


def end(grant: Grant, *, by_email: str, now: datetime) -> Grant:
    """Either side ends an approved grant before its time is up."""
    if not grant.active(now):
        raise ConflictError("this access is not running")
    return replace(grant, state="revoked", ended_at=now, ended_by_email=by_email)


@dataclass(frozen=True, slots=True)
class Event:
    id: UUID
    grant_id: UUID
    tenant_id: UUID
    at: datetime
    actor_kind: ActorKind
    actor_email: str
    action: str
    detail: str = ""


def clean_action(raw: str) -> str:
    """An action recorded under a grant: a short code, never a record's contents."""
    cleaned = " ".join(raw.split())[:120]
    if not cleaned:
        raise ValidationError("name the action")
    return cleaned

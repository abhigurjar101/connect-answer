"""A broadcast: one text to a chosen list of contacts, written by one person and approved
by another before anything goes.

A broadcast is a draft until a second person approves it; it may be changed or cancelled
while it is a draft. On approval each contact gets their own message, waiting to go; the
send job sends each through the one send path, so the consent gate (an opted-out number,
do not contact) and the quiet hours apply to every contact as for any text. Nothing is
deleted; a cancelled broadcast is kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

BroadcastStatus = Literal["draft", "approved", "cancelled"]
BROADCAST_STATUSES: tuple[BroadcastStatus, ...] = get_args(BroadcastStatus)
BroadcastPurpose = Literal["care", "marketing"]
"""A broadcast is never transactional: nobody asked for it."""

MAX_RECIPIENTS = 1000
MAX_NAME = 120
MAX_BODY = 1600
RECORD_TYPE = "messaging_broadcast"
"""How a broadcast is named as the record of each of its messages."""


@dataclass(frozen=True, slots=True)
class Broadcast:
    id: UUID
    tenant_id: UUID
    name: str
    body: str
    purpose: BroadcastPurpose
    contact_ids: tuple[UUID, ...]
    status: BroadcastStatus
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID | None = None
    """The person who last changed the draft."""
    approved_at: datetime | None = None
    approved_by: UUID | None = None
    cancelled_at: datetime | None = None
    cancelled_by: UUID | None = None
    cancel_reason: str = ""


def clean_broadcast(
    name: str, body: str, purpose: str, contact_ids: Sequence[UUID]
) -> tuple[str, str, BroadcastPurpose, tuple[UUID, ...]]:
    cleaned_name = " ".join(name.split())
    if not cleaned_name:
        raise ValidationError("give the broadcast a name")
    if len(cleaned_name) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    text = body.replace("\r\n", "\n").strip()
    if not text:
        raise ValidationError("write the text")
    if len(text) > MAX_BODY:
        raise ValidationError(f"keep the text under {MAX_BODY} characters")
    if "STOP" not in text.upper():
        raise ValidationError("a broadcast must say how to stop: Reply STOP")
    if purpose not in ("care", "marketing"):
        raise ValidationError("a broadcast is about care or it is marketing")
    chosen: BroadcastPurpose = "care" if purpose == "care" else "marketing"
    unique = tuple(dict.fromkeys(contact_ids))
    if not unique:
        raise ValidationError("choose at least one contact")
    if len(unique) > MAX_RECIPIENTS:
        raise ValidationError(f"a broadcast goes to at most {MAX_RECIPIENTS} contacts")
    return cleaned_name, text, chosen, unique


def check_change(broadcast: Broadcast) -> None:
    if broadcast.status != "draft":
        raise ConflictError(f"a broadcast that is {broadcast.status} cannot be changed")


def check_approval(broadcast: Broadcast, by: UUID) -> None:
    """Only a draft is approved, and never by the person who wrote or last changed it."""
    check_change(broadcast)
    if by in (broadcast.created_by, broadcast.updated_by):
        raise PermissionDeniedError("a second person approves a broadcast, not its writer")

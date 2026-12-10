"""Booking events: a confirmed meeting, as opposed to a click on the booking link.

A booking tool (any that can send a webhook) posts a small JSON body to the client's own
webhook address:

    {"event_id": "...", "invitee_email": "pat@example.com", "start_time": "2026-12-09T15:00:00Z"}

signed with the client's secret: header `X-Connect-Signature: t=<unix seconds>,v1=<hex>`
where `<hex>` is HMAC-SHA256 over `<t>.` followed by the exact body. A signature older or
newer than five minutes is refused, and an event id seen before changes nothing, so a
replayed request cannot book twice. No booking vendor is called.

Pure: no database, no web framework.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

SIGNATURE_HEADER = "X-Connect-Signature"
TOLERANCE = timedelta(minutes=5)
MAX_BODY = 16_384
MAX_EVENT_ID = 200
_EMAIL = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")

MeetingSource = Literal["webhook", "manual"]


class BookingRefused(ValueError):
    """The request is not a valid, signed booking event. The message is safe to show."""


@dataclass(frozen=True, slots=True)
class BookingEvent:
    event_id: str
    email: str
    starts_at: datetime | None


@dataclass(frozen=True, slots=True)
class Meeting:
    id: UUID
    tenant_id: UUID
    lead_id: UUID
    source: MeetingSource
    event_id: str
    starts_at: datetime | None
    created_at: datetime
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class BookingHook:
    created_at: datetime
    rotated_at: datetime


def signature(secret: str, timestamp: int, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify(secret: str, header: str, body: bytes, *, now: datetime) -> None:
    """Raise `BookingRefused` unless `header` signs `body` with `secret`, recently."""
    if not secret:
        raise BookingRefused("Booking events are not set up for this organization.")
    if len(body) > MAX_BODY:
        raise BookingRefused("The booking event is too large.")
    parts = dict(item.strip().split("=", 1) for item in header.split(",") if "=" in item.strip())
    try:
        timestamp = int(parts.get("t", ""))
    except ValueError:
        raise BookingRefused("The booking event is not signed.") from None
    given = parts.get("v1", "")
    if not given:
        raise BookingRefused("The booking event is not signed.")
    sent_at = datetime.fromtimestamp(timestamp, UTC)
    if abs(now - sent_at) > TOLERANCE:
        raise BookingRefused("The booking event's signature is too old.")
    if not hmac.compare_digest(signature(secret, timestamp, body), given.lower()):
        raise BookingRefused("The booking event's signature does not match.")


def parse_event(body: bytes) -> BookingEvent:
    try:
        found = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, ValueError:
        raise BookingRefused("The booking event is not JSON.") from None
    if not isinstance(found, dict):
        raise BookingRefused("The booking event is not a JSON object.")
    event_id = str(found.get("event_id", "")).strip()
    email = str(found.get("invitee_email", "")).strip().lower()
    if not event_id or len(event_id) > MAX_EVENT_ID:
        raise BookingRefused("The booking event has no event_id.")
    if not _EMAIL.match(email):
        raise BookingRefused("The booking event has no invitee_email.")
    starts_at: datetime | None = None
    start = found.get("start_time")
    if isinstance(start, str) and start.strip():
        try:
            starts_at = datetime.fromisoformat(start.strip().replace("Z", "+00:00"))
        except ValueError:
            raise BookingRefused("The booking event's start_time is not a date and time.") from None
        if starts_at.tzinfo is None:
            starts_at = starts_at.replace(tzinfo=UTC)
    return BookingEvent(event_id=event_id, email=email, starts_at=starts_at)


MEETING_REASON = "Meeting booked."

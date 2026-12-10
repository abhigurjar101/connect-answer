"""Texting conversations as people work them: one per contact, or per number for someone not
on file yet.

**Marks.** Each person marks a conversation for themselves: unread (to come back to it),
archived (out of the list until shown again) and favourite. A mark names the contact, or
for a number only its keyed fingerprint: the number itself is never kept for a mark.

**A number with no contact.** A person may answer a number that texted in, before it is
tied to a contact: only a reply (`transactional`), only while the number's last text came
in within `REPLY_DAYS`, and never after the number said STOP (unless it said START since).
A number that belongs to a contact is texted as that contact, through the consent gate.
A number that never texted in cannot be texted from here: add it to a contact, with their
consent, first.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from connect.modules.messaging.domain.messages import (
    Keywords,
    Message,
    keyword,
    phone_digits,
)
from connect.platform.common.errors import ValidationError

REPLY_DAYS = 30
MAX_MARKS_ASKED = 200


@dataclass(frozen=True, slots=True)
class ConversationMark:
    tenant_id: UUID
    user_id: UUID
    contact_id: UUID | None
    number: str
    """The number as the person's screen gave it; empty for a contact's conversation. Never
    stored: the store keeps a fingerprint and gives back the number it was asked for."""
    updated_at: datetime
    unread: bool = False
    archived: bool = False
    favourite: bool = False


def mark_target(contact_id: UUID | None, number: str) -> tuple[UUID | None, str]:
    """Exactly one of a contact or a number."""
    digits = phone_digits(number)
    if (contact_id is None) == (not digits):
        raise ValidationError("mark a contact's conversation or a number's, one of them")
    if contact_id is None and len(digits) != 10:
        raise ValidationError("enter a 10-digit number")
    return contact_id, number.strip() if contact_id is None else ""


def number_address(number: str) -> str:
    """A US number as it is texted: +1 and ten digits."""
    digits = phone_digits(number)
    if len(digits) != 10:
        raise ValidationError("enter a 10-digit mobile number")
    return f"+1{digits}"


def number_refusal(inbound: Sequence[Message], words: Keywords, now: datetime) -> str:
    """Why a number with no contact may not be answered now, or "" when it may. `inbound`
    is what came in from the number, newest first."""
    since = now - timedelta(days=REPLY_DAYS)
    texts = [
        m
        for m in inbound
        if m.channel == "text" and m.direction == "in" and (m.sent_at or m.created_at) >= since
    ]
    if not texts:
        return (
            f"this number has not texted you in the last {REPLY_DAYS} days: add it to a "
            "patient, with their consent, to text it"
        )
    ordered = sorted(texts, key=lambda m: m.sent_at or m.created_at, reverse=True)
    for message in ordered:
        said = keyword(message.body, words)
        if said == "stop":
            return "this number replied STOP: it gets no more texts until it says START"
        if said == "start":
            break
    return ""

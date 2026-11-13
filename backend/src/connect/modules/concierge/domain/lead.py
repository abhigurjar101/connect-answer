"""Contact details a visitor leaves for the team. Never patient information."""

from __future__ import annotations

import re
from dataclasses import dataclass

from connect.modules.concierge.domain.errors import ConciergeInputError

_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
_MIN_PHONE_DIGITS = 7


@dataclass(frozen=True, slots=True)
class Lead:
    name: str
    email: str
    phone: str
    company: str
    interest: str
    message: str


@dataclass(frozen=True, slots=True)
class CallDetails:
    name: str
    email: str
    phone: str
    company: str
    topic: str


def clean(value: object, limit: int) -> str:
    """Trim text and cut it to `limit`. Anything that is not text becomes empty."""
    return value.strip()[:limit] if isinstance(value, str) else ""


def is_email(value: str) -> bool:
    return _EMAIL.fullmatch(value) is not None


def validate_lead(
    *,
    name: object,
    email: object = "",
    phone: object = "",
    company: object = "",
    interest: object = "",
    message: object = "",
    require_email: bool = False,
) -> Lead:
    """A lead needs a name plus a valid email, or a phone number when email is optional."""
    lead = Lead(
        name=clean(name, 120),
        email=clean(email, 160),
        phone=clean(phone, 40),
        company=clean(company, 160),
        interest=clean(interest, 200),
        message=clean(message, 2000),
    )
    if not lead.name:
        raise ConciergeInputError("A name is required.")
    if lead.email and not is_email(lead.email):
        raise ConciergeInputError("That email address doesn't look valid.")
    if require_email and not lead.email:
        raise ConciergeInputError("A work email is required.")
    if not lead.email and sum(char.isdigit() for char in lead.phone) < _MIN_PHONE_DIGITS:
        raise ConciergeInputError("An email or phone number is required.")
    return lead


def validate_call_details(
    *,
    name: object,
    email: object,
    phone: object = "",
    company: object = "",
    topic: object = "",
) -> CallDetails:
    details = CallDetails(
        name=clean(name, 120),
        email=clean(email, 160),
        phone=clean(phone, 40),
        company=clean(company, 160),
        topic=clean(topic, 200),
    )
    if not details.name:
        raise ConciergeInputError("A name is required.")
    if not is_email(details.email):
        raise ConciergeInputError("A valid email is required to book a call.")
    return details

"""Rules for the website voice call: who may be called, and what they agreed to.

The consent wording is versioned. A request is accepted only for the version the
server publishes, so the words a visitor saw are the words on record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from connect.modules.concierge.domain.errors import ConciergeInputError
from connect.modules.concierge.domain.lead import clean

CONSENT_VERSION = "2026-11-13"
CONSENT_TEXT = (
    "I agree that Connect Answer's AI assistant may call me at this number, using an "
    "artificial voice, to talk about Connect Answer. The call may be recorded or "
    "transcribed. I don't have to agree to use this site or to buy anything."
)

PHONE_INVALID = "Enter a 10-digit US phone number, like (555) 123-4567."
CONSENT_REQUIRED = "Please tick the box to confirm you agree to the call."
CONSENT_OUT_OF_DATE = "This page is out of date. Please refresh it and try again."

# Toll-free and premium-rate codes can't take a call from the assistant.
_BLOCKED_AREA_CODES = frozenset({"800", "833", "844", "855", "866", "877", "888", "900", "976"})
_NAME_CHARACTERS = re.compile(r"[^A-Za-zÀ-ÿ' -]")


@dataclass(frozen=True, slots=True)
class VoiceCallRequest:
    """`phone` is E.164. `first_name` is empty when none was given."""

    phone: str
    first_name: str


def normalize_us_number(raw: object) -> str:
    """Return `+1XXXXXXXXXX`, or raise when this is not a callable US number."""
    text = clean(raw, 40)
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ConciergeInputError(PHONE_INVALID)
    area, exchange = digits[:3], digits[3:6]
    if (
        area[0] in "01"
        or exchange[0] in "01"
        or area[1:] == "11"
        or exchange[1:] == "11"
        or area in _BLOCKED_AREA_CODES
    ):
        raise ConciergeInputError(PHONE_INVALID)
    return f"+1{digits}"


def spoken_first_name(raw: object) -> str:
    """One first name that is safe to read aloud and to place in a greeting."""
    text = _NAME_CHARACTERS.sub("", clean(raw, 60)).strip(" -'")
    parts = text.split()
    return parts[0][:30] if parts else ""


def validate_voice_call(
    *,
    name: object,
    phone: object,
    consent: object,
    consent_version: object,
) -> VoiceCallRequest:
    if consent is not True:
        raise ConciergeInputError(CONSENT_REQUIRED)
    if consent_version != CONSENT_VERSION:
        raise ConciergeInputError(CONSENT_OUT_OF_DATE)
    return VoiceCallRequest(phone=normalize_us_number(phone), first_name=spoken_first_name(name))


def opening_line(first_name: str) -> str:
    """What the assistant says first. It states that it is an AI before anything else."""
    greeting = f"Hi {first_name}," if first_name else "Hi,"
    return (
        f"{greeting} this is the Connect Answer assistant. I'm an AI, and I'm calling because "
        "you asked for a call on our website. This call may be recorded. "
        "Is now still a good time?"
    )

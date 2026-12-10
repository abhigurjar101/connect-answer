"""How a patient, or a caregiver, signs in to the portal.

The person gives a phone number or an email address and the date of birth of the patient
(or of one of the patients they look after), and passes the CAPTCHA. When a patient with
that date of birth has that phone or email on file, or is linked to a responsible party or
guardian who has it, a six-digit code goes to it. The code works for ten minutes and five
tries. The answer is the same whether or not anything matched, so the page never tells a
stranger who is a patient.

An account is the phone or email itself: only a keyed fingerprint of it is kept. The
patients it may act for are worked out again at every sign-in from the contacts on file,
so a link removed by staff takes effect at the next sign-in. A session lasts 30 minutes
without use and 12 hours at most.

Limits, per phone or email: five codes an hour; five failures (no match or a wrong code)
in 30 minutes lock it for 30 minutes; fifteen in a day lock it for a day. Per caller
address: twenty codes and thirty failures an hour.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

AddressKind = Literal["text", "email"]
Outcome = Literal["sent", "no_match", "wrong_code", "captcha_failed", "signed_in"]
FAILURES: tuple[Outcome, ...] = ("no_match", "wrong_code")

CODE_DIGITS = 6
CODE_LIFE = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
MAX_CODE_TRIES = 5
MAX_SENDS_PER_HOUR = 5
LOCK_WINDOW = timedelta(minutes=30)
MAX_FAILURES_IN_WINDOW = 5
LOCK_TIME = timedelta(minutes=30)
MAX_FAILURES_IN_DAY = 15
DAY = timedelta(days=1)
CALLER_SENDS_PER_HOUR = 20
CALLER_FAILURES_PER_HOUR = 30
HOUR = timedelta(hours=1)
SESSION_IDLE = timedelta(minutes=30)
SESSION_LONGEST = timedelta(hours=12)
CAREGIVER_LINK_KINDS = frozenset({"RP", "GU"})
"""Contact link kinds whose linked person may act for the patient: responsible party and
guardian (codes of the `contact_link_kind` list)."""

SENT = (
    "If the details match our records, we sent a code. It works for 10 minutes."
    " Didn't get one? Check the details, or call the office."
)
LOCKED = "Too many tries. Please wait 30 minutes and try again, or call the office."
LOCKED_DAY = "Too many tries today. Please try again tomorrow, or call the office."
SLOW_DOWN = "Too many codes were asked for. Please wait and try again later."
WRONG_CODE = "That code is not right. Check it and try again."
CODE_DONE = "This code no longer works. Ask for a new one."
CAPTCHA = "Please confirm you are not a robot."
SESSION_ENDED = "Your session ended. Please sign in again."

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


def address_of(kind: str, value: str) -> tuple[AddressKind, str]:
    """The phone (10 digits) or the email (lower case) as compared and fingerprinted."""
    if kind == "text":
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        if len(digits) != 10:
            raise ValidationError("enter a 10-digit phone number")
        return "text", digits
    if kind == "email":
        text = value.strip().lower()
        if not _EMAIL.match(text) or len(text) > 254:
            raise ValidationError("enter an email address")
        return "email", text
    raise ValidationError("choose text or email")


def same_address(kind: AddressKind, wanted: str, on_file: str) -> bool:
    """Whether a value on file is this phone or email."""
    if not on_file:
        return False
    try:
        return address_of(kind, on_file) == (kind, wanted)
    except ValidationError:
        return False


def birth_date(value: str) -> str:
    """The date of birth as YYYY-MM-DD."""
    try:
        day = date.fromisoformat(value.strip())
    except ValueError as error:
        raise ValidationError("enter the date of birth") from error
    if day.year < 1900 or day > date.today():
        raise ValidationError("enter the date of birth")
    return day.isoformat()


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def code_hash(challenge_id: UUID, code: str) -> bytes:
    return hashlib.sha256(f"{challenge_id}:{code.strip()}".encode()).digest()


def masked(kind: AddressKind, address: str) -> str:
    """Where the code went, as the page shows it: the last two digits, or the first letter
    and the domain."""
    if kind == "text":
        return f"(***) ***-**{address[-2:]}"
    name, _, domain = address.partition("@")
    return f"{name[:1]}***@{domain}"


@dataclass(frozen=True, slots=True)
class Challenge:
    """One code sent: who it may sign in as, and how many tries are left."""

    id: UUID
    tenant_id: UUID
    address_kind: AddressKind
    address_lookup: bytes
    code_hash: bytes
    contact_ids: tuple[UUID, ...]
    """The patients the person may act for. Empty when nothing matched: the code is then
    never sent, and every try is wrong."""
    created_at: datetime
    expires_at: datetime
    sent_at: datetime
    send_count: int = 1
    tries: int = 0
    used_at: datetime | None = None
    link_id: UUID | None = None
    """The invitation link it came from, used when the code is right."""

    def usable(self, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at and self.tries < MAX_CODE_TRIES


@dataclass(frozen=True, slots=True)
class Account:
    """A phone or email that signed in. No name, no password, no role."""

    id: UUID
    tenant_id: UUID
    address_kind: AddressKind
    address_lookup: bytes
    created_at: datetime
    last_sign_in_at: datetime


@dataclass(frozen=True, slots=True)
class Session:
    id: UUID
    tenant_id: UUID
    account_id: UUID
    token_hash: bytes
    contact_ids: tuple[UUID, ...]
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    """The longest it may last."""
    contact_id: UUID | None = None
    """The patient the person is acting for now. None until they choose, when there are
    several."""
    ended_at: datetime | None = None

    def alive(self, now: datetime) -> bool:
        return (
            self.ended_at is None
            and now < self.expires_at
            and now - self.last_seen_at < SESSION_IDLE
        )


@dataclass(frozen=True, slots=True)
class Counts:
    """Recent sign-in events of one phone or email, and of one caller address."""

    sends_hour: int = 0
    failures_window: int = 0
    failures_day: int = 0
    last_failure: datetime | None = None
    first_failure_day: datetime | None = None
    caller_sends_hour: int = 0
    caller_failures_hour: int = 0


def lock_reason(counts: Counts, now: datetime) -> str:
    """Why this phone or email may not try now, or ""."""
    if counts.failures_day >= MAX_FAILURES_IN_DAY:
        return LOCKED_DAY
    if (
        counts.failures_window >= MAX_FAILURES_IN_WINDOW
        and counts.last_failure is not None
        and now - counts.last_failure < LOCK_TIME
    ):
        return LOCKED
    if counts.caller_failures_hour >= CALLER_FAILURES_PER_HOUR:
        return LOCKED
    return ""


def send_refusal(counts: Counts, now: datetime) -> str:
    """Why no code may be sent now, or ""."""
    locked = lock_reason(counts, now)
    if locked:
        return locked
    if counts.sends_hour >= MAX_SENDS_PER_HOUR or counts.caller_sends_hour >= (
        CALLER_SENDS_PER_HOUR
    ):
        return SLOW_DOWN
    return ""


def chosen(contact_ids: Sequence[UUID], contact_id: UUID | None) -> UUID | None:
    """The patient a new session acts for: the only one, else nobody until they choose."""
    if contact_id is not None and contact_id in contact_ids:
        return contact_id
    return contact_ids[0] if len(contact_ids) == 1 else None

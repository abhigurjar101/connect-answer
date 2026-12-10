"""The portal for outside professionals: doctors, and the people of a facility or a lab.

A professional is never staff and never a patient. The organization's people add a
**member**: a doctor of the directory, or a named person at a facility or lab of the
directory, with the email and mobile phone the code may go to (sealed, with a keyed
fingerprint). A member signs in with that phone or email, the CAPTCHA and a six-digit
code, the same limits as the patient portal. A session lasts 30 minutes without use and
12 hours at most.

A doctor signs paperwork with a **signing PIN** of six digits, chosen after the first
sign-in and asked again at every signature. Five wrong PINs stop signing for 30 minutes.
A forgotten PIN is set again after a one-time code to the member's own phone or email.

What a doctor sees: the paperwork the organization sent for their signature, the orders
they prescribed (by NPI), the patients on those orders, the devices' compliance and the
documents the organization chose. What a facility or lab sees: the orders the
organization shared with its place, their documents, and a way to send a result back.

Nothing here is ever a direct change of a record: a doctor's own details are a request a
person approves, and a declined signature or a result sent back raises a "Needs you" item.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

ProKind = Literal["doctor", "facility"]
PRO_KINDS: tuple[ProKind, ...] = get_args(ProKind)
PRO_KIND_LABEL: dict[ProKind, str] = {"doctor": "Doctor", "facility": "Facility or lab"}

SignStatus = Literal["waiting", "signed", "declined", "withdrawn"]
SIGN_STATUSES: tuple[SignStatus, ...] = get_args(SignStatus)
SIGN_STATUS_LABEL: dict[SignStatus, str] = {
    "waiting": "Waiting for the doctor",
    "signed": "Signed",
    "declined": "Declined",
    "withdrawn": "Withdrawn",
}

ProRequestStatus = Literal["pending", "approved", "declined", "withdrawn"]
ChallengePurpose = Literal["sign_in", "pin_reset"]

PIN_DIGITS = 6
MAX_PIN_FAILURES = 5
PIN_LOCK = timedelta(minutes=30)
MAX_NAME = 120
MAX_REASON = 500
MAX_NOTE = 500
MAX_BATCH = 50
"""Papers one signature may sign at once."""
MAX_UPLOAD = 20 * 1024 * 1024

PIN_WRONG = "That PIN is not right."
PIN_LOCKED = "Too many wrong PINs. Signing is stopped for 30 minutes."
PIN_NEEDED = "Choose your signing PIN first."
NOT_A_DOCTOR = "Only a doctor signs paperwork here."

PRO_INVITE = "pro.invite"
"""The purpose of the secure link a professional's invitation carries."""
INVITE_RECORD = "pro_member"

PROFILE_FIELDS: dict[str, str] = {
    "phone": "Office phone",
    "fax": "Office fax",
    "email": "Email",
    "line1": "Street address",
    "line2": "Suite",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
    "practice_name": "Practice",
    "note": "Anything else",
}
"""What a doctor may ask to change about themselves. The name and NPI are the office's."""

_DIGITS = re.compile(r"^\d+$")
_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^\d{5}(-\d{4})?$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

NEEDS_YOU_DECLINED = "pro_signature_declined"
NEEDS_YOU_RESULT = "pro_result_received"
NEEDS_YOU_PROFILE = "pro_profile_request"
RECORD_SIGN = "pro_sign_request"
RECORD_SHARE = "pro_share"
RECORD_PROFILE = "pro_profile_request"


def clean_name(value: str) -> str:
    text = " ".join(value.split())
    if len(text) < 2:
        raise ValidationError("give the member's name")
    if len(text) > MAX_NAME:
        raise ValidationError(f"keep the name under {MAX_NAME} characters")
    return text


def clean_pin(value: str) -> str:
    text = value.strip()
    if len(text) != PIN_DIGITS or not _DIGITS.match(text):
        raise ValidationError(f"the PIN is {PIN_DIGITS} digits")
    if len(set(text)) == 1 or text in "0123456789" or text in "9876543210":
        raise ValidationError("choose a PIN that is not all one digit or a run of digits")
    return text


def pin_hash(pin: str, salt: bytes | None = None) -> str:
    """`scrypt$<salt hex>$<hash hex>`: a slow hash, so a copy of the table opens nothing."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def pin_matches(pin: str, stored: str) -> bool:
    try:
        scheme, salt_hex, _digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    return hmac.compare_digest(pin_hash(pin.strip(), bytes.fromhex(salt_hex)), stored)


def clean_reason(value: str, *, needed: bool, what: str = "the reason") -> str:
    text = " ".join(value.split())
    if needed and not text:
        raise ValidationError(f"give {what}")
    if len(text) > MAX_REASON:
        raise ValidationError(f"keep {what} under {MAX_REASON} characters")
    return text


def clean_profile(values: dict[str, str]) -> dict[str, str]:
    """A doctor's asked-for changes, trimmed and checked. At least one is needed."""
    cleaned: dict[str, str] = {}
    for name, raw in values.items():
        if name not in PROFILE_FIELDS:
            raise ValidationError(f"{name} cannot be changed here")
        text = " ".join(str(raw).split())
        if not text:
            continue
        if len(text) > 200:
            raise ValidationError(f"{PROFILE_FIELDS[name]} is too long")
        cleaned[name] = text
    if not cleaned:
        raise ValidationError("fill in what changed")
    if "state" in cleaned:
        cleaned["state"] = cleaned["state"].upper()
        if not _STATE.match(cleaned["state"]):
            raise ValidationError("enter the state as two letters, such as TX")
    if "zip" in cleaned and not _ZIP.match(cleaned["zip"]):
        raise ValidationError("enter a 5-digit ZIP code")
    if "email" in cleaned:
        cleaned["email"] = cleaned["email"].lower()
        if not _EMAIL.match(cleaned["email"]):
            raise ValidationError("enter an email address")
    for name in ("phone", "fax"):
        if name in cleaned:
            digits = "".join(c for c in cleaned[name] if c.isdigit())
            if len(digits) == 11 and digits.startswith("1"):
                digits = digits[1:]
            if len(digits) != 10:
                raise ValidationError(f"enter the {PROFILE_FIELDS[name].lower()} as 10 digits")
            cleaned[name] = digits
    return cleaned


def directory_key(npi: str, kind: str, address: str) -> str:
    """The key of a doctor in the platform's index of organizations: a SHA-256 of the NPI
    and a phone or email the doctor proved they hold. No name, no PHI, and the same doctor
    in two organizations has the same key only when both say the same NPI and address."""
    return hashlib.sha256(f"connect.pro:{npi}:{kind}:{address}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Member:
    """One outside professional who may sign in."""

    id: UUID
    tenant_id: UUID
    kind: ProKind
    directory_id: UUID
    """The directory person (a doctor) or place (a facility or lab)."""
    name: str
    created_at: datetime
    updated_at: datetime
    email: str = ""
    """Sealed where it is stored."""
    mobile: str = ""
    """Ten digits. Sealed where it is stored."""
    npi: str = ""
    """A doctor's NPI, copied from the directory when the member is saved."""
    enabled: bool = True
    pin_hash: str = ""
    pin_set_at: datetime | None = None
    pin_failures: int = 0
    pin_locked_until: datetime | None = None
    last_sign_in_at: datetime | None = None
    created_by: UUID | None = None
    updated_by: UUID | None = None

    @property
    def has_pin(self) -> bool:
        return bool(self.pin_hash)

    def pin_locked(self, now: datetime) -> bool:
        return self.pin_locked_until is not None and now < self.pin_locked_until


@dataclass(frozen=True, slots=True)
class ProChallenge:
    id: UUID
    tenant_id: UUID
    purpose: ChallengePurpose
    address_kind: str
    address_lookup: bytes
    code_hash: bytes
    created_at: datetime
    expires_at: datetime
    sent_at: datetime
    member_id: UUID | None = None
    """None when nothing matched: the code is then never sent, and every try is wrong."""
    send_count: int = 1
    tries: int = 0
    used_at: datetime | None = None
    link_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ProSession:
    id: UUID
    tenant_id: UUID
    member_id: UUID
    token_hash: bytes
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    directory_key: str = ""
    """For a doctor: the key of the platform's index of organizations, from the address
    the code went to. Empty for a facility."""
    ended_at: datetime | None = None

    def alive(self, now: datetime, idle: timedelta) -> bool:
        return self.ended_at is None and now < self.expires_at and now - self.last_seen_at < idle


@dataclass(frozen=True, slots=True)
class SignRequest:
    """A paper of an order sent to a doctor's portal for their signature."""

    id: UUID
    tenant_id: UUID
    doctor_id: UUID
    """The directory person."""
    order_id: UUID
    paper_id: UUID
    document_id: UUID
    """The draft the doctor reads and signs."""
    status: SignStatus
    sent_at: datetime
    sent_by: UUID | None = None
    note: str = ""
    """What the office says to the doctor."""
    decided_at: datetime | None = None
    signed_by_member: UUID | None = None
    signed_document_id: UUID | None = None
    reason: str = ""
    """Why the doctor declined, or why staff withdrew it."""
    work_item_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Share:
    """An order the organization shared with a facility or lab."""

    id: UUID
    tenant_id: UUID
    place_id: UUID
    order_id: UUID
    shared_at: datetime
    shared_by: UUID | None = None
    note: str = ""
    withdrawn_at: datetime | None = None
    withdrawn_by: UUID | None = None
    held: str = ""
    """Never kept: on an answer to a share that was not made, why it waits for a person
    (the organization's recipient check)."""

    @property
    def live(self) -> bool:
        return self.withdrawn_at is None


@dataclass(frozen=True, slots=True)
class ProfileRequest:
    id: UUID
    tenant_id: UUID
    member_id: UUID
    doctor_id: UUID
    values: dict[str, str]
    status: ProRequestStatus
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    reason: str = ""
    work_item_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ProSettings:
    tenant_id: UUID
    doctor_document_kinds: tuple[str, ...] = ()
    """Document kinds (codes of `document_type`) a doctor sees on their orders, besides
    the paperwork they signed."""
    facility_document_kinds: tuple[str, ...] = ()
    """Document kinds a facility or lab sees on an order shared with it."""
    result_kind: str = ""
    """The kind a result sent back by a facility or lab is filed as. Empty: sending
    results is off."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Activity:
    """What an outside professional did: kept for the organization to see."""

    tenant_id: UUID
    member_id: UUID
    action: str
    at: datetime
    record_type: str = ""
    record_id: UUID | None = None


def check_decided(status: str) -> None:
    if status != "pending":
        raise ValidationError("this request was decided already")

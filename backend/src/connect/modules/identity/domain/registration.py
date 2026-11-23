"""Rules for the sign-up form: password strength, name, phone, and accepted terms."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

# Bump this when the Terms of Service or the Privacy Policy change. The version a person
# accepted is stored on their account.
TERMS_VERSION = "2026-11-16"

PASSWORD_MIN = 12
PASSWORD_MAX = 128
_PHONE_JUNK = re.compile(r"[\s().\-]")


def validate_password(password: str, *, email: str) -> str:
    """At least 12 characters with an upper-case letter, a lower-case letter, and a number."""
    if len(password) < PASSWORD_MIN:
        raise ValidationError(f"password must be at least {PASSWORD_MIN} characters")
    if len(password) > PASSWORD_MAX:
        raise ValidationError(f"password must be at most {PASSWORD_MAX} characters")
    if not any(character.isupper() for character in password):
        raise ValidationError("password needs an upper-case letter")
    if not any(character.islower() for character in password):
        raise ValidationError("password needs a lower-case letter")
    if not any(character.isdigit() for character in password):
        raise ValidationError("password needs a number")
    if email and password.lower() == email.lower():
        raise ValidationError("password must not be your email address")
    return password


def validate_full_name(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if not 2 <= len(cleaned) <= 120:
        raise ValidationError("enter your full name")
    return cleaned


def normalize_phone(raw: str) -> str:
    """Digits with a leading plus. A 10-digit number is taken as a US number."""
    stripped = _PHONE_JUNK.sub("", raw.strip())
    digits = stripped.removeprefix("+")
    if not digits.isdigit() or not 10 <= len(digits) <= 15:
        raise ValidationError("enter a valid phone number")
    if stripped.startswith("+"):
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    return f"+{digits}"


def require_terms(accepted: bool, version: str) -> str:
    if not accepted:
        raise ValidationError("accept the Terms of Service and Privacy Policy to register")
    if version != TERMS_VERSION:
        raise ValidationError("the terms have changed. Reload the page and try again")
    return version


@dataclass(frozen=True, slots=True)
class PendingRegistration:
    """A sign-up whose organization has no database yet (decision D34).

    It lives in the control plane until the owner verifies the address; the worker then
    creates the organization's database and the owner's account in it, and deletes this.
    """

    id: UUID
    tenant_id: UUID
    email: str
    full_name: str
    phone: str
    password_hash: str
    terms_version: str
    terms_accepted_at: datetime
    created_at: datetime
    verified_at: datetime | None = None
    verify_expires_at: datetime | None = None

    @property
    def is_verified(self) -> bool:
        return self.verified_at is not None

    def token_usable(self, *, now: datetime) -> bool:
        return (
            self.verified_at is None
            and self.verify_expires_at is not None
            and now < self.verify_expires_at
        )

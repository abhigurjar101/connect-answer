"""One-time sign-in codes sent by text message or email, and the organization's choices.

A code is six random digits. Only its hash is stored. It lasts ten minutes, takes at most
five wrong tries, and works once; asking for a new one retires the older one. A person may
ask for at most one code every 30 seconds and five an hour.

The organization chooses which ways are allowed (text, email); both are off until an
administrator turns them on. The same settings hold the digital PIN switch.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

CodeChannel = Literal["sms", "email"]
CodePurpose = Literal["sign_in", "setup", "turn_off"]
CHANNELS: tuple[CodeChannel, ...] = ("sms", "email")

CODE_DIGITS = 6
CODE_LIFETIME = timedelta(minutes=10)
CODE_MAX_ATTEMPTS = 5
RESEND_GAP = timedelta(seconds=30)
HOURLY_LIMIT = 5

PIN_LOCKOUT_DEFAULT = 5
PIN_LOCKOUT_MIN = 3
PIN_LOCKOUT_MAX = 10


@dataclass(frozen=True, slots=True)
class SignInOptions:
    """Off by default: nothing is allowed until an administrator turns it on."""

    sms_codes: bool = False
    email_codes: bool = False
    digital_pin: bool = False
    pin_lockout: int = PIN_LOCKOUT_DEFAULT
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def allows(self, channel: str) -> bool:
        return (channel == "sms" and self.sms_codes) or (channel == "email" and self.email_codes)


def check_options(
    *, sms_codes: bool, email_codes: bool, digital_pin: bool, pin_lockout: int
) -> SignInOptions:
    if not PIN_LOCKOUT_MIN <= pin_lockout <= PIN_LOCKOUT_MAX:
        raise ValidationError(
            f"a PIN locks after {PIN_LOCKOUT_MIN} to {PIN_LOCKOUT_MAX} wrong tries"
        )
    return SignInOptions(
        sms_codes=sms_codes,
        email_codes=email_codes,
        digital_pin=digital_pin,
        pin_lockout=pin_lockout,
    )


def new_code() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(CODE_DIGITS))


def clean_code(raw: str) -> str:
    return "".join(character for character in raw if character.isdigit())


def looks_like_code(raw: str) -> bool:
    return len(clean_code(raw)) == CODE_DIGITS and len(raw.strip()) <= CODE_DIGITS + 2


_PHONE = re.compile(r"^\+[1-9][0-9]{7,14}$")


def clean_phone(raw: str) -> str:
    """A mobile number in E.164. Ten digits are taken as a US number."""
    kept = "".join(character for character in raw if character.isdigit() or character == "+")
    if not kept.startswith("+"):
        digits = kept
        if len(digits) == 10:
            kept = f"+1{digits}"
        elif len(digits) == 11 and digits.startswith("1"):
            kept = f"+{digits}"
    if not _PHONE.match(kept):
        raise ValidationError("enter a mobile number such as (555) 123-4567 or +44 7700 900123")
    return kept


def mask_phone(phone: str) -> str:
    return f"***-***-{phone[-4:]}" if len(phone) >= 4 else "***"


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    if not domain:
        return "***"
    return f"{name[:1]}***@{domain}"


def code_text(code: str) -> str:
    """The message itself: the code, how long it lasts, and a warning. No link."""
    return (
        f"Your Connect Answer code is {code}. It expires in 10 minutes. "
        "Never share it; we will never ask you for it."
    )

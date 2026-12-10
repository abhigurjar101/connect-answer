"""How an organization looks to its patients, and its short links (final parity).

Branding is a display name, one accent colour, a support email and phone and a welcome
line for the patient portal. A custom domain needs DNS and stays with staff.

A short link is a 7-letter code that opens one page of our own apps (`/p/...` or
`/app/...`), never another site, so it cannot be used to send people elsewhere. It can
expire and be switched off; it counts how often it was followed and nothing else.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")
_PHONE = re.compile(r"^[0-9+()\-. ]{7,25}$")
_TARGET = re.compile(r"^/(p|app)(/[A-Za-z0-9_\-.~%]+)*/?(\?[A-Za-z0-9_\-.~%=&]*)?$")
CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 7
_CODE = re.compile(rf"^[{CODE_LETTERS}]{{{CODE_LENGTH}}}$")
MAX_LINKS = 500
MAX_LINK_DAYS = 3650


@dataclass(frozen=True, slots=True)
class Branding:
    display_name: str = ""
    """Shown to patients instead of the legal name; empty keeps the legal name."""
    accent_color: str = ""
    """`#RRGGBB`, or empty for the product's own colour."""
    support_email: str = ""
    support_phone: str = ""
    portal_welcome: str = ""


def check_branding(branding: Branding) -> Branding:
    cleaned = replace(
        branding,
        display_name=" ".join(branding.display_name.split()),
        accent_color=branding.accent_color.strip().lower(),
        support_email=branding.support_email.strip().lower(),
        support_phone=branding.support_phone.strip(),
        portal_welcome=" ".join(branding.portal_welcome.split()),
    )
    if len(cleaned.display_name) > 120:
        raise ValidationError("keep the display name to 120 characters")
    if cleaned.accent_color and not _COLOR.match(cleaned.accent_color):
        raise ValidationError("give the colour as # and six hex digits, like #0b6bcb")
    if cleaned.support_email and not _EMAIL.match(cleaned.support_email):
        raise ValidationError("that support email does not look right")
    if cleaned.support_phone and not _PHONE.match(cleaned.support_phone):
        raise ValidationError("that support phone does not look right")
    if len(cleaned.portal_welcome) > 300:
        raise ValidationError("keep the welcome line to 300 characters")
    return cleaned


def contrast_ink(color: str) -> str:
    """Black or white text on the accent colour, whichever reads better (WCAG luminance)."""
    if not _COLOR.match(color):
        return "#ffffff"

    def channel(hex_pair: str) -> float:
        value = int(hex_pair, 16) / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    luminance = (
        0.2126 * channel(color[1:3]) + 0.7152 * channel(color[3:5]) + 0.0722 * channel(color[5:7])
    )
    return "#000000" if luminance > 0.179 else "#ffffff"


@dataclass(frozen=True, slots=True)
class ShortLink:
    tenant_id: UUID
    code: str
    target: str
    label: str
    created_by: UUID
    created_at: datetime
    expires_at: datetime | None = None
    disabled: bool = False
    uses: int = 0

    def works(self, now: datetime) -> bool:
        return not self.disabled and (self.expires_at is None or now < self.expires_at)


def check_target(target: str) -> str:
    cleaned = target.strip()
    if len(cleaned) > 500 or not _TARGET.match(cleaned) or "//" in cleaned or ".." in cleaned:
        raise ValidationError(
            "a short link opens a page of our own apps: start it with /p/ or /app/"
        )
    return cleaned


def check_code(code: str) -> str:
    cleaned = code.strip().lower()
    if not _CODE.match(cleaned):
        raise ValidationError("that is not a short link code")
    return cleaned


def new_code() -> str:
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))

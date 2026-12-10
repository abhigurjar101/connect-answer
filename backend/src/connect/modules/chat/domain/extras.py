"""Team chat's files, a group's picture, who is online now, and the website chat widget.
Pure rules; no framework."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES_AT_ONCE = 5
FILE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff", "text/plain"})
"""What `documents` keeps: a PDF, a picture or a text file."""
PICTURE_TYPES = frozenset({"image/png", "image/jpeg"})
MAX_PICTURE_BYTES = 2 * 1024 * 1024

ONLINE_FOR = timedelta(minutes=2)
"""A person is online while the app has said so within this long (it says so every minute
while a chat page is open)."""

MAX_ORIGINS = 10
MAX_GREETING = 300
CODE_MINUTES = 10
CODE_ATTEMPTS = 5
CODES_PER_HOUR = 3
"""Codes texted to one phone number within an hour, for one organization."""
WEBSITE_LINK_DAYS = 7

_PHONE = re.compile(r"^\+?1?\d{10}$")


def clean_file_name(name: str) -> str:
    cleaned = "".join(c for c in name.strip() if c.isprintable() and c not in '\\/:*?"<>|')
    cleaned = " ".join(cleaned.split())[:200]
    return cleaned or "file"


def check_file(data: bytes, content_type: str) -> None:
    if not data:
        raise ValidationError("the file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("a file is at most 25 MB")
    if content_type not in FILE_TYPES:
        raise ValidationError("share a PDF, a picture (PNG, JPEG or TIFF) or a text file")


def check_picture(data: bytes, content_type: str) -> None:
    if not data:
        raise ValidationError("the picture is empty")
    if len(data) > MAX_PICTURE_BYTES:
        raise ValidationError("a picture is at most 2 MB")
    if content_type not in PICTURE_TYPES:
        raise ValidationError("choose a PNG or JPEG picture")


def clean_origin(value: str) -> str:
    """A site the widget may be shown on, as the browser names it: `https://host[:port]`."""
    text = value.strip().rstrip("/").lower()
    parts = urlsplit(text)
    local = parts.hostname in ("localhost", "127.0.0.1")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValidationError(f"{value.strip()[:80]} is not a web address like https://example.com")
    if parts.scheme == "http" and not local:
        raise ValidationError("the website must use https")
    if parts.path or parts.query or parts.fragment or parts.username:
        raise ValidationError("give only the site, like https://example.com, with no page")
    return f"{parts.scheme}://{parts.netloc}"


def clean_origins(values: list[str]) -> tuple[str, ...]:
    found = tuple(dict.fromkeys(clean_origin(v) for v in values if v.strip()))
    if len(found) > MAX_ORIGINS:
        raise ValidationError(f"at most {MAX_ORIGINS} websites")
    return found


def phone_digits(value: str) -> str:
    """A US number as ten digits, or a refusal."""
    digits = "".join(c for c in value if c.isdigit() or c == "+")
    if not _PHONE.match(digits):
        raise ValidationError("enter a mobile number with its area code")
    plain = digits.lstrip("+")
    return plain[-10:]


@dataclass(frozen=True, slots=True)
class ChatFile:
    id: UUID
    tenant_id: UUID
    channel_id: UUID
    post_id: UUID
    document_id: UUID
    name: str
    content_type: str
    size_bytes: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class WebsiteSettings:
    tenant_id: UUID
    enabled: bool = False
    """Off until an administrator switches it on."""
    origins: tuple[str, ...] = ()
    answerer_ids: frozenset[UUID] = field(default_factory=frozenset)
    greeting: str = ""
    text_check: bool = True
    """The visitor proves a mobile number with a texted code before the chat opens."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def shows_on(self, origin: str) -> bool:
        try:
            return self.enabled and clean_origin(origin) in self.origins
        except ValidationError:
            return False


@dataclass(frozen=True, slots=True)
class WebsiteCheck:
    id: UUID
    tenant_id: UUID
    name: str
    email: str
    phone_hash: bytes
    code_hash: bytes
    origin: str
    created_at: datetime
    expires_at: datetime
    attempts: int = 0
    verified_at: datetime | None = None
    channel_id: UUID | None = None

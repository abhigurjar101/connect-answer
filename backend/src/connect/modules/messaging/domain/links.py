"""A document sent by text as a secure download link.

A minimal signed link kept inside messaging until the shared secure-link service exists:
the link names the organization and one link record, expires, and is signed with a key
only the server holds (HMAC-SHA256), so it cannot be changed or made up. The record says
which document went to which contact, by whom, how often it was opened, and whether a
person took it back. The link opens the document's version in force while the document is
active; nothing else. When the shared service arrives (with its date of birth check),
`DocumentLink` moves there and the text names its link instead.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MIN_DAYS = 1
MAX_DAYS = 14
DEFAULT_DAYS = 3
RECORD_TYPE = "document"
SHARED_PURPOSE = "messaging.document"
SHARED_RECORD = "messaging_document_link"
"""How a document is named as the record of the message that carried its link."""


@dataclass(frozen=True, slots=True)
class DocumentLink:
    id: UUID
    tenant_id: UUID
    document_id: UUID
    contact_id: UUID
    created_at: datetime
    created_by: UUID
    expires_at: datetime
    message_id: UUID | None = None
    revoked_at: datetime | None = None
    revoked_by: UUID | None = None
    opened: int = 0
    last_opened_at: datetime | None = None
    shared_link_id: UUID | None = None
    """The shared secure link (purpose `messaging.document`) the text carries. None for a
    link sent before the move, which still opens by its signed token."""

    def usable(self, now: datetime) -> str:
        """Why the link no longer opens, or "" while it does."""
        if self.revoked_at is not None:
            return "this link was taken back"
        if now >= self.expires_at:
            return "this link has expired"
        return ""


def check_days(days: int) -> int:
    if isinstance(days, bool) or not MIN_DAYS <= days <= MAX_DAYS:
        raise ValidationError(f"a link works for {MIN_DAYS} to {MAX_DAYS} days")
    return days


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_link(key: bytes, link: DocumentLink) -> str:
    """The token in the link: the organization, the link and its end, signed."""
    payload = f"{link.tenant_id.hex}.{link.id.hex}.{int(link.expires_at.timestamp())}"
    mac = hmac.new(key, payload.encode(), hashlib.sha256).digest()
    return f"{_b64(payload.encode())}.{_b64(mac)}"


@dataclass(frozen=True, slots=True)
class LinkClaim:
    tenant_id: UUID
    link_id: UUID
    expires_at: datetime


def read_link(key: bytes, token: str) -> LinkClaim | None:
    """What a token names, or None when it was changed, made up or is not one."""
    try:
        body, mac = token.strip().split(".")
        payload = _unb64(body)
        expected = hmac.new(key, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(mac)):
            return None
        tenant, link, ends = payload.decode().split(".")
        return LinkClaim(
            tenant_id=UUID(hex=tenant),
            link_id=UUID(hex=link),
            expires_at=datetime.fromtimestamp(int(ends), tz=UTC),
        )
    except ValueError, UnicodeDecodeError:
        return None

"""The mailbox Sam sends from: Google Workspace or Microsoft 365 / Outlook.

Google: a customer makes their own Google Cloud OAuth client and gives Sam its client
id and secret. Then someone signs in with the mailbox's Google account and approves.

Microsoft: someone signs in with Microsoft and approves our app. It sends from their own
mailbox, or from a shared mailbox (such as sam@company.com) they have "Send As" on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

# `app_saved`: the client id and secret are saved, nobody has signed in yet.
# `connected`: signed in, and Sam can send.
# `needs_reconnect`: the provider stopped accepting the sign-in. Someone must sign in again.
# `needs_it_setup`: signed in, but not allowed to send as the shared mailbox yet.
MailboxState = Literal["app_saved", "connected", "needs_reconnect", "needs_it_setup"]
Provider = Literal["google", "microsoft"]
# `own`: the signed-in person's mailbox. `shared`: a shared mailbox they send as.
MailboxType = Literal["own", "shared"]

# Personal Outlook.com and Hotmail addresses are watched closely for bulk mail, so Sam
# sends fewer from them.
PERSONAL_DAILY_CAP = 100
_ADDRESS = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")

_CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]+\.apps\.googleusercontent\.com$")
_NO_SPACE = re.compile(r"^\S+$")


def clean_client_id(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) > 200 or not _CLIENT_ID.match(cleaned):
        raise ValidationError(
            "That doesn't look like a Google client ID. It ends in .apps.googleusercontent.com"
        )
    return cleaned


def clean_shared_address(value: str) -> str:
    cleaned = value.strip().lower()
    if not _ADDRESS.match(cleaned):
        raise ValidationError("enter the shared mailbox's email address, such as sam@company.com")
    return cleaned


def daily_cap_for(cap: int, *, personal: bool) -> int:
    """The daily limit Sam keeps to for this mailbox."""
    return min(cap, PERSONAL_DAILY_CAP) if personal else cap


def clean_client_secret(value: str) -> str:
    cleaned = value.strip()
    if not 8 <= len(cleaned) <= 200 or not _NO_SPACE.match(cleaned):
        raise ValidationError(
            "That doesn't look like a client secret. Copy it from your Google Cloud project "
            "without spaces"
        )
    return cleaned


# Several mailboxes (campaigns Phase 6)

# The key of the organization's first mailbox, where a mailbox is named by text (a
# campaign's `mailbox`, a health row). Every other mailbox is named by its id.
DEFAULT_KEY = "default"
MAX_LABEL = 60
MAX_FROM_NAME = 80
MAX_SIGNATURE = 1000
MAX_MAILBOXES = 20
# The most one extra mailbox sends a day, as for the first mailbox's setting.
MAX_MAILBOX_CAP = 200


@dataclass(frozen=True, slots=True)
class ExtraMailbox:
    """A mailbox besides the first one. Its connection (provider, address, sign-in) is
    kept the same way as the first mailbox's; these are its own sending details."""

    id: UUID
    tenant_id: UUID
    label: str
    from_name: str
    signature: str
    daily_cap: int
    created_at: datetime


def mailbox_key(mailbox_id: UUID | None) -> str:
    return DEFAULT_KEY if mailbox_id is None else str(mailbox_id)


def mailbox_id_of(value: str) -> UUID | None:
    """The mailbox a campaign names: None for the first mailbox (empty, or the default
    key), else the extra mailbox's id. Anything unreadable is the first mailbox."""
    text = value.strip()
    if not text or text == DEFAULT_KEY:
        return None
    try:
        return UUID(text)
    except ValueError:
        return None


def clean_mailbox_details(
    *, label: str, from_name: str, signature: str, daily_cap: int
) -> tuple[str, str, str, int]:
    cleaned_label = " ".join(label.split())
    if not cleaned_label:
        raise ValidationError("give the mailbox a name, such as Sales team")
    if len(cleaned_label) > MAX_LABEL:
        raise ValidationError(f"a mailbox name is at most {MAX_LABEL} characters")
    name = " ".join(from_name.split())
    if len(name) > MAX_FROM_NAME:
        raise ValidationError(f"the From name is at most {MAX_FROM_NAME} characters")
    text = signature.replace("\r\n", "\n").strip()
    if len(text) > MAX_SIGNATURE:
        raise ValidationError(f"a signature is at most {MAX_SIGNATURE} characters")
    if not 1 <= daily_cap <= MAX_MAILBOX_CAP:
        raise ValidationError(f"emails a day must be between 1 and {MAX_MAILBOX_CAP}")
    return cleaned_label, name, text, daily_cap

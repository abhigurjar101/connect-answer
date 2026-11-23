"""The mailbox Sam sends from: Google Workspace or Microsoft 365 / Outlook.

Google: a customer makes their own Google Cloud OAuth client and gives Sam its client
id and secret. Then someone signs in with the mailbox's Google account and approves.

Microsoft: someone signs in with Microsoft and approves our app. It sends from their own
mailbox, or from a shared mailbox (such as sam@company.com) they have "Send As" on.
"""

from __future__ import annotations

import re
from typing import Literal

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

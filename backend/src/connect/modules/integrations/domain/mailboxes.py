"""The mailboxes an organization sets up for the product to read (final parity).

A mailbox is an address at the organization's Microsoft 365, a purpose (faxes that arrive
by email, intake mail such as referrals, lead email), an optional folder and an on/off
switch. It is read by the platform's own Microsoft app; no password or secret is ever typed
on the screen. Our staff set the app up and allow each mailbox for the organization; until
then the mailbox says "not set up". Each check keeps when it ran, how it went and, when it
failed, why in plain words.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

Purpose = Literal["fax", "intake", "leads"]
PURPOSES: dict[Purpose, str] = {
    "fax": "Faxes that arrive by email",
    "intake": "Intake mail, such as referrals",
    "leads": "Lead email",
}

CheckState = Literal["never", "ok", "failed", "not_set_up"]
CHECK_STATES: tuple[CheckState, ...] = ("never", "ok", "failed", "not_set_up")

MAX_MAILBOXES = 20
_ADDRESS = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


@dataclass(frozen=True, slots=True)
class Mailbox:
    id: UUID
    tenant_id: UUID
    purpose: Purpose
    address: str
    folder: str
    """Empty: the Inbox."""
    enabled: bool
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None
    checked_at: datetime | None = None
    check_state: CheckState = "never"
    check_problem: str = ""
    """Why the last check failed, in plain words. Never a secret or a message."""
    folders: tuple[str, ...] = ()
    """The folders the last good check found, to choose from."""
    switched_on_at: datetime | None = None
    """When it was last switched on. Only mail received after this is read."""
    read_through: datetime | None = None
    """The newest message already read, so the next look starts after it."""


def purpose_of(value: str) -> Purpose:
    for purpose in PURPOSES:
        if purpose == value:
            return purpose
    raise ValidationError("choose what the mailbox is for")


def state_of(value: str) -> CheckState:
    for state in CHECK_STATES:
        if state == value:
            return state
    return "never"


def clean_address(value: str) -> str:
    address = value.strip().lower()
    if len(address) > 254 or not _ADDRESS.match(address):
        raise ValidationError("enter the mailbox's email address, like faxes@yourcompany.com")
    return address


def clean_folder(value: str) -> str:
    folder = " ".join(value.split())
    if len(folder) > 200:
        raise ValidationError("keep the folder name under 200 characters")
    if folder.casefold() == "inbox":
        return ""
    return folder


NOT_SET_UP_APP = (
    "Not set up: the platform's Microsoft 365 app is not connected yet. Our staff connect it;"
    " nothing needs typing here."
)
NOT_SET_UP_ALLOWED = (
    "Not set up: our staff have not allowed this mailbox for your organization yet. Ask"
    " support to allow it."
)
REFUSED = (
    "Microsoft refused: the app may not read this mailbox. Your Microsoft 365 administrator"
    " must allow the app to read it."
)
UNREACHABLE = "Microsoft did not answer. We will try again at the next check."
NO_FOLDER = "The folder {folder} is not in this mailbox. Choose one of its folders."

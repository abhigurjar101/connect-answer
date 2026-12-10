"""An account (the relationship with one directory person or place), the people at it, the
activities with it, and the table of status moves.

An account names its directory record by kind and id; its name, address and numbers stay
in `directory`. Its status is prospect, active, dormant or lost. A person moves it along
the table below; losing an account and opening a lost one again need a reason. Every move
is a history line. An activity is written once and never changed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

AccountStatus = Literal["prospect", "active", "dormant", "lost"]
ACCOUNT_STATUSES: tuple[AccountStatus, ...] = get_args(AccountStatus)
MOVES: dict[AccountStatus, frozenset[AccountStatus]] = {
    "prospect": frozenset({"active", "lost"}),
    "active": frozenset({"dormant", "lost"}),
    "dormant": frozenset({"active", "lost"}),
    "lost": frozenset({"prospect"}),
}
"""The only status moves there are. A lost account opens again as a prospect."""

DirectoryKind = Literal["person", "place"]
DIRECTORY_KINDS: tuple[DirectoryKind, ...] = get_args(DirectoryKind)
Tier = Literal["a", "b", "c"]
TIERS: tuple[Tier, ...] = get_args(Tier)
ActivityKind = Literal["visit", "call", "email", "lunch", "drop_off", "note"]
ACTIVITY_KINDS: tuple[ActivityKind, ...] = get_args(ActivityKind)
Origin = Literal["person", "system"]
RecordSource = Literal["person", "legacy"]

MAX_REASON = 500
MAX_TERRITORY = 60
MAX_NAME = 120
MAX_ROLE = 60
MAX_OUTCOME = 500
MAX_NOTES = 4000
_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")
_PHONE = re.compile(r"^[0-9+() .\-]{7,25}$")


def _one_of[T: str](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{str(value)[:30]} is not {what}")


def account_status_of(value: object) -> AccountStatus:
    return _one_of(value, ACCOUNT_STATUSES, "an account status")


def directory_kind_of(value: object) -> DirectoryKind:
    return _one_of(value, DIRECTORY_KINDS, "a person or a place")


def tier_of(value: object) -> Tier:
    return _one_of(value, TIERS, "a tier (a, b or c)")


def activity_kind_of(value: object) -> ActivityKind:
    return _one_of(value, ACTIVITY_KINDS, "a kind of activity")


def clean_line(value: object, limit: int, what: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_email(value: object) -> str:
    text = str(value or "").strip().lower()
    if text and (len(text) > 254 or not _EMAIL.match(text)):
        raise ValidationError("that is not an email address")
    return text


def clean_phone(value: object) -> str:
    text = " ".join(str(value or "").split())
    if text and not _PHONE.match(text):
        raise ValidationError("that is not a phone number")
    return text


def clean_notes(value: object) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_NOTES:
        raise ValidationError(f"notes are at most {MAX_NOTES:,} characters")
    return text


@dataclass(frozen=True, slots=True)
class Account:
    id: UUID
    tenant_id: UUID
    directory_kind: DirectoryKind
    directory_id: UUID
    """The directory person or place (no foreign key)."""
    status: AccountStatus
    created_at: datetime
    updated_at: datetime
    owner_user_id: UUID | None = None
    """The sales rep: one of the organization's people."""
    territory: str = ""
    tier: Tier = "b"
    status_reason: str = ""
    quiet_alerted_at: datetime | None = None
    """When a "gone quiet" item was raised; cleared when referrals come again."""
    created_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class AccountContact:
    """A person at the account and their role there."""

    id: UUID
    tenant_id: UUID
    account_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    role: str = ""
    phone: str = ""
    email: str = ""
    directory_person_id: UUID | None = None
    """The directory person, when the contact is one (their referrals count for a place)."""
    active: bool = True
    source: RecordSource = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class Activity:
    """A visit, call, email, lunch, drop-off or note. Written once, never changed."""

    id: UUID
    tenant_id: UUID
    account_id: UUID
    kind: ActivityKind
    occurred_at: datetime
    created_at: datetime
    by_user: UUID | None = None
    outcome: str = ""
    notes: str = ""
    """Sealed where it is stored."""
    follow_up_on: date | None = None
    contact_id: UUID | None = None
    task_id: UUID | None = None
    """The work queue task made for the follow-up."""
    stop_id: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None


RecordKind = Literal["account", "visit_plan"]


@dataclass(frozen=True, slots=True)
class StatusMove:
    """One line of an account's or a visit plan's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    record_kind: RecordKind
    record_id: UUID
    from_status: str | None
    to_status: str
    at: datetime
    origin: Origin = "person"
    by_user: UUID | None = None
    reason: str = ""


def check_account_move(current: AccountStatus, to: AccountStatus, reason: str) -> str:
    """The reason, cleaned, when the move is in the table."""
    if to == current:
        raise ConflictError(f"the account is already {to}")
    if to not in MOVES[current]:
        raise ConflictError(f"an account that is {current} cannot be made {to}")
    cleaned = clean_line(reason, MAX_REASON, "a reason")
    if not cleaned and (to == "lost" or current == "lost"):
        raise ValidationError("say why")
    return cleaned

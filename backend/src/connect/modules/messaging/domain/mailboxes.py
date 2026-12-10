"""The organization's Microsoft 365 mailboxes in the app: which there are and who may use
each. The mail itself stays in Microsoft 365 and is never copied here.

A shared mailbox is used by the people listed on it; a personal one by its owner only.
Being an administrator does not open a mailbox: an administrator chooses the mailboxes and
their members, and reads one only when listed on it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

MailboxKind = Literal["shared", "personal"]
MailAction = Literal["send", "reply", "reply_all", "forward", "move", "delete", "read", "unread"]

MAX_RECIPIENTS = 50
MAX_FILES_BYTES = 3 * 1024 * 1024
"""What one message may carry in files: Microsoft takes a message with its files in one
request up to about 4 MB, and base64 adds a third."""
MAX_SUBJECT = 255
MAX_BODY = 100_000

_ADDRESS = re.compile(r"^[^@\s,;<>\"]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")


def clean_address(value: str) -> str:
    address = value.strip().lower()
    if not _ADDRESS.match(address):
        raise ValidationError(f"{value.strip()[:80] or 'An empty address'} is not an email address")
    return address


def clean_addresses(values: list[str] | tuple[str, ...], *, label: str) -> tuple[str, ...]:
    seen: list[str] = []
    for value in values:
        address = clean_address(value)
        if address not in seen:
            seen.append(address)
    if len(seen) > MAX_RECIPIENTS:
        raise ValidationError(f"{label} may have at most {MAX_RECIPIENTS} addresses")
    return tuple(seen)


@dataclass(frozen=True, slots=True)
class Mailbox:
    id: UUID
    tenant_id: UUID
    address: str
    display_name: str
    kind: MailboxKind
    owner_user_id: UUID | None
    member_ids: frozenset[UUID] = field(default_factory=frozenset)
    enabled: bool = True
    created_at: datetime | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None

    def may_use(self, user_id: UUID) -> bool:
        if not self.enabled:
            return False
        if self.kind == "personal":
            return self.owner_user_id == user_id
        return user_id in self.member_ids


def new_mailbox(
    *,
    id: UUID,
    tenant_id: UUID,
    address: str,
    display_name: str,
    kind: str,
    owner_user_id: UUID | None,
    member_ids: frozenset[UUID],
    at: datetime,
    by: UUID,
) -> Mailbox:
    if kind not in ("shared", "personal"):
        raise ValidationError("a mailbox is shared or personal")
    name = " ".join(display_name.split())[:120]
    if kind == "personal":
        if owner_user_id is None:
            raise ValidationError("a personal mailbox needs the person it belongs to")
        member_ids = frozenset()
    else:
        owner_user_id = None
    return Mailbox(
        id=id,
        tenant_id=tenant_id,
        address=clean_address(address),
        display_name=name or address.strip().lower(),
        kind=kind,  # type: ignore[arg-type]
        owner_user_id=owner_user_id,
        member_ids=member_ids,
        enabled=True,
        created_at=at,
        created_by=by,
        updated_at=at,
    )

"""Reading the organization's lead mailbox.

Each new email in the mailbox switched on for leads becomes one "Needs you" item: a person
reads it and decides what to do (add the account, open an opportunity, or close it). No
record is made from an email by itself. Only mail received after the mailbox was switched
on is read, and the newest message read is kept on the mailbox so the next look starts
after it. The email's sender, subject and preview go only into the item's sealed details;
the item's summary names the mailbox, not the person.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

import structlog

from connect.integrations.ports import FaxMail
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.mailboxes import Mailbox
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

MAX_MESSAGES = 200
"""Messages read in one look."""


class MailReader(Protocol):
    """A mailbox read through the mail port: every message, not only those with files."""

    def messages(self, *, after: datetime, limit: int, with_files: bool) -> Sequence[FaxMail]: ...


class MailOpener(Protocol):
    def open(self, tenant_id: UUID, mailbox: Mailbox) -> MailReader | None:
        """The mailbox to read, or None when the platform's app may not read it."""
        ...


class LeadNeedsYou(Protocol):
    async def lead_mail(self, tenant_id: UUID, mailbox: Mailbox, mail: FaxMail) -> None: ...


@dataclass(frozen=True, slots=True)
class LeadMailRead:
    raised: int = 0
    read: bool = False
    """Whether a lead mailbox was read at all (switched on and readable)."""


class LeadMailReader:
    def __init__(
        self,
        mailboxes: MailboxService,
        opener: MailOpener,
        needs_you: LeadNeedsYou,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._mailboxes = mailboxes
        self._opener = opener
        self._needs_you = needs_you
        self._now = now

    async def read(self, tenant_id: UUID) -> LeadMailRead:
        mailbox = await self._mailboxes.enabled_for(tenant_id, "leads")
        if mailbox is None or mailbox.switched_on_at is None:
            return LeadMailRead()
        reader = self._opener.open(tenant_id, mailbox)
        if reader is None:
            return LeadMailRead()
        since = max(mailbox.read_through or mailbox.switched_on_at, mailbox.switched_on_at)
        mails = await asyncio.to_thread(
            reader.messages, after=since, limit=MAX_MESSAGES, with_files=False
        )
        raised = 0
        newest: datetime | None = None
        for mail in sorted(mails, key=lambda item: item.received_at):
            if mail.received_at <= since:
                continue
            await self._needs_you.lead_mail(tenant_id, mailbox, mail)
            raised += 1
            newest = mail.received_at
        if newest is not None:
            await self._mailboxes.mark_read(tenant_id, mailbox.id, newest)
        if raised:
            _log.info("integrations.lead_mail_read", mailbox=str(mailbox.id), raised=raised)
        return LeadMailRead(raised=raised, read=True)

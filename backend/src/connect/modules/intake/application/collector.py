"""Collecting the faxes that arrive by email.

A fax service delivers each fax as an email with the document attached. The mailbox is read
for new messages, each attachment becomes a fax, and the fax goes through the same steps as
one a person adds by hand. The same attachment is never taken twice: not when the mailbox
is read again, and not when the same document is sent a second time. A document that is
not the same file but looks like a copy (same sender, pages and words) is kept and set
aside by the engine for a person; it is never dropped. The email's subject and body are
kept with the fax as its cover note.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.integrations.ports import (
    FaxAttachment,
    FaxInbox,
    FaxMail,
    FaxMarksHandled,
    OutsideSystemError,
)
from connect.modules.intake.application.engine import Checkpoint, Engine, isolated
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.case import FaxSource
from connect.modules.intake.domain.connections import Connections
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

# Messages a little older than the last look are asked for again, so one that arrived
# while the mailbox was being read is not missed. The duplicate check drops the repeats,
# and a message already taken is skipped before its files are downloaded.
OVERLAP = timedelta(minutes=10)
MAX_MESSAGES = 200
"""Messages read in one look. The mailbox is read page by page up to this many, so a busy
ten minutes does not hold the look at the same messages."""
MAX_BYTES = 25 * 1024 * 1024

_BY_TYPE = {
    "application/pdf": "application/pdf",
    "image/tiff": "image/tiff",
    "image/tif": "image/tiff",
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
}
_BY_ENDING = {
    ".pdf": "application/pdf",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain",
}
_NUMBER = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")


@dataclass(frozen=True, slots=True)
class Collected:
    received: int = 0
    duplicates: int = 0
    refused: int = 0
    """Messages from a sender that is not allowed."""
    ignored: int = 0
    """Attachments that are not a document: a logo, a signature image, an empty file."""


def document_type(attachment: FaxAttachment) -> str | None:
    """The kind of document an attachment is, or None when it is not one."""
    name = attachment.name.casefold()
    by_ending = next((kind for ending, kind in _BY_ENDING.items() if name.endswith(ending)), None)
    by_type = _BY_TYPE.get(attachment.content_type.split(";")[0].strip().casefold())
    return by_ending or by_type


def sender_allowed(address: str, allowed: Sequence[str]) -> bool:
    """Whether a fax may come from this address. An empty list accepts every sender: the
    mailbox is then expected to receive nothing but faxes."""
    if not allowed:
        return True
    address = address.strip().casefold()
    for entry in allowed:
        entry = entry.strip().casefold()
        if not entry:
            continue
        if entry.startswith("@"):
            if address.endswith(entry):
                return True
        elif address == entry:
            return True
    return False


def fax_number(subject: str) -> str:
    """The sending fax number, when the fax service puts it in the subject."""
    match = _NUMBER.search(subject)
    return "".join(match.groups()) if match else ""


def _mail_ref(mail: FaxMail) -> str:
    """A short fingerprint of a message for the log. Never its subject or sender."""
    return hashlib.sha256(mail.message_id.encode()).hexdigest()[:12]


class FaxCollector:
    def __init__(
        self, store: Store, engine: Engine, *, now: Callable[[], datetime] = utcnow
    ) -> None:
        self._store = store
        self._engine = engine
        self._now = now

    async def collect(
        self,
        tenant_id: UUID,
        inbox: FaxInbox,
        *,
        checkpoint: Checkpoint | None = None,
        vendor: Connections | None = None,
    ) -> Collected:
        """Take the new faxes from the mailbox. Only mail received after the fax mailbox
        was set is read: a client who has not saved the setting since it was added has no
        start time, and then nothing is collected until they save it.

        With `vendor` (a client whose fax route is eFax or Faxage) the inbox is the
        vendor's: faxes received after the route was chosen are read, every sender is
        taken (a fax number is not an email address), each is kept with source `fax`, and
        each taken fax is marked handled at the vendor when it can be.

        With a checkpoint (the background pass) each message is its own unit, and so is
        each order read from it. A message that fails is taken back and logged; the
        mailbox is read again from it next time, and the messages after it that were taken
        are skipped then as already seen."""
        agent = await self._store.agent(tenant_id)
        by_vendor = vendor is not None and vendor.vendor
        if agent is None or (not by_vendor and not agent.settings.fax_mailbox.strip()):
            return Collected()
        start = agent.settings.fax_start_at
        if vendor is not None and by_vendor:
            start = vendor.fax_started_at
        if start is None:
            return Collected()
        senders = () if by_vendor else agent.settings.fax_senders
        since = max((agent.inbox_checked_at or agent.hired_at) - OVERLAP, start)
        mails = await asyncio.to_thread(inbox.fetch, after=since, limit=MAX_MESSAGES)
        result = Collected()
        newest = agent.inbox_checked_at
        held = False
        opened: list[UUID] = []
        for mail in sorted(mails, key=lambda item: item.received_at):
            if mail.received_at < start:
                continue
            if not sender_allowed(mail.from_address, senders):
                result = replace(result, refused=result.refused + 1)
            elif await self._store.seen(tenant_id, (_mail_key(mail),)):
                # Taken on an earlier look: its files are not downloaded again.
                result = replace(result, duplicates=result.duplicates + 1)
            else:

                async def take(mail: FaxMail = mail) -> tuple[Collected, list[UUID]]:
                    return await self._take(
                        tenant_id, inbox, mail, source="fax" if by_vendor else "email"
                    )

                taken = await isolated(checkpoint, "fax_mail", _mail_ref(mail), take)
                if taken is None:
                    # Read again from here next time.
                    held = True
                    continue
                more, cases = taken
                opened.extend(cases)
                result = Collected(
                    received=result.received + more.received,
                    duplicates=result.duplicates + more.duplicates,
                    refused=result.refused,
                    ignored=result.ignored + more.ignored,
                )
            if not held and (newest is None or mail.received_at > newest):
                newest = mail.received_at
        if newest is not None and newest != agent.inbox_checked_at:
            current = await self._store.agent(tenant_id)
            if current is not None:
                await self._store.save_agent(replace(current, inbox_checked_at=newest))
        for case_id in opened:

            async def run(case_id: UUID = case_id) -> None:
                await self._engine.advance(tenant_id, case_id, checkpoint=checkpoint)

            # An order that fails here is still running: the pass picks it up again.
            await isolated(checkpoint, "case", case_id, run)
        return result

    async def collect_mailbox(
        self,
        tenant_id: UUID,
        inbox: FaxInbox,
        *,
        start: datetime,
        since: datetime | None,
        checkpoint: Checkpoint | None = None,
    ) -> tuple[Collected, datetime | None]:
        """Take the documents mailed to the mailbox the organization switched on for intake
        mail (Integrations, Mailboxes): every sender, mail received after `start` (when it
        was switched on), each kept with source `email` and sorted like a fax by email.

        The mailbox keeps its own place (`since`, the newest message read), so the fax
        mailbox's place is not moved. Returns what was taken and the newest message fully
        handled, for the caller to keep; a message that fails is read again next time."""
        if await self._store.agent(tenant_id) is None:
            return Collected(), None
        after = max((since or start) - OVERLAP, start)
        mails = await asyncio.to_thread(inbox.fetch, after=after, limit=MAX_MESSAGES)
        result = Collected()
        newest: datetime | None = None
        held = False
        opened: list[UUID] = []
        for mail in sorted(mails, key=lambda item: item.received_at):
            if mail.received_at < start:
                continue
            if await self._store.seen(tenant_id, (_mail_key(mail),)):
                result = replace(result, duplicates=result.duplicates + 1)
            else:

                async def take(mail: FaxMail = mail) -> tuple[Collected, list[UUID]]:
                    return await self._take(tenant_id, inbox, mail, source="email")

                taken = await isolated(checkpoint, "intake_mail", _mail_ref(mail), take)
                if taken is None:
                    held = True
                    continue
                more, cases = taken
                opened.extend(cases)
                result = Collected(
                    received=result.received + more.received,
                    duplicates=result.duplicates + more.duplicates,
                    refused=result.refused,
                    ignored=result.ignored + more.ignored,
                )
            if not held and (newest is None or mail.received_at > newest):
                newest = mail.received_at
        for case_id in opened:

            async def run(case_id: UUID = case_id) -> None:
                await self._engine.advance(tenant_id, case_id, checkpoint=checkpoint)

            await isolated(checkpoint, "case", case_id, run)
        return result, newest

    async def _take(
        self, tenant_id: UUID, inbox: FaxInbox, mail: FaxMail, *, source: FaxSource = "email"
    ) -> tuple[Collected, list[UUID]]:
        """Keep and sort every document attached to one message. The orders read from it
        are returned, to be moved on after."""
        number = fax_number(mail.subject)
        sender = f"{number} ({mail.from_address})" if number else mail.from_address
        attachments = mail.attachments or tuple(await asyncio.to_thread(inbox.files, mail))
        result = Collected()
        cases: list[UUID] = []
        last: UUID | None = None
        for attachment in attachments:
            kind = document_type(attachment)
            if kind is None or not attachment.data or len(attachment.data) > MAX_BYTES:
                result = replace(result, ignored=result.ignored + 1)
                continue
            keys = (
                f"m:{mail.message_id}:{attachment.id}",
                f"h:{hashlib.sha256(attachment.data).hexdigest()}",
            )
            if await self._store.seen(tenant_id, keys):
                result = replace(result, duplicates=result.duplicates + 1)
                continue
            fax = await self._engine.receive(
                tenant_id,
                data=attachment.data,
                content_type=kind,
                source=source,
                sender=sender,
                # The email's subject and body are the fax's cover note, sealed where kept.
                subject=mail.subject,
                cover_note=mail.body,
            )
            await self._store.mark_seen(tenant_id, keys, fax.id)
            last = fax.id
            cases.extend(case.id for case in await self._engine.sort(tenant_id, fax.id))
            result = replace(result, received=result.received + 1)
        if last is not None:
            # The whole message is taken: a later look skips it without downloading.
            await self._store.mark_seen(tenant_id, (_mail_key(mail),), last)
        if isinstance(inbox, FaxMarksHandled) and (last is not None or result.duplicates):
            # A fax vendor is told the fax is handled. Its failure never undoes the take:
            # the fax is kept, and the keys above stop a second one.
            try:
                await asyncio.to_thread(inbox.mark_handled, mail)
            except OutsideSystemError:
                _log.warning("intake.fax_not_marked", mail=_mail_ref(mail))
        return result, cases


def _mail_key(mail: FaxMail) -> str:
    return f"mail:{mail.message_id}"

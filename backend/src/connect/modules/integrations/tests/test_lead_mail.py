"""Reading the organization's lead mailbox: each new email after the mailbox was switched
on becomes one "Needs you" item for a person, the mailbox keeps its place, and a mailbox
that is off or may not be read is left alone. Fakes only; all names are invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from connect.integrations.ports import FaxMail
from connect.modules.integrations.application.lead_mail import LeadMailReader
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.mailboxes import Mailbox

TENANT = UUID("00000000-0000-0000-0000-00000000a001")
PERSON = UUID("00000000-0000-0000-0000-00000000b001")
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)


class Store:
    def __init__(self) -> None:
        self.rows: dict[UUID, Mailbox] = {}

    async def list(self, tenant_id: UUID) -> builtins.list[Mailbox]:
        return [m for m in self.rows.values() if m.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None:
        found = self.rows.get(mailbox_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save(self, mailbox: Mailbox) -> None:
        self.rows[mailbox.id] = mailbox


class Inbox:
    def __init__(self, mails: Sequence[FaxMail]) -> None:
        self.mails = list(mails)
        self.asked: list[tuple[datetime, bool]] = []

    def messages(self, *, after: datetime, limit: int, with_files: bool) -> list[FaxMail]:
        self.asked.append((after, with_files))
        newest_first = sorted(self.mails, key=lambda m: m.received_at, reverse=True)
        return [m for m in newest_first if m.received_at >= after][:limit]


@dataclass
class Opener:
    inbox: Inbox | None
    opened: list[str] = field(default_factory=list)

    def open(self, tenant_id: UUID, mailbox: Mailbox) -> Inbox | None:
        self.opened.append(mailbox.address)
        return self.inbox


@dataclass
class NeedsYou:
    raised: list[tuple[UUID, str]] = field(default_factory=list)

    async def lead_mail(self, tenant_id: UUID, mailbox: Mailbox, mail: FaxMail) -> None:
        self.raised.append((mailbox.id, mail.message_id))


def _mail(message_id: str, minutes: int) -> FaxMail:
    return FaxMail(
        message_id=message_id,
        from_address="someone@example.test",
        subject="A question about your service",
        received_at=NOW + timedelta(minutes=minutes),
        attachments=(),
        body="Hello, please call me back.",
    )


async def _switched_on(store: Store, *, purpose: str = "leads") -> tuple[MailboxService, Mailbox]:
    clock = [NOW]
    service = MailboxService(store, None, lambda _t, _a: True, now=lambda: clock[0])
    added = await service.add(
        TENANT, purpose=purpose, address="leads@example.test", folder="", by=PERSON
    )
    await store.save(replace(added, check_state="ok"))
    on = await service.switch(TENANT, added.id, enabled=True, by=PERSON)
    return service, on


async def test_each_new_lead_email_raises_one_item_and_the_place_is_kept() -> None:
    store = Store()
    service, mailbox = await _switched_on(store)
    assert mailbox.switched_on_at == NOW
    inbox = Inbox([_mail("before", -5), _mail("a", 2), _mail("b", 4)])
    needs_you = NeedsYou()
    reader = LeadMailReader(service, Opener(inbox), needs_you)

    first = await reader.read(TENANT)
    assert (first.raised, first.read) == (2, True)
    assert needs_you.raised == [(mailbox.id, "a"), (mailbox.id, "b")]
    assert inbox.asked[0] == (NOW, False)  # every message, not only those with files
    kept = await service.get(TENANT, mailbox.id)
    assert kept.read_through == NOW + timedelta(minutes=4)

    # Read again: nothing twice; only a newer message.
    inbox.mails.append(_mail("c", 6))
    again = await reader.read(TENANT)
    assert again.raised == 1
    assert needs_you.raised[-1] == (mailbox.id, "c")
    assert inbox.asked[1][0] == NOW + timedelta(minutes=4)


async def test_a_mailbox_that_is_off_or_cannot_be_read_is_left_alone() -> None:
    store = Store()
    service, mailbox = await _switched_on(store)
    needs_you = NeedsYou()
    unreadable = await LeadMailReader(service, Opener(None), needs_you).read(TENANT)
    assert (unreadable.raised, unreadable.read) == (0, False)

    await service.switch(TENANT, mailbox.id, enabled=False, by=PERSON)
    opener = Opener(Inbox([_mail("a", 2)]))
    off = await LeadMailReader(service, opener, needs_you).read(TENANT)
    assert (off.raised, off.read) == (0, False)
    assert opener.opened == []
    assert needs_you.raised == []


async def test_only_the_lead_mailbox_is_read() -> None:
    store = Store()
    service, _intake = await _switched_on(store, purpose="intake")
    opener = Opener(Inbox([_mail("a", 2)]))
    read = await LeadMailReader(service, opener, NeedsYou()).read(TENANT)
    assert read.read is False and opener.opened == []


async def test_switching_on_again_reads_only_what_arrives_after() -> None:
    store = Store()
    clock = [NOW]
    service = MailboxService(store, None, lambda _t, _a: True, now=lambda: clock[0])
    added = await service.add(
        TENANT, purpose="leads", address="leads@example.test", folder="", by=PERSON
    )
    await store.save(replace(added, check_state="ok"))
    await service.switch(TENANT, added.id, enabled=True, by=PERSON)
    await service.switch(TENANT, added.id, enabled=False, by=PERSON)
    clock[0] = NOW + timedelta(hours=1)
    on = await service.switch(TENANT, added.id, enabled=True, by=PERSON)
    assert on.switched_on_at == NOW + timedelta(hours=1)
    # Switching on a mailbox already on keeps its moment.
    clock[0] = NOW + timedelta(hours=2)
    still = await service.switch(TENANT, added.id, enabled=True, by=PERSON)
    assert still.switched_on_at == NOW + timedelta(hours=1)

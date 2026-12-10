"""Mail in the app: who may use which mailbox, the platform's list, and every action on the
local fake mailbox. No outside call."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.integrations.email.fake_staff_mailbox import FakeStaffMailbox
from connect.integrations.ports import MailFile
from connect.modules.messaging.application.mailboxes import MailboxService
from connect.modules.messaging.domain.mailboxes import MailAction, Mailbox
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-0000-4000-8000-000000000001")
ADMIN = UUID("22222222-0000-4000-8000-000000000001")
ANA = UUID("22222222-0000-4000-8000-000000000002")
BEN = UUID("22222222-0000-4000-8000-000000000003")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class FakeMailboxStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Mailbox] = {}
        self.actions: list[tuple[UUID, UUID, MailAction]] = []

    async def mailboxes(self, tenant_id: UUID) -> list[Mailbox]:
        return [m for m in self.rows.values() if m.tenant_id == tenant_id]

    async def mailbox(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None:
        found = self.rows.get(mailbox_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def by_address(self, tenant_id: UUID, address: str) -> Mailbox | None:
        return next(
            (m for m in self.rows.values() if m.tenant_id == tenant_id and m.address == address),
            None,
        )

    async def save(self, mailbox: Mailbox) -> None:
        self.rows[mailbox.id] = mailbox

    async def record(
        self, tenant_id: UUID, mailbox_id: UUID, user_id: UUID, action: MailAction, at: datetime
    ) -> None:
        self.actions.append((mailbox_id, user_id, action))


def _service(
    *, allowed: bool = True, mail: FakeStaffMailbox | None = None, connected: bool = True
) -> tuple[MailboxService, FakeMailboxStore, FakeStaffMailbox]:
    store = FakeMailboxStore()
    fake = mail or FakeStaffMailbox()
    service = MailboxService(
        store, fake if connected else None, allowed=lambda _t, _a: allowed, clock=lambda: NOW
    )
    return service, store, fake


async def _shared(service: MailboxService, members: list[UUID]) -> UUID:
    view = await service.add(
        TENANT,
        ADMIN,
        address="Office@Example.test",
        display_name="Front office",
        kind="shared",
        owner_user_id=None,
        member_ids=members,
    )
    return view.mailbox.id


async def test_only_members_and_owners_see_a_mailbox() -> None:
    service, _, _ = _service()
    shared = await _shared(service, [ANA])
    personal = await service.add(
        TENANT,
        ADMIN,
        address="ben@example.test",
        display_name="",
        kind="personal",
        owner_user_id=BEN,
        member_ids=[ANA],
    )
    assert personal.mailbox.member_ids == frozenset()
    assert [v.mailbox.id for v in await service.mine(TENANT, ANA)] == [shared]
    assert [v.mailbox.id for v in await service.mine(TENANT, BEN)] == [personal.mailbox.id]
    # Being the administrator who set it up does not open it.
    assert await service.mine(TENANT, ADMIN) == []
    with pytest.raises(NotFoundError):
        await service.folders(TENANT, ADMIN, shared)
    with pytest.raises(NotFoundError):
        await service.folders(TENANT, ANA, personal.mailbox.id)
    with pytest.raises(ConflictError):
        await _shared(service, [])


async def test_a_switched_off_mailbox_closes() -> None:
    service, _, _ = _service()
    shared = await _shared(service, [ANA])
    await service.change(TENANT, shared, enabled=False)
    assert await service.mine(TENANT, ANA) == []
    with pytest.raises(NotFoundError):
        await service.folders(TENANT, ANA, shared)


async def test_the_platform_list_and_the_setup_are_checked() -> None:
    service, _, _ = _service(allowed=False)
    shared = await _shared(service, [ANA])
    assert (await service.mine(TENANT, ANA))[0].usable is False
    with pytest.raises(PermissionDeniedError):
        await service.folders(TENANT, ANA, shared)

    service, _, _ = _service(connected=False)
    shared = await _shared(service, [ANA])
    assert service.connected is False
    with pytest.raises(ServiceUnavailableError, match="Microsoft 365"):
        await service.folders(TENANT, ANA, shared)


async def test_folders_messages_and_reading() -> None:
    service, store, _ = _service()
    shared = await _shared(service, [ANA])
    folders = await service.folders(TENANT, ANA, shared)
    inbox = next(f for f in folders if f.well_known == "inbox")
    assert (inbox.total, inbox.unread) == (2, 1)
    page = await service.messages(TENANT, ANA, shared, "inbox", limit=1)
    assert len(page.messages) == 1 and page.next_token
    following = await service.messages(TENANT, ANA, shared, "inbox", page_token=page.next_token)
    assert len(following.messages) == 1 and not following.next_token
    unread = await service.messages(TENANT, ANA, shared, "inbox", unread_only=True)
    assert len(unread.messages) == 1
    found = await service.message(TENANT, ANA, shared, unread.messages[0].id)
    assert found.read and found.cc and found.attachments
    file = await service.attachment(TENANT, ANA, shared, found.id, found.attachments[0].id)
    assert file.data
    folders = await service.folders(TENANT, ANA, shared)
    assert next(f for f in folders if f.well_known == "inbox").unread == 0
    searched = await service.messages(TENANT, ANA, shared, "inbox", search="delivery")
    assert [m.id for m in searched.messages] == [found.id]
    await service.mark_read(TENANT, ANA, shared, found.id, read=False)
    assert [a for _, _, a in store.actions] == ["unread"]


async def test_send_reply_forward_move_and_delete() -> None:
    service, store, fake = _service()
    shared = await _shared(service, [ANA])
    with pytest.raises(ValidationError):
        await service.send(TENANT, ANA, shared, to=["not an address"], subject="Hi", body="x")
    with pytest.raises(ValidationError):
        await service.send(TENANT, ANA, shared, to=[], subject="Hi", body="x")
    with pytest.raises(ValidationError, match="3 MB"):
        await service.send(
            TENANT,
            ANA,
            shared,
            to=["a@example.test"],
            subject="Big",
            body="",
            attachments=[MailFile("big.bin", "application/octet-stream", b"0" * 4_000_000)],
        )
    await service.send(
        TENANT,
        ANA,
        shared,
        to=["a@example.test"],
        cc=["b@example.test"],
        bcc=["c@example.test"],
        subject="Hello",
        body="A made-up note",
        attachments=[MailFile("note.txt", "text/plain", b"hello")],
    )
    sent = fake.sent[-1][1]
    assert (sent.to, sent.cc, sent.bcc) == (
        ("a@example.test",),
        ("b@example.test",),
        ("c@example.test",),
    )
    inbox = await service.messages(TENANT, ANA, shared, "inbox")
    first = inbox.messages[0].id
    await service.reply(TENANT, ANA, shared, first, body="Thanks", everyone=True)
    assert fake.sent[-1][1].subject.startswith("RE: ")
    assert "someone.else@example.test" in fake.sent[-1][1].cc
    await service.forward(TENANT, ANA, shared, first, to=["d@example.test"], body="FYI")
    assert fake.sent[-1][1].attachments  # the original's files go along
    archive = await service.move(TENANT, ANA, shared, first, "archive")
    assert (await service.message(TENANT, ANA, shared, archive)).folder_id == "archive"
    await service.delete(TENANT, ANA, shared, archive)
    deleted = await service.message(TENANT, ANA, shared, archive)
    assert deleted.folder_id == "deleteditems"  # never a hard delete
    assert [a for _, _, a in store.actions] == ["send", "reply_all", "forward", "move", "delete"]
    assert all(user == ANA for _, user, _ in store.actions)


async def test_changing_members_and_owner() -> None:
    service, store, _ = _service()
    shared = await _shared(service, [ANA])
    changed = await service.change(TENANT, shared, member_ids=[BEN], display_name="  Desk  ")
    assert changed.mailbox.member_ids == frozenset({BEN})
    assert changed.mailbox.display_name == "Desk"
    with pytest.raises(NotFoundError):
        await service.change(TENANT, uuid4(), enabled=True)
    store.rows[shared] = replace(store.rows[shared], tenant_id=uuid4())
    assert await service.mine(TENANT, BEN) == []

"""The organization's Microsoft 365 mailboxes used in the app (the classic Mail screen's
work): folders with their unread counts, a folder's messages, one message with its files,
writing, replying (to the sender or to everyone), forwarding, moving, deleting (to Deleted
Items) and marking read.

Every call checks that the person may use the mailbox (`Mailbox.may_use`) and that the
platform lets this organization use it through our Microsoft app (`allowed`). The mail
stays in Microsoft 365: nothing of a message is kept here. What a person did is kept as an
action (which mailbox, who, what, when), never with a subject, an address or a body.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.integrations.ports import (
    MailDraft,
    MailFile,
    MailFolder,
    MailMessage,
    MailPage,
    StaffMailbox,
)
from connect.modules.messaging.domain.mailboxes import (
    MAX_BODY,
    MAX_FILES_BYTES,
    MAX_SUBJECT,
    MailAction,
    Mailbox,
    clean_addresses,
    new_mailbox,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow


class MailboxStore(Protocol):
    async def mailboxes(self, tenant_id: UUID) -> list[Mailbox]: ...

    async def mailbox(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None: ...

    async def by_address(self, tenant_id: UUID, address: str) -> Mailbox | None: ...

    async def save(self, mailbox: Mailbox) -> None: ...

    async def record(
        self, tenant_id: UUID, mailbox_id: UUID, user_id: UUID, action: MailAction, at: datetime
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class MailboxView:
    mailbox: Mailbox
    usable: bool
    """The platform lets the organization use it through our Microsoft app."""


class MailboxService:
    def __init__(
        self,
        store: MailboxStore,
        mail: StaffMailbox | None,
        *,
        allowed: Callable[[UUID, str], bool],
        clock: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._mail = mail
        self._allowed = allowed
        self._clock = clock
        self._new_id = new_id

    @property
    def connected(self) -> bool:
        return self._mail is not None and self._mail.configured

    # ---- the mailboxes ------------------------------------------------------------------

    async def mine(self, tenant_id: UUID, user_id: UUID) -> list[MailboxView]:
        return [
            MailboxView(m, self._allowed(tenant_id, m.address))
            for m in await self._store.mailboxes(tenant_id)
            if m.may_use(user_id)
        ]

    async def all(self, tenant_id: UUID) -> list[MailboxView]:
        return [
            MailboxView(m, self._allowed(tenant_id, m.address))
            for m in await self._store.mailboxes(tenant_id)
        ]

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        address: str,
        display_name: str,
        kind: str,
        owner_user_id: UUID | None,
        member_ids: Sequence[UUID],
    ) -> MailboxView:
        mailbox = new_mailbox(
            id=self._new_id(),
            tenant_id=tenant_id,
            address=address,
            display_name=display_name,
            kind=kind,
            owner_user_id=owner_user_id,
            member_ids=frozenset(member_ids),
            at=self._clock(),
            by=by,
        )
        if await self._store.by_address(tenant_id, mailbox.address) is not None:
            raise ConflictError("that mailbox is already in the app")
        await self._store.save(mailbox)
        return MailboxView(mailbox, self._allowed(tenant_id, mailbox.address))

    async def change(
        self,
        tenant_id: UUID,
        mailbox_id: UUID,
        *,
        display_name: str | None = None,
        owner_user_id: UUID | None = None,
        member_ids: Sequence[UUID] | None = None,
        enabled: bool | None = None,
    ) -> MailboxView:
        mailbox = await self._store.mailbox(tenant_id, mailbox_id)
        if mailbox is None:
            raise NotFoundError("mailbox not found")
        changed = mailbox
        if display_name is not None:
            name = " ".join(display_name.split())[:120]
            changed = replace(changed, display_name=name or changed.address)
        if changed.kind == "personal" and owner_user_id is not None:
            changed = replace(changed, owner_user_id=owner_user_id)
        if changed.kind == "shared" and member_ids is not None:
            changed = replace(changed, member_ids=frozenset(member_ids))
        if enabled is not None:
            changed = replace(changed, enabled=enabled)
        changed = replace(changed, updated_at=self._clock())
        await self._store.save(changed)
        return MailboxView(changed, self._allowed(tenant_id, changed.address))

    # ---- reading ------------------------------------------------------------------------

    async def folders(self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID) -> list[MailFolder]:
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        return list(await asyncio.to_thread(mail.folders, box.address))

    async def messages(
        self,
        tenant_id: UUID,
        user_id: UUID,
        mailbox_id: UUID,
        folder_id: str,
        *,
        limit: int = 25,
        page_token: str = "",
        search: str = "",
        unread_only: bool = False,
    ) -> MailPage:
        if not folder_id.strip():
            raise ValidationError("choose a folder")
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        return await asyncio.to_thread(
            lambda: mail.messages(
                box.address,
                folder_id.strip(),
                limit=max(1, min(limit, 50)),
                page_token=page_token,
                search=search[:100],
                unread_only=unread_only,
            )
        )

    async def message(
        self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID, message_id: str
    ) -> MailMessage:
        """One message. Opening an unread message marks it read, as Outlook does."""
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        found = await asyncio.to_thread(mail.message, box.address, _id(message_id))
        if not found.read:
            await asyncio.to_thread(lambda: mail.mark_read(box.address, found.id, read=True))
            found = replace(found, read=True)
        return found

    async def attachment(
        self,
        tenant_id: UUID,
        user_id: UUID,
        mailbox_id: UUID,
        message_id: str,
        attachment_id: str,
    ) -> MailFile:
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        return await asyncio.to_thread(
            mail.attachment, box.address, _id(message_id), _id(attachment_id)
        )

    # ---- writing ------------------------------------------------------------------------

    async def send(
        self,
        tenant_id: UUID,
        user_id: UUID,
        mailbox_id: UUID,
        *,
        to: Sequence[str],
        cc: Sequence[str] = (),
        bcc: Sequence[str] = (),
        subject: str,
        body: str,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        draft = MailDraft(
            to=clean_addresses(tuple(to), label="To"),
            cc=clean_addresses(tuple(cc), label="Cc"),
            bcc=clean_addresses(tuple(bcc), label="Bcc"),
            subject=" ".join(subject.split())[:MAX_SUBJECT],
            body=_body(body),
            attachments=_files(attachments),
        )
        if not (draft.to or draft.cc or draft.bcc):
            raise ValidationError("add at least one address")
        if not draft.subject and not draft.body.strip():
            raise ValidationError("write a subject or a message")
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        await asyncio.to_thread(mail.send, box.address, draft)
        await self._did(box, user_id, "send")

    async def reply(
        self,
        tenant_id: UUID,
        user_id: UUID,
        mailbox_id: UUID,
        message_id: str,
        *,
        body: str,
        everyone: bool,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        text, files = _body(body), _files(attachments)
        await asyncio.to_thread(
            lambda: mail.reply(
                box.address, _id(message_id), body=text, everyone=everyone, attachments=files
            )
        )
        await self._did(box, user_id, "reply_all" if everyone else "reply")

    async def forward(
        self,
        tenant_id: UUID,
        user_id: UUID,
        mailbox_id: UUID,
        message_id: str,
        *,
        to: Sequence[str],
        body: str,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        addresses = clean_addresses(tuple(to), label="To")
        if not addresses:
            raise ValidationError("add at least one address")
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        text, files = _body(body), _files(attachments)
        await asyncio.to_thread(
            lambda: mail.forward(
                box.address, _id(message_id), to=addresses, body=text, attachments=files
            )
        )
        await self._did(box, user_id, "forward")

    async def move(
        self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID, message_id: str, folder_id: str
    ) -> str:
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        moved = await asyncio.to_thread(mail.move, box.address, _id(message_id), _id(folder_id))
        await self._did(box, user_id, "move")
        return moved

    async def delete(
        self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID, message_id: str
    ) -> None:
        """To Deleted Items, from where a person can move it back. Never a hard delete."""
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        await asyncio.to_thread(mail.delete, box.address, _id(message_id))
        await self._did(box, user_id, "delete")

    async def mark_read(
        self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID, message_id: str, *, read: bool
    ) -> None:
        mail, box = await self._open(tenant_id, user_id, mailbox_id)
        await asyncio.to_thread(lambda: mail.mark_read(box.address, _id(message_id), read=read))
        await self._did(box, user_id, "read" if read else "unread")

    # ---- plumbing -----------------------------------------------------------------------

    async def _open(
        self, tenant_id: UUID, user_id: UUID, mailbox_id: UUID
    ) -> tuple[StaffMailbox, Mailbox]:
        box = await self._store.mailbox(tenant_id, mailbox_id)
        if box is None or not box.may_use(user_id):
            # Another person's mailbox is answered as not found.
            raise NotFoundError("mailbox not found")
        if not self._allowed(tenant_id, box.address):
            raise PermissionDeniedError(
                "This mailbox is not switched on for the organization yet. Ask Connect Answer"
                " support to allow it."
            )
        if self._mail is None or not self._mail.configured:
            raise ServiceUnavailableError(
                "Mail is not set up yet: it needs the owner's Microsoft 365 mailbox access."
            )
        return self._mail, box

    async def _did(self, box: Mailbox, user_id: UUID, action: MailAction) -> None:
        await self._store.record(box.tenant_id, box.id, user_id, action, self._clock())


def _id(value: str) -> str:
    found = value.strip()
    if not found or len(found) > 512:
        raise ValidationError("that message or folder is not known")
    return found


def _body(value: str) -> str:
    if len(value) > MAX_BODY:
        raise ValidationError("the message is too long")
    return value


def _files(files: Sequence[MailFile]) -> tuple[MailFile, ...]:
    if sum(len(item.data) for item in files) > MAX_FILES_BYTES:
        raise ValidationError("the files are too large together: 3 MB at most")
    return tuple(files)

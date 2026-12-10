"""The organization's Microsoft 365 mailboxes over HTTP, shaped for the Mail screen (the new
one now, the classic one later): the mailboxes a person may use, a mailbox's folders with
unread counts, a folder's messages (a page at a time, searchable, unread only), one message
with To, Cc, Bcc and its files, a file, and writing, replying, replying to everyone,
forwarding, moving, deleting (to Deleted Items) and marking read or unread.

Using a mailbox needs `messaging.mailbox.use` (read to look, write to change anything) and
being its member (a personal mailbox: its owner). Choosing the mailboxes and their members
needs `messaging.mailbox.settings`. A message or a folder is named in the query or the
body, never in the path: Microsoft's ids may hold a slash. Files go both ways as base64,
3 MB at most for one message.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import (
    MailAddress,
    MailFile,
    MailFolder,
    MailMessage,
    MailSummary,
)
from connect.modules.messaging.api.permissions import (
    CHANGE_MAILBOXES,
    READ_MAILBOX,
    USE_MAILBOX,
)
from connect.modules.messaging.application.mailboxes import MailboxService, MailboxView
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/messaging/mailboxes", tags=["messaging"])


@dataclass(frozen=True, slots=True)
class MailboxRuntime:
    service: Callable[[AsyncSession], MailboxService]


@dataclass(frozen=True, slots=True)
class MailboxClient:
    tenant_id: UUID
    user_id: UUID
    mail: MailboxService


def get_mailbox_runtime(request: Request) -> MailboxRuntime:
    runtime = getattr(request.app.state, "mailboxes", None)
    if not isinstance(runtime, MailboxRuntime):
        raise ServiceUnavailableError("mail is not configured")
    return runtime


async def get_mailboxes(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[MailboxRuntime, Depends(get_mailbox_runtime)],
) -> AsyncIterator[MailboxClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use mail")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield MailboxClient(tenant_id, principal.user_id, runtime.service(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Mail = Annotated[MailboxClient, Depends(get_mailboxes)]


# ---- models -------------------------------------------------------------------------------


class MessagingMailboxModel(BaseModel):
    id: UUID
    address: str
    display_name: str
    kind: str
    owner_user_id: UUID | None
    member_ids: list[UUID]
    enabled: bool
    usable: bool
    """The platform lets the organization use this mailbox through our Microsoft app."""

    @classmethod
    def of(cls, view: MailboxView) -> MessagingMailboxModel:
        m = view.mailbox
        return cls(
            id=m.id,
            address=m.address,
            display_name=m.display_name,
            kind=m.kind,
            owner_user_id=m.owner_user_id,
            member_ids=sorted(m.member_ids, key=str),
            enabled=m.enabled,
            usable=view.usable,
        )


class MessagingMailboxesResponse(BaseModel):
    connected: bool
    """Mail is set up (the owner's Microsoft 365 mailbox access)."""
    mailboxes: list[MessagingMailboxModel]


class MessagingMailboxCreateRequest(BaseModel):
    address: str = Field(min_length=3, max_length=320)
    display_name: str = Field(default="", max_length=120)
    kind: Literal["shared", "personal"]
    owner_user_id: UUID | None = None
    member_ids: list[UUID] = Field(default_factory=list, max_length=500)


class MessagingMailboxChangeRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    owner_user_id: UUID | None = None
    member_ids: list[UUID] | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class MessagingMailFolderModel(BaseModel):
    id: str
    name: str
    unread: int
    total: int
    parent_id: str
    well_known: str

    @classmethod
    def of(cls, f: MailFolder) -> MessagingMailFolderModel:
        return cls(
            id=f.id,
            name=f.name,
            unread=f.unread,
            total=f.total,
            parent_id=f.parent_id,
            well_known=f.well_known,
        )


class MessagingMailFoldersResponse(BaseModel):
    folders: list[MessagingMailFolderModel]


class MessagingMailAddressModel(BaseModel):
    address: str
    name: str

    @classmethod
    def of(cls, a: MailAddress) -> MessagingMailAddressModel:
        return cls(address=a.address, name=a.name)


class MessagingMailSummaryModel(BaseModel):
    id: str
    subject: str
    sender: MessagingMailAddressModel
    received_at: datetime
    preview: str
    read: bool
    has_attachments: bool
    flagged: bool

    @classmethod
    def of(cls, m: MailSummary) -> MessagingMailSummaryModel:
        return cls(
            id=m.id,
            subject=m.subject,
            sender=MessagingMailAddressModel.of(m.sender),
            received_at=m.received_at,
            preview=m.preview,
            read=m.read,
            has_attachments=m.has_attachments,
            flagged=m.flagged,
        )


class MessagingMailListResponse(BaseModel):
    messages: list[MessagingMailSummaryModel]
    next_token: str
    """Give it back as `page_token` for the next page; empty on the last page."""


class MessagingMailFileInfoModel(BaseModel):
    id: str
    name: str
    content_type: str
    size: int


class MessagingMailMessageModel(BaseModel):
    id: str
    folder_id: str
    subject: str
    sender: MessagingMailAddressModel
    to: list[MessagingMailAddressModel]
    cc: list[MessagingMailAddressModel]
    bcc: list[MessagingMailAddressModel]
    received_at: datetime
    body: str
    """Plain text."""
    read: bool
    attachments: list[MessagingMailFileInfoModel]
    conversation_id: str

    @classmethod
    def of(cls, m: MailMessage) -> MessagingMailMessageModel:
        return cls(
            id=m.id,
            folder_id=m.folder_id,
            subject=m.subject,
            sender=MessagingMailAddressModel.of(m.sender),
            to=[MessagingMailAddressModel.of(a) for a in m.to],
            cc=[MessagingMailAddressModel.of(a) for a in m.cc],
            bcc=[MessagingMailAddressModel.of(a) for a in m.bcc],
            received_at=m.received_at,
            body=m.body,
            read=m.read,
            attachments=[
                MessagingMailFileInfoModel(
                    id=f.id, name=f.name, content_type=f.content_type, size=f.size
                )
                for f in m.attachments
            ],
            conversation_id=m.conversation_id,
        )


class MessagingMailFileModel(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=200)
    data: str = Field(max_length=40_000_000)
    """The file, base64."""


class MessagingMailSendRequest(BaseModel):
    to: list[str] = Field(default_factory=list, max_length=50)
    cc: list[str] = Field(default_factory=list, max_length=50)
    bcc: list[str] = Field(default_factory=list, max_length=50)
    subject: str = Field(default="", max_length=255)
    body: str = Field(default="", max_length=100_000)
    attachments: list[MessagingMailFileModel] = Field(default_factory=list, max_length=20)


class MessagingMailReplyRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)
    body: str = Field(default="", max_length=100_000)
    everyone: bool = False
    attachments: list[MessagingMailFileModel] = Field(default_factory=list, max_length=20)


class MessagingMailForwardRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)
    to: list[str] = Field(min_length=1, max_length=50)
    body: str = Field(default="", max_length=100_000)
    attachments: list[MessagingMailFileModel] = Field(default_factory=list, max_length=20)


class MessagingMailMoveRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)
    folder_id: str = Field(min_length=1, max_length=512)


class MessagingMailMovedResponse(BaseModel):
    id: str
    """The message's id in its new folder."""


class MessagingMailMessageRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)


class MessagingMailReadRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)
    read: bool


def _files(items: list[MessagingMailFileModel]) -> list[MailFile]:
    files: list[MailFile] = []
    for item in items:
        try:
            data = base64.b64decode(item.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError(f"{item.name} could not be read") from exc
        files.append(MailFile(item.name, item.content_type or "application/octet-stream", data))
    return files


# ---- the mailboxes ------------------------------------------------------------------------


@router.get("", **READ_MAILBOX)
async def my_mailboxes(tenant_id: UUID, mail: Mail) -> MessagingMailboxesResponse:
    """The mailboxes this person may use."""
    found = await mail.mail.mine(tenant_id, mail.user_id)
    return MessagingMailboxesResponse(
        connected=mail.mail.connected,
        mailboxes=[MessagingMailboxModel.of(v) for v in found],
    )


@router.get("/settings", **CHANGE_MAILBOXES)
async def all_mailboxes(tenant_id: UUID, mail: Mail) -> MessagingMailboxesResponse:
    """Every mailbox of the organization, for choosing members."""
    found = await mail.mail.all(tenant_id)
    return MessagingMailboxesResponse(
        connected=mail.mail.connected,
        mailboxes=[MessagingMailboxModel.of(v) for v in found],
    )


@router.post("/settings", status_code=201, **CHANGE_MAILBOXES)
async def add_mailbox(
    tenant_id: UUID, body: MessagingMailboxCreateRequest, mail: Mail
) -> MessagingMailboxModel:
    view = await mail.mail.add(
        tenant_id,
        mail.user_id,
        address=body.address,
        display_name=body.display_name,
        kind=body.kind,
        owner_user_id=body.owner_user_id,
        member_ids=body.member_ids,
    )
    return MessagingMailboxModel.of(view)


@router.patch("/settings/{mailbox_id}", **CHANGE_MAILBOXES)
async def change_mailbox(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailboxChangeRequest, mail: Mail
) -> MessagingMailboxModel:
    """Rename, change who may use it, or switch it off (it is never removed)."""
    view = await mail.mail.change(
        tenant_id,
        mailbox_id,
        display_name=body.display_name,
        owner_user_id=body.owner_user_id,
        member_ids=body.member_ids,
        enabled=body.enabled,
    )
    return MessagingMailboxModel.of(view)


# ---- reading ------------------------------------------------------------------------------


@router.get("/{mailbox_id}/folders", **READ_MAILBOX)
async def mailbox_folders(
    tenant_id: UUID, mailbox_id: UUID, mail: Mail
) -> MessagingMailFoldersResponse:
    found = await mail.mail.folders(tenant_id, mail.user_id, mailbox_id)
    return MessagingMailFoldersResponse(folders=[MessagingMailFolderModel.of(f) for f in found])


@router.get("/{mailbox_id}/messages", **READ_MAILBOX)
async def mailbox_messages(
    tenant_id: UUID,
    mailbox_id: UUID,
    mail: Mail,
    folder_id: Annotated[str, Query(min_length=1, max_length=512)],
    page_token: Annotated[str, Query(max_length=4000)] = "",
    search: Annotated[str, Query(max_length=100)] = "",
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
) -> MessagingMailListResponse:
    page = await mail.mail.messages(
        tenant_id,
        mail.user_id,
        mailbox_id,
        folder_id,
        limit=limit,
        page_token=page_token,
        search=search,
        unread_only=unread_only,
    )
    return MessagingMailListResponse(
        messages=[MessagingMailSummaryModel.of(m) for m in page.messages],
        next_token=page.next_token,
    )


@router.get("/{mailbox_id}/message", **READ_MAILBOX)
async def mailbox_message(
    tenant_id: UUID,
    mailbox_id: UUID,
    mail: Mail,
    message_id: Annotated[str, Query(min_length=1, max_length=512)],
) -> MessagingMailMessageModel:
    """One message. Opening an unread message marks it read."""
    found = await mail.mail.message(tenant_id, mail.user_id, mailbox_id, message_id)
    return MessagingMailMessageModel.of(found)


@router.get("/{mailbox_id}/attachment", **READ_MAILBOX)
async def mailbox_attachment(
    tenant_id: UUID,
    mailbox_id: UUID,
    mail: Mail,
    message_id: Annotated[str, Query(min_length=1, max_length=512)],
    attachment_id: Annotated[str, Query(min_length=1, max_length=512)],
) -> MessagingMailFileModel:
    """A message's file, base64, for the page to save (never to show)."""
    found = await mail.mail.attachment(
        tenant_id, mail.user_id, mailbox_id, message_id, attachment_id
    )
    return MessagingMailFileModel(
        name=found.name[:255] or "attachment",
        content_type=found.content_type[:200],
        data=base64.b64encode(found.data).decode("ascii"),
    )


# ---- writing ------------------------------------------------------------------------------


@router.post("/{mailbox_id}/send", status_code=204, **USE_MAILBOX)
async def mailbox_send(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailSendRequest, mail: Mail
) -> None:
    await mail.mail.send(
        tenant_id,
        mail.user_id,
        mailbox_id,
        to=body.to,
        cc=body.cc,
        bcc=body.bcc,
        subject=body.subject,
        body=body.body,
        attachments=_files(body.attachments),
    )


@router.post("/{mailbox_id}/reply", status_code=204, **USE_MAILBOX)
async def mailbox_reply(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailReplyRequest, mail: Mail
) -> None:
    """Reply to the sender, or to everyone (`everyone`)."""
    await mail.mail.reply(
        tenant_id,
        mail.user_id,
        mailbox_id,
        body.message_id,
        body=body.body,
        everyone=body.everyone,
        attachments=_files(body.attachments),
    )


@router.post("/{mailbox_id}/forward", status_code=204, **USE_MAILBOX)
async def mailbox_forward(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailForwardRequest, mail: Mail
) -> None:
    await mail.mail.forward(
        tenant_id,
        mail.user_id,
        mailbox_id,
        body.message_id,
        to=body.to,
        body=body.body,
        attachments=_files(body.attachments),
    )


@router.post("/{mailbox_id}/move", **USE_MAILBOX)
async def mailbox_move(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailMoveRequest, mail: Mail
) -> MessagingMailMovedResponse:
    moved = await mail.mail.move(
        tenant_id, mail.user_id, mailbox_id, body.message_id, body.folder_id
    )
    return MessagingMailMovedResponse(id=moved)


@router.post("/{mailbox_id}/delete", status_code=204, **USE_MAILBOX)
async def mailbox_delete(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailMessageRequest, mail: Mail
) -> None:
    """Moves the message to Deleted Items, from where it can be moved back."""
    await mail.mail.delete(tenant_id, mail.user_id, mailbox_id, body.message_id)


@router.post("/{mailbox_id}/read", status_code=204, **USE_MAILBOX)
async def mailbox_mark_read(
    tenant_id: UUID, mailbox_id: UUID, body: MessagingMailReadRequest, mail: Mail
) -> None:
    await mail.mail.mark_read(tenant_id, mail.user_id, mailbox_id, body.message_id, read=body.read)

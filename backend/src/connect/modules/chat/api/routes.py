"""Team chat for the organization's people, and the notifications behind the bell.

Reading needs `chat.use` read; writing, starting conversations and a channel's own admin
work need `chat.use` write; inviting someone from outside needs `chat.outside`; the email
wait needs `chat.settings.change`. A person's own notifications need only membership of
the organization."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from connect.modules.chat.api.dependencies import Chat
from connect.modules.chat.api.permissions import OUTSIDE, SEE, SETTINGS, USE
from connect.modules.chat.application.service import ChannelView, PostView, member_kind_label
from connect.modules.chat.domain.extras import ChatFile
from connect.modules.chat.domain.model import (
    MAX_BODY,
    MAX_NAME,
    MAX_TOPIC,
    NOTIFICATION_LABEL,
    Audience,
    ChatSettings,
    Notification,
)

router = APIRouter(prefix="/tenants/{tenant_id}/chat", tags=["chat"])
bell_router = APIRouter(prefix="/tenants/{tenant_id}/notifications", tags=["chat"])


class ChatChannelModel(BaseModel):
    id: UUID
    kind: str
    name: str
    title: str
    topic: str
    private: bool
    archived: bool
    created_at: datetime
    unread: int
    last_post_at: datetime | None
    member: bool
    admin: bool
    favourite: bool
    email_notice: bool
    picture: bool = False
    """The channel has a picture (`/channels/{id}/picture`)."""
    record_type: str = ""
    """The kind of record the channel is about (`contact`), or empty."""
    record_id: UUID | None = None
    audience: Audience | None = None
    """About a record: the team's own (`team`) or with outside people (`external`)."""

    @classmethod
    def of(cls, view: ChannelView, *, picture: bool = False) -> ChatChannelModel:
        c, me = view.channel, view.me
        return cls(
            id=c.id,
            kind=c.kind,
            name=c.name,
            title=view.title,
            topic=c.topic,
            private=c.private,
            archived=c.archived,
            created_at=c.created_at,
            unread=view.unread,
            last_post_at=view.last_post_at,
            member=me is not None,
            admin=me is not None and me.role == "admin",
            favourite=me is not None and me.favourite,
            email_notice=me is not None and me.email_notice,
            record_type=c.record_type,
            record_id=c.record_id,
            audience=c.audience,
            picture=picture,
        )


class ChatChannelsResponse(BaseModel):
    channels: list[ChatChannelModel]
    """Mine: favourites first, then the latest; archived last."""
    browse: list[ChatChannelModel]
    """Open channels I am not in."""


class ChatMemberModel(BaseModel):
    who: UUID
    name: str
    kind: str
    kind_label: str
    admin: bool
    joined_at: datetime
    last_read_at: datetime | None


class ChatChannelDetailResponse(BaseModel):
    channel: ChatChannelModel
    members: list[ChatMemberModel]


class ChatChannelCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=MAX_NAME)
    topic: str = Field(default="", max_length=MAX_TOPIC)
    private: bool = False
    members: list[UUID] = Field(default_factory=list, max_length=100)
    record_type: str = Field(default="", max_length=20)
    """A channel about a record: `contact` (a patient)."""
    record_id: UUID | None = None
    audience: Audience | None = None


class ChatChannelChangeRequest(BaseModel):
    name: str = Field(min_length=2, max_length=MAX_NAME)
    topic: str = Field(default="", max_length=MAX_TOPIC)
    private: bool = False


class ChatArchiveRequest(BaseModel):
    archived: bool


class ChatDirectRequest(BaseModel):
    people: list[UUID] = Field(min_length=1, max_length=7)


class ChatPeopleRequest(BaseModel):
    people: list[UUID] = Field(min_length=1, max_length=100)


class ChatRoleRequest(BaseModel):
    admin: bool


class ChatMineRequest(BaseModel):
    favourite: bool | None = None
    email_notice: bool | None = None


class ChatPostRequest(BaseModel):
    body: str = Field(min_length=1, max_length=MAX_BODY)
    mentions: list[UUID] = Field(default_factory=list, max_length=50)
    everyone: bool = False


class ChatEditRequest(BaseModel):
    body: str = Field(min_length=1, max_length=MAX_BODY)


class ChatFileModel(BaseModel):
    id: UUID
    name: str
    content_type: str
    size_bytes: int

    @classmethod
    def of(cls, file: ChatFile) -> ChatFileModel:
        return cls(
            id=file.id, name=file.name, content_type=file.content_type, size_bytes=file.size_bytes
        )


class ChatPostModel(BaseModel):
    id: UUID
    channel_id: UUID
    channel_title: str
    author: UUID
    author_name: str
    author_kind: str
    mine: bool
    body: str
    mentions: list[UUID]
    everyone: bool
    created_at: datetime
    edited_at: datetime | None
    deleted: bool
    files: list[ChatFileModel] = Field(default_factory=list)

    @classmethod
    def of(cls, view: PostView, me: UUID, files: Sequence[ChatFile] = ()) -> ChatPostModel:
        p = view.post
        return cls(
            id=p.id,
            channel_id=p.channel_id,
            channel_title=view.channel_title,
            author=p.author,
            author_name=view.author_name,
            author_kind=p.author_kind,
            mine=p.author == me,
            body=p.body,
            mentions=list(p.mentions),
            everyone=p.everyone,
            created_at=p.created_at,
            edited_at=p.edited_at,
            deleted=p.deleted,
            files=[ChatFileModel.of(f) for f in files],
        )


class ChatPostsResponse(BaseModel):
    posts: list[ChatPostModel]
    """Newest first."""
    more: bool


class ChatPersonModel(BaseModel):
    user_id: UUID
    name: str


class ChatPeopleResponse(BaseModel):
    people: list[ChatPersonModel]


class ChatGuestRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=320)


class ChatGuestResponse(BaseModel):
    name: str
    email: str
    emailed: bool
    """False when email is not set up: give the person the link another way."""
    link: str


class ChatSettingsModel(BaseModel):
    notice_minutes: int
    updated_at: datetime | None

    @classmethod
    def of(cls, s: ChatSettings) -> ChatSettingsModel:
        return cls(notice_minutes=s.notice_minutes, updated_at=s.updated_at)


class ChatSettingsRequest(BaseModel):
    notice_minutes: int = Field(ge=0, le=1440)


class ChatNotificationModel(BaseModel):
    id: UUID
    kind: str
    kind_label: str
    title: str
    link: str
    created_at: datetime
    read: bool

    @classmethod
    def of(cls, n: Notification) -> ChatNotificationModel:
        return cls(
            id=n.id,
            kind=n.kind,
            kind_label=NOTIFICATION_LABEL.get(n.kind, "Notification"),
            title=n.title,
            link=n.link,
            created_at=n.created_at,
            read=n.read_at is not None,
        )


class ChatNotificationsResponse(BaseModel):
    notifications: list[ChatNotificationModel]
    unread: int
    chat_unread: int
    """Unread messages in my conversations."""


class ChatReadRequest(BaseModel):
    ids: list[UUID] | None = Field(default=None, max_length=200)
    """None marks every notification read."""


class ChatCountResponse(BaseModel):
    count: int


@router.get("/channels", **SEE)
async def list_channels(tenant_id: UUID, chat: Chat) -> ChatChannelsResponse:
    mine = await chat.chat.channels(tenant_id, chat.user_id)
    others = await chat.chat.browse(tenant_id, chat.user_id)
    pictured = (
        await chat.extras.with_pictures([v.channel.id for v in (*mine, *others)])
        if chat.extras is not None
        else frozenset[UUID]()
    )
    return ChatChannelsResponse(
        channels=[ChatChannelModel.of(v, picture=v.channel.id in pictured) for v in mine],
        browse=[ChatChannelModel.of(v, picture=v.channel.id in pictured) for v in others],
    )


@router.post("/channels", status_code=201, **USE)
async def create_channel(
    tenant_id: UUID, body: ChatChannelCreateRequest, chat: Chat
) -> ChatChannelModel:
    made = await chat.chat.create_channel(
        tenant_id,
        chat.user_id,
        name=body.name,
        topic=body.topic,
        private=body.private,
        members=body.members,
        record_type=body.record_type,
        record_id=body.record_id,
        audience=body.audience,
    )
    return ChatChannelModel.of(await chat.chat.channel(tenant_id, chat.user_id, made.id))


@router.get("/records/{record_type}/{record_id}/channels", **SEE)
async def list_record_channels(
    tenant_id: UUID, record_type: str, record_id: UUID, chat: Chat
) -> list[ChatChannelModel]:
    """The channels about one record (a patient's "My Team" and "External" conversations)
    I may read: those I am in and the open ones."""
    return [
        ChatChannelModel.of(v)
        for v in await chat.chat.about(tenant_id, chat.user_id, record_type, record_id)
    ]


@router.post("/direct", **USE)
async def open_direct(tenant_id: UUID, body: ChatDirectRequest, chat: Chat) -> ChatChannelModel:
    found = await chat.chat.direct(tenant_id, chat.user_id, body.people)
    return ChatChannelModel.of(await chat.chat.channel(tenant_id, chat.user_id, found.id))


@router.post("/records/{record_type}/{record_id}", **USE)
async def open_record_channel(
    tenant_id: UUID,
    record_type: Literal["contact", "order"],
    record_id: UUID,
    chat: Chat,
) -> ChatChannelModel:
    """The team conversation of a patient or an order ("My Team"): the one there is, or a
    new private one made now. Whoever opens it joins it."""
    view = await chat.chat.record_channel(tenant_id, chat.user_id, record_type, record_id)
    return ChatChannelModel.of(view)


class ChatPatientCountsRequest(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=200)


class ChatPatientCountModel(BaseModel):
    contact_id: UUID
    team: int
    """Unread for me in the patient's team conversation."""
    external: int
    """Unread for me in the patient's external conversation."""


class ChatPatientCountsResponse(BaseModel):
    counts: list[ChatPatientCountModel]
    """Only the patients with a conversation I am in."""


@router.post("/patients/counts", **SEE)
async def patient_chat_counts(
    tenant_id: UUID, body: ChatPatientCountsRequest, chat: Chat
) -> ChatPatientCountsResponse:
    found = await chat.chat.patient_unread(tenant_id, chat.user_id, body.contact_ids)
    return ChatPatientCountsResponse(
        counts=[
            ChatPatientCountModel(
                contact_id=contact_id,
                team=kinds.get("team", 0),
                external=kinds.get("external", 0),
            )
            for contact_id, kinds in found.items()
        ]
    )


@router.post("/patients/{contact_id}/{scope}", **USE)
async def open_patient_chat(
    tenant_id: UUID, contact_id: UUID, scope: str, chat: Chat
) -> ChatChannelModel:
    """The patient's team or external conversation (`scope`): the channel about this
    contact with that audience, made the first time anyone opens it (never more than one
    of each); the person opening it joins it. Its messages, files and outside members go
    through the channel routes."""
    view = await chat.chat.patient_channel(tenant_id, chat.user_id, contact_id, scope)
    return ChatChannelModel.of(view)


@router.get("/channels/{channel_id}", **SEE)
async def channel_detail(
    tenant_id: UUID, channel_id: UUID, chat: Chat
) -> ChatChannelDetailResponse:
    view = await chat.chat.channel(tenant_id, chat.user_id, channel_id)
    pictured = (
        await chat.extras.with_pictures([channel_id])
        if chat.extras is not None
        else frozenset[UUID]()
    )
    return ChatChannelDetailResponse(
        channel=ChatChannelModel.of(view, picture=channel_id in pictured),
        members=[
            ChatMemberModel(
                who=m.member.who,
                name=m.name,
                kind=m.member.kind,
                kind_label=member_kind_label(m.member.kind),
                admin=m.member.role == "admin",
                joined_at=m.member.joined_at,
                last_read_at=m.member.last_read_at,
            )
            for m in view.members
        ],
    )


@router.put("/channels/{channel_id}", **USE)
async def change_channel(
    tenant_id: UUID, channel_id: UUID, body: ChatChannelChangeRequest, chat: Chat
) -> ChatChannelModel:
    await chat.chat.change_channel(
        tenant_id, chat.user_id, channel_id, name=body.name, topic=body.topic, private=body.private
    )
    return ChatChannelModel.of(await chat.chat.channel(tenant_id, chat.user_id, channel_id))


@router.post("/channels/{channel_id}/archive", **USE)
async def archive_channel(
    tenant_id: UUID, channel_id: UUID, body: ChatArchiveRequest, chat: Chat
) -> ChatChannelModel:
    await chat.chat.archive(tenant_id, chat.user_id, channel_id, archived=body.archived)
    return ChatChannelModel.of(await chat.chat.channel(tenant_id, chat.user_id, channel_id))


@router.post("/channels/{channel_id}/join", status_code=204, **USE)
async def join_channel(tenant_id: UUID, channel_id: UUID, chat: Chat) -> Response:
    await chat.chat.join(tenant_id, chat.user_id, channel_id)
    return Response(status_code=204)


@router.post("/channels/{channel_id}/leave", status_code=204, **USE)
async def leave_channel(tenant_id: UUID, channel_id: UUID, chat: Chat) -> Response:
    await chat.chat.leave(tenant_id, chat.user_id, channel_id)
    return Response(status_code=204)


@router.post("/channels/{channel_id}/members", **USE)
async def add_members(
    tenant_id: UUID, channel_id: UUID, body: ChatPeopleRequest, chat: Chat
) -> ChatCountResponse:
    added = await chat.chat.add_members(tenant_id, chat.user_id, channel_id, body.people)
    return ChatCountResponse(count=added)


@router.delete("/channels/{channel_id}/members/{who}", status_code=204, **USE)
async def remove_member(tenant_id: UUID, channel_id: UUID, who: UUID, chat: Chat) -> Response:
    await chat.chat.remove_member(tenant_id, chat.user_id, channel_id, who)
    return Response(status_code=204)


@router.put("/channels/{channel_id}/members/{who}/role", status_code=204, **USE)
async def set_role(
    tenant_id: UUID, channel_id: UUID, who: UUID, body: ChatRoleRequest, chat: Chat
) -> Response:
    await chat.chat.set_role(tenant_id, chat.user_id, channel_id, who, admin=body.admin)
    return Response(status_code=204)


@router.put("/channels/{channel_id}/mine", status_code=204, **SEE)
async def set_mine(
    tenant_id: UUID, channel_id: UUID, body: ChatMineRequest, chat: Chat
) -> Response:
    await chat.chat.mine(
        tenant_id,
        chat.user_id,
        channel_id,
        favourite=body.favourite,
        email_notice=body.email_notice,
    )
    return Response(status_code=204)


@router.get("/channels/{channel_id}/posts", **SEE)
async def list_posts(
    tenant_id: UUID,
    channel_id: UUID,
    chat: Chat,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ChatPostsResponse:
    found = await chat.chat.posts(
        tenant_id, chat.user_id, channel_id, before=before, limit=limit + 1
    )
    shown = found[:limit]
    files = await chat.extras.files_of([v.post for v in shown]) if chat.extras is not None else {}
    return ChatPostsResponse(
        posts=[ChatPostModel.of(v, chat.user_id, files.get(v.post.id, ())) for v in shown],
        more=len(found) > limit,
    )


@router.post("/channels/{channel_id}/posts", status_code=201, **USE)
async def write_post(
    tenant_id: UUID, channel_id: UUID, body: ChatPostRequest, chat: Chat
) -> ChatPostModel:
    made = await chat.chat.post(
        tenant_id,
        chat.user_id,
        channel_id,
        body=body.body,
        mentions=body.mentions,
        everyone=body.everyone,
    )
    return ChatPostModel.of(PostView(post=made, author_name=""), chat.user_id)


@router.post("/channels/{channel_id}/read", status_code=204, **SEE)
async def mark_read(tenant_id: UUID, channel_id: UUID, chat: Chat) -> Response:
    await chat.chat.mark_read(tenant_id, chat.user_id, channel_id)
    return Response(status_code=204)


@router.put("/posts/{post_id}", **USE)
async def edit_post(
    tenant_id: UUID, post_id: UUID, body: ChatEditRequest, chat: Chat
) -> ChatPostModel:
    changed = await chat.chat.edit(tenant_id, chat.user_id, post_id, body=body.body)
    return ChatPostModel.of(PostView(post=changed, author_name=""), chat.user_id)


@router.delete("/posts/{post_id}", status_code=204, **USE)
async def delete_post(tenant_id: UUID, post_id: UUID, chat: Chat) -> Response:
    await chat.chat.delete(tenant_id, chat.user_id, post_id)
    return Response(status_code=204)


@router.get("/search", **SEE)
async def search_posts(
    tenant_id: UUID, chat: Chat, q: Annotated[str, Query(min_length=2, max_length=100)]
) -> ChatPostsResponse:
    found = await chat.chat.search(tenant_id, chat.user_id, q)
    return ChatPostsResponse(posts=[ChatPostModel.of(v, chat.user_id) for v in found], more=False)


@router.get("/people", **SEE)
async def list_people(tenant_id: UUID, chat: Chat) -> ChatPeopleResponse:
    return ChatPeopleResponse(
        people=[
            ChatPersonModel(user_id=p.user_id, name=p.name)
            for p in await chat.chat.people(tenant_id)
            if p.user_id != chat.user_id
        ]
    )


@router.post("/channels/{channel_id}/guests", **OUTSIDE)
async def invite_guest(
    tenant_id: UUID, channel_id: UUID, body: ChatGuestRequest, chat: Chat
) -> ChatGuestResponse:
    made = await chat.chat.invite_guest(
        tenant_id, chat.user_id, channel_id, name=body.name, email=body.email
    )
    return ChatGuestResponse(
        name=made.guest.name, email=made.guest.email, emailed=made.emailed, link=made.link
    )


@router.get("/settings", **SEE)
async def get_settings(tenant_id: UUID, chat: Chat) -> ChatSettingsModel:
    return ChatSettingsModel.of(await chat.chat.settings(tenant_id))


@router.put("/settings", **SETTINGS)
async def save_settings(
    tenant_id: UUID, body: ChatSettingsRequest, chat: Chat
) -> ChatSettingsModel:
    saved = await chat.chat.save_settings(
        tenant_id, chat.user_id, notice_minutes=body.notice_minutes
    )
    return ChatSettingsModel.of(saved)


@bell_router.get("")
async def my_notifications(
    tenant_id: UUID, chat: Chat, unread_only: bool = False
) -> ChatNotificationsResponse:
    found, unread, chat_unread = await chat.chat.notifications(
        tenant_id, chat.user_id, unread_only=unread_only
    )
    return ChatNotificationsResponse(
        notifications=[ChatNotificationModel.of(n) for n in found],
        unread=unread,
        chat_unread=chat_unread,
    )


@bell_router.post("/read")
async def read_notifications(
    tenant_id: UUID, body: ChatReadRequest, chat: Chat
) -> ChatCountResponse:
    return ChatCountResponse(
        count=await chat.chat.read_notifications(tenant_id, chat.user_id, body.ids)
    )


@bell_router.delete("/{notification_id}", status_code=204)
async def delete_notification(tenant_id: UUID, notification_id: UUID, chat: Chat) -> Response:
    await chat.chat.delete_notification(tenant_id, chat.user_id, notification_id)
    return Response(status_code=204)

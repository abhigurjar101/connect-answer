"""An outside member's one channel, opened with the link they were sent by email. The link
names the organization, the person and the channel; it works until it ends or the channel's
admin takes the person out."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from connect.modules.chat.api.dependencies import Guest
from connect.modules.chat.api.routes import ChatPostModel
from connect.modules.chat.application.service import PostView
from connect.modules.chat.domain.model import MAX_BODY

guest_router = APIRouter(prefix="/public/chat/{tenant_id}/{token}", tags=["chat-public"])


class ChatGuestRoomResponse(BaseModel):
    channel_name: str
    topic: str
    archived: bool
    guest_name: str
    email_notice: bool
    posts: list[ChatPostModel]
    """Newest first."""
    more: bool
    picture: bool = False


class ChatGuestPostRequest(BaseModel):
    body: str = Field(min_length=1, max_length=MAX_BODY)


class ChatGuestNoticeRequest(BaseModel):
    on: bool


@guest_router.get("")
async def open_room(
    guest: Guest,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ChatGuestRoomResponse:
    room = guest.room
    found = await guest.chat.guest_posts(room, before=before, limit=limit + 1)
    shown = found[:limit]
    files = await guest.extras.files_of([v.post for v in shown]) if guest.extras is not None else {}
    pictured = (
        await guest.extras.with_pictures([room.channel.id])
        if guest.extras is not None
        else frozenset()
    )
    return ChatGuestRoomResponse(
        channel_name=room.channel.name,
        topic=room.channel.topic,
        archived=room.channel.archived,
        guest_name=room.guest.name,
        email_notice=room.member.email_notice,
        posts=[ChatPostModel.of(v, room.guest.id, files.get(v.post.id, ())) for v in shown],
        picture=room.channel.id in pictured,
        more=len(found) > limit,
    )


@guest_router.post("/posts", status_code=201)
async def guest_write(guest: Guest, body: ChatGuestPostRequest) -> ChatPostModel:
    made = await guest.chat.guest_post(guest.room, body=body.body)
    return ChatPostModel.of(
        PostView(post=made, author_name=guest.room.guest.name), guest.room.guest.id
    )


@guest_router.post("/read", status_code=204)
async def guest_read(guest: Guest) -> Response:
    await guest.chat.guest_read(guest.room)
    return Response(status_code=204)


@guest_router.put("/notice", status_code=204)
async def guest_notice(guest: Guest, body: ChatGuestNoticeRequest) -> Response:
    await guest.chat.guest_email_notice(guest.room, on=body.on)
    return Response(status_code=204)

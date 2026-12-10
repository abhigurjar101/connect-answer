"""Team chat's files, a group's picture, who is online now, and the website chat widget.

For the organization's people: sharing files with a message and downloading one (`chat.use`
write and read, and being able to read the conversation), a channel's picture (its admins
change it), saying "I am here" and seeing who is online (polled every minute), and the
website widget's settings (`chat.website.change`).

For an outside member, through their link: the same files and picture of their one channel.

For a website visitor (public, no sign-in): starting the widget on a listed site, the
CAPTCHA and the text code, and then their conversation, which is an outside member's link.
Files go both ways as base64 in JSON.
"""

from __future__ import annotations

import base64
import binascii
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from connect.modules.chat.api.dependencies import Chat, Guest, Widget
from connect.modules.chat.api.permissions import SEE, USE, WEBSITE
from connect.modules.chat.api.routes import ChatPostModel
from connect.modules.chat.application.extras import Download, Upload
from connect.modules.chat.application.service import PostView
from connect.modules.chat.domain.extras import (
    MAX_FILES_AT_ONCE,
    MAX_GREETING,
    MAX_ORIGINS,
    WebsiteSettings,
)
from connect.modules.chat.domain.model import MAX_BODY
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/chat", tags=["chat"])
guest_extras_router = APIRouter(prefix="/public/chat/{tenant_id}/{token}", tags=["chat-public"])
widget_router = APIRouter(prefix="/public/chat-widget/{tenant_id}", tags=["chat-public"])


class ChatUploadModel(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(max_length=100)
    data: str = Field(max_length=35_000_000)
    """The file, base64."""


class ChatDownloadModel(BaseModel):
    name: str
    content_type: str
    data: str
    """The file, base64."""


class ChatShareRequest(BaseModel):
    body: str = Field(default="", max_length=MAX_BODY)
    files: list[ChatUploadModel] = Field(min_length=1, max_length=MAX_FILES_AT_ONCE)


class ChatPictureRequest(BaseModel):
    picture: ChatUploadModel | None
    """None takes the picture away."""


class ChatOnlineResponse(BaseModel):
    online: list[UUID]
    """The organization's people seen in the last two minutes."""


class ChatWebsiteModel(BaseModel):
    enabled: bool
    origins: list[str]
    answerer_ids: list[UUID]
    greeting: str
    text_check: bool


class ChatWebsiteRequest(BaseModel):
    enabled: bool
    origins: list[str] = Field(default_factory=list, max_length=MAX_ORIGINS)
    answerer_ids: list[UUID] = Field(default_factory=list, max_length=100)
    greeting: str = Field(default="", max_length=MAX_GREETING)
    text_check: bool = True


class ChatWidgetStartRequest(BaseModel):
    origin: str = Field(min_length=1, max_length=300)
    """The site the widget is shown on, as the browser names it."""


class ChatWidgetStartResponse(BaseModel):
    organization: str
    greeting: str
    text_check: bool
    captcha_name: str
    captcha_site_key: str


class ChatWidgetCheckRequest(BaseModel):
    origin: str = Field(min_length=1, max_length=300)
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=320)
    phone: str = Field(default="", max_length=30)
    captcha: str = Field(min_length=1, max_length=4000)


class ChatWidgetCheckResponse(BaseModel):
    check_id: UUID | None
    sent: bool
    token: str
    """The visitor's conversation link token, when no code is asked for."""
    code: str
    """On a developer's machine only, where nothing is really sent."""


class ChatWidgetVerifyRequest(BaseModel):
    origin: str = Field(min_length=1, max_length=300)
    check_id: UUID
    code: str = Field(min_length=4, max_length=10)


class ChatWidgetVerifyResponse(BaseModel):
    token: str


def _uploads(items: list[ChatUploadModel]) -> list[Upload]:
    found: list[Upload] = []
    for item in items:
        try:
            data = base64.b64decode(item.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError(f"{item.name} could not be read") from exc
        found.append(Upload(item.name, item.content_type, data))
    return found


def _download(found: Download) -> ChatDownloadModel:
    return ChatDownloadModel(
        name=found.name,
        content_type=found.content_type,
        data=base64.b64encode(found.data).decode("ascii"),
    )


def _website(found: WebsiteSettings) -> ChatWebsiteModel:
    return ChatWebsiteModel(
        enabled=found.enabled,
        origins=list(found.origins),
        answerer_ids=sorted(found.answerer_ids, key=str),
        greeting=found.greeting,
        text_check=found.text_check,
    )


# ---- the organization's people ----------------------------------------------------------


@router.post("/channels/{channel_id}/files", status_code=201, **USE)
async def share_files(
    tenant_id: UUID, channel_id: UUID, body: ChatShareRequest, chat: Chat
) -> ChatPostModel:
    """A message with files (up to five, 25 MB each: PDF, picture or text)."""
    post, files = await chat.more.share(
        tenant_id, chat.user_id, channel_id, _uploads(body.files), body=body.body
    )
    return ChatPostModel.of(PostView(post=post, author_name=""), chat.user_id, files)


@router.get("/files/{file_id}", **SEE)
async def download_file(tenant_id: UUID, file_id: UUID, chat: Chat) -> ChatDownloadModel:
    return _download(await chat.more.open_file(tenant_id, chat.user_id, file_id))


@router.get("/channels/{channel_id}/picture", **SEE)
async def channel_picture(tenant_id: UUID, channel_id: UUID, chat: Chat) -> ChatDownloadModel:
    return _download(await chat.more.picture(tenant_id, chat.user_id, channel_id))


@router.put("/channels/{channel_id}/picture", status_code=204, **USE)
async def change_channel_picture(
    tenant_id: UUID, channel_id: UUID, body: ChatPictureRequest, chat: Chat
) -> Response:
    """The channel's admins change its picture (PNG or JPEG, 2 MB at most), or take it
    away."""
    upload = _uploads([body.picture])[0] if body.picture is not None else None
    await chat.more.set_picture(tenant_id, chat.user_id, channel_id, upload)
    return Response(status_code=204)


@router.post("/presence", **SEE)
async def presence(tenant_id: UUID, chat: Chat) -> ChatOnlineResponse:
    """I am here (the app says so every minute while chat is open); and who is online."""
    online = await chat.more.here(tenant_id, chat.user_id)
    return ChatOnlineResponse(online=sorted(online, key=str))


@router.get("/website", **WEBSITE)
async def website_settings(tenant_id: UUID, chat: Chat) -> ChatWebsiteModel:
    return _website(await chat.more.website(tenant_id))


@router.put("/website", **WEBSITE)
async def change_website_settings(
    tenant_id: UUID, body: ChatWebsiteRequest, chat: Chat
) -> ChatWebsiteModel:
    saved = await chat.more.save_website(
        tenant_id,
        chat.user_id,
        enabled=body.enabled,
        origins=body.origins,
        answerer_ids=body.answerer_ids,
        greeting=body.greeting,
        text_check=body.text_check,
    )
    return _website(saved)


# ---- an outside member ------------------------------------------------------------------


@guest_extras_router.post("/files", status_code=201)
async def guest_share_files(guest: Guest, body: ChatShareRequest) -> ChatPostModel:
    post, files = await guest.more.guest_share(guest.room, _uploads(body.files), body=body.body)
    return ChatPostModel.of(
        PostView(post=post, author_name=guest.room.guest.name), guest.room.guest.id, files
    )


@guest_extras_router.get("/files/{file_id}")
async def guest_download_file(guest: Guest, file_id: UUID) -> ChatDownloadModel:
    return _download(await guest.more.guest_file(guest.room, file_id))


@guest_extras_router.get("/picture")
async def guest_channel_picture(guest: Guest) -> ChatDownloadModel:
    return _download(await guest.more.guest_picture(guest.room))


# ---- a website visitor ------------------------------------------------------------------


@widget_router.post("/start")
async def widget_start(
    tenant_id: UUID, body: ChatWidgetStartRequest, widget: Widget
) -> ChatWidgetStartResponse:
    """Whether the chat shows on this site, and what the widget needs to show."""
    found = await widget.widget_start(tenant_id, body.origin)
    return ChatWidgetStartResponse(
        organization=found.organization,
        greeting=found.greeting,
        text_check=found.text_check,
        captcha_name=found.captcha_name,
        captcha_site_key=found.captcha_site_key,
    )


@widget_router.post("/check")
async def widget_check(
    tenant_id: UUID, body: ChatWidgetCheckRequest, widget: Widget, request: Request
) -> ChatWidgetCheckResponse:
    """The visitor's name, email and mobile number, and the CAPTCHA. A code is texted to
    the number; when the organization asks for none, the chat opens at once."""
    found = await widget.widget_check(
        tenant_id,
        origin=body.origin,
        name=body.name,
        email=body.email,
        phone=body.phone,
        captcha_token=body.captcha,
        caller=request.client.host if request.client else "",
    )
    return ChatWidgetCheckResponse(
        check_id=found.check_id, sent=found.sent, token=found.token, code=found.code
    )


@widget_router.post(
    "/verify",
    response_model=ChatWidgetVerifyResponse,
    responses={422: {"description": "The code is not right"}},
)
async def widget_verify(
    tenant_id: UUID, body: ChatWidgetVerifyRequest, widget: Widget
) -> ChatWidgetVerifyResponse | JSONResponse:
    """The texted code; then the visitor's conversation opens. A wrong code is counted."""
    token, problem = await widget.widget_verify(
        tenant_id, origin=body.origin, check_id=body.check_id, code=body.code
    )
    if problem:
        # Answered, not raised, so the counted try is kept.
        return JSONResponse({"detail": problem}, status_code=422)
    return ChatWidgetVerifyResponse(token=token)

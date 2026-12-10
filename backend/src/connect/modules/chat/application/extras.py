"""Team chat's files and group pictures, who is online now, and the website chat widget.

Files: a member shares up to five files with a message; each is kept by `documents`
(through the host's `ChatFiles`) and opened only through chat, by a member of the
conversation (an outside member through their link). A group's picture is kept the same
way, changed by the channel's admins.

Online now: while a chat page is open the app says so every minute; a person seen within
two minutes is online. Nothing else is kept: one time per person, overwritten.

The website chat widget, off until an administrator switches it on: it shows only on the
organization's listed sites (the browser names the site), asks a CAPTCHA, and, unless
switched off, a code texted to the visitor's mobile number. Then the visitor becomes an
outside member of their own "Website chat" conversation with the people chosen to answer,
who get a notification. Only keyed hashes of the number and the code are kept.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from connect.integrations.ports import Captcha, OutsideSystemError
from connect.modules.chat.application.ports import (
    ChatExtrasStore,
    ChatFiles,
    ChatStore,
    GuestLinks,
    WebsiteTexts,
)
from connect.modules.chat.application.service import ChatService, GuestRoom
from connect.modules.chat.domain.extras import (
    CODE_ATTEMPTS,
    CODE_MINUTES,
    CODES_PER_HOUR,
    MAX_FILES_AT_ONCE,
    MAX_GREETING,
    ONLINE_FOR,
    WEBSITE_LINK_DAYS,
    ChatFile,
    WebsiteCheck,
    WebsiteSettings,
    check_file,
    check_picture,
    clean_file_name,
    clean_origin,
    clean_origins,
    phone_digits,
)
from connect.modules.chat.domain.model import (
    Channel,
    Guest,
    Member,
    Post,
    clean_email,
    clean_guest_name,
)
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
    ValidationError,
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Upload:
    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Download:
    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class WidgetStart:
    organization: str
    greeting: str
    text_check: bool
    captcha_name: str
    captcha_site_key: str


@dataclass(frozen=True, slots=True)
class WidgetCheck:
    check_id: UUID | None
    """The code to type was texted; None when the chat opened straight away."""
    sent: bool
    token: str = ""
    """The visitor's link token, once the chat is open."""
    code: str = ""
    """On a developer's machine only, where nothing is really sent."""


class ChatExtras:
    def __init__(
        self,
        chat: ChatService,
        store: ChatStore,
        extras: ChatExtrasStore,
        *,
        files: ChatFiles | None = None,
        links: GuestLinks | None = None,
        captcha: Captcha | None = None,
        texts: WebsiteTexts | None = None,
        organization: Callable[[UUID], Awaitable[str]] | None = None,
        key: bytes = b"",
        show_codes: bool = False,
        clock: Callable[[], datetime] = _utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._chat = chat
        self._store = store
        self._extras = extras
        self._files = files
        self._links = links
        self._captcha = captcha
        self._texts = texts
        self._organization = organization
        self._key = key
        self._show_codes = show_codes
        self._now = clock
        self._new_id = new_id

    # -- files --------------------------------------------------------------------------

    async def files_of(self, posts: Sequence[Post]) -> Mapping[UUID, list[ChatFile]]:
        """The files of these messages; none for a deleted message."""
        shown = [p.id for p in posts if not p.deleted]
        return await self._extras.files_of(shown) if shown else {}

    async def share(
        self,
        tenant_id: UUID,
        me: UUID,
        channel_id: UUID,
        uploads: Sequence[Upload],
        *,
        body: str = "",
    ) -> tuple[Post, list[ChatFile]]:
        await self._chat.channel(tenant_id, me, channel_id)
        files = self._ready(uploads)
        post = await self._chat.post(tenant_id, me, channel_id, body=self._caption(body, uploads))
        return post, await self._keep(tenant_id, me, channel_id, post, files)

    async def guest_share(
        self, room: GuestRoom, uploads: Sequence[Upload], *, body: str = ""
    ) -> tuple[Post, list[ChatFile]]:
        files = self._ready(uploads)
        post = await self._chat.guest_post(room, body=self._caption(body, uploads))
        tenant_id = room.channel.tenant_id
        return post, await self._keep(tenant_id, room.guest.id, room.channel.id, post, files)

    async def open_file(self, tenant_id: UUID, me: UUID, file_id: UUID) -> Download:
        found = await self._extras.file(tenant_id, file_id)
        if found is None:
            raise NotFoundError("file not found")
        # Only someone who may read the conversation.
        await self._chat.channel(tenant_id, me, found.channel_id)
        return await self._download(found)

    async def guest_file(self, room: GuestRoom, file_id: UUID) -> Download:
        found = await self._extras.file(room.channel.tenant_id, file_id)
        if found is None or found.channel_id != room.channel.id:
            raise NotFoundError("file not found")
        return await self._download(found)

    def _ready(self, uploads: Sequence[Upload]) -> list[Upload]:
        if self._files is None:
            raise ServiceUnavailableError("sharing files is not set up")
        if not uploads:
            raise ValidationError("choose a file")
        if len(uploads) > MAX_FILES_AT_ONCE:
            raise ValidationError(f"share at most {MAX_FILES_AT_ONCE} files at once")
        for item in uploads:
            check_file(item.data, item.content_type)
        return list(uploads)

    @staticmethod
    def _caption(body: str, uploads: Sequence[Upload]) -> str:
        if body.strip():
            return body
        names = ", ".join(clean_file_name(u.name) for u in uploads)
        return f"Shared {names}"[:4000]

    async def _keep(
        self, tenant_id: UUID, by: UUID, channel_id: UUID, post: Post, uploads: list[Upload]
    ) -> list[ChatFile]:
        assert self._files is not None
        kept: list[ChatFile] = []
        for item in uploads:
            name = clean_file_name(item.name)
            document_id = await self._files.keep(
                tenant_id,
                by,
                channel_id=channel_id,
                name=name,
                content_type=item.content_type,
                data=item.data,
            )
            file = ChatFile(
                id=self._new_id(),
                tenant_id=tenant_id,
                channel_id=channel_id,
                post_id=post.id,
                document_id=document_id,
                name=name,
                content_type=item.content_type,
                size_bytes=len(item.data),
                created_at=self._now(),
            )
            await self._extras.add_file(file)
            kept.append(file)
        return kept

    async def _download(self, found: ChatFile) -> Download:
        if self._files is None:
            raise ServiceUnavailableError("sharing files is not set up")
        data = await self._files.open(found.tenant_id, found.document_id)
        return Download(found.name, found.content_type, data)

    # -- a group's picture ----------------------------------------------------------------

    async def with_pictures(self, channel_ids: Sequence[UUID]) -> frozenset[UUID]:
        return await self._extras.pictures(channel_ids) if channel_ids else frozenset()

    async def set_picture(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, upload: Upload | None
    ) -> None:
        """A channel's admins change its picture; None takes it away."""
        view = await self._chat.channel(tenant_id, me, channel_id)
        if view.channel.kind != "channel":
            raise ValidationError("a direct conversation has no picture")
        if view.me is None or view.me.role != "admin":
            raise PermissionDeniedError("only the channel's admins change its picture")
        document_id: UUID | None = None
        if upload is not None:
            if self._files is None:
                raise ServiceUnavailableError("pictures are not set up")
            check_picture(upload.data, upload.content_type)
            document_id = await self._files.keep(
                tenant_id,
                me,
                channel_id=channel_id,
                name=f"Picture of {view.channel.name}",
                content_type=upload.content_type,
                data=upload.data,
            )
        await self._extras.set_picture(tenant_id, channel_id, document_id, me, self._now())

    async def picture(self, tenant_id: UUID, me: UUID, channel_id: UUID) -> Download:
        view = await self._chat.channel(tenant_id, me, channel_id)
        return await self._picture(tenant_id, view.channel)

    async def guest_picture(self, room: GuestRoom) -> Download:
        return await self._picture(room.channel.tenant_id, room.channel)

    async def _picture(self, tenant_id: UUID, channel: Channel) -> Download:
        document_id = await self._extras.picture(channel.id)
        if document_id is None or self._files is None:
            raise NotFoundError("no picture")
        data = await self._files.open(tenant_id, document_id)
        kind = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        return Download("picture", kind, data)

    # -- online now -----------------------------------------------------------------------

    async def here(self, tenant_id: UUID, me: UUID) -> frozenset[UUID]:
        """I am here; and who is online now."""
        now = self._now()
        await self._extras.seen(tenant_id, me, now)
        return await self._extras.online(tenant_id, now - ONLINE_FOR)

    # -- the website widget: settings ---------------------------------------------------

    async def website(self, tenant_id: UUID) -> WebsiteSettings:
        return await self._extras.website(tenant_id)

    async def save_website(
        self,
        tenant_id: UUID,
        me: UUID,
        *,
        enabled: bool,
        origins: list[str],
        answerer_ids: Sequence[UUID],
        greeting: str,
        text_check: bool,
    ) -> WebsiteSettings:
        everyone = {p.user_id for p in await self._chat.people(tenant_id)}
        answerers = frozenset(answerer_ids)
        if answerers - everyone:
            raise ValidationError("choose people of your organization to answer")
        cleaned = clean_origins(origins)
        if enabled and not cleaned:
            raise ValidationError("add the website the chat is shown on before switching it on")
        if enabled and not answerers:
            raise ValidationError("choose who answers before switching the chat on")
        saved = WebsiteSettings(
            tenant_id=tenant_id,
            enabled=enabled,
            origins=cleaned,
            answerer_ids=answerers,
            greeting=" ".join(greeting.split())[:MAX_GREETING],
            text_check=text_check,
            updated_at=self._now(),
            updated_by=me,
        )
        await self._extras.save_website(saved)
        return saved

    # -- the website widget: a visitor ----------------------------------------------------

    async def _shown(self, tenant_id: UUID, origin: str) -> WebsiteSettings:
        found = await self._extras.website(tenant_id)
        if not found.shows_on(origin):
            # The same answer for "off", "not this site" and "no such organization".
            raise NotFoundError("the chat is not available here")
        return found

    async def widget_start(self, tenant_id: UUID, origin: str) -> WidgetStart:
        found = await self._shown(tenant_id, origin)
        return WidgetStart(
            organization=await self._organization(tenant_id) if self._organization else "",
            greeting=found.greeting or "Hello! How can we help?",
            text_check=found.text_check,
            captcha_name=self._captcha.name if self._captcha else "",
            captcha_site_key=self._captcha.site_key if self._captcha else "",
        )

    async def widget_check(
        self,
        tenant_id: UUID,
        *,
        origin: str,
        name: str,
        email: str,
        phone: str,
        captcha_token: str,
        caller: str,
    ) -> WidgetCheck:
        found = await self._shown(tenant_id, origin)
        visitor = clean_guest_name(name)
        address = clean_email(email)
        if self._captcha is None:
            raise ServiceUnavailableError("the website chat is not set up yet")
        try:
            passed = await asyncio.to_thread(
                self._captcha.verify, token=captcha_token[:4000], caller=caller
            )
        except OutsideSystemError as exc:
            raise ServiceUnavailableError("the check could not be made; try again") from exc
        if not passed:
            raise ValidationError("please complete the check that you are not a robot")
        now = self._now()
        if not found.text_check:
            token, _ = await self._open(tenant_id, found, visitor, address, origin)
            return WidgetCheck(check_id=None, sent=False, token=token)
        if self._texts is None:
            raise ServiceUnavailableError("texting is not set up; the chat cannot check numbers")
        digits = phone_digits(phone)
        phone_hash = self._hash("phone", digits)
        if await self._extras.checks_since(tenant_id, phone_hash, now - timedelta(hours=1)) >= (
            CODES_PER_HOUR
        ):
            raise RateLimitedError("too many codes for this number; try again in an hour")
        code = f"{secrets.randbelow(1_000_000):06d}"
        check = WebsiteCheck(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=visitor,
            email=address,
            phone_hash=phone_hash,
            code_hash=self._hash("code", code),
            origin=clean_origin(origin),
            created_at=now,
            expires_at=now + timedelta(minutes=CODE_MINUTES),
        )
        await self._extras.add_check(check)
        sent = await self._texts.send_code(tenant_id, phone=digits, code=code, check_id=check.id)
        return WidgetCheck(check_id=check.id, sent=sent, code=code if self._show_codes else "")

    async def widget_verify(
        self, tenant_id: UUID, *, origin: str, check_id: UUID, code: str
    ) -> tuple[str, str]:
        """The visitor's link token, or why not. A wrong code is counted (and kept: it is
        an answer, not an error), so the caller must keep what this wrote."""
        found = await self._shown(tenant_id, origin)
        check = await self._extras.check(tenant_id, check_id)
        now = self._now()
        if check is None or check.verified_at is not None or check.expires_at <= now:
            return "", "This code has expired. Ask for a new one."
        if check.attempts >= CODE_ATTEMPTS:
            return "", "Too many tries. Ask for a new code."
        if not hmac.compare_digest(check.code_hash, self._hash("code", code.strip())):
            await self._extras.save_check(replace(check, attempts=check.attempts + 1))
            return "", "That code is not right."
        token, channel_id = await self._open(tenant_id, found, check.name, check.email, origin)
        await self._extras.save_check(replace(check, verified_at=now, channel_id=channel_id))
        return token, ""

    async def _open(
        self, tenant_id: UUID, found: WebsiteSettings, name: str, email: str, origin: str
    ) -> tuple[str, UUID]:
        """The visitor's own "Website chat" conversation, with the people who answer."""
        if self._links is None:
            raise ServiceUnavailableError("the website chat is not set up yet")
        now = self._now()
        staff = {p.user_id: p for p in await self._chat.people(tenant_id)}
        answerers = [who for who in found.answerer_ids if who in staff]
        if not answerers:
            raise NotFoundError("the chat is not available here")
        if email in {p.email.lower() for p in staff.values()}:
            raise ValidationError("use the app to talk with your colleagues")
        guest = await self._store.guest_by_email(tenant_id, email)
        if guest is None:
            guest = Guest(
                id=self._new_id(),
                tenant_id=tenant_id,
                name=name,
                email=email,
                created_at=now,
                created_by=answerers[0],
            )
            await self._store.add_guest(guest)
            await self._extras.mark_website_guest(guest.id)
        channel = Channel(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind="channel",
            name=f"Website chat: {name[:30]} {secrets.token_hex(2)}",
            topic=f"From {clean_origin(origin)}"[:250],
            private=True,
            created_at=now,
            created_by=answerers[0],
        )
        await self._store.add_channel(channel)
        for who in answerers:
            await self._store.add_member(Member(channel.id, who, "staff", "admin", now))
        link_id, token = await self._links.issue(
            tenant_id,
            guest_id=guest.id,
            channel_id=channel.id,
            days=WEBSITE_LINK_DAYS,
            by=answerers[0],
        )
        await self._store.add_member(
            Member(channel.id, guest.id, "guest", "member", now, link_id=link_id)
        )
        for who in answerers:
            await self._chat.notify(
                tenant_id,
                who,
                kind="website_chat",
                title=f"New website chat from {name}",
                link=f"/app/chat/{channel.id}",
            )
        return token, channel.id

    def _hash(self, purpose: str, value: str) -> bytes:
        key = hashlib.sha256(b"chat-website:" + self._key).digest()
        return hmac.new(key, f"{purpose}:{value}".encode(), hashlib.sha256).digest()


__all__ = ["ChatExtras", "Download", "Upload", "WidgetCheck", "WidgetStart"]

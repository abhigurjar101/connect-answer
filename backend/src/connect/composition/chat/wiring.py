"""Team chat, wired. `chat` imports no other module: here it is given the organization's
people (identity's members and names on the tenant's own database), an outside member's
link on `portal`'s shared secure-link service, and the email sender.

On a developer's machine (sends held) no email leaves: an invitation hands back its link
for the person to pass on, and no email notice goes.

Files and group pictures are kept by `documents`. The website widget's CAPTCHA is the
portal's (Turnstile when set up, a local fake on a developer's machine, else none: the
widget then refuses), and its code goes by text through `messaging`."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import document_service, object_store
from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import FormPeople
from connect.composition.portal.pro import SENT_STATES
from connect.composition.portal.wiring import build_captcha
from connect.integrations.ports import OutsideSystemError
from connect.modules.chat.api.dependencies import ChatRuntime
from connect.modules.chat.application.extras import ChatExtras
from connect.modules.chat.application.ports import Mailer, Person
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.infrastructure.extras_repository import SqlChatExtrasStore
from connect.modules.chat.infrastructure.repository import SqlChatStore
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.portal.application.links import LinkRefused, SecureLinkService
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.platform.common.errors import NotFoundError
from connect.platform.config.settings import Settings

GUEST_PURPOSE = "chat.member"
GUEST_RECORD = "chat_channel"
FILE_KIND = "OT"
"""Documents' kind "Other"."""

log = structlog.get_logger()


class TenantPeople:
    """The organization's members and their names, from its own database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def everyone(self, tenant_id: UUID) -> list[Person]:
        members = await SqlMemberStore(self._session).list(tenant_id)
        found = await SqlPeopleDirectory(self._session).describe([m.user_id for m in members])
        people: list[Person] = []
        for m in members:
            person = found.get(m.user_id)
            if person is not None:
                people.append(Person(m.user_id, person.full_name or person.email, person.email))
        return people


class PortalGuestLinks:
    """An outside member's link to one channel. The link's `contact_id` holds the outside
    member's id: they are not a contact."""

    def __init__(self, session: AsyncSession) -> None:
        self._links = SecureLinkService(SqlLinkStore(session))

    async def issue(
        self, tenant_id: UUID, *, guest_id: UUID, channel_id: UUID, days: int, by: UUID
    ) -> tuple[UUID, str]:
        made = await self._links.issue(
            tenant_id,
            purpose=GUEST_PURPOSE,
            contact_id=guest_id,
            record_type=GUEST_RECORD,
            record_id=channel_id,
            days=days,
            single_use=False,
            by=by,
            by_module="chat",
        )
        return made.link.id, made.token

    async def open(self, tenant_id: UUID, token: str) -> tuple[UUID, UUID]:
        try:
            found = await self._links.open(tenant_id, token, GUEST_PURPOSE)
        except LinkRefused as refused:
            raise NotFoundError(str(refused)) from refused
        if found.record_type != GUEST_RECORD:
            raise NotFoundError("this link does not open")
        return found.contact_id, found.record_id

    async def withdraw(self, tenant_id: UUID, by: UUID, link_id: UUID) -> None:
        await self._links.withdraw(tenant_id, by, link_id)


class ChatDocuments:
    """A file shared in chat, or a group's picture, kept by `documents` as a document of the
    channel (record type `chat_channel`, kind "Other"). It is opened only through chat."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._documents = document_service(session, object_store(settings))

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        channel_id: UUID,
        name: str,
        content_type: str,
        data: bytes,
    ) -> UUID:
        kept = await self._documents.upload(
            tenant_id,
            by,
            owner_type=GUEST_RECORD,
            owner_id=channel_id,
            kind=FILE_KIND,
            title=name,
            data=data,
            content_type=content_type,
        )
        return kept.id

    async def open(self, tenant_id: UUID, document_id: UUID) -> bytes:
        return (await self._documents.download(tenant_id, document_id)).data


class WebsiteCodeTexts:
    """A website visitor's code by text through `messaging` (Twilio when it is set up), as a
    message the visitor asked for, with no contact. The code's words are never kept."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._messaging = messaging
        self._people = FormPeople(session)

    async def send_code(self, tenant_id: UUID, *, phone: str, code: str, check_id: UUID) -> bool:
        name = (await self._people.organization(tenant_id, None)).name or "our team"
        try:
            message = await self._messaging.send_to_professional(
                Outgoing(
                    tenant_id=tenant_id,
                    channel="text",
                    contact_id=None,
                    address=phone,
                    body=f"{code} is your code to chat with {name}. It works for 10 minutes.",
                    purpose="transactional",
                    module="chat",
                    idempotency_key=f"chat:website:{check_id}",
                    record_type="chat_website_check",
                    record_id=check_id,
                    audience="visitor",
                    key=f"chat:website:{check_id}",
                    keep_words=False,
                )
            )
        except OutsideSystemError:
            log.info("chat.website_code_not_sent", check_id=str(check_id))
            return False
        return message.status in SENT_STATES


def chat_extras(
    settings: Settings,
) -> Callable[[AsyncSession, ChatService], ChatExtras]:
    captcha = build_captcha(settings)
    messaging = messaging_services(settings)
    key = hmac.new(settings.secret_key.encode(), b"chat-website", hashlib.sha256).digest()
    # On a developer's machine nothing is really sent, so the widget shows the code.
    show_codes = settings.env == "local" and settings.sends_held

    def build(session: AsyncSession, chat: ChatService) -> ChatExtras:
        people = FormPeople(session)

        async def organization(tenant_id: UUID) -> str:
            return (await people.organization(tenant_id, None)).name

        return ChatExtras(
            chat,
            SqlChatStore(session),
            SqlChatExtrasStore(session),
            files=ChatDocuments(session, settings),
            links=PortalGuestLinks(session),
            captcha=captcha,
            texts=WebsiteCodeTexts(session, messaging(session)),
            organization=organization,
            key=key,
            show_codes=show_codes,
        )

    return build


def chat_services(settings: Settings) -> Callable[[AsyncSession], ChatService]:
    mailer: Mailer | None = None if settings.sends_held else build_email_sender(settings)
    app_url = settings.web_base_url.rstrip("/")

    def build(session: AsyncSession) -> ChatService:
        return ChatService(
            SqlChatStore(session),
            TenantPeople(session),
            links=PortalGuestLinks(session),
            mailer=mailer,
            app_url=app_url,
        )

    return build


def build_chat_runtime(settings: Settings) -> ChatRuntime:
    return ChatRuntime(service=chat_services(settings), extras=chat_extras(settings))

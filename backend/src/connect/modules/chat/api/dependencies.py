"""Composition root for the team chat routes. The host builds one `ChatRuntime` per process;
each request gets the service on the organization's own database."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.chat.application.extras import ChatExtras
from connect.modules.chat.application.service import ChatService, GuestRoom
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ChatRuntime:
    service: Callable[[AsyncSession], ChatService]
    # Files, pictures, who is online and the website widget, beside the service.
    extras: Callable[[AsyncSession, ChatService], ChatExtras] | None = None

    def both(self, session: AsyncSession) -> tuple[ChatService, ChatExtras | None]:
        chat = self.service(session)
        return chat, self.extras(session, chat) if self.extras is not None else None


@dataclass(frozen=True, slots=True)
class ChatClient:
    tenant_id: UUID
    user_id: UUID
    chat: ChatService
    extras: ChatExtras | None = None

    @property
    def more(self) -> ChatExtras:
        if self.extras is None:
            raise ServiceUnavailableError("this part of chat is not set up")
        return self.extras


@dataclass(frozen=True, slots=True)
class GuestClient:
    room: GuestRoom
    chat: ChatService
    extras: ChatExtras | None = None

    @property
    def more(self) -> ChatExtras:
        if self.extras is None:
            raise ServiceUnavailableError("this part of chat is not set up")
        return self.extras


def get_chat_runtime(request: Request) -> ChatRuntime:
    runtime = getattr(request.app.state, "chat", None)
    if not isinstance(runtime, ChatRuntime):
        raise ServiceUnavailableError("team chat is not configured")
    return runtime


async def get_chat(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ChatRuntime, Depends(get_chat_runtime)],
) -> AsyncIterator[ChatClient]:
    """A member of the organization. Platform staff have no chat of their own here."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use chat")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            chat, extras = runtime.both(session)
            yield ChatClient(tenant_id, principal.user_id, chat, extras)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_guest(
    tenant_id: UUID,
    token: str,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ChatRuntime, Depends(get_chat_runtime)],
) -> AsyncIterator[GuestClient]:
    """An outside member, by the link they were sent."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            chat, extras = runtime.both(session)
            yield GuestClient(await chat.open_guest(tenant_id, token), chat, extras)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_widget(
    tenant_id: UUID,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ChatRuntime, Depends(get_chat_runtime)],
) -> AsyncIterator[ChatExtras]:
    """A website visitor, before they have a conversation. The organization's own settings
    say whether the widget shows at all."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            _, extras = runtime.both(session)
            if extras is None:
                raise ServiceUnavailableError("the website chat is not set up")
            yield extras
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Chat = Annotated[ChatClient, Depends(get_chat)]
Guest = Annotated[GuestClient, Depends(get_guest)]
Widget = Annotated[ChatExtras, Depends(get_widget)]

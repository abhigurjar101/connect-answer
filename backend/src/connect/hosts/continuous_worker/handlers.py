"""Outbox handlers the worker runs, keyed by event type."""

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.composition.importing.wiring import importing_event_handlers
from connect.composition.messaging.email import build_email_sender
from connect.composition.orders.order_types import order_event_handlers
from connect.hosts.bff.store import end_sessions_for
from connect.integrations.ports import EmailSender
from connect.modules.identity.infrastructure.handlers import build_account_handlers
from connect.modules.tenants.infrastructure.handlers import build_tenant_handlers
from connect.platform.config.settings import Settings
from connect.platform.messaging.contracts import EMAIL_REQUESTED, PASSWORD_CHANGED
from connect.platform.messaging.email import parse_email_request
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage
from connect.platform.persistence.databases import get_databases


def email_handler(sender: EmailSender) -> OutboxHandler:
    async def handle(session: AsyncSession, message: OutboxMessage) -> None:
        del session
        request = parse_email_request(message.payload)
        await asyncio.to_thread(
            sender.send, to=request.to, subject=request.subject, body=request.body
        )

    return handle


def signs_out_everywhere(
    platform: async_sessionmaker[AsyncSession], then: OutboxHandler
) -> OutboxHandler:
    """A changed password ends the person's browser sessions too, not only the API's, before
    the email that says so. Safe to repeat when the email is retried."""

    async def handle(session: AsyncSession, message: OutboxMessage) -> None:
        raw = message.payload.get("user_id")
        if isinstance(raw, str):
            await end_sessions_for(platform, UUID(raw))
        await then(session, message)

    return handle


def build_handlers(settings: Settings) -> dict[str, OutboxHandler]:
    sender = build_email_sender(settings)
    databases = get_databases(settings)
    account = build_account_handlers(sender, web_base_url=settings.web_base_url)
    account[PASSWORD_CHANGED.type] = signs_out_everywhere(
        databases.platform, account[PASSWORD_CHANGED.type]
    )
    return {
        EMAIL_REQUESTED.type: email_handler(sender),
        **account,
        **build_tenant_handlers(
            sender,
            web_base_url=settings.web_base_url,
            registry=databases.registry,
        ),
        **order_event_handlers(settings),
        **importing_event_handlers(settings),
    }

"""Outbox handlers the worker runs, keyed by event type."""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.email import build_email_sender
from connect.integrations.ports import EmailSender
from connect.modules.identity.infrastructure.handlers import build_account_handlers
from connect.modules.tenants.infrastructure.handlers import build_tenant_handlers
from connect.platform.config.settings import Settings
from connect.platform.messaging.contracts import EMAIL_REQUESTED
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


def build_handlers(settings: Settings) -> dict[str, OutboxHandler]:
    sender = build_email_sender(settings)
    return {
        EMAIL_REQUESTED.type: email_handler(sender),
        **build_account_handlers(sender, web_base_url=settings.web_base_url),
        **build_tenant_handlers(
            sender,
            web_base_url=settings.web_base_url,
            registry=get_databases(settings).registry,
        ),
    }

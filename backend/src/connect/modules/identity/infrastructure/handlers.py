"""Outbox handlers that send account emails.

Each event names a user. The handler creates the one-time token in the worker's
transaction and sends the email. If sending fails, the relay rolls the token back and
retries, so a stored token always belongs to an email that left.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import EmailSender
from connect.modules.identity.application.emails import (
    Email,
    duplicate_registration_email,
    password_changed_email,
    password_reset_email,
    verification_email,
)
from connect.modules.identity.application.registration import IssueToken
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.repository import SqlTokenStore, SqlUserRepository
from connect.platform.messaging.contracts import (
    DUPLICATE_REGISTRATION,
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage

Compose = Callable[[AsyncSession, User], Awaitable[Email | None]]


def _user_id(message: OutboxMessage) -> UUID:
    raw = message.payload.get("user_id")
    if not isinstance(raw, str):
        raise ValueError("account event has no user id")
    return UUID(raw)


def _handler(sender: EmailSender, compose: Compose) -> OutboxHandler:
    async def handle(session: AsyncSession, message: OutboxMessage) -> None:
        user = await SqlUserRepository(session).get(_user_id(message))
        # The account may have been removed or disabled since the event was queued.
        if user is None or not user.is_active:
            return
        email = await compose(session, user)
        if email is not None:
            await asyncio.to_thread(
                sender.send, to=user.email, subject=email.subject, body=email.body
            )

    return handle


def build_account_handlers(sender: EmailSender, *, web_base_url: str) -> dict[str, OutboxHandler]:
    async def verification(session: AsyncSession, user: User) -> Email | None:
        if user.is_verified:
            return None
        token = await IssueToken(tokens=SqlTokenStore(session)).execute(user.id, "verify_email")
        return verification_email(full_name=user.full_name, web_base_url=web_base_url, token=token)

    async def password_reset(session: AsyncSession, user: User) -> Email | None:
        token = await IssueToken(tokens=SqlTokenStore(session)).execute(user.id, "reset_password")
        return password_reset_email(
            full_name=user.full_name, web_base_url=web_base_url, token=token
        )

    async def duplicate(_session: AsyncSession, user: User) -> Email | None:
        return duplicate_registration_email(full_name=user.full_name, web_base_url=web_base_url)

    async def changed(_session: AsyncSession, user: User) -> Email | None:
        return password_changed_email(full_name=user.full_name)

    return {
        VERIFICATION_REQUESTED.type: _handler(sender, verification),
        PASSWORD_RESET_REQUESTED.type: _handler(sender, password_reset),
        DUPLICATE_REGISTRATION.type: _handler(sender, duplicate),
        PASSWORD_CHANGED.type: _handler(sender, changed),
    }

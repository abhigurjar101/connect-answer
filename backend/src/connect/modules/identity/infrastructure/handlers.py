"""Outbox handlers that send account emails.

The handler creates the one-time token in the worker's transaction and sends the email. If
sending fails, the relay rolls the token back and retries, so a stored token always belongs to
an email that left.

- `VERIFICATION_REQUESTED` is a control-plane event naming a pending sign-up (D34); its token
  lives on the pending row.
- `PASSWORD_RESET_REQUESTED` and `PASSWORD_CHANGED` are events of one organization's outbox,
  naming one of its people (D30); the relay hands the handler that organization's session.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import EmailSender
from connect.modules.identity.application.emails import (
    Email,
    password_changed_email,
    password_reset_email,
    verification_email,
)
from connect.modules.identity.application.registration import IssueToken, IssueVerification
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.pending import SqlPendingRegistrations
from connect.modules.identity.infrastructure.repository import SqlTokenStore, SqlUserRepository
from connect.platform.messaging.contracts import (
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage

Compose = Callable[[AsyncSession, User, OutboxMessage], Awaitable[Email | None]]


def _uuid(message: OutboxMessage, field: str) -> UUID:
    raw = message.payload.get(field)
    if not isinstance(raw, str):
        raise ValueError(f"account event has no {field}")
    return UUID(raw)


def _user_handler(sender: EmailSender, compose: Compose) -> OutboxHandler:
    async def handle(session: AsyncSession, message: OutboxMessage) -> None:
        user = await SqlUserRepository(session).get(_uuid(message, "user_id"))
        # The account may have been removed or disabled since the event was queued.
        if user is None or not user.is_active:
            return
        email = await compose(session, user, message)
        if email is not None:
            await asyncio.to_thread(
                sender.send, to=user.email, subject=email.subject, body=email.body
            )

    return handle


def build_account_handlers(sender: EmailSender, *, web_base_url: str) -> dict[str, OutboxHandler]:
    async def verification(session: AsyncSession, message: OutboxMessage) -> None:
        issued = await IssueVerification(pending=SqlPendingRegistrations(session)).execute(
            _uuid(message, "pending_id")
        )
        if issued is None:
            return  # verified, or the sign-up is gone
        pending, token = issued
        email = verification_email(
            full_name=pending.full_name, web_base_url=web_base_url, token=token
        )
        await asyncio.to_thread(
            sender.send, to=pending.email, subject=email.subject, body=email.body
        )

    async def password_reset(
        session: AsyncSession, user: User, message: OutboxMessage
    ) -> Email | None:
        organization = message.payload.get("organization")
        token = await IssueToken(tokens=SqlTokenStore(session)).execute(user.id, "reset_password")
        return password_reset_email(
            full_name=user.full_name,
            web_base_url=web_base_url,
            token=token,
            organization=organization if isinstance(organization, str) else "",
        )

    async def changed(_session: AsyncSession, user: User, _message: OutboxMessage) -> Email | None:
        return password_changed_email(full_name=user.full_name)

    return {
        VERIFICATION_REQUESTED.type: verification,
        PASSWORD_RESET_REQUESTED.type: _user_handler(sender, password_reset),
        PASSWORD_CHANGED.type: _user_handler(sender, changed),
    }

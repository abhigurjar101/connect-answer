"""Outbox handler that sends an invitation email.

The event names the invitation. The token is created here, in the worker's transaction,
so a stored token always belongs to an email that left. Sending again replaces the token,
which makes the earlier link stop working.
"""

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import EmailSender
from connect.modules.tenants.domain.invitation import (
    INVITATION_LIFETIME,
    ROLE_LABELS,
    hash_invitation_token,
    new_invitation_token,
)
from connect.modules.tenants.domain.lifecycle import ORGANIZATION_INVITATION_LIFETIME
from connect.modules.tenants.infrastructure.models import InvitationRow, TenantRow
from connect.modules.tenants.infrastructure.staff_repository import OrganizationInvitationRow
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import (
    INVITATION_REQUESTED,
    ORGANIZATION_INVITATION_REQUESTED,
)
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage

SUPPORT_EMAIL = "sales@connectanswer.com"


def invitation_email(
    *, organization: str, role: str, web_base_url: str, token: str
) -> tuple[str, str]:
    link = f"{web_base_url.rstrip('/')}/accept-invite#token={token}"
    subject = f"You're invited to join {organization} on Connect Answer"
    body = (
        "Hello,\n\n"
        f"{organization} invited you to join their workspace on Connect Answer "
        f"as {ROLE_LABELS.get(role, role)}.\n\n"
        f"Open this link to accept:\n\n{link}\n\n"
        "The link works once and expires in 7 days. "
        "If you were not expecting it, you can ignore this email.\n\n"
        f"Questions: {SUPPORT_EMAIL}\n"
    )
    return subject, body


def organization_invitation_email(
    *, organization: str, web_base_url: str, token: str
) -> tuple[str, str]:
    link = f"{web_base_url.rstrip('/')}/register#invite={token}"
    subject = "Set up your organization on Connect Answer"
    body = (
        "Hello,\n\n"
        f"The Connect Answer team invited you to set up {organization}.\n\n"
        f"Open this link to create your account:\n\n{link}\n\n"
        "The link works once and expires in 14 days. "
        "If you were not expecting it, you can ignore this email.\n\n"
        f"Questions: {SUPPORT_EMAIL}\n"
    )
    return subject, body


def build_tenant_handlers(sender: EmailSender, *, web_base_url: str) -> dict[str, OutboxHandler]:
    async def invite(session: AsyncSession, message: OutboxMessage) -> None:
        raw = message.payload.get("invitation_id")
        if not isinstance(raw, str):
            raise ValueError("invitation event has no invitation id")
        row = await session.get(InvitationRow, UUID(raw))
        # It may have been accepted or revoked since the event was queued.
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            return
        tenant = await session.get(TenantRow, row.tenant_id)
        if tenant is None:
            return
        token = new_invitation_token()
        row.token_hash = hash_invitation_token(token)
        row.expires_at = utcnow() + INVITATION_LIFETIME
        await session.flush()
        subject, body = invitation_email(
            organization=tenant.name, role=row.role, web_base_url=web_base_url, token=token
        )
        await asyncio.to_thread(sender.send, to=row.email, subject=subject, body=body)

    async def invite_organization(session: AsyncSession, message: OutboxMessage) -> None:
        raw = message.payload.get("invitation_id")
        if not isinstance(raw, str):
            raise ValueError("invitation event has no invitation id")
        row = await session.get(OrganizationInvitationRow, UUID(raw))
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            return
        token = new_invitation_token()
        row.token_hash = hash_invitation_token(token)
        row.expires_at = utcnow() + ORGANIZATION_INVITATION_LIFETIME
        await session.flush()
        subject, body = organization_invitation_email(
            organization=row.organization_name, web_base_url=web_base_url, token=token
        )
        await asyncio.to_thread(sender.send, to=row.email, subject=subject, body=body)

    return {
        INVITATION_REQUESTED.type: invite,
        ORGANIZATION_INVITATION_REQUESTED.type: invite_organization,
    }

"""Notice emails from Connect Answer's own address, through the outbox.

The worker delivers them with the platform's email sender. A notice holds a lead's name,
address and a short preview of what they wrote: business contact details, never patient
information.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.time import utcnow
from connect.platform.messaging.email import queue_email
from connect.platform.messaging.outbox import SqlOutbox


class OutboxNotifier:
    def __init__(self, session: AsyncSession) -> None:
        self._outbox = SqlOutbox(session)

    def email(self, *, tenant_id: UUID, to: str, subject: str, body: str) -> None:
        queue_email(
            self._outbox,
            tenant_id=tenant_id,
            to=to,
            subject=subject,
            body=body,
            occurred_at=utcnow(),
        )

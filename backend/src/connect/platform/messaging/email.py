"""Queue a plain notice email through the outbox.

The payload is stored in the database until the outbox is purged. Use this for notices
only. Never queue a message that carries a sign-in, reset, or invitation link: queue an
event that names the user, and let its handler create the token when it sends.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.messaging.contracts import EMAIL_REQUESTED
from connect.platform.messaging.ports import OutboxWriter


@dataclass(frozen=True, slots=True)
class EmailRequest:
    to: str
    subject: str
    body: str


def queue_email(
    outbox: OutboxWriter,
    *,
    tenant_id: UUID | None,
    to: str,
    subject: str,
    body: str,
    occurred_at: datetime,
) -> UUID:
    return outbox.append(
        tenant_id=tenant_id,
        event_type=EMAIL_REQUESTED.type,
        payload={"to": to, "subject": subject, "body": body},
        occurred_at=occurred_at,
    )


def parse_email_request(payload: Mapping[str, object]) -> EmailRequest:
    to, subject, body = payload.get("to"), payload.get("subject"), payload.get("body")
    if not isinstance(to, str) or not to.strip():
        raise ValueError("email request has no recipient")
    if not isinstance(subject, str) or not isinstance(body, str):
        raise ValueError("email request needs a subject and a body")
    return EmailRequest(to=to.strip(), subject=subject, body=body)

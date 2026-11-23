"""The ticket between asking the browser for a passkey and checking its answer (D40).

It carries the challenge the device must sign (and the organization, when the person named
one), is bound to the Hydra login challenge it was issued for, lasts five minutes, and is
signed with the server's key, so a page cannot choose its own challenge or reuse one from
another sign-in.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from connect.platform.security.secrets import SecretBox

LIFETIME = timedelta(minutes=5)
_PURPOSE = "bff-passkey-ticket"


@dataclass(frozen=True, slots=True)
class Ticket:
    # None: the passkey itself says which organization it belongs to (D41).
    tenant_id: UUID | None
    tenant_key: str
    challenge: bytes


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _bound(login_challenge: str) -> str:
    return hashlib.sha256(login_challenge.encode("utf-8")).hexdigest()


def issue(box: SecretBox, ticket: Ticket, *, login_challenge: str, now: datetime) -> str:
    expires = int((now + LIFETIME).timestamp())
    payload = "|".join(
        (
            str(ticket.tenant_id or ""),
            ticket.tenant_key,
            _b64(ticket.challenge),
            _bound(login_challenge),
            str(expires),
        )
    )
    return f"{_b64(payload.encode('utf-8'))}.{box.sign(_PURPOSE, payload)}"


def read(box: SecretBox, value: str, *, login_challenge: str, now: datetime) -> Ticket | None:
    """The ticket, or None when it is forged, expired or for another sign-in."""
    encoded, _, signature = value.partition(".")
    try:
        payload = _unb64(encoded).decode("utf-8")
    except ValueError, UnicodeDecodeError:
        return None
    if not signature or not box.verify(_PURPOSE, payload, signature):
        return None
    parts = payload.split("|")
    if len(parts) != 5:
        return None
    tenant_id, tenant_key, challenge, bound, expires = parts
    if bound != _bound(login_challenge) or int(expires) < int(now.timestamp()):
        return None
    try:
        return Ticket(
            tenant_id=UUID(tenant_id) if tenant_id else None,
            tenant_key=tenant_key,
            challenge=_unb64(challenge),
        )
    except ValueError:
        return None
